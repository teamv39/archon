"""CLI entrypoint for archon-ai-service (extract, ingest, report, mcp)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from archon_ai.config import Settings
from archon_ai.core_client import CoreApiError, CoreHttpClient
from archon_ai.extract import extract_directory, extract_service
from archon_ai.mcp_server import create_mcp_server
from archon_ai.report import build_offline_report, render_markdown_report


def _cmd_extract(args: argparse.Namespace) -> int:
    target = Path(args.path)
    payloads = extract_directory(target) if args.all else [extract_service(target)]

    if args.out:
        out_path = Path(args.out)
        if args.all:
            out_path.mkdir(parents=True, exist_ok=True)
            for payload in payloads:
                slug = payload.extraction.product.slug
                data = payload.to_extraction_dict() if args.contract_only else payload.to_wire_dict()
                file_path = out_path / f"{slug}.json"
                file_path.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                print(f"Wrote {file_path}")
        else:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            data = (
                payloads[0].to_extraction_dict()
                if args.contract_only
                else payloads[0].to_wire_dict()
            )
            out_path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(f"Wrote {out_path}")
        return 0

    output = [
        p.to_extraction_dict() if args.contract_only else p.to_wire_dict() for p in payloads
    ]
    print(json.dumps(output if args.all else output[0], ensure_ascii=False, indent=2))
    return 0


def _cmd_ingest(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    core_url = args.core_url or settings.core_url
    target = Path(args.path)
    payloads = extract_directory(target) if args.all else [extract_service(target)]

    if args.dry_run:
        for payload in payloads:
            print(
                f"[DRY-RUN] {payload.extraction.product.slug}: "
                f"endpoints={len(payload.endpoints)}, "
                f"doc_mentions={len(payload.doc_mentions)}, "
                f"topics={payload.topics}, "
                f"relationships={len(payload.extraction.relationships or [])}"
            )
        return 0

    with CoreHttpClient(base_url=core_url, timeout=settings.http_timeout) as client:
        for payload in payloads:
            response = client.ingest(payload)
            print(f"Ingested {payload.extraction.product.slug}: {json.dumps(response, ensure_ascii=False)}")
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    if not 1 <= args.depth <= 5:
        print(f"Error: --depth must be between 1 and 5 (got {args.depth})", file=sys.stderr)
        return 2

    if args.offline:
        markdown, has_drift = build_offline_report(
            Path(args.offline),
            service_filter=args.service,
            depth=args.depth,
        )
        print(markdown, end="")
        if has_drift and not args.no_fail_on_drift:
            return 1
        return 0

    settings = Settings.from_env()
    core_url = args.core_url or settings.core_url
    try:
        with CoreHttpClient(base_url=core_url, timeout=settings.http_timeout) as client:
            services = client.get_services()
            findings = client.get_findings(service_id=args.service)
            target_slugs = (
                [args.service]
                if args.service
                else [str(s["id"]) for s in services if "id" in s]
            )
            impacts = [client.get_impact(slug, depth=args.depth) for slug in target_slugs]
    except CoreApiError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    markdown = render_markdown_report(services, impacts, findings)
    print(markdown, end="")
    if findings and not args.no_fail_on_drift:
        return 1
    return 0


def _cmd_mcp(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    core_url = args.core_url or settings.core_url
    client = CoreHttpClient(base_url=core_url, timeout=settings.http_timeout)
    server = create_mcp_server(client=client)

    if args.transport == "stdio":
        server.run(transport="stdio", show_banner=False)
    else:
        server.run(
            transport="http",
            host=args.host or settings.mcp_host,
            port=args.port or settings.mcp_port,
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="archon-ai",
        description="Archon Track 3 CLI: Layer 0 extract, ingest, Markdown report, FastMCP server.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_extract = sub.add_parser("extract", help="Extract Extraction Contract v1.0 from repo(s)")
    p_extract.add_argument("path", help="Service directory or parent directory (with --all)")
    p_extract.add_argument("--all", action="store_true", help="Extract every subdirectory")
    p_extract.add_argument("--out", help="Output file or directory (with --all)")
    p_extract.add_argument(
        "--contract-only",
        action="store_true",
        help="Write pure ExtractionContract v1.0 instead of defense IngestPayload",
    )
    p_extract.set_defaults(func=_cmd_extract)

    p_ingest = sub.add_parser("ingest", help="Extract and POST to /api/v1/ingest")
    p_ingest.add_argument("path", help="Service directory or parent directory (with --all)")
    p_ingest.add_argument("--all", action="store_true", help="Ingest every subdirectory")
    p_ingest.add_argument("--core-url", help="Override ARCHON_CORE_URL")
    p_ingest.add_argument("--dry-run", action="store_true", help="Extract without sending HTTP")
    p_ingest.set_defaults(func=_cmd_ingest)

    p_report = sub.add_parser(
        "report", help="Print Markdown impact & drift report (exit 1 on drift)"
    )
    p_report.add_argument("--service", help="Limit report to a single service slug")
    p_report.add_argument("--depth", type=int, default=2, help="Impact traversal depth (1..5)")
    p_report.add_argument("--core-url", help="Override ARCHON_CORE_URL")
    p_report.add_argument(
        "--offline",
        help="Compute report locally from a demo-repos directory without calling core",
    )
    p_report.add_argument(
        "--no-fail-on-drift",
        action="store_true",
        help="Return exit code 0 even when drift findings exist",
    )
    p_report.set_defaults(func=_cmd_report)

    p_mcp = sub.add_parser("mcp", help="Run thin FastMCP server backed by core HTTP API")
    p_mcp.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    p_mcp.add_argument("--host", help="Bind host for http transport")
    p_mcp.add_argument("--port", type=int, help="Bind port for http transport")
    p_mcp.add_argument("--core-url", help="Override ARCHON_CORE_URL")
    p_mcp.set_defaults(func=_cmd_mcp)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
