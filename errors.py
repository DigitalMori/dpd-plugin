from app.core.exceptions import BusinessRuleViolationError, DomainValidationError, EntityNotFoundError


class DpdNotConfiguredError(BusinessRuleViolationError):
    pass


class DpdShipmentError(DomainValidationError):
    pass


class DpdShipmentNotFoundError(EntityNotFoundError):
    pass
