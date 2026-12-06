"""Creating labels and keeping shipments in step with DPD (orders are reached only through ports)."""

import logging
from typing import Any, Callable, Dict, Optional, Protocol

from app.plugins.dpd.address import split_address
from app.plugins.dpd.client import DpdAPIError, DpdClient, tracking_url
from app.plugins.dpd.config import DpdConfig
from app.plugins.dpd.errors import DpdNotConfiguredError, DpdShipmentError, DpdShipmentNotFoundError
from app.plugins.dpd.models import DpdShipmentORM
from app.plugins.dpd.pickup_points import parcel_shop_id
from app.plugins.dpd.repository import DpdShipmentRepository

logger = logging.getLogger(__name__)

MIN_WEIGHT_GRAMS = 100  # DPD weights are integer grams; never send zero


class IOrderStatusChanger(Protocol):
    def update_status(self, order_id: int, new_status: str, current_user: Optional[Any] = None) -> Any: ...


def shipment_payload(order: Any, config: DpdConfig) -> Dict[str, Any]:
    """The neutral shipment description the client turns into DPD's ``storeOrders`` request."""
    street, number = split_address(getattr(order, "shipping_address", "") or "")
    kilos = float(getattr(order, "total_weight", 0) or 0)
    payload: Dict[str, Any] = {
        "reference": order.order_number,
        "product": config.product,
        "weight_grams": max(int(round(kilos * 1000)), MIN_WEIGHT_GRAMS),
        "sender": {
            "name": config.sender_name, "street": config.sender_address, "postal_code": config.sender_postal_code,
            "city": config.sender_city, "country": config.sender_country,
        },
        "recipient": {
            "name": getattr(order, "shipping_name", None) or "",
            "street": street,
            "house_number": number,
            "city": getattr(order, "shipping_city", None) or "",
            "postal_code": getattr(order, "shipping_postal_code", None) or "",
            "country": (getattr(order, "shipping_country", None) or "").upper(),
            "phone": getattr(order, "shipping_phone", None) or "",
            "email": getattr(order, "shipping_email", None) or "",
        },
    }
    shop = parcel_shop_id(order)
    if shop:
        payload["pickup_shop_id"] = shop
    return payload


def _missing_fields(payload: Dict[str, Any]) -> list:
    recipient = payload["recipient"]
    return [f for f in ("name", "street", "city", "postal_code", "country") if not recipient.get(f)]


class ShipmentService:
    def __init__(
        self,
        client: DpdClient,
        config: DpdConfig,
        shipments: DpdShipmentRepository,
        order_reader: Callable[[int], Any],
        orders: Optional[IOrderStatusChanger] = None,
    ):
        self._client = client
        self._config = config
        self._shipments = shipments
        self._order_reader = order_reader
        self._orders = orders

    def shipment_of(self, order_id: int) -> Optional[DpdShipmentORM]:
        return self._shipments.for_order(order_id)

    def create_label(self, order_id: int, current_user: Optional[Any] = None, mark_shipped: bool = True) -> DpdShipmentORM:
        """Idempotent: an order that already has a shipment gets that shipment back."""
        if not self._config.can_buy_labels:
            raise DpdNotConfiguredError("Set the DPD credentials and the sender address in the plugin settings.")
        existing = self._shipments.for_order(order_id)
        if existing is not None:
            return existing
        order = self._order_reader(order_id)
        if getattr(order, "delivery_method", "shipping") != "shipping":
            raise DpdShipmentError("Only orders shipped by courier can get a label.")
        payload = shipment_payload(order, self._config)
        missing = _missing_fields(payload)
        if missing:
            raise DpdShipmentError("The order is missing: " + ", ".join(missing) + ".")
        try:
            data = self._client.store_order(payload)
        except DpdAPIError as exc:
            raise DpdShipmentError(str(exc)) from exc
        shipment = self._shipments.add(DpdShipmentORM(
            order_id=order_id, tracking_number=data["tracking_number"], mps_id=data.get("mps_id") or None,
            tracking_url=tracking_url(data["tracking_number"]), label_pdf=data.get("label_pdf") or None,
            status="LABEL_CREATED", status_message="Label created",
        ))
        self._shipments.commit()
        if mark_shipped and self._orders is not None:
            self._mark_shipped(order, current_user)
        return shipment

    def _mark_shipped(self, order: Any, current_user: Optional[Any]) -> None:
        if getattr(order, "status", None) in ("pending", "processing"):
            try:
                self._orders.update_status(order.id, "shipped", current_user)
            except Exception:  # the label exists and is stored: a status refusal must not hide it
                logger.warning("Order %s could not be marked as shipped after its label was created.", order.id, exc_info=True)

    def label_pdf(self, order_id: int) -> bytes:
        shipment = self._shipments.for_order(order_id)
        if shipment is None or not shipment.label_pdf:
            raise DpdShipmentNotFoundError("No label for this order.")
        return bytes(shipment.label_pdf)

    def cancel(self, order_id: int) -> None:
        """DPD's Shipper Web Services have no cancel call: this forgets the shipment so a new label can be made."""
        shipment = self._shipments.for_order(order_id)
        if shipment is None:
            raise DpdShipmentNotFoundError("No shipment for this order.")
        self._shipments.delete(shipment)
        self._shipments.commit()

    def apply_tracking(self, shipment: DpdShipmentORM, data: Dict[str, Any]) -> DpdShipmentORM:
        if data.get("status"):
            shipment.status = str(data["status"])[:40]
            shipment.status_message = (str(data.get("message") or "") or shipment.status_message or "")[:200] or None
        self._shipments.commit()
        return shipment
