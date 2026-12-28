"""Pack a reviewed Markdown document and explicit local images without network access."""

import argparse
import json
import re
import sys
from pathlib import Path
from zipfile import ZipFile, ZipInfo

from cli_language import label

IMAGE = re.compile(r'!\[[^\]\n]*\]\((images/[\w.-]+\.(?:png|jpe?g|webp))(?: "[^"\n]*")?\)', re.I)
LIMIT = 20 * 1024 * 1024


def pack(note, target):
    if (
        note.is_symlink()
        or note.suffix.lower() != ".md"
        or not note.is_file()
        or note.stat().st_size > 1024 * 1024
    ):
        raise ValueError("invalid_markdown")
    body = note.read_text(encoding="utf-8-sig")
    refs = IMAGE.findall(body)
    if (
        not refs
        or len(refs) > 50
        or body.count("![") != len(refs)
        or re.search(r"<\s*(img|picture|source|svg)\b", body, re.I)
    ):
        raise ValueError("expected_local_images_in_images_directory")
    files = {"document.md": body.encode()}
    size = len(files["document.md"])
    for name in dict.fromkeys(refs):
        path = note.parent / name
        if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
            raise ValueError("missing_or_unsafe_image")
        with path.open("rb") as f:
            data = f.read(LIMIT - size + 1)
        size += len(data)
        if size > LIMIT:
            raise ValueError("bundle_too_large")
        suffix = path.suffix.lower()
        ok = {
            ".png": data.startswith(b"\x89PNG\r\n\x1a\n"),
            ".webp": data[:4] == b"RIFF" and data[8:12] == b"WEBP",
        }.get(suffix, data.startswith(b"\xff\xd8\xff"))
        if not ok:
            raise ValueError("invalid_image_header")
        files[name] = data
    if target.suffix.lower() != ".zip":
        raise ValueError("expected_zip_output")
    with target.open("xb") as stream, ZipFile(stream, "w") as archive:
        for name, data in files.items():
            archive.writestr(ZipInfo(name), data)
    return {"references": len(refs), "images": list(files)[1:], "bytes": size}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=label(
            "Pack Markdown and images locally. No upload.", "在本地打包正文与配图，不上传。"
        )
    )
    parser.add_argument("note", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(pack(args.note, args.target), ensure_ascii=False))
    except (OSError, UnicodeError):
        sys.exit("check_files_and_choose_a_new_output_path")
    except ValueError as error:
        sys.exit(str(error))
