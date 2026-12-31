"""Mapping helpers from raw car.gr JSON payloads to stable API models."""

from __future__ import annotations

import math
import re
from typing import Any
from urllib.parse import urlsplit

from .models import (
    CategoryInfo,
    ExtraFeature,
    Facet,
    FacetOption,
    FacetOptionChild,
    FiltersResponse,
    KeyFeature,
    ListingDetail,
    ListingPriceDetails,
    ListingSummary,
    Location,
    MakesResponse,
    ModelsResponse,
    Pagination,
    PromotionInfo,
    SearchResponse,
    Seller,
    SellerSummary,
    SellerVerification,
    SortField,
    Specification,
    SuggestResponse,
    Suggestion,
    VehicleCondition,
)
from .vehicle_types import VehicleTypeConfig, vehicle_type_from_category_ids

_RANGE_HANDLER_TYPES = {
    "PriceSearchHandler",
    "VehicleRegistrationSearchHandler",
    "EngineSizeSearchHandler",
    "EnginePowerSearchHandler",
    "RangeSearchHandler",
    "CirculationTaxSearchHandler",
    "DiscountSearchHandler",
    "GoogleRatingSearchHandler",
}
_GROUPED_HANDLER_TYPES = {
    "LeasingOptionsSearchHandler",
    "FinanceOptionsSearchHandler",
}


# ---------------------------------------------------------------------------
# Primitive helpers
# ---------------------------------------------------------------------------


def _to_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else int(value)
    text = str(value).strip()
    if not text:
        return None
    match = re.search(r"-?\d[\d.,]*", text)
    if not match:
        return None
    digits = re.sub(r"\D", "", match.group(0))
    if digits == "" or digits == "-":
        return None
    try:
        return int(digits)
    except ValueError:
        return None


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        if isinstance(value, bool):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _year_from_text(text: Any) -> int | None:
    if text is None:
        return None
    match = re.search(r"(?:19|20)\d{2}", str(text))
    return int(match.group(0)) if match else None


def _absolute_url(base_url: str, raw_url: str | None, *, strip_query: bool = True) -> str:
    if not raw_url:
        return ""
    url = str(raw_url)
    if strip_query:
        url = url.split("?", 1)[0].split("#", 1)[0]
    if url.startswith("http://") or url.startswith("https://"):
        return url
    if not url.startswith("/"):
        url = "/" + url
    return base_url.rstrip("/") + url


def _parse_postcode(*texts: Any) -> str | None:
    for text in texts:
        if not text:
            continue
        match = re.search(r"\b(\d{5})\b", str(text))
        if match:
            return match.group(1)
    return None


def _parse_key_features(items: Any) -> list[KeyFeature]:
    result: list[KeyFeature] = []
    if not isinstance(items, list):
        return result
    for item in items:
        if not isinstance(item, dict) or not item.get("key"):
            continue
        result.append(
            KeyFeature(
                key=str(item.get("key")),
                label=item.get("label"),
                value=item.get("value"),
                extra=item.get("extra") if isinstance(item.get("extra"), dict) else None,
            )
        )
    return result


def _key_feature_map(items: list[KeyFeature]) -> dict[str, Any]:
    return {item.key: item.value for item in items}


def _map_seller_summary(raw: Any) -> SellerSummary:
    if not isinstance(raw, dict):
        return SellerSummary()
    seller_type = raw.get("type")
    verification = raw.get("verification") if isinstance(raw.get("verification"), dict) else {}
    return SellerSummary(
        id=_to_int(raw.get("id")),
        type=seller_type,
        name=raw.get("name"),
        is_dealer=str(seller_type).lower() == "dealer" if seller_type is not None else False,
        profile_url=raw.get("profile_url"),
        avatar=raw.get("avatar") or raw.get("logo"),
        subscription_tier=raw.get("subscription_tier"),
        member_since=raw.get("user_since"),
    )


