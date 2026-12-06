"""One DPD shipment per order (the plugin owns its table)."""

from sqlalchemy import Column, DateTime, ForeignKey, Integer, LargeBinary, String, Text

from app.core.utils import utc_now
from app.db.base import Base


class DpdShipmentORM(Base):
    __tablename__ = "dpd_shipments"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    order_id = Column(Integer, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    tracking_number = Column(String(120), nullable=False, index=True)  # DPD parcel label number
    mps_id = Column(String(120), nullable=True)
    tracking_url = Column(Text, nullable=True)
    label_pdf = Column(LargeBinary, nullable=True)  # DPD answers the label inline, not as a URL
    status = Column(String(40), nullable=True)      # DPD status code, e.g. "DELIVERED"
    status_message = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
