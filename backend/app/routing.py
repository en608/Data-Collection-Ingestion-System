"""Conservative document-parser routing for the supported first-version inputs.

Q&A is opt-in. Its accepted Markdown subset is intentionally narrow: a sequence
of same-level ATX headings ending in a question mark, each followed by a plain
text answer. We neither rewrite ordinary FAQ content nor manufacture answers.
"""
import re


_MARKDOWN = {"text/markdown", "text/x-markdown"}
_TEXT = {*_MARKDOWN, "text/plain", ""}
_PARSERS = {"general", "paper", "manual", "qa"}


def _mime(file_mime: str | None) -> str:
    return (file_mime or "").split(";", 1)[0].strip().lower()


def choose_parser(content_type: str | None, file_mime: str | None) -> str:
    """Paper/manual parsers require PDF bytes; all other inputs use General."""
    if _mime(file_mime) == "application/pdf":
        return {"paper": "paper", "technical": "manual"}.get(content_type, "general")
    return "general"


def _validate_qa_markdown(content: str):
    text = content.replace("\r\n", "\n").strip()
    if not text or "\x00" in text:
        raise ValueError("Q&A 正文不能为空或包含无效控制字符。")
    # Fences, indented code, HTML and setext headings require a richer parser;
    # they can otherwise hide title-like lines or change answer boundaries.
    if re.search(r"(?m)^\s*(?:`{3,}|~{3,})|^(?: {4}|\t)|^\s*<|^\s*(?:={3,}|-{3,})\s*$", text):
        raise ValueError("Q&A 请使用问题标题和纯文本答案；代码块、HTML 或其他标题语法请使用 General。")
    headings = list(re.finditer(r"(?m)^(#{1,6})[ \t]+([^\n]+?)[ \t]*$", text))
    if not headings or text[:headings[0].start()].strip():
        raise ValueError("Q&A Markdown 必须从问题标题开始，例如 '# 什么是 RAG？'，不能含前言。")
    level = len(headings[0][1])
    for index, heading in enumerate(headings):
        question = heading[2].strip()
        if len(heading[1]) != level or not re.fullmatch(r"[^#<>\n]{2,}[?？]", question):
            raise ValueError("Q&A 必须使用同一级标题，每个标题是以 ? 或 ？结尾的问题，不支持嵌套章节。")
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        answer = text[heading.end():end].strip()
        if re.search(r"(?m)^\s*#", answer):
            raise ValueError("Q&A 含有无法识别的问题标题，请统一 Markdown 标题格式。")
        # Ignore formatting-only values, images and link destinations when
        # establishing that an answer exists; they cannot stand in for prose.
        answer_text = re.sub(r"!\[[^]]*\]\([^)]*\)", "", answer)
        answer_text = re.sub(r"\[([^]]*)\]\([^)]*\)", r"\1", answer_text)
        if len(re.findall(r"[^\W_]", answer_text, flags=re.UNICODE)) < 3:
            raise ValueError("Q&A 每个问题后都必须有明确、非空的文本答案。")


def validate_parser(parser_id: str, file_mime: str | None, content: str,
                    qa_confirmed: bool = False) -> str:
    """Return the validated parser ID, raising ValueError before remote writes."""
    if parser_id not in _PARSERS:
        raise ValueError("未知解析方式；仅支持 general、paper、manual、qa。")
    media = _mime(file_mime)
    if media not in {*_TEXT, "application/pdf"}:
        raise ValueError("第一版仅支持 PDF、Markdown 和纯文本资料。")
    if parser_id in {"paper", "manual"}:
        if media != "application/pdf":
            raise ValueError("Paper 和 Manual 解析仅适用于 PDF 原文件；网页或 Markdown 请使用 General。")
    elif parser_id == "qa":
        if media not in _MARKDOWN:
            raise ValueError("Q&A 仅支持已确认格式的 Markdown，PDF 和其他格式请使用 General。")
        if qa_confirmed is not True:
            raise ValueError("选择 Q&A 前必须由用户明确确认问题标题与答案格式。")
        if not isinstance(content, str):
            raise ValueError("Q&A 正文必须为 Markdown 文本。")
        _validate_qa_markdown(content)
    elif media in _TEXT and (not isinstance(content, str) or not content.strip()):
        raise ValueError("文本资料不能为空；尚未解析的 PDF 应上传原文件。")
    return parser_id
