"""Deterministic FastMCP server (stdio) for AutoTriage & Repro Factory (Phase 2)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastmcp import FastMCP
from pydantic import BaseModel, Field

REPO_ROOT = Path(__file__).resolve().parent.parent
RESET_SEED_SCRIPT = REPO_ROOT / "target-app" / "backend" / "reset_seed.py"
DEFAULT_BACKLOG_REL = "data/mock_backlog.json"
DEFAULT_SCRATCH_REL = "e2e/.scratch"
DEFAULT_REPORTS_REL = "data/reports"
DEFAULT_TARGET_APP_URL = "http://127.0.0.1:3000"
DEFAULT_SANDBOX_TIMEOUT_SECONDS = 45
MAX_SANDBOX_TIMEOUT_SECONDS = 120
DUPLICATE_SCORE_THRESHOLD = 0.45

SCRATCH_FILENAME_RE = re.compile(r"^test_[A-Za-z0-9_]+\.py$")
TOKEN_RE = re.compile(r"/[a-z0-9_-]+|[a-z0-9]+")

STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "ao",
        "aos",
        "as",
        "app",
        "bug",
        "com",
        "como",
        "da",
        "das",
        "de",
        "diz",
        "do",
        "dos",
        "e",
        "em",
        "erro",
        "esta",
        "fica",
        "ficou",
        "foi",
        "for",
        "in",
        "is",
        "mais",
        "na",
        "nao",
        "nas",
        "no",
        "nos",
        "o",
        "of",
        "on",
        "onde",
        "os",
        "ou",
        "pagina",
        "para",
        "pelo",
        "pela",
        "pode",
        "por",
        "quando",
        "que",
        "se",
        "sem",
        "ser",
        "sistema",
        "site",
        "tela",
        "the",
        "to",
        "um",
        "uma",
        "usuario",
        "vez",
        "vezes",
        "with",
    }
)

SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"cupom", "cupons", "coupon", "coupons", "desconto"}),
    frozenset({"preco", "precos", "valor", "valores", "price"}),
    frozenset({"ordenacao", "ordenar", "filtro", "sort"}),
    frozenset({"produtos", "produto", "catalogo", "vitrine", "catalog", "products"}),
    frozenset({"carrinho", "cart"}),
    frozenset({"recarregar", "atualizar", "atualiza", "f5", "reload"}),
)

mcp = FastMCP("autotriage-tools")


class IssueMatch(BaseModel):
    """Candidate existing issue returned by search_existing_issues."""

    id: str
    title: str
    description: str
    status: str
    severity: str
    target_route: str
    component: str
    labels: list[str]
    score: float = Field(ge=0.0, le=1.0)
    matched_terms: list[str]
    match_reason: str


class IssueSearchResult(BaseModel):
    """Structured search result for duplicate detection against the mock backlog."""

    query: str
    backlog_path: str
    total_issues_searched: int
    matches: list[IssueMatch]
    potential_duplicate: bool
    top_match_id: str | None = None


class WriteScratchTestResult(BaseModel):
    """Structured confirmation returned after writing a scratch test file."""

    filename: str
    relative_path: str
    absolute_path: str
    bytes_written: int


class SandboxRunResult(BaseModel):
    """Structured output of running a single pytest-playwright scratch test in sandbox."""

    run_id: str
    test_filename: str
    target_url: str
    exit_code: int
    timed_out: bool
    duration_seconds: float
    stdout: str
    stderr: str
    artifacts_dir: str
    trace_path: str | None = None
    video_path: str | None = None
    screenshot_path: str | None = None


class PublishReportResult(BaseModel):
    """Structured output returned after persisting JSON + Markdown triage reports."""

    report_id: str
    sanitized_report_id: str
    status: str
    json_path: str
    markdown_path: str
    updated: bool


def _resolve_configured_path(env_var: str, default_rel: str) -> Path:
    raw = os.environ.get(env_var, "").strip()
    if not raw:
        return (REPO_ROOT / default_rel).resolve()
    candidate = Path(raw)
    if candidate.is_absolute():
        return candidate.resolve()
    return (REPO_ROOT / candidate).resolve()


def _get_backlog_path() -> Path:
    return _resolve_configured_path("MOCK_BACKLOG_PATH", DEFAULT_BACKLOG_REL)


def _get_scratch_dir() -> Path:
    return _resolve_configured_path("E2E_SCRATCH_DIR", DEFAULT_SCRATCH_REL)


def _get_reports_dir() -> Path:
    return _resolve_configured_path("TRIAGE_REPORTS_DIR", DEFAULT_REPORTS_REL)


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _tokenize(text: str) -> list[str]:
    normalized = _strip_accents(text.lower())
    raw_tokens = TOKEN_RE.findall(normalized)
    tokens: list[str] = []
    seen: set[str] = set()
    for token in raw_tokens:
        cleaned = token.strip()
        if len(cleaned) < 2 or cleaned in STOPWORDS:
            continue
        if cleaned not in seen:
            seen.add(cleaned)
            tokens.append(cleaned)
        if cleaned.startswith("/") and len(cleaned) > 2:
            bare = cleaned.lstrip("/")
            if bare not in STOPWORDS and bare not in seen:
                seen.add(bare)
                tokens.append(bare)
    return tokens


def _tokens_match(query_token: str, candidate_tokens: set[str]) -> bool:
    if query_token in candidate_tokens:
        return True
    for group in SYNONYM_GROUPS:
        if query_token in group and (group & candidate_tokens):
            return True
    if len(query_token) >= 5:
        prefix = query_token[:5]
        for candidate in candidate_tokens:
            if len(candidate) >= 5 and candidate.startswith(prefix):
                return True
    return False


def _is_high_signal_token(token: str) -> bool:
    has_alpha = any(ch.isalpha() for ch in token)
    has_digit = any(ch.isdigit() for ch in token)
    return (has_alpha and has_digit) or token.startswith("/")


def _score_issue(query: str, query_tokens: list[str], issue: dict[str, Any]) -> IssueMatch | None:
    issue_id = str(issue["id"])
    title = str(issue["title"])
    description = str(issue["description"])
    status = str(issue["status"])
    severity = str(issue["severity"])
    target_route = str(issue["target_route"])
    component = str(issue["component"])
    labels = [str(label) for label in issue.get("labels", [])]

    if query.strip().lower() == issue_id.lower():
        return IssueMatch(
            id=issue_id,
            title=title,
            description=description,
            status=status,
            severity=severity,
            target_route=target_route,
            component=component,
            labels=labels,
            score=1.0,
            matched_terms=[issue_id],
            match_reason=f"Correspondência exata pelo identificador {issue_id}.",
        )

    if not query_tokens:
        return None

    title_tokens = set(_tokenize(title))
    meta_tokens = set(_tokenize(" ".join([component, target_route, *labels])))
    desc_tokens = set(_tokenize(description))

    matched_terms: list[str] = []
    matched_fields: set[str] = set()
    token_score_sum = 0.0
    title_hits = 0
    high_signal_hits = 0

    for token in query_tokens:
        in_title = _tokens_match(token, title_tokens)
        in_meta = _tokens_match(token, meta_tokens)
        in_desc = _tokens_match(token, desc_tokens)

        if not (in_title or in_meta or in_desc):
            continue

        matched_terms.append(token)
        fields_hit = 0
        best_weight = 0.0
        if in_title:
            matched_fields.add("título")
            title_hits += 1
            fields_hit += 1
            best_weight = max(best_weight, 1.0)
        if in_meta:
            matched_fields.add("rota/labels")
            fields_hit += 1
            best_weight = max(best_weight, 0.85)
        if in_desc:
            matched_fields.add("descrição")
            fields_hit += 1
            best_weight = max(best_weight, 0.65)

        if fields_hit >= 2:
            best_weight = min(1.0, best_weight + 0.1)
        if _is_high_signal_token(token):
            high_signal_hits += 1
        token_score_sum += best_weight

    if not matched_terms:
        return None

    base_score = token_score_sum / len(query_tokens)
    boost = 0.0
    if high_signal_hits > 0:
        boost += 0.15
    if title_hits >= 3:
        boost += 0.15
    elif title_hits == 2:
        boost += 0.08

    final_score = round(min(1.0, base_score + boost), 3)
    fields_summary = ", ".join(sorted(matched_fields))
    terms_summary = ", ".join(matched_terms)
    match_reason = f"Correspondência em {fields_summary} para os termos: {terms_summary}."

    return IssueMatch(
        id=issue_id,
        title=title,
        description=description,
        status=status,
        severity=severity,
        target_route=target_route,
        component=component,
        labels=labels,
        score=final_score,
        matched_terms=matched_terms,
        match_reason=match_reason,
    )


def _validate_scratch_filename(filename: str) -> str:
    if not isinstance(filename, str) or not filename:
        raise ValueError("Nome de arquivo obrigatório no formato test_*.py.")
    if filename != filename.strip():
        raise ValueError("Nome de arquivo não pode conter espaços nas extremidades.")
    if (
        "/" in filename
        or "\\" in filename
        or ".." in filename
        or ":" in filename
        or "\x00" in filename
        or Path(filename).name != filename
    ):
        raise ValueError(f"Path traversal ou caminho fora de e2e/.scratch/ bloqueado: {filename!r}")
    if not SCRATCH_FILENAME_RE.fullmatch(filename):
        raise ValueError(
            "Nome de arquivo inválido. Use estritamente o padrão 'test_<nome>.py' "
            f"(apenas letras ASCII, dígitos e '_'): {filename!r}"
        )
    return filename


def _resolve_scratch_file(filename: str, *, create_dir: bool) -> tuple[Path, Path]:
    safe_name = _validate_scratch_filename(filename)
    scratch_dir = _get_scratch_dir()
    if create_dir:
        scratch_dir.mkdir(parents=True, exist_ok=True)
    if scratch_dir.is_symlink():
        raise ValueError("Diretório e2e/.scratch/ não pode ser um symlink.")

    resolved_dir = scratch_dir.resolve()
    candidate = resolved_dir / safe_name
    if candidate.is_symlink():
        raise ValueError(f"Symlinks não são permitidos em e2e/.scratch/: {safe_name!r}")

    resolved_candidate = candidate.resolve()
    if resolved_candidate.parent != resolved_dir or not resolved_candidate.is_relative_to(
        resolved_dir
    ):
        raise ValueError(f"Escrita/execução fora de e2e/.scratch/ bloqueada: {filename!r}")
    return resolved_dir, resolved_candidate


def _format_relative_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _decode_subprocess_output(data: str | bytes | None) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data


def _find_first_artifact(
    artifacts_dir: Path,
    pattern: str,
    preferred_name: str | None,
) -> str | None:
    if not artifacts_dir.exists():
        return None
    candidates = sorted(path for path in artifacts_dir.rglob(pattern) if path.is_file())
    if not candidates:
        return None
    if preferred_name is not None:
        for candidate in candidates:
            if candidate.name == preferred_name:
                return str(candidate.resolve())
    return str(candidates[0].resolve())


def _sanitize_report_id(report_id: str) -> str:
    if not isinstance(report_id, str) or not report_id.strip():
        raise ValueError("report_id não pode ser vazio.")
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", report_id.strip())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-_")
    if not cleaned:
        raise ValueError(f"report_id inválido após sanitização: {report_id!r}")
    return cleaned[:100]


def _atomic_write_text(path: Path, content: str) -> None:
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(content)
            tmp_path = Path(handle.name)
        os.replace(tmp_path, path)
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _render_report_markdown(payload: dict[str, Any]) -> str:
    artifacts: dict[str, Any] = payload.get("artifacts", {})
    lines = [
        f"# Triage Report — {payload['sanitized_report_id']}",
        "",
        f"- **Report ID:** `{payload['report_id']}`",
        f"- **Status:** `{payload['status']}`",
        f"- **Created At:** `{payload['created_at']}`",
        f"- **Updated At:** `{payload['updated_at']}`",
        "",
        "## Summary",
        "",
        str(payload["summary"]),
        "",
        "## Artifacts",
        "",
    ]
    if not artifacts:
        lines.append("_Nenhum artefato informado._")
    else:
        for key in sorted(artifacts):
            value = artifacts[key]
            formatted = (
                json.dumps(value, ensure_ascii=False)
                if isinstance(value, (dict, list))
                else str(value)
            )
            lines.append(f"- **{key}:** `{formatted}`")
    lines.append("")
    return "\n".join(lines)


@mcp.tool()
def search_existing_issues(query: str) -> IssueSearchResult:
    """Search the mock backlog in data/ for candidate duplicate issues with scores and reasons."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("A consulta 'query' não pode ser vazia.")

    backlog_path = _get_backlog_path()
    if not backlog_path.is_file():
        raise FileNotFoundError(f"Arquivo de backlog não encontrado: {backlog_path}")

    raw_data = json.loads(backlog_path.read_text(encoding="utf-8"))
    issues = raw_data.get("issues", [])
    if not isinstance(issues, list):
        raise ValueError("Formato inválido em mock_backlog.json: campo 'issues' deve ser lista.")

    query_tokens = _tokenize(query)
    matches: list[IssueMatch] = []
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        scored = _score_issue(query, query_tokens, issue)
        if scored is not None:
            matches.append(scored)

    matches.sort(key=lambda item: (-item.score, item.id))
    top_match = matches[0] if matches else None

    return IssueSearchResult(
        query=query,
        backlog_path=_format_relative_path(backlog_path),
        total_issues_searched=len(issues),
        matches=matches,
        potential_duplicate=bool(top_match and top_match.score >= DUPLICATE_SCORE_THRESHOLD),
        top_match_id=top_match.id if top_match else None,
    )


@mcp.tool()
def write_scratch_test(filename: str, content: str) -> WriteScratchTestResult:
    """Write a Python pytest-playwright test file strictly inside e2e/.scratch/."""
    if not isinstance(content, str) or not content.strip():
        raise ValueError("O conteúdo do teste não pode ser vazio.")

    _, target_path = _resolve_scratch_file(filename, create_dir=True)
    normalized_content = content.replace("\r\n", "\n")
    if not normalized_content.endswith("\n"):
        normalized_content += "\n"

    _atomic_write_text(target_path, normalized_content)
    bytes_written = target_path.stat().st_size

    return WriteScratchTestResult(
        filename=target_path.name,
        relative_path=_format_relative_path(target_path),
        absolute_path=str(target_path),
        bytes_written=bytes_written,
    )


@mcp.tool()
def run_repro_test_in_sandbox(
    test_filename: str,
    timeout_seconds: int = DEFAULT_SANDBOX_TIMEOUT_SECONDS,
    target_url: str | None = None,
) -> SandboxRunResult:
    """Reset target-app DB and run a single e2e/.scratch/test_*.py file with pytest-playwright."""
    if not isinstance(timeout_seconds, int) or not (
        1 <= timeout_seconds <= MAX_SANDBOX_TIMEOUT_SECONDS
    ):
        raise ValueError(
            f"timeout_seconds deve ser um inteiro entre 1 e {MAX_SANDBOX_TIMEOUT_SECONDS}."
        )

    scratch_dir, test_path = _resolve_scratch_file(test_filename, create_dir=False)
    if not test_path.exists() or not test_path.is_file():
        raise FileNotFoundError(
            f"Arquivo de teste não encontrado em e2e/.scratch/: {test_filename!r}"
        )
    if not RESET_SEED_SCRIPT.is_file():
        raise FileNotFoundError(f"Script reset_seed.py não encontrado: {RESET_SEED_SCRIPT}")

    run_id = f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}_{uuid4().hex[:8]}"
    artifacts_dir = (scratch_dir / "artifacts" / run_id).resolve()
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    resolved_target_url = (
        target_url.strip()
        if isinstance(target_url, str) and target_url.strip()
        else os.environ.get("TARGET_APP_URL", DEFAULT_TARGET_APP_URL)
    )

    subprocess_env = os.environ.copy()
    subprocess_env["TARGET_APP_URL"] = resolved_target_url
    if "TARGET_APP_DB_PATH" in os.environ:
        subprocess_env["TARGET_APP_DB_PATH"] = os.environ["TARGET_APP_DB_PATH"]

    # Step 1: Deterministic reset of the target-app SQLite state before executing the repro test.
    subprocess.run(
        [sys.executable, str(RESET_SEED_SCRIPT)],
        cwd=str(REPO_ROOT),
        env=subprocess_env,
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )

    # Step 2: Execute strictly the requested scratch test with artifact retention on failure.
    pytest_cmd = [
        sys.executable,
        "-m",
        "pytest",
        str(test_path),
        "-o",
        "addopts=",
        "-v",
        "--tb=short",
        "--browser=chromium",
        "--tracing=retain-on-failure",
        "--video=retain-on-failure",
        "--screenshot=only-on-failure",
        f"--output={artifacts_dir}",
    ]

    started_at = time.monotonic()
    timed_out = False
    try:
        completed = subprocess.run(
            pytest_cmd,
            cwd=str(REPO_ROOT),
            env=subprocess_env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        exit_code = int(completed.returncode)
        stdout = _decode_subprocess_output(completed.stdout)
        stderr = _decode_subprocess_output(completed.stderr)
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = -1
        stdout = _decode_subprocess_output(exc.stdout)
        stderr = _decode_subprocess_output(exc.stderr)
        timeout_note = f"\n[sandbox] Execução excedeu timeout rígido de {timeout_seconds}s."
        stderr = f"{stderr}{timeout_note}".strip()

    duration_seconds = round(time.monotonic() - started_at, 3)

    return SandboxRunResult(
        run_id=run_id,
        test_filename=test_path.name,
        target_url=resolved_target_url,
        exit_code=exit_code,
        timed_out=timed_out,
        duration_seconds=duration_seconds,
        stdout=stdout,
        stderr=stderr,
        artifacts_dir=str(artifacts_dir),
        trace_path=_find_first_artifact(artifacts_dir, "*.zip", preferred_name="trace.zip"),
        video_path=_find_first_artifact(artifacts_dir, "*.webm", preferred_name=None),
        screenshot_path=_find_first_artifact(artifacts_dir, "*.png", preferred_name=None),
    )


@mcp.tool()
def publish_triage_report(
    report_id: str,
    status: str,
    summary: str,
    artifacts: dict[str, Any],
) -> PublishReportResult:
    """Persist structured JSON and Markdown triage reports idempotently inside data/reports/."""
    if not isinstance(status, str) or not status.strip():
        raise ValueError("O campo 'status' não pode ser vazio.")
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("O campo 'summary' não pode ser vazio.")
    if not isinstance(artifacts, dict):
        raise ValueError("O campo 'artifacts' deve ser um dicionário.")

    sanitized_id = _sanitize_report_id(report_id)
    reports_dir = _get_reports_dir()
    reports_dir.mkdir(parents=True, exist_ok=True)
    if reports_dir.is_symlink():
        raise ValueError("Diretório data/reports/ não pode ser um symlink.")

    resolved_dir = reports_dir.resolve()
    json_path = resolved_dir / f"{sanitized_id}.json"
    markdown_path = resolved_dir / f"{sanitized_id}.md"

    for candidate in (json_path, markdown_path):
        if candidate.is_symlink():
            raise ValueError(f"Symlinks não são permitidos em data/reports/: {candidate.name!r}")
        resolved = candidate.resolve()
        if resolved.parent != resolved_dir or not resolved.is_relative_to(resolved_dir):
            raise ValueError(f"Escrita fora de data/reports/ bloqueada: {report_id!r}")

    normalized_status = status.strip()
    normalized_summary = summary.strip()
    now_iso = datetime.now(UTC).isoformat()

    existing_payload: dict[str, Any] | None = None
    if json_path.is_file():
        try:
            loaded = json.loads(json_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing_payload = loaded
        except json.JSONDecodeError:
            existing_payload = None

    same_content = (
        existing_payload is not None
        and existing_payload.get("report_id") == report_id
        and existing_payload.get("sanitized_report_id") == sanitized_id
        and existing_payload.get("status") == normalized_status
        and existing_payload.get("summary") == normalized_summary
        and existing_payload.get("artifacts") == artifacts
    )

    if same_content and existing_payload is not None:
        payload = existing_payload
        updated = False
    else:
        created_at = (
            str(existing_payload["created_at"])
            if existing_payload and isinstance(existing_payload.get("created_at"), str)
            else now_iso
        )
        payload = {
            "report_id": report_id,
            "sanitized_report_id": sanitized_id,
            "status": normalized_status,
            "summary": normalized_summary,
            "artifacts": artifacts,
            "created_at": created_at,
            "updated_at": now_iso,
        }
        updated = True

    json_text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    markdown_text = _render_report_markdown(payload)

    if updated or not json_path.is_file():
        _atomic_write_text(json_path, json_text)
    if updated or not markdown_path.is_file():
        _atomic_write_text(markdown_path, markdown_text)

    return PublishReportResult(
        report_id=report_id,
        sanitized_report_id=sanitized_id,
        status=normalized_status,
        json_path=str(json_path),
        markdown_path=str(markdown_path),
        updated=updated,
    )


if __name__ == "__main__":
    mcp.run(transport="stdio", show_banner=False)
