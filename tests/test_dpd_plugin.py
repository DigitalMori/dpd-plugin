import base64
import json
import re
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.plugins.dpd.address import split_address
from app.plugins.dpd.client import DpdAPIError, DpdClient
from app.plugins.dpd.config import DpdConfig
from app.plugins.dpd.errors import DpdNotConfiguredError, DpdShipmentError, DpdShipmentNotFoundError
from app.plugins.dpd.models import DpdShipmentORM
from app.plugins.dpd.pickup_points import pickup_points_near, to_pickup_point
from app.plugins.dpd.service import ShipmentService, shipment_payload
from app.plugins.dpd.tracking_sync import TrackingSync

CONFIG = DpdConfig(delis_id="user", password="pw", sandbox=True, product="CL", sender_name="Shop", sender_address="Via Po 1",
                   sender_postal_code="10100", sender_city="Torino", sender_country="IT")
PDF = b"%PDF-1.4 fake"

LOGIN_OK = '<S:Envelope xmlns:S="http://schemas.xmlsoap.org/soap/envelope/"><S:Body><ns2:getAuthResponse xmlns:ns2="x"><return><delisId>user</delisId><authToken>TOK</authToken><depot>0163</depot></return></ns2:getAuthResponse></S:Body></S:Envelope>'
STORE_OK = ('<S:Envelope xmlns:S="http://schemas.xmlsoap.org/soap/envelope/"><S:Body><ns2:storeOrdersResponse xmlns:ns2="x"><orderResult>'
            f'<parcellabelsPDF>{base64.b64encode(PDF).decode()}</parcellabelsPDF><shipmentResponses><mpsId>MPS1</mpsId>'
            '<parcelInformation><parcelLabelNumber>01630000000001</parcelLabelNumber></parcelInformation></shipmentResponses>'
            '</orderResult></ns2:storeOrdersResponse></S:Body></S:Envelope>')
FAULT = '<S:Envelope xmlns:S="http://schemas.xmlsoap.org/soap/envelope/"><S:Body><S:Fault><faultcode>x</faultcode><faultstring>Bad zip</faultstring><detail><authenticationFault><message>Wrong password</message></authenticationFault></detail></S:Fault></S:Body></S:Envelope>'


def _tracking(status):
    return ('<S:Envelope xmlns:S="http://schemas.xmlsoap.org/soap/envelope/"><S:Body><r><trackingresult><statusInfo><status>ACCEPTED</status>'
            '<isCurrentStatus>false</isCurrentStatus></statusInfo><statusInfo><status>' + status + '</status><isCurrentStatus>true</isCurrentStatus>'
            '<label><content>Status text</content></label></statusInfo></trackingresult></r></S:Body></S:Envelope>')


def _order(**kw):
    base = dict(id=5, order_number="ZS-5", status="processing", delivery_method="shipping", shipping_name="Mario Rossi",
                shipping_address="Via Roma 12/A", shipping_city="Milano", shipping_postal_code="20100", shipping_country="it",
                shipping_phone="123", shipping_email="m@x.it", total_weight=0.0)
    base.update(kw)
    return SimpleNamespace(**base)


class FakeShipments:
    def __init__(self):
        self.rows = {}
    def for_order(self, oid): return self.rows.get(oid)
    def add(self, s): self.rows[s.order_id] = s; return s
    def delete(self, s): self.rows.pop(s.order_id, None)
    def commit(self): pass


class FakeOrders:
    def __init__(self): self.calls = []
    def update_status(self, oid, status, user=None): self.calls.append((oid, status))


def _router(calls, store=STORE_OK, tracking=None):
    def handler(request):
        body = request.content.decode()
        calls.append((str(request.url), body))
        if "getAuth" in body: return httpx.Response(200, text=LOGIN_OK)
        if "storeOrders" in body: return httpx.Response(200, text=store)
        if "getTrackingData" in body: return httpx.Response(200, text=tracking or _tracking("IN_TRANSIT"))
        return httpx.Response(200, text="<a/>")
    return handler


def _client(handler, config=CONFIG):
    return DpdClient(config, transport=httpx.MockTransport(handler))


def _service(handler, orders=None, order=None, config=CONFIG):
    shipments = FakeShipments()
    return ShipmentService(_client(handler, config), config, shipments, lambda oid: order or _order(), orders=orders), shipments


def test_config_parsing_and_flags():
    config = DpdConfig.from_settings({"dpd_delis_id": " user ", "dpd_api_secret": "pw", "dpd_sandbox": "false", "dpd_product": "e12",
                                      "dpd_sender_name": "S", "dpd_sender_address": "A 1", "dpd_sender_postal_code": "1",
                                      "dpd_sender_city": "C", "dpd_sender_country": "it"})
    assert config.delis_id == "user" and config.product == "E12" and config.sandbox is False and config.sender_country == "IT"
    assert config.configured and config.can_buy_labels
    empty = DpdConfig.from_settings({})
    assert empty.sandbox is True and empty.product == "CL" and not empty.configured and not empty.can_buy_labels
    assert not DpdConfig(delis_id="u", password="p").can_buy_labels


