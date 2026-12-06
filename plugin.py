from typing import Any, Dict, List, Optional

from fastapi import APIRouter

from app.core.i18n import N_
from app.core.plugins import BasePlugin
from app.repositories.settings import SettingsRepository
from app.plugins.dpd.client import DpdAPIError, DpdClient
from app.plugins.dpd.config import (
    DELIS_ID_KEY, PRODUCT_KEY, SANDBOX_KEY, SECRET_KEY_KEY, SENDER_ADDRESS_KEY, SENDER_CITY_KEY,
    SENDER_COUNTRY_KEY, SENDER_NAME_KEY, SENDER_POSTAL_CODE_KEY, DpdConfig,
)
from app.plugins.dpd.models import DpdShipmentORM
from app.plugins.dpd.pickup_points import pickup_points_near
from app.plugins.dpd.repository import DpdShipmentRepository
from app.plugins.dpd.router import MANAGE_PERMISSION, router as dpd_router

ORDER_PANEL_TEMPLATE = "dpd/templates/order_label_overlay.jinja2"


class DpdPlugin(BasePlugin):
    """Shipping labels, tracking numbers and delivery status through DPD's Shipper Web Services."""

    id = "dpd"
    name = "DPD"
    version = "1.0.0"
    description = "Create DPD labels for orders from the back office and keep tracking and delivery status in sync."
    author = "ZenShop Team"

    def get_models(self) -> List[Any]:
        return [DpdShipmentORM]

    def get_api_router(self) -> Optional[APIRouter]:
        return dpd_router

    def get_backoffice_overlays(self) -> List[Dict[str, str]]:
        return [{"template": ORDER_PANEL_TEMPLATE, "permission": MANAGE_PERMISSION}]

    def get_shipment_tracking(self, order_id: int, session: Any) -> Optional[Dict[str, str]]:
        """Carrier and tracking of the order's shipment, for the "order shipped" email."""
        shipment = DpdShipmentRepository(session).for_order(order_id)
        if shipment is None or not shipment.tracking_number:
            return None
        return {
            "carrier_name": "DPD",
            "tracking_code": shipment.tracking_number,
            "tracking_url": shipment.tracking_url or "",
        }

    def get_pickup_points(self, country: str, postal_code: str, session: Any) -> List[Dict[str, Any]]:
        """DPD Pickup parcel shops near the address (none until the credentials are set or when DPD fails)."""
        store = SettingsRepository(session).get_settings(1)
        config = DpdConfig.from_settings(getattr(store, "extra_settings", None) or {})
        if not config.configured:
            return []
        try:
            return pickup_points_near(DpdClient(config), country, postal_code)
        except DpdAPIError:
            return []

    def get_extra_settings_schema(self) -> List[Dict[str, Any]]:
        return [
            {
                "key": DELIS_ID_KEY,
                "label": N_("DPD DELIS ID"),
                "type": "text",
                "default": "",
                "description": N_("Your DPD user name (DELIS ID) for the Shipper Web Services."),
            },
            {
                "key": SECRET_KEY_KEY,
                "label": N_("DPD password"),
                "type": "text",
                "default": "",
                "description": N_("Password of the DELIS ID. Stored encrypted."),
            },
            {
                "key": SANDBOX_KEY,
                "label": N_("DPD test mode"),
                "type": "boolean",
                "default": True,
                "description": N_("Use DPD's test (stage) servers: labels created there are not valid for shipping. Turn off for real shipments."),
            },
            {
                "key": PRODUCT_KEY,
                "label": N_("DPD product code"),
                "type": "text",
                "default": "CL",
                "description": N_("DPD product used for labels, e.g. CL (Classic). Ask your DPD contact which products your contract includes."),
            },
            {
                "key": SENDER_NAME_KEY,
                "label": N_("Sender: name"),
                "type": "text",
                "default": "",
                "description": N_("Name or company printed on the label as the sender."),
            },
            {
                "key": SENDER_ADDRESS_KEY,
                "label": N_("Sender: street and number"),
                "type": "text",
                "default": "",
                "description": N_("Street and house number of the sender."),
            },
            {
                "key": SENDER_POSTAL_CODE_KEY,
                "label": N_("Sender: postal code"),
                "type": "text",
                "default": "",
                "description": N_("Postal code of the sender."),
            },
            {
                "key": SENDER_CITY_KEY,
                "label": N_("Sender: city"),
                "type": "text",
                "default": "",
                "description": N_("City of the sender."),
            },
            {
                "key": SENDER_COUNTRY_KEY,
                "label": N_("Sender: country"),
                "type": "text",
                "default": "",
                "description": N_("Two-letter ISO country code of the sender (e.g. IT)."),
            },
        ]
