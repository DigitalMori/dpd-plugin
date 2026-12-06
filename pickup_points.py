"""DPD Pickup parcel shops as the core's neutral pickup points (SRP: mapping only, the client does the I/O)."""

from typing import Any, Dict, List, Optional, Protocol

PROVIDER_ID = "dpd"


class IParcelShopSource(Protocol):
    def parcel_shops(self, country: str, postal_code: str, limit: int = 20) -> List[Dict[str, Any]]: ...


def to_pickup_point(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not raw.get("id"):
        return None
    street = " ".join(f"{raw.get('street') or ''} {raw.get('house_number') or ''}".split())
    try:
        distance: Optional[int] = int(float(raw["distance"]) * 1000) if raw.get("distance") else None  # DPD answers km
    except (TypeError, ValueError):
        distance = None
    return {
        "id": str(raw["id"]),
        "carrier": "DPD",
        "name": str(raw.get("name") or ""),
        "address": street,
        "city": str(raw.get("city") or ""),
        "postal_code": str(raw.get("postal_code") or ""),
        "distance_m": distance,
    }


def pickup_points_near(source: IParcelShopSource, country: str, postal_code: str) -> List[Dict[str, Any]]:
    return [point for point in map(to_pickup_point, source.parcel_shops(country, postal_code)) if point]


def parcel_shop_id(order: Any) -> Optional[str]:
    """The DPD parcel shop the customer chose for ``order``, if any."""
    point = getattr(order, "pickup_point", None)
    if not isinstance(point, dict) or point.get("provider") != PROVIDER_ID or not point.get("id"):
        return None
    return str(point["id"])
