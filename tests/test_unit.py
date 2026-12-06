import pytest
from unittest.mock import Mock

from delivery.service import ShippingService


@pytest.fixture
def service():
    return ShippingService(Mock(), Mock(), Mock(), Mock())


@pytest.mark.parametrize("weight,distance,expected", [
    (1000, 100, 9999),
    (1001, 100, 8000),
    (1000, 101, 9000),
    (1000, 500, 9000),
    (1000, 501, 12000),
    (30000, 5000, 41000),
])
def test_base_fee(service, weight, distance, expected):
    assert service.calculate_base_fee(weight, distance) == expected


@pytest.mark.parametrize("weight,distance", [
    (0, 100), (30001, 100), (1000, 0), (1000, 5001),
    (True, 100), (1000, False),
])
def test_base_fee_invalid_values(service, weight, distance):
    with pytest.raises(ValueError):
        service.calculate_base_fee(weight, distance)
