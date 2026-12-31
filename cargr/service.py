"""Application service layer: validation, caching and mapping."""

from __future__ import annotations

import json
import logging
from functools import partial
from typing import Any

from .cache import AsyncTTLCache
from .client import CarGrClient
from .config import Settings
from .exceptions import CarGrError, FilterValidationError
from .filters import validate_filters
from .mappers import (
    map_filters_response,
    map_listing_detail,
    map_makes_response,
    map_models_response,
    map_search_response,
    map_suggest_response,
)
from .models import (
    FiltersResponse,
    ListingDetail,
    MakesResponse,
    ModelsResponse,
    SearchResponse,
    SuggestResponse,
    VehicleTypeInfo,
)
from .transport import BrowserTransport
from .vehicle_types import (
    VEHICLE_TYPES,
    VehicleType,
    VehicleTypeConfig,
    get_vehicle_type,
)

logger = logging.getLogger(__name__)


def build_transport(settings: Settings) -> Any:
    if settings.transport == "http":
        from .http_transport import HttpTransport

        return HttpTransport(settings)
    return BrowserTransport(settings)


def _cache_key_filters(filters: dict[str, list[str]]) -> str:
    return json.dumps(
        filters, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


class CarGrService:
    def __init__(
        self,
        settings: Settings | None = None,
        client: Any | None = None,
        cache: AsyncTTLCache | None = None,
    ):
        self.settings = settings or Settings.from_env()
        self.client = (
            client
            if client is not None
            else CarGrClient(build_transport(self.settings))
        )
        self.cache = cache or AsyncTTLCache(maxsize=self.settings.cache_maxsize)

    async def close(self) -> None:
        transport = getattr(self.client, "transport", None)
        close = getattr(transport, "close", None)
        if close is not None:
            try:
                await close()
            except Exception:
                logger.exception("Error while closing browser transport")

    async def warm(self) -> bool:
        ok = True
        for vt in VehicleType:
            try:
                await self.get_filters(vt)
            except Exception as exc:
                ok = False
                logger.warning("Could not warm filters for %s: %s", vt.value, exc)
        return ok

    @staticmethod
    def list_vehicle_types() -> list[VehicleTypeInfo]:
        return [
            VehicleTypeInfo(
                id=config.id.value,
                name=config.name,
                plural_name=config.plural_name,
                category_id=config.category_id,
                website_path=config.website_path,
                listing_view_path=config.listing_view_path,
            )
            for config in VEHICLE_TYPES.values()
        ]

    async def _get_base_filters(
        self, vehicle_config: VehicleTypeConfig, *, force_refresh: bool = False
    ) -> FiltersResponse:
        key = f"filters:{vehicle_config.id.value}:base"

        async def fetch() -> FiltersResponse:
            raw = await self.client.search_facets(vehicle_config.category_id, {})
            return map_filters_response(
                raw, vehicle_type=vehicle_config, applied_filters={}
            )

        return await self.cache.get_or_fetch(
            key,
            self.settings.filter_ttl_s,
            fetch,
            force_refresh=force_refresh,
            stale_on_error=True,
        )

    async def get_filters(
        self,
        vehicle_type: VehicleType | str,
        raw_filter_pairs: list[tuple[str, str]] | None = None,
        *,
        refresh: bool = False,
    ) -> FiltersResponse:
        vc = get_vehicle_type(vehicle_type)
        if refresh:
            await self.cache.invalidate_prefix(f"filters:{vc.id.value}:")
            await self.cache.invalidate_prefix(f"models:{vc.id.value}:")
        base = await self._get_base_filters(vc, force_refresh=refresh)
        validated = await validate_filters(
            raw_filter_pairs or [],
            filters_response=base,
            vehicle_config=vc,
            models_loader=partial(self.get_models, vc.id),
        )
        if not validated:
            return base
        key = f"filters:{vc.id.value}:{_cache_key_filters(validated)}"

        async def fetch() -> FiltersResponse:
            raw = await self.client.search_facets(vc.category_id, validated)
            return map_filters_response(raw, vehicle_type=vc, applied_filters=validated)

        return await self.cache.get_or_fetch(
            key,
            self.settings.filter_ttl_s,
            fetch,
            force_refresh=refresh,
            stale_on_error=True,
        )

    async def get_makes(self, vehicle_type: VehicleType | str) -> MakesResponse:
        vc = get_vehicle_type(vehicle_type)
        base = await self._get_base_filters(vc)
        return map_makes_response(base)

    async def get_models(
        self, vehicle_type: VehicleType | str, make_id: int | str
    ) -> ModelsResponse:
        vc = get_vehicle_type(vehicle_type)
        make_id_str = str(make_id)
        base = await self._get_base_filters(vc)
        makes = map_makes_response(base).makes
        make_option = next((m for m in makes if m.value == make_id_str), None)
        if make_option is None:
            raise FilterValidationError(
                [
                    {
                        "param": "make",
                        "code": "invalid_value",
                        "message": (
                            f"Unknown make id {make_id_str!r} for vehicle type {vc.id.value!r}. "
                            f"Use /api/v2/{vc.id.value}/makes to list valid make ids."
                        ),
                    }
                ]
            )
        key = f"models:{vc.id.value}:{make_id_str}"

        async def fetch() -> ModelsResponse:
            raw = await self.client.search_facets(
                vc.category_id, {"make": [make_id_str]}
            )
            mapped = map_models_response(raw, vehicle_type=vc, make_id=make_id_str)
            if not mapped.make_name:
                mapped.make_name = make_option.label
            return mapped

        return await self.cache.get_or_fetch(
            key,
            self.settings.make_ttl_s,
            fetch,
            stale_on_error=True,
        )

    async def search(
        self,
        vehicle_type: VehicleType | str,
        raw_filter_pairs: list[tuple[str, str]] | None = None,
        *,
        page: int = 1,
        sort: str | None = None,
        include_promoted: bool = True,
    ) -> SearchResponse:
        vc = get_vehicle_type(vehicle_type)
        if page < 1 or page > self.settings.max_pages:
            raise FilterValidationError(
                [
                    {
                        "param": "page",
                        "code": "invalid_page",
                        "message": f"page must be between 1 and {self.settings.max_pages}.",
                    }
                ]
            )
        base = await self._get_base_filters(vc)
        validated = await validate_filters(
            raw_filter_pairs or [],
            filters_response=base,
            vehicle_config=vc,
            models_loader=partial(self.get_models, vc.id),
        )
        allowed_sorts = {s.value for s in base.sort_fields}
        if sort is None or sort == "":
            selected = next((s.value for s in base.sort_fields if s.selected), None)
            sort_value = selected or (
                base.sort_fields[0].value if base.sort_fields else "dm"
            )
        else:
            sort_value = sort.strip().lower()
        if sort_value not in allowed_sorts:
            raise FilterValidationError(
                [
                    {
                        "param": "sort",
                        "code": "invalid_value",
                        "message": (
                            f"Unsupported sort value {sort!r} for {vc.id.value!r}. "
                            f"Allowed values: {', '.join(sorted(allowed_sorts))}."
                        ),
                    }
                ]
            )

        key = (
            f"search:{vc.id.value}:{page}:{sort_value}:{int(bool(include_promoted))}:"
            f"{_cache_key_filters(validated)}"
        )

        async def fetch() -> SearchResponse:
            raw = await self.client.search_results(
                vc.category_id, validated, page=page, sort=sort_value
            )
            return map_search_response(
                raw,
                vehicle_type=vc,
                requested_page=page,
                sort=sort_value,
                applied_filters=validated,
                include_promoted=include_promoted,
                base_url=self.settings.base_url,
            )

        return await self.cache.get_or_fetch(
            key,
            self.settings.search_ttl_s,
            fetch,
            stale_on_error=False,
        )

    async def get_listing(self, listing_id: int) -> ListingDetail:
        key = f"detail:{int(listing_id)}"

        async def fetch() -> ListingDetail:
            raw = await self.client.get_classified(int(listing_id))
            return map_listing_detail(
                raw, base_url=self.settings.base_url, listing_id=int(listing_id)
            )

        return await self.cache.get_or_fetch(
            key,
            self.settings.detail_ttl_s,
            fetch,
            stale_on_error=False,
        )

    async def suggest(
        self, vehicle_type: VehicleType | str, query: str
    ) -> SuggestResponse:
        vc = get_vehicle_type(vehicle_type)
        cleaned = (query or "").strip()
        if not cleaned:
            raise FilterValidationError(
                [
                    {
                        "param": "q",
                        "code": "empty_value",
                        "message": "q must not be empty.",
                    }
                ]
            )
        if len(cleaned) > 200:
            raise FilterValidationError(
                [
                    {
                        "param": "q",
                        "code": "invalid_text",
                        "message": "q is too long (maximum 200 characters).",
                    }
                ]
            )
        key = f"suggest:{vc.id.value}:{cleaned.lower()}"

        async def fetch() -> SuggestResponse:
            raw = await self.client.suggest(vc.category_id, cleaned)
            return map_suggest_response(raw, vc, cleaned)

        return await self.cache.get_or_fetch(
            key,
            self.settings.suggest_ttl_s,
            fetch,
            stale_on_error=True,
        )
