import yaml
from fastapi import FastAPI
from pydantic import BaseModel

from business import confirm_service
from business.confirm_service import classify_confirm_reply, is_expired
from business.text_preprocess import preprocess
from business.session_store import (
    get_session,
    save_turn,
    set_pending_ambiguity,
    clear_pending_ambiguity,
    set_pending_confirm,
    clear_pending_confirm,
    get_pending_confirm,
)
from business.nlu_service import (
    filter_candidates,
    expand_ambiguity_keywords,
    restrict_same_group,
    anchor_candidates,
    suppress_interrogative,
    recall_by_alias,
)
from business.route_check import (
    check_ambiguity_and_permission,
    resolve_choice,
    page_name,
    can_voice_jump,
    has_permission,
    get_page,
)
from business.rag_service import rag_search
from business.response_builder import (
    build_confirm_request,
    build_jump_result,
    build_cancel_result,
    build_forbidden_result,
    build_ambiguity_result,
    build_none_result,
)
from adapter.local_adapter import predict_intent

with open("config/local.yaml", "r", encoding="utf-8") as f:
    cfg = yaml.safe_load(f)

app = FastAPI(title="图书馆智能助手")


class ChatReq(BaseModel):
    query: str
    role: str
    session_id: str


def _with_prefix(resp: dict, prefix_lines: list) -> dict:
    """把“已取消/已超时”等提示放到回复最前面。"""
    if prefix_lines:
        resp["answer"] = "\n".join(prefix_lines + [resp["answer"]])
    return resp


def _ask_jump_confirm(session_id: str, kind: str, target: dict, faq_ans: str = "") -> dict:
    """
    进入二次确认：
    - 开关打开：落 pending_confirm，返回 need_confirm=True、need_jump=False
    - 开关关闭：直接返回跳转结果
    """
    page_key = target["page_key"]
    pending = confirm_service.build_pending(kind, page_key, page_name(page_key), target.get("intent_id"))

    if not cfg.get("enable_nav_confirm", True):
        return build_jump_result(pending, faq_ans)

    set_pending_confirm(session_id, pending)
    return build_confirm_request(pending, faq_ans)


