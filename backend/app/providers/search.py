import httpx

from .errors import ProviderError
from .http import request_json


class TavilyProvider:
    def __init__(self, api_key: str, *, client: httpx.AsyncClient | None = None):
        self.api_key = api_key
        self.client = client

    async def search(self, query: str, *, max_results: int = 10, time_range: str | None = None) -> list[dict]:
        if not self.api_key:
            raise ProviderError("请配置 Tavily API Key 后再进行联网搜索。")
        if time_range not in {None, "day", "week", "month", "year", "d", "w", "m", "y"}:
            raise ProviderError("搜索时间范围无效。")
        limit = max(1, min(max_results, 20))
        payload = {
            "query": query, "search_depth": "basic", "max_results": limit,
            "include_answer": False, "include_raw_content": False,
            "include_images": False, "include_published_date": True,
        }
        if time_range:
            payload["time_range"] = time_range
        data = await request_json(
            self.client, "POST", "https://api.tavily.com/search", key=self.api_key,
            service="Tavily", json=payload,
        )
        return [
            {"title": str(row.get("title") or row["url"]), "url": row["url"],
             "snippet": str(row.get("content") or ""), "published_at": row.get("published_date")}
            for row in data.get("results", []) if isinstance(row, dict) and row.get("url")
        ][:limit]
