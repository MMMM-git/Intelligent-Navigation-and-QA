# -*- coding: utf-8 -*-
"""链路透视：把一句话在流水线里每一步的中间结果打出来。

调的都是原模块的真实函数，只是把 bot_chat 里串起来的顺序重放一遍，
不含任何并行实现。排查"为什么这句话没命中 / 为什么被拒答"时用它。

    python tools/explain.py "办读者证要交多少押金"
    python tools/explain.py "打开编目加工" -r 馆员
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)


def _fmt(cands) -> str:
    if not cands:
        return "（空）"
    return "、".join("%s(%.2f)" % (c.get("intent_id"), c.get("confidence") or 0) for c in cands)


def explain(query: str, role: str) -> None:
    from adapter.local_adapter import predict_intent
    from business import lexical_index, rag_service
    from business.nlu_service import (
        filter_candidates, suppress_interrogative, anchor_candidates,
        recall_by_alias, expand_ambiguity_keywords, restrict_same_group,
    )
    from business.route_check import check_ambiguity_and_permission
    from business.text_preprocess import preprocess

    print("=" * 72)
    print("原始输入：%s（角色 %s）" % (query, role))

    # ---------- 1. 文本归一 ----------
    clean = preprocess(query)
    print("\n[1] 归一化：%s" % clean)
    if clean != query:
        print("    （实体表做了同义/口语替换，导航召回依赖替换后的字面）")

    # ---------- 2. 意图识别 ----------
    raw = predict_intent(clean, "")
    print("\n[2] 模型候选：%s" % _fmt(raw))
    steps = [
        ("置信度过滤", filter_candidates(raw)),
    ]
    steps.append(("疑问句抑制", suppress_interrogative(clean, steps[-1][1])))
    steps.append(("字面锚定", anchor_candidates(clean, steps[-1][1])))
    steps.append(("别名补召回", recall_by_alias(clean, steps[-1][1])))
    steps.append(("上位词补全", expand_ambiguity_keywords(clean, steps[-1][1])))
    steps.append(("同组收敛", restrict_same_group(clean, steps[-1][1])))
    for name, cands in steps:
        print("    %-8s %s" % (name, _fmt(cands)))

    # ---------- 3. 歧义 + 权限 ----------
    nav = check_ambiguity_and_permission(steps[-1][1], role)
    print("\n[3] 导航判定：%s" % nav.get("status"))
    if nav.get("target"):
        print("    目标页：%s（%s）" % (nav["target"].get("page_name"), nav["target"].get("page_key")))
    for opt in (nav.get("options") or []):
        print("    候选：%s（%s）" % (opt.get("page_name"), opt.get("page_key")))

    # ---------- 4. 检索 ----------
    print("\n[4] 知识检索")
    cov = lexical_index.coverage(query)
    print("    语料覆盖率 %.2f，未收录词 %s" % (cov["ratio"], cov["oov"] or "无"))
    bm25 = lexical_index.bm25_scores(query)
    for cid, sc in sorted(bm25.items(), key=lambda x: -x[1])[:3]:
        chunk = rag_service._chunk_map[cid]
        print("    BM25 %-10s %6.2f  %s" % (cid, sc, chunk["section_path"]))

    res = rag_service.rag_search(query, role)
    if res["rejected"]:
        print("    门控：三票全低，判定语料未覆盖该问题 → 拒答")
    print("    命中块：%s" % (res["chunk_ids"] or "无"))
    for h in (res["hits"] or [])[:3]:
        print("      %-10s %.3f  %s" % (h["chunk_id"], h.get("score") or 0, h["meta"].get("section_path", "")))
    print("    作答：%s" % (res["answer"][:120] or "（空，调用方走兜底话术）"))
    print("=" * 72)


def main() -> int:
    ap = argparse.ArgumentParser(description="打印一句话的完整处理链路")
    ap.add_argument("query")
    ap.add_argument("-r", "--role", default="读者")
    args = ap.parse_args()
    explain(args.query, args.role)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())