"""Delivery sync. DPD's Shipper Web Services have no push webhooks, so staff trigger a poll per order."""

import logging
from typing import Callable, Optional

from app.plugins.dpd.client import DpdAPIError, DpdClient
from app.plugins.dpd.errors import DpdShipmentError, DpdShipmentNotFoundError
from app.plugins.dpd.models import DpdShipmentORM
from app.plugins.dpd.repository import DpdShipmentRepository
from app.plugins.dpd.service import IOrderStatusChanger, ShipmentService

logger = logging.getLogger(__name__)


class TrackingSync:
    def __init__(
        self,
        client: DpdClient,
        shipments: DpdShipmentRepository,
        service: ShipmentService,
        orders: Optional[IOrderStatusChanger] = None,
        order_status: Optional[Callable[[int], Optional[str]]] = None,
    ):
        self._client = client
        self._shipments = shipments
        self._service = service
        self._orders = orders
        self._order_status = order_status

    def refresh(self, order_id: int) -> DpdShipmentORM:
        """Read the parcel's latest scan from DPD; a delivered parcel completes a shipped order."""
        shipment = self._shipments.for_order(order_id)
        if shipment is None:
            raise DpdShipmentNotFoundError("No shipment for this order.")
        try:
            data = self._client.tracking(shipment.tracking_number)
        except DpdAPIError as exc:
            raise DpdShipmentError(str(exc)) from exc
        self._service.apply_tracking(shipment, data)
        if data.get("delivered"):
            self._complete(order_id)
        return shipment

    def _complete(self, order_id: int) -> None:
        if self._orders is None or (self._order_status and self._order_status(order_id) != "shipped"):
            return
        try:
            self._orders.update_status(order_id, "completed", None)
        except Exception:
            logger.warning("Order %s could not be completed after delivery.", order_id, exc_info=True)
