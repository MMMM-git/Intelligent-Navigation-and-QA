# -*- coding: utf-8 -*-
"""命令行入口：一行命令验证整条链路，不需要启动 HTTP 服务。

它调的就是 api/main.py 里那个 bot_chat，和线上走的是同一段代码，
不存在"演示版另写一套逻辑"的问题。

    python cli.py                       # 交互式对话
    python cli.py -q "我要预约"          # 单次提问
    python cli.py -q "逾期费怎么算" -r 馆员
    python cli.py -q "..." --debug      # 附带检索明细（命中块、门控原因）
"""
import argparse
import contextlib
import io
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
# business/text_preprocess.py 等模块用相对路径读 data/，先切到项目根
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from api.main import ChatReq, bot_chat, cfg  # noqa: E402

# 拒答兜底话术：answer 命中它就说明是真的没检索到，而不是"答上了但不跳页面"
_FALLBACK_TEXT = ((cfg.get("qa") or {}).get("answer") or {}).get("fallback_text", "")

STATUS_TEXT = {
    0: "问答",
    1: "无权限",
    2: "需要澄清",
    3: "未识别",
    4: "待确认跳转",
    5: "已取消",
    6: "已超时",
}


def describe(resp: dict) -> str:
    """把响应体翻译成一句人话的状态标签。

    code=3 有两种含义，靠 answer 里有没有"未识别到导航意图"这句话区分：
    一种是真没听懂，一种是答上了知识但那个页面不提供语音直达。
    """
    code = resp.get("code")
    answer = resp.get("answer") or ""
    if resp.get("need_jump"):
        return "已跳转"
    if resp.get("need_confirm"):
        return "待确认跳转"
    if code == 3:
        if _FALLBACK_TEXT and _FALLBACK_TEXT in answer:
            return "未识别"
        return "未识别" if "未识别到导航意图" in answer else "问答"
    return STATUS_TEXT.get(code, "未知(%s)" % code)


def print_resp(resp: dict, debug: bool = False, query: str = "", role: str = "读者") -> None:
    print("\n[%s] %s" % (describe(resp), (resp.get("answer") or "").strip()))

    # 歧义候选已经拼在 answer 里（"1. 图书预约 / 2. 座位预约…"），不再重复打印
    if resp.get("target_page_name"):
        print("  目标页面：%s（%s）" % (resp["target_page_name"], resp["target_page_key"]))
    if resp.get("intent"):
        print("  意图：%s" % resp["intent"])

    if debug and query:
        from business.rag_service import rag_search
        detail = rag_search(query, role)
        print("  命中块：%s" % (detail.get("chunk_ids") or "无"))
        for h in (detail.get("hits") or [])[:3]:
            print("    %-10s %6.3f  %s" % (
                h["chunk_id"], h.get("score") or 0, h["meta"].get("section_path", "")))
        if detail.get("rejected"):
            print("  门控：三票全低，判定语料未收录该问题")


def main() -> int:
    ap = argparse.ArgumentParser(description="图书馆智能助手 · 本地演示")
    ap.add_argument("-q", "--query", help="单次提问，不进入交互模式")
    ap.add_argument("-r", "--role", default="读者", help="角色：读者 / 馆员 / 系统管理员")
    ap.add_argument("--debug", action="store_true", help="打印检索明细")
    args = ap.parse_args()

    # 交互模式下允许随时改，所以用可变容器持有
    cur = {"role": args.role}

    def ask(q: str) -> dict:
        """--debug 时保留 adapter 里的调试打印，否则吞掉，让演示画面干净。"""
        if args.debug:
            return bot_chat(ChatReq(query=q, role=cur["role"], session_id="cli"))
        with contextlib.redirect_stdout(io.StringIO()):
            return bot_chat(ChatReq(query=q, role=cur["role"], session_id="cli"))

    if args.query:
        print_resp(ask(args.query), args.debug, args.query, cur["role"])
        return 0

    print("角色：%s　（输入 quit 退出，reset 清空会话，role 馆员 切换角色）" % cur["role"])
    print("提示：先问知识（如“借期多久”），再跳页面时会要求你确认。")
    while True:
        try:
            q = input("\n你：").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not q:
            continue
        if q in ("quit", "exit"):
            break
        if q == "reset":
            from business.session_store import session_cache
            session_cache.clear()
            print("会话已重置")
            continue
        # role 馆员 / role 系统管理员 —— 切换角色并清会话
        if q.lower().startswith("role"):
            parts = q.split()
            if len(parts) == 1:
                print("当前角色：%s（可用：读者 / 馆员 / 系统管理员）" % cur["role"])
                continue
            new_role = " ".join(parts[1:])
            if new_role not in ("读者", "馆员", "系统管理员"):
                print("角色不存在：%s（可用：读者 / 馆员 / 系统管理员）" % new_role)
                continue
            cur["role"] = new_role
            from business.session_store import session_cache
            session_cache.clear()
            print("已切换为：%s（会话已重置）" % new_role)
            continue
        print_resp(ask(q), args.debug, q, cur["role"])
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())