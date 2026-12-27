"""Optional one-shot delivery decision, never a scheduler or a report generator."""

import fcntl
import hashlib
import json
import os
import pathlib
import tempfile
from datetime import datetime, timedelta

from cli_language import label
from glean_client import ClientError, library_zone

QUIET = {"disabled", "not_generated", "no_material", "empty"}
PENDING = {"waiting", "waiting_sources", "queued", "running", "scheduled"}


def load(path):
    if not path.exists():
        return {"version": 1, "entries": {}, "alerts": {}}
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise ClientError("monitor_permissions_require_0600")
    try:
        state = json.loads(path.read_text())
        if (
            state.get("version") != 1
            or not isinstance(state.get("entries"), dict)
            or not isinstance(state.get("alerts"), dict)
        ):
            raise ValueError()
        return state
    except (ValueError, OSError, AttributeError):
        raise ClientError("monitor_state_invalid") from None


def save(path, state):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink():
        raise ClientError("monitor_symlink_refused")
    fd, tmp = tempfile.mkstemp(prefix=".echo-state-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as stream:
            json.dump(state, stream)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _check(client, state_file, local_date=None, now=None):
    """Persist metadata only. notify=true asks the caller to deliver this result.

    This is at-most-once decision bookkeeping, not evidence of external delivery.
    The calling automation owns notification delivery; a failed delivery can remove
    its corresponding decision entry to permit an explicit replay.
    """
    path = pathlib.Path(state_file).expanduser()
    state = load(path)
    if now is not None and now.tzinfo is None:
        raise ClientError("timezone_required")
    value = client.echo_date(local_date) if local_date is not None else None
    # Credential digest is private local metadata; the raw token is never persisted.
    consumer = hashlib.sha256((client.base + "\0" + client.key).encode()).hexdigest()
    try:
        identity = client.echo_capabilities()
        if value is None:
            zone = library_zone(identity)
            current = now.astimezone(zone) if now else datetime.now(zone)
            value = (current.date() - timedelta(days=1)).isoformat()
        owner = identity.get("user", {}).get("id")
        if not isinstance(owner, str) or not owner:
            raise ClientError("echo_owner_identity_required")
        result = client.echo_get(value)
    except ClientError as error:
        action = error.status in {401, 403} or error.code in {
            "configure_api_key_first",
            "echo_api_version_unsupported",
        }
        signature = "auth_or_capability" if action else error.code
        prior = state["alerts"].get(consumer)
        notify = prior != signature
        state["alerts"][consumer] = signature
        save(path, state)
        return {
            "notify": notify,
            "reason": "action_required" if action else "read_failed",
            "date": value,
            "error": {"code": error.code, "status": error.status},
            "delivery_state": "decision_recorded" if notify else "suppressed",
        }
    state["alerts"].pop(consumer, None)
    status = result.get("state")
    revision = result.get("current_revision", result.get("revision"))
    eid = result.get("local_date", value)
    if eid != value:
        raise ClientError("echo_response_date_mismatch")
    # The persistent identity includes owner+date+revision; state transition revoked
    # is independent so revocation of an already delivered revision is not dropped.
    key = json.dumps([owner, value, revision], separators=(",", ":"))
    prior = state["entries"].get(key)
    change_seq = result.get("change_seq", 0)
    outcome = {"state": status, "change_seq": change_seq, "delivery_state": "decision_recorded"}
    if status in QUIET:
        notify = False
        reason = "quiet"
    elif status in PENDING:
        notify = False
        reason = "pending"
    elif status in {"revoked", "invalidated"}:
        notify = not prior or prior.get("state") != status
        reason = "revoked"
    elif status == "failed":
        # Suppress the same failure across dates until recovery. A new failure code is actionable.
        code = (result.get("job") or {}).get("last_error_code") or "generation_failed"
        alert_key = "failure:" + owner
        notify = state["alerts"].get(alert_key) != code
        state["alerts"][alert_key] = code
        reason = "generation_failed"
    elif status in {"ready", "partial"} and result.get("body") is not None:
        notify = (
            not prior
            or prior.get("state") not in {"ready", "partial"}
            or change_seq > prior.get("change_seq", change_seq)
            or bool(result.get("follow_ups"))
            and "change_seq" not in prior
        )
        reason = "partial" if status == "partial" else "report"
        state["alerts"].pop("failure:" + owner, None)
    else:
        raise ClientError("unknown_echo_state")
    outcome["delivery_state"] = "decision_recorded" if notify else "suppressed"
    state["entries"][key] = outcome
    # Bound local metadata; no report text, credentials, or private excerpts stored.
    if len(state["entries"]) > 400:
        state["entries"] = dict(list(state["entries"].items())[-400:])
    save(path, state)
    return {
        "notify": notify,
        "reason": reason,
        "date": value,
        "revision": revision,
        "state": status,
        "delivery_state": outcome["delivery_state"],
        "echo": result,
    }


def check(client, state_file, local_date=None, now=None):
    path = pathlib.Path(state_file).expanduser()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        fd = os.open(str(path) + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    except OSError:
        raise ClientError("monitor_lock_unavailable") from None
    try:
        os.fchmod(fd, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ClientError("monitor_busy") from None
        return _check(client, path, local_date, now)
    finally:
        os.close(fd)


def check_error(state_file, error, local_date=None):
    """Configuration/auth failure before a Client exists, still rate-limited locally."""

    class Unconfigured:
        base = "unconfigured"
        key = ""
        from glean_client import Client

        echo_date = staticmethod(Client.echo_date)

        def echo_capabilities(self):
            raise error

    return check(Unconfigured(), state_file, local_date)


def compact(result):
    """Text output retains civil date, revision, state and coverage before prose."""
    if "notify" in result:
        prefix = (
            f"{result.get('date', '')} notify={str(result['notify']).lower()} {result['reason']}"
        )
        if "echo" not in result:
            return prefix + " " + json.dumps(result.get("error", {}), ensure_ascii=False)
        return prefix + "\n" + compact(result["echo"])
    if "items" in result and "state" not in result:
        return json.dumps(result, ensure_ascii=False)  # Changes preserve cursor and event states.
    if "excerpt" in result:
        return json.dumps(result, ensure_ascii=False)
    revision = label("revision", "版本")
    refs = label("refs", "来源")
    follow_up = label("Follow-up", "后来的消息")
    lines = [
        f"{result.get('local_date', result.get('id', ''))} · {result.get('state')} · {revision} {result.get('current_revision', result.get('revision'))}"
    ]
    coverage = result.get("coverage")
    if coverage is not None:
        lines.append(
            label("coverage: ", "覆盖情况：")
            + json.dumps(coverage, ensure_ascii=False, separators=(",", ":"))
        )
    body = result.get("body")
    if body:
        lines.extend([body.get("headline", ""), body.get("overview", "")])
        for item in body.get("items", []):
            lines.append(
                f"[{item.get('kind')}] {item.get('text')} ({refs}: {', '.join(item.get('evidence_refs', []))})"
            )
    for event in result.get("follow_ups", []):
        lines.append(
            f"[{follow_up} · {event.get('origin_day')} → {event.get('new_day')} · {event.get('status')}] {event.get('text')} ({revision} {event.get('new_revision')}, {refs}: {', '.join(event.get('evidence_refs', []))})"
        )
    if result.get("job"):
        lines.append(
            label("job: ", "任务：")
            + json.dumps(result["job"], ensure_ascii=False, separators=(",", ":"))
        )
    return "\n".join(lines)
