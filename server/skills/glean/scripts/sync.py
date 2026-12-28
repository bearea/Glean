"""Preview or import selected events as separate, dated Glean notes."""

import argparse
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from cli_language import label
from glean_client import Client, ClientError

SOURCES = ("codex", "claude", "chrome", "oa", "email", "sms", "meeting")
FIELDS = {"source", "id", "date", "title", "text", "url"}
MAX_BYTES = 2 * 1024 * 1024
SENSITIVE = re.compile(
    r"(?i)\bgln_[\w-]+|\bsk-[\w-]{12,}|\bBearer\s+\S+|-----BEGIN [^\n]*PRIVATE KEY"
    r"|(?:password|api[_ -]?key|access[_ -]?token|验证码|one.time code|verification code|\botp\b)"
    r"\s*(?:is |为|[:=：])?\s*\S{4,}"
)


def prepare(item, allowed):
    if not isinstance(item, dict) or set(item) - FIELDS or FIELDS - {"url"} - set(item):
        raise ValueError("invalid_fields")
    if any(not isinstance(v, str) or not v.strip() or "\x00" in v for v in item.values()):
        raise ValueError("invalid_value")
    source, uid, day = item["source"], item["id"], item["date"]
    if source not in allowed or source not in SOURCES:
        raise ValueError("source_not_allowed")
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", uid):
        raise ValueError("invalid_id")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day):
        raise ValueError("invalid_date")
    if date.fromisoformat(day).year < 1970:
        raise ValueError("invalid_date")
    if (
        len(item["title"]) > 180
        or len(item["title"].splitlines()) != 1
        or len(item["text"]) > 16000
    ):
        raise ValueError("invalid_size_or_title")
    if any(SENSITIVE.search(v) for v in item.values()):
        raise ValueError("possible_secret")
    url = item.get("url")
    if url:
        u = urlsplit(url)
        if (
            not url.startswith("https://")
            or not u.hostname
            or u.username is not None
            or any(c in url for c in "?#\\")
            or any(c.isspace() for c in url)
        ):
            raise ValueError("unsafe_reference")
    # Locale-independent provenance keeps replays identical on different hosts.
    identifier = "agent-" + source + "-" + hashlib.sha256(uid.encode()).hexdigest()[:32]
    provenance = f"[{source} · {day} · {uid}]"
    text = "\n\n".join(filter(None, (item["text"].strip(), provenance, url)))
    return dict(
        client_import_id=identifier,
        title=f"[{source}] {item['title'].strip()}",
        import_date=day,
        text=text,
    )


def batch(raw, allowed):
    if len(raw) > MAX_BYTES:
        raise ValueError("file_too_large")
    notes = {}
    for line, value in enumerate(raw.decode("utf-8-sig").splitlines(), 1):
        if not value.strip():
            continue
        try:
            note = prepare(json.loads(value), allowed)
            key = note["client_import_id"]
            if notes.setdefault(key, note) != note:
                raise ValueError("conflicting_event")
            if len(notes) > 100:
                raise ValueError("too_many_events")
            note["text"].encode()
        except (ValueError, RecursionError) as error:
            reason = str(error)
            if not re.fullmatch("[a-z_]+", reason):
                reason = "invalid_json_or_date"
            raise ValueError(f"line {line}: {reason}") from None
    return list(notes.values())


def main():
    p = argparse.ArgumentParser(
        description=label(
            "Preview a JSONL batch offline. Only --apply writes to Glean.",
            "离线预览 JSONL。只有添加 --apply 才会写入 Glean。",
        )
    )
    p.add_argument(
        "file", help=label("JSONL file or - for stdin", "JSONL 文件，或 - 从标准输入读取")
    )
    p.add_argument(
        "--source",
        action="append",
        choices=SOURCES,
        required=True,
        help=label("Allow this source (repeatable)", "允许此来源（可重复）"),
    )
    p.add_argument("--folder", help=label("Destination folder ID", "目标文件夹 ID"))
    p.add_argument(
        "--apply", action="store_true", help=label("Import approved events", "导入已获授权的事项")
    )
    p.add_argument(
        "--wait", action="store_true", help=label("Wait for processing", "等待服务器处理完成")
    )
    args = p.parse_args()
    line = 0
    try:
        if args.file == "-":
            raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        else:
            with Path(args.file).open("rb") as f:
                raw = f.read(MAX_BYTES + 1)
        notes = batch(raw, args.source)
        if not args.apply or not notes:
            print(
                json.dumps(
                    dict(
                        mode="apply" if args.apply else "preview",
                        count=len(notes),
                        folder=args.folder,
                        notes=notes,
                    ),
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        client = Client()
        client.import_capabilities()
        for note in notes:
            client.import_date_body(note["import_date"])
        for line, note in enumerate(notes, 1):
            result = client.import_text(**note, folder_id=args.folder)
            rid = result["recording_id"]
            if args.wait:
                result = client.import_wait(rid)
            print(
                json.dumps(
                    {
                        "item": line,
                        "id": note["client_import_id"],
                        "recording_id": rid,
                        "complete": bool(result.get("import_complete")),
                    }
                ),
                flush=True,
            )
            if args.wait and not result.get("import_complete"):
                raise ClientError(result.get("wait_result", "incomplete"))
        return 0
    except (OSError, UnicodeError):
        reason = "unreadable_file_or_network_error"
    except ValueError as exc:
        reason = str(exc)
    except ClientError as exc:
        reason = exc.code
    print(json.dumps({"error": reason, "item": line or None}), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