def _map_location(raw_loc: Any, address: str | None = None) -> Location | None:
    if not isinstance(raw_loc, dict) or not raw_loc:
        return None
    region = raw_loc.get("region") if isinstance(raw_loc.get("region"), dict) else {}
    lat = raw_loc.get("lat")
    if lat is None:
        lat = raw_loc.get("latitude")
    lon = raw_loc.get("lon")
    if lon is None:
        lon = raw_loc.get("lng")
    if lon is None:
        lon = raw_loc.get("longitude")
    return Location(
        label=(
            raw_loc.get("long_pretty_name")
            or raw_loc.get("pretty_name")
            or address
            or raw_loc.get("city")
        ),
        address=address or raw_loc.get("address"),
        city=raw_loc.get("city"),
        sublocation=raw_loc.get("sublocation"),
        prefecture=raw_loc.get("prefecture"),
        region=region.get("name"),
        postcode=raw_loc.get("postcode"),
        country=raw_loc.get("country"),
        country_code=raw_loc.get("country_code"),
        latitude=_to_float(lat),
        longitude=_to_float(lon),
    )


def _map_telephone(raw: dict[str, Any]) -> str | None:
    """Normalise seller phone fields, which may be strings or structured dicts.

    Never expose a number when car.gr marks it as not public / not shown.
    """
    if raw.get("has_public_telephone") is False:
        return None
    for key in ("telephone1", "telephone2"):
        value = raw.get(key)
        if value is None:
            continue
        if isinstance(value, dict):
            hidden_flags = (
                value.get("show_to_public"),
                value.get("is_show_to_public"),
                value.get("_show_to_public"),
                value.get("public"),
            )
            if any(flag is False for flag in hidden_flags):
                continue
            number = value.get("telephone") or value.get("number") or value.get("phone")
            if number:
                return str(number).strip() or None
        elif isinstance(value, (str, int)):
            text = str(value).strip()
            if text:
                return text
    return None


def _map_seller(raw: Any, row_seller: Any = None) -> Seller:
    raw = raw if isinstance(raw, dict) else {}
    row_seller = row_seller if isinstance(row_seller, dict) else {}
    seller_type = raw.get("type") or row_seller.get("type")
    verification = raw.get("verification") if isinstance(raw.get("verification"), dict) else None
    location = _map_location(raw.get("location"), raw.get("address"))
    telephone = _map_telephone(raw)
    return Seller(
        id=_to_int(raw.get("id") or row_seller.get("id")),
        type=seller_type,
        name=raw.get("name") or row_seller.get("name"),
        is_dealer=str(seller_type).lower() == "dealer" if seller_type is not None else False,
        address=raw.get("address") or row_seller.get("address"),
        telephone=telephone,
        has_public_telephone=raw.get("has_public_telephone"),
        only_contact_via_messages=raw.get("only_contact_via_messages"),
        can_receive_messages=raw.get("can_receive_messages"),
        classifieds_count=_to_int(raw.get("classifieds_count") or row_seller.get("classifieds_count")),
        profile_url=raw.get("profile_url") or row_seller.get("profile_url"),
        member_since=raw.get("user_since") or row_seller.get("user_since"),
        subscription_tier=raw.get("subscription_tier") or row_seller.get("subscription_tier"),
        avatar=raw.get("avatar") or raw.get("logo") or row_seller.get("avatar") or row_seller.get("logo"),
        verification=(
            SellerVerification(
                telephone_verified=verification.get("telephone_verified"),
                credit_card_verified=verification.get("credit_card_verified"),
            )
            if verification is not None
            else None
        ),
        location=location,
    )


# ---------------------------------------------------------------------------
# Search listings
# ---------------------------------------------------------------------------


