def test_mcp_endpoint_is_mounted(api_client):
    paths = {getattr(route, "path", None) for route in api_client.app.routes}
    assert "/mcp" in paths


def test_vehicle_types(api_client):
    response = api_client.get("/api/v2/vehicle-types")
    assert response.status_code == 200
    types = {item["id"]: item for item in response.json()}
    assert types["cars"]["category_id"] == 15001
    assert types["bikes"]["category_id"] == 15002
    assert types["bikes"]["website_path"] == "/classifieds/bikes/"


def test_filters_and_makes_models(api_client):
    response = api_client.get("/api/v2/cars/filters")
    assert response.status_code == 200
    data = response.json()
    assert data["vehicle_type"] == "cars"
    assert len(data["facets"]) == 48
    facet_names = [f["name"] for f in data["facets"]]
    assert "price" in facet_names and "makemodel" in facet_names

    bikes = api_client.get("/api/v2/bikes/filters")
    assert bikes.status_code == 200
    assert len(bikes.json()["facets"]) == 41

    filtered = api_client.get("/api/v2/cars/filters", params={"condition": "used"})
    assert filtered.status_code == 200
    body = filtered.json()
    assert body["applied_filters"] == {"condition": ["used"]}
    condition = next(f for f in body["facets"] if f["name"] == "condition")
    assert condition["selected"] == ["used"]

    makes = api_client.get("/api/v2/cars/makes")
    assert makes.status_code == 200
    assert len(makes.json()["makes"]) == 195

    models = api_client.get("/api/v2/cars/makes/13301/models")
    assert models.status_code == 200
    body = models.json()
    assert body["make_name"] == "Toyota"
    assert len(body["models"]) == 62

    missing = api_client.get("/api/v2/cars/makes/999999/models")
    assert missing.status_code == 422
    assert missing.json()["detail"]["errors"][0]["code"] == "invalid_value"


def test_search_cars_default_and_include_promoted_false(api_client):
    response = api_client.get("/api/v2/cars/search")
    assert response.status_code == 200
    body = response.json()
    assert body["vehicle_type"] == "cars"
    assert len(body["items"]) == 27
    assert body["promoted_count"] == 3
    assert body["sort"] == "dm"
    assert body["pagination"]["total"] == 152388
    assert body["pagination"]["per_page"] == 24
    first = body["items"][0]
    assert first["is_promoted"] is True
    assert "from-promotion" not in first["url"]

    filtered = api_client.get("/api/v2/cars/search", params={"include_promoted": "false"})
    assert filtered.status_code == 200
    assert len(filtered.json()["items"]) == 24
    assert filtered.json()["promoted_count"] == 3


def test_search_cars_with_filters_aliases_and_pagination(api_client):
    response = api_client.get(
        "/api/v2/cars/search",
        params=[
            ("page", "2"),
            ("sort", "pra"),
            ("condition", "used"),
            ("fuel_type", "1"),
            ("fuel_type", "2"),
            ("price_from", "5000"),
            ("price-to", "10000"),
            ("doors-from", "4"),
            ("doors-to", "5"),
            ("location2", "3"),
            ("postcode", "17564"),
            ("distance", "5000"),
        ],
    )
    assert response.status_code == 200
    body = response.json()
    assert body["pagination"]["page"] == 2
    assert body["pagination"]["total"] == 208
    assert body["pagination"]["has_previous"] is True
    assert len(body["items"]) == 24
    assert body["applied_filters"] == {
        "condition": ["used"],
        "distance": ["5000"],
        "doors-from": ["4"],
        "doors-to": ["5"],
        "fuel_type": ["1", "2"],
        "location2": ["3"],
        "postcode": ["17564"],
        "price-from": ["5000"],
        "price-to": ["10000"],
    }


def test_search_exact_value_category_aliases_and_boolean_options(api_client):
    response = api_client.get(
        "/api/v2/cars/search",
        params=[
            ("price", "10000"),
            ("doors-from", "4"),
            ("category", "15001"),
            ("category", "15218"),
            ("subcategory", "15218"),
            ("c", "15211"),
            ("ca", "15215"),
            ("crashed", "true"),
            ("significant_damage", "false"),
            ("media_types", "photo"),
            ("hi", "1"),
            ("with_price", "true"),
        ],
    )
    assert response.status_code == 200
    applied = response.json()["applied_filters"]
    assert applied["price"] == ["10000"]
    assert applied["doors-from"] == ["4"]
    assert applied["category"] == ["15001", "15218"]
    assert applied["subcategory"] == ["15218"]
    assert applied["c"] == ["15211"]
    assert applied["ca"] == ["15215"]
    assert applied["crashed"] == ["t"]
    assert applied["significant_damage"] == ["f"]
    assert applied["media_types"] == ["photo"]
    assert applied["hi"] == ["1"]
    assert applied["withprice"] == ["1"]


