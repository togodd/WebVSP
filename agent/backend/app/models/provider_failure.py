"""Public model-connection failures. Never expose upstream response bodies."""
from __future__ import annotations

from dataclasses import dataclass

import httpx
from openai import APIConnectionError, APIStatusError, APITimeoutError


@dataclass(frozen=True)
class ProviderFailure:
    code: str
    message: str
    provider_http_status: int | None = None

    def public(self) -> dict[str, str | int]:
        result: dict[str, str | int] = {"code": self.code, "message": self.message}
        if self.provider_http_status is not None:
            result["provider_http_status"] = self.provider_http_status
        return result


def http_failure(status: int) -> ProviderFailure:
    code, message = {
        401: ("PROVIDER_AUTH_FAILED", "The model provider rejected the API credential."),
        402: ("PROVIDER_PAYMENT_REQUIRED", "The model provider requires payment. Check the configured account balance or plan before retrying."),
        403: ("PROVIDER_ACCESS_DENIED", "The model provider denied access. Check account and model permissions."),
        404: ("PROVIDER_NOT_FOUND", "The model provider could not find the configured endpoint or model."),
        429: ("PROVIDER_RATE_LIMITED", "The model provider rate limited the request. Try again later."),
    }.get(status, ("PROVIDER_UNAVAILABLE", "The model provider is temporarily unavailable.") if status >= 500 else
          ("PROVIDER_REQUEST_REJECTED", "The model provider rejected the request."))
    return ProviderFailure(code, message, status)


def classify(error: Exception) -> ProviderFailure | None:
    if isinstance(error, APIStatusError):
        return http_failure(error.status_code)
    if isinstance(error, (APITimeoutError, httpx.TimeoutException)):
        return ProviderFailure("PROVIDER_TIMEOUT", "The model provider did not respond in time.")
    if isinstance(error, (APIConnectionError, httpx.TransportError)):
        return ProviderFailure("PROVIDER_CONNECTION_FAILED", "Could not connect to the model provider.")
    return None
