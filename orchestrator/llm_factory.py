"""Free-tier LLM factory (Groq + Google Gemini Flash) with automatic 429 fallback."""

from __future__ import annotations

import asyncio
import logging
import os
import random
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Generic, Protocol, TypeVar

from dotenv import load_dotenv
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from pydantic import BaseModel

from orchestrator.state import LLMCallMetadata

logger = logging.getLogger(__name__)

TModel = TypeVar("TModel", bound=BaseModel)

DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_PRIMARY_PROVIDER = "groq"
DEFAULT_FALLBACK_PROVIDER = "gemini"

DEFAULT_MAX_RETRY_ROUNDS = 3
DEFAULT_RETRY_BACKOFF_SECONDS: tuple[float, ...] = (3.0, 6.0, 10.0)
DEFAULT_MAX_RETRY_WAIT_SECONDS = 15.0
DEFAULT_JITTER_RANGE: tuple[float, float] = (0.15, 0.75)

_GEMINI_3X_RE = re.compile(r"(?:^|/)gemini-3(?:\.\d+|-|$)", re.IGNORECASE)
_RETRY_AFTER_MIN_SEC_RE = re.compile(
    r"(?:try\s+again\s+in|retry\s+(?:in|after))\s+(\d+)m\s*(\d+(?:\.\d+)?)s\b",
    re.IGNORECASE,
)
_RETRY_AFTER_SEC_RE = re.compile(
    r"(?:try\s+again\s+in|retry\s+(?:in|after)|retry[-_ ]?after\s*[:=]|"
    r"retryDelay[\"']?\s*[:=]\s*[\"']?)\s*(\d+(?:\.\d+)?)\s*"
    r"(ms|milliseconds?|s|sec|secs|seconds?)?\b",
    re.IGNORECASE,
)

PLACEHOLDER_API_KEYS: frozenset[str] = frozenset(
    {
        "your_groq_api_key_here",
        "your_google_ai_studio_api_key_here",
        "changeme",
        "placeholder",
    }
)

FALLBACK_ERROR_MARKERS: tuple[str, ...] = (
    "429",
    "rate limit",
    "rate_limit",
    "ratelimit",
    "too many requests",
    "resource exhausted",
    "resource_exhausted",
    "quota",
    "503",
    "502",
    "504",
    "unavailable",
    "service unavailable",
    "temporarily unavailable",
    "overloaded",
    "timed out",
    "timeout",
    "connection error",
    "connecterror",
    "apiconnectionerror",
)


class LLMFactoryError(RuntimeError):
    """Base error raised by the LLM factory."""


class LLMConfigurationError(LLMFactoryError):
    """Raised when no valid free-tier LLM provider is configured."""


class LLMRateLimitError(LLMFactoryError):
    """Raised (or simulated) when a provider hits HTTP 429 / free-tier quota."""


class LLMProviderUnavailableError(LLMFactoryError):
    """Raised when a provider is temporarily unavailable or unreachable."""


class LLMExhaustedError(LLMFactoryError):
    """Raised when every configured LLM provider failed."""

    def __init__(self, errors: Sequence[tuple[str, Exception]]) -> None:
        self.errors = list(errors)
        details = "; ".join(f"{name}: {type(err).__name__}({err})" for name, err in errors)
        super().__init__(f"Todos os provedores LLM falharam: {details}")


@dataclass(frozen=True)
class StructuredInvocationResult(Generic[TModel]):
    """Parsed Pydantic model paired with call metadata and token counts."""

    parsed: TModel
    metadata: LLMCallMetadata


class StructuredProvider(Protocol):
    """Single LLM backend capable of returning validated Pydantic structured outputs."""

    @property
    def provider_name(self) -> str: ...

    @property
    def model_name(self) -> str: ...

    async def ainvoke_structured(
        self,
        schema: type[TModel],
        messages: Sequence[BaseMessage],
    ) -> tuple[TModel, int, int, int]: ...


class StructuredLLMClient(Protocol):
    """Dependency-injected LLM interface consumed by all factory agents."""

    async def invoke_structured(
        self,
        schema: type[TModel],
        messages: Sequence[BaseMessage],
        *,
        agent_name: str,
    ) -> StructuredInvocationResult[TModel]: ...


def is_fallback_eligible_error(exc: Exception) -> bool:
    """Return True when an exception indicates rate-limit (429) or transient unavailability."""
    if isinstance(exc, (LLMRateLimitError, LLMProviderUnavailableError, TimeoutError)):
        return True

    status_code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if isinstance(status_code, int) and status_code in {408, 429, 500, 502, 503, 504}:
        return True

    response = getattr(exc, "response", None)
    resp_status = getattr(response, "status_code", None)
    if isinstance(resp_status, int) and resp_status in {408, 429, 500, 502, 503, 504}:
        return True

    combined_text = f"{type(exc).__name__}: {exc}".lower()
    return any(marker in combined_text for marker in FALLBACK_ERROR_MARKERS)


