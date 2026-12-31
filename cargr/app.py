"""FastAPI application factory and routes."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Path, Query, Request
from fastapi.responses import JSONResponse

from . import __version__
from .config import Settings
from .exceptions import (
    CarGrBlockedError,
    CarGrError,
    CarGrNotFoundError,
    CarGrTransportError,
    CarGrUpstreamError,
    FilterValidationError,
)
from .filters import parse_filters_json
from .models import (
    FiltersResponse,
    ListingDetail,
    MakesResponse,
    ModelsResponse,
    SearchResponse,
    SuggestResponse,
    VehicleTypeInfo,
)
from .service import CarGrService
from .vehicle_types import VehicleType

logger = logging.getLogger(__name__)

# Uvicorn configures only its own loggers, so without a root handler the
# cargr INFO/WARNING records would fall through to logging's bare lastResort
# output (INFO dropped entirely). Keep pytest's own handlers if present.
if not logging.getLogger().handlers:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(name)s: %(message)s")

_FILTERS_JSON_DESCRIPTION = (
    "Optional JSON object with additional filters, useful for MCP clients or URLs that cannot "
    "easily express repeated query parameters. Example: "
    '{"condition":"used","fuel_type":[1,2],"price_from":5000,"price_to":10000}. '
    "Keys use the same filter names accepted as query parameters."
)


def _collect_filter_pairs(request: Request, control_keys: set[str]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for key, value in request.query_params.multi_items():
        if key in control_keys:
            continue
        pairs.append((key, value))
    filters_json = request.query_params.get("filters_json")
    if filters_json:
        pairs.extend(parse_filters_json(filters_json))
    return pairs


def create_app(service: CarGrService | None = None, settings: Settings | None = None) -> FastAPI:
    app_settings = settings or (service.settings if service is not None else Settings.from_env())
    svc = service if service is not None else CarGrService(settings=app_settings)

    async def _warm_in_background() -> None:
        try:
            warmed = await svc.warm()
            if warmed:
                logger.info("Warmed filter schemas successfully")
            else:
                logger.warning("Could not fully warm filter schemas; first requests may retry")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Startup warmup failed (server will still start): %s", exc)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logger.info("Starting Car.gr API v%s (warm_on_startup=%s)", __version__, app_settings.warm_on_startup)
        warm_task: asyncio.Task | None = None
        if app_settings.warm_on_startup:
            # Do not block HTTP startup while Chrome/Cloudflare clearance or
            # filter prefetching completes; run it in the background.
            warm_task = asyncio.create_task(_warm_in_background())
        try:
            yield
        finally:
            if warm_task is not None and not warm_task.done():
                warm_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await warm_task
            await svc.close()
            logger.info("Car.gr API stopped")

    app = FastAPI(
        title="Car.gr API",
        description=(
            "Unofficial, browser-backed API for car.gr listings (cars and motorcycles). "
            "car.gr's internal JSON endpoints are undocumented and may change. "
            "Use responsibly and in accordance with car.gr's Terms of Service; automated "
            "access to /api/ paths is disallowed by robots.txt."
        ),
        version=__version__,
        lifespan=lifespan,
    )
    app.state.service = svc
    app.state.settings = app_settings

    @app.exception_handler(FilterValidationError)
    async def _filter_validation_handler(_request: Request, exc: FilterValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "detail": {
                    "message": "Invalid filter parameters.",
                    "errors": exc.errors,
                }
            },
        )

    @app.exception_handler(CarGrNotFoundError)
    async def _not_found_handler(_request: Request, exc: CarGrNotFoundError):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(CarGrBlockedError)
    async def _blocked_handler(_request: Request, exc: CarGrBlockedError):
        logger.warning("Request blocked upstream: %s", exc)
        return JSONResponse(
            status_code=503,
            content={"detail": str(exc)},
            headers={"Retry-After": "60"},
        )

    @app.exception_handler(CarGrTransportError)
    async def _transport_handler(_request: Request, exc: CarGrTransportError):
        logger.warning("Transport error: %s", exc)
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(CarGrUpstreamError)
    async def _upstream_handler(_request: Request, exc: CarGrUpstreamError):
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    @app.exception_handler(CarGrError)
    async def _generic_cargr_handler(_request: Request, exc: CarGrError):
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    def get_service(request: Request) -> CarGrService:
        return request.app.state.service

    @app.get("/", include_in_schema=False)
    async def root():
        return {
            "name": "Car.gr API",
            "version": __version__,
            "docs": "/docs",
            "openapi": "/openapi.json",
            "vehicle_types": "/api/v2/vehicle-types",
        }

    @app.get("/health", tags=["meta"])
    async def health():
        return {"status": "ok", "version": __version__}

    @app.get(
        "/api/v2/vehicle-types",
        response_model=list[VehicleTypeInfo],
        operation_id="list_vehicle_types",
        tags=["meta"],
    )
    async def list_vehicle_types():
        """List supported vehicle types (cars and motorcycles) and their category IDs."""
        return CarGrService.list_vehicle_types()

    @app.get(
        "/api/v2/{vehicle_type}/filters",
        response_model=FiltersResponse,
        operation_id="get_vehicle_filters",
        tags=["filters"],
    )
    async def get_filters(
        vehicle_type: VehicleType,
        request: Request,
        refresh: bool = Query(False, description="Bypass caches and fetch a fresh filter schema."),
        filters_json: str | None = Query(None, description=_FILTERS_JSON_DESCRIPTION),
    ):
        """Return the full filter schema, sort options and valid values for a vehicle type.

        You can pass filter parameters (or filters_json) to get option counts and selected
        state reflected for a narrowed search. Always use this endpoint to discover valid IDs
        and values before calling search; do not guess make/model/feature IDs.
        """
        pairs = _collect_filter_pairs(request, {"refresh", "filters_json"})
        return await get_service(request).get_filters(vehicle_type, pairs, refresh=refresh)

    @app.get(
        "/api/v2/{vehicle_type}/makes",
        response_model=MakesResponse,
        operation_id="get_vehicle_makes",
        tags=["filters"],
    )
    async def get_makes(vehicle_type: VehicleType, request: Request):
        """List all makes for a vehicle type with their numeric make IDs and listing counts."""
        return await get_service(request).get_makes(vehicle_type)

    @app.get(
        "/api/v2/{vehicle_type}/makes/{make_id}/models",
        response_model=ModelsResponse,
        operation_id="get_vehicle_models",
        tags=["filters"],
    )
    async def get_models(
        vehicle_type: VehicleType,
        request: Request,
        make_id: int = Path(..., ge=1, description="Make ID from /makes."),
    ):
        """List models for a specific make ID."""
        return await get_service(request).get_models(vehicle_type, make_id)

    @app.get(
        "/api/v2/{vehicle_type}/search",
        response_model=SearchResponse,
        operation_id="search_listings",
        tags=["listings"],
    )
    async def search_listings(
        vehicle_type: VehicleType,
        request: Request,
        page: int = Query(
            1,
            ge=1,
            le=app_settings.max_pages,
            description="1-based page number (maps to car.gr 'pg').",
        ),
        sort: str | None = Query(
            None,
            description="Sort option from /filters sort_fields, e.g. dm, pra, prd, cr, popularity, red, rea, ma, mid, mia, pod, poa.",
        ),
        include_promoted: bool = Query(
            True,
            description="Whether to include promoted placements in items. Pagination.total counts organic listings only.",
        ),
        filters_json: str | None = Query(None, description=_FILTERS_JSON_DESCRIPTION),
    ):
        """Search listings using validated car.gr filter parameters.

        Pass filters as ordinary query parameters. Repeat a parameter for multi-select filters
        (e.g. fuel_type=1&fuel_type=2). Range filters accept -from and -to bounds
        (e.g. price-from=5000&price-to=10000) and also the bare exact-value form
        (e.g. price=10000, doors=5). Category body subtypes can be selected with category
        (or its car.gr aliases subcategory/c/ca). Underscores and hyphens are interchangeable
        in filter names. Call /filters to discover valid filter names and option values, /makes
        and /makes/{make_id}/models for vehicle make/model IDs.
        """
        pairs = _collect_filter_pairs(request, {"page", "sort", "include_promoted", "filters_json"})
        return await get_service(request).search(
            vehicle_type,
            pairs,
            page=page,
            sort=sort,
            include_promoted=include_promoted,
        )

    @app.get(
        "/api/v2/{vehicle_type}/suggest",
        response_model=SuggestResponse,
        operation_id="suggest_search_terms",
        tags=["listings"],
    )
    async def suggest(
        vehicle_type: VehicleType,
        request: Request,
        q: str = Query(..., min_length=1, max_length=200, description="Partial text / search term."),
    ):
        """Get car.gr search suggestions (autocomplete) for a vehicle type."""
        return await get_service(request).suggest(vehicle_type, q)

    @app.get(
        "/api/v2/listings/{listing_id}",
        response_model=ListingDetail,
        operation_id="get_listing_details",
        tags=["listings"],
    )
    async def get_listing(
        request: Request,
        listing_id: int = Path(..., ge=1, description="Numeric listing id."),
    ):
        """Get full details for a car or motorcycle listing by its numeric ID."""
        return await get_service(request).get_listing(listing_id)

    from fastapi_mcp import FastApiMCP

    mcp = FastApiMCP(
        app,
        name="Car.gr MCP",
        description=(
            "MCP server for searching car.gr car and motorcycle listings. "
            "Call get_vehicle_filters first to discover filter names and values, and "
            "use get_vehicle_makes/get_vehicle_models for make and model IDs."
        ),
    )
    mcp.mount_http()

    return app


app = create_app()


def run() -> None:
    import uvicorn

    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("cargr.app:app", host=host, port=port)
