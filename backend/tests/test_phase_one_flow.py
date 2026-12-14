"""One live-path acceptance run with synthetic pages and in-memory HTTP responses."""
import json
import socket
import sys
from importlib.machinery import ModuleSpec
from importlib.util import module_from_spec

import httpx
import pytest

from app import bind_space, services
from app.config import get_settings
from app.providers.crawler import CrawlerProvider


SOURCE = "https://example.org/research/nodes"
PAGES = {
    SOURCE: "图神经网络通过汇总邻居信息更新节点特征。测试记录逐层对比了节点的输入与输出。" * 6,
    "https://example.org/research/edges": "图神经网络还可用于链路预测。测试记录比较了已观察到的边与留出的边，说明如何划分样本。" * 6,
}


@pytest.fixture
def uploads(monkeypatch):
    """Simulate the browser and HTTP wire only, keeping all provider adapters."""
    cfg = get_settings()
    for name, value in dict(app_mode="live", knowledge_space_id="phase-one", tavily_api_key="test",
                            ragflow_api_base="https://ragflow.invalid", ragflow_dataset_id="library",
                            ragflow_api_key="test", llm_api_base="https://model.invalid",
                            llm_api_key="test", llm_model="test").items():
        monkeypatch.setattr(cfg, name, value)

    def no_network(*args, **kwargs):
        raise AssertionError("Network access is forbidden in this test")

    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    monkeypatch.setattr(socket.socket, "connect", no_network)

    async def fetch(self, url):
        return {"url": url, "content": PAGES[url]}

    # The optional browser package is not needed when page reads are simulated.
    monkeypatch.setitem(sys.modules, "crawl4ai", module_from_spec(ModuleSpec("crawl4ai", loader=None)))
    monkeypatch.setattr(CrawlerProvider, "fetch", fetch)
    uploads = []
    active = None

    def respond(request):
        nonlocal active
        if request.url.host == "api.tavily.com":
            return httpx.Response(200, json={"results": [{"url": url, "title": "研究记录"} for url in PAGES]})
        if request.url.host == "model.invalid":
            evidence = json.loads(json.loads(request.content)["messages"][-1]["content"])["evidence"]
            assert [row["content"] for row in evidence] == [PAGES[SOURCE]]
            answer = {"status": "answered", "claims": [{"text": "节点汇总邻居信息。", "citations": ["1"]}]}
            event = json.dumps({"choices": [{"delta": {"content": json.dumps(answer)}}]})
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                                  text=f"data: {event}\n\ndata: [DONE]\n\n")

        assert request.url.host == "ragflow.invalid"
        docs = "/api/v1/datasets/library/documents"
        method, path = request.method, request.url.path
        if path == "/api/v1/system/version":
            data = "v1.0.0-rc3"
        elif path == "/api/v1/datasets/library":
            data = {"id": "library"}
        elif path == docs and method == "GET":
            rows = [{"id": active, "ingestion_status": "COMPLETED"}] if active else []
            data = {"docs": rows, "total": len(rows)}
        elif path == docs and method == "POST":
            assert active is None and PAGES[SOURCE].encode() in request.content
            active = f"remote-{len(uploads) + 1}"
            uploads.append(active)
            data = [{"id": active}]
        elif path == docs and method == "DELETE":
            assert json.loads(request.content)["ids"] == [active]
            active = data = None
        elif path == f"{docs}/{active}" and method == "PATCH":
            data = {"id": active, "parser_id": "general"}
        elif path == "/api/v1/datasets/library/chunks":
            data = None
        elif path in {f"{docs}/{active}/chunks", "/api/v1/retrieval"}:
            assert active
            data = {"total": 1, "chunks": [{"document_id": active, "id": f"{active}-chunk",
                                           "available": True, "content": PAGES[SOURCE], "similarity": 0.9}]}
        else:
            raise AssertionError(f"Unexpected request {method} {path}")
        return httpx.Response(200, json={"code": 0, "data": data})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request",
                        httpx.MockTransport(respond).handle_async_request)
    return uploads


async def test_collect_select_ask_withdraw_and_reenter(client, uploads):
    assert client.get("/api/config").json()["binding"]["status"] == "unbound"
    assert (await bind_space.initialize_space(yes=True))["status"] == "ok"
    assert client.get("/api/config").json()["binding"]["status"] == "bound"

    response = client.post("/api/collections", json={"topic": "图神经网络", "count": 2})
    assert response.status_code == 202, response.text
    job = response.json()
    await services.run_job(job["id"])
    results = client.get(f"/api/collections/{job['id']}").json()
    assert results["job"]["status"] == "succeeded", results["job"]
    candidates = {item["url"]: item["id"] for item in results["materials"]}
    assert candidates.keys() == PAGES.keys() and not uploads
    assert client.get("/api/documents").json() == []

    async def ingest():
        response = client.post("/api/imports", json={"material_ids": [candidates[SOURCE]]})
        assert response.status_code == 202, response.text
        await services.run_job(response.json()["job"]["id"])
        doc, = client.get("/api/documents").json()
        assert doc["status"] == "ready", doc
        return doc

    def ask():
        response = client.post("/api/chat/messages", json={"question": "图神经网络怎样更新节点特征？"})
        assert "event: done" in response.text, response.text
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        return events[0]["conversation_id"], events[-1]["message"]

    first = await ingest()
    assert len(uploads) == 1
    conversation, reply = ask()
    assert reply["answer_status"] == "answered" and "[1]" in reply["content"]
    source, = reply["sources"]
    assert source["url"] == SOURCE and source["availability"] == "current"
    deletion = client.delete(f"/api/documents/{first['id']}").json()["job"]
    await services.run_job(deletion["id"])
    assert client.get("/api/documents").json() == []
    assert ask()[1]["answer_status"] == "no_evidence"

    second = await ingest()
    assert len(uploads) == 2
    old, = client.get(f"/api/conversations/{conversation}").json()["messages"][-1]["sources"]
    assert old["availability"] == "withdrawn"
    assert old["version_id"] == first["version_id"] != second["version_id"]
    assert ask()[1]["sources"][0]["version_id"] == second["version_id"]
