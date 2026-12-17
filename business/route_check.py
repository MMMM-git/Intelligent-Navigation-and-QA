import json
import yaml

with open("config/local.yaml","r",encoding="utf-8") as f:
    cfg = yaml.safe_load(f)

with open("data/permission.json","r",encoding="utf-8") as f:
    perm_map = json.load(f)

with open("data/route.json","r",encoding="utf-8") as f:
    route_list = json.load(f)

with open("data/intent.json","r",encoding="utf-8") as f:
    intent_all = json.load(f)

valid_page_keys = {r["page_key"] for r in route_list}
route_map = {r["page_key"]: r for r in route_list}
# intent_id -> page_key，用于纠正模型编造的 page_key
intent_page_map = {i["intent_id"]: i["page_key"] for i in intent_all}


def get_page(page_key: str):
    """按 page_key 取页面元信息，不存在返回 None"""
    return route_map.get(page_key)


def page_name(page_key: str) -> str:
    """page_key 转页面中文名；查不到时回退为 page_key 本身"""
    item = route_map.get(page_key)
    return item["page_name"] if item else page_key


def can_voice_jump(page_key: str) -> bool:
    """该页面是否允许语音/文本跳转"""
    item = route_map.get(page_key)
    return bool(item and item.get("can_voice_jump"))


def has_permission(role: str, page_key: str) -> bool:
    """角色是否有目标页面访问权限；权限校验关闭时一律放行"""
    if not cfg["enable_permission_check"]:
        return True
    return page_key in perm_map.get(role, [])


def check_ambiguity_and_permission(candidates: list, role: str):
    """
    :param candidates:经过nlu过滤后的候选意图列表
    :param role: 当前登录角色
    :return dict: status:ok/ambiguity/forbidden/none
    """
    if not candidates:
        return {"status":"none","target":None,"options":[],"msg":"无匹配意图"}

    #高于主阈值的高分候选
    high_score_list = [c for c in candidates if c["confidence"] >= cfg["score_threshold_main"]]

    #多条高分 → 歧义状态
    if len(high_score_list) > 1 and cfg["enable_ambiguity_confirm"]:
        return {"status":"ambiguity","target":None,"options":high_score_list,"msg":"存在多个匹配，请选择"}

    target_item = high_score_list[0] if high_score_list else candidates[0]
    #page_key 以意图白名单为准，避免模型给出不存在的页面
    pk = intent_page_map.get(target_item.get("intent_id"), target_item.get("page_key"))

    if pk not in valid_page_keys:
        return {"status":"none","target":None,"options":[],"msg":"意图未配置对应页面"}

    target_item = dict(target_item, page_key=pk)

    #权限校验
    if not has_permission(role, pk):
        return {"status":"forbidden","target":target_item,"options":[],"msg":"无权限访问该页面"}

    return {"status":"ok","target":target_item,"options":[],"msg":"校验通过"}


def resolve_choice(choice_str: str, ambiguity_candidates: list):
    """
    用户输入：第一个、第二个、第三个；解析索引，返回对应候选；匹配失败返回None
    """
    mapping = {
        "第一个":0,
        "第二个":1,
        "第三个":2
    }
    idx = mapping.get(choice_str)
    if idx is not None and 0 <= idx < len(ambiguity_candidates):
        return ambiguity_candidates[idx]
    return None