from dataclasses import replace
from uuid import uuid4
from unittest.mock import Mock

import pytest

from delivery.database import connect
from delivery.models import Customer, Parcel, ShipmentRequest, ShipmentStatus
from delivery.repositories import (
    PostgresCustomerRepository,
    PostgresParcelRepository,
    PostgresShipmentRepository,
)
from delivery.service import ShippingService, ShipmentRejectedError, ResourceNotFoundError


@pytest.fixture
def setup_db():
    #Окремі дані для кожного тесту та прибирання після нього.
    prefix = "l4_" + uuid4().hex[:12]
    with connect() as connection:
        customers = PostgresCustomerRepository(connection)
        parcels = PostgresParcelRepository(connection)
        shipments = PostgresShipmentRepository(connection)
        policy = Mock()
        policy.is_allowed.return_value = True
        service = ShippingService(customers, parcels, shipments, policy)

        class Data:
            def customer(self, regular=False):
                return customers.create(Customer(0, prefix + "_c_" + uuid4().hex[:6], regular))

            def parcel(self, weight=1000, value=10000):
                return parcels.create(Parcel(0, prefix + "_p_" + uuid4().hex[:6], weight, value))

            def request(self, customer, parcel, distance=100, **options):
                return ShipmentRequest(prefix + "_s_" + uuid4().hex[:6], customer.id, parcel.id,
                                       distance, **options)

        data = Data()
        data.customers = customers
        data.parcels = parcels
        data.shipments = shipments
        data.service = service
        data.policy = policy
        data.connection = connection
        data.prefix = prefix
        try:
            yield data
        finally:
            # Відправлення видаляємо першими через зовнішні ключі.
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM shipments WHERE reference LIKE %s", (prefix + "%",))
                cursor.execute("DELETE FROM parcels WHERE code LIKE %s", (prefix + "%",))
                cursor.execute("DELETE FROM customers WHERE code LIKE %s", (prefix + "%",))


def test_customer_saved_and_read_repositoryState(setup_db):
    d = setup_db
    customer = d.customer(regular=True)
    loaded = d.customers.find_by_id(customer.id)
    assert loaded == customer
    assert loaded.regular is True


def test_parcel_saved_and_read_repositoryState(setup_db):
    d = setup_db
    parcel = d.parcel(weight=2001, value=50000)
    assert d.parcels.find_by_id(parcel.id) == parcel


def test_repository_update_and_delete(setup_db):
    d = setup_db
    customer = d.customer()
    new = replace(customer, regular=True)
    d.customers.update(new)
    assert d.customers.find_by_id(customer.id).regular is True
    d.customers.delete(customer.id)
    assert d.customers.find_by_id(customer.id) is None


def test_repository_parcel_update(setup_db):
    d = setup_db
    parcel = d.parcel()
    d.parcels.update(replace(parcel, weight_grams=3000))
    assert d.parcels.find_by_id(parcel.id).weight_grams == 3000


def test_successful_shipment_serviceState(setup_db):
    d = setup_db
    customer, parcel = d.customer(regular=True), d.parcel()
    request = d.request(customer, parcel, distance=100)
    created = d.service.create_shipment(request)
    saved = d.shipments.find_by_id(created.id)
    assert saved.status == ShipmentStatus.REGISTERED
    assert saved.total == 7000  # 50 грн + 10 грн за 1 кг + 10 грн за 100 км
    assert saved.reference == request.reference
    d.policy.is_allowed.assert_called_once_with(customer, parcel, 100)


def test_policy_rejection_serviceState(setup_db):
    d = setup_db
    customer, parcel = d.customer(), d.parcel()
    request = d.request(customer, parcel)
    d.policy.is_allowed.return_value = False
    with pytest.raises(ShipmentRejectedError):
        d.service.create_shipment(request)
    with d.connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM shipments WHERE reference = %s", (request.reference,))
        assert cursor.fetchone()[0] == 0


@pytest.mark.parametrize("distance,expected", [(100, 7000), (101, 9000), (500, 9000), (501, 12000)])
def test_personal_tariff_distance_ranges_persistedState(setup_db, distance, expected):
    d = setup_db
    customer, parcel = d.customer(), d.parcel()
    shipment = d.service.create_shipment(d.request(customer, parcel, distance=distance))
    # Перевірка реальних значень після повторного читання з PostgreSQL.
    stored = d.shipments.find_by_id(shipment.id)
    assert stored.base_fee == expected
    assert stored.adjustment == 0
    assert stored.total == expected


def test_status_transitions_persist_in_database(setup_db):
    d = setup_db
    customer, parcel = d.customer(), d.parcel()
    shipment = d.service.create_shipment(d.request(customer, parcel))
    d.service.dispatch(shipment.id)
    assert d.shipments.find_by_id(shipment.id).status == ShipmentStatus.DISPATCHED
    d.service.deliver(shipment.id)
    stored = d.shipments.find_by_id(shipment.id)
    assert stored.status == ShipmentStatus.DELIVERED
    assert stored.total == shipment.total
    d.policy.is_allowed.assert_called_once()


def test_cancel_shipment_and_block_second_transition(setup_db):
    d = setup_db
    customer, parcel = d.customer(), d.parcel()
    shipment = d.service.create_shipment(d.request(customer, parcel))
    d.service.cancel(shipment.id)
    with pytest.raises(ShipmentRejectedError):
        d.service.dispatch(shipment.id)
    assert d.shipments.find_by_id(shipment.id).status == ShipmentStatus.CANCELLED


def test_missing_customer_does_not_create_shipment(setup_db):
    d = setup_db
    parcel = d.parcel()
    request = ShipmentRequest(d.prefix + "_missing", 9223372036854775807, parcel.id, 100)
    with pytest.raises(ResourceNotFoundError):
        d.service.create_shipment(request)
    with d.connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM shipments WHERE reference = %s", (request.reference,))
        assert cursor.fetchone()[0] == 0
    d.policy.is_allowed.assert_not_called()


def test_repository_find_shipments_filters_both_fields(setup_db):
    d = setup_db
    customer1, customer2 = d.customer(), d.customer()
    parcel = d.parcel()
    first = d.service.create_shipment(d.request(customer1, parcel))
    second = d.service.create_shipment(d.request(customer1, parcel))
    d.service.dispatch(second.id)
    d.service.create_shipment(d.request(customer2, parcel))
    registered = d.shipments.find_shipments(customer1.id, ShipmentStatus.REGISTERED)
    assert [s.id for s in registered] == [first.id]


def test_snapshot_is_not_changed_by_updates(setup_db):
    d = setup_db
    customer, parcel = d.customer(regular=True), d.parcel(weight=1000)
    shipment = d.service.create_shipment(d.request(customer, parcel))
    d.customers.update(replace(customer, regular=False))
    d.parcels.update(replace(parcel, weight_grams=2500))
    stored = d.shipments.find_by_id(shipment.id)
    assert stored.regular is True
    assert stored.weight_grams == 1000
    assert stored.total == 7000


@pytest.mark.intentional_fail
def test_intentional_failure_for_defense(setup_db):
    #поганий тест
    d = setup_db
    customer, parcel = d.customer(), d.parcel()
    shipment = d.service.create_shipment(d.request(customer, parcel))
    stored = d.shipments.find_by_id(shipment.id)
    # Завідомо хибне очікування: фактичний статус Registered.
    assert stored.status == ShipmentStatus.DELIVERED
