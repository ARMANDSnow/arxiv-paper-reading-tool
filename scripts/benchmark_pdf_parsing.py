from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import Any

from pypdf import PdfReader


ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


@dataclass(frozen=True)
class BenchmarkCase:
    name: str
    path: Path


@dataclass(frozen=True)
class CaseResult:
    name: str
    file_name: str
    file_size_bytes: int
    page_count: int
    wall_seconds: float
    parser_seconds: float | None
    parser_name: str | None
    parser_version: str | None
    content_characters: int
    success: bool
    error: str | None


def _parse_case(value: str) -> BenchmarkCase:
    name, separator, raw_path = value.partition("=")
    if not separator or not name.strip() or not raw_path.strip():
        raise argparse.ArgumentTypeError("case must use NAME=PDF_PATH")
    path = Path(raw_path).resolve()
    if not path.is_file():
        raise argparse.ArgumentTypeError(f"PDF does not exist: {path}")
    return BenchmarkCase(name=name.strip(), path=path)


def _worker(pdf_path: Path, result_path: Path) -> int:
    started = time.perf_counter()
    payload: dict[str, Any]
    try:
        from backend.app.services.documents import extract_pdf_document

        parsed = extract_pdf_document(pdf_path)
        payload = {
            "success": True,
            "parser_seconds": time.perf_counter() - started,
            "parser_name": getattr(parsed, "parser_name", "docling"),
            "parser_version": parsed.parser_version,
            "content_characters": len(parsed.content_markdown),
            "error": None,
        }
    except Exception as exc:
        payload = {
            "success": False,
            "parser_seconds": time.perf_counter() - started,
            "parser_name": None,
            "parser_version": None,
            "content_characters": 0,
            "error": f"{type(exc).__name__}: {str(exc)[:500]}",
        }
    result_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return 0


def _run_case(case: BenchmarkCase, *, timeout_seconds: float) -> CaseResult:
    reader = PdfReader(case.path)
    page_count = len(reader.pages)
    with tempfile.TemporaryDirectory(prefix="paperwiki-parse-benchmark-") as temp_dir:
        result_path = Path(temp_dir) / "result.json"
        command = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--worker",
            str(case.path),
            "--result",
            str(result_path),
        ]
        started = time.perf_counter()
        try:
            completed = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
            wall_seconds = time.perf_counter() - started
        except subprocess.TimeoutExpired:
            return CaseResult(
                name=case.name,
                file_name=case.path.name,
                file_size_bytes=case.path.stat().st_size,
                page_count=page_count,
                wall_seconds=time.perf_counter() - started,
                parser_seconds=None,
                parser_name=None,
                parser_version=None,
                content_characters=0,
                success=False,
                error=f"benchmark timeout after {timeout_seconds:.0f} seconds",
            )

        if not result_path.is_file():
            stderr = completed.stderr.strip()[-500:]
            return CaseResult(
                name=case.name,
                file_name=case.path.name,
                file_size_bytes=case.path.stat().st_size,
                page_count=page_count,
                wall_seconds=wall_seconds,
                parser_seconds=None,
                parser_name=None,
                parser_version=None,
                content_characters=0,
                success=False,
                error=stderr or f"worker exited with code {completed.returncode}",
            )

        payload = json.loads(result_path.read_text(encoding="utf-8"))
        return CaseResult(
            name=case.name,
            file_name=case.path.name,
            file_size_bytes=case.path.stat().st_size,
            page_count=page_count,
            wall_seconds=wall_seconds,
            parser_seconds=float(payload["parser_seconds"]),
            parser_name=payload.get("parser_name"),
            parser_version=payload.get("parser_version"),
            content_characters=int(payload["content_characters"]),
            success=bool(payload["success"]),
            error=payload.get("error"),
        )


def _summary(results: list[CaseResult], batch_seconds: float) -> dict[str, float | int]:
    successful = [result for result in results if result.success]
    return {
        "paper_count": len(results),
        "successful_papers": len(successful),
        "single_paper_median_seconds": (
            round(median(result.wall_seconds for result in successful), 3)
            if successful
            else 0.0
        ),
        "batch_total_seconds": round(batch_seconds, 3),
        "throughput_papers_per_minute": (
            round(len(successful) * 60 / batch_seconds, 3) if batch_seconds else 0.0
        ),
        "success_rate_percent": (
            round(len(successful) * 100 / len(results), 1) if results else 0.0
        ),
    }


