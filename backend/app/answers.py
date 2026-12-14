"""Validate the shape and identity of citations before publishing model output.

Matching a citation to an allowed segment does not verify the claim's meaning.
"""
import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


INSUFFICIENT = "当前知识库资料不足。检索到的片段无法支持这个问题的答案，请补充相关资料后再试。"
INVALID_CITATIONS = "回答格式或引用未通过核验，因此没有发布该回答。请重新提问。"
PARTIAL_NOTICE = "其余部分缺少足够的原文依据，暂时无法回答。"


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    # Only the server writes citation markers, using the IDs from this retrieval.
    text: str = Field(min_length=1, pattern=r"^[^\[\]【】［］\n\r\x00]+$")
    citations: list[str] = Field(min_length=1)


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    status: Literal["answered", "partial"]
    claims: list[Claim] = Field(min_length=1)


def _unique_object(pairs: list[tuple]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Ambiguous model output")
    return obj


_LEGACY_CLAIM = re.compile(
    r"(?P<claim>[^\[\]【】［］。！？!?\x00]+)(?:[。！？!?]\s*)?"
    r"(?P<refs>(?:\[[1-9][0-9]*\]\s*)+)[。！？.!?]?"
)


def _legacy_citations(text: str) -> set[str]:
    """Read plain, citation-terminated statements without accepting extra text."""
    cited = set()
    for line in text.splitlines():
        line = line.strip()
        offset = 0
        while offset < len(line):
            match = _LEGACY_CLAIM.match(line, offset)
            if not match:
                raise ValueError("Missing or malformed citation")
            claim = match["claim"].strip()
            if not claim or claim.startswith("当前知识库资料不足") or re.search(r"\.\s+\S", claim):
                raise ValueError("Uncited statement")
            cited.update(re.findall(r"\[([0-9]+)\]", match["refs"]))
            offset = match.end()
    return cited


def evaluate_answer(text: str, sources: list[dict]) -> tuple[str, str, list[dict]]:
    """Return the publishable text, outcome and only the actually cited sources."""
    text = text.strip()
    if text in ("当前知识库资料不足", "当前知识库资料不足。"):
        return INSUFFICIENT, "insufficient", []
    try:
        if text.startswith("{"):
            payload = json.loads(text, object_pairs_hook=_unique_object)
            if payload == {"status": "insufficient"}:
                return INSUFFICIENT, "insufficient", []
            answer = Answer.model_validate(payload)
            status = answer.status
            cited = {ref for claim in answer.claims for ref in claim.citations}
            lines = [
                claim.text + " " + "".join(f"[{ref}]" for ref in dict.fromkeys(claim.citations))
                for claim in answer.claims
            ]
            if status == "partial":
                lines.append(PARTIAL_NOTICE)
            text = "\n\n".join(lines)
        else:
            status = "answered"
            cited = _legacy_citations(text)
    except (ValueError, RecursionError):
        return INVALID_CITATIONS, "invalid_citations", []
    used = [source for source in sources if source["id"] in cited]
    if not cited or {source["id"] for source in used} != cited:
        return INVALID_CITATIONS, "invalid_citations", []
    return text, status, used
