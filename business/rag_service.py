# -*- coding: utf-8 -*-
"""知识问答：混合检索（向量 + BM25）→ 覆盖率门控 → 抽取式作答。

链路：
    问句 ─┬─> embedding 召回 top_k*over_fetch ─┐
          └─> BM25 召回 top_k*over_fetch ──────┴─> 并集
              -> 角色权限过滤 -> 混合打分 -> 摘要块降权
              -> 覆盖率门控（答不了就拒答）-> 阈值截断
              -> 相对分数截取上下文 -> 拼接原句 + 引用

设计取舍：
1. 答案用「抽取式」而不是让大模型复述条款。
   规章条款一个字都不能被改写，抽取式零幻觉；需要口语化表达时再叠 LLM 润色。
2. 两路召回各有盲区，所以取并集而不是串行重排：
   向量擅长口语改写（"书丢了咋赔"），BM25 擅长专有名词和条款编号；
   并集能让任一路的强命中不被另一路漏召回拖累。
3. 权限过滤放在召回之后、用 Python 做。
   Chroma 的 metadata 只接受标量，roles 是 list 存不进去；而且"数组包含"没有可靠算子。
   37 条切块全量过滤的代价可以忽略，还能避免越权块抢占 top_k 名额。
4. 检索失败绝不让接口 500 —— 导航链路必须还能用。
"""
import json
import os

import yaml

# 向量库是可选的：没有安装 chromadb 时，检索退化为纯 BM25（lexical_index），
# 问答与导航功能都不受影响。这样部署到不允许装二进制的环境、或者只想快速验证
# 链路的机器上，项目仍然能完整跑起来。
try:
    import chromadb
except ImportError:
    chromadb = None

from adapter.embedding_adapter import embed_query
from business import lexical_index

with open("config/local.yaml", "r", encoding="utf-8") as f:
    cfg = yaml.safe_load(f)

QA = cfg.get("qa") or {}
VS = QA.get("vector_store") or {}
RT = QA.get("retrieval") or {}
ANSWER = QA.get("answer") or {}

_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
_CHUNKS_PATH = os.path.join(_DATA_DIR, "chunks.jsonl")


