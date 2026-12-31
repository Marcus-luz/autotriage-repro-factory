"""Public API security hardening: SSRF allowlist, sliding-window IP rate limit, and CORS."""

from __future__ import annotations

import ipaddress
import math
import os
import time
from collections import deque
from collections.abc import Callable, Iterable
from urllib.parse import urlsplit

from fastapi import Request

DEFAULT_ALLOWED_TARGET_HOSTS: tuple[str, ...] = (
    "127.0.0.1",
    "localhost",
    "target-app-frontend",
    "target-app-backend",
)

DEFAULT_CORS_ORIGINS: tuple[str, ...] = (
    "http://127.0.0.1:5173",
    "http://localhost:5173",
    "http://127.0.0.1:8000",
    "http://localhost:8000",
    "http://127.0.0.1:3000",
    "http://localhost:3000",
)

DEFAULT_RATE_LIMIT_REPORTS_PER_MINUTE = 10
_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")
_MAX_RATE_LIMIT_BUCKETS = 1024


class SSRFBlockedError(ValueError):
    """Raised when a submitted target_url violates scheme, private IP, or allowlist rules."""


def _normalize_host_entry(raw_host: str) -> str:
    cleaned = raw_host.strip().lower().rstrip(".")
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1].strip()
    return cleaned


def resolve_allowed_target_hosts(
    explicit: Iterable[str] | None = None,
) -> frozenset[str]:
    """Resolve ALLOWED_TARGET_HOSTS from explicit iterable, env var, or local default."""
    if explicit is not None:
        normalized = {_normalize_host_entry(item) for item in explicit if item and item.strip()}
        return frozenset(normalized or DEFAULT_ALLOWED_TARGET_HOSTS)

    raw = os.environ.get("ALLOWED_TARGET_HOSTS", "").strip()
    if not raw:
        return frozenset(DEFAULT_ALLOWED_TARGET_HOSTS)

    parsed = {_normalize_host_entry(item) for item in raw.split(",") if item.strip()}
    return frozenset(parsed or DEFAULT_ALLOWED_TARGET_HOSTS)


def resolve_cors_origins() -> list[str]:
    """Resolve allowed CORS origins from CORS_ORIGINS, FACTORY_CORS_ORIGINS, or local defaults."""
    raw = (
        os.environ.get("CORS_ORIGINS", "").strip()
        or os.environ.get("FACTORY_CORS_ORIGINS", "").strip()
    )
    if not raw:
        return list(DEFAULT_CORS_ORIGINS)

    origins = [origin.strip().rstrip("/") for origin in raw.split(",") if origin.strip()]
    return origins or list(DEFAULT_CORS_ORIGINS)


def resolve_rate_limit_per_minute(explicit: int | None = None) -> int:
    """Resolve per-IP reports/minute limit (0 disables rate limiting)."""
    if explicit is not None:
        return max(0, int(explicit))

    raw = os.environ.get("RATE_LIMIT_REPORTS_PER_MINUTE", "").strip()
    if not raw:
        return DEFAULT_RATE_LIMIT_REPORTS_PER_MINUTE
    try:
        parsed = int(raw)
    except ValueError:
        return DEFAULT_RATE_LIMIT_REPORTS_PER_MINUTE
    return max(0, parsed)


def _is_restricted_ip(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    """Return True for private, link-local, metadata, loopback, CGNAT, or reserved IPs."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    if (
        ip_obj.is_private
        or ip_obj.is_link_local
        or ip_obj.is_loopback
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    ):
        return True
    return isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _CGNAT_NETWORK


def validate_target_url_ssrf(
    target_url: str,
    *,
    allowed_hosts: Iterable[str] | None = None,
) -> str:
    """Validate target_url against http/https scheme, private/metadata IPs, and host allowlist."""
    cleaned = target_url.strip()
    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.netloc:
        raise SSRFBlockedError(
            "target_url inválido: utilize apenas esquemas http:// ou https:// com host válido."
        )

    if parsed.username is not None or parsed.password is not None:
        raise SSRFBlockedError(
            "target_url bloqueado (SSRF): credenciais embutidas na URL não são permitidas."
        )

    raw_hostname = parsed.hostname
    host = _normalize_host_entry(raw_hostname or "")
    if not host:
        raise SSRFBlockedError("target_url inválido: host ausente na URL informada.")

    allowlist = resolve_allowed_target_hosts(allowed_hosts)

    try:
        ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address | None = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        effective_ip: ipaddress.IPv4Address | ipaddress.IPv6Address = (
            ip_obj.ipv4_mapped
            if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None
            else ip_obj
        )
        candidates = {host, str(ip_obj), str(effective_ip)}
        if not (candidates & allowlist):
            if _is_restricted_ip(effective_ip):
                raise SSRFBlockedError(
                    f"target_url bloqueado (SSRF): endereço IP privado, link-local ou de metadata "
                    f"({effective_ip}) não está autorizado."
                )
            raise SSRFBlockedError(
                f"target_url bloqueado (SSRF): host '{host}' não está em ALLOWED_TARGET_HOSTS."
            )
    elif host not in allowlist:
        raise SSRFBlockedError(
            f"target_url bloqueado (SSRF): host '{host}' não está em ALLOWED_TARGET_HOSTS."
        )

    return cleaned.rstrip("/")


def extract_client_ip(request: Request) -> str:
    """Extract client IP honoring X-Forwarded-For behind reverse proxies (Render, Cloudflare)."""
    forwarded_for = request.headers.get("x-forwarded-for", "")
    if forwarded_for:
        for candidate in forwarded_for.split(","):
            cleaned = candidate.strip()
            if cleaned:
                return cleaned

    real_ip = request.headers.get("x-real-ip", "").strip()
    if real_ip:
        return real_ip

    if request.client and request.client.host:
        return request.client.host
    return "unknown"


class SlidingWindowRateLimiter:
    """Lightweight in-memory per-IP sliding-window rate limiter with bounded bucket memory."""

    def __init__(
        self,
        *,
        max_requests: int,
        window_seconds: float = 60.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._max_requests = max(0, int(max_requests))
        self._window_seconds = max(1.0, float(window_seconds))
        self._clock: Callable[[], float] = clock or time.monotonic
        self._buckets: dict[str, deque[float]] = {}

    @property
    def max_requests(self) -> int:
        return self._max_requests

    @property
    def window_seconds(self) -> float:
        return self._window_seconds

    def _prune_stale_buckets(self, cutoff: float) -> None:
        stale_keys = [
            key
            for key, timestamps in self._buckets.items()
            if not timestamps or timestamps[-1] <= cutoff
        ]
        for key in stale_keys:
            self._buckets.pop(key, None)

    def check_and_record(self, client_key: str) -> tuple[bool, int]:
        """Check quota for client_key; returns (allowed, retry_after_seconds)."""
        if self._max_requests <= 0:
            return True, 0

        now = self._clock()
        cutoff = now - self._window_seconds

        if len(self._buckets) > _MAX_RATE_LIMIT_BUCKETS:
            self._prune_stale_buckets(cutoff)

        bucket = self._buckets.get(client_key)
        if bucket is None:
            bucket = deque()
            self._buckets[client_key] = bucket

        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

        if len(bucket) >= self._max_requests:
            retry_after = max(1, math.ceil((bucket[0] + self._window_seconds) - now))
            return False, retry_after

        bucket.append(now)
        return True, 0

    def reset(self) -> None:
        """Clear all recorded request timestamps."""
        self._buckets.clear()
