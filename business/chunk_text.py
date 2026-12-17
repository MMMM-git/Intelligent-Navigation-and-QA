# -*- coding: utf-8 -*-
"""切块的「检索表示」：决定一条切块以什么文本参与向量编码和 BM25 建库。

为什么不直接用正文：
    正文第一句往往是"适用于……环节""办理流程为……"，
    章节名和关键词里的业务名反而缺失。比如「1.2 借阅期限与续借」这一节，
    正文只有"续借后总借期不超过 90 天"，用户问"书能续几次"，
    只编码正文就召不回来，反而被"逾期处理"的罚金条款抢走。

所以编码文本 = 文档标题 + 章节路径 + 关键词 + 正文；
返回给用户、拼进答案的仍然是原始正文，两者不混。
"""


def embed_text(chunk: dict) -> str:
    """返回用于编码 / 词法索引的增强文本。"""
    parts = []

    title = (chunk.get("doc_title") or "").strip()
    if title:
        parts.append(title)

    section = (chunk.get("section_path") or "").replace(" > ", " ").strip()
    if section:
        parts.append(section)

    keywords = chunk.get("keywords") or []
    if keywords:
        parts.append("关键词：" + "、".join(keywords))

    body = (chunk.get("text") or "").strip()
    if body:
        parts.append(body)

    return "。".join(p for p in parts if p)