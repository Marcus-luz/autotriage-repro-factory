"""CLI entrypoint for running the AutoTriage & Repro Factory workflow."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from dotenv import load_dotenv

from orchestrator.graph import run_factory
from orchestrator.state import FactoryState


def _generate_report_id() -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"REP-{timestamp}-{uuid4().hex[:6]}"


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="python -m orchestrator.cli",
        description="Executa o pipeline multiagente AutoTriage & Repro Factory (Fase 3).",
    )
    report_group = parser.add_mutually_exclusive_group(required=True)
    report_group.add_argument(
        "--report",
        type=str,
        help="Texto do relato bruto de bug a ser triado e reproduzido.",
    )
    report_group.add_argument(
        "--report-file",
        type=Path,
        help="Caminho de um arquivo de texto contendo o relato bruto de bug.",
    )
    parser.add_argument(
        "--report-id",
        type=str,
        default=None,
        help="Identificador único do ticket (gerado automaticamente se omitido).",
    )
    parser.add_argument(
        "--target-url",
        type=str,
        default=None,
        help="URL base da target-app (padrão: TARGET_APP_URL ou http://127.0.0.1:3000).",
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=None,
        help="Hard Limit máximo de tentativas de reprodução (padrão: MAX_REPRO_ATTEMPTS ou 4).",
    )
    parser.add_argument(
        "--max-nav-steps",
        type=int,
        default=None,
        help="Teto máximo de passos de navegação no Playwright MCP por tentativa (padrão: 8).",
    )
    parser.add_argument(
        "--sandbox-timeout",
        type=int,
        default=None,
        help="Timeout máximo (segundos) da execução do teste no sandbox (padrão: 45).",
    )
    parser.add_argument(
        "--checkpoint-db",
        type=Path,
        default=None,
        help="Caminho do banco SQLite para checkpoints do LangGraph (AsyncSqliteSaver).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Imprime o resultado final em formato JSON estruturado.",
    )
    return parser


def _serialize_state_summary(state: FactoryState) -> dict[str, Any]:
    triage = state.get("triage")
    verdict = state.get("qa_verdict")
    return {
        "report_id": state["report_id"],
        "final_status": state["final_status"],
        "target_url": state["target_url"],
        "attempt_count": state["attempt_count"],
        "max_attempts": state["max_attempts"],
        "triage": triage.model_dump() if triage is not None else None,
        "qa_verdict": verdict.model_dump() if verdict is not None else None,
        "generated_spec_path": state.get("generated_spec_path"),
        "test_exit_code": state.get("test_exit_code"),
        "trace_path": state.get("trace_path"),
        "video_path": state.get("video_path"),
        "screenshot_path": state.get("screenshot_path"),
        "published_report_json": state.get("published_report_json"),
        "published_report_md": state.get("published_report_md"),
        "token_usage": {
            "input_tokens": state.get("input_tokens", 0),
            "output_tokens": state.get("output_tokens", 0),
            "total_tokens": state.get("total_tokens", 0),
            "llm_calls": len(state.get("llm_calls", [])),
        },
    }


def _format_human_summary(summary: dict[str, Any]) -> str:
    tokens = summary["token_usage"]
    lines = [
        "=== AutoTriage & Repro Factory ===",
        f"Report ID:       {summary['report_id']}",
        f"Final Status:    {summary['final_status']}",
        f"Attempts:        {summary['attempt_count']}/{summary['max_attempts']}",
        f"Target URL:      {summary['target_url']}",
    ]
    triage = summary.get("triage")
    if isinstance(triage, dict):
        lines.append(
            f"Triage:          duplicate={triage['is_duplicate']} "
            f"(of={triage.get('duplicate_of_id')}), severity={triage['severity']}, "
            f"route={triage['target_route']}"
        )
    verdict = summary.get("qa_verdict")
    if isinstance(verdict, dict):
        lines.append(f"QA Verdict:      {verdict['decision']} — {verdict['reason']}")
    if summary.get("generated_spec_path"):
        lines.append(
            f"Spec Path:       {summary['generated_spec_path']} "
            f"(exit_code={summary.get('test_exit_code')})"
        )
    if summary.get("trace_path"):
        lines.append(f"Trace Path:      {summary['trace_path']}")
    if summary.get("published_report_md"):
        lines.append(f"Report (MD):     {summary['published_report_md']}")
    if summary.get("published_report_json"):
        lines.append(f"Report (JSON):   {summary['published_report_json']}")
    lines.append(
        f"Tokens:          total={tokens['total_tokens']} "
        f"(in={tokens['input_tokens']}, out={tokens['output_tokens']}, calls={tokens['llm_calls']})"
    )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning process exit code."""
    load_dotenv(override=False)
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.report_file is not None:
        raw_report = args.report_file.read_text(encoding="utf-8").strip()
    else:
        raw_report = str(args.report).strip()

    if not raw_report:
        print("Erro: o relato de bug não pode ser vazio.", file=sys.stderr)
        return 2

    report_id = args.report_id or _generate_report_id()

    try:
        final_state = asyncio.run(
            run_factory(
                report_id=report_id,
                raw_report=raw_report,
                target_url=args.target_url,
                max_attempts=args.max_attempts,
                checkpoint_db=args.checkpoint_db,
                max_nav_steps=args.max_nav_steps,
                sandbox_timeout_seconds=args.sandbox_timeout,
            )
        )
    except Exception as exc:
        print(f"Erro ao executar a fábrica: {exc}", file=sys.stderr)
        return 1

    summary = _serialize_state_summary(final_state)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(_format_human_summary(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
