"""The plugin through the real application: routes exist and are guarded."""

from tests.conftest import client, customer_headers, db_session, registered_customer, setup_test_db  # noqa: F401


def test_order_routes_require_staff(client, customer_headers):
    assert client.get("/api/v1/plugins/dpd/orders/1/parcel").status_code in (401, 403)
    assert client.post("/api/v1/plugins/dpd/orders/1/parcel", headers=customer_headers).status_code == 403
    assert client.get("/api/v1/plugins/dpd/orders/1/label", headers=customer_headers).status_code == 403
    assert client.delete("/api/v1/plugins/dpd/orders/1/parcel", headers=customer_headers).status_code == 403
    assert client.post("/api/v1/plugins/dpd/orders/1/tracking/refresh", headers=customer_headers).status_code == 403
