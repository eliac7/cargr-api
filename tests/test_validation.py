import asyncio

import pytest

from cargr.exceptions import FilterValidationError
from cargr.filters import parse_filters_json, validate_filters
from cargr.mappers import map_filters_response
from cargr.models import ModelsResponse, FacetOption
from cargr.transport import classify_non_json_response
from cargr.vehicle_types import VehicleType, get_vehicle_type

from .conftest import load_fixture


def make_filters(vehicle_type=VehicleType.CARS):
    vc = get_vehicle_type(vehicle_type)
    fixture = "cars_facets.json" if vehicle_type == VehicleType.CARS else "bikes_facets.json"
    return vc, map_filters_response(load_fixture(fixture)["data"], vehicle_type=vc, applied_filters={})


def validate(pairs, vehicle_type=VehicleType.CARS, models_loader=None):
    vc, filters = make_filters(vehicle_type)
    return asyncio.run(
        validate_filters(
            pairs,
            filters_response=filters,
            vehicle_config=vc,
            models_loader=models_loader,
        )
    )


def test_validate_basic_filters_and_range_hyphen_underscore_aliases():
    result = validate([
        ("condition", "used"),
        ("fuel_type", "1"),
        ("fuel_type", "2"),
        ("price_from", "5000"),
        ("price-to", "10000"),
        ("gearbox-type", "automatic"),
        ("location2", "3"),
        ("postcode", "17564"),
        ("distance", "5000"),
        ("q", "toyota"),
    ])
    assert "price" not in result
    assert result == {
        "condition": ["used"],
        "distance": ["5000"],
        "fuel_type": ["1", "2"],
        "gearbox_type": ["automatic"],
        "location2": ["3"],
        "postcode": ["17564"],
        "price-from": ["5000"],
        "price-to": ["10000"],
        "q": ["toyota"],
    }


def test_validate_option_case_insensitive_and_dedupes():
    result = validate([("condition", "Used"), ("condition", "used"), ("fuel_type", 2)])
    assert result == {"condition": ["used"], "fuel_type": ["2"]}


def test_validate_boolean_filter():
    result = validate([("for_dealers", "true"), ("with-vat", "false"), ("hi", "1"), ("with_price", "1")])
    assert result == {"for-dealers": ["1"], "hi": ["1"], "with-vat": ["0"], "withprice": ["1"]}


def test_validate_exact_range_value_and_category_aliases():
    result = validate([
        ("price", "10000"),
        ("mileage", "100000"),
        ("category", "15001"),
        ("category", "15218"),
        ("subcategory", "15218"),
        ("c", "15211"),
        ("ca", "15215"),
    ])
    assert result["price"] == ["10000"]
    assert result["mileage"] == ["100000"]
    assert result["category"] == ["15001", "15218"]
    assert result["subcategory"] == ["15218"]
    assert result["c"] == ["15211"]
    assert result["ca"] == ["15215"]


def test_validate_crashed_aliases_use_t_f_values():
    result = validate([("crashed", "t"), ("significant_damage", "f")])
    assert result == {"crashed": ["t"], "significant_damage": ["f"]}
    assert validate([("crashed", "true")]) == {"crashed": ["t"]}
    assert validate([("crashed", "FALSE")]) == {"crashed": ["f"]}
    assert validate([("significant_damage", "true")]) == {"significant_damage": ["t"]}
    assert validate([("withprice", "true")]) == {"withprice": ["1"]}
    with pytest.raises(FilterValidationError):
        validate([("crashed", "maybe")])


def test_validate_inverted_range_rejected():
    with pytest.raises(FilterValidationError) as exc_info:
        validate([("price-from", "10000"), ("price-to", "5000")])
    assert any(e["code"] == "invalid_range" for e in exc_info.value.errors)


def test_validate_unknown_and_invalid_filters():
    with pytest.raises(FilterValidationError) as exc_info:
        validate([("does_not_exist", "1"), ("fuel_type", "999"), ("postcode", "123"), ("doors-from", "abc")])
    codes = {e["code"] for e in exc_info.value.errors}
    assert "unknown_filter" in codes
    assert "invalid_value" in codes
    assert "invalid_postcode" in codes
    assert "invalid_range_value" in codes


def test_single_select_rejects_repeated_values():
    with pytest.raises(FilterValidationError) as exc_info:
        validate([("make", "13301"), ("make", "13881")])
    assert any(e["code"] == "multiple_values" for e in exc_info.value.errors)


def test_make_model_validation():
    calls = []

    async def loader(make_id):
        calls.append(make_id)
        assert make_id == "13301"
        return ModelsResponse(
            vehicle_type="cars",
            make_id="13301",
            make_name="Toyota",
            models=[FacetOption(label="Corolla", value="14999", count=10)],
        )

    result = validate([("make", "13301"), ("model", "14999")], models_loader=loader)
    assert result == {"make": ["13301"], "model": ["14999"]}
    assert calls == ["13301"]

    with pytest.raises(FilterValidationError) as exc_info:
        validate([("model", "14999")])
    assert any(e["code"] == "missing_make" for e in exc_info.value.errors)

    with pytest.raises(FilterValidationError) as exc_info:
        validate([("make", "13301"), ("model", "123")], models_loader=loader)
    assert any(e["code"] == "invalid_value" and e["param"] == "model" for e in exc_info.value.errors)


def test_bike_only_filter_is_rejected_for_cars_but_valid_for_bikes():
    with pytest.raises(FilterValidationError) as exc_info:
        validate([("final_drive", "chain")])
    assert any(e["code"] == "unknown_filter" for e in exc_info.value.errors)
    result = validate([("final_drive", "chain")], vehicle_type=VehicleType.BIKES)
    assert result == {"final_drive": ["chain"]}


def test_parse_filters_json():
    assert parse_filters_json('{"condition":"used","fuel_type":[1,2],"for_dealers":true}') == [
        ("condition", "used"),
        ("fuel_type", "1"),
        ("fuel_type", "2"),
        ("for_dealers", "true"),
    ]
    assert parse_filters_json(None) == []
    with pytest.raises(FilterValidationError):
        parse_filters_json("not json")
    with pytest.raises(FilterValidationError):
        parse_filters_json("[1,2]")


def test_classify_non_json_response():
    assert classify_non_json_response(403, "<title>Just a moment...</title>") == "challenge"
    # Cloudflare challenge scripts can contain generic "blocked"/"access denied" text.
    assert (
        classify_non_json_response(
            403,
            "<title>Just a moment...</title><script>if (access denied) { has been blocked }</script>",
        )
        == "challenge"
    )
    assert classify_non_json_response(403, "<title>Car.gr - Σφάλμα</title>Η διεύθυνση IP σου έχει αποκλειστεί") == "blocked_ip"
    assert classify_non_json_response(429, "too many") == "rate_limited"
    assert classify_non_json_response(502, "bad gateway") == "server_error"
    assert classify_non_json_response(403, "plain") == "invalid_json"
