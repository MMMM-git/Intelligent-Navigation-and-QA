import json
import re
import yaml
from difflib import SequenceMatcher

with open("config/local.yaml","r",encoding="utf-8") as f:
    cfg = yaml.safe_load(f)

with open("data/intent.json","r",encoding="utf-8") as f:
    intent_all = json.load(f)

#全部合法intent_id集合，白名单校验
valid_intent_ids = {item["intent_id"] for item in intent_all}
#intent_id -> 意图定义，用于补全候选
intent_map = {item["intent_id"]: item for item in intent_all}

# 组级歧义关键词表
keyword_map = cfg.get("ambiguity_keywords") or {}

# 去掉“打开/跳转”等动词后剩下的核心说法
_LEADING_VERBS = ("帮我打开", "帮忙打开", "打开", "跳转至", "跳转到", "跳转", "前往", "进入", "切换到", "回到", "去")

# 组级歧义匹配时额外剥离的口语前缀（长前缀优先）
# 只用于 expand_ambiguity_keywords，避免影响 anchor_candidates 的子串判断
_AMB_PREFIXES = ("查一下", "查一查", "查询", "看一看", "看看", "看下", "查", "看", "办")

# 疑问句标志：带这些说法的句子是在问“怎么用”，不是在说“帮我打开”
_QUESTION_MARKERS = (
    "怎么用", "如何用", "怎么使用", "如何使用", "怎么操作", "如何操作",
    "适用什么", "适用于什么", "什么场景", "要审什么", "审什么", "需要什么",
    "有哪些", "是什么", "为什么", "能做什么", "怎么办理", "如何办理",
    "怎么办", "什么条件", "怎么查", "如何查", "怎么申请", "如何申请",
)


def filter_candidates(raw_candidates: list) -> list:
    """
    1.过滤置信度低于歧义阈值的候选
    2.过滤intent_id不在白名单（拦截模型编造意图，抑制幻觉）
    3.按照置信度从高到低排序返回
    """
    if not isinstance(raw_candidates, list):
        return []

    output = []
    for cand in raw_candidates:
        #模型偶尔返回字符串或非结构体，直接跳过，避免脏数据导致接口 500
        if not isinstance(cand, dict):
            print("非法候选，已跳过：", repr(cand))
            continue

        iid = cand.get("intent_id")
        try:
            conf = float(cand.get("confidence", 0.0))
        except (TypeError, ValueError):
            continue

        if iid not in valid_intent_ids:
            continue
        if conf < cfg["score_threshold_ambiguity"]:
            continue

        output.append({**cand, "confidence": conf})
    output.sort(key=lambda x: x["confidence"], reverse=True)
    return output


def _normalize(text: str) -> str:
    return re.sub(r"[^\u4e00-\u9fa5a-zA-Z0-9]", "", text or "").lower()


def _lcs_len(a: str, b: str) -> int:
    return SequenceMatcher(None, a, b).find_longest_match(0, len(a), 0, len(b)).size


# 别名索引：[(归一化别名, intent_id)]，用于模型漏召回时的字面兜底
_alias_index = []
for _item in intent_all:
    _seen = set()
    for _name in _item.get("alias") or []:
        _norm = _normalize(_name)
        # 少于 3 字的是“对时”“打卡”这类泛词，兜底召回容易误伤，不纳入索引
        if len(_norm) >= 3 and _norm not in _seen:
            _seen.add(_norm)
            _alias_index.append((_norm, _item["intent_id"]))


def recall_by_alias(clean_query: str, candidates: list) -> list:
    """字面召回兜底：模型一个候选都没给出时，按别名表最长匹配补一个。

    anchor_candidates 只能丢幻觉、不能补漏。qwen2.5:1.5b 对“我要办考勤管理”
    这类标准说法也常给出无关意图，被锚定丢弃后就成了“未识别”。
    这里按“用户原话里出现了哪个别名”补齐，只取最长的那一组；
    只有多个同长别名同时命中才返回多个，交给歧义流程让用户选。
    """
    if candidates:
        return candidates
    if _is_question_query(clean_query):
        return candidates

    q = _normalize(clean_query)
    best_len = 0
    best_ids = []
    for alias, intent_id in _alias_index:
        if alias in q:
            if len(alias) > best_len:
                best_len, best_ids = len(alias), [intent_id]
            elif len(alias) == best_len and intent_id not in best_ids:
                best_ids.append(intent_id)

    if not best_ids:
        return candidates

    score = float(cfg.get("alias_recall_score", 0.92))
    recalled = [
        {"intent_id": iid, "page_key": intent_map[iid]["page_key"], "confidence": score}
        for iid in best_ids
        if iid in intent_map
    ]
    print(f"===== 字面召回补齐：{[c['intent_id'] for c in recalled]}（命中别名长度 {best_len}）=====")
    return recalled