def map_summary_listing(raw: dict[str, Any], base_url: str, position: int | None = None) -> ListingSummary:
    key_features = _parse_key_features(raw.get("key_features"))
    kf = _key_feature_map(key_features)
    title_parts = raw.get("title_parts") if isinstance(raw.get("title_parts"), dict) else {}
    category_ids = [int(x) for x in (raw.get("category_ids") or []) if str(x).isdigit()]
    final_ids = raw.get("all_final_category_ids") or []
    category_id = _to_int(final_ids[0]) if final_ids else (category_ids[-1] if category_ids else None)
    vehicle_type = vehicle_type_from_category_ids(category_ids)

    gearbox = kf.get("gearbox_type")
    fuel_type = raw.get("fueltype") or kf.get("fuel_type")
    engine_power_raw = raw.get("engine_power") or kf.get("engine_power")
    registration = raw.get("registration") or kf.get("registration")
    year = _to_int(title_parts.get("year")) or _year_from_text(registration)

    price_raw = _to_int(raw.get("raw_price"))
    price_formatted = raw.get("price")
    if price_raw is None:
        price_raw = _to_int(price_formatted)

    thumb_urls = []
    thumbs = raw.get("thumbs")
    if isinstance(thumbs, dict) and isinstance(thumbs.get("urls"), list):
        thumb_urls = thumbs["urls"]

    geo_wrapper = raw.get("geolocation") if isinstance(raw.get("geolocation"), dict) else {}
    geo = geo_wrapper.get("geolocation") if isinstance(geo_wrapper.get("geolocation"), dict) else {}
    address = raw.get("address")
    address_long = raw.get("address_long")
    location = Location(
        label=address_long or address,
        address=address,
        postcode=_parse_postcode(address_long, address),
        latitude=_to_float(geo.get("lat")),
        longitude=_to_float(geo.get("lon")),
        exact_location=geo_wrapper.get("exact_location"),
    )

    promo_raw = raw.get("promotion") if isinstance(raw.get("promotion"), dict) else None
    active_promo = (
        promo_raw.get("active_promotion")
        if isinstance(promo_raw, dict) and isinstance(promo_raw.get("active_promotion"), dict)
        else {}
    )
    is_promoted = bool(raw.get("from_promotion")) or bool(active_promo.get("is_promoted"))
    promotion = None
    if promo_raw is not None or is_promoted:
        promotion = PromotionInfo(
            is_active=is_promoted,
            tier=active_promo.get("tier"),
            expires=active_promo.get("expires"),
            started=active_promo.get("started"),
            days_remaining=_to_int(active_promo.get("days_remaining")),
        )

    return ListingSummary(
        id=int(raw.get("id")),
        position=position,
        title=raw.get("title") or "",
        url=_absolute_url(base_url, raw.get("seo_url") or raw.get("url_slug")),
        vehicle_type=vehicle_type.value if vehicle_type else raw.get("vtype_xyma_or_part"),
        category=raw.get("category"),
        category_id=category_id,
        category_ids=category_ids,
        make=title_parts.get("make"),
        model=title_parts.get("model"),
        variant=title_parts.get("variant"),
        year=year,
        registration=registration,
        price=price_raw,
        price_formatted=price_formatted,
        price_debatable=bool(raw.get("price_debatable")),
        price_without_vat=bool(raw.get("without_vat")),
        mileage_km=_to_int(raw.get("mileage") or kf.get("mileage")),
        mileage_raw=raw.get("mileage") or kf.get("mileage"),
        engine_size_cc=_to_int(raw.get("engine_size") or kf.get("engine_size")),
        engine_size_raw=raw.get("engine_size") or kf.get("engine_size"),
        engine_power_hp=_to_int(engine_power_raw),
        engine_power_raw=engine_power_raw,
        fuel_type=str(fuel_type) if fuel_type is not None else None,
        gearbox_type=str(gearbox) if gearbox is not None else None,
        crashed=raw.get("crashed") if raw.get("crashed") in (True, False) else None,
        is_new=bool(raw.get("is_new")),
        offer_type=raw.get("offertype"),
        location=location,
        seller=_map_seller_summary(raw.get("seller")),
        thumbnail=raw.get("thumb"),
        photos_count=len(thumb_urls) if thumb_urls else None,
        is_promoted=is_promoted,
        promotion=promotion,
        created_at=raw.get("created"),
        modified_at=raw.get("modified"),
        has_photos=raw.get("has_photos"),
        has_360_photos=raw.get("has_360photos"),
        has_certificate=raw.get("has_certificate"),
        has_finance=raw.get("has_finance"),
        has_leasing=raw.get("has_leasing"),
        short_description=raw.get("short_description"),
        key_features=key_features,
    )


