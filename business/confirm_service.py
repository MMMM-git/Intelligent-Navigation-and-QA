"""页面跳转二次确认：待确认上下文、确认/拒绝回复识别、超时判断。"""
import json
import re
import time

import yaml

with open("config/local.yaml", "r", encoding="utf-8") as f:
    cfg = yaml.safe_load(f)

CONFIRM_CFG = cfg.get("confirm", {})

# 确认类型：nav=直接导航指令，faq_jump=知识问答后引导跳转
KIND_NAV = "nav"
KIND_FAQ_JUMP = "faq_jump"

# 明确的“确认”开头词：出现即以确认为准，不再当作新指令
_CONFIRM_PREFIX = ("确认", "确定", "是的", "好的", "好", "可以", "是")
# 明显是“新的一次导航请求”的动词
_NAV_VERBS = ("打开", "跳转", "前往", "进入", "去", "回到", "切换到")


def _load_target_phrases() -> set:
    """收集页面名与意图别名，用于识别“这句话其实是一个新的跳转指令”。"""
    phrases = set()
    with open("data/route.json", "r", encoding="utf-8") as f:
        for item in json.load(f):
            phrases.add(item["page_name"])
    with open("data/intent.json", "r", encoding="utf-8") as f:
        for item in json.load(f):
            for alias in item.get("alias", []):
                phrases.add(alias)
    # 只保留长度>=2、且不含括号补充说明的词，减少误判
    cleaned = set()
    for p in phrases:
        p = re.sub(r"[（(].*?[)）]", "", p).strip()
        p = _normalize(p)
        if len(p) >= 2:
            cleaned.add(p)
    return cleaned


def _normalize(text: str) -> str:
    """去标点、去空格、统一小写，避免“确认。”这类输入匹配失败。"""
    return re.sub(r"[^\u4e00-\u9fa5a-zA-Z]", "", text or "").lower()


_TARGET_PHRASES = _load_target_phrases()


def _match_words(text_norm: str, words: list) -> bool:
    """
    匹配关键词。多字词按包含匹配（“好的呀”命中“好的”）；
    单字词只做全等匹配，避免“去”在多字输入里产生误判。
    """
    for word in sorted({_normalize(w) for w in words if _normalize(w)}, key=len, reverse=True):
        if len(word) == 1:
            if text_norm == word:
                return True
        elif word in text_norm:
            return True
    return False


def _is_new_nav_command(text_norm: str) -> bool:
    """
    判断是否是一个带明确目标页面的新跳转指令（如"打开逾期处理"）。
    这种情况不能当成对上一次跳转的确认，否则会跳错页面。
    """
    if not any(v in text_norm for v in _NAV_VERBS):
        return False
    return any(p in text_norm for p in _TARGET_PHRASES)


def classify_confirm_reply(text: str) -> str:
    """
    判断用户在待确认状态下这句输入是什么意图。
    :return: "confirm" 确认跳转 / "deny" 拒绝跳转 / "other" 其他内容（视为新问题）
    顺序：拒绝 > 明确的确认开头 > 新的跳转指令 > 确认词
    """
    text_norm = _normalize(text)
    if not text_norm:
        return "other"

    # 拒绝优先判断，防止“不要”“不用”被确词误判
    if _match_words(text_norm, CONFIRM_CFG.get("deny_words", [])):
        return "deny"

    # "确认打开图书预约"这类，开头即确认，直接认确认
    if text_norm.startswith(_CONFIRM_PREFIX):
        return "confirm"

    # "打开逾期处理"这类是新的跳转请求，交给后续 NLU 重新识别
    if _is_new_nav_command(text_norm):
        return "other"

    if _match_words(text_norm, CONFIRM_CFG.get("confirm_words", [])):
        return "confirm"
    return "other"


def build_pending(kind: str, page_key: str, page_name: str, intent_id=None) -> dict:
    """构造一条待确认记录，带创建时间与过期时间。"""
    now = time.time()
    return {
        "kind": kind,
        "page_key": page_key,
        "page_name": page_name,
        "intent_id": intent_id,
        "created_at": now,
        "expire_at": now + float(CONFIRM_CFG.get("expire_seconds", 60)),
    }


def is_expired(pending: dict) -> bool:
    """待确认是否已超过有效期。"""
    if not pending:
        return True
    return time.time() >= float(pending.get("expire_at", 0))


def remaining_seconds(pending: dict) -> int:
    """剩余有效秒数，已过期返回 0。"""
    if not pending:
        return 0
    return max(0, int(float(pending.get("expire_at", 0)) - time.time()))


def build_prompt(pending: dict) -> str:
    """按确认类型生成询问文案。"""
    template = CONFIRM_CFG.get("prompt_faq_jump" if pending["kind"] == KIND_FAQ_JUMP else "prompt_nav", "")
    return template.format(page_name=pending["page_name"])