def test_search_with_filters_json_and_make_model(api_client):
    response = api_client.get(
        "/api/v2/cars/search",
        params={
            "filters_json": '{"condition":"used","fuel_type":[1,2],"price_from":5000,"price_to":10000}',
        },
    )
    assert response.status_code == 200
    assert response.json()["applied_filters"]["price-from"] == ["5000"]

    response = api_client.get(
        "/api/v2/cars/search",
        params={"make": "13301", "model": "14907"},
    )
    assert response.status_code == 200
    assert response.json()["applied_filters"] == {"make": ["13301"], "model": ["14907"]}


def test_search_bikes(api_client):
    response = api_client.get("/api/v2/bikes/search", params={"sort": "pra"})
    assert response.status_code == 200
    body = response.json()
    assert body["vehicle_type"] == "bikes"
    assert len(body["items"]) == 26
    assert body["items"][0]["vehicle_type"] == "bikes"
    assert body["sort"] == "pra"
    assert body["pagination"]["total"] == 61466


def test_search_validation_errors(api_client):
    unknown = api_client.get("/api/v2/cars/search", params={"does_not_exist": "1"})
    assert unknown.status_code == 422
    assert unknown.json()["detail"]["errors"][0]["code"] == "unknown_filter"

    invalid = api_client.get("/api/v2/cars/search", params={"fuel_type": "999"})
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["errors"][0]["code"] == "invalid_value"

    inverted = api_client.get("/api/v2/cars/search", params={"price-from": "10000", "price-to": "5000"})
    assert inverted.status_code == 422
    assert inverted.json()["detail"]["errors"][0]["code"] == "invalid_range"

    bad_sort = api_client.get("/api/v2/cars/search", params={"sort": "nope"})
    assert bad_sort.status_code == 422
    assert bad_sort.json()["detail"]["errors"][0]["param"] == "sort"

    missing_make = api_client.get("/api/v2/cars/search", params={"model": "14907"})
    assert missing_make.status_code == 422
    assert missing_make.json()["detail"]["errors"][0]["code"] == "missing_make"

    wrong_model = api_client.get("/api/v2/cars/search", params={"make": "13301", "model": "999999"})
    assert wrong_model.status_code == 422
    assert wrong_model.json()["detail"]["errors"][0]["code"] == "invalid_value"

    bad_page = api_client.get("/api/v2/cars/search", params={"page": "301"})
    assert bad_page.status_code == 422

    bad_json = api_client.get("/api/v2/cars/search", params={"filters_json": "{bad"})
    assert bad_json.status_code == 422
    assert bad_json.json()["detail"]["errors"][0]["code"] == "invalid_json"


def test_listing_detail_car_bike_and_404(api_client):
    car = api_client.get("/api/v2/listings/52698153")
    assert car.status_code == 200
    body = car.json()
    assert body["id"] == 52698153
    assert body["vehicle_type"] == "cars"
    assert body["price"] == 46500
    assert len(body["photos"]) == 12
    assert body["seller"]["name"] == "KOS. XARHS"
    assert body["views"] == 2382

    bike = api_client.get("/api/v2/listings/59781210")
    assert bike.status_code == 200
    assert bike.json()["vehicle_type"] == "bikes"
    assert bike.json()["category"] == "Roller / Scooter"

    missing = api_client.get("/api/v2/listings/999999999999")
    assert missing.status_code == 404
    assert "not found" in missing.json()["detail"].lower()

    invalid = api_client.get("/api/v2/listings/0")
    assert invalid.status_code == 422


def test_suggest(api_client):
    response = api_client.get("/api/v2/cars/suggest", params={"q": "toyo"})
    assert response.status_code == 200
    body = response.json()
    assert body["query"] == "toyo"
    assert len(body["suggestions"]) == 2
    assert body["suggestions"][0]["text"] == "toyo"

    empty = api_client.get("/api/v2/cars/suggest", params={"q": ""})
    assert empty.status_code == 422


def test_health_and_root(api_client):
    assert api_client.get("/health").status_code == 200
    assert api_client.get("/").status_code == 200
    assert api_client.get("/openapi.json").status_code == 200
