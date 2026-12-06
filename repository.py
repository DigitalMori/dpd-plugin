from typing import Optional

from sqlalchemy.orm import Session

from app.plugins.dpd.models import DpdShipmentORM


class DpdShipmentRepository:
    def __init__(self, db: Session):
        self.db = db

    def for_order(self, order_id: int) -> Optional[DpdShipmentORM]:
        return self.db.query(DpdShipmentORM).filter(DpdShipmentORM.order_id == order_id).first()

    def add(self, shipment: DpdShipmentORM) -> DpdShipmentORM:
        self.db.add(shipment)
        return shipment

    def delete(self, shipment: DpdShipmentORM) -> None:
        self.db.delete(shipment)

    def commit(self) -> None:
        self.db.commit()