def _load_chunks() -> list:
    """切块很小（37 条），常驻内存：既做页面兜底，也做入库一致性自检。"""
    if not os.path.exists(_CHUNKS_PATH):
        return []
    with open(_CHUNKS_PATH, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


_chunks = _load_chunks()
_chunk_map = {c["chunk_id"]: c for c in _chunks}
# 词法索引与切块同源，进程启动即建好（37 条，毫秒级）
lexical_index.build(_chunks)

_client = None
_col = None


def _get_collection():
    """懒加载向量库。库还没建、或依赖没装时返回 None，由调用方降级。"""
    global _client, _col
    if _col is not None:
        return _col
    if chromadb is None:
        return None
    _client = chromadb.PersistentClient(path=VS.get("persist_dir", "data/vector_store"))
    _col = _client.get_or_create_collection(
        VS.get("collection", "lib_regs"), metadata={"hnsw:space": "cosine"}
    )
    return _col


def _meta_of(chunk: dict) -> dict:
    """把 chunks.jsonl 的 list 字段压成和 Chroma metadata 一样的字符串结构，
    保证两条召回路径（向量库 / 词法索引）拿到的 meta 可以混用。"""
    return {
        "doc_id": chunk.get("doc_id", ""),
        "doc_title": chunk.get("doc_title", ""),
        "section_key": chunk.get("section_key", ""),
        "section_path": chunk.get("section_path", ""),
        "page_keys": ",".join(chunk.get("page_keys") or []),
        "roles": "|".join(chunk.get("roles") or []),
        "keywords": ",".join(chunk.get("keywords") or []),
        "is_summary": int(bool(chunk.get("is_summary"))),
        "char_len": int(chunk.get("char_len", len(chunk.get("text", "")))),
    }


def _role_ok(meta: dict, role: str) -> bool:
    """roles 为空 = 公共块（文档摘要），所有角色可见。

    系统管理员是平台超管，页面权限覆盖全部 29 个功能（见 data/permission.json），
    但条款的 roles 是按岗位标的（馆员/读者），不写超管。
    这里对超管直接放行，否则超管问"逾期处理怎么用"只能拿到文档摘要。
    """
    if role and role in (RT.get("super_roles") or []):
        return True
    roles = [r for r in (meta.get("roles") or "").split("|") if r]
    return not roles or not role or role in roles


def _dense_hits(query: str, fetch: int) -> dict:
    """向量召回，返回 {chunk_id: {"text","meta","dense"}}。

    enable_dense=False 时直接返回空，走纯 BM25。
    这不是"兜底补丁"而是刻意的开关：演示仓不随附向量模型（bge-small 约 90MB），
    没下模型的机器上 embed_query 会去连 huggingface 并重试到超时，
    让每次问答都卡一分多钟。默认关掉，谁要混合检索自己开 + 下模型。
    """
    if not RT.get("enable_dense", True):
        return {}
    col = _get_collection()
    if col is None:
        return {}
    res = col.query(
        query_embeddings=[embed_query(query)],
        n_results=fetch,
        include=["documents", "metadatas", "distances"],
    )
    out = {}
    for cid, text, meta, dist in zip(
        res["ids"][0], res["documents"][0], res["metadatas"][0], res["distances"][0]
    ):
        out[cid] = {"text": text, "meta": meta, "dense": 1.0 - float(dist)}  # cosine distance -> 相似度
    return out


def retrieve(query: str, role: str = "", top_k: int = None, gate: bool = True) -> list:
    """混合召回 + 过滤 + 排序，返回 [{chunk_id, text, meta, score}]。"""
    return retrieve_with_flag(query, role, top_k, gate)[0]


def retrieve_with_flag(query: str, role: str = "", top_k: int = None, gate: bool = True) -> tuple:
    """返回 (hits, gate_rejected)。

    gate_rejected=True 表示"文档明确不覆盖这个问题"。
    调用方拿到这个信号后不能再拿导航目标页面的条款兜底，
    否则用户问"办护照怎么申请"会收到一段"逾期处理"的条款。
    """
    if not _chunks:
        return [], False

    n = int(top_k or RT.get("top_k", 5))
    over = int(RT.get("over_fetch", 3))
    threshold = float(RT.get("score_threshold", 0.3))
    penalty = float(RT.get("summary_penalty", 0.12))
    w_dense = float(RT.get("dense_weight", 0.65))
    w_lex = float(RT.get("lexical_weight", 0.35))
    fetch = max(n * over, 10)

    # ---------- 两路召回：先拿向量结果，它同时充当门控的第二判据 ----------
    cand = dict(_dense_hits(query, fetch))
    max_dense = max((v["dense"] for v in cand.values()), default=0.0)
    # BM25 分提前算：门控第三票要用它的 top1 做取样块，见下
    lex = lexical_index.bm25_scores(query)

    # 门控三票：语料覆盖率 / 语义相似度 / 条款正文命中率。
    # 词面不覆盖 ≠ 答不了："书到期了还能再续一次吗" 里
    # "到期/再续一次"都是语料未收录的口语表达（覆盖率 0.42），但条款命中率够，该答；
    # 而"办护照要什么材料"覆盖率 0.00、命中率 0.00，三票全低，
    # 是真的没这块业务。任一票达标就放行，宁可多答一段也别把能答的拒掉。
    if gate:
        cov = lexical_index.coverage(query)
        min_cov = float(RT.get("min_coverage", 0.50))
        rescue = float(RT.get("rescue_dense_score", 0.62))
        min_ev = float(RT.get("min_evidence", 0.25))

        # 第三票的取样块：有向量结果就用向量 top1，否则退回 BM25 top1。
        # 早版本只看向量，关掉 dense 后这一票恒为 0，门控退化成"只看覆盖率"，
        # 于是"办读者证要交多少押金"这种 BM25 明明排第一、只差覆盖率 0.39 的问题被误拒。
        if cand:
            top_cid = max(cand.items(), key=lambda x: x[1]["dense"])[0]
        else:
            top_cid = max(lex.items(), key=lambda x: x[1])[0] if lex else None
        ev = lexical_index.evidence(query, _chunk_map[top_cid]["text"]) if top_cid else 0.0

        if cov["ratio"] < min_cov and max_dense < rescue and ev < min_ev:
            print(
                f"===== RAG 门控拒答：覆盖率 {cov['ratio']:.2f} / 语义分 {max_dense:.2f} / "
                f"条款命中率 {ev:.2f} 均低于门槛，语料未收录 {cov['oov']} ====="
            )
            return [], True

    for cid, _ in sorted(lex.items(), key=lambda x: -x[1])[:fetch]:
        if cid not in cand:
            chunk = _chunk_map.get(cid)
            if chunk:
                cand[cid] = {"text": chunk["text"], "meta": _meta_of(chunk), "dense": 0.0}
    if not cand:
        return [], False

    lex_max = max(lex.values()) if lex else 0.0

    hits = []
    for cid, item in cand.items():
        meta = item["meta"]
        if RT.get("filter_by_role", True) and not _role_ok(meta, role):
            continue
        lex_score = (lex.get(cid, 0.0) / lex_max) if lex_max else 0.0
        score = w_dense * item["dense"] + w_lex * lex_score
        if meta.get("is_summary"):
            score -= penalty  # 摘要块是全文目录，信息密度低，压分避免挤掉具体条款
        if score < threshold:
            continue
        hits.append({"chunk_id": cid, "text": item["text"], "meta": meta, "score": score})

    hits.sort(key=lambda x: x["score"], reverse=True)
    return hits[:n], False


def _chunks_by_page(page_key: str) -> list:
    """按页面反查条款，处理"那这个怎么用"这类指代问法。"""
    hit = [c for c in _chunks if page_key in (c.get("page_keys") or [])]
    hit.sort(key=lambda c: bool(c.get("is_summary")))
    return [
        {
            "chunk_id": c["chunk_id"],
            "text": c["text"],
            "meta": _meta_of(c),
            "score": None,
        }
        for c in hit
    ]


def _cite(hit: dict) -> str:
    m = hit["meta"]
    return f"{hit['chunk_id']}《{m.get('doc_title', '')}》{m.get('section_path', '')}"


def _pick_context(hits: list) -> list:
    """从命中里挑出真正要拼进答案的块。

    两条收敛规则：
    - 摘要块不参与拼答案：它是整篇文档的目录，混进答案会读成"背书目录"。
      只有一条具体条款都没命中时，才退回用摘要。
    - 相对分数截断：只保留分数不低于 top1 * ratio 的块，
      避免把一个勉强过线的弱相关条款拼在答案末尾。
    """
    max_n = int(RT.get("max_context_chunks", 3))
    specific = [h for h in hits if not h["meta"].get("is_summary")]
    pool = specific or hits
    if not pool:
        return []

    top = pool[0]["score"]
    if top is None:  # _chunks_by_page 的兜底路径，没有可比分数
        return pool[:max_n]
    ratio = float(ANSWER.get("context_score_ratio", 0.8))
    return [h for h in pool if h["score"] >= top * ratio][:max_n]


def _compose(hits: list) -> str:
    """抽取式拼接：原句照搬，只做必要的去句号处理，末尾附条款编号。"""
    ctx = _pick_context(hits)
    if not ctx:
        return ""
    body = "；".join(h["text"].rstrip("。；") for h in ctx) + "。"
    if not ANSWER.get("cite_chunk_id", True):
        return body
    return f"{body}（依据：{'；'.join(_cite(h) for h in ctx)}）"


def rag_search(query: str, role: str = "", fallback_page_key: str = None) -> dict:
    """对外唯一入口。

    返回 {answer, page_key, chunk_ids, hits}
    answer 为空字符串表示未检索到，调用方走兜底话术。
    """
    if not QA.get("enable", True) or not (query or "").strip():
        return {"answer": "", "page_key": None, "chunk_ids": [], "hits": [], "rejected": False}

    rejected = False
    try:
        hits, gate_rejected = retrieve_with_flag(query, role)
        rejected = gate_rejected
        # 页面兜底只服务"指代问法"："那这个怎么用" 这种句子通篇没有业务实词，
        # 覆盖率天然为 0、必然被门控拒，但恰恰最需要拿当前页面的条款补答案。
        # 判据是"语料未收录词是否为空"：纯指代没有未收录词，
        # 而"办护照怎么申请"带着语料里不存在的"护照/申请"，不能用兜底。
        pure_deixis = not lexical_index.coverage(query)["oov"]
        if not hits and fallback_page_key and (not gate_rejected or pure_deixis):
            hits = _chunks_by_page(fallback_page_key)[: int(RT.get("max_context_chunks", 3))]
    except Exception as e:  # 模型缺失 / 库未建 / 依赖没装
        print("===== RAG 检索异常，降级为空答案 =====", repr(e))
        return {"answer": "", "page_key": None, "chunk_ids": [], "hits": [], "rejected": False}

    if not hits:
        return {"answer": "", "page_key": None, "chunk_ids": [], "hits": [], "rejected": rejected}

    ctx = _pick_context(hits)
    if not ctx:
        return {"answer": "", "page_key": None, "chunk_ids": [], "hits": [], "rejected": rejected}

    page_keys = [p for p in (ctx[0]["meta"].get("page_keys") or "").split(",") if p]
    return {
        "answer": _compose(hits),
        "page_key": page_keys[0] if page_keys else None,
        "chunk_ids": [h["chunk_id"] for h in ctx],
        "hits": hits,
        "rejected": False,
    }


if __name__ == "__main__":
    for q in ["图书借期是多少天", "书丢了咋整", "校外能查数据库吗", "今天天气怎么样"]:
        r = rag_search(q, role="馆员")
        print(f"\n问：{q}\n答：{r['answer'][:120] or '（未检索到）'}\n块：{r['chunk_ids']}")