@app.post("/bot/chat")
def bot_chat(req: ChatReq):
    sess = get_session(req.session_id)
    prefix_lines = []
    clean_q = preprocess(req.query)

    # ---------- 第一优先级：正在等待二次确认 ----------
    pending = get_pending_confirm(req.session_id)
    if pending:
        if is_expired(pending):
            # 超时未回复：取消跳转，并继续把这句话当新问题处理
            clear_pending_confirm(req.session_id)
            prefix_lines.append(cfg["confirm"]["msg_expire"])
        else:
            reply_type = classify_confirm_reply(req.query)
            if reply_type == "deny":
                clear_pending_confirm(req.session_id)
                return build_cancel_result(cfg["confirm"]["msg_cancel"])
            if reply_type == "confirm":
                clear_pending_confirm(req.session_id)
                # 确认时再校验一次权限，防止确认期间角色/权限变化
                if not has_permission(req.role, pending["page_key"]):
                    return build_forbidden_result(pending["page_key"])
                save_turn(req.session_id, req.query, [])
                return build_jump_result(pending)
            # 用户没有回答确认问题，而是问了新内容：取消本次跳转，继续处理新输入
            clear_pending_confirm(req.session_id)
            prefix_lines.append(cfg["confirm"]["msg_cancel"])

    # ---------- 第二优先级：歧义待选择 ----------
    if sess["pending_ambiguity"]:
        resolved_item = resolve_choice(clean_q or req.query, sess["ambiguity_candidates"])
        if not resolved_item:
            # 歧义未选中时也给知识，角色沿用本次请求
            qa = rag_search(req.query, req.role)
            resp = build_ambiguity_result(
                sess["ambiguity_candidates"], qa["answer"],
                msg="未识别您的选择，请回复：第一个 / 第二个"
            )
            return _with_prefix(resp, prefix_lines)

        clear_pending_ambiguity(req.session_id)
        nav_res = check_ambiguity_and_permission([resolved_item], req.role)
        save_turn(req.session_id, req.query, [resolved_item])
    else:
        # ---------- 正常流程 ----------
        hist_summary = "\n".join([h["user"] for h in sess["history"]])
        raw_candidates = predict_intent(clean_q, hist_summary)
        filter_cand = filter_candidates(raw_candidates)
        # “怎么用 / 适用什么场景”这类问句是在问知识，不该触发导航
        filter_cand = suppress_interrogative(clean_q, filter_cand)
        # 置信度过滤挡不住小模型的"自信幻觉"，再过一道字面锚定
        filter_cand = anchor_candidates(clean_q, filter_cand)
        # 锚定只能丢幻觉、不能补漏：模型完全没给出候选时，按别名表字面补召回
        filter_cand = recall_by_alias(clean_q, filter_cand)
        # 用户只说"预约"这类上位词时，补齐同组候选，交给歧义确认
        filter_cand = expand_ambiguity_keywords(clean_q, filter_cand)
        # 歧义只允许同组内发生，过滤模型跨组塞入的弱相关候选
        filter_cand = restrict_same_group(clean_q, filter_cand)
        nav_res = check_ambiguity_and_permission(filter_cand, req.role)
        if nav_res["status"] == "ambiguity":
            set_pending_ambiguity(req.session_id, nav_res["options"])
        save_turn(req.session_id, req.query, raw_candidates)

    # 知识库检索独立执行：导航成功、无权限、未识别都要尽量给出知识
    # 传入导航目标页面作为兜底，处理“那这个怎么用”这类指代问法
    nav_target_page = (nav_res.get("target") or {}).get("page_key") if nav_res.get("status") in ("ok", "forbidden") else None
    qa = rag_search(req.query, req.role, fallback_page_key=nav_target_page)
    faq_answer, faq_pk = qa["answer"], qa["page_key"]

    # 门控明确拒答（文档没这块业务）时，给一句"未检索到条款"，
    # 比让用户看到"未识别到导航意图"更贴近他实际问的是知识问题。
    if not faq_answer and qa.get("rejected") and nav_res["status"] == "none":
        faq_answer = (cfg.get("qa", {}).get("answer", {}) or {}).get("fallback_text", "")

    # ---------- 结果分派 ----------
    status = nav_res["status"]

    if status == "ok":
        target = nav_res["target"]
        # 页面不存在或不允许跳转，则退化为纯知识回答
        if get_page(target["page_key"]) and can_voice_jump(target["page_key"]):
            return _with_prefix(_ask_jump_confirm(req.session_id, "nav", target, faq_answer), prefix_lines)
        return _with_prefix(build_none_result(faq_answer), prefix_lines)

    if status == "ambiguity":
        return _with_prefix(build_ambiguity_result(nav_res["options"], faq_answer), prefix_lines)

    if status == "forbidden":
        target = nav_res.get("target") or {}
        page_key = target.get("page_key")
        return _with_prefix(build_forbidden_result(page_key, faq_answer), prefix_lines)

    # status == "none"：没有导航意图，若知识库命中且关联了可跳转页面，则引导跳转
    if faq_answer and faq_pk and faq_pk != "__meta__":
        if get_page(faq_pk) and can_voice_jump(faq_pk):
            if has_permission(req.role, faq_pk):
                return _with_prefix(
                    _ask_jump_confirm(req.session_id, "faq_jump",
                                      {"page_key": faq_pk, "intent_id": None}, faq_answer),
                    prefix_lines
                )
            return _with_prefix(build_forbidden_result(faq_pk, faq_answer), prefix_lines)

    return _with_prefix(build_none_result(faq_answer), prefix_lines)


@app.get("/bot/confirm/status/{session_id}")
def confirm_status(session_id: str, role: str = ""):
    """
    前端轮询用：用户长时间不回复时，主动获取“确认已超时”的提示。
    超时会在这里清除待确认状态，保证不会带着过期上下文继续跳转。
    """
    pending = get_pending_confirm(session_id)
    if not pending:
        return {"pending": False, "expired": False, "code": 0, "answer": "", "target_page_key": None}

    if is_expired(pending):
        clear_pending_confirm(session_id)
        return {
            "pending": False,
            "expired": True,
            "code": 6,
            "answer": f"【导航】{cfg['confirm']['msg_expire']}",
            "target_page_key": pending["page_key"],
        }

    if role and not has_permission(role, pending["page_key"]):
        clear_pending_confirm(session_id)
        return {
            "pending": False,
            "expired": False,
            "code": 1,
            "answer": f"【导航】您没有【{pending['page_name']}】页面的访问权限，请联系管理员开通",
            "target_page_key": pending["page_key"],
        }

    return {
        "pending": True,
        "expired": False,
        "code": 4,
        "answer": confirm_service.build_prompt(pending),
        "target_page_key": pending["page_key"],
        "target_page_name": pending["page_name"],
        "expire_in": confirm_service.remaining_seconds(pending),
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("api.main:app", host="127.0.0.1", port=8000, reload=True)

