import json
import subprocess
import sys
from pathlib import Path

import pytest
from sync import batch

SKILLS = Path(__file__).resolve().parents[1] / "skills"
SCRIPT = SKILLS / "glean/scripts/sync.py"
SAMPLE = SKILLS / "glean-sync/examples/launch.jsonl"
EVENT = {
    "source": "email",
    "date": "2025-05-05",
    "id": "beta-1",
    "title": "Release",
    "text": "Still open.",
}


def parse(*events):
    return batch("\n".join(json.dumps(e) for e in events).encode(), ["email", "oa"])


def test_offline_example_without_secrets(tmp_path):
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            str(SAMPLE),
            "--source",
            "meeting",
            "--source",
            "email",
            "--source",
            "codex",
        ],
        env={"HOME": str(tmp_path)},
        capture_output=True,
        check=True,
    )
    data = json.loads(result.stdout)
    assert data["mode"] == "preview" and data["count"] == 3
    assert "Nobody has confirmed" in data["notes"][1]["text"]
    assert "No release approval" in data["notes"][2]["text"]
    assert not list(tmp_path.iterdir())


def test_stable_per_source_identity():
    email, oa = parse(EVENT, EVENT, EVENT | {"source": "oa"})
    assert email["client_import_id"] != oa["client_import_id"]
    assert email["text"].endswith("[email · 2025-05-05 · beta-1]")
    assert parse(EVENT | {"text": "Corrected"})[0]["client_import_id"] == email["client_import_id"]
    with pytest.raises(ValueError, match="conflicting_event"):
        parse(EVENT, EVENT | {"text": "Corrected"})


@pytest.mark.parametrize(
    "change",
    [
        {"source": "sms"},
        {"date": "2025-02-29"},
        {"url": "https://example.org/?token=sensitive"},
        {"url": "https://user@example.org/"},
        {"url": "file:///Users/test"},
        {"extra": "raw"},
        {"text": "验证码 123456"},
        {"id": "../unsafe"},
        {"text": "Bearer secret"},
        {"text": "gln_testsecret"},
        {"title": "line\nbreak"},
    ],
)
def test_input_boundaries(change):
    with pytest.raises(ValueError, match="line 2") as exc:
        parse(EVENT, EVENT | change)
    assert next(iter(change.values())) not in str(exc.value)


def test_preflight_does_not_touch_network_or_print_body(tmp_path):
    p = subprocess.run(
        [sys.executable, str(SCRIPT), "-", "--source", "meeting", "--apply"],
        input=SAMPLE.read_bytes(),
        env={"HOME": str(tmp_path)},
        capture_output=True,
    )
    assert p.returncode == 1 and not p.stdout
    assert b"source_not_allowed" in p.stderr and b"Maya" not in p.stderr