def extract_retry_after_seconds(exc: Exception) -> float | None:
    """Extract a positive retry delay hint (seconds) from HTTP headers or error text."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is not None and hasattr(headers, "items"):
        lowered_headers = {str(k).lower(): str(v).strip() for k, v in headers.items()}
        if "retry-after-ms" in lowered_headers:
            try:
                ms_value = float(lowered_headers["retry-after-ms"])
                if ms_value > 0:
                    return ms_value / 1000.0
            except ValueError:
                pass
        if "retry-after" in lowered_headers:
            try:
                sec_value = float(lowered_headers["retry-after"])
                if sec_value > 0:
                    return sec_value
            except ValueError:
                pass

    message = str(exc)
    min_sec_match = _RETRY_AFTER_MIN_SEC_RE.search(message)
    if min_sec_match:
        minutes = float(min_sec_match.group(1))
        seconds = float(min_sec_match.group(2))
        total = minutes * 60.0 + seconds
        return total if total > 0 else None

    sec_match = _RETRY_AFTER_SEC_RE.search(message)
    if sec_match:
        value = float(sec_match.group(1))
        unit = (sec_match.group(2) or "s").lower()
        if unit.startswith("ms") or unit.startswith("millisecond"):
            value /= 1000.0
        return value if value > 0 else None

    return None


def _default_jitter() -> float:
    return random.uniform(*DEFAULT_JITTER_RANGE)


def _compute_retry_delay(
    retry_index: int,
    round_failures: Sequence[tuple[str, Exception]],
    *,
    backoff_schedule: Sequence[float],
    max_retry_wait_seconds: float,
    jitter_fn: Callable[[], float],
) -> float:
    base_delay = (
        float(backoff_schedule[min(retry_index, len(backoff_schedule) - 1)])
        if backoff_schedule
        else 3.0
    )
    hints = [
        hint
        for _, exc in round_failures
        if (hint := extract_retry_after_seconds(exc)) is not None and hint > 0
    ]
    target_delay = max(base_delay, min(hints)) if hints else base_delay
    jitter = max(0.0, float(jitter_fn()))
    return min(max_retry_wait_seconds, target_delay + jitter)


def _uses_fixed_gemini_sampling(model_name: str) -> bool:
    """Return True for Gemini 3.x models whose sampling defaults reject custom temperature."""
    return bool(_GEMINI_3X_RE.search(model_name.strip()))


def _extract_token_usage(raw_message: Any) -> tuple[int, int, int]:
    usage = getattr(raw_message, "usage_metadata", None)
    if isinstance(usage, dict):
        input_tokens = int(usage.get("input_tokens") or 0)
        output_tokens = int(usage.get("output_tokens") or 0)
        total_tokens = int(usage.get("total_tokens") or (input_tokens + output_tokens))
        return max(0, input_tokens), max(0, output_tokens), max(0, total_tokens)

    response_metadata = getattr(raw_message, "response_metadata", None)
    if isinstance(response_metadata, dict):
        token_usage = response_metadata.get("token_usage") or response_metadata.get("usage")
        if isinstance(token_usage, dict):
            input_tokens = int(
                token_usage.get("prompt_tokens") or token_usage.get("input_tokens") or 0
            )
            output_tokens = int(
                token_usage.get("completion_tokens") or token_usage.get("output_tokens") or 0
            )
            total_tokens = int(token_usage.get("total_tokens") or (input_tokens + output_tokens))
            return max(0, input_tokens), max(0, output_tokens), max(0, total_tokens)

    return 0, 0, 0


class LangChainStructuredProvider:
    """Adapter around a LangChain chat model using structured outputs + raw token metadata."""

    def __init__(
        self,
        *,
        provider_name: str,
        model_name: str,
        chat_model: BaseChatModel,
    ) -> None:
        self._provider_name = provider_name
        self._model_name = model_name
        self._chat_model = chat_model

    @property
    def provider_name(self) -> str:
        return self._provider_name

    @property
    def model_name(self) -> str:
        return self._model_name

    async def ainvoke_structured(
        self,
        schema: type[TModel],
        messages: Sequence[BaseMessage],
    ) -> tuple[TModel, int, int, int]:
        structured_runnable = self._chat_model.with_structured_output(schema, include_raw=True)
        result = await structured_runnable.ainvoke(list(messages))

        if isinstance(result, dict) and "parsed" in result:
            parsing_error = result.get("parsing_error")
            parsed = result.get("parsed")
            raw_message = result.get("raw")
            if parsing_error is not None:
                raise ValueError(
                    f"Falha ao validar structured output ({schema.__name__}): {parsing_error}"
                ) from parsing_error
            if parsed is None:
                raise ValueError(
                    f"Provedor '{self._provider_name}' retornou parsed=None para {schema.__name__}."
                )
            validated = parsed if isinstance(parsed, schema) else schema.model_validate(parsed)
            in_tok, out_tok, total_tok = _extract_token_usage(raw_message)
            return validated, in_tok, out_tok, total_tok

        validated = result if isinstance(result, schema) else schema.model_validate(result)
        return validated, 0, 0, 0


class ResilientLLMRouter:
    """Routes structured LLM calls across free-tier providers with 429/503 retry and fallback."""

    def __init__(
        self,
        providers: Sequence[StructuredProvider],
        *,
        max_retry_rounds: int = DEFAULT_MAX_RETRY_ROUNDS,
        backoff_schedule: Sequence[float] = DEFAULT_RETRY_BACKOFF_SECONDS,
        max_retry_wait_seconds: float = DEFAULT_MAX_RETRY_WAIT_SECONDS,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        jitter_fn: Callable[[], float] | None = None,
    ) -> None:
        if not providers:
            raise LLMConfigurationError("Ao menos um provedor LLM deve ser fornecido.")
        if max_retry_rounds < 0:
            raise ValueError("max_retry_rounds deve ser >= 0.")
        self._providers = list(providers)
        self._max_retry_rounds = max_retry_rounds
        self._backoff_schedule = tuple(float(v) for v in backoff_schedule)
        self._max_retry_wait_seconds = max(0.0, float(max_retry_wait_seconds))
        self._sleep_fn = sleep_fn
        self._jitter_fn = jitter_fn or _default_jitter

    @property
    def providers(self) -> tuple[StructuredProvider, ...]:
        return tuple(self._providers)

    async def invoke_structured(
        self,
        schema: type[TModel],
        messages: Sequence[BaseMessage],
        *,
        agent_name: str,
    ) -> StructuredInvocationResult[TModel]:
        all_failures: list[tuple[str, Exception]] = []
        total_rounds = 1 + self._max_retry_rounds

        for round_idx in range(total_rounds):
            round_failures: list[tuple[str, Exception]] = []
            round_has_retryable = False

            for idx, provider in enumerate(self._providers):
                try:
                    parsed, in_tok, out_tok, total_tok = await provider.ainvoke_structured(
                        schema,
                        messages,
                    )
                    metadata = LLMCallMetadata(
                        agent=agent_name,
                        provider=provider.provider_name,
                        model=provider.model_name,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        total_tokens=total_tok or (in_tok + out_tok),
                        fallback_used=idx > 0,
                    )
                    return StructuredInvocationResult(parsed=parsed, metadata=metadata)
                except Exception as exc:
                    all_failures.append((provider.provider_name, exc))
                    round_failures.append((provider.provider_name, exc))
                    eligible = is_fallback_eligible_error(exc)
                    if eligible:
                        round_has_retryable = True

                    has_next = idx + 1 < len(self._providers)
                    if has_next and eligible:
                        next_provider = self._providers[idx + 1]
                        logger.warning(
                            "LLM provider '%s' (%s) falhou com erro elegível a fallback (%s); "
                            "alternando para '%s' (%s).",
                            provider.provider_name,
                            provider.model_name,
                            type(exc).__name__,
                            next_provider.provider_name,
                            next_provider.model_name,
                        )
                        continue
                    if not eligible:
                        if not has_next:
                            raise LLMExhaustedError(all_failures) from exc
                        raise

            if round_has_retryable and round_idx + 1 < total_rounds:
                delay = _compute_retry_delay(
                    round_idx,
                    round_failures,
                    backoff_schedule=self._backoff_schedule,
                    max_retry_wait_seconds=self._max_retry_wait_seconds,
                    jitter_fn=self._jitter_fn,
                )
                logger.warning(
                    "Todos os provedores LLM falharam com erro transitório na rodada %d/%d; "
                    "aguardando %.2fs antes de tentar novamente.",
                    round_idx + 1,
                    total_rounds,
                    delay,
                )
                await self._sleep_fn(delay)
                continue

            last_exc = all_failures[-1][1] if all_failures else None
            raise LLMExhaustedError(all_failures) from last_exc

        raise LLMExhaustedError(all_failures)


def _clean_api_key(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned or cleaned.lower() in PLACEHOLDER_API_KEYS:
        return None
    return cleaned


def has_live_llm_credentials(*, load_env: bool = False) -> bool:
    """Return True if at least one real (non-placeholder) free-tier API key is set."""
    if load_env:
        load_dotenv(override=False)
    groq_key = _clean_api_key(os.environ.get("GROQ_API_KEY"))
    gemini_key = _clean_api_key(
        os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    )
    return bool(groq_key or gemini_key)


def _build_groq_provider(
    *,
    api_key: str,
    model_name: str,
    temperature: float,
) -> LangChainStructuredProvider:
    from langchain_groq import ChatGroq

    chat_model = ChatGroq(
        model=model_name,
        groq_api_key=api_key,
        temperature=temperature,
        max_retries=0,
    )
    return LangChainStructuredProvider(
        provider_name="groq",
        model_name=model_name,
        chat_model=chat_model,
    )


def _build_gemini_provider(
    *,
    api_key: str,
    model_name: str,
    temperature: float,
) -> LangChainStructuredProvider:
    from langchain_google_genai import ChatGoogleGenerativeAI

    kwargs: dict[str, Any] = {
        "model": model_name,
        "google_api_key": api_key,
        "max_retries": 0,
    }
    if not _uses_fixed_gemini_sampling(model_name):
        kwargs["temperature"] = temperature

    chat_model = ChatGoogleGenerativeAI(**kwargs)
    return LangChainStructuredProvider(
        provider_name="gemini",
        model_name=model_name,
        chat_model=chat_model,
    )


def create_llm_client(
    *,
    providers: Sequence[StructuredProvider] | None = None,
    primary_provider: str | None = None,
    fallback_provider: str | None = None,
    groq_model: str | None = None,
    gemini_model: str | None = None,
    temperature: float = 0.0,
    load_env: bool = True,
    max_retry_rounds: int = DEFAULT_MAX_RETRY_ROUNDS,
    backoff_schedule: Sequence[float] = DEFAULT_RETRY_BACKOFF_SECONDS,
    max_retry_wait_seconds: float = DEFAULT_MAX_RETRY_WAIT_SECONDS,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    jitter_fn: Callable[[], float] | None = None,
) -> ResilientLLMRouter:
    """Build a free-tier LLM router (Groq <-> Gemini Flash) or wrap injected providers."""
    router_kwargs: dict[str, Any] = {
        "max_retry_rounds": max_retry_rounds,
        "backoff_schedule": backoff_schedule,
        "max_retry_wait_seconds": max_retry_wait_seconds,
        "sleep_fn": sleep_fn,
        "jitter_fn": jitter_fn,
    }
    if providers is not None:
        return ResilientLLMRouter(providers, **router_kwargs)

    if load_env:
        load_dotenv(override=False)

    primary = (
        (primary_provider or os.environ.get("LLM_PRIMARY_PROVIDER", DEFAULT_PRIMARY_PROVIDER))
        .strip()
        .lower()
    )
    fallback = (
        (fallback_provider or os.environ.get("LLM_FALLBACK_PROVIDER", DEFAULT_FALLBACK_PROVIDER))
        .strip()
        .lower()
    )

    ordered_names: list[str] = []
    for name in (primary, fallback, "groq", "gemini"):
        if name in {"groq", "gemini"} and name not in ordered_names:
            ordered_names.append(name)

    resolved_groq_key = _clean_api_key(os.environ.get("GROQ_API_KEY"))
    resolved_gemini_key = _clean_api_key(
        os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    )
    resolved_groq_model = (
        groq_model or os.environ.get("GROQ_MODEL", DEFAULT_GROQ_MODEL)
    ).strip() or DEFAULT_GROQ_MODEL
    resolved_gemini_model = (
        gemini_model or os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
    ).strip() or DEFAULT_GEMINI_MODEL

    built_providers: list[StructuredProvider] = []
    for name in ordered_names:
        if name == "groq" and resolved_groq_key:
            built_providers.append(
                _build_groq_provider(
                    api_key=resolved_groq_key,
                    model_name=resolved_groq_model,
                    temperature=temperature,
                )
            )
        elif name == "gemini" and resolved_gemini_key:
            built_providers.append(
                _build_gemini_provider(
                    api_key=resolved_gemini_key,
                    model_name=resolved_gemini_model,
                    temperature=temperature,
                )
            )

    if not built_providers:
        raise LLMConfigurationError(
            "Nenhum provedor LLM gratuito configurado. Defina GROQ_API_KEY e/ou GEMINI_API_KEY "
            "no ambiente ou no arquivo .env."
        )

    return ResilientLLMRouter(built_providers, **router_kwargs)
