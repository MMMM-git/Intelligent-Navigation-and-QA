import json
import re
import yaml
import requests

# 加载配置
with open("config/local.yaml", "r", encoding="utf-8") as f:
    cfg = yaml.safe_load(f)

# 加载意图白名单
with open("data/intent.json", "r", encoding="utf-8") as f:
    intent_list = json.load(f)

# intent_id -> page_key，用于补齐/纠正模型返回的页面标识
intent_page_map = {item["intent_id"]: item["page_key"] for item in intent_list}

OLLAMA_URL = f"{cfg['ollama']['host']}/api/generate"
MODEL_NAME = cfg["ollama"]["model_name"]

SYSTEM_PROMPT_TEMPLATE = """你是图书馆APP的导航意图识别器，唯一任务是把用户的一句话映射成下面意图清单中的一个或多个候选，只输出JSON。

【意图清单】
{intent_list_json}

【字段说明】
- intent_id / page_key：必须原样取自清单，禁止编造或改写。
- confidence：0~1 的小数，表示该意图与用户说法的匹配程度。
- conflict_group：易混淆意图组，同组页面功能相近；空字符串表示不与其他意图混淆。

【判定规则（按顺序执行）】
1. 别名优先：用户说法命中某意图的 alias 或 page_name 时选该意图。
2. 最长别名优先：多个 alias 同时被包含时，取被包含的最长 alias 对应意图。
   例："打开研讨间预约"命中"研讨间预约"，而不是"预约"。
3. 组级歧义（优先于规则 6）：用户只说到某 conflict_group 的组级、上位说法，未指明具体页面时，必须输出该组内所有意图，confidence 均不低于 0.85，用于触发二次选择。
   例："预约"要同时输出图书预约、座位预约、研讨间预约三个意图（同属 G1_预约）。
   若用户说出组内某页面的完整名称（如"图书预约"），只输出该页面。
4. 指代不明：输入只有"那个页面""这个功能""刚才那个"等指代，且没有明确业务词时，candidates 返回空数组，禁止猜测。
5. 无关内容：与图书馆业务无关（吃饭、天气、闲聊等）返回空数组。
6. 单一答案优先（硬约束）：除规则 3 的组级歧义外，只输出最匹配的 1 个意图。
   不同 conflict_group 的意图绝不允许同时输出；同一组内没有歧义时也只输出 1 个。
   例："打开续借申请，顺便告诉我能续几次"只输出续借申请，不要附带逾期处理。
7. 置信度校准：明确命中给 0.90~0.98；语义相近但不确定给 0.60~0.85；完全不相关则不要输出该意图。

【输出格式】
只输出一行严格 JSON，不要 markdown 代码块，不要任何解释：
{"candidates":[{"intent_id":"...","page_key":"...","confidence":0.95}]}
无匹配时输出：{"candidates":[]}

【示例】

用户指令：续借还能办几次
{"candidates":[{"intent_id":"NAV_BORROW_RENEW","page_key":"borrow_renew","confidence":0.96}]}
用户指令：捡到别人丢的读者证怎么弄
{"candidates":[{"intent_id":"NAV_READER_CARD_LOST","page_key":"reader_card_lost","confidence":0.95}]}
用户指令：研讨间能约多久
{"candidates":[{"intent_id":"NAV_SPACE_ROOM","page_key":"space_room","confidence":0.95}]}
用户指令：打印机卡纸了
{"candidates":[{"intent_id":"NAV_DEVICE_REPAIR","page_key":"device_repair","confidence":0.95}]}
用户指令：打开那个页面
{"candidates":[]}
用户指令：今天食堂吃什么
{"candidates":[]}
"""

SYSTEM_PROMPT = SYSTEM_PROMPT_TEMPLATE.replace(
    "{intent_list_json}", json.dumps(intent_list, ensure_ascii=False)
)


def _normalize_candidates(candidates) -> list:
    """
    统一成 [{intent_id, page_key, confidence}]：
    - 模型只给字符串（如 ["navigate_root_home"]）时补全 page_key
    - 缺 page_key 或 page_key 不合法时用意图表补齐，避免模型编造页面
    - 丢弃无法识别的脏数据
    """
    if not isinstance(candidates, list):
        return []

    normalized = []
    for item in candidates:
        if isinstance(item, str):
            intent_id = item.strip()
            page_key = intent_page_map.get(intent_id)
            if not page_key:
                continue
            normalized.append({"intent_id": intent_id, "page_key": page_key, "confidence": 1.0})
            continue

        if not isinstance(item, dict):
            continue

        intent_id = item.get("intent_id")
        if not isinstance(intent_id, str):
            continue
        page_key = intent_page_map.get(intent_id, item.get("page_key"))
        try:
            confidence = float(item.get("confidence", 0.0))
        except (TypeError, ValueError):
            confidence = 0.0
        normalized.append({"intent_id": intent_id, "page_key": page_key, "confidence": confidence})
    return normalized


def predict_intent(clean_query: str, history_summary: str = "") -> list:
    user_content = f"用户指令：{clean_query}\n历史上下文参考（仅用于理解指代）：{history_summary}"
    prompt = (
        f"<|im_start|>system\n{SYSTEM_PROMPT}<|im_end|>\n"
        f"<|im_start|>user\n{user_content}<|im_end|>\n"
        f"<|im_start|>assistant\n"
    )

    # 打印调试信息（不打完整提示词，避免把意图清单刷满控制台）
    print(f"===== NLU 请求 =====")
    print(user_content)

    payload = {
        "model": MODEL_NAME,
        "prompt": prompt,
        "temperature": cfg["temperature"],
        "top_p": cfg["top_p"],
        "stream": False,
        # 强制模型返回 JSON，避免被 markdown 代码块或多余文字污染
        "format": "json"
    }

    try:
        # 提示词变长后首次推理会更慢，超时放宽到 60 秒
        resp = requests.post(OLLAMA_URL, json=payload, timeout=60)
        resp.raise_for_status()
        raw_text = resp.json()["response"].strip()
        print("===== 模型原始返回 =====")
        print(raw_text)
    except Exception as e:
        print("===== 请求 Ollama 异常 =====", e)
        return []

    match = re.search(r"\[.*\]|\{.*\}", raw_text, re.DOTALL)
    if not match:
        print("===== 正则没有匹配到 JSON =====")
        return []
    try:
        data = json.loads(match.group(0))
        if isinstance(data, list):
            # 模型直接返回数组的情况，兼容
            candidates = data
        elif isinstance(data, dict):
            candidates = data.get("candidates", [])
        else:
            candidates = []
        candidates = _normalize_candidates(candidates)
        print("===== 解析得到候选意图 =====")
        print(candidates)
        return candidates
    except json.JSONDecodeError as e:
        print("===== JSON 解析失败 =====", e)
        return []


if __name__ == "__main__":
    res = predict_intent("打开图书预约", "")
    print("模型返回候选：", res)
