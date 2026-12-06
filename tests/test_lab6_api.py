"""ЛР 6: автоматизовані REST API тести (варіант 07).

Тести запускають справжній Uvicorn + тимчасову PostgreSQL у Docker.
Кожен тест звертається до API через HTTPX, а не викликає Service напряму.
"""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest
from testcontainers.postgres import PostgresContainer


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "migrations" / "V1__create_tables.sql"


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="session")
def api_environment():
    """Одна чиста БД у Docker та справжній HTTP-сервер для всього набору."""
    with PostgresContainer("postgres:17-alpine", driver=None) as postgres:
        settings = {
            "DB_HOST": postgres.get_container_host_ip(),
            "DB_PORT": str(postgres.get_exposed_port(5432)),
            "DB_NAME": postgres.dbname,
            "DB_USER": postgres.username,
            "DB_PASSWORD": postgres.password,
        }
        with psycopg.connect(
            host=settings["DB_HOST"], port=settings["DB_PORT"],
            dbname=settings["DB_NAME"], user=settings["DB_USER"],
            password=settings["DB_PASSWORD"], autocommit=True,
        ) as connection:
            connection.execute(MIGRATION.read_text(encoding="utf-8"))

        port = free_port()
        env = os.environ.copy()
        env.update(settings)
        # У ЛР 6 використовуємо дозволяючу локальну політику з оригінального API.
        # Не наслідуємо SHIPPING_POLICY_URL із попередньої лабораторної.
        env.pop("SHIPPING_POLICY_URL", None)
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "delivery.api:app",
             "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True,
        )
        url = f"http://127.0.0.1:{port}"
        try:
            with httpx.Client(base_url=url, timeout=3.0) as client:
                for _ in range(80):
                    if server.poll() is not None:
                        raise RuntimeError("API не запустилося. Перевір залежності та PostgreSQL.")
                    try:
                        response = client.get("/openapi.json")
                        if response.status_code == 200:
                            break
                    except httpx.RequestError:
                        pass
                    time.sleep(0.2)
                else:
                    raise RuntimeError("API не відповіло за 16 секунд")
            yield url, settings
        finally:
            server.terminate()
            try:
                server.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.communicate()


@pytest.fixture
def api(api_environment):
    """Перед кожним тестом очищаємо дані. Усі тести незалежні."""
    url, settings = api_environment
    with psycopg.connect(
        host=settings["DB_HOST"], port=settings["DB_PORT"],
        dbname=settings["DB_NAME"], user=settings["DB_USER"],
        password=settings["DB_PASSWORD"], autocommit=True,
    ) as connection:
        connection.execute("TRUNCATE TABLE shipments, parcels, customers RESTART IDENTITY CASCADE")
    with httpx.Client(base_url=url, timeout=5.0) as client:
        yield client


def create_customer(api, regular=False):
    response = api.post("/customers", json={"code": "C-" + uuid4().hex[:10], "regular": regular})
    assert response.status_code == 201, response.text
    return response.json()


def create_parcel(api, weight=1000):
    response = api.post("/parcels", json={
        "code": "P-" + uuid4().hex[:10], "weight_grams": weight, "declared_value": 10000,
    })
    assert response.status_code == 201, response.text
    return response.json()


def create_shipment(api, distance=100, weight=1000, **extra):
    customer = create_customer(api)
    parcel = create_parcel(api, weight)
    body = {
        "reference": "S-" + uuid4().hex[:10],
        "customer_id": customer["id"],
        "parcel_id": parcel["id"],
        "distance_km": distance,
    }
    body.update(extra)
    return api.post("/shipments", json=body), body


def check_error(response, status, code):
    assert response.status_code == status
    data = response.json()
    assert data["code"] == code
    assert isinstance(data["message"], str) and data["message"].strip()


def test_post_customer_returns_201_and_location(api):
    response = api.post("/customers", json={"code": "C-123", "regular": True})
    assert response.status_code == 201
    data = response.json()
    assert data["id"] > 0
    assert data["code"] == "C-123"
    assert data["regular"] is True
    assert response.headers["Location"] == f"/customers/{data['id']}"
    assert api.get(response.headers["Location"]).json() == data


def test_post_parcel_returns_201_and_location(api):
    response = api.post("/parcels", json={"code": "P-123", "weight_grams": 1200, "declared_value": 5000})
    assert response.status_code == 201
    data = response.json()
    assert data["id"] > 0
    assert data["weight_grams"] == 1200
    assert data["declared_value"] == 5000
    assert response.headers["Location"] == f"/parcels/{data['id']}"
    assert api.get(response.headers["Location"]).json() == data


