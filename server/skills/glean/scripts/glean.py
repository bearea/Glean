#!/usr/bin/env python3
"""JSON CLI. Credentials never appear in arguments or printed output."""

import argparse
import getpass
import json
import sys
from pathlib import Path

from cli_language import label
from echo_monitor import check, check_error, compact
from glean_client import Client, ClientError, configure


def main():
    parser = argparse.ArgumentParser(
        description=label(
            "Search Glean, read daily Echo reports and import recordings or notes.",
            "Glean 资料查询、每日回响与音频和文本导入工具",
        )
    )
    sub = parser.add_subparsers(dest="command", required=True)
    auth = sub.add_parser("auth")
    auth.add_argument("action", choices=["configure", "status"])
    auth.add_argument("--key-stdin", action="store_true")
    auth.add_argument("--base-url")
    sub.add_parser("capabilities")
    sub.add_parser("schema")
    scope = sub.add_parser("scope")
    scope.add_argument("--recording", action="append", default=[])
    scope.add_argument("--folder", action="append", default=[])
    scope.add_argument("--date-from")
    scope.add_argument("--date-to")
    items = sub.add_parser("items")
    items.add_argument("--scope", required=True)
    items.add_argument("--cursor")
    items.add_argument("--limit", type=int, default=20)
    outline = sub.add_parser("outline")
    outline.add_argument("--scope", required=True)
    outline.add_argument("item_id")
    search = sub.add_parser("search")
    search.add_argument("query")
    search.add_argument("--scope", required=True)
    search.add_argument("--max-bytes", type=int, default=16000)
    read = sub.add_parser("read")
    read.add_argument("evidence_ids", nargs="+")
    read.add_argument("--before", type=int, default=0)
    read.add_argument("--after", type=int, default=0)
    read.add_argument("--max-bytes", type=int, default=16000)
    scan = sub.add_parser("scan")
    scan.add_argument("--scope", required=True)
    scan.add_argument("--cursor")
    scan.add_argument("--limit", type=int, default=12)
    scan.add_argument("--max-bytes", type=int, default=16000)
    echo = sub.add_parser(
        "echo",
        help=label("Read existing Echo reports (GET only).", "读取服务器已生成每日回响，仅GET"),
    )
    echo_sub = echo.add_subparsers(dest="echo_action", required=True)
    yesterday = echo_sub.add_parser("yesterday")
    get = echo_sub.add_parser("get")
    get.add_argument("--date", required=True)
    changes = echo_sub.add_parser("changes")
    changes.add_argument("--cursor")
    changes.add_argument("--limit", type=int, default=20)
    source = echo_sub.add_parser("source")
    source.add_argument("--date", required=True)
    source.add_argument("--ref", required=True)
    source.add_argument("--revision", type=int)
    watch = echo_sub.add_parser("check")
    watch.add_argument("--state-file", required=True)
    watch.add_argument("--date")
    for action in (yesterday, get, changes, source, watch):
        action.add_argument("--format", choices=["json", "text"], default="json")
    ingest = sub.add_parser(
        "import",
        help=label(
            "Import audio, text or illustrated documents and create notes.",
            "导入音频、文本或图文 ZIP 并生成纪要",
        ),
    )
    actions = ingest.add_subparsers(dest="import_action", required=True)
    actions.add_parser("folders")
    actions.add_parser("capabilities")
    actions.add_parser("schema")
    for kind in ("text", "document", "illustrated", "audio"):
        action = actions.add_parser(kind)
        action.add_argument(
            "--id",
            required=True,
            help=label(
                "Reuse this import ID for retries of the same item.", "稳定的幂等 ID，重试保持不变"
            ),
        )
        action.add_argument("--title", default="")
        action.add_argument("--folder")
        action.add_argument(
            "--date",
            help=label(
                "Journal day as YYYY-MM-DD. Backdated items use 23:00 in the library time zone.",
                "归属日期 YYYY-MM-DD，补录按资料库时区的 23:00 记入当天",
            ),
        )
        action.add_argument("--wait", action="store_true")
        action.add_argument("--timeout", type=float, default=180)
        if kind == "text":
            source = action.add_mutually_exclusive_group(required=True)
            source.add_argument("--stdin", action="store_true")
            source.add_argument("--text-file")
        else:
            action.add_argument("path")
    state = actions.add_parser("status")
    identifier = state.add_mutually_exclusive_group(required=True)
    identifier.add_argument("--recording")
    identifier.add_argument(
        "--id",
        help=label("Client import ID for text or a document.", "文本或文档的 client_import_id"),
    )
    identifier.add_argument(
        "--illustrated-id",
        help=label("Client import ID for an illustrated ZIP.", "图文 ZIP 的 client_import_id"),
    )
    update = actions.add_parser("update-text")
    update.add_argument(
        "--title",
        help=label(
            "Change the title with this edit. Omit to keep it.",
            "同一事务更新标题；省略则保留原标题",
        ),
    )
    update.add_argument("--recording", required=True)
    update.add_argument("--text-file", required=True)
    update.add_argument("--request-id", required=True)
    update.add_argument("--expected-text-sha256", required=True)
    update.add_argument(
        "--regenerate",
        action="store_true",
        help=label(
            "Retry failed or stale reports. This can call a model provider.",
            "显式重生成失败或已过期产物，可能调用模型",
        ),
    )
    update.add_argument("--wait", action="store_true")
    update.add_argument("--timeout", type=float, default=600)
    correct = actions.add_parser("set-date")
    correct.add_argument("--recording", required=True)
    correct.add_argument("--date", required=True)
    correct.add_argument("--expected-created-at", type=float, required=True)
    wait = actions.add_parser("wait")
    wait.add_argument("--recording", required=True)
    wait.add_argument("--timeout", type=float, default=180)
    args = parser.parse_args()
    try:
        if args.command == "auth" and args.action == "configure":
            key = (
                sys.stdin.readline(512).strip()
                if args.key_stdin
                else getpass.getpass(
                    label("Glean access key (hidden) > ", "API Key（输入隐藏）: ")
                ).strip()
            )
            result = configure(key, args.base_url)
        else:
            try:
                client = Client()
            except ClientError as error:
                if args.command == "echo" and args.echo_action == "check":
                    result = check_error(args.state_file, error, args.date)
                    print(
                        compact(result)
                        if args.format == "text"
                        else json.dumps(result, ensure_ascii=False)
                    )
                    return 0
                raise
            if args.command in {"capabilities", "auth"}:
                result = client.capabilities()
            elif args.command == "import":
                action = args.import_action
                if action == "capabilities":
                    result = client.import_capabilities()
                elif action == "schema":
                    result = client.import_request("/openapi.json")
                elif action == "folders":
                    result = client.import_folders()
                elif action == "status":
                    if args.recording:
                        result = client.import_status(args.recording)
                    elif args.illustrated_id:
                        result = client.import_illustrated_status(args.illustrated_id)
                    else:
                        result = client.import_text_status(args.id)
                elif action == "wait":
                    result = client.import_wait(args.recording, args.timeout)
                elif action == "update-text":
                    if Path(args.text_file).stat().st_size > 1024 * 1024 - 16384:
                        raise ClientError("text_too_large")
                    text = Path(args.text_file).read_text(encoding="utf-8-sig")
                    result = client.import_update_text(
                        args.recording,
                        text,
                        args.request_id,
                        args.expected_text_sha256,
                        args.regenerate,
                        title=args.title,
                    )
                    if args.wait:
                        result = client.import_wait(result["recording_id"], args.timeout)
                elif action == "set-date":
                    result = client.import_set_date(
                        args.recording, args.date, args.expected_created_at
                    )
                else:
                    if not 0 < args.timeout <= 3600:
                        raise ClientError("invalid_wait_budget")
                    if action == "text":
                        if not args.stdin and Path(args.text_file).stat().st_size > 1024 * 1024:
                            raise ClientError("text_too_large")
                        if args.stdin:
                            raw = sys.stdin.buffer.read(1024 * 1024 + 1)
                        else:
                            with Path(args.text_file).open("rb") as stream:
                                raw = stream.read(1024 * 1024 + 1)
                        if len(raw) > 1024 * 1024 - 16384:
                            raise ClientError("text_too_large")
                        result = client.import_text(
                            raw.decode("utf-8-sig"), args.id, args.title, args.folder, args.date
                        )
                    elif action == "document":
                        result = client.import_document(
                            args.path, args.id, args.title, args.folder, args.date
                        )
                    elif action == "illustrated":
                        result = client.import_illustrated(
                            args.path, args.id, args.title, args.folder, args.date
                        )
                    else:
                        result = client.import_audio(
                            args.path, args.id, args.title, args.folder, args.date
                        )
                    if args.wait:
                        result = client.import_wait(result["recording_id"], args.timeout)
            elif args.command == "echo":
                if args.echo_action == "yesterday":
                    result = client.echo_yesterday()
                elif args.echo_action == "get":
                    result = client.echo_get(args.date)
                elif args.echo_action == "changes":
                    result = client.echo_changes(args.cursor, args.limit)
                elif args.echo_action == "source":
                    result = client.echo_source(args.date, args.ref, args.revision)
                else:
                    result = check(client, args.state_file, args.date)
            elif args.command == "schema":
                result = client.request("/api/knowledge/v1/openapi.json")
            elif args.command == "scope":
                result = client.open_scope(
                    recording_ids=args.recording,
                    folder_ids=args.folder,
                    date_from=args.date_from,
                    date_to=args.date_to,
                )
            elif args.command == "items":
                result = client.items(args.scope, args.cursor, args.limit)
            elif args.command == "outline":
                result = client.outline(args.scope, args.item_id)
            elif args.command == "search":
                result = client.search(args.scope, args.query, args.max_bytes)
            elif args.command == "read":
                result = client.read(args.evidence_ids, args.before, args.after, args.max_bytes)
            else:
                result = client.scan(args.scope, args.cursor, args.limit, args.max_bytes)
        print(
            compact(result)
            if getattr(args, "format", "json") == "text"
            else json.dumps(result, ensure_ascii=False)
        )
        if isinstance(result, dict) and result.get("wait_result") in {"failed", "timeout"}:
            return 1
    except ClientError as error:
        print(
            json.dumps({"error": {"code": error.code, "status": error.status}}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 1
    except (OSError, UnicodeError):
        print(json.dumps({"error": {"code": "local_file_unreadable"}}), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
