"""Supported car.gr vehicle categories."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class VehicleType(str, Enum):
    CARS = "cars"
    BIKES = "bikes"


@dataclass(frozen=True)
class VehicleTypeConfig:
    id: VehicleType
    category_id: int
    name: str
    plural_name: str
    website_path: str
    listing_view_path: str
    vtype: str


VEHICLE_TYPES: dict[VehicleType, VehicleTypeConfig] = {
    VehicleType.CARS: VehicleTypeConfig(
        id=VehicleType.CARS,
        category_id=15001,
        name="Αυτοκίνητο",
        plural_name="Αυτοκίνητα",
        website_path="/classifieds/cars/",
        listing_view_path="/classifieds/cars/view/",
        vtype="car",
    ),
    VehicleType.BIKES: VehicleTypeConfig(
        id=VehicleType.BIKES,
        category_id=15002,
        name="Μοτοσυκλέτα",
        plural_name="Μοτοσυκλέτες",
        website_path="/classifieds/bikes/",
        listing_view_path="/classifieds/bikes/view/",
        vtype="bike",
    ),
}


def get_vehicle_type(value: VehicleType | str) -> VehicleTypeConfig:
    if isinstance(value, VehicleType):
        return VEHICLE_TYPES[value]
    return VEHICLE_TYPES[VehicleType(value)]


def vehicle_type_from_category_ids(category_ids: list[int] | None) -> VehicleType | None:
    ids = category_ids or []
    if 15002 in ids:
        return VehicleType.BIKES
    if 15001 in ids:
        return VehicleType.CARS
    return None