def test_post_shipment_returns_201_and_correct_fields(api):
    response, request = create_shipment(api, urgent=True, pickup=True)
    assert response.status_code == 201
    data = response.json()
    assert data["id"] > 0
    assert data["reference"] == request["reference"]
    assert data["customer_id"] == request["customer_id"]
    assert data["parcel_id"] == request["parcel_id"]
    assert data["urgent"] is True and data["pickup"] is True
    assert data["status"] == "Registered"
    assert data["total"] == 7000
    assert response.headers["Location"] == f"/shipments/{data['id']}"


def test_get_shipment_by_id_matches_post(api):
    response, _ = create_shipment(api)
    assert response.status_code == 201
    created = response.json()
    found = api.get(f"/shipments/{created['id']}")
    assert found.status_code == 200
    assert found.json() == created


def test_get_unknown_shipment_returns_404_error_contract(api):
    check_error(api.get("/shipments/9999999"), 404, "NOT_FOUND")


def test_dispatch_changes_status(api):
    response, _ = create_shipment(api)
    shipment_id = response.json()["id"]
    action = api.post(f"/shipments/{shipment_id}/dispatch")
    assert action.status_code == 200
    assert action.json()["status"] == "Dispatched"
    assert api.get(f"/shipments/{shipment_id}").json()["status"] == "Dispatched"


def test_duplicate_dispatch_returns_409_and_keeps_state(api):
    response, _ = create_shipment(api)
    shipment_id = response.json()["id"]
    assert api.post(f"/shipments/{shipment_id}/dispatch").status_code == 200
    check_error(api.post(f"/shipments/{shipment_id}/dispatch"), 409, "SHIPMENT_CONFLICT")
    assert api.get(f"/shipments/{shipment_id}").json()["status"] == "Dispatched"


def test_cancel_then_dispatch_is_forbidden_and_state_unchanged(api):
    response, _ = create_shipment(api)
    shipment_id = response.json()["id"]
    assert api.post(f"/shipments/{shipment_id}/cancel").status_code == 200
    check_error(api.post(f"/shipments/{shipment_id}/dispatch"), 409, "SHIPMENT_CONFLICT")
    assert api.get(f"/shipments/{shipment_id}").json()["status"] == "Cancelled"


@pytest.mark.parametrize("distance,expected_total", [
    (100, 7000), (101, 9000), (500, 9000), (501, 12000),
])
def test_personal_tariff_by_distance(api, distance, expected_total):
    response, _ = create_shipment(api, distance=distance)
    assert response.status_code == 201
    shipment_id = response.json()["id"]
    stored = api.get(f"/shipments/{shipment_id}")
    assert stored.status_code == 200
    assert stored.json()["distance_km"] == distance
    assert stored.json()["base_fee"] == expected_total
    assert stored.json()["adjustment"] == 0
    assert stored.json()["total"] == expected_total


def test_weight_rounds_up_to_next_kilogram(api):
    response, _ = create_shipment(api, distance=100, weight=1001)
    assert response.status_code == 201
    stored = api.get(f"/shipments/{response.json()['id']}").json()
    assert stored["weight_grams"] == 1001
    assert stored["total"] == 8000


def test_full_workflow_post_get_dispatch_get_deliver_get(api):
    response, _ = create_shipment(api)
    assert response.status_code == 201
    shipment_id = response.json()["id"]  # ID з відповіді, не зашитий у коді
    url = f"/shipments/{shipment_id}"
    first = api.get(url)
    assert first.status_code == 200
    assert first.json()["status"] == "Registered"
    assert api.post(url + "/dispatch").status_code == 200
    assert api.get(url).json()["status"] == "Dispatched"
    delivered = api.post(url + "/deliver")
    assert delivered.status_code == 200
    assert delivered.json()["status"] == "Delivered"
    stored = api.get(url)
    assert stored.status_code == 200
    assert stored.json()["status"] == "Delivered"
    assert stored.json()["total"] == first.json()["total"]


def test_deliver_before_dispatch_returns_409_and_keeps_state(api):
    response, _ = create_shipment(api)
    shipment_id = response.json()["id"]
    url = f"/shipments/{shipment_id}"
    check_error(api.post(url + "/deliver"), 409, "SHIPMENT_CONFLICT")
    assert api.get(url).json()["status"] == "Registered"


def test_missing_customer_returns_404_and_error_body(api):
    parcel = create_parcel(api)
    response = api.post("/shipments", json={
        "reference": "S-MISSING", "customer_id": 999999,
        "parcel_id": parcel["id"], "distance_km": 100,
    })
    check_error(response, 404, "NOT_FOUND")


def test_invalid_distance_returns_400_and_error_body(api):
    response, _ = create_shipment(api, distance=0)
    check_error(response, 400, "INVALID_REQUEST")


def test_duplicate_reference_returns_409(api):
    first, request = create_shipment(api)
    assert first.status_code == 201
    second = api.post("/shipments", json=request)
    check_error(second, 409, "DUPLICATE_RESOURCE")
    assert api.get(f"/shipments/{first.json()['id']}").json()["status"] == "Registered"