@pytest.mark.parametrize("line,expected", [("Via Roma 12/A", ("Via Roma", "12/A")), ("Piazza Duomo", ("Piazza Duomo", "")), ("", ("", ""))])
def test_split_address(line, expected):
    assert split_address(line) == expected


def test_payload_has_grams_house_number_sender_and_pickup_shop():
    p = shipment_payload(_order(), CONFIG)
    assert p["weight_grams"] == 100 and p["recipient"]["house_number"] == "12/A" and p["recipient"]["country"] == "IT"
    assert p["sender"]["city"] == "Torino" and "pickup_shop_id" not in p
    assert shipment_payload(_order(total_weight=2.5), CONFIG)["weight_grams"] == 2500
    shop = {"provider": "dpd", "id": "IT1234"}
    assert shipment_payload(_order(pickup_point=shop), CONFIG)["pickup_shop_id"] == "IT1234"
    assert "pickup_shop_id" not in shipment_payload(_order(pickup_point=dict(shop, provider="sendcloud")), CONFIG)


def test_create_label_stores_label_and_marks_shipped_once():
    calls = []
    orders = FakeOrders()
    service, shipments = _service(_router(calls), orders)
    first = service.create_label(5)
    again = service.create_label(5)
    assert first is again
    assert sum("storeOrders" in b for _, b in calls) == 1 and sum("getAuth" in b for _, b in calls) == 1
    assert calls[0][0].startswith("https://public-ws-stage.dpd.com/")
    assert (first.tracking_number, first.mps_id, first.label_pdf) == ("01630000000001", "MPS1", PDF)
    assert "01630000000001" in first.tracking_url
    assert orders.calls == [(5, "shipped")]
    assert service.label_pdf(5) == PDF
    store_body = next(b for _, b in calls if "storeOrders" in b)
    assert "<sendingDepot>0163</sendingDepot>" in store_body and "<weight>100</weight>" in store_body


def test_production_toggle_uses_production_host():
    calls = []
    service, _ = _service(_router(calls), config=DpdConfig(**{**CONFIG.__dict__, "sandbox": False}))
    service.create_label(5)
    assert calls[0][0].startswith("https://public-ws.dpd.com/")


def test_request_xml_escapes_customer_text():
    calls = []
    service, _ = _service(_router(calls), order=_order(shipping_name="A & <B>"))
    service.create_label(5)
    body = next(b for _, b in calls if "storeOrders" in b)
    assert "A &amp; &lt;B&gt;" in body


def test_create_label_needs_configuration_and_a_courier_order():
    service, _ = _service(_router([]), config=DpdConfig(delis_id="u", password="p"))
    with pytest.raises(DpdNotConfiguredError):
        service.create_label(5)
    service, _ = _service(_router([]), order=_order(delivery_method="store_pickup"))
    with pytest.raises(DpdShipmentError):
        service.create_label(5)
    service, _ = _service(_router([]), order=_order(shipping_city=""))
    with pytest.raises(DpdShipmentError, match="city"):
        service.create_label(5)


def test_soap_fault_and_network_errors_are_mapped():
    service, shipments = _service(lambda r: httpx.Response(500, text=FAULT))
    with pytest.raises(DpdShipmentError, match="Wrong password"):
        service.create_label(5)
    assert shipments.rows == {}
    def boom(request): raise httpx.ConnectError("down")
    with pytest.raises(DpdAPIError, match="Could not reach DPD"):
        _client(boom).tracking("1")
    with pytest.raises(DpdAPIError, match="Invalid response"):
        _client(lambda r: httpx.Response(200, text="not xml")).tracking("1")
    with pytest.raises(DpdAPIError, match="Invalid response"):
        _client(lambda r: httpx.Response(200, text='<!DOCTYPE x [<!ENTITY a "b">]><x/>')).tracking("1")
    with pytest.raises(DpdAPIError, match="not configured"):
        DpdClient(DpdConfig()).tracking("1")


def test_store_order_faults_in_a_200_answer_are_reported():
    bad = STORE_OK.replace("<orderResult>", "<orderResult><faults><errorMessage>Invalid product</errorMessage></faults>").replace("<parcelLabelNumber>01630000000001</parcelLabelNumber>", "")
    service, shipments = _service(_router([], store=bad))
    with pytest.raises(DpdShipmentError, match="Invalid product"):
        service.create_label(5)
    assert shipments.rows == {}


