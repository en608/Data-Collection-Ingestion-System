"""Publication policy, independent of retrieval and provider network calls."""
import json

import pytest

from app import chat


SOURCES = [
    {"id": "1", "document_id": "doc", "segment_id": "one"},
    {"id": "2", "document_id": "doc", "segment_id": "two"},
    {"id": "3", "document_id": "other", "segment_id": "three"},
]


def test_only_cited_segments_are_returned_with_their_original_numbers():
    payload = {"status": "answered", "claims": [
        {"text": "第一项结论。", "citations": ["2"]},
        {"text": "另一项结论。", "citations": ["2", "3"]},
    ]}
    answer, status, cited = chat.evaluate_answer(json.dumps(payload), SOURCES)
    assert status == "answered"
    assert answer == "第一项结论。 [2]\n\n另一项结论。 [2][3]"
    assert cited == SOURCES[1:]


def test_partial_answer_uses_a_server_supplied_notice():
    payload = {"status": "partial", "claims": [{"text": "产品于去年发布。", "citations": ["3"]}]}
    answer, status, cited = chat.evaluate_answer(json.dumps(payload), SOURCES)
    assert status == "partial"
    assert "产品于去年发布。 [3]" in answer and "其余" in answer
    assert cited == [SOURCES[2]]


@pytest.mark.parametrize("output", ['{"status":"insufficient"}', "当前知识库资料不足。", "当前知识库资料不足"])
def test_explicit_abstention_with_hits_needs_no_citation(output):
    answer, status, cited = chat.evaluate_answer(output, SOURCES)
    assert status == "insufficient"
    assert "资料不足" in answer and "没有发布" not in answer and answer != output
    assert cited == []
    assert chat.validate_answer(output, SOURCES) == answer


@pytest.mark.parametrize("output", [
    "", "无引用的结论", "当前知识库资料不足。但结论是其他内容。", "当前知识库资料不足。其他内容 [1]",
    "其他内容 [9]", "其他内容 [1][4]", "其他内容 [1] [x]", "其他内容 [1]。又一条结论",
    "第一条缺少引用。第二条 [1]", "Uncited. Cited [1]", "[1]", "第一条 [2]\n第二条缺少引用",
    '{"status":"insufficient","text":"其他内容"}', '{"status":"insufficient"}其他内容 [1]',
    '{"status":"answered","status":"insufficient"}', '{"status":"partial","claims":[]}',
    '{"status":"answered","claims":[{"text":"其他内容 [1]","citations":["2"]}]}',
    '{"status":"answered","claims":[{"text":"其他内容","citations":["1","9"]}]}',
    '{"status":"answered","claims":[{"text":"其他内容","citations":[true]}]}',
    '{"status":"answered","claims":[{"text":"其他内容","citations":["1"]},{"text":"其他内容","citations":[]}]}',
    '{"status":"partial","claims":[{"text":"其他内容","citations":["1"]}],"missing":"其他内容"}',
    '{"status":"unrecognized","claims":[]}', '{"status":"answered","claims":[[1]]}',
    '{"status":["answered"],"claims":[]}', '{"status":"answered","claims":',
])
def test_an_invalid_output_never_leaks_unchecked_claims_or_candidate_sources(output):
    answer, status, cited = chat.evaluate_answer(output, SOURCES)
    assert status == "invalid_citations"
    assert "没有发布" in answer and "其他内容" not in answer
    assert cited == []


def test_legacy_citations_remain_usable_without_renumbering():
    text = "已知结论 [2]。\n\n下一项结论 [2][3]"
    assert chat.evaluate_answer(text, SOURCES) == (text, "answered", SOURCES[1:])
    assert chat.validate_answer("事实 [1]", SOURCES) == "事实 [1]"
    inline = "已知结论。 [2]下一项结论 [3]。"
    assert chat.evaluate_answer(inline, SOURCES) == (inline, "answered", SOURCES[1:])
