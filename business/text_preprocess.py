import json
import re

with open("data/entity.json","r",encoding="utf-8") as f:
    entity_map = json.load(f)

# 替换规则 = 标准词（原样保留）+ 变体（替换为标准词），统一按长度降序做最长匹配。
# 标准词必须参与匹配，否则"打开图书预约"里的"预约"会被当成变体，
# 替换后变成"打开图书图书预约"。
# 用一次正则扫描替换，替换结果不再参与后续匹配，避免套娃。
_rules = []
for _std, _variants in entity_map.items():
    if _std:
        _rules.append((_std, _std))
    for _var in _variants:
        if _var and _var != _std:
            _rules.append((_var, _std))
_rules.sort(key=lambda pair: -len(pair[0]))

_entity_pattern = re.compile("|".join(re.escape(k) for k, _ in _rules)) if _rules else None
_entity_mapping = dict(_rules)


def preprocess(text: str) -> str:
    """
    文本预处理：去除特殊符号、实体同义词/错字替换，返回清洗后文本
    """
    if not text:
        return ""
    #清除非中文、字母、数字符号
    text = re.sub(r"[^\u4e00-\u9fa5a-zA-Z0-9]","", text)
    #同义词替换，把ASR识别错误词修正为标准业务词（单次扫描，最长匹配，不重复替换）
    if _entity_pattern is not None:
        text = _entity_pattern.sub(lambda m: _entity_mapping[m.group(0)], text)
    return text.strip()


if __name__ == "__main__":
    print(preprocess("打开预约借书！"))

