"""Hardened artifact discovery and path-traversal-proof resolution per report_id."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

from api.schemas import ArtifactInfo, ArtifactKind
from orchestrator.mcp_client import REPO_ROOT

DEFAULT_REPORTS_REL = "data/reports"
DEFAULT_SCRATCH_REL = "e2e/.scratch"
SAFE_ARTIFACT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,180}$")

MEDIA_TYPES_BY_KIND: dict[ArtifactKind, str] = {
    "report_md": "text/markdown; charset=utf-8",
    "report_json": "application/json",
    "test_spec": "text/x-python; charset=utf-8",
    "screenshot": "image/png",
    "trace": "application/zip",
    "video": "video/webm",
}


class ArtifactAccessDeniedError(PermissionError):
    """Raised on path traversal, dotfile, symlink, outside-root, or cross-report access."""


class ArtifactNotFoundError(FileNotFoundError):
    """Raised when a clean artifact name does not exist for the target report."""


def resolve_reports_dir(explicit: Path | None = None) -> Path:
    """Resolve the configured triage reports root directory (data/reports/)."""
    if explicit is not None:
        return explicit
    raw = os.environ.get("TRIAGE_REPORTS_DIR", "").strip()
    if not raw:
        return REPO_ROOT / DEFAULT_REPORTS_REL
    candidate = Path(raw)
    return candidate if candidate.is_absolute() else (REPO_ROOT / candidate)


def resolve_scratch_dir(explicit: Path | None = None) -> Path:
    """Resolve the configured disposable scratch sandbox directory (e2e/.scratch/)."""
    if explicit is not None:
        return explicit
    raw = os.environ.get("E2E_SCRATCH_DIR", "").strip()
    if not raw:
        return REPO_ROOT / DEFAULT_SCRATCH_REL
    candidate = Path(raw)
    return candidate if candidate.is_absolute() else (REPO_ROOT / candidate)


def validate_artifact_name(artifact_name: str) -> str:
    """Validate an artifact filename strictly, rejecting traversal, dotfiles, and paths."""
    if not isinstance(artifact_name, str) or not artifact_name:
        raise ArtifactAccessDeniedError("Nome de artefato inválido.")

    decoded_once = unquote(artifact_name)
    decoded_twice = unquote(decoded_once)

    for candidate in (artifact_name, decoded_once, decoded_twice):
        if not candidate or candidate != candidate.strip():
            raise ArtifactAccessDeniedError("Nome de artefato inválido.")
        if (
            "\x00" in candidate
            or "/" in candidate
            or "\\" in candidate
            or ":" in candidate
            or ".." in candidate
            or candidate.startswith(".")
        ):
            raise ArtifactAccessDeniedError("Acesso bloqueado: tentativa de path traversal.")
        candidate_path = Path(candidate)
        if candidate_path.is_absolute() or candidate_path.name != candidate:
            raise ArtifactAccessDeniedError("Acesso bloqueado: caminho fora do escopo permitido.")

    if not SAFE_ARTIFACT_NAME_RE.fullmatch(decoded_once):
        raise ArtifactAccessDeniedError("Nome de artefato fora do padrão seguro permitido.")

    return decoded_once


def _verify_inside_allowed_root(candidate: Path, allowed_root: Path) -> Path:
    """Ensure candidate resides strictly inside allowed_root with zero symlinks in the chain."""
    if allowed_root.is_symlink():
        raise ArtifactAccessDeniedError("Diretório raiz de artefatos não pode ser symlink.")
    if candidate.is_symlink():
        raise ArtifactAccessDeniedError("Symlinks não são permitidos na leitura de artefatos.")

    resolved_root = allowed_root.resolve()

    # Inspect intermediate un-resolved path segments whenever candidate is lexically under root.
    raw_abs = candidate if candidate.is_absolute() else (REPO_ROOT / candidate)
    raw_root_abs = allowed_root if allowed_root.is_absolute() else (REPO_ROOT / allowed_root)
    try:
        rel_parts = raw_abs.relative_to(raw_root_abs).parts
        cursor = raw_root_abs
        for part in rel_parts:
            cursor = cursor / part
            if cursor.is_symlink():
                raise ArtifactAccessDeniedError("Symlink intermediário bloqueado.")
    except ValueError:
        pass

    resolved_candidate = candidate.resolve()
    if resolved_candidate == resolved_root or not resolved_candidate.is_relative_to(resolved_root):
        raise ArtifactAccessDeniedError("Artefato fora dos diretórios autorizados.")

    # Also verify resolved intermediate segments under resolved_root are free of symlinks.
    rel_resolved_parts = resolved_candidate.relative_to(resolved_root).parts
    cursor_resolved = resolved_root
    for part in rel_resolved_parts:
        if part.startswith("."):
            raise ArtifactAccessDeniedError("Arquivos ou diretórios ocultos são bloqueados.")
        cursor_resolved = cursor_resolved / part
        if cursor_resolved.is_symlink():
            raise ArtifactAccessDeniedError("Symlink detectado no caminho resolvido.")

    return resolved_candidate


def verify_artifact_file_on_disk(
    file_path: Path,
    *,
    reports_dir: Path | None = None,
    scratch_dir: Path | None = None,
) -> Path:
    """Verify file_path is a real regular file strictly inside reports_dir or scratch_dir."""
    allowed_roots = (
        resolve_reports_dir(reports_dir),
        resolve_scratch_dir(scratch_dir),
    )
    last_denial: ArtifactAccessDeniedError | None = None

    for root in allowed_roots:
        try:
            verified = _verify_inside_allowed_root(file_path, root)
        except ArtifactAccessDeniedError as exc:
            last_denial = exc
            continue
        return verified

    raise last_denial or ArtifactAccessDeniedError("Artefato fora de data/reports/ e e2e/.scratch/")


def _infer_media_type(file_path: Path, fallback: str = "application/octet-stream") -> str:
    suffix = file_path.suffix.lower()
    return {
        ".md": "text/markdown; charset=utf-8",
        ".json": "application/json",
        ".py": "text/x-python; charset=utf-8",
        ".png": "image/png",
        ".zip": "application/zip",
        ".webm": "video/webm",
    }.get(suffix, fallback)


def collect_state_artifacts(
    report_id: str,
    state: Mapping[str, Any],
    *,
    reports_dir: Path | None = None,
    scratch_dir: Path | None = None,
) -> tuple[list[ArtifactInfo], dict[str, str]]:
    """Build the verified ArtifactInfo list and internal name->path map for a single report_id."""
    spec_path_val = state.get("generated_spec_path")
    if not spec_path_val:
        test_artifact = state.get("test_artifact")
        if hasattr(test_artifact, "spec_path"):
            spec_path_val = test_artifact.spec_path
        elif isinstance(test_artifact, Mapping):
            spec_path_val = test_artifact.get("spec_path")

    candidates: list[tuple[ArtifactKind, Any]] = [
        ("report_md", state.get("published_report_md")),
        ("report_json", state.get("published_report_json")),
        ("test_spec", spec_path_val),
        ("screenshot", state.get("screenshot_path")),
        ("trace", state.get("trace_path")),
        ("video", state.get("video_path")),
    ]

    artifacts: list[ArtifactInfo] = []
    artifact_map: dict[str, str] = {}
    encoded_report_id = quote(report_id, safe="")

    for kind, raw_path in candidates:
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        candidate = Path(raw_path.strip())
        if not candidate.is_absolute():
            candidate = REPO_ROOT / candidate
        try:
            verified = verify_artifact_file_on_disk(
                candidate,
                reports_dir=reports_dir,
                scratch_dir=scratch_dir,
            )
        except ArtifactAccessDeniedError:
            continue

        if not verified.is_file():
            continue

        base_name = verified.name
        try:
            safe_name = validate_artifact_name(base_name)
        except ArtifactAccessDeniedError:
            continue

        if safe_name in artifact_map and artifact_map[safe_name] != str(verified):
            safe_name = validate_artifact_name(f"{kind}_{safe_name}")

        size_bytes = int(verified.stat(follow_symlinks=False).st_size)
        media_type = MEDIA_TYPES_BY_KIND.get(kind, _infer_media_type(verified))
        artifact_map[safe_name] = str(verified)
        artifacts.append(
            ArtifactInfo(
                name=safe_name,
                kind=kind,
                media_type=media_type,
                size_bytes=size_bytes,
                url=f"/api/v1/reports/{encoded_report_id}/artifacts/{quote(safe_name, safe='')}",
            )
        )

    return artifacts, artifact_map


def _exists_in_other_report_dirs(
    safe_name: str,
    *,
    reports_dir: Path | None = None,
    scratch_dir: Path | None = None,
) -> bool:
    """Detect whether an unowned artifact filename exists on disk for another report/run."""
    r_dir = resolve_reports_dir(reports_dir)
    s_dir = resolve_scratch_dir(scratch_dir)

    if r_dir.is_dir() and (r_dir / safe_name).exists():
        return True
    if s_dir.is_dir():
        if (s_dir / safe_name).exists():
            return True
        artifacts_subdir = s_dir / "artifacts"
        if artifacts_subdir.is_dir():
            for match in artifacts_subdir.rglob(safe_name):
                if match.exists():
                    return True
    return False


def resolve_report_artifact_path(
    *,
    report_id: str,
    artifact_name: str,
    artifact_map: Mapping[str, str],
    reports_dir: Path | None = None,
    scratch_dir: Path | None = None,
) -> tuple[Path, str]:
    """Resolve and verify an artifact path owned strictly by report_id.

    Raises:
        ArtifactAccessDeniedError: On path traversal, dotfiles, symlinks, outside-sandbox paths,
            or attempts to read an existing artifact belonging to a different report_id.
        ArtifactNotFoundError: When a clean filename does not exist.
    """
    if not report_id or not report_id.strip():
        raise ArtifactAccessDeniedError("report_id inválido.")

    safe_name = validate_artifact_name(artifact_name)
    stored_raw = artifact_map.get(safe_name)
    if not stored_raw:
        if _exists_in_other_report_dirs(
            safe_name,
            reports_dir=reports_dir,
            scratch_dir=scratch_dir,
        ):
            raise ArtifactAccessDeniedError(
                f"Artefato {safe_name!r} não pertence ao relatório {report_id!r}."
            )
        raise ArtifactNotFoundError(
            f"Artefato {safe_name!r} não encontrado para o relatório {report_id!r}."
        )

    verified_path = verify_artifact_file_on_disk(
        Path(stored_raw),
        reports_dir=reports_dir,
        scratch_dir=scratch_dir,
    )
    if not verified_path.is_file():
        raise ArtifactNotFoundError(f"Arquivo de artefato ausente no disco: {safe_name!r}")

    return verified_path, _infer_media_type(verified_path)
