"""Minimal DPD Shipper Web Services client (SOAP over HTTPS: login token, shipments, tracking, parcel shops)."""

import base64
import logging
from typing import Any, Dict, List, Optional

import httpx

from app.plugins.dpd.config import DpdConfig
from app.plugins.dpd import soap

logger = logging.getLogger(__name__)

PRODUCTION_BASE = "https://public-ws.dpd.com/services"
SANDBOX_BASE = "https://public-ws-stage.dpd.com/services"
LOGIN_PATH = "/LoginService/V2_0/"
SHIPMENT_PATH = "/ShipmentService/V4_4/"
LIFECYCLE_PATH = "/ParcelLifeCycleService/V2_0/"
PARCEL_SHOP_PATH = "/ParcelShopFinderService/V5_0/"
TRACKING_URL = "https://tracking.dpd.de/parcelstatus?query={number}&locale=en_D2"
AUTH_NS = "http://dpd.com/common/service/types/Authentication/2.0"
LOGIN_NS = "http://dpd.com/common/service/types/LoginService/2.0"
SHIPMENT_NS = "http://dpd.com/common/service/types/ShipmentService/4.4"
LIFECYCLE_NS = "http://dpd.com/common/service/types/ParcelLifeCycleService/2.0"
PARCEL_SHOP_NS = "http://dpd.com/common/service/types/ParcelShopFinderService/5.0"
TIMEOUT_SECONDS = 20.0
MAX_SHOPS = 20


class DpdAPIError(Exception):
    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