def map_search_response(
    raw_data: dict[str, Any],
    *,
    vehicle_type: VehicleTypeConfig,
    requested_page: int,
    sort: str,
    applied_filters: dict[str, list[str]],
    include_promoted: bool,
    base_url: str,
) -> SearchResponse:
    results = raw_data.get("results") if isinstance(raw_data.get("results"), dict) else {}
    raw_rows = results.get("rows") if isinstance(results.get("rows"), list) else []
    summaries: list[ListingSummary] = []
    promoted_count = 0
    for idx, row in enumerate(raw_rows, start=1):
        if not isinstance(row, dict) or row.get("id") is None:
            continue
        summary = map_summary_listing(row, base_url, position=idx)
        if summary.is_promoted:
            promoted_count += 1
        if include_promoted or not summary.is_promoted:
            summaries.append(summary)

    pagination_raw = results.get("pagination") if isinstance(results.get("pagination"), dict) else {}
    page = _to_int(pagination_raw.get("page")) or requested_page
    per_page = _to_int(pagination_raw.get("per_page")) or 24
    total = _to_int(pagination_raw.get("total")) or 0
    max_pages = _to_int(pagination_raw.get("max_pages")) or 300
    total_pages = math.ceil(total / per_page) if per_page > 0 else 0
    is_last_page = bool(pagination_raw.get("is_last_page")) or page >= max_pages
    has_next = (not is_last_page) and page < total_pages and page < max_pages
    pagination = Pagination(
        page=page,
        per_page=per_page,
        total=total,
        total_pages=total_pages,
        max_pages=max_pages,
        has_next=has_next,
        has_previous=page > 1,
    )
    return SearchResponse(
        vehicle_type=vehicle_type.id.value,
        items=summaries,
        pagination=pagination,
        sort=sort,
        applied_filters=applied_filters,
        promoted_count=promoted_count,
    )


# ---------------------------------------------------------------------------
# Listing detail
# ---------------------------------------------------------------------------


def _map_specifications(items: Any) -> list[Specification]:
    result: list[Specification] = []
    if not isinstance(items, list):
        return result
    for item in items:
        if not isinstance(item, dict):
            continue
        result.append(
            Specification(
                name=str(item.get("name") or ""),
                label=item.get("label"),
                value=item.get("value"),
                raw_value=item.get("raw_value"),
                extra=item.get("extra") if isinstance(item.get("extra"), dict) else None,
            )
        )
    return result


def _extract_photo_patterns(classified: dict[str, Any]) -> list[str]:
    patterns = classified.get("thumbs_patterns")
    if isinstance(patterns, dict) and isinstance(patterns.get("urls"), list):
        return [str(u) for u in patterns["urls"] if u]
    compact = classified.get("photos_compact")
    if isinstance(compact, dict):
        native = compact.get("native")
        if isinstance(native, dict) and isinstance(native.get("photos"), list):
            return [
                str(p.get("url"))
                for p in native["photos"]
                if isinstance(p, dict) and p.get("url")
            ]
    return []


