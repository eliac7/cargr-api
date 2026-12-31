"""Domain exceptions raised by the car.gr client and service layer."""


class CarGrError(Exception):
    """Base class for all errors raised by this package."""


class CarGrBlockedError(CarGrError):
    """car.gr / Cloudflare blocked the browser session."""

    def __init__(self, message: str, *, blocked_ip: bool = False):
        super().__init__(message)
        self.blocked_ip = blocked_ip


class CarGrNotFoundError(CarGrError):
    """The requested listing does not exist."""


class CarGrUpstreamError(CarGrError):
    """car.gr returned an unexpected or invalid response."""


class CarGrTransportError(CarGrError):
    """The browser transport could not be started or used."""


class FilterValidationError(CarGrError):
    """One or more search filter parameters are invalid."""

    def __init__(self, errors: list[dict]):
        self.errors = errors
        summary = "; ".join(err.get("message", "invalid filter") for err in errors)
        super().__init__(summary)
