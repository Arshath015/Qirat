"""Ring and bangle size from what a customer can measure at home."""
from decimal import Decimal

import pytest

from app.spec import sizing
from tests.test_api import client  # noqa: F401  (client is a fixture)

# inside diameter (mm) -> (US, EU circumference): the standard chart
RING_CHART = [(14.9, "4", 46.8), (15.7, "5", 49.3), (16.5, "6", 51.8), (17.3, "7", 54.4),
              (18.2, "8", 57.0), (19.0, "9", 59.5), (19.8, "10", 62.1)]


@pytest.mark.parametrize("d,us,eu", RING_CHART)
def test_ring_diameter_gives_the_chart_size(d, us, eu):
    r = sizing.ring_from_diameter(d)
    assert r["us"] == us and abs(float(r["eu"]) - eu) <= 0.6, r


def test_circumference_and_diameter_agree():
    assert sizing.ring_from_circumference(54.4)["us"] == sizing.ring_from_diameter(17.3)["us"] == "7"
    measured = sizing.ring_from_circumference(55)
    assert measured["us"] == "7"
    assert measured["eu"] == "55"
    assert measured["diameter_mm"] == 17.5
    assert measured["circumference_mm"] == 55


def test_half_sizes_and_range_errors():
    assert sizing.ring_from_diameter(17.7)["us"] == "7.5"
    for bad in (5, 11.9, 24.1, 100):
        with pytest.raises(sizing.SizeError):
            sizing.ring_from_diameter(bad)


def test_bangle_from_a_bangle_is_the_nearest_standard_size_and_from_a_hand_never_too_small():
    assert sizing.bangle_from_diameter(61)["size_in"] == "2.4"
    assert sizing.bangle_from_diameter(66)["size_in"] == "2.6"
    # a hand 190 mm round needs a 60.5 mm opening: 2.4 inch (61 mm) just fits; 195 mm (62.1 mm) needs 2.6
    assert sizing.bangle_from_hand(190)["size_in"] == "2.4"
    assert sizing.bangle_from_hand(195)["size_in"] == "2.6"
    with pytest.raises(sizing.SizeError):
        sizing.bangle_from_diameter(20)


def test_free_text_millimetres_become_sizes():
    assert sizing.ring_number_from_mm(Decimal("17.3")) == 7  # inside diameter
    assert sizing.ring_number_from_mm(Decimal("54.4")) == 7  # circumference
    assert sizing.ring_number_from_mm(Decimal("30")) is None  # neither
    assert sizing.bangle_inches_from_mm(Decimal("62")) == Decimal("2.4")
    assert sizing.bangle_inches_from_mm(Decimal("200")) == Decimal("2.6")


def test_the_api_returns_the_sizes_and_refuses_nonsense(client):
    r = client.get("/api/sizing/ring", params={"diameter_mm": 17.3}).json()
    assert r["us"] == "7" and abs(r["circumference_mm"] - 54.4) <= 0.15
    assert client.get("/api/sizing/ring", params={"circumference_mm": 54.4}).json()["us"] == "7"
    assert client.get("/api/sizing/ring").status_code == 422
    assert client.get("/api/sizing/ring", params={"diameter_mm": 2}).status_code == 422
    assert client.get("/api/sizing/bangle", params={"hand_circumference_mm": 200}).json()["size_in"] == "2.6"
    assert client.get("/api/sizing/bangle", params={"diameter_mm": 61, "hand_circumference_mm": 200}).status_code == 422