def map_listing_detail(raw_data: dict[str, Any], base_url: str, listing_id: int | None = None) -> ListingDetail:
    classified = raw_data.get("classified") if isinstance(raw_data.get("classified"), dict) else {}
    seller_raw = raw_data.get("seller")
    stats = raw_data.get("stats") if isinstance(raw_data.get("stats"), dict) else {}
    extra_specs = _map_specifications(classified.get("extra_specifications"))

    title_parts = classified.get("title_parts") if isinstance(classified.get("title_parts"), dict) else {}
    category_ids = [int(x) for x in (classified.get("category_ids") or []) if str(x).isdigit()]
    vehicle_type = vehicle_type_from_category_ids(category_ids)
    key_features = _parse_key_features(classified.get("key_features"))
    kf = _key_feature_map(key_features)
    specs = _map_specifications(classified.get("specifications"))

    category_name = None
    for spec in specs:
        if spec.name == "category" and isinstance(spec.value, list) and spec.value:
            first = spec.value[0]
            if isinstance(first, dict):
                category_obj = first.get("category") if isinstance(first.get("category"), dict) else {}
                category_name = category_obj.get("human_name_plural") or category_obj.get("human_name")
                break
    if not category_name:
        category_name = kf.get("category")

    price_raw_obj = classified.get("price") if isinstance(classified.get("price"), dict) else {}
    price_extra = price_raw_obj.get("extra") if isinstance(price_raw_obj.get("extra"), dict) else {}
    raw_price = _to_int(price_extra.get("raw_price"))
    if raw_price is None:
        raw_price = _to_int(price_raw_obj.get("value"))
    price_formatted = price_raw_obj.get("value")
    price_details = ListingPriceDetails(
        raw=raw_price,
        formatted=price_formatted,
        debatable=bool(price_extra.get("debatable")),
        without_vat=bool(price_extra.get("without_vat")),
        ask_price=bool(price_extra.get("ask_price")),
        foreign_numbers=bool(price_extra.get("foreign_numbers")),
        wholesale=_to_int(price_extra.get("raw_price_wholesale")),
        parked=_to_int(price_extra.get("raw_price_parked_raw")),
        extra=price_extra,
    )

    condition_raw = classified.get("condition") if isinstance(classified.get("condition"), dict) else {}
    condition = VehicleCondition(
        label=condition_raw.get("value"),
        is_new=bool(condition_raw.get("is_new")),
        is_used=bool(condition_raw.get("is_used")),
    )

    description_raw = classified.get("description") if isinstance(classified.get("description"), dict) else {}
    patterns = _extract_photo_patterns(classified)
    photos = [p.replace("{size}", "z") for p in patterns]
    if not photos:
        seo = classified.get("seo_json_ld") if isinstance(classified.get("seo_json_ld"), dict) else {}
        images = seo.get("image")
        if isinstance(images, list):
            photos = [str(u) for u in images if u]

    extra_features: list[ExtraFeature] = []
    for item in classified.get("extras") or []:
        if not isinstance(item, dict):
            continue
        extra_features.append(
            ExtraFeature(
                id=_to_int(item.get("key")),
                name=str(item.get("name") or ""),
                value=str(item.get("value") or ""),
            )
        )

    seller = _map_seller(seller_raw)
    location = (
        _map_location(classified.get("location"))
        or seller.location
        or _map_location(raw_data.get("location"))
        or Location(label=classified.get("address_long") or classified.get("address"))
    )
    if location.latitude is None or location.longitude is None:
        geo_wrapper = raw_data.get("geolocation") if isinstance(raw_data.get("geolocation"), dict) else {}
        geo = geo_wrapper.get("geolocation") if isinstance(geo_wrapper.get("geolocation"), dict) else {}
        if geo:
            location = location.model_copy(
                update={
                    "latitude": _to_float(geo.get("lat")),
                    "longitude": _to_float(geo.get("lon")),
                    "exact_location": geo_wrapper.get("exact_location"),
                }
            )

    registration = kf.get("registration")
    if registration is None:
        for spec in specs:
            if spec.name == "registration":
                registration = spec.value
                break
    year = _to_int(title_parts.get("year")) or _year_from_text(registration)

    views = _to_int(stats.get("views"))
    if views is None:
        for spec in extra_specs:
            if spec.name == "views":
                views = _to_int(spec.value)
                break
    modified_at = stats.get("modified")
    if modified_at is None:
        for spec in extra_specs:
            if spec.name == "modified":
                modified_at = spec.value
                break

    seo = classified.get("seo_json_ld") if isinstance(classified.get("seo_json_ld"), dict) else {}
    canonical_url = raw_data.get("seo_url") or seo.get("url")
    if not canonical_url and listing_id is not None:
        canonical_url = f"/{listing_id}"

    return ListingDetail(
        id=_to_int(classified.get("id")) or int(listing_id or 0),
        title=classified.get("title") or "",
        url=_absolute_url(base_url, canonical_url),
        vehicle_type=vehicle_type.value if vehicle_type else None,
        category=category_name,
        category_id=category_ids[-1] if category_ids else None,
        category_ids=category_ids,
        make=title_parts.get("make"),
        model=title_parts.get("model"),
        variant=title_parts.get("variant"),
        year=year,
        registration=str(registration) if registration is not None else None,
        price=raw_price,
        price_formatted=price_formatted,
        price_details=price_details,
        condition=condition,
        crashed=bool(classified.get("crashed")),
        offer_type=classified.get("offertype"),
        description=description_raw.get("content"),
        description_format=description_raw.get("format"),
        description_language=description_raw.get("language"),
        specifications=specs,
        key_features=key_features,
        extras=extra_features,
        photos=photos,
        photo_patterns=patterns,
        videos=classified.get("videos") or [],
        seller=seller,
        location=location,
        views=views,
        modified_at=modified_at,
        tags=classified.get("tags") or [],
        price_check=classified.get("price_check") if isinstance(classified.get("price_check"), dict) else None,
        finance=classified.get("finance") if isinstance(classified.get("finance"), dict) else None,
        leasing=classified.get("leasing") if isinstance(classified.get("leasing"), dict) else None,
        ai_insights=classified.get("ai_insights") if isinstance(classified.get("ai_insights"), dict) else None,
        extra_specifications=extra_specs,
    )