class DpdClient:
    def __init__(self, config: DpdConfig, transport: Optional[httpx.BaseTransport] = None):
        self._config = config
        self._transport = transport
        self._session: Optional[Dict[str, str]] = None  # login result, kept for this client's lifetime

    @property
    def is_configured(self) -> bool:
        return self._config.configured

    @property
    def _base(self) -> str:
        return SANDBOX_BASE if self._config.sandbox else PRODUCTION_BASE

    def _post(self, path: str, header: str, body: str) -> soap.ET.Element:
        if not self.is_configured:
            raise DpdAPIError("DPD is not configured.")
        try:
            with httpx.Client(timeout=TIMEOUT_SECONDS, transport=self._transport) as http:
                response = http.post(
                    f"{self._base}{path}", content=soap.envelope(header, body),
                    headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": '""'},
                )
        except httpx.HTTPError as exc:
            logger.warning("DPD request failed: %s", exc.__class__.__name__)
            raise DpdAPIError("Could not reach DPD.") from exc
        try:
            root = soap.parse(response.content)
        except (ValueError, soap.ET.ParseError):
            if response.status_code >= 400:
                raise DpdAPIError(f"DPD answered {response.status_code}.", response.status_code)
            raise DpdAPIError("Invalid response from DPD.", response.status_code)
        fault = soap.fault_message(root)
        if fault or response.status_code >= 400:
            raise DpdAPIError(fault or f"DPD answered {response.status_code}.", response.status_code)
        return root

    def _login(self) -> Dict[str, str]:
        if self._session is None:
            body = soap.tag("ns:getAuth", soap.children(
                soap.tag("delisId", self._config.delis_id),
                soap.tag("password", self._config.password),
                soap.tag("messageLanguage", "en_EN"),
            ), f' xmlns:ns="{LOGIN_NS}"')
            root = self._post(LOGIN_PATH, "", body)
            token = soap.text(root, "authToken")
            if not token:
                raise DpdAPIError("Invalid response from DPD.")
            self._session = {"token": token, "depot": soap.text(root, "depot")}
        return self._session

    def _auth_header(self) -> str:
        session = self._login()
        return soap.tag("ns:authentication", soap.children(
            soap.tag("delisId", self._config.delis_id),
            soap.tag("authToken", session["token"]),
            soap.tag("messageLanguage", "en_EN"),
        ), f' xmlns:ns="{AUTH_NS}"')

    @staticmethod
    def _address(name: str, party: Dict[str, str]) -> str:
        return soap.tag(name, soap.children(
            soap.tag("name1", party.get("name", "")[:35]),
            soap.tag("street", party.get("street", "")),
            soap.tag("houseNo", party.get("house_number", "")) if party.get("house_number") else "",
            soap.tag("country", party.get("country", "")),
            soap.tag("zipCode", party.get("postal_code", "")),
            soap.tag("city", party.get("city", "")),
            soap.tag("phone", party.get("phone", "")) if party.get("phone") else "",
            soap.tag("email", party.get("email", "")) if party.get("email") else "",
        ))

    def store_order(self, shipment: Dict[str, Any]) -> Dict[str, Any]:
        """Create one shipment and its PDF label: ``tracking_number``, ``mps_id``, ``label_pdf`` (bytes)."""
        header = self._auth_header()
        service_data = [soap.tag("orderType", "consignment")]
        if shipment.get("pickup_shop_id"):
            service_data.append(soap.tag("parcelShopDelivery", soap.children(
                soap.tag("parcelShopId", shipment["pickup_shop_id"]),
                soap.tag("parcelShopNotification", soap.children(
                    soap.tag("channel", 1), soap.tag("value", shipment.get("recipient", {}).get("email", "")),
                    soap.tag("language", "EN"),
                )) if shipment.get("recipient", {}).get("email") else "",
            )))
        order = soap.tag("order", soap.children(
            soap.tag("generalShipmentData", soap.children(
                soap.tag("mpsCustomerReferenceNumber1", shipment.get("reference", "")[:35]),
                soap.tag("sendingDepot", self._login()["depot"]),
                soap.tag("product", shipment["product"]),
                self._address("sender", shipment["sender"]),
                self._address("recipient", shipment["recipient"]),
            )),
            soap.tag("parcels", soap.children(
                soap.tag("customerReferenceNumber1", shipment.get("reference", "")[:35]),
                soap.tag("weight", shipment["weight_grams"]),
            )),
            soap.tag("productAndServiceData", soap.children(*service_data)),
        ))
        body = soap.tag("ns:storeOrders", soap.children(
            soap.tag("printOptions", soap.children(
                soap.tag("printerLanguage", "PDF"), soap.tag("paperFormat", "A6"),
            )),
            order,
        ), f' xmlns:ns="{SHIPMENT_NS}"')
        root = self._post(SHIPMENT_PATH, header, body)
        pdf_b64 = soap.text(root, "parcellabelsPDF")
        number = soap.text(root, "parcelLabelNumber")
        errors = [soap.text(n, "errorMessage") for n in soap.all_nodes(root, "faults") if soap.text(n, "errorMessage")]
        if errors:
            raise DpdAPIError(errors[0])
        if not number:
            raise DpdAPIError("Invalid response from DPD.")
        try:
            pdf = base64.b64decode(pdf_b64, validate=False) if pdf_b64 else b""
        except ValueError:
            pdf = b""
        return {"tracking_number": number, "mps_id": soap.text(root, "mpsId"), "label_pdf": pdf}

    def tracking(self, parcel_number: str) -> Dict[str, Any]:
        """Latest scan of a parcel: ``status`` (DPD code), ``message`` and ``delivered``."""
        body = soap.tag("ns:getTrackingData", soap.tag("parcelLabelNumber", parcel_number), f' xmlns:ns="{LIFECYCLE_NS}"')
        root = self._post(LIFECYCLE_PATH, self._auth_header(), body)
        current = None
        for info in soap.all_nodes(root, "statusInfo"):
            if soap.text(info, "isCurrentStatus").lower() == "true":
                current = info
        if current is None:
            return {"status": "", "message": "", "delivered": False}
        status = soap.text(current, "status").upper()
        return {"status": status, "message": soap.text(current, "content"), "delivered": status == "DELIVERED"}

    def parcel_shops(self, country: str, postal_code: str, limit: int = MAX_SHOPS) -> List[Dict[str, Any]]:
        """Pickup parcel shops around a postal code."""
        body = soap.tag("ns:findParcelShops", soap.children(
            soap.tag("countryCode", country.upper()), soap.tag("zipCode", postal_code),
            soap.tag("limit", limit),
        ), f' xmlns:ns="{PARCEL_SHOP_NS}"')
        root = self._post(PARCEL_SHOP_PATH, self._auth_header(), body)
        shops = []
        for node in soap.all_nodes(root, "parcelShop"):
            shops.append({
                "id": soap.text(node, "parcelShopId"), "name": soap.text(node, "company"),
                "street": soap.text(node, "street"), "house_number": soap.text(node, "houseNo"),
                "city": soap.text(node, "city"), "postal_code": soap.text(node, "zipCode"),
                "distance": soap.text(node, "distance"),
            })
        return shops[:limit]


def tracking_url(number: str) -> str:
    return TRACKING_URL.format(number=number)
