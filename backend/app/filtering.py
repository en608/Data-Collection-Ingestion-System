"""Deterministic, conservative checks on fetched evidence, never search promises.

Language detection covers Chinese/English prose only. Fenced/indented/inline code
and URL targets are excluded; ASCII text needs common English words, so an
arbitrary Latin-script document is not silently declared English. This is a
heuristic, not general language identification. Unknown evidence remains pending
when a specific language, date window, or material type was requested.
"""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import re
from typing import Literal

from .content import classify, clean_content, prose_for_detection, quality_notes, relevance


RULE_VERSION = "material-v1"
_MIN_RELEVANCE = 0.08
AssessmentStage = Literal["capture", "edit", "submit", "parsed"]

_WINDOW_DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}
_ENGLISH_WORDS = {
    "the", "and", "this", "that", "with", "from", "for", "are", "was", "were", "is", "of", "to",
    "in", "on", "as", "an", "it", "be", "by", "or", "not", "which", "can", "will", "you", "your",
    "we", "our", "their", "these", "when", "into", "how", "have", "has", "should", "using", "each",
}


def _language(text: str) -> tuple[str, dict]:
    prose = prose_for_detection(text)
    chinese = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]", prose))
    latin = len(re.findall(r"[A-Za-z]", prose))
    other = sum(char.isalpha() and not re.match(r"[A-Za-z\u3400-\u4dbf\u4e00-\u9fff]", char)
                for char in prose)
    total = chinese + latin + other
    words = re.findall(r"\b[a-zA-Z]+\b", prose.lower())
    common_words = [word for word in words if word in _ENGLISH_WORDS]
    english_evidence = len(words) >= 10 and len(common_words) >= 4 and len(set(common_words)) >= 3
    chinese_ratio = chinese / max(total, 1)
    latin_ratio = latin / max(total, 1)
    evidence = {"chinese_chars": chinese, "latin_chars": latin, "other_letters": other,
                "chinese_ratio": round(chinese_ratio, 3), "english_function_words": len(common_words),
                "method": "zh-en-prose-heuristic-v1"}
    if total < 30 or other / max(total, 1) > 0.15:
        detected = "unknown"
    elif chinese >= 20 and chinese_ratio >= 0.65:
        detected = "zh"
    elif chinese >= 20 and chinese_ratio >= 0.2 and latin_ratio >= 0.2 and english_evidence:
        detected = "mixed"
    elif latin >= 80 and latin_ratio >= 0.9 and chinese < 20 and english_evidence:
        detected = "en"
    else:
        detected = "unknown"
    return detected, evidence


def _parse_date(value) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        value = value.strip()
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            try:
                parsed = parsedate_to_datetime(value)
            except (TypeError, ValueError, OverflowError):
                return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def _date_check(published_at, requested: str, reference_at=None) -> dict:
    now = datetime.now(timezone.utc)
    parsed = _parse_date(published_at)
    result = {"requested": requested or "all", "published_at": parsed.isoformat() if parsed else None,
              "checked_at": now.isoformat(), "status": "passed", "reason": "未限制发表时间"}
    if published_at and parsed is None:
        result.update(status="pending", reason="发表时间格式无法验证，不能以抓取时间替代")
        return result
    if parsed is not None and parsed > now:
        result.update(status="pending", reason="发表时间在未来，需核实来源时间")
        return result
    if requested in {"", "all"}:
        return result
    if requested not in _WINDOW_DAYS:
        result.update(status="pending", reason="时间范围参数未知，未放行")
        return result
    reference = _parse_date(reference_at) if reference_at is not None else now
    if reference is None:
        result.update(status="pending", reason="原收集任务时间无效，无法核实发表时间范围")
        return result
    cutoff = reference - timedelta(days=_WINDOW_DAYS[requested])
    result['reference_at'] = reference.isoformat()
    result["cutoff"] = cutoff.isoformat()
    if parsed is None:
        result.update(status="pending", reason="缺少可信发表时间，无法确认符合所选时间范围")
    elif parsed > reference:
        result.update(status="rejected", reason="发表时间晚于此次收集任务的时间范围")
    elif parsed < cutoff:
        result.update(status="rejected", reason=f"发表时间早于最近 {_WINDOW_DAYS[requested]} 天的范围")
    else:
        result.update(reason="发表时间符合所选 UTC 时间范围")
    return result


def _relevance_check(topic: str | None, title: str, text: str, stage: AssessmentStage) -> dict:
    if not topic:
        return {"status": "pending", "reason": "缺少原收集主题，无法核验正文相关性"}
    if not text:
        return {"status": "pending", "reason": "缺少可核验正文，解析后再判断与主题的关联。"}
    score = relevance(topic, title + " " + text)
    result = {"score": score, "threshold": _MIN_RELEVANCE, "status": "passed",
              "reason": "标题和正文与收集主题的关键词关联通过核验"}
    if score < _MIN_RELEVANCE:
        if stage == "parsed":
            result.update(status="pending", reason="解析正文与收集主题关联不足，未开放问答")
        else:
            result.update(status="rejected", reason="正文与主题的关键词关联较弱，已从合格资料中排除")
    return result


