# -*- coding: utf-8 -*-
"""词法索引：BM25 打分 + 查询词覆盖率。

为什么需要这一层（纯向量检索不够用）：

1. 排序信号单一。bge-small 对"续借申请""逾期处理"这类同领域条款的余弦
   区分度很小，而 BM25 对"索书号""条码号"这种专有名词、编号很敏感，
   两路融合能明显改善 top1。

2. 更关键的是"能不能答"的判断。语料里根本没有"办护照""送快递"，
   但向量模型照样给 0.5 以上的相似度（业务都属图书馆服务），阈值怎么调都
   会二选一。BM25 天然表达"这个词在本语料里到底出没出现过"，
   于是用 IDF 加权的查询词覆盖率做门控：覆盖不到就老实说没检索到。

停用词与长度规则是经验值：只保留长度 >= 2 且不在停用词表的词。
单字（"书""证"）噪声太大，在 32 条切块的小语料里 IDF 会失真。
"""
import math
import threading

from business.chunk_text import embed_text

# 口语问句里的高频虚词/疑问词，留着会稀释覆盖率，也会污染 BM25
_STOPWORDS = set(
    """的 了 是 在 有 和 与 及 或 我 你 他 她 它 们 这 那 个 些
    怎么 怎样 如何 什么 哪些 哪里 哪个 多少 多久 多大 几次 一下 请问 请 帮 帮忙
    吗 呢 吧 啊 呀 要 需要 能 可以 可 会 应该 得 地 就 都 还 也 又 再
    为啥 为什么 是否 是不是 有没有 能不能 可不可以 怎么办 怎么样
    关于 有关 以及 一个 这样 那样 这个 那个""".split()
)

_lock = threading.Lock()
_jieba = None

_chunk_ids = []
_docs = []          # 每个切块的分词结果
_df = {}            # 词 -> 文档频次
_n = 0
_avgdl = 0.0
_max_idf = 0.0
_ready = False

# BM25 参数：k1 控制词频饱和，b 控制文档长度归一化力度
K1 = 1.5
B = 0.75


def _lazy_jieba():
    global _jieba
    if _jieba is None:
        import jieba
        jieba.setLogLevel(20)  # 屏蔽 "Building prefix dict" 之类的加载日志
        _jieba = jieba
    return _jieba


def tokenize(text: str) -> list:
    """业务实词切分：去停用词、去单字。"""
    jb = _lazy_jieba()
    return [w for w in jb.cut(text or "") if w.strip() and len(w) > 1 and w not in _STOPWORDS]


def build(chunks: list) -> None:
    """用切块列表建索引。幂等，重复调用会全量重建。"""
    global _chunk_ids, _docs, _df, _n, _avgdl, _max_idf, _ready

    with _lock:
        _chunk_ids = [c["chunk_id"] for c in chunks]
        # 与向量编码用同一份增强文本，保证两路召回看到的是同样的切块语义
        _docs = [tokenize(embed_text(c)) for c in chunks]
        _n = len(_docs)
        _df = {}
        for d in _docs:
            for w in set(d):
                _df[w] = _df.get(w, 0) + 1
        _avgdl = (sum(len(d) for d in _docs) / _n) if _n else 0.0
        # 未登录词的 IDF 上界：df=0 代入 BM25 公式的结果
        _max_idf = math.log(1 + (_n + 0.5) / 0.5) if _n else 1.0
        _ready = True


def ensure_built(chunks: list) -> None:
    if not _ready:
        build(chunks)


def is_ready() -> bool:
    return _ready


def _idf(word: str) -> float:
    df = _df.get(word, 0)
    return math.log(1 + (_n - df + 0.5) / (df + 0.5))


def bm25_scores(query: str) -> dict:
    """返回 {chunk_id: bm25 原始分}，只包含分数 > 0 的切块。"""
    if not _ready:
        return {}
    qt = tokenize(query)
    if not qt or not _n:
        return {}

    out = {}
    for i, doc in enumerate(_docs):
        if not doc:
            continue
        tf = {}
        for w in doc:
            tf[w] = tf.get(w, 0) + 1
        s = 0.0
        dl = len(doc)
        for w in qt:
            f = tf.get(w, 0)
            if not f:
                continue
            s += _idf(w) * f * (K1 + 1) / (f + K1 * (1 - B + B * dl / _avgdl))
        if s > 0:
            out[_chunk_ids[i]] = s
    return out


def coverage(query: str) -> dict:
    """查询词覆盖率：query 实词里有多少（按 IDF 加权）在语料中出现过。

    返回 {ratio, oov}：ratio 越高说明这个问题越可能被文档覆盖；
    oov 是语料里没出现过的词，排查"为什么拒答"时直接看它。
    """
    if not _ready:
        return {"ratio": 0.0, "oov": []}
    words = tokenize(query)
    if not words:
        return {"ratio": 0.0, "oov": []}

    total = hit = 0.0
    oov = []
    for w in words:
        if w in _df:
            total += _idf(w)
            hit += _idf(w)
        else:
            total += _max_idf
            oov.append(w)
    return {"ratio": (hit / total) if total else 0.0, "oov": oov}


def evidence(query: str, text: str) -> float:
    """查询实词在【指定条款正文】里的命中比例（IDF 加权）。

    与 coverage 的区别：coverage 看"整个语料有没有这个词"，
    evidence 看"我准备拿来回答案的这一条，到底有没有讲到"。

    这是门控的第三票，专门处理 coverage 和语义分都分不开的情况：
    "归还的图书多久重新上架"（该答）与"办护照要什么材料"（不该答）
    在覆盖率、语义分上几乎一样，但前者的"上架"实实在在出现在
    《馆藏维护与图书加工》条款里，后者一个实词都没落在命中的条款上。
    """
    words = tokenize(query)
    if not words or not text:
        return 0.0

    total = hit = 0.0
    for w in words:
        idf = _idf(w) if w in _df else _max_idf
        total += idf
        if w in text:
            hit += idf
    return (hit / total) if total else 0.0