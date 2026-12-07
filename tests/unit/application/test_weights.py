from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from src.application.services.herd_status import derive_herd_status
from src.application.services.today import heifer_items
from src.application.services.weights import (
    breeding_readiness,
    stats_by_animal,
    weight_stats,
)
from src.domain.models.animal import Animal
from src.domain.models.animal_weight import AnimalWeight

T = uuid4()
D = date(2026, 12, 6)


def w(animal_id, days_ago, kg):
    return AnimalWeight.create(T, animal_id, D - timedelta(days=days_ago), Decimal(kg))


def test_adg_last_two_and_over_the_period():
    a = uuid4()
    s = weight_stats([w(a, 0, "380"), w(a, 100, "300"), w(a, 30, "350")])
    assert s.count == 3 and s.last_weight_kg == 380.0
    assert s.adg_last == 1.0  # 30 kg in 30 days
    assert s.adg_period == 0.8  # 80 kg in 100 days
    one = weight_stats([w(a, 5, "200")])
    assert one.adg_last is None and one.adg_period is None
    # weighings after the reference day are ignored
    past = weight_stats([w(a, 0, "380"), w(a, 30, "350")], on_date=D - timedelta(days=1))
    assert past.count == 1 and past.last_weight_kg == 350.0


def test_breeding_readiness_rules():
    assert breeding_readiness(16, 360).ready is True
    assert breeding_readiness(16, 340).ready is False
    r = breeding_readiness(16, None)
    assert (r.ready, r.basis, r.note) == (True, "age_only", "sin peso registrado")
    assert breeding_readiness(14, 400).ready is False
    assert breeding_readiness(13, 300, min_months=12, min_weight_kg=280).ready is True


def test_heifers_ready_uses_weight_when_available():
    def heifer(tag):
        return Animal.create(T, tag, sex="FEMALE", birth_date=D - timedelta(days=520))

    heavy, light, unweighed = heifer("1"), heifer("2"), heifer("3")
    animals = {a.id: a for a in (heavy, light, unweighed)}
    herd = {
        a.id: derive_herd_status(animal_id=a.id, on_date=D, sex="FEMALE", status_code="HEIFER")
        for a in animals.values()
    }
    weights = stats_by_animal([w(heavy.id, 3, "372.4"), w(light.id, 3, "301")], D)
    items = heifer_items(animals, herd, D, weights, 15, Decimal("350"))
    assert sorted((i.tag, i.detail) for i in items) == [
        ("1", "17 meses, 372 kg, sin servicio"),
        ("3", "17 meses, sin servicio (sin peso registrado)"),
    ]
