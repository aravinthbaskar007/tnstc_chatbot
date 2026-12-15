"""Google Gemini API wrapper using the official google-genai SDK."""

from __future__ import annotations

import logging
import time
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

logger = logging.getLogger(__name__)


class GeminiServiceError(Exception):
    """Base error for Gemini API integration failures."""

    def __init__(self, code: str, message: str, status_code: int = 503) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class GeminiNotConfiguredError(GeminiServiceError):
    """Raised when GEMINI_API_KEY is missing or left as a placeholder."""

    def __init__(self) -> None:
        super().__init__(
            code="GEMINI_NOT_CONFIGURED",
            message="Gemini API key is not configured on the server.",
            status_code=503,
        )


class GeminiTimeoutError(GeminiServiceError):
    """Raised when Gemini request times out."""

    def __init__(self) -> None:
        super().__init__(
            code="GEMINI_TIMEOUT",
            message="AI service timed out while generating a response.",
            status_code=503,
        )


class GeminiQuotaError(GeminiServiceError):
    """Raised when Gemini quota / rate limit is exceeded."""

    def __init__(self) -> None:
        super().__init__(
            code="GEMINI_QUOTA_EXCEEDED",
            message="AI service quota or rate limit was exceeded. Please try again later.",
            status_code=503,
        )


class GeminiBlockedError(GeminiServiceError):
    """Raised when Gemini blocks or returns an empty candidate response."""

    def __init__(self) -> None:
        super().__init__(
            code="GEMINI_RESPONSE_BLOCKED",
            message="AI service could not return a response for this request.",
            status_code=502,
        )


class GeminiUpstreamError(GeminiServiceError):
    """Raised for network, auth, or upstream API errors."""

    def __init__(self, detail: str = "AI service is temporarily unavailable.") -> None:
        super().__init__(
            code="GEMINI_UPSTREAM_ERROR",
            message=detail,
            status_code=502,
        )


def _classify_exception(exc: Exception) -> GeminiServiceError:
    """Map SDK/transport exceptions to friendly non-leaking service errors."""
    text = str(exc).lower()
    if isinstance(exc, GeminiServiceError):
        return exc
    if "timeout" in text or "timed out" in text or "deadline" in text:
        return GeminiTimeoutError()
    if isinstance(exc, genai_errors.APIError):
        status = getattr(exc, "code", None)
        if status == 429 or "quota" in text or "resource_exhausted" in text:
            return GeminiQuotaError()
        if status in (401, 403) or "api key" in text or "permission" in text:
            return GeminiUpstreamError("AI service authentication failed. Check server configuration.")
        if status in (500, 502, 503, 504):
            return GeminiUpstreamError("AI service is temporarily unavailable.")
        return GeminiUpstreamError("AI service returned an error.")
    if "quota" in text or "429" in text or "resource exhausted" in text:
        return GeminiQuotaError()
    if "network" in text or "connection" in text or "connect" in text:
        return GeminiUpstreamError("Network error while reaching AI service.")
    return GeminiUpstreamError("AI service could not complete the request.")


def _is_retryable(err: GeminiServiceError) -> bool:
    """Retry at most once on transient timeouts or temporary 5xx upstream errors."""
    return isinstance(err, (GeminiTimeoutError, GeminiUpstreamError))


class GeminiClientWrapper:
    """Thin wrapper around google.genai.Client with timeout and single limited retry."""

    def generate_text(
        self,
        *,
        api_key: str,
        model: str,
        contents: Any,
        system_instruction: str,
        timeout_seconds: int = 20,
        response_mime_type: str | None = None,
        temperature: float = 0.2,
    ) -> str:
        """Call Gemini generate_content with timeout and at most one retry."""
        if not api_key:
            raise GeminiNotConfiguredError()

        timeout_ms = max(5, int(timeout_seconds)) * 1000
        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=timeout_ms),
        )

        config_kwargs: dict[str, Any] = {
            "system_instruction": system_instruction,
            "temperature": temperature,
            "http_options": types.HttpOptions(timeout=timeout_ms),
        }
        if response_mime_type:
            config_kwargs["response_mime_type"] = response_mime_type

        gen_config = types.GenerateContentConfig(**config_kwargs)

        last_err: GeminiServiceError | None = None
        for attempt in range(2):
            try:
                response = client.models.generate_content(
                    model=model,
                    contents=contents,
                    config=gen_config,
                )
                text = getattr(response, "text", None)
                if text and text.strip():
                    return text.strip()

                # Check if blocked by safety/policy filters
                candidates = getattr(response, "candidates", None) or []
                if candidates:
                    finish_reason = str(getattr(candidates[0], "finish_reason", ""))
                    logger.warning("Gemini returned empty text (finish_reason=%s)", finish_reason)
                raise GeminiBlockedError()
            except GeminiBlockedError:
                raise
            except Exception as exc:
                mapped = _classify_exception(exc)
                last_err = mapped
                logger.warning(
                    "Gemini call attempt %d failed (%s)",
                    attempt + 1,
                    mapped.code,
                )
                if attempt == 0 and _is_retryable(mapped):
                    time.sleep(0.4)
                    continue
                raise mapped from exc

        raise last_err or GeminiUpstreamError()
