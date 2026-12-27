"""Owner settings and exact official corpus.context serialization."""

import json
from typing import Annotated

from fastapi import Request
from pydantic import BaseModel, Field, field_validator

Word = Annotated[str, Field(min_length=1, max_length=50)]


class Hotwords(BaseModel):
    items: list[Word] = Field(default_factory=list, max_length=100)

    @field_validator("items")
    @classmethod
    def clean(cls, items):
        result = []
        for word in items:
            word = word.strip()
            if not word or any(ord(ch) < 32 or ord(ch) == 127 for ch in word):
                raise ValueError("invalid_hotword")
            if word not in result:
                result.append(word)
        return result


def corpus(words):
    return (
        {
            "context": json.dumps(
                {"hotwords": [{"word": word} for word in words]},
                ensure_ascii=False,
                separators=(",", ":"),
            )
        }
        if words
        else None
    )


def install_hotwords(app, store, owner):
    with store.connect() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS account_hotwords(owner_id TEXT PRIMARY KEY,items TEXT NOT NULL)"
        )
        if "hotwords" not in {r[1] for r in db.execute("PRAGMA table_info(recordings)")}:
            db.execute("ALTER TABLE recordings ADD COLUMN hotwords TEXT NOT NULL DEFAULT '[]'")

    def current(uid):
        with store.connect() as db:
            row = db.execute(
                "SELECT items FROM account_hotwords WHERE owner_id=?", (uid,)
            ).fetchone()
        return json.loads(row["items"]) if row else []

    @app.get("/api/asr/hotwords")
    def get(request: Request):
        return {
            "items": current(owner(request)),
            "notice": "热词是提示，不保证命中；实时一遍最多约100 tokens，二遍/文件识别使用更完整词表。",
        }

    @app.put("/api/asr/hotwords")
    def put(body: Hotwords, request: Request):
        with store.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO account_hotwords VALUES (?,?)",
                (owner(request), json.dumps(body.items, ensure_ascii=False)),
            )
        return {"items": body.items}

    return current