# ---------------------------------------------------------------------------
# Filters and facet schema
# ---------------------------------------------------------------------------


def _map_option_child(item: Any) -> FacetOptionChild | None:
    if not isinstance(item, dict):
        return None
    value = item.get("v")
    if value is None:
        return None
    count = item.get("c")
    if not isinstance(count, int) or count < 0:
        count = None
    return FacetOptionChild(
        label=str(item.get("n") if item.get("n") is not None else value),
        value=str(value),
        count=count,
        image=item.get("img"),
    )


def _map_option(item: Any) -> FacetOption | None:
    base = _map_option_child(item)
    if base is None:
        return None
    children_raw = item.get("k")
    children = None
    if isinstance(children_raw, list):
        mapped_children = [_map_option_child(child) for child in children_raw]
        children = [child for child in mapped_children if child is not None] or None
    return FacetOption(**base.model_dump(), children=children)


def _map_option_list(items: Any) -> list[FacetOption]:
    if not isinstance(items, list):
        return []
    result = []
    for item in items:
        option = _map_option(item)
        if option is not None:
            result.append(option)
    return result


def _facet_accepts(raw: dict[str, Any], input_kind: str) -> list[str]:
    name = str(raw.get("name") or "")
    url_args = [str(a) for a in (raw.get("urlarg_names") or [])]
    if input_kind == "range":
        primary = url_args[0] if url_args else name
        return [primary, f"{primary}-from", f"{primary}-to"]
    if input_kind == "grouped":
        args: list[str] = list(url_args)
        selected = (raw.get("values") or {}).get("selected")
        if isinstance(selected, dict):
            for key in selected.keys():
                if key not in args:
                    args.append(str(key))
        # Keep a deterministic order while preserving insertion.
        return args
    special = {
        "mein": ["q"],
        "for_dealers": ["for-dealers"],
        "makemodel": ["make", "model"],
        "postcode": ["postcode", "distance"],
        "location2": ["location2"],
        "media_types": ["media_types", "hi"],
    }
    if name in special:
        return special[name]
    if not url_args:
        return [name]
    return url_args


