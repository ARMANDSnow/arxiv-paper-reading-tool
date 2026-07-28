#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.config import get_settings
from backend.app.services.llm import LLMClient, LLMServiceError
from backend.app.services.research_quality_evaluation import (
    EntailmentJudgment,
    JUDGE_SYSTEM_PROMPT,
    GoldCase,
    load_gold_cases,
)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run repeated real LLM judge calls, save per-call traces, and summarize failure rates."
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=ROOT / "evaluation" / "gold" / "rag_citation_entailment_v1.jsonl",
    )
    parser.add_argument("--calls", type=int, default=100)
    parser.add_argument(
        "--trace-jsonl",
        type=Path,
        default=ROOT / "evaluation" / "reports" / "real_llm_judge_audit_trace.jsonl",
    )
    parser.add_argument(
        "--summary-json",
        type=Path,
        default=ROOT / "evaluation" / "reports" / "real_llm_judge_audit_summary.json",
    )
    parser.add_argument(
        "--summary-markdown",
        type=Path,
        default=ROOT / "evaluation" / "reports" / "real_llm_judge_audit_summary.md",
    )
    parser.add_argument("--timeout-seconds", type=float, default=120.0)
    return parser.parse_args()


def _adjudicated_cases(cases: list[GoldCase]) -> list[GoldCase]:
    return [case for case in cases if case.annotation_status == "adjudicated"]


def _render_markdown(summary: dict[str, Any]) -> str:
    lines = [
        "# Real LLM Judge Audit",
        "",
        f"- Calls requested: {summary['calls_requested']}",
        f"- Calls completed: {summary['calls_completed']}",
        f"- Successes: {summary['successes']}",
        f"- Failures: {summary['failures']}",
        f"- Failure rate: {summary['failure_rate']:.3f}",
        f"- Accuracy on successful calls: {summary['accuracy_on_success']:.3f}",
        f"- p50 latency ms: {summary['latency_ms']['p50']}",
        f"- p95 latency ms: {summary['latency_ms']['p95']}",
        f"- Max latency ms: {summary['latency_ms']['max']}",
        f"- Model: `{summary['model']}`",
        f"- Base URL: `{summary['base_url']}`",
        f"- JSON mode: `{summary['json_mode']}`",
        "",
        "## Error Codes",
        "",
    ]
    error_codes = summary["error_codes"]
    if error_codes:
        for code, count in error_codes.items():
            lines.append(f"- `{code}`: {count}")
    else:
        lines.append("- None")
    lines.extend(
        [
            "",
            "## Frequent Failure Cases",
            "",
        ]
    )
    failure_cases = summary["failure_cases"]
    if failure_cases:
        for case_id, count in failure_cases.items():
            lines.append(f"- `{case_id}`: {count}")
    else:
        lines.append("- None")
    return "\n".join(lines) + "\n"


def _percentile(values: list[int], percentile: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, round((len(ordered) - 1) * percentile)))
    return ordered[index]


