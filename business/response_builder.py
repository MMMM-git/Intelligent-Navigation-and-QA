"""统一组装机器人回复。

返回结构（对前端）：
    answer            文本回复
    need_jump         是否需要前端执行页面跳转（只有用户确认后才为 True）
    need_confirm      是否正在等待用户二次确认
    confirm_type      nav / faq_jump / None
    target_page_key   目标页面 key（待确认阶段只是“预览目标”，前端不得据此跳转）
    target_page_name  目标页面中文名
    intent            命中的 intent_id
    ambiguity_options 歧义候选文案
    code              0 成功 / 1 无权限 / 2 歧义 / 3 未识别 / 4 待确认 / 5 用户取消 / 6 确认超时
    expire_in         待确认剩余有效秒数
"""
from business import confirm_service


def _blank():
    return {
        "answer": "",
        "need_jump": False,
        "need_confirm": False,
        "confirm_type": None,
        "target_page_key": None,
        "target_page_name": None,
        "intent": None,
        "ambiguity_options": [],
        "code": 0,
        "expire_in": None,
    }


def _qa_line(faq_ans: str) -> list:
    return [f"【问答】{faq_ans}"] if faq_ans else []


def build_confirm_request(pending: dict, faq_ans: str = ""):
    """第一次命中跳转意图：先给知识，再问是否跳转，不返回 need_jump。"""
    parts = _qa_line(faq_ans)
    parts.append(f"【确认】{confirm_service.build_prompt(pending)}")
    hint = confirm_service.CONFIRM_CFG.get("prompt_hint")
    if hint:
        parts.append(hint.format(seconds=confirm_service.remaining_seconds(pending)))

    resp = _blank()
    resp.update(
        answer="\n".join(parts),
        need_confirm=True,
        confirm_type=pending["kind"],
        target_page_key=pending["page_key"],
        target_page_name=pending["page_name"],
        intent=pending.get("intent_id"),
        code=4,
        expire_in=confirm_service.remaining_seconds(pending),
    )
    return resp


def build_jump_result(pending: dict, faq_ans: str = ""):
    """用户已确认：真正下发跳转指令。"""
    parts = _qa_line(faq_ans)
    parts.append(f"【导航】已为您打开【{pending['page_name']}】")
    resp = _blank()
    resp.update(
        answer="\n".join(parts),
        need_jump=True,
        target_page_key=pending["page_key"],
        target_page_name=pending["page_name"],
        intent=pending.get("intent_id"),
        code=0,
    )
    return resp


def build_cancel_result(msg: str):
    """用户明确拒绝跳转。"""
    resp = _blank()
    resp.update(answer=f"【导航】{msg}", code=5)
    return resp


def build_forbidden_result(page_key: str, faq_ans: str = ""):
    """无权限，直接拦截，不进入确认流程。"""
    parts = _qa_line(faq_ans)
    parts.append(f"【导航】您没有【{_page_name(page_key)}】页面的访问权限，请联系管理员开通")
    resp = _blank()
    resp.update(answer="\n".join(parts), target_page_key=page_key, code=1)
    return resp


def build_ambiguity_result(options: list, faq_ans: str = "", msg: str = "匹配到多个页面，请回复：第一个 / 第二个"):
    """多个高分候选，要求用户先选页面（选完仍会走二次确认）。"""
    lines = [f"{i + 1}. {_page_name(x['page_key'])}" for i, x in enumerate(options)]
    parts = _qa_line(faq_ans)
    parts.append(f"【导航】{msg}")
    parts.extend(lines)
    resp = _blank()
    resp.update(answer="\n".join(parts), ambiguity_options=lines, code=2)
    return resp


def build_none_result(faq_ans: str = ""):
    """既没识别到导航意图，也没有可跳转的知识页面。"""
    parts = _qa_line(faq_ans)
    if not faq_ans:
        parts.append("【导航】未识别到导航意图，可以说“打开+功能名”")
    resp = _blank()
    resp.update(answer="\n".join(parts), code=3)
    return resp


def _page_name(page_key: str) -> str:
    # 延迟导入，避免循环依赖
    from business.route_check import page_name
    return page_name(page_key)