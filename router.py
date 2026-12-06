"""HTTP adapter of the DPD plugin, mounted under /api/v1/plugins/dpd."""

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.core.collaborators import order_repository_for
from app.core.exceptions import BusinessRuleViolationError, DomainValidationError, EntityNotFoundError
from app.core.permissions import get_current_user, require_permission
from app.db.session import get_db
from app.plugins.dpd.client import DpdClient
from app.plugins.dpd.config import DpdConfig
from app.plugins.dpd.models import DpdShipmentORM
from app.plugins.dpd.repository import DpdShipmentRepository
from app.plugins.dpd.service import ShipmentService
from app.plugins.dpd.tracking_sync import TrackingSync
from app.repositories.settings import SettingsRepository
from app.routes.order import get_order_controller
from app.schemas.user import UserInternal

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/dpd", tags=["Plugin: DPD"])

MANAGE_PERMISSION = "orders:manage"


def get_dpd_config(db: Session = Depends(get_db)) -> DpdConfig:
    store = SettingsRepository(db).get_settings(1)
    return DpdConfig.from_settings(getattr(store, "extra_settings", None) or {})


def get_dpd_client(config: DpdConfig = Depends(get_dpd_config)) -> DpdClient:
    return DpdClient(config)


def get_shipment_service(
    client: DpdClient = Depends(get_dpd_client),
    config: DpdConfig = Depends(get_dpd_config),
    db: Session = Depends(get_db),
    order_ctrl: Any = Depends(get_order_controller),
) -> ShipmentService:
    return ShipmentService(client, config, DpdShipmentRepository(db), order_ctrl.get_by_id, orders=order_ctrl)


def get_tracking_sync(
    client: DpdClient = Depends(get_dpd_client),
    service: ShipmentService = Depends(get_shipment_service),
    db: Session = Depends(get_db),
    order_ctrl: Any = Depends(get_order_controller),
) -> TrackingSync:
    orders = order_repository_for(db)

    def order_status(order_id: int) -> Optional[str]:
        return getattr(orders.get(order_id), "status", None)

    return TrackingSync(client, DpdShipmentRepository(db), service, orders=order_ctrl, order_status=order_status)


def _view(shipment: Optional[DpdShipmentORM]) -> Dict[str, Any]:
    if shipment is None:
        return {"has_parcel": False}
    return {
        "has_parcel": True,
        "carrier": "DPD",
        "tracking_number": shipment.tracking_number,
        "tracking_url": shipment.tracking_url,
        "status": shipment.status_message or shipment.status,
        "has_label": bool(shipment.label_pdf),
    }


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, EntityNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, BusinessRuleViolationError):
        return HTTPException(status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


@router.get("/orders/{order_id}/parcel", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def order_parcel(order_id: int, service: ShipmentService = Depends(get_shipment_service)) -> Dict[str, Any]:
    return _view(service.shipment_of(order_id))


@router.post("/orders/{order_id}/parcel", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def create_label(
    order_id: int,
    service: ShipmentService = Depends(get_shipment_service),
    current_user: UserInternal = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return _view(service.create_label(order_id, current_user))
    except (EntityNotFoundError, BusinessRuleViolationError, DomainValidationError) as exc:
        raise _http_error(exc)


@router.get("/orders/{order_id}/label", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def download_label(order_id: int, service: ShipmentService = Depends(get_shipment_service)) -> Response:
    try:
        pdf = service.label_pdf(order_id)
    except (EntityNotFoundError, DomainValidationError) as exc:
        raise _http_error(exc)
    return Response(content=pdf, media_type="application/pdf", headers={"Cache-Control": "no-store"})


@router.delete("/orders/{order_id}/parcel", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def cancel_parcel(order_id: int, service: ShipmentService = Depends(get_shipment_service)) -> Dict[str, Any]:
    try:
        service.cancel(order_id)
    except (EntityNotFoundError, DomainValidationError) as exc:
        raise _http_error(exc)
    return {"has_parcel": False}


@router.post("/orders/{order_id}/tracking/refresh", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def refresh_tracking(order_id: int, sync: TrackingSync = Depends(get_tracking_sync)) -> Dict[str, Any]:
    """Poll DPD for the parcel's latest status (DPD offers no webhook); a delivered parcel completes the order."""
    try:
        return _view(sync.refresh(order_id))
    except (EntityNotFoundError, BusinessRuleViolationError, DomainValidationError) as exc:
        raise _http_error(exc)