def main() -> int:
    args = parse_args()
    if os.getenv("RUN_REAL_LLM_TESTS", "").lower() not in {"1", "true", "yes"}:
        print("SKIP: set RUN_REAL_LLM_TESTS=1 to run the paid real LLM audit.")
        return 0
    get_settings.cache_clear()
    client = LLMClient()
    if not client.settings.llm_available:
        print("FAIL: real LLM audit requires a non-empty LLM_API_KEY.", file=sys.stderr)
        return 2

    cases = _adjudicated_cases(load_gold_cases(args.dataset))
    if not cases:
        print("FAIL: no adjudicated cases available.", file=sys.stderr)
        return 2

    args.trace_jsonl.parent.mkdir(parents=True, exist_ok=True)
    args.summary_json.parent.mkdir(parents=True, exist_ok=True)
    args.summary_markdown.parent.mkdir(parents=True, exist_ok=True)

    success_count = 0
    failure_count = 0
    latency_values: list[int] = []
    error_codes: Counter[str] = Counter()
    failure_cases: Counter[str] = Counter()
    traces: list[dict[str, Any]] = []

    for index in range(args.calls):
        case = cases[index % len(cases)]
        started = time.perf_counter()
        trace: dict[str, Any] = {
            "index": index + 1,
            "case_id": case.case_id,
            "artifact_kind": case.artifact_kind,
            "expected_label": case.expected_label,
            "model": client.settings.llm_chat_model,
            "base_url": client.settings.llm_base_url,
            "json_mode": client.settings.llm_json_response_format,
            "max_attempts": 1,
        }
        try:
            raw = client.complete(
                JUDGE_SYSTEM_PROMPT,
                _canonical_json(
                    {
                        "case_id": case.case_id,
                        "fact_statement": case.fact_statement,
                        "evidence": case.evidence,
                        "locator": case.locator.model_dump(mode="json"),
                    }
                ),
                json_mode=client.settings.llm_json_response_format,
                timeout_seconds=args.timeout_seconds,
                max_attempts=1,
            )
            judgment = EntailmentJudgment.model_validate_json(raw)
            matched = (
                judgment.case_id == case.case_id
                and judgment.predicted_label == case.expected_label
            )
            latency_ms = round((time.perf_counter() - started) * 1000)
            latency_values.append(latency_ms)
            success_count += 1
            trace.update(
                {
                    "status": "success",
                    "latency_ms": latency_ms,
                    "predicted_label": judgment.predicted_label,
                    "case_id_match": judgment.case_id == case.case_id,
                    "label_match": matched,
                }
            )
        except LLMServiceError as exc:
            latency_ms = round((time.perf_counter() - started) * 1000)
            latency_values.append(latency_ms)
            failure_count += 1
            code = str(exc)
            error_codes[code] += 1
            failure_cases[case.case_id] += 1
            trace.update(
                {
                    "status": "failure",
                    "latency_ms": latency_ms,
                    "error_code": code,
                }
            )
        except Exception as exc:
            latency_ms = round((time.perf_counter() - started) * 1000)
            latency_values.append(latency_ms)
            failure_count += 1
            code = f"unexpected_{type(exc).__name__}"
            error_codes[code] += 1
            failure_cases[case.case_id] += 1
            trace.update(
                {
                    "status": "failure",
                    "latency_ms": latency_ms,
                    "error_code": code,
                }
            )
        traces.append(trace)

    args.trace_jsonl.write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in traces) + "\n",
        encoding="utf-8",
    )

    accuracy_on_success = (
        sum(1 for item in traces if item["status"] == "success" and item["label_match"]) / success_count
        if success_count
        else 0.0
    )
    summary = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "dataset": str(args.dataset),
        "calls_requested": args.calls,
        "calls_completed": len(traces),
        "successes": success_count,
        "failures": failure_count,
        "failure_rate": (failure_count / len(traces)) if traces else 0.0,
        "accuracy_on_success": accuracy_on_success,
        "latency_ms": {
            "p50": _percentile(latency_values, 0.50),
            "p95": _percentile(latency_values, 0.95),
            "max": max(latency_values) if latency_values else 0,
        },
        "error_codes": dict(error_codes),
        "failure_cases": dict(failure_cases.most_common(10)),
        "model": client.settings.llm_chat_model,
        "base_url": client.settings.llm_base_url,
        "json_mode": client.settings.llm_json_response_format,
        "timeout_seconds": args.timeout_seconds,
        "trace_path": str(args.trace_jsonl),
    }
    args.summary_json.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    args.summary_markdown.write_text(_render_markdown(summary), encoding="utf-8")

    print(
        f"AUDIT COMPLETE: calls={summary['calls_completed']} failures={summary['failures']} "
        f"failure_rate={summary['failure_rate']:.3f} accuracy_on_success={summary['accuracy_on_success']:.3f}"
    )
    print(f"Trace: {args.trace_jsonl}")
    print(f"Summary: {args.summary_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