def _render_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        f"# PDF 解析测速：{report['scenario']}",
        "",
        f"- 测试时间：{report['recorded_at']}",
        f"- 系统：{report['environment']['platform']}",
        f"- CPU 逻辑核心：{report['environment']['logical_cpu_count']}",
        f"- Python：{report['environment']['python_version']}",
        f"- Docling：{report['environment']['docling_version']}",
        f"- pypdf：{report['environment']['pypdf_version']}",
        "",
        "## 四项核心数据",
        "",
        "| 指标 | 结果 |",
        "| --- | ---: |",
        f"| 单篇解析时间中位数 | {summary['single_paper_median_seconds']:.3f} 秒 |",
        f"| 批量总时间 | {summary['batch_total_seconds']:.3f} 秒 |",
        f"| 吞吐量 | {summary['throughput_papers_per_minute']:.3f} 篇/分钟 |",
        f"| 成功率 | {summary['success_rate_percent']:.1f}% |",
        "",
        "## 单篇结果",
        "",
        "| 论文 | 页数 | 大小 | 解析器 | 总耗时 | 正文字符 | 状态 |",
        "| --- | ---: | ---: | --- | ---: | ---: | --- |",
    ]
    for result in report["results"]:
        status = "成功" if result["success"] else f"失败：{result['error']}"
        parser = result["parser_name"] or "-"
        lines.append(
            f"| {result['name']} | {result['page_count']} | "
            f"{result['file_size_bytes'] / 1024 / 1024:.2f} MiB | {parser} | "
            f"{result['wall_seconds']:.3f} 秒 | {result['content_characters']} | {status} |"
        )
    lines.extend(
        [
            "",
            "> 批量总时间按固定清单串行执行计算；每篇论文在新的 Python 子进程中解析，包含生产路径中的进程和解析器启动成本，不包含网络下载。",
            "",
        ]
    )
    return "\n".join(lines)


def _benchmark(args: argparse.Namespace) -> int:
    cases: list[BenchmarkCase] = args.case
    if not cases:
        raise SystemExit("at least one --case NAME=PDF_PATH is required")
    batch_started = time.perf_counter()
    results = [
        _run_case(case, timeout_seconds=args.timeout_seconds)
        for case in cases
    ]
    batch_seconds = time.perf_counter() - batch_started
    report = {
        "scenario": args.scenario,
        "recorded_at": datetime.now(UTC).isoformat(),
        "environment": {
            "platform": platform.platform(),
            "logical_cpu_count": os.cpu_count(),
            "python_version": platform.python_version(),
            "docling_version": importlib.metadata.version("docling"),
            "pypdf_version": importlib.metadata.version("pypdf"),
        },
        "summary": _summary(results, batch_seconds),
        "results": [asdict(result) for result in results],
    }
    output_json: Path = args.output_json
    output_markdown: Path = args.output_markdown
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_markdown.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    output_markdown.write_text(_render_markdown(report), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False))
    return 0 if all(result.success for result in results) else 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Benchmark production PDF parsing in fresh workers.")
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--result", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--scenario", default="current")
    parser.add_argument("--case", action="append", type=_parse_case, default=[])
    parser.add_argument("--timeout-seconds", type=float, default=900.0)
    parser.add_argument("--output-json", type=Path, default=Path("evaluation/reports/pdf_parsing.json"))
    parser.add_argument(
        "--output-markdown",
        type=Path,
        default=Path("evaluation/reports/pdf_parsing.md"),
    )
    return parser


def main() -> int:
    args = _parser().parse_args()
    if args.worker is not None:
        if args.result is None:
            raise SystemExit("--result is required with --worker")
        return _worker(args.worker, args.result)
    return _benchmark(args)


if __name__ == "__main__":
    raise SystemExit(main())