def test_cancel_forgets_the_shipment():
    service, shipments = _service(_router([]))
    with pytest.raises(DpdShipmentNotFoundError):
        service.cancel(5)
    service.create_label(5)
    service.cancel(5)
    assert shipments.rows == {}
    with pytest.raises(DpdShipmentNotFoundError):
        service.label_pdf(5)


def _sync(status, order_status="shipped", orders=None):
    calls = []
    service, shipments = _service(_router(calls, tracking=_tracking(status)), orders)
    service.create_label(5)
    return TrackingSync(_client(_router(calls, tracking=_tracking(status))), shipments, service, orders=orders,
                        order_status=lambda oid: order_status), shipments


def test_refresh_stores_status_and_delivery_completes_a_shipped_order_only():
    orders = FakeOrders()
    sync, shipments = _sync("IN_TRANSIT", orders=orders)
    assert sync.refresh(5).status == "IN_TRANSIT" and shipments.rows[5].status_message == "Status text"
    orders.calls.clear()
    sync, shipments = _sync("DELIVERED", orders=orders)
    orders.calls.clear()
    sync.refresh(5)
    assert orders.calls == [(5, "completed")] and shipments.rows[5].status == "DELIVERED"
    other = FakeOrders()
    sync, _ = _sync("DELIVERED", order_status="cancelled", orders=other)
    other.calls.clear()
    sync.refresh(5)
    assert other.calls == []
    with pytest.raises(DpdShipmentNotFoundError):
        TrackingSync(_client(_router([])), FakeShipments(), None).refresh(9)


def test_pickup_mapping_and_client_search():
    assert to_pickup_point({"name": "no id"}) is None
    point = to_pickup_point({"id": "IT1", "name": "Shop", "street": "Via Roma", "house_number": "3", "city": "Milano", "postal_code": "20100", "distance": "0.25"})
    assert point == {"id": "IT1", "carrier": "DPD", "name": "Shop", "address": "Via Roma 3", "city": "Milano", "postal_code": "20100", "distance_m": 250}
    xml = ('<S:Envelope xmlns:S="http://schemas.xmlsoap.org/soap/envelope/"><S:Body><r><parcelShop><parcelShopId>IT9</parcelShopId><company>P</company>'
           '<street>Via X</street><houseNo>1</houseNo><zipCode>20100</zipCode><city>Milano</city><distance>1.5</distance></parcelShop></r></S:Body></S:Envelope>')
    def handler(request):
        body = request.content.decode()
        return httpx.Response(200, text=LOGIN_OK if "getAuth" in body else xml)
    found = pickup_points_near(_client(handler), "IT", "20100")
    assert [p["id"] for p in found] == ["IT9"] and found[0]["distance_m"] == 1500


@pytest.mark.parametrize("code", ["it", "de", "es", "fr"])
def test_every_visible_string_is_translated(code):
    root = Path(__file__).resolve().parent.parent
    found = set(re.findall(r'N_\("((?:[^"\\]|\\.)*)"\)', (root / "plugin.py").read_text(encoding="utf-8")))
    for name in ("service.py", "client.py", "tracking_sync.py"):
        found |= set(re.findall(r'(?:Error|Violation)\(\s*"((?:[^"\\]|\\.)*)"[,)]', (root / name).read_text(encoding="utf-8")))
    found.add("DPD refused the request.")
    found |= set(re.findall(r"_\('((?:[^'\\]|\\.)*)'\)", (root / "templates/order_label_overlay.jinja2").read_text(encoding="utf-8")))
    catalog = json.loads((root / "locales" / f"{code}.json").read_text(encoding="utf-8"))
    assert not sorted(s for s in found if s not in catalog)


def test_tracking_hook_and_overlay_are_declared():
    from app.core.plugin_contracts import ShipmentTrackingProvider
    from app.plugins.dpd.plugin import DpdPlugin
    plugin = DpdPlugin()
    assert plugin.id == "dpd" and plugin.version == "1.0.0"
    assert plugin.get_backoffice_overlays()[0]["permission"] == "orders:manage"
    assert isinstance(plugin, ShipmentTrackingProvider)


def test_tracking_hook_answers_from_the_stored_shipment():
    from app.plugins.dpd.plugin import DpdPlugin
    import app.plugins.dpd.plugin as module
    row = DpdShipmentORM(order_id=5, tracking_number="T1", tracking_url="https://tracking.dpd.de/x")
    module.DpdShipmentRepository = lambda session: SimpleNamespace(for_order=lambda oid: row if oid == 5 else None)
    plugin = DpdPlugin()
    assert plugin.get_shipment_tracking(5, None) == {"carrier_name": "DPD", "tracking_code": "T1", "tracking_url": "https://tracking.dpd.de/x"}
    assert plugin.get_shipment_tracking(6, None) is None
