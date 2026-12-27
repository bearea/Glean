"""Safe ordered document tree, immutable image bytes and bounded public fetches."""

import base64
import hashlib
import http.client
import io
import ipaddress
import os
import posixpath
import re
import socket
import ssl
import tempfile
import threading
import uuid
import zipfile
from html import escape
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urljoin, urlsplit

from defusedxml import ElementTree as ET
from markdown_it import MarkdownIt
from PIL import Image, ImageOps, UnidentifiedImageError

from .article_links import normalize_article_links, url_host
from .text_import import ImportFailure

MAX_IMAGE = 10 * 1024 * 1024
MAX_IMPORT = 100 * 1024 * 1024
MAX_PIXELS = 40_000_000
MAX_IMAGES = 100

_IMAGE_DECODE_LOCK = threading.BoundedSemaphore(2)
MAX_TEXT = 1024 * 1024 - 16384
FORMATS = {".txt", ".md", ".markdown", ".html", ".htm", ".docx", ".zip"}
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def uid():
    return uuid.uuid4().hex


def public_fetch(url, limit=MAX_IMAGE):
    """Resolve every redirect and connect to the checked IP, including TLS SNI."""
    for _ in range(5):
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            raise ImportFailure("unsafe_image_url", "图片或文章地址无效") from None
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username
            or parts.password
            or port not in {None, 80, 443}
        ):
            raise ImportFailure("unsafe_image_url", "仅允许公开 HTTP(S) 图片或文章地址")
        try:
            addresses = list(
                dict.fromkeys(
                    x[4][0]
                    for x in socket.getaddrinfo(
                        parts.hostname,
                        parts.port or (443 if parts.scheme == "https" else 80),
                        type=socket.SOCK_STREAM,
                    )
                )
            )
        except OSError:
            raise ImportFailure("source_unreachable", "来源域名暂不可访问") from None
        if not addresses or any(not ipaddress.ip_address(x).is_global for x in addresses):
            raise ImportFailure("unsafe_image_url", "不能访问本机或内网地址")
        connection = http.client.HTTPConnection(
            addresses[0], parts.port or (443 if parts.scheme == "https" else 80), timeout=15
        )
        try:
            connection.connect()
            if parts.scheme == "https":
                connection.sock = ssl.create_default_context().wrap_socket(
                    connection.sock, server_hostname=parts.hostname
                )
            connection.request(
                "GET",
                (parts.path or "/") + ("?" + parts.query if parts.query else ""),
                headers={
                    "Host": parts.netloc,
                    "User-Agent": "GleanArticleImporter/1.0",
                    "Accept": "*/*",
                    "Accept-Encoding": "identity",
                },
            )
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                location = response.getheader("Location")
                if not location:
                    raise ImportFailure("source_unreachable", "来源重定向无效")
                url = urljoin(url, location)
                continue
            if response.status != 200:
                raise ImportFailure("source_unreachable", "来源暂不可读取，请改用文件或图文粘贴")
            size = response.getheader("Content-Length")
            if size and int(size) > limit:
                raise ImportFailure("source_too_large", "来源文件超过大小限制", 413)
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise ImportFailure("source_too_large", "来源文件超过大小限制", 413)
            return raw, response.getheader("Content-Type", "").split(";")[0], url
        except (OSError, http.client.HTTPException, ValueError):
            raise ImportFailure(
                "source_unreachable", "来源暂不可读取，请重试或改用文件导入"
            ) from None
        finally:
            connection.close()
    raise ImportFailure("too_many_redirects", "来源重定向次数过多")


