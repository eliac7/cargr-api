"""Low-level JSON client for car.gr's internal classifieds API."""

from __future__ import annotations

import logging
from typing import Any, Protocol
from urllib.parse import urlencode

from .exceptions import CarGrNotFoundError, CarGrUpstreamError
from .transport import JsonResponse

logger = logging.getLogger(__name__)


class JsonTransport(Protocol):
    async def fetch_json(self, path: str) -> JsonResponse: ...


class CarGrClient:
    def __init__(self, transport: JsonTransport):
        self.transport = transport

    @staticmethod
    def _path(endpoint: str, pairs: list[tuple[str, str]]) -> str:
        query = urlencode(pairs)
        return f"{endpoint}?{query}" if query else endpoint

    @staticmethod
    def _category_pairs(category_id: int, filters: dict[str, list[str]]) -> list[tuple[str, str]]:
        pairs: list[tuple[str, str]] = [("category", str(category_id))]
        seen = {("category", str(category_id))}
        for key in sorted(filters):
            for value in filters[key]:
                pair = (key, str(value))
                if pair not in seen:
                    seen.add(pair)
                    pairs.append(pair)
        return pairs

    async def _get_data(self, path: str) -> dict[str, Any]:
        response = await self.transport.fetch_json(path)
        payload = response.data
        if not isinstance(payload, dict):
            raise CarGrUpstreamError("car.gr API returned an unexpected payload type.")
        api_status = payload.get("status", response.status)
        if response.status == 404 or api_status == 404:
            raise CarGrNotFoundError("Listing was not found on car.gr.")
        if response.status >= 400 or (isinstance(api_status, int) and api_status >= 400):
            message = payload.get("error") or payload.get("message") or "unknown error"
            raise CarGrUpstreamError(
                f"car.gr API error (HTTP {response.status or api_status}): {message}"
            )
        data = payload.get("data")
        if not isinstance(data, dict):
            raise CarGrUpstreamError("car.gr API response did not include a data object.")
        return data

    async def search_results(
        self,
        category_id: int,
        filters: dict[str, list[str]],
        *,
        page: int = 1,
        sort: str | None = None,
    ) -> dict[str, Any]:
        pairs = self._category_pairs(category_id, filters)
        pairs.append(("pg", str(page)))
        if sort:
            pairs.append(("sort", sort))
        path = self._path("/api/classifieds/search/results/", pairs)
        return await self._get_data(path)

    async def search_facets(
        self,
        category_id: int,
        filters: dict[str, list[str]] | None = None,
    ) -> dict[str, Any]:
        pairs = self._category_pairs(category_id, filters or {})
        path = self._path("/api/classifieds/search/facets/", pairs)
        return await self._get_data(path)

    async def get_classified(self, listing_id: int) -> dict[str, Any]:
        path = f"/api/classifieds/{int(listing_id)}/"
        return await self._get_data(path)

    async def suggest(self, category_id: int, query: str) -> dict[str, Any]:
        path = self._path(
            "/api/classifieds/query/",
            [("q", query), ("category", str(category_id))],
        )
        return await self._get_data(path)
