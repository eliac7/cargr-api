from cargr.mappers import (
    map_filters_response,
    map_listing_detail,
    map_makes_response,
    map_models_response,
    map_search_response,
    map_suggest_response,
)
from cargr.vehicle_types import VehicleType, get_vehicle_type

from .conftest import load_fixture


def test_map_car_search_summary_and_promotions():
    vc = get_vehicle_type(VehicleType.CARS)
    response = map_search_response(
        load_fixture("cars_search.json")["data"],
        vehicle_type=vc,
        requested_page=1,
        sort="pra",
        applied_filters={},
        include_promoted=True,
        base_url="https://www.car.gr",
    )
    assert len(response.items) == 27
    assert response.promoted_count == 3
    assert response.pagination.page == 1
    assert response.pagination.per_page == 24
    assert response.pagination.total == 152388
    assert response.pagination.max_pages == 300
    assert response.pagination.has_next is True
    assert response.pagination.has_previous is False

    first = response.items[0]
    assert first.id == 58980176
    assert first.vehicle_type == "cars"
    assert first.is_promoted is True
    assert first.promotion is not None and first.promotion.tier == "turbo"
    assert first.url == "https://www.car.gr/classifieds/cars/view/58980176-renault-clio"
    assert "from-promotion" not in first.url
    assert first.price == 12990
    assert first.mileage_km == 80000
    assert first.engine_size_cc == 1000
    assert first.engine_power_hp == 90
    assert first.year == 2023
    assert first.make == "Renault"
    assert first.model == "Clio"
    assert first.seller.is_dealer is True
    assert first.location.latitude is not None
    assert first.location.postcode == "14452"
    assert first.photos_count and first.photos_count > 1


def test_map_search_excludes_promoted_when_requested():
    vc = get_vehicle_type(VehicleType.CARS)
    response = map_search_response(
        load_fixture("cars_search.json")["data"],
        vehicle_type=vc,
        requested_page=1,
        sort="pra",
        applied_filters={},
        include_promoted=False,
        base_url="https://www.car.gr",
    )
    assert len(response.items) == 24
    assert response.promoted_count == 3
    assert all(not item.is_promoted for item in response.items)
    # Position stays tied to upstream row order.
    assert response.items[0].position == 4


def test_map_filtered_search_page_two():
    vc = get_vehicle_type(VehicleType.CARS)
    response = map_search_response(
        load_fixture("cars_search_filtered_page2.json")["data"],
        vehicle_type=vc,
        requested_page=2,
        sort="pra",
        applied_filters={"condition": ["used"]},
        include_promoted=True,
        base_url="https://www.car.gr",
    )
    assert len(response.items) == 24
    assert response.pagination.page == 2
    assert response.pagination.total == 208
    assert response.pagination.has_previous is True
    assert response.applied_filters == {"condition": ["used"]}


def test_map_bike_search():
    vc = get_vehicle_type(VehicleType.BIKES)
    response = map_search_response(
        load_fixture("bikes_search.json")["data"],
        vehicle_type=vc,
        requested_page=1,
        sort="dm",
        applied_filters={},
        include_promoted=True,
        base_url="https://www.car.gr",
    )
    assert len(response.items) == 26
    assert response.items[0].vehicle_type == "bikes"
    assert response.items[0].id == 58738857
    assert response.pagination.total == 61466


def test_map_car_detail():
    detail = map_listing_detail(
        load_fixture("cars_detail.json")["data"],
        base_url="https://www.car.gr",
        listing_id=52698153,
    )
    assert detail.id == 52698153
    assert detail.title == "Volvo XC 90 2021"
    assert detail.vehicle_type == "cars"
    assert detail.category == "Suv / Crossover / 4x4"
    assert detail.category_id == 15218
    assert detail.make == "Volvo" and detail.model == "XC 90"
    assert detail.year == 2021
    assert detail.price == 46500
    assert detail.price_details.debatable is False
    assert detail.condition.is_used is True
    assert detail.description and "Volvo XC90" in detail.description
    assert len(detail.photos) == 12
    assert detail.photos[0] == "https://static.car.gr/52698153_b_z.jpg"
    assert len(detail.photo_patterns) == 12
    assert {s.name for s in detail.specifications} >= {"makemodel", "condition", "price", "engine_size"}
    assert len(detail.extras) == 41
    assert any(e.name == "abs" for e in detail.extras)
    assert detail.seller.name == "KOS. XARHS"
    assert detail.seller.location is not None
    assert detail.seller.location.city == "ΠΕΙΡΑΙΑΣ"
    assert detail.location.postcode == "18536"
    assert detail.views == 2382
    assert detail.modified_at == "2026-12-31 00:04:26"


def test_map_bike_detail():
    detail = map_listing_detail(
        load_fixture("bikes_detail.json")["data"],
        base_url="https://www.car.gr",
        listing_id=59781210,
    )
    assert detail.id == 59781210
    assert detail.vehicle_type == "bikes"
    assert detail.category == "Roller / Scooter"
    assert detail.price == 500
    assert detail.make == "Piaggio" and detail.model == "Sfera 125"
    assert detail.year == 1996
    assert len(detail.photos) == 6
    assert detail.views == 74