def assess_material(content: str, title: str, url: str, request: dict, published_at=None,
                    extraction_status: str = "available", declared_type: str | None = None, *,
                    stage: AssessmentStage = "capture", check_relevance: bool | None = None) -> dict:
    """Return auditable checks; pending material never counts toward the target.

    declared_type is an explicit human classification supplied only by review
    APIs. Search metadata/model guesses must never be passed as declared_type.
    A human type choice does not bypass language, date or extraction checks.
    """
    text = clean_content(content or "")
    detected_language, language_evidence = _language(text)
    inferred_type = classify(text, url)
    known_types = {"article", "paper", "technical", "faq", "table"}
    manually_classified = declared_type in known_types
    content_type = declared_type if manually_classified else inferred_type
    notes = []
    requested_language = request.get("language", "all") or "all"
    language_result = {"requested": requested_language, "detected": detected_language,
                       "status": "passed", "reason": "未限制资料语言", **language_evidence}
    if requested_language not in {"zh", "en", "all"}:
        language_result.update(status="pending", reason="语言参数未知，未放行")
    elif requested_language != "all":
        if detected_language in {"mixed", "unknown"}:
            language_result.update(status="pending", reason="正文语言混合或证据不足，需人工核实所选语言")
        elif detected_language != requested_language:
            language_result.update(status="rejected", reason="正文主要语言与所选语言不符")
        else:
            language_result.update(reason="正文符合所选语言的保守比例规则（仅识别中英文）")

    requested_type = request.get("material_type", "all") or "all"
    type_result = {"requested": requested_type, "detected": content_type, "declared": declared_type,
                   "inferred": inferred_type, "classification_source": "manual" if manually_classified else "rules",
                   "status": "passed", "reason": "未限制资料类型，按正文结构选择解析器"}
    if declared_type is not None and not manually_classified:
        type_result.update(status="pending", reason="人工声明类型无效，未放行")
    elif requested_type not in {"all", *known_types}:
        type_result.update(status="pending", reason="资料类型参数未知，未放行")
    elif requested_type != "all":
        if content_type == "unknown":
            type_result.update(status="pending", reason="正文结构不足以确认所选资料类型")
        elif content_type != requested_type:
            type_result.update(status="rejected", reason="资料确认类型与所选类型不符" if manually_classified else "正文结构与所选资料类型不符")
        else:
            type_result.update(reason="人工确认类型符合所选资料类型" if manually_classified else "正文结构符合所选资料类型")
    elif manually_classified:
        type_result.update(reason="使用用户人工确认的资料类型")
    parser_id = {"paper": "paper", "technical": "manual"}.get(content_type, "general")
    if content_type == "faq":
        prefix = "用户已确认问答类型" if manually_classified else "已识别成对问答"
        notes.append(prefix + "；首版未验证目标版本 Q&A 文件格式，使用 General 保留原文，不自动改写为 QA")
    elif content_type == "unknown":
        notes.append("资料结构无法确定，使用 General；指定类型的收集任务需人工核实")

    body_issues = quality_notes(text)
    extraction_result = {"status": "passed", "reason": "已有可核验正文"}
    if extraction_status != "available" or not text:
        extraction_result.update(status="pending", reason="原文件已保留，正文尚待解析，不能计为合格资料")
    elif body_issues:
        blocked = any("乱码" in item or "验证" in item for item in body_issues)
        extraction_result.update(status="rejected" if blocked else "pending", reason="；".join(body_issues))
    filters = {"language": language_result, "time_range": _date_check(published_at, request.get("time_range") or "all", request.get('requested_at')),
               "type": type_result, "extraction": extraction_result}
    # Standalone checks may omit a topic. Live stages require a verifiable
    # original topic, even if an old collection lost that field.
    if check_relevance is None:
        check_relevance = "topic" in request
    if check_relevance:
        filters["relevance"] = _relevance_check(request.get("topic"), title, text, stage)
    for result in filters.values():
        if result["status"] != "passed":
            notes.append(result["reason"])
    statuses = {result["status"] for result in filters.values()}
    status = "rejected" if "rejected" in statuses else "pending" if "pending" in statuses else "eligible"
    filters["policy"] = {"rule_version": RULE_VERSION, "stage": stage, "requested_at": request.get("requested_at"),
                         "evidence": "chunks" if stage == "parsed" else "source"}
    return {"quality_status": status, "detected_language": detected_language, "content_type": content_type,
            "parser_id": parser_id, "quality_notes": list(dict.fromkeys(notes)), "filter_results": filters}
