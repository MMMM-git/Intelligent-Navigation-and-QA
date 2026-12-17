# -*- coding: utf-8 -*-
"""从 data/docs/*.md 重建 data/chunks.jsonl（检索语料）。

这个脚本只依赖标准库 + jieba，不碰任何业务代码，作用是让语料「可复现」：
别人 clone 下来能看清每个 chunk 是怎么从 markdown 切出来的、关键词怎么来的。

切块粒度 = 一个二级标题一节。规章类文档天然按条款组织，按节切的好处是
检索命中的就是一条完整规则，不需要再做跨块拼接；坏处是一节太长会稀释
向量表达，本项目语料单节都在 300 字以内，没触发这个问题。

用法：
    python tools/build_chunks.py                 # 重写 data/chunks.jsonl
    python tools/build_chunks.py --dry-run       # 只打印统计，不落盘
"""
import argparse
import json
import os
import re
import sys

import jieba
import jieba.analyse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")

# "## 1.2 借阅期限与续借"
SECTION_RE = re.compile(r"^##[ \t]+(\d+\.\d+)[ \t]+(.+?)[ \t]*$", re.M)
# 一级标题是文档标题，与 docs_index.json 的 doc_title 一致
TITLE_RE = re.compile(r"^#[ \t]+(.+?)[ \t]*$", re.M)
SECTION_NO_RE = re.compile(r"^\d+(\.\d+)*\.?$")

KEYWORD_TOP_K = 8


def load_json(name):
    with open(os.path.join(DATA_DIR, name), "r", encoding="utf-8") as f:
        return json.load(f)


def read_text(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def split_sections(markdown_text):
    """把 markdown 按二级标题切成 [(section_key, section_title, body_char)]。"""
    matches = list(SECTION_RE.finditer(markdown_text))
    sections = []
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(markdown_text)
        body = markdown_text[start:end].strip()
        if body:
            sections.append((m.group(1).strip(), m.group(2).strip(), body))
    return sections


def extract_keywords(text, top_k=KEYWORD_TOP_K):
    """jieba 的 TF-IDF 关键词，用于拼进 embed_text 提升专有名词召回。

    TF-IDF 会把 "1.1" "2.3" 这类章节号排到前面，它们在每一节都出现、
    对区分度没有任何贡献，直接按"纯数字/章节号"过滤掉。
    """
    tags = jieba.analyse.extract_tags(text, topK=top_k * 2)
    keep = []
    for t in tags:
        t = t.strip()
        if len(t) <= 1:
            continue
        if SECTION_NO_RE.match(t):
            continue
        keep.append(t)
        if len(keep) >= top_k:
            break
    return keep


def build(docs_index, route_map):
    chunks = []
    for doc in docs_index:
        doc_id = doc["doc_id"]
        doc_title = doc["doc_title"]
        doc_category = doc.get("category", "")
        md_path = os.path.join(DATA_DIR, doc["file"].replace("/", os.sep))
        markdown_text = read_text(md_path)

        section_pages = doc.get("section_pages") or {}
        section_roles = doc.get("section_roles") or {}

        # ---- 1. 文档概览块：让"这本书讲什么"这类问题也有东西可召回 ----
        section_titles = doc.get("sections") or [
            "{0} {1}".format(k, t) for k, t, _ in split_sections(markdown_text)
        ]
        summary_text = "《{0}》共 {1} 节，内容包括：{2}。".format(
            doc_title, len(section_titles), "；".join(section_titles)
        )
        chunks.append({
            "chunk_id": "{0}-000".format(doc_id),
            "doc_id": doc_id,
            "doc_title": doc_title,
            "doc_category": doc_category,
            "chapter": "",
            "section_key": "0",
            "section_title": "文档概览",
            "section_path": doc_title,
            "text": summary_text,
            "char_len": len(summary_text),
            "page_keys": [],
            "page_names": [],
            "roles": [],
            "keywords": extract_keywords(summary_text),
            "is_summary": True,
        })

        # ---- 2. 正文块：一节一块 ----
        for key, title, body in split_sections(markdown_text):
            page_keys = section_pages.get(key, [])
            page_names = [route_map[p]["page_name"] for p in page_keys if p in route_map]
            chunks.append({
                # chunk_id 用章节号去点，例如 2.1 -> DOC02-21，
                # 好处是肉眼就能从 id 反推回条款位置，排查检索结果快。
                "chunk_id": "{0}-{1}".format(doc_id, key.replace(".", "")),
                "doc_id": doc_id,
                "doc_title": doc_title,
                "doc_category": doc_category,
                "chapter": doc_title,
                "section_key": key,
                "section_title": title,
                "section_path": "{0} > {1} {2}".format(doc_title, key, title),
                "text": body,
                "char_len": len(body),
                "page_keys": page_keys,
                "page_names": page_names,
                "roles": section_roles.get(key, []),
                # 关键词只从正文抽：标题里的词（如"借阅与续借规则"）每节都在，
                # 抽进来会让所有节的向量都朝同一个方向偏，反而削弱区分度。
                "keywords": extract_keywords(body),
                "is_summary": False,
            })
    return chunks


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写文件")
    parser.add_argument("--out", default=os.path.join(DATA_DIR, "chunks.jsonl"))
    args = parser.parse_args()

    docs_index = load_json("docs_index.json")
    route_map = {r["page_key"]: r for r in load_json("route.json")}

    chunks = build(docs_index, route_map)
    body_n = sum(1 for c in chunks if not c["is_summary"])
    total_chars = sum(c["char_len"] for c in chunks)
    print("文档 {0} 篇 / 正文块 {1} / 概览块 {2} / 总字数 {3}".format(
        len(docs_index), body_n, len(chunks) - body_n, total_chars))

    if args.dry_run:
        return
    with open(args.out, "w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    print("已写入 {0}".format(args.out))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()