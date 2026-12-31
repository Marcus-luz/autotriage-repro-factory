"""Pytest-Playwright configuration for disposable scratch tests in e2e/.scratch/."""

from __future__ import annotations

from typing import Any

import pytest

CHROMIUM_CONTAINER_STABILITY_ARGS: tuple[str, ...] = ("--disable-dev-shm-usage",)


def merge_chromium_launch_args(launch_args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Ensure --disable-dev-shm-usage is present to prevent /dev/shm crashes in containers."""
    merged = dict(launch_args or {})
    existing = list(merged.get("args") or [])
    for flag in CHROMIUM_CONTAINER_STABILITY_ARGS:
        if flag not in existing:
            existing.append(flag)
    merged["args"] = existing
    return merged


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args: dict[str, Any]) -> dict[str, Any]:
    """Inject container-safe Chromium launch flags into every sandbox repro execution."""
    return merge_chromium_launch_args(browser_type_launch_args)
