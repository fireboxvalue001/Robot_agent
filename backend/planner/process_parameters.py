"""Typed parameters with evidence checks shared by configured workflows."""
import math
import re
from decimal import Decimal


def duration_matches(text, spec, token=None):
    """Normalize only explicitly configured units; preserve the source evidence."""
    units = spec["source_units"]
    names = "|".join(re.escape(u) for u in sorted(units, key=len, reverse=True))
    amount = re.escape(token) if token is not None else r"-?\d+(?:\.\d+)?"
    pattern = rf"(?<![\d.])({amount})\s*({names})(?![A-Za-z])"
    return [(float(Decimal(m[1]) * Decimal(str(units[m[2].lower()]))), m)
            for m in re.finditer(pattern, text, re.I)]


def parameter_value(value, spec):
    kind = spec.get("type", "number")
    if kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("必须为有限数值")
        if "minimum" in spec and value < spec["minimum"] or "maximum" in spec and value > spec["maximum"]:
            raise ValueError("数值超出该参数的合法范围")
        if spec.get("integer") and int(value) != value:
            raise ValueError("必须为整数")
    elif kind == "boolean":
        if type(value) is not bool:
            raise ValueError("必须为是或否")
    elif kind == "string":
        if not isinstance(value, str) or not value.strip() or len(value) > spec.get("maxLength", 300):
            raise ValueError("必须为非空且长度合法的文字")
    else:
        raise ValueError("不支持的参数类型")
    if "enum" in spec and value not in spec["enum"]:
        raise ValueError("必须从指定选项中选择")
    return value


def parse_explicit(text, specs):
    values, conflicts = {}, []
    for name, spec in specs.items():
        prefix = re.escape(spec["label"]) + r"\s*[:：=]\s*"
        kind = spec.get("type", "number")
        suffix = re.escape(spec.get("unit", ""))
        if kind == "number":
            if spec.get("source_units") and spec.get("natural_duration"):
                anchors = "|".join(re.escape(a) for a in [spec["label"], *spec.get("anchors", [])])
                contexts = list(re.finditer(rf"(?:{anchors})(?:时长|时间)?\s*[:：=]?\s*(-?\d+(?:\.\d+)?\s*[A-Za-z\u4e00-\u9fff]+)", text, re.I))
                pairs = [(v, m) for m in contexts for v, _ in duration_matches(m[1], spec)]
                matches = [m for _, m in pairs]
                parsed = [(v, m[0]) for v, m in pairs]
            else:
                matches = list(re.finditer(prefix + r"(-?\d+(?:\.\d+)?)\s*" + suffix + r"(?![A-Za-z])", text, re.I))
                parsed = [(float(m[1]), m[0]) for m in matches]
        else:
            content_pattern = r"([^\r\n；;]+)" if spec.get("allow_sentence_punctuation") else r"([^\r\n；;。]+)"
            matches = list(re.finditer(prefix + content_pattern, text))
            parsed = [(m[1].strip(), m[0]) for m in matches]
            if kind == "boolean":
                choices = {"是": True, "否": False, "true": True, "false": False}
                parsed = [(choices.get(v.lower(), v), q) for v, q in parsed]
        if len({str(v) for v, _ in parsed}) > 1:
            conflicts.append(f"{spec['label']}出现不同数值或内容，请修改原文消除冲突")
        elif parsed:
            value, quote = parsed[0]
            source = "draft_default" if text[:matches[0].start()].endswith("【草案默认值】") else "user_text"
            values[name] = {"value": value, "quote": quote, "source": source}
    return values, conflicts


def verify_model_binding(key, binding, spec, text, explicit):
    if not isinstance(binding, dict) or set(binding) != {"value", "quote", "token"}:
        raise ValueError("模型返回了未知参数或缺少来源")
    quote, token, value = binding["quote"], binding["token"], binding["value"]
    if not isinstance(quote, str) or not quote or quote not in text or not isinstance(token, str) or not token:
        raise ValueError("模型参数没有可核验的原文来源")
    parameter_value(value, spec)
    kind = spec.get("type", "number")
    if kind == "number":
        if spec.get("source_units"):
            amounts = duration_matches(quote, spec, token)
            if not re.fullmatch(r"-?\d+(?:\.\d+)?", token) or not amounts or any(v != value for v, _ in amounts):
                raise ValueError("模型参数数值或单位与原文不一致")
        elif not re.fullmatch(r"-?\d+(?:\.\d+)?", token) or float(token) != value or not re.search(
            rf"(?<![\d.]){re.escape(token)}\s*{re.escape(spec.get('unit', ''))}(?![A-Za-z])", quote, re.I
        ):
            raise ValueError("模型参数数值或单位与原文不一致")
    elif kind == "string" and (token != value or token not in quote):
        raise ValueError("模型文字参数与原文不一致")
    elif kind == "boolean" and ({"是": True, "否": False, "true": True, "false": False}.get(token.lower()) is not value or token not in quote):
        raise ValueError("模型确认值与原文不一致")
    if not any(word.lower() in quote.lower() for word in (spec.get("anchors") or [spec["label"]])):
        raise ValueError("模型参数缺少所属阶段的证据")
    if key in explicit and explicit[key]["value"] != value:
        raise ValueError("模型参数与明确字段冲突")
    if key in explicit and explicit[key].get("source") == "draft_default":
        return explicit[key]
    return {"value": value, "source": "user_text", "quote": quote}
