from datetime import datetime, timedelta, timezone

import pytest

from app.content import classify, fingerprint, qa_pair_count
from app.filtering import assess_material


CHINESE = ("检索增强生成会先从知识库寻找相关证据，再根据证据组织答案。"
           "每条答案需要对应真实来源，不能使用未审核资料作为依据。"
           "资料收集后需要检查正文是否完整，保留标题、发表时间和原文链接。"
           "用户选中的资料才能进入知识库，遇到资料不足时应该明确说明。") * 2
ENGLISH = ("The system retrieves evidence from the knowledge base before it generates an answer. "
           "Each source should be checked and stored with its original title and publication date. "
           "When the documents do not contain the answer, the system should explain what is missing. ") * 2


def assess(content=CHINESE, **kwargs):
    request = kwargs.pop("request", {"language": "all", "material_type": "all"})
    return assess_material(content, "标题不能替代正文", "https://example.com/source.pdf", request, **kwargs)


@pytest.mark.parametrize("content,requested,expected,detected", [
    (CHINESE, "zh", "eligible", "zh"),
    (CHINESE, "en", "rejected", "zh"),
    (ENGLISH, "en", "eligible", "en"),
    (ENGLISH, "zh", "rejected", "en"),
    ("Это русский текст и он не является английским языком. " * 20, "en", "pending", "unknown"),
    ("Ceci est une description française contenant des informations détaillées. " * 20, "en", "pending", "unknown"),
])
def test_language_checks_actual_prose(content, requested, expected, detected):
    result = assess(content, request={"language": requested})
    assert result["detected_language"] == detected
    assert result["quality_status"] == expected


def test_code_links_and_inline_code_do_not_turn_chinese_into_english():
    code = "const result = the_data.map(item => item.value);\n" * 100
    text = CHINESE + "\n```javascript\n" + code + "```\n" + "`the and this are code`\n" * 10
    text += "\n[来源](https://example.com/" + "english" * 100 + ")"
    result = assess(text, request={"language": "zh"})
    assert result["detected_language"] == "zh"
    assert result["quality_status"] == "eligible"


def test_mixed_language_requires_review_for_specific_language():
    result = assess(CHINESE * 2 + ENGLISH, request={"language": "zh"})
    assert result["detected_language"] == "mixed"
    assert result["quality_status"] == "pending"


@pytest.mark.parametrize("window,days", [("day", 1), ("week", 7), ("month", 30), ("year", 365)])
def test_date_windows_check_publication_date(window, days):
    now = datetime.now(timezone.utc)
    inside = assess(published_at=(now - timedelta(days=days, hours=-1)).isoformat(), request={"time_range": window})
    outside = assess(published_at=(now - timedelta(days=days, hours=1)).isoformat(), request={"time_range": window})
    assert inside["quality_status"] == "eligible"
    assert outside["quality_status"] == "rejected"
    assert outside["filter_results"]["time_range"]["status"] == "rejected"


@pytest.mark.parametrize("date", [None, "not-a-date", "2099-01-01"])
def test_unknown_invalid_and_future_dates_do_not_pass_time_filter(date):
    result = assess(published_at=date, request={"time_range": "year"})
    assert result["quality_status"] == "pending"


def test_timezone_conversion_and_no_window():
    shanghai = timezone(timedelta(hours=8))
    published = (datetime.now(shanghai) - timedelta(hours=2)).isoformat()
    result = assess(published_at=published, request={"time_range": "day"})
    assert result["quality_status"] == "eligible"
    assert result["filter_results"]["time_range"]["published_at"].endswith("+00:00")
    assert assess(published_at=None)["quality_status"] == "eligible"
    assert assess(published_at="2099-01-01")["quality_status"] == "pending"


def test_pdf_extension_does_not_make_article_a_paper():
    result = assess(request={"material_type": "paper"})
    assert result["content_type"] == "article"
    assert result["parser_id"] == "general"
    assert result["quality_status"] == "rejected"