def test_map_detail_handles_structured_seller_telephone():
    raw = load_fixture("cars_detail.json")["data"]
    raw["seller"]["has_public_telephone"] = True
    raw["seller"]["telephone1"] = {"code": 30, "telephone": "2101234567", "_show_to_public": True}
    detail = map_listing_detail(raw, base_url="https://www.car.gr", listing_id=52698153)
    assert detail.seller.telephone == "2101234567"

    raw["seller"]["telephone1"] = {"code": 30, "telephone": "2101234567", "_show_to_public": False}
    hidden = map_listing_detail(raw, base_url="https://www.car.gr", listing_id=52698153)
    assert hidden.seller.telephone is None

    raw["seller"]["has_public_telephone"] = False
    raw["seller"]["telephone1"] = "2101234567"
    not_public = map_listing_detail(raw, base_url="https://www.car.gr", listing_id=52698153)
    assert not_public.seller.telephone is None


def test_map_filters_and_makes_models():
    vc = get_vehicle_type(VehicleType.CARS)
    filters = map_filters_response(
        load_fixture("cars_facets.json")["data"],
        vehicle_type=vc,
        applied_filters={},
    )
    assert filters.vehicle_type == "cars"
    assert len(filters.facets) == 48
    assert len(filters.sort_fields) == 12
    by_name = {f.name: f for f in filters.facets}
    assert by_name["price"].input == "range"
    assert by_name["price"].accepts == ["price", "price-from", "price-to"]
    assert by_name["price"].options and len(by_name["price"].options) == 44
    assert by_name["makemodel"].input == "make_model"
    assert by_name["makemodel"].accepts == ["make", "model"]
    assert len(by_name["makemodel"].options) == 195

    selected_make_filters = map_filters_response(
        load_fixture("cars_facets_make_toyota.json")["data"],
        vehicle_type=vc,
        applied_filters={"make": ["13301"]},
    )
    makemodel = next(f for f in selected_make_filters.facets if f.name == "makemodel")
    toyota = next(o for o in makemodel.options or [] if o.value == "13301")
    assert toyota.children is not None and len(toyota.children) == 62
    assert by_name["category"].input == "category"
    assert by_name["category"].accepts == ["category", "subcategory", "c", "ca"]
    assert by_name["postcode"].input == "postcode_distance"
    assert by_name["postcode"].accepts == ["postcode", "distance"]
    assert by_name["location2"].accepts == ["location2"]
    assert by_name["for_dealers"].input == "boolean"
    assert by_name["mein"].input == "text"
    assert by_name["leasing_options"].input == "grouped"
    assert "lease-from" in by_name["leasing_options"].accepts
    assert by_name["condition"].multi is True
    assert [o.value for o in by_name["condition"].options] == ["used", "new"]

    makes = map_makes_response(filters)
    assert len(makes.makes) == 195
    assert makes.makes[0].label == "Abarth"
    assert makes.makes[0].value == "32199"

    models = map_models_response(
        load_fixture("cars_facets_make_toyota.json")["data"],
        vehicle_type=vc,
        make_id="13301",
    )
    assert models.make_name == "Toyota"
    assert len(models.models) == 62
    assert models.models[0].value == "14907"

    bike_vc = get_vehicle_type(VehicleType.BIKES)
    bike_filters = map_filters_response(
        load_fixture("bikes_facets.json")["data"],
        vehicle_type=bike_vc,
        applied_filters={},
    )
    assert len(bike_filters.facets) == 41


def test_map_filtered_facet_selected_state():
    vc = get_vehicle_type(VehicleType.CARS)
    filters = map_filters_response(
        load_fixture("cars_facets_filtered.json")["data"],
        vehicle_type=vc,
        applied_filters={"condition": ["used"]},
    )
    by_name = {f.name: f for f in filters.facets}
    assert by_name["condition"].is_selected is True
    assert by_name["condition"].selected == ["used"]
    assert by_name["price"].selected == {"low": 5000, "high": 10000}
    assert by_name["location2"].selected == [1, 3]
    assert filters.applied_filters == {"condition": ["used"]}


def test_map_suggest_response():
    vc = get_vehicle_type(VehicleType.CARS)
    raw = {
        "suggestions": [
            {
                "name": "toyo",
                "value": {"q": "toyo", "category": "15001"},
                "seo_url": "/classifieds/cars/?q=toyo",
                "category": None,
                "count": None,
                "is_fuzzy": False,
                "tags": ["all"],
            },
            {
                "name": "Toyota",
                "value": {"make": "13301", "q": "toyo"},
                "seo_url": "/classifieds/cars/?make=13301",
                "category": {"id": 15001, "human_name_plural": "Αυτοκίνητα"},
                "count": 40,
                "is_fuzzy": False,
                "tags": [],
            },
        ]
    }
    result = map_suggest_response(raw, vc, "toyo")
    assert result.query == "toyo"
    assert len(result.suggestions) == 2
    assert result.suggestions[0].text == "toyo"
    assert result.suggestions[1].category_id == "15001"
    assert result.suggestions[1].raw_value["make"] == "13301"
