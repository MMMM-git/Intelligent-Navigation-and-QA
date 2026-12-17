# -*- coding: utf-8 -*-
"""冒烟测试：不依赖 pytest，跑一批固定用例并记录结果。

调的是 api/main.py 的 bot_chat，和 HTTP 接口同一段代码，不存在第二套实现。

    python tests/smoke.py            # 逐条打印
    python tests/smoke.py --quiet    # 只打印汇总和失败项

注意：用例全部使用独立 session_id。bot_chat 带会话状态（待确认跳转 /
歧义待选择），共用 session 会让上一条的 pending 串到下一条，结果不可复现。
"""
import argparse
import contextlib
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from api.main import ChatReq, bot_chat  # noqa: E402

# (问句, 角色, 期望状态, 答案应包含的词, 期望目标页面)
# 状态取值：confirm=要用户确认跳转 / jump=已跳转 / ambiguity=需要澄清
#          forbidden=无权限 / none=未识别（含拒答）
CASES = [
    # ---- 知识问答：命中具体条款，并且能把用户带到对应页面 ----
    ("研究生的借阅额度是多少", "读者", "confirm", "15 册", "reader_register"),
    ("书丢了怎么赔偿", "读者", "confirm", "同版本新书", "borrow_return"),
    ("借期是多久", "读者", "confirm", "30 天", "borrow_renew"),
    ("逾期费怎么算", "读者", "confirm", "0.1 元", "borrow_overdue"),
    ("座位怎么预约", "读者", "confirm", "4 小时", "space_seat"),
    ("研讨间能约几小时", "读者", "confirm", "3 人以上", "space_room"),
    ("自助机怎么借书", "读者", "confirm", "自助借还机", "device_selfcheck"),
    ("校外怎么用数据库", "读者", "confirm", "VPN", "eresource_access"),
    ("图书预约到期没取会怎样", "读者", "confirm", "5 册", "borrow_reserve"),

    # ---- 页面导航：明确说出页面名 ----
    ("打开自习座位", "读者", "confirm", None, "space_seat"),
    ("打开研讨间预约", "读者", "confirm", "研讨间", "space_room"),
    ("打开编目加工", "馆员", "confirm", None, "cat_catalog"),

    # ---- 权限：同一句话换个角色，结果必须不同 ----
    ("打开编目加工", "读者", "forbidden", "权限", None),

    # ---- 组级歧义：只说上位词，应该反问而不是猜 ----
    ("我要预约", "读者", "ambiguity", None, None),
    ("查询", "读者", "ambiguity", None, None),

    # ---- 拒答：语料里没有的业务，宁可说没检索到，也不许拿别的条款顶上 ----
    ("办护照要多久", "读者", "none", "未在规章文档", None),
    ("今天天气怎么样", "读者", "none", "未在规章文档", None),
]

# 多轮用例：(session 内依次发送的多句话, 最后一句的断言)
MULTI_TURN = [
    # 跳转二次确认 → 回复"确认" → 真的跳
    (["打开研讨间预约", "确认"], "jump", None, "space_room"),
    # 跳转二次确认 → 回复"取消" → 不跳
    (["打开研讨间预约", "取消"], "cancel", None, None),
    # 歧义反问 → 选"第一个" → 落在组内某一页
    (["我要预约", "第一个"], "confirm_or_jump", None, ("space_seat", "borrow_reserve", "space_room")),
]


def state_of(resp: dict) -> str:
    """把响应体归一成一个状态名，避免用例依赖具体 code 编号。"""
    if resp.get("need_jump"):
        return "jump"
    if resp.get("need_confirm"):
        return "confirm"
    if resp.get("ambiguity_options"):
        return "ambiguity"
    return {0: "answer", 1: "forbidden", 2: "ambiguity",
            3: "none", 5: "cancel", 6: "expire"}.get(resp.get("code"), "unknown")


def chat(query: str, role: str, session_id: str) -> dict:
    """调接口，顺手把 adapter 的调试打印吞掉，保持输出干净。"""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        return bot_chat(ChatReq(query=query, role=role, session_id=session_id))


def check(case, resp: dict) -> tuple:
    _, _, want_state, want_kw, want_page = case
    got = state_of(resp)
    if got != want_state:
        return False, "状态 %s != %s" % (got, want_state)
    if want_kw and want_kw not in (resp.get("answer") or ""):
        return False, "答案未包含「%s」" % want_kw
    if want_page and resp.get("target_page_key") != want_page:
        return False, "目标页 %s != %s" % (resp.get("target_page_key"), want_page)
    return True, ""


def check_multi(turns, want_state, want_kw, want_page) -> tuple:
    sid = "multi-{0}".format(abs(hash(tuple(turns))) % 100000)
    resp = None
    for q in turns:
        resp = chat(q, "读者", sid)
    got = state_of(resp)
    if want_state == "confirm_or_jump":
        if got not in ("confirm", "jump"):
            return False, "状态 %s 既不是 confirm 也不是 jump" % got
    elif got != want_state:
        return False, "状态 %s != %s" % (got, want_state)
    if isinstance(want_page, tuple):
        if resp.get("target_page_key") not in want_page:
            return False, "目标页 %s 不在预期组内" % (resp.get("target_page_key"),)
    elif want_page and resp.get("target_page_key") != want_page:
        return False, "目标页 %s != %s" % (resp.get("target_page_key"), want_page)
    if want_kw and want_kw not in (resp.get("answer") or ""):
        return False, "答案未包含「%s」" % want_kw
    return True, ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quiet", action="store_true", help="只打印汇总和失败项")
    args = ap.parse_args()

    ok, total, fails = 0, 0, []

    for i, case in enumerate(CASES):
        q, role = case[0], case[1]
        resp = chat(q, role, "single-%d" % i)
        passed, why = check(case, resp)
        total += 1
        ok += 1 if passed else 0
        if not passed:
            fails.append((q, why, resp))
        if not args.quiet or not passed:
            print("[%s] %-18s (%s)  %s" % ("PASS" if passed else "FAIL", q, role, why))
            if not passed:
                print("        实际：%s | %s" % (state_of(resp), (resp.get("answer") or "")[:70]))

    print("-" * 60)
    for turns, want_state, want_kw, want_page in MULTI_TURN:
        passed, why = check_multi(turns, want_state, want_kw, want_page)
        total += 1
        ok += 1 if passed else 0
        if not passed:
            fails.append((" → ".join(turns), why, {}))
        if not args.quiet or not passed:
            print("[%s] 多轮 %s  %s" % ("PASS" if passed else "FAIL", " → ".join(turns), why))

    print("-" * 60)
    print("通过 %d/%d = %.1f%%" % (ok, total, ok / total * 100))
    if fails:
        print("\n失败明细：")
        for q, why, _ in fails:
            print("  - %s：%s" % (q, why))
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())