"""Live, read-only links to a single article and its images."""

import re
import secrets

from fastapi import HTTPException, Request, Response
from fastapi.responses import FileResponse

from .material import is_text, result
from .text_import import ImportFailure

PUBLIC_PREFIX = "/api/share/v1/"
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


def is_public_share_read(request):
    return request.method == "GET" and request.url.path.startswith(PUBLIC_PREFIX)


def public_document(document, token):
    images = []
    for image in document["images"]:
        asset = image.get("asset")
        shared_asset = None
        if asset:
            url = f"{PUBLIC_PREFIX}{token}/images/{asset['id']}"
            shared_asset = {field: asset[field] for field in ("id", "width", "height")}
            shared_asset.update(url=url, preview_url=url + "?preview=true")
        images.append(
            {
                "id": image["id"],
                "number": image["number"],
                "alt": image.get("alt", ""),
                "caption": image.get("caption", ""),
                "asset": shared_asset,
            }
        )
    return {
        "blocks": document["blocks"],
        "images": images,
        "revision": document["revision"],
        "analysis_revision": document["analysis_revision"],
    }


def install_recording_share(app, store, assets, owner):
    with store.connect() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS recording_share_links(
                recording_id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                token TEXT NOT NULL UNIQUE
            );
            CREATE TRIGGER IF NOT EXISTS recording_share_revoke_on_trash
            AFTER UPDATE OF deleted_at ON recordings
            WHEN NEW.deleted_at IS NOT NULL
            BEGIN
                DELETE FROM recording_share_links WHERE recording_id=NEW.id AND owner_id=NEW.owner_id;
            END;
        """)

    owner_path = "/api/asr/recordings/{rid}/share-link"

    def owned_article(db, rid, uid):
        row = db.execute(
            "SELECT * FROM recordings WHERE id=? AND owner_id=? AND deleted_at IS NULL",
            (rid, uid),
        ).fetchone()
        if row is None or not is_text(dict(row)):
            raise HTTPException(404, "article_not_found")
        return dict(row)

    def shared_article(db, token):
        if not TOKEN.fullmatch(token):
            raise HTTPException(404, "share_unavailable")
        row = db.execute(
            """
            SELECT r.* FROM recording_share_links s
            JOIN recordings r ON r.id=s.recording_id AND r.owner_id=s.owner_id
            WHERE s.token=? AND r.deleted_at IS NULL
        """,
            (token,),
        ).fetchone()
        if row is None or not is_text(dict(row)):
            raise HTTPException(404, "share_unavailable")
        return dict(row)

    @app.get(owner_path)
    def share_status(rid: str, request: Request):
        uid = owner(request)
        with store.connect() as db:
            owned_article(db, rid, uid)
            existing = db.execute(
                "SELECT token FROM recording_share_links WHERE recording_id=? AND owner_id=?",
                (rid, uid),
            ).fetchone()
        return {"path": "/s/" + existing["token"] if existing else None, "can_create": True}

    @app.post(owner_path)
    def create_share(rid: str, request: Request):
        uid = owner(request)
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            owned_article(db, rid, uid)
            existing = db.execute(
                "SELECT token FROM recording_share_links WHERE recording_id=? AND owner_id=?",
                (rid, uid),
            ).fetchone()
            if existing:
                return {"path": "/s/" + existing["token"]}
            token = secrets.token_urlsafe(32)
            db.execute("INSERT INTO recording_share_links VALUES (?,?,?)", (rid, uid, token))
        return {"path": "/s/" + token}

    @app.delete(owner_path, status_code=204)
    def revoke_share(rid: str, request: Request):
        with store.connect() as db:
            db.execute(
                "DELETE FROM recording_share_links WHERE recording_id=? AND owner_id=?",
                (rid, owner(request)),
            )
        return Response(status_code=204)

    @app.get(PUBLIC_PREFIX + "{token}")
    def read_share(token: str):
        with store.connect() as db:
            row = shared_article(db, token)
            source = result(row)
            document = source.get("rich_document")
        text = row["edited_text"] if row["edited_text"] is not None else source.get("text", "")
        return {
            "title": row["title"],
            "text": None if document else text,
            "document": public_document(document, token) if document else None,
        }

    @app.get(PUBLIC_PREFIX + "{token}/images/{asset_id}")
    def read_image(token: str, asset_id: str, preview: bool = False):
        with store.connect() as db:
            row = shared_article(db, token)
            document = result(row).get("rich_document") or {}
            if not any(
                (image.get("asset") or {}).get("id") == asset_id
                for image in document.get("images", [])
            ):
                raise HTTPException(404, "share_image_unavailable")
        try:
            asset, path = assets.get(row["owner_id"], asset_id)
        except ImportFailure:
            raise HTTPException(404, "share_image_unavailable") from None
        if not path.is_file():
            raise HTTPException(404, "share_image_unavailable")
        if preview:
            path = assets.preview(path)
        return FileResponse(
            path,
            media_type="image/webp" if preview else asset["mime"],
            headers={"X-Content-Type-Options": "nosniff"},
        )
