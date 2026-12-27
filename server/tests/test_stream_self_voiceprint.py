import pytest
from test_voiceprints import body, service


@pytest.mark.asyncio
async def test_self_marker_remains_owner_scoped_without_stream_binding(tmp_path):
    v, _ = service(tmp_path)
    a = await v.enroll("alice", body(v))
    b = await v.enroll("alice", body(v))
    await v.enroll("bob", body(v, owner="bob"))
    await v.set_self("alice", a["id"])
    await v.set_self("alice", b["id"])
    assert [p["id"] for p in v.listing("alice")["items"] if p["is_self"]] == [b["id"]]
    assert v.listing("alice")["stream_mode"] == "disabled"
    await v.delete("alice", a["id"])
    assert not any(p["is_self"] for p in v.listing("bob")["items"])
