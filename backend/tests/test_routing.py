import pytest

from app.routing import choose_parser, validate_parser


@pytest.mark.parametrize("kind,mime,parser", [
    ("paper", "application/pdf", "paper"), ("technical", "application/pdf", "manual"),
    ("paper", "application/pdf; version=1.7", "paper"),
    ("article", "application/pdf", "general"), ("faq", "application/pdf", "general"),
    ("paper", "text/markdown", "general"), ("technical", "text/markdown", "general"),
    ("faq", "text/markdown", "general"), ("unknown", None, "general"),
])
def test_automatic_routing_never_uses_pdf_parsers_for_webpages(kind, mime, parser):
    assert choose_parser(kind, mime) == parser


@pytest.mark.parametrize("parser", ["paper", "manual"])
def test_specialized_pdf_parsers_accept_original_without_preview(parser):
    assert validate_parser(parser, "application/pdf", "") == parser
    with pytest.raises(ValueError, match="PDF"):
        validate_parser(parser, "text/markdown", "# Title\n\nWebpage prose")


@pytest.mark.parametrize("mime", ["text/markdown", "text/plain", None])
def test_general_accepts_supported_text_and_rejects_empty_text(mime):
    assert validate_parser("general", mime, "Actual source evidence") == "general"
    with pytest.raises(ValueError, match="不能为空"):
        validate_parser("general", mime, "   ")
    assert validate_parser("general", "application/pdf", "") == "general"


@pytest.mark.parametrize("parser,mime", [("unknown", "application/pdf"), ("general", "image/png"), ("paper", "text/html")])
def test_unsupported_parser_and_input_are_rejected(parser, mime):
    with pytest.raises(ValueError):
        validate_parser(parser, mime, "Evidence")


VALID_QA = "# 什么是 RAG？\n\n先检索证据，再根据证据生成回答。\n\n# 如何保存资料？\n\n审核正文后保存原文与来源。"


def test_qa_requires_explicit_confirmation_and_markdown():
    assert validate_parser("qa", "text/markdown", VALID_QA, qa_confirmed=True) == "qa"
    assert validate_parser("qa", "text/markdown; charset=utf-8", VALID_QA, qa_confirmed=True) == "qa"
    with pytest.raises(ValueError, match="明确确认"):
        validate_parser("qa", "text/markdown", VALID_QA)
    for media in ("application/pdf", "text/plain", None):
        with pytest.raises(ValueError, match="Markdown"):
            validate_parser("qa", media, VALID_QA, qa_confirmed=True)


@pytest.mark.parametrize("content", [
    "Q: What is RAG?\nA: Retrieval augmented generation.",
    "# FAQ\n\n" + VALID_QA,
    "A preface\n\n" + VALID_QA,
    "# 什么是 RAG？\n\n# 如何保存资料？\n\n保存来源证据。",
    "# 什么是 RAG？\n\n检索增强生成。\n\n## 如何保存资料？\n\n保存原文。",
    "# 什么是 RAG？\n\n---",
    "# 什么是 RAG？\n\n![answer](https://example.org/image.png)",
    "# 什么是 RAG？\n\n```\n# 如何保存资料？\n这是代码。\n```",
    "# 什么是 RAG？\n\n<div>不能把 HTML 当作规范答案。</div>",
    "# 什么是 RAG？\n\n正文内容。\n###缺少空格的问题？\n\n答案。",
])
def test_qa_rejects_ambiguous_or_incomplete_structure(content):
    with pytest.raises(ValueError):
        validate_parser("qa", "text/markdown", content, qa_confirmed=True)


def test_qa_accepts_one_complete_question_and_preserves_the_content():
    content = "## Why retain source URLs?\n\nThey allow readers to verify the original evidence."
    assert validate_parser("qa", "text/markdown", content, qa_confirmed=True) == "qa"
    assert content.endswith("original evidence.")
