"""Errors safe to persist in jobs and expose to the UI.

Never embed response bodies, request headers, URLs, or raw transport exceptions:
providers may echo API keys or include credentials in error payloads.
"""


class ProviderError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class ImportUncertain(ProviderError):
    """A create request may have committed; reconcile before any further POST."""


class UnsafeURLError(ProviderError):
    """The requested address is not a permitted public HTTP destination."""
