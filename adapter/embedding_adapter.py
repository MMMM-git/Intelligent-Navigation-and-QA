"""embedding 模型适配器。

职责单一：把文本编码成向量。不关心向量存哪里、检索怎么做。

设计要点：
1. 懒加载 + 单例 —— SentenceTransformer 首次加载约 1~3 秒、占内存几百 MB，
   不能每个请求都重建；进程内只加载一次。
2. 重依赖延迟导入 —— sentence_transformers / torch 在函数内导入，
   没装依赖时项目其它功能（导航）仍能正常启动。
3. 维度自检 —— 配置写 dim=512 却加载了 1024 维模型时立刻报错，
   而不是等入库后检索结果莫名其妙。
"""
import threading

import yaml

with open("config/local.yaml", "r", encoding="utf-8") as f:
    cfg = yaml.safe_load(f)

_EMB = (cfg.get("qa") or {}).get("embedding") or {}

_model = None
_lock = threading.Lock()


def get_model():
    """返回进程内唯一的 SentenceTransformer 实例。"""
    global _model
    if _model is not None:
        return _model

    with _lock:
        if _model is not None:  # double-checked locking，避免并发重复加载
            return _model

        from sentence_transformers import SentenceTransformer

        model_path = _EMB.get("model_path", "models/bge-small-zh-v1.5")
        _model = SentenceTransformer(model_path, device=_EMB.get("device", "cpu"))

        # sentence-transformers 6.x 把方法改名成 get_embedding_dimension，旧名仍可用
        if hasattr(_model, "get_embedding_dimension"):
            real_dim = _model.get_embedding_dimension()
        else:
            real_dim = _model.get_sentence_embedding_dimension()
        expect_dim = int(_EMB.get("dim") or real_dim)
        if real_dim != expect_dim:
            _model = None
            raise ValueError(
                f"embedding 模型维度 {real_dim} 与 config.qa.embedding.dim={expect_dim} 不一致；"
                f"请改配置后重跑 tools/build_index.py"
            )
    return _model


def embed_texts(texts: list) -> list:
    """批量编码文档块，返回 list[list[float]]。"""
    if not texts:
        return []
    model = get_model()
    vecs = model.encode(
        texts,
        batch_size=int(_EMB.get("batch_size", 32)),
        normalize_embeddings=bool(_EMB.get("normalize", True)),
        show_progress_bar=False,
    )
    return vecs.tolist()


def embed_query(query: str) -> list:
    """编码用户问句。

    bge 系列的检索约定：passage（文档块）不加前缀，query（问句）加指令前缀。
    漏掉这一步，"书丢了咋赔" 这类口语问句的召回会明显下降。
    """
    instruction = _EMB.get("query_instruction") or ""
    return embed_texts([instruction + (query or "")])[0]


if __name__ == "__main__":
    vecs = embed_texts(["读者证遗失后如何补办", "研讨间可以预约多久"])
    print("条数:", len(vecs), "维度:", len(vecs[0]))
    q = embed_query("书丢了咋赔")
    print("query 维度:", len(q))


