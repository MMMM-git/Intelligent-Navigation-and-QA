from typing import Dict, List

session_cache: Dict[str, dict] = {}


def get_session(session_id: str) -> dict:
    """获取会话，不存在自动初始化会话结构"""
    if session_id not in session_cache:
        session_cache[session_id] = {
            "history": [],
            "pending_ambiguity": False,
            "ambiguity_candidates": [],
            # 页面跳转二次确认：待确认上下文（kind/page_key/page_name/expire_at）
            "pending_confirm": None
        }
    return session_cache[session_id]


def save_turn(session_id: str, user_query: str, intent_candidates: List):
    """保存一轮对话；最多保留最近3轮，防止上下文膨胀"""
    sess = get_session(session_id)
    sess["history"].append({"user": user_query, "candidates": intent_candidates})
    if len(sess["history"]) > 3:
        sess["history"] = sess["history"][-3:]


def set_pending_ambiguity(session_id: str, candidates: List):
    """标记会话进入歧义待确认状态，保存歧义候选列表"""
    sess = get_session(session_id)
    sess["pending_ambiguity"] = True
    sess["ambiguity_candidates"] = candidates


def clear_pending_ambiguity(session_id: str):
    """清除会话歧义标记"""
    sess = get_session(session_id)
    sess["pending_ambiguity"] = False
    sess["ambiguity_candidates"] = []


def set_pending_confirm(session_id: str, pending: dict):
    """标记会话进入“等待用户二次确认跳转”状态"""
    sess = get_session(session_id)
    sess["pending_confirm"] = pending


def get_pending_confirm(session_id: str):
    """读取待确认的跳转上下文，没有则返回 None"""
    return get_session(session_id).get("pending_confirm")


def clear_pending_confirm(session_id: str):
    """清除待确认的跳转上下文（确认、拒绝、超时、改问其他问题时调用）"""
    get_session(session_id)["pending_confirm"] = None