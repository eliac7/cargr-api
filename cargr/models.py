"""Pydantic response and domain models for the car.gr API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Vehicle types / filters
# ---------------------------------------------------------------------------


class VehicleTypeInfo(BaseModel):
    id: str = Field(..., description="Vehicle type key used in API paths, e.g. 'cars' or 'bikes'.")
    name: str
    plural_name: str
    category_id: int = Field(..., description="car.gr root category id (15001 cars, 15002 bikes).")
    website_path: str
    listing_view_path: str


class FacetOptionChild(BaseModel):
    label: str = Field(..., description="Human-readable label as returned by car.gr.")
    value: str = Field(..., description="Value to pass as a query parameter for this filter.")
    count: int | None = Field(None, description="Number of matching listings / category count when provided.")
    image: str | None = None


class FacetOption(FacetOptionChild):
    children: list[FacetOptionChild] | None = Field(
        None, description="Nested options (for example models under a selected make)."
    )


class Facet(BaseModel):
    name: str = Field(..., description="car.gr facet identifier.")
    label: str | None = Field(None, description="Localised facet label.")
    facet_type: str = Field(..., description="car.gr internal handler type (useful for debugging changes).")
    input: Literal[
        "text",
        "select",
        "range",
        "grouped",
        "make_model",
        "category",
        "postcode_distance",
        "boolean",
    ]
    accepts: list[str] = Field(
        ...,
        description="Query parameter names accepted by the API for this filter (including -from/-to bounds).",
    )
    multi: bool = False
    selected: Any | None = Field(None, description="Currently selected value(s) as normalised by car.gr.")
    is_selected: bool = False
    options: list[FacetOption] | None = None
    ranges: list[FacetOption] | None = None
    groups: dict[str, list[FacetOption]] | None = None
    unit: str | None = None
    important: bool = False
    visible: bool = True
    advanced: bool = False
    strict: bool = False


class SortField(BaseModel):
    value: str
    label: str
    direction: str | None = None
    selected: bool = False
    order: float | None = None


class CategoryInfo(BaseModel):
    id: int
    parent_id: int | None = None
    name: str | None = None
    human_name: str | None = None
    human_name_plural: str | None = None
    plural_name: str | None = None
    human_path: str | None = None
    category_ids: list[int] = Field(default_factory=list)


class FiltersResponse(BaseModel):
    vehicle_type: str
    title: str | None = None
    category: CategoryInfo
    sort_fields: list[SortField]
    facets: list[Facet]
    applied_filters: dict[str, list[str]] = Field(
        default_factory=dict, description="Validated filter values used to compute this response."
    )


class MakesResponse(BaseModel):
    vehicle_type: str
    makes: list[FacetOption]


class ModelsResponse(BaseModel):
    vehicle_type: str
    make_id: str
    make_name: str
    models: list[FacetOption]


# ---------------------------------------------------------------------------
# Listings
# ---------------------------------------------------------------------------


class KeyFeature(BaseModel):
    key: str
    label: str | None = None
    value: Any = None
    extra: dict[str, Any] | None = None


class PromotionInfo(BaseModel):
    is_active: bool = False
    tier: str | None = None
    expires: str | None = None
    started: str | None = None
    days_remaining: int | None = None


class Location(BaseModel):
    label: str | None = None
    address: str | None = None
    city: str | None = None
    sublocation: str | None = None
    prefecture: str | None = None
    region: str | None = None
    postcode: str | None = None
    country: str | None = None
    country_code: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    exact_location: bool | None = None


class SellerSummary(BaseModel):
    id: int | None = None
    type: str | None = None
    name: str | None = None
    is_dealer: bool = False
    profile_url: str | None = None
    avatar: str | None = None
    subscription_tier: str | None = None
    member_since: str | None = None


class SellerVerification(BaseModel):
    telephone_verified: bool | None = None
    credit_card_verified: bool | None = None


class Seller(BaseModel):
    id: int | None = None
    type: str | None = None
    name: str | None = None
    is_dealer: bool = False
    address: str | None = None
    telephone: str | None = None
    has_public_telephone: bool | None = None
    only_contact_via_messages: bool | None = None
    can_receive_messages: bool | None = None
    classifieds_count: int | None = None
    profile_url: str | None = None
    member_since: str | None = None
    subscription_tier: str | None = None
    avatar: str | None = None
    verification: SellerVerification | None = None
    location: Location | None = None


class ListingSummary(BaseModel):
    id: int
    position: int | None = Field(None, description="1-based position in the returned rows for this page.")
    title: str
    url: str
    vehicle_type: str | None = None
    category: str | None = None
    category_id: int | None = None
    category_ids: list[int] = Field(default_factory=list)
    make: str | None = None
    model: str | None = None
    variant: str | None = None
    year: int | None = None
    registration: str | None = None
    price: int | None = None
    price_formatted: str | None = None
    price_debatable: bool = False
    price_without_vat: bool = False
    mileage_km: int | None = None
    mileage_raw: str | None = None
    engine_size_cc: int | None = None
    engine_size_raw: str | None = None
    engine_power_hp: int | None = None
    engine_power_raw: str | None = None
    fuel_type: str | None = None
    gearbox_type: str | None = None
    crashed: bool | None = None
    is_new: bool = False
    offer_type: str | None = None
    location: Location = Field(default_factory=Location)
    seller: SellerSummary = Field(default_factory=SellerSummary)
    thumbnail: str | None = None
    photos_count: int | None = None
    is_promoted: bool = False
    promotion: PromotionInfo | None = None
    created_at: str | None = None
    modified_at: str | None = None
    has_photos: bool | None = None
    has_360_photos: bool | None = None
    has_certificate: bool | None = None
    has_finance: bool | None = None
    has_leasing: bool | None = None
    short_description: str | None = None
    key_features: list[KeyFeature] = Field(default_factory=list)


class ListingPriceDetails(BaseModel):
    raw: int | None = None
    formatted: str | None = None
    debatable: bool = False
    without_vat: bool = False
    ask_price: bool = False
    foreign_numbers: bool = False
    wholesale: int | None = None
    parked: int | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class VehicleCondition(BaseModel):
    label: str | None = None
    is_new: bool = False
    is_used: bool = False


class Specification(BaseModel):
    name: str
    label: str | None = None
    value: Any = None
    raw_value: Any | None = None
    extra: dict[str, Any] | None = None


class ExtraFeature(BaseModel):
    id: int | None = None
    name: str
    value: str


class ListingDetail(BaseModel):
    id: int
    title: str
    url: str
    vehicle_type: str | None = None
    category: str | None = None
    category_id: int | None = None
    category_ids: list[int] = Field(default_factory=list)
    make: str | None = None
    model: str | None = None
    variant: str | None = None
    year: int | None = None
    registration: str | None = None
    price: int | None = None
    price_formatted: str | None = None
    price_details: ListingPriceDetails = Field(default_factory=ListingPriceDetails)
    condition: VehicleCondition = Field(default_factory=VehicleCondition)
    crashed: bool = False
    offer_type: str | None = None
    description: str | None = None
    description_format: str | None = None
    description_language: str | None = None
    specifications: list[Specification] = Field(default_factory=list)
    key_features: list[KeyFeature] = Field(default_factory=list)
    extras: list[ExtraFeature] = Field(default_factory=list)
    photos: list[str] = Field(default_factory=list)
    photo_patterns: list[str] = Field(default_factory=list)
    videos: list[Any] = Field(default_factory=list)
    seller: Seller = Field(default_factory=Seller)
    location: Location = Field(default_factory=Location)
    views: int | None = None
    modified_at: str | None = None
    tags: list[Any] = Field(default_factory=list)
    price_check: dict[str, Any] | None = None
    finance: dict[str, Any] | None = None
    leasing: dict[str, Any] | None = None
    ai_insights: dict[str, Any] | None = None
    extra_specifications: list[Specification] = Field(default_factory=list)


class Pagination(BaseModel):
    page: int
    per_page: int
    total: int
    total_pages: int = Field(..., description="Ceiling of total / per_page (may exceed max accessible pages).")
    max_pages: int = Field(..., description="Maximum page number accepted by car.gr (usually 300).")
    has_next: bool
    has_previous: bool


class SearchResponse(BaseModel):
    vehicle_type: str
    items: list[ListingSummary]
    pagination: Pagination
    sort: str
    applied_filters: dict[str, list[str]] = Field(default_factory=dict)
    promoted_count: int = Field(
        0, description="Number of promoted rows present in the upstream page (before include_promoted filtering)."
    )


class Suggestion(BaseModel):
    text: str
    query: str | None = None
    category_id: str | None = None
    category_name: str | None = None
    seo_url: str | None = None
    count: int | None = None
    is_fuzzy: bool | None = None
    tags: list[str] = Field(default_factory=list)
    raw_value: dict[str, Any] = Field(default_factory=dict)


class SuggestResponse(BaseModel):
    vehicle_type: str
    query: str
    suggestions: list[Suggestion]