class Assets:
    def __init__(self, store):
        self.store = store
        self.root = store.path.parent / "document-assets"
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with store.connect() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS document_image_assets(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,sha256 TEXT NOT NULL,mime TEXT NOT NULL,filename TEXT NOT NULL,width INTEGER NOT NULL,height INTEGER NOT NULL,size INTEGER NOT NULL,created_at REAL NOT NULL,UNIQUE(owner_id,sha256))"""
            )

    def put(self, owner, raw, filename="image"):
        import fcntl

        directory = self.root / owner
        directory.mkdir(mode=0o700, exist_ok=True)
        with _IMAGE_DECODE_LOCK, (directory / ".upload-lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return self._put(owner, raw, filename)

    def _put(self, owner, raw, filename="image"):
        import time
        import warnings

        if not raw or len(raw) > MAX_IMAGE:
            raise ImportFailure("image_too_large", "请选择 10MB 以内的图片", 413)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(raw)) as image:
                    if image.format not in {"JPEG", "PNG", "WEBP", "GIF"}:
                        raise ImportFailure(
                            "unsupported_image_type", "支持 JPEG、PNG、WebP 和静态 GIF 图片", 415
                        )
                    width, height = image.size
                    fmt = image.format
                    if width * height > MAX_PIXELS:
                        raise ImportFailure(
                            "image_pixels_exceeded", "图片像素过大，请缩小后导入", 413
                        )
                    if getattr(image, "n_frames", 1) > 1:
                        raise ImportFailure(
                            "animated_image_unsupported", "请将动图转换为静态图片后导入", 415
                        )
                    image.verify()
                with Image.open(io.BytesIO(raw)) as decoded:
                    decoded.load()
                    width, height = ImageOps.exif_transpose(decoded).size
        except ImportFailure:
            raise
        except (
            OSError,
            UnidentifiedImageError,
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
            ValueError,
        ):
            raise ImportFailure("invalid_image", "图片文件无法解码") from None
        sha = digest(raw)
        with self.store.connect() as db:
            row = db.execute(
                "SELECT * FROM document_image_assets WHERE owner_id=? AND sha256=?", (owner, sha)
            ).fetchone()
            if row:
                return self.metadata(dict(row))
            used = db.execute(
                "SELECT COALESCE(SUM(size),0) FROM document_image_assets WHERE owner_id=?", (owner,)
            ).fetchone()[0]
            if used + len(raw) > 1024 * 1024 * 1024:
                raise ImportFailure("image_quota_exceeded", "图片存储已达账号上限", 413)
        directory = self.root / owner
        directory.mkdir(mode=0o700, exist_ok=True)
        path = directory / sha
        if not path.exists():
            fd, tmp = tempfile.mkstemp(prefix=".asset-", dir=directory)
            try:
                with os.fdopen(fd, "wb") as file:
                    file.write(raw)
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(tmp, path)
            finally:
                Path(tmp).unlink(missing_ok=True)
        self.preview(path)
        mime = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp", "GIF": "image/gif"}[
            fmt
        ]
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            used = db.execute(
                "SELECT COALESCE(SUM(size),0) FROM document_image_assets WHERE owner_id=?", (owner,)
            ).fetchone()[0]
            if used + len(raw) > 1024 * 1024 * 1024:
                raise ImportFailure("image_quota_exceeded", "图片存储已达账号上限", 413)
            db.execute(
                "INSERT OR IGNORE INTO document_image_assets(id,owner_id,sha256,mime,filename,width,height,size,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    uid(),
                    owner,
                    sha,
                    mime,
                    Path(filename).name[:256],
                    width,
                    height,
                    len(raw),
                    time.time(),
                ),
            )
            row = db.execute(
                "SELECT * FROM document_image_assets WHERE owner_id=? AND sha256=?", (owner, sha)
            ).fetchone()
        return self.metadata(dict(row))

    def metadata(self, row):
        return {
            k: row[k] for k in ["id", "sha256", "mime", "filename", "width", "height", "size"]
        } | {
            "url": "/api/asr/image-assets/" + row["id"],
            "api_url": "/api/knowledge/v1/images/" + row["id"],
            "preview_url": "/api/asr/image-assets/" + row["id"] + "?preview=true",
        }

    def preview(self, path):
        destination = Path(str(path) + ".preview.webp")
        if not destination.exists():
            with Image.open(path) as raw:
                picture = ImageOps.exif_transpose(raw).convert("RGBA")
                picture.thumbnail((1280, 1600))
                fd, tmp = tempfile.mkstemp(prefix=".preview-", dir=path.parent)
                try:
                    with os.fdopen(fd, "wb") as file:
                        picture.save(file, format="WEBP", quality=85)
                        file.flush()
                        os.fsync(file.fileno())
                    os.replace(tmp, destination)
                finally:
                    Path(tmp).unlink(missing_ok=True)
        return destination

    def get(self, owner, asset_id):
        with self.store.connect() as db:
            row = db.execute(
                "SELECT * FROM document_image_assets WHERE id=? AND owner_id=?", (asset_id, owner)
            ).fetchone()
        if not row:
            raise ImportFailure("image_not_found", "图片不可用", 404)
        row = dict(row)
        return row, self.root / owner / row["sha256"]

    def resolve(self, owner, source, files=None, base_url=None):
        if source.startswith("asset:"):
            row, _ = self.get(owner, source[6:])
            return self.metadata(row)
        if source.startswith("data:"):
            match = re.fullmatch(
                r"data:image/(?:png|jpeg|webp|gif);base64,([A-Za-z0-9+/=\s]+)", source
            )
            if not match or len(match[1]) > MAX_IMAGE * 1.4:
                raise ImportFailure("invalid_image", "图片编码或大小无效")
            try:
                raw = base64.b64decode(match[1], validate=True)
            except ValueError:
                raise ImportFailure("invalid_image", "图片编码无效") from None
            return self.put(owner, raw)
        if files is not None and not urlsplit(source).scheme:
            path = posixpath.normpath(
                unquote(source.split("#", 1)[0].split("?", 1)[0])
            ).removeprefix("./")
            if path.startswith("../") or path.startswith("/") or path not in files:
                raise ImportFailure("image_missing", "图片文件未找到，请将文稿与图片一起打包")
            return self.put(owner, files[path], PurePosixPath(path).name)
        target = urljoin(base_url, source) if base_url else source
        if not urlsplit(target).scheme:
            raise ImportFailure("image_missing", "相对路径图片需要随 ZIP 一起导入")
        raw, _, _ = public_fetch(target)
        return self.put(owner, raw, unquote(urlsplit(target).path).rsplit("/", 1)[-1] or "image")


ALLOWED = {
    "p",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "ul",
    "ol",
    "li",
    "blockquote",
    "pre",
    "code",
    "strong",
    "em",
    "s",
    "a",
    "br",
    "hr",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "figure",
    "figcaption",
    "span",
    "div",
    "sup",
    "sub",
}
VOID = {"img", "br", "hr", "meta", "link", "input", "source", "wbr"}
SKIP = {
    "script",
    "style",
    "iframe",
    "object",
    "embed",
    "form",
    "nav",
    "header",
    "footer",
    "noscript",
    "button",
    "svg",
    "canvas",
}


class TreeParser(HTMLParser):
    def __init__(self, resolve, existing=None):
        super().__init__(convert_charrefs=True)
        self.root = {"tag": "div", "id": uid(), "children": []}
        self.stack = [self.root]
        self.tags = ["div"]
        self.skip = []
        self.resolve = resolve
        self.images = []
        self.warnings = []
        self.existing = existing or {}

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if len(self.stack) > 64:
            raise ImportFailure("document_too_nested", "文稿嵌套层级过深，请简化格式")
        if self.skip:
            if tag not in VOID:
                self.skip.append(tag)
            return
        if tag in SKIP:
            if tag not in VOID:
                self.skip.append(tag)
            return
        if tag == "img":
            if len(self.images) >= MAX_IMAGES:
                raise ImportFailure("too_many_images", "单篇文稿最多 100 张图片", 413)
            source = attrs.get("data-src") or attrs.get("data-original") or attrs.get("src") or ""
            old = (
                self.existing.get(source.removeprefix("glean-image:"))
                if source.startswith("glean-image:")
                else None
            )
            image = {
                "type": "image",
                "id": old["id"]
                if old and not any(i["id"] == old["id"] for i in self.images)
                else uid(),
                "alt": attrs.get("alt", "")[:1000],
                "caption": attrs.get("title", "")[:1000],
                "original_src": "embedded-image" if source.startswith("data:") else source[:4096],
            }
            try:
                asset = old.get("asset") if old else self.resolve(source)
                if not asset:
                    raise ImportFailure("image_missing", "原图缺失")
                image.update(asset=asset, state="pending")
            except ImportFailure as exc:
                image.update(asset=None, state="failed", error=exc.code)
                self.warnings.append(
                    {"image_id": image["id"], "code": exc.code, "message": exc.message}
                )
            self.images.append(image)
            self.stack[-1]["children"].append(image)
            return
        node = {"tag": tag if tag in ALLOWED else "div", "id": uid(), "children": []}
        if tag == "a":
            href = attrs.get("href", "")
            node["href"] = href if url_host(href) else None
        if tag == "ol" and attrs.get("start", "").isdigit():
            node["start"] = int(attrs["start"])
        if tag in {"td", "th"}:
            for key in ("colspan", "rowspan"):
                if attrs.get(key, "").isdigit():
                    node[key] = min(int(attrs[key]), 100)
        self.stack[-1]["children"].append(node)
        if tag not in VOID:
            self.stack.append(node)
            self.tags.append(tag)

    def handle_endtag(self, tag):
        if self.skip:
            if tag in self.skip:
                while self.skip:
                    if self.skip.pop() == tag:
                        break
            return
        if tag in self.tags[1:]:
            index = len(self.tags) - 1 - self.tags[::-1].index(tag)
            self.stack = self.stack[:index]
            self.tags = self.tags[:index]

    def handle_data(self, data):
        if not self.skip and data:
            self.stack[-1]["children"].append({"type": "text", "text": data})


def markdown(nodes):
    def render(n):
        if n.get("type") == "text":
            return n["text"]
        if n.get("type") == "image":
            return (
                "!["
                + n.get("alt", "").replace("]", "\\]")
                + "](glean-image:"
                + n["id"]
                + (
                    (' "' + n.get("caption", "").replace('"', '\\"') + '"')
                    if n.get("caption")
                    else ""
                )
                + ")"
            )
        tag = n["tag"]
        text = "".join(render(c) for c in n.get("children", []))
        if tag in {"p", "div", "figure", "figcaption"}:
            return text + "\n\n"
        if re.fullmatch("h[1-6]", tag):
            return "\n" + "#" * int(tag[1]) + " " + text.strip() + "\n\n"
        if tag == "strong":
            return "**" + text + "**"
        if tag == "em":
            return "*" + text + "*"
        if tag == "s":
            return "~~" + text + "~~"
        if tag == "a":
            return (
                "[" + text + "](<" + n["href"].replace("<", "%3C").replace(">", "%3E") + ">)"
                if n.get("href")
                else text
            )
        if tag == "br":
            return "\n"
        if tag == "hr":
            return "\n---\n"
        if tag == "li":
            return "- " + text.strip() + "\n"
        if tag in {"ul", "ol"}:
            return "\n" + text + "\n"
        if tag == "blockquote":
            return "\n" + "".join("> " + line + "\n" for line in text.strip().splitlines()) + "\n"
        if tag == "pre":
            return "\n```\n" + text.rstrip() + "\n```\n\n"
        if tag == "code":
            return text if "\n" in text else "`" + text + "`"
        if tag in {"th", "td"}:
            return text.strip().replace("|", "\\|") + " | "
        if tag == "tr":
            return "| " + text + "\n"
        if tag == "thead":
            return (
                text
                + "| "
                + " --- | " * max(1, len(n.get("children", [{}])[0].get("children", [])))
                + "\n"
            )
        if tag == "table":
            return "\n" + text + "\n"
        return text

    return "".join(render(n) for n in nodes).strip()


def parse_content(text, resolve, *, html=False, existing=None):
    if len(text.encode()) > MAX_TEXT:
        raise ImportFailure("text_too_large", "正文超过处理上限", 413)
    if "\0" in text:
        raise ImportFailure("invalid_text", "正文含有非文本内容")
    rendered = (
        text if html else MarkdownIt("commonmark", {"html": False}).enable("table").render(text)
    )
    parser = TreeParser(resolve, existing)
    parser.feed(rendered)
    parser.close()
    blocks = normalize_article_links(
        [n for n in parser.root["children"] if n.get("type") != "text" or n.get("text", "").strip()]
    )
    body = markdown(blocks)
    if not body.strip():
        raise ImportFailure("empty_text", "文稿内容为空")
    return {
        "schema_version": 1,
        "blocks": blocks,
        "images": parser.images,
        "markdown": body,
        "warnings": parser.warnings,
    }


def archive_files(raw):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            infos = archive.infolist()
            if len(infos) > 5000 or sum(i.file_size for i in infos) > MAX_IMPORT:
                raise ImportFailure("archive_too_large", "解压内容超过限制", 413)
            files = {}
            for entry in infos:
                name = entry.filename.replace("\\", "/")
                if (
                    name.startswith("/")
                    or ".." in PurePosixPath(name).parts
                    or ((entry.external_attr >> 16) & 0o170000) == 0o120000
                ):
                    raise ImportFailure("unsafe_archive", "压缩包路径不安全")
                if entry.is_dir():
                    continue
                if entry.file_size > MAX_IMPORT or (
                    entry.compress_size
                    and entry.file_size > max(1024 * 1024, entry.compress_size * 200)
                ):
                    raise ImportFailure("unsafe_archive", "压缩包展开比例超过限制")
                if name in files:
                    raise ImportFailure("unsafe_archive", "压缩包包含重复路径")
                files[name] = archive.read(entry)
            return files
    except (zipfile.BadZipFile, RuntimeError):
        raise ImportFailure("invalid_archive", "文件无法解压") from None


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def docx_html(files):
    try:
        root = ET.fromstring(files["word/document.xml"])
        relationships = {
            n.attrib["Id"]: n.attrib.get("Target", "")
            for n in ET.fromstring(files.get("word/_rels/document.xml.rels", b"<Relationships/>"))
            if n.attrib.get("TargetMode") != "External"
        }
    except (KeyError, ValueError, ET.ParseError):
        raise ImportFailure("invalid_document", "Word 文档内容不可读取") from None

    def convert(node):
        tag = node.tag
        if tag == W + "t":
            return escape(node.text or "")
        if tag in {W + "br", W + "cr"}:
            return "<br>"
        if tag == A + "blip":
            target = relationships.get(node.attrib.get(R + "embed"))
            if not target:
                return '<img src="missing-word-image" alt="Word 图片">'
            name = posixpath.normpath(posixpath.join("word", target))
            return '<img src="' + escape(name, quote=True) + '" alt="Word 图片">'
        content = "".join(convert(c) for c in node)
        if tag == W + "p":
            style = node.find("./" + W + "pPr/" + W + "pStyle")
            value = style.attrib.get(W + "val", "") if style is not None else ""
            heading = re.search(r"(?:Heading|标题)([1-6])", value, re.I)
            wrapper = "h" + heading[1] if heading else "p"
            return "<" + wrapper + ">" + content + "</" + wrapper + ">"
        wrappers = {W + "tbl": "table", W + "tr": "tr", W + "tc": "td"}
        if tag in wrappers:
            return "<" + wrappers[tag] + ">" + content + "</" + wrappers[tag] + ">"
        return content

    return convert(root)


def parse_file(raw, filename, assets, owner, *, bundled_only=False):
    suffix = Path(filename).suffix.lower()
    if suffix not in FORMATS:
        raise ImportFailure(
            "unsupported_document_type", "支持 TXT、Markdown、HTML、DOCX 和图文 ZIP", 415
        )
    if len(raw) > MAX_IMPORT:
        raise ImportFailure("file_too_large", "请选择 100MB 以内的文稿", 413)
    files = None
    base = None
    html = False
    if suffix in {".zip", ".docx"}:
        files = archive_files(raw)
        if suffix == ".docx":
            text = docx_html(files)
            html = True
        else:
            candidates = [
                name
                for name in files
                if Path(name).suffix.lower() in {".md", ".markdown", ".html", ".htm"}
                and not name.startswith("__MACOSX/")
            ]
            if len(candidates) != 1:
                raise ImportFailure(
                    "ambiguous_document", "图文 ZIP 请包含一份 Markdown 或 HTML 正文"
                )
            name = candidates[0]
            base = posixpath.dirname(name)
            try:
                text = files[name].decode("utf-8-sig")
            except UnicodeDecodeError:
                raise ImportFailure("invalid_text_encoding", "请使用 UTF-8 编码") from None
            html = Path(name).suffix.lower() in {".html", ".htm"}
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ImportFailure("invalid_text_encoding", "请使用 UTF-8 编码") from None
        html = suffix in {".html", ".htm"}

    def resolve(src):
        if bundled_only and (urlsplit(src).scheme or urlsplit(src).netloc):
            raise ImportFailure("image_not_bundled", "请将所有原图打包到图文 ZIP 中")
        if files is not None and base and not urlsplit(src).scheme:
            src = posixpath.join(base, src)
        return assets.resolve(owner, src, files)

    document = parse_content(text, resolve, html=html)
    if suffix == ".docx":
        document["warnings"].append(
            {
                "image_id": "",
                "code": "word_reading_order",
                "message": "Word 按正文阅读顺序导入；浮动排版转换为原段落位置，请核对预览。",
            }
        )
    return document
