"""Plugin configuration read from the store ``extra_settings`` (SRP: parsing only, no I/O)."""

from dataclasses import dataclass
from typing import Any, Mapping

from app.core.security import decrypt_field

DELIS_ID_KEY = "dpd_delis_id"
SECRET_KEY_KEY = "dpd_api_secret"        # "secret" in the name: stored encrypted
SANDBOX_KEY = "dpd_sandbox"
PRODUCT_KEY = "dpd_product"
SENDER_NAME_KEY = "dpd_sender_name"
SENDER_ADDRESS_KEY = "dpd_sender_address"
SENDER_POSTAL_CODE_KEY = "dpd_sender_postal_code"
SENDER_CITY_KEY = "dpd_sender_city"
SENDER_COUNTRY_KEY = "dpd_sender_country"

DEFAULT_PRODUCT = "CL"  # DPD Classic


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


@dataclass(frozen=True)
class DpdConfig:
    delis_id: str = ""
    password: str = ""
    sandbox: bool = True
    product: str = DEFAULT_PRODUCT
    sender_name: str = ""
    sender_address: str = ""
    sender_postal_code: str = ""
    sender_city: str = ""
    sender_country: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.delis_id and self.password)

    @property
    def has_sender(self) -> bool:
        return bool(
            self.sender_name and self.sender_address and self.sender_postal_code
            and self.sender_city and len(self.sender_country) == 2
        )

    @property
    def can_buy_labels(self) -> bool:
        return self.configured and self.has_sender

    @classmethod
    def from_settings(cls, extra: Mapping[str, Any]) -> "DpdConfig":
        return cls(
            delis_id=_text(extra.get(DELIS_ID_KEY)),
            password=(decrypt_field(extra.get(SECRET_KEY_KEY, "")) or "").strip(),
            sandbox=extra.get(SANDBOX_KEY, True) in (True, "true", "True", "1", 1),
            product=_text(extra.get(PRODUCT_KEY)).upper() or DEFAULT_PRODUCT,
            sender_name=_text(extra.get(SENDER_NAME_KEY)),
            sender_address=_text(extra.get(SENDER_ADDRESS_KEY)),
            sender_postal_code=_text(extra.get(SENDER_POSTAL_CODE_KEY)),
            sender_city=_text(extra.get(SENDER_CITY_KEY)),
            sender_country=_text(extra.get(SENDER_COUNTRY_KEY)).upper(),
        )