def _normalise_facet(raw: dict[str, Any]) -> Facet:
    name = str(raw.get("name") or "")
    facet_type = str(raw.get("type") or "")
    searchables = raw.get("searchables")
    values = raw.get("values") if isinstance(raw.get("values"), dict) else {}
    selected = values.get("selected")

    if facet_type == "SmartFreeTextSearchHandler":
        return Facet(
            name=name,
            label=raw.get("human_name"),
            facet_type=facet_type,
            input="text",
            accepts=["q"],
            multi=False,
            selected=selected,
            is_selected=bool(raw.get("is_selected")),
            unit=raw.get("unit_type"),
            important=bool(raw.get("is_important")),
            visible=bool(raw.get("visible", True)),
            advanced=bool(raw.get("is_advanced")),
            strict=bool(raw.get("strict_values")),
        )

    if facet_type == "ForDealersSearchHandler":
        return Facet(
            name=name,
            label=raw.get("human_name"),
            facet_type=facet_type,
            input="boolean",
            accepts=_facet_accepts(raw, "boolean"),
            multi=False,
            selected=selected,
            is_selected=bool(raw.get("is_selected")),
            unit=raw.get("unit_type"),
            important=bool(raw.get("is_important")),
            visible=bool(raw.get("visible", True)),
            advanced=bool(raw.get("is_advanced")),
            strict=bool(raw.get("strict_values")),
        )

    if facet_type in _RANGE_HANDLER_TYPES:
        options = None
        ranges = None
        if isinstance(searchables, dict):
            options = _map_option_list(searchables.get("values"))
            ranges = _map_option_list(searchables.get("ranges"))
        return Facet(
            name=name,
            label=raw.get("human_name"),
            facet_type=facet_type,
            input="range",
            accepts=_facet_accepts(raw, "range"),
            multi=False,
            selected=selected,
            is_selected=bool(raw.get("is_selected")),
            options=options or None,
            ranges=ranges or None,
            unit=raw.get("unit_type"),
            important=bool(raw.get("is_important")),
            visible=bool(raw.get("visible", True)),
            advanced=bool(raw.get("is_advanced")),
            strict=bool(raw.get("strict_values")),
        )

    if facet_type in _GROUPED_HANDLER_TYPES:
        groups = None
        if isinstance(searchables, dict):
            groups = {
                str(key): _map_option_list(val)
                for key, val in searchables.items()
                if isinstance(val, list)
            }
        return Facet(
            name=name,
            label=raw.get("human_name"),
            facet_type=facet_type,
            input="grouped",
            accepts=_facet_accepts(raw, "grouped"),
            multi=False,
            selected=selected,
            is_selected=bool(raw.get("is_selected")),
            groups=groups or None,
            unit=raw.get("unit_type"),
            important=bool(raw.get("is_important")),
            visible=bool(raw.get("visible", True)),
            advanced=bool(raw.get("is_advanced")),
            strict=bool(raw.get("strict_values")),
        )

    if name == "makemodel":
        return Facet(
            name=name,
            label=raw.get("human_name"),
            facet_type=facet_type,
            input="make_model",
            accepts=["make", "model"],
            multi=False,
            selected=selected,
            is_selected=bool(raw.get("is_selected")),
            options=_map_option_list(searchables),
            unit=raw.get("unit_type"),
            important=bool(raw.get("is_important")),
            visible=bool(raw.get("visible", True)),
            advanced=bool(raw.get("is_advanced")),
            strict=bool(raw.get("strict_values")),
        )

    if name == "category":
        return Facet(
            name=name,
            label=raw.get("human_name"),
            facet_type=facet_type,
            input="category",
            accepts=_facet_accepts(raw, "select"),
            multi=False,
            selected=selected,
            is_selected=bool(raw.get("is_selected")),
            options=_map_option_list(searchables),
            unit=raw.get("unit_type"),
            important=bool(raw.get("is_important")),
            visible=bool(raw.get("visible", True)),
            advanced=bool(raw.get("is_advanced")),
            strict=bool(raw.get("strict_values")),
        )

    if name == "postcode":
        return Facet(
            name=name,
            label=raw.get("human_name"),
            facet_type=facet_type,
            input="postcode_distance",
            accepts=["postcode", "distance"],
            multi=False,
            selected=selected,
            is_selected=bool(raw.get("is_selected")),
            options=_map_option_list(searchables),
            unit=raw.get("unit_type"),
            important=bool(raw.get("is_important")),
            visible=bool(raw.get("visible", True)),
            advanced=bool(raw.get("is_advanced")),
            strict=bool(raw.get("strict_values")),
        )

    return Facet(
        name=name,
        label=raw.get("human_name"),
        facet_type=facet_type,
        input="select",
        accepts=_facet_accepts(raw, "select"),
        multi=bool(raw.get("multicheck")),
        selected=selected,
        is_selected=bool(raw.get("is_selected")),
        options=_map_option_list(searchables) if isinstance(searchables, list) else None,
        unit=raw.get("unit_type"),
        important=bool(raw.get("is_important")),
        visible=bool(raw.get("visible", True)),
        advanced=bool(raw.get("is_advanced")),
        strict=bool(raw.get("strict_values")),
    )


