import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cargr.app import create_app
from cargr.config import Settings
from cargr.exceptions import CarGrNotFoundError
from cargr.service import CarGrService

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FixtureClient:
    def __init__(self):
        self.calls = []

    @staticmethod
    def _data(name: str) -> dict:
        return load_fixture(name)["data"]

    async def search_facets(self, category_id: int, filters: dict) -> dict:
        self.calls.append(("facets", category_id, dict(filters)))
        if category_id == 15002:
            if filters.get("make") == ["13881"]:
                return self._data("bikes_facets_make_piaggio.json")
            return self._data("bikes_facets.json")
        if filters.get("make") == ["13301"]:
            return self._data("cars_facets_make_toyota.json")
        if filters:
            return self._data("cars_facets_filtered.json")
        return self._data("cars_facets.json")

    async def search_results(self, category_id: int, filters: dict, *, page: int = 1, sort: str | None = None) -> dict:
        self.calls.append(("search", category_id, dict(filters), page, sort))
        if category_id == 15002:
            return self._data("bikes_search.json")
        if page == 2:
            return self._data("cars_search_filtered_page2.json")
        return self._data("cars_search.json")

    async def get_classified(self, listing_id: int) -> dict:
        self.calls.append(("classified", listing_id))
        if listing_id == 52698153:
            return self._data("cars_detail.json")
        if listing_id == 59781210:
            return self._data("bikes_detail.json")
        raise CarGrNotFoundError("Listing was not found on car.gr.")

    async def suggest(self, category_id: int, query: str) -> dict:
        self.calls.append(("suggest", category_id, query))
        return {
            "suggestions": [
                {
                    "name": query,
                    "value": {"q": query, "category": str(category_id)},
                    "seo_url": f"/classifieds/cars/?category={category_id}&q={query}",
                    "category": None,
                    "count": None,
                    "is_fuzzy": False,
                    "tags": ["all"],
                },
                {
                    "name": "Toyota",
                    "value": {"q": query, "category": "15001"},
                    "seo_url": "/classifieds/cars/?make=13301",
                    "category": {"id": 15218, "human_name_plural": "SUV"},
                    "category_human_path_parts": ["Αυτοκίνητα"],
                    "count": 40,
                    "is_fuzzy": False,
                    "tags": [],
                },
            ]
        }


@pytest.fixture
def fixture_client():
    return FixtureClient()


@pytest.fixture
def service(fixture_client):
    settings = Settings(warm_on_startup=False)
    return CarGrService(settings=settings, client=fixture_client)


@pytest.fixture
def api_client(service):
    app = create_app(service=service, settings=service.settings)
    with TestClient(app) as client:
        yield client
