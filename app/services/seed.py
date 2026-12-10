"""Demo seed data: depots and fleet in coastal Odisha, India (synthetic stock levels)."""

from __future__ import annotations

from app.models import Depot, LatLng, SupplyItem, Vehicle

W, F, M, S = SupplyItem.WATER, SupplyItem.FOOD, SupplyItem.MEDICAL, SupplyItem.SHELTER


def seed_depots() -> list[Depot]:
    return [
        Depot(
            id="D-BBSR",
            name="Bhubaneswar Central Store",
            location=LatLng(lat=20.2961, lng=85.8245),
            stock={W: 1200, F: 900, M: 300, S: 200},
        ),
        Depot(
            id="D-CTC",
            name="Cuttack Relief Warehouse",
            location=LatLng(lat=20.4625, lng=85.8828),
            stock={W: 600, F: 700, M: 150, S: 120},
        ),
        Depot(
            id="D-BAM",
            name="Berhampur Supply Hub",
            location=LatLng(lat=19.3150, lng=84.7941),
            stock={W: 800, F: 500, M: 200, S: 80},
        ),
        Depot(
            id="D-PRD",
            name="Paradip Port Depot",
            location=LatLng(lat=20.3164, lng=86.6085),
            stock={W: 400, F: 300, M: 60, S: 150},
        ),
    ]


def seed_vehicles() -> list[Vehicle]:
    return [
        Vehicle(
            id="V-01",
            name="Truck 01",
            location=LatLng(lat=20.2961, lng=85.8245),
            capacity_units=400,
        ),
        Vehicle(
            id="V-02",
            name="Truck 02",
            location=LatLng(lat=20.2961, lng=85.8245),
            capacity_units=250,
        ),
        Vehicle(
            id="V-03",
            name="Truck 03",
            location=LatLng(lat=20.4625, lng=85.8828),
            capacity_units=300,
        ),
        Vehicle(
            id="V-04",
            name="Truck 04",
            location=LatLng(lat=19.3150, lng=84.7941),
            capacity_units=300,
        ),
        Vehicle(
            id="V-05",
            name="Truck 05",
            location=LatLng(lat=20.3164, lng=86.6085),
            capacity_units=200,
        ),
        Vehicle(
            id="V-06",
            name="Truck 06",
            location=LatLng(lat=19.8135, lng=85.8312),
            capacity_units=250,
        ),
    ]