def anchor_candidates(clean_query: str, candidates: list) -> list:
    """字面锚定：模型给出的意图必须能在用户原话里找到字面依据。

    小模型（qwen2.5:1.5b）的置信度校准很差，对完全不相关的问题也会给 0.95+：
    "办护照怎么申请" 被映射成"逾期处理"（0.95），
    "书丢了咋赔" 同样被塞一个逾期意图。置信度阈值拦不住这种幻觉。

    判据（满足其一即放行）：
    1. 查询与某别名的【最长公共子串 >= 3 字】——覆盖"打开逾期处理"这类正常说法；
    2. 去掉"打开/跳转"等动词后的核心说法，是某别名的子串或被别名包含
       ——覆盖"帮我打开公告"（别名"公示公告"）这种简称。
    两条都不满足，说明直觉上就"没提这个功能"，丢弃。

    用 data/test_cases.json 的 165 条导航用例回归：仅 2 条依赖规则 2 兜住，
    其余全部 >= 4 字公共子串，误杀率 0。
    """
    q = _normalize(clean_query)
    if len(q) < 2 or not candidates:
        return candidates

    core = _normalize(_strip_verbs(clean_query))
    kept = []
    for cand in candidates:
        item = intent_map.get(cand.get("intent_id")) or {}
        names = [n for n in (item.get("alias") or []) if n]
        if item.get("intent_desc"):
            names.append(item["intent_desc"])

        anchored = False
        for name in names:
            al = _normalize(name)
            if not al:
                continue
            if _lcs_len(q, al) >= 3 or (len(core) >= 2 and (core in al or al in core)):
                anchored = True
                break

        if anchored:
            kept.append(cand)
        else:
            print(f"===== 意图无字面依据，已丢弃：{cand.get('intent_id')}（query={clean_query}）=====")
    return kept


def restrict_same_group(clean_query: str, candidates: list) -> list:
    """
    歧义只允许发生在同一 conflict_group 内。
    模型偶尔会跨组塞入弱相关候选（如"续借怎么弄"附带"逾期处理"），
    这里只保留与第一名同组的候选；组级关键词扩展的结果本身同组，不受影响。
    """
    if len(candidates) <= 1:
        return candidates

    top_group = intent_map.get(candidates[0].get("intent_id"), {}).get("conflict_group", "") or ""

    kept = []
    for cand in candidates:
        # 组级关键词补齐的候选是业务上明确要一起展示的，不能按模型候选的同组规则砍掉
        if cand.get("source") == "ambiguity_keyword":
            kept.append(cand)
            continue
        group = intent_map.get(cand.get("intent_id"), {}).get("conflict_group", "") or ""
        if group == top_group:
            kept.append(cand)
    return kept


def _strip_verbs(text: str) -> str:
    text = re.sub(r"[^\u4e00-\u9fa5a-zA-Z0-9]", "", text or "")
    for verb in _LEADING_VERBS:
        if text.startswith(verb):
            return text[len(verb):]
    return text


def _has_open_verb(text: str) -> bool:
    """是否以“打开/进入/跳转”这类明确导航动词开头。"""
    t = re.sub(r"[^\u4e00-\u9fa5a-zA-Z0-9]", "", text or "")
    return any(t.startswith(v) and len(t) > len(v) for v in _LEADING_VERBS)


def _amb_core(text: str) -> str:
    """组级歧义用的核心说法：先剥导航动词，再剥“查/看”这类口语前缀。

    只在前缀剥掉后正好命中关键词表时才采用，避免把"逾期处理"剥成"处理"这类误伤。
    """
    core = _strip_verbs(text)
    if core in keyword_map:
        return core
    for prefix in _AMB_PREFIXES:
        if core.startswith(prefix) and len(core) > len(prefix):
            rest = core[len(prefix):]
            if rest in keyword_map:
                return rest
    return core


def suppress_interrogative(clean_query: str, candidates: list) -> list:
    """疑问句抑制：带“怎么用/适用什么场景/要审什么”的问句是在问知识，不是下导航指令。

    小模型会把这些问句也映射成导航意图，导致用户想听解释却收到“是否跳转”的确认。
    句首已经带了“打开/进入”等明确动词的不抑制（"打开逾期处理怎么用"仍算导航）。
    """
    if _is_question_query(clean_query):
        print("===== 疑问句抑制导航意图 =====")
        return []
    return candidates


def _is_question_query(clean_query: str) -> bool:
    q = re.sub(r"[^\u4e00-\u9fa5a-zA-Z0-9]", "", clean_query or "")
    if _has_open_verb(q):
        return False
    return any(marker in q for marker in _QUESTION_MARKERS)


def expand_ambiguity_keywords(clean_query: str, candidates: list) -> list:
    """
    组级歧义兜底：用户只说了上位词（如"预约""设备"），模型却只给了一个意图时，
    按 config.ambiguity_keywords 补齐同组候选，交给歧义确认流程让用户选。

    两种说法不扩展，直接走直达：
    1. 去掉动词后与关键词完全相等才算组级说法，所以"图书预约模块"不会被当成上位词；
    2. 带了“打开/进入”等明确动词，且核心说法正好是某个页面的正式名称时，
       说明用户已经指名道姓（"打开图书预约"就是要打开那个页面），不再要求二次选择。
    """
    core = _amb_core(clean_query)
    if core not in keyword_map:
        return candidates
    # 带了“打开/进入/帮我打开”这类明确导航动词，说明用户已经在指路，不再要求二次选择；
    # 只有裸说上位词（"设备""查预约""续借"）才走歧义确认。
    if _has_open_verb(clean_query):
        return candidates

    exist_ids = {c.get("intent_id") for c in candidates}
    expanded = list(candidates)
    for intent_id in keyword_map[core]:
        if intent_id in exist_ids or intent_id not in intent_map:
            continue
        item = intent_map[intent_id]
        expanded.append({
            "intent_id": intent_id,
            "page_key": item["page_key"],
            "confidence": cfg.get("ambiguity_keyword_score", 0.9),
            # 打标：这批候选由组级关键词补齐，restrict_same_group 不能按同组规则砍掉
            "source": "ambiguity_keyword",
        })

    expanded.sort(key=lambda x: x["confidence"], reverse=True)
    return expanded