def test_manual_type_confirmation_resolves_unknown_type_without_bypassing_other_filters():
    unstructured = "检索知识" * 60
    reviewed = assess(unstructured, declared_type="paper", request={"material_type": "paper", "language": "zh"})
    assert reviewed["quality_status"] == "eligible"
    assert reviewed["content_type"] == "paper"
    assert reviewed["parser_id"] == "paper"
    assert reviewed["filter_results"]["type"]["classification_source"] == "manual"
    assert reviewed["filter_results"]["type"]["inferred"] == "unknown"
    assert assess(unstructured, declared_type="paper", request={"material_type": "technical"})["quality_status"] == "rejected"
    assert assess(unstructured, declared_type="paper", request={"language": "en"})["quality_status"] == "rejected"
    assert assess(unstructured, declared_type="paper", request={"time_range": "week"})["quality_status"] == "pending"
    assert assess("", declared_type="paper", extraction_status="pending")["quality_status"] == "pending"


def test_invalid_manual_type_is_not_silently_accepted():
    result = assess(declared_type="application/pdf")
    assert result["quality_status"] == "pending"
    assert result["filter_results"]["type"]["classification_source"] == "rules"


def test_paper_requires_multiple_structural_signals():
    assert classify("## Abstract\n\n" + ENGLISH) == "article"
    paper = "# Abstract\n\n" + ENGLISH + "\n## 1 Introduction\n\n" + ENGLISH + "\n## References\n\n[1] Source."
    result = assess(paper, request={"material_type": "paper", "language": "en"})
    assert result["content_type"] == "paper"
    assert result["parser_id"] == "paper"
    assert result["quality_status"] == "eligible"


def test_questions_without_answers_are_not_faq_and_paired_faq_uses_general():
    questions = "Q: What is evidence?\nQ: How should the system work?\n" + ENGLISH
    assert classify(questions) != "faq"
    faq = "Q: What is evidence?\nA: " + ENGLISH + "\nQ: How should we store sources?\nA: " + ENGLISH
    result = assess(faq, request={"material_type": "faq"})
    assert qa_pair_count(faq) == 2
    assert result["quality_status"] == "eligible"
    assert result["content_type"] == "faq"
    assert result["parser_id"] == "general"
    assert any("Q&A" in note for note in result["quality_notes"])


def test_unknown_type_requires_review_only_for_specific_type():
    unstructured = "检索知识" * 60
    result = assess(unstructured, request={"material_type": "paper", "language": "zh"})
    assert result["content_type"] == "unknown"
    assert result["quality_status"] == "pending"
    assert assess(unstructured)["quality_status"] == "eligible"


def test_pending_pdf_without_body_never_counts_as_eligible():
    result = assess("", extraction_status="pending", declared_type="application/pdf")
    assert result["quality_status"] == "pending"
    assert result["content_type"] == "unknown"
    assert result["filter_results"]["extraction"]["status"] == "pending"


def test_corrupt_or_blocked_body_is_rejected():
    assert assess(CHINESE + "�" * 50)["quality_status"] == "rejected"
    assert assess("Verify you are human. " * 20)["quality_status"] == "rejected"


def test_unknown_filter_values_do_not_silently_pass():
    for request in ({"language": "fr"}, {"time_range": "decade"}, {"material_type": "video"}):
        assert assess(request=request)["quality_status"] == "pending"


def test_technical_structure_and_evidence_fingerprints_are_preserved():
    text = "## Installation\n\n" + ENGLISH + "\n## Usage\n\n" + ENGLISH
    result = assess(text, request={"material_type": "technical"})
    assert result["content_type"] == "technical"
    assert result["parser_id"] == "manual"
    assert fingerprint("if valid:\n    return True\nreturn False") != fingerprint("if valid:\n    return True\n    return False")


def test_relative_date_window_remains_anchored_to_collection_time():
    from datetime import datetime, timezone, timedelta
    from app.filtering import _date_check
    reference = datetime.now(timezone.utc) - timedelta(days=30)
    within_original_week = (reference - timedelta(days=2)).isoformat()
    result = _date_check(within_original_week, 'week', reference.isoformat())
    assert result['status'] == 'passed'
    assert _date_check((reference + timedelta(days=1)).isoformat(), 'week', reference.isoformat())['status'] == 'rejected'
