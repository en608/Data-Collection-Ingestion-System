"""Conservative structure cleanup; no LLM-generated text replaces evidence."""
import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def canonical_url(url: str) -> str:
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"}]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", urlencode(sorted(query)), ""))


def clean_content(text: str) -> str:
    # Preserve code indentation, Markdown tables and paragraphs. Avoid destructive
    # blanket whitespace normalization, which changes code and table semantics.
    text = text.replace("\r\n", "\n").replace("\x00", "")
    text = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", text)
    return text.strip()


def fingerprint(text: str) -> str:
    # Indentation, line breaks and numerical changes can change the evidence.
    normalized = clean_content(text)
    return hashlib.sha256(normalized.encode()).hexdigest()


def prose_for_detection(text: str) -> str:
    """Remove code and link targets before conservative language/type checks."""
    # Fences may be unclosed on a truncated page: do not count their code as prose.
    text = re.sub(r"(?ms)^\s*(`{3,}|~{3,})[^\n]*\n.*?(?:^\s*\1[^\n]*$|\Z)", "\n", text)
    text = re.sub(r"(?m)^(?: {4}|\t).*$", "", text)
    text = re.sub(r"`[^`\n]*`", "", text)
    text = re.sub(r"!?\[([^]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+|<[^>]*>", "", text)
    return text


def qa_pair_count(text: str) -> int:
    """Count actual adjacent question/answer blocks, not a list of questions."""
    labels = list(re.finditer(
        r"(?im)^\s*(?:#{1,6}\s*)?(?:\*\*)?"
        r"(?P<label>question|answer|问题|答案|回答|[QA问答])\s*\d*\s*[:：](?:\*\*)?\s*", text))
    count = 0
    for index, label in enumerate(labels[:-1]):
        following = labels[index + 1]
        if label["label"].lower() not in {"q", "question", "问题", "问"}:
            continue
        if following["label"].lower() not in {"a", "answer", "答案", "回答", "答"}:
            continue
        end = labels[index + 2].start() if index + 2 < len(labels) else len(text)
        question = text[label.end():following.start()].strip()
        answer = text[following.end():end].strip()
        if len(question) >= 3 and len(answer) >= 3:
            count += 1
    return count


def classify(text: str, url: str = "") -> str:
    """Infer structure from body evidence. A .pdf suffix is never paper proof."""
    prose = prose_for_detection(text)
    if qa_pair_count(prose) >= 2:
        return "faq"

    def heading(words: str) -> bool:
        return bool(re.search(
            rf"(?im)^\s*(?:#{{1,6}}\s*)?(?:\d+(?:\.\d+)*[.)]?\s+)?"
            rf"(?:{words})\s*(?::|：|$)", prose))

    if (heading("abstract|摘要") and heading("references|bibliography|参考文献")
            and heading("introduction|methods?|methodology|results?|conclusions?|引言|绪论|方法|研究方法|结果|结论")):
        return "paper"
    technical_headings = sum(heading(words) for words in (
        "installation|安装|安装说明", "configuration|配置|配置说明", "usage|使用方法|用法",
        "api reference|接口说明|接口参考", "troubleshooting|故障排查|错误处理"))
    if (re.search(r"(?ms)^\s*(`{3,}|~{3,})[^\n]*\n.+?^\s*\1\s*$", text)
            and len(prose.strip()) >= 80) or technical_headings >= 2:
        return "technical"
    if re.search(r"(?m)^\s*\|?\s*:?-{3,}:?\s*\|(?:\s*:?-{3,}:?\s*\|?)+\s*$", text):
        return "table"
    letters = len(re.findall(r"[a-zA-Z\u4e00-\u9fff]", prose))
    sentences = len(re.findall(r"[。！？.!?](?:\s|$)|[。！？]", prose))
    paragraphs = sum(len(part.strip()) >= 40 for part in re.split(r"\n\s*\n", prose))
    if letters >= 120 and (sentences >= 2 or paragraphs >= 2):
        return "article"
    return "unknown"


def prepare_for_index(title: str, text: str, content_type: str) -> tuple[str, str]:
    text = clean_content(text)
    if content_type == "faq":
        # Remove blank lines inside each Q/A pair; blank lines remain between pairs.
        pairs = re.split(r"(?im)(?=^\s*(?:Q[:：]|问[:：]|问题\s*\d*[:：]))", text)
        text = "\n\n".join(re.sub(r"\n\s*\n", "\n", p).strip() for p in pairs if p.strip())
        policy = "faq-pair-v1"
    else:
        policy = "general-structure-v1"
    # Original evidence remains available separately; do not create answers or
    # invent missing headings/table cells during normalization.
    return f"# {title}\n\n{text}", policy


def quality_notes(text: str) -> list[str]:
    notes = []
    if len(text.strip()) < 160:
        notes.append("正文过短，无法确认资料完整性")
    if text.count("�") > max(5, len(text) * 0.005):
        notes.append("存在较多乱码，需要重新解析")
    if re.search(r"(?i)captcha|verify you are human|人机验证|访问过于频繁", text[:1800]):
        notes.append("页面可能为访问验证或拦截提示")
    return notes


STOP = {"什么", "如何", "怎样", "哪些", "为什么", "怎么", "请问", "一下", "介绍", "可以", "资料", "相关", "进行", "需要", "我们", "这个", "一个", "以及", "的是", "有什么", "怎么做"}


def terms(text: str) -> set[str]:
    result = set(re.findall(r"[a-zA-Z][a-zA-Z0-9_+-]{1,}", text.lower()))
    for sequence in re.findall(r"[\u4e00-\u9fff]+", text):
        result.update(sequence[i:i + 2] for i in range(len(sequence) - 1))
    return result - STOP


def relevance(query: str, text: str) -> float:
    query_terms = terms(query)
    if not query_terms:
        return 0.0
    lower = text.lower()
    matches = sum(1 for term in query_terms if term in lower)
    return matches / len(query_terms)


def excerpt(text: str, limit: int = 220) -> str:
    plain = re.sub(r"(?m)^#{1,6}\s*", "", text)
    plain = re.sub(r"\[([^]]+)\]\([^)]*\)", r"\1", plain)
    plain = re.sub(r"\s+", " ", plain).strip()
    return plain[:limit] + ("…" if len(plain) > limit else "")