def map_filters_response(
    raw_data: dict[str, Any],
    *,
    vehicle_type: VehicleTypeConfig,
    applied_filters: dict[str, list[str]],
) -> FiltersResponse:
    sort_fields: list[SortField] = []
    for item in raw_data.get("sort_fields") or []:
        if not isinstance(item, dict):
            continue
        sort_fields.append(
            SortField(
                value=str(item.get("value")),
                label=str(item.get("name") or item.get("value")),
                direction=item.get("direction"),
                selected=bool(item.get("selected")),
                order=_to_float(item.get("order")),
            )
        )
    facets: list[Facet] = []
    for raw_facet in raw_data.get("facets") or []:
        if isinstance(raw_facet, dict) and raw_facet.get("name"):
            facets.append(_normalise_facet(raw_facet))
    raw_category = raw_data.get("category") if isinstance(raw_data.get("category"), dict) else {}
    category = CategoryInfo(
        id=_to_int(raw_category.get("id")) or vehicle_type.category_id,
        parent_id=_to_int(raw_category.get("parent_id")),
        name=raw_category.get("name"),
        human_name=raw_category.get("human_name"),
        human_name_plural=raw_category.get("human_name_plural"),
        plural_name=raw_category.get("plural_name"),
        human_path=raw_category.get("human_path"),
        category_ids=[int(x) for x in (raw_data.get("category_ids") or []) if str(x).isdigit()],
    )
    return FiltersResponse(
        vehicle_type=vehicle_type.id.value,
        title=raw_data.get("title"),
        category=category,
        sort_fields=sort_fields,
        facets=facets,
        applied_filters=applied_filters,
    )


def map_makes_response(filters_response: FiltersResponse) -> MakesResponse:
    facet = next((f for f in filters_response.facets if f.name == "makemodel"), None)
    return MakesResponse(
        vehicle_type=filters_response.vehicle_type,
        makes=facet.options if facet and facet.options else [],
    )


def map_models_response(
    raw_data: dict[str, Any],
    *,
    vehicle_type: VehicleTypeConfig,
    make_id: str,
) -> ModelsResponse:
    make_name = ""
    models: list[FacetOption] = []
    for raw_facet in raw_data.get("facets") or []:
        if not isinstance(raw_facet, dict) or raw_facet.get("name") != "makemodel":
            continue
        for item in raw_facet.get("searchables") or []:
            if not isinstance(item, dict):
                continue
            if str(item.get("v")) == str(make_id):
                make_name = str(item.get("n") or "")
                models = _map_option_list(item.get("k"))
                break
        break
    return ModelsResponse(
        vehicle_type=vehicle_type.id.value,
        make_id=str(make_id),
        make_name=make_name,
        models=models,
    )


def map_suggest_response(raw_data: dict[str, Any], vehicle_type: VehicleTypeConfig, query: str) -> SuggestResponse:
    suggestions: list[Suggestion] = []
    for item in raw_data.get("suggestions") or []:
        if not isinstance(item, dict):
            continue
        value = item.get("value") if isinstance(item.get("value"), dict) else {}
        category_obj = item.get("category") if isinstance(item.get("category"), dict) else {}
        category_value = value.get("category")
        category_id = None
        if category_value is not None:
            category_id = str(category_value)
        elif category_obj.get("id") is not None:
            category_id = str(category_obj.get("id"))
        suggestions.append(
            Suggestion(
                text=str(item.get("name") or value.get("q") or ""),
                query=value.get("q") if isinstance(value.get("q"), str) else None,
                category_id=category_id,
                category_name=category_obj.get("human_name_plural") or category_obj.get("human_name"),
                seo_url=item.get("seo_url"),
                count=_to_int(item.get("count")),
                is_fuzzy=item.get("is_fuzzy") if isinstance(item.get("is_fuzzy"), bool) else None,
                tags=[str(t) for t in item.get("tags") or []],
                raw_value=value,
            )
        )
    return SuggestResponse(
        vehicle_type=vehicle_type.id.value,
        query=query,
        suggestions=suggestions,
    )
