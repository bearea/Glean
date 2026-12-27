"""Convert bare article URLs to labeled Markdown links without touching the source file."""

import re
from urllib.parse import urlsplit

BARE_URL = re.compile(r"https?://[^\s<>\"“”‘’。，；、！？：〈〉【】《》（）]+", re.I)
IMAGE_SOURCE = re.compile(r"(?:原图|图片|配图)(?:来源|地址|链接)\s*[:：]\s*$")
ARTICLE_SOURCE = re.compile(r"(?:原文|文章)(?:来源|地址|链接)\s*[:：]\s*$")


def url_host(url):
    try:
        parsed = urlsplit(url)
        if parsed.scheme in {"http", "https"}:
            return parsed.hostname
    except ValueError:
        pass
    return None


def link_label(url, prefix=""):
    if IMAGE_SOURCE.search(prefix):
        return "打开原图"
    if ARTICLE_SOURCE.search(prefix):
        return "查看原文"
    return url_host(url) or "查看链接"


def node_text(node):
    if node.get("type") == "text":
        return node["text"]
    return "".join(map(node_text, node.get("children", [])))


def normalize_article_links(nodes):
    result = []
    prefix = ""
    for node in nodes:
        if node.get("type") == "text":
            text = node["text"]
            offset = 0
            for match in BARE_URL.finditer(text):
                href = match[0].rstrip(".,;!?:")
                unmatched = {
                    ")": href.count(")") - href.count("("),
                    "]": href.count("]") - href.count("["),
                }
                end = len(href)
                while end and unmatched.get(href[end - 1], 0) > 0:
                    unmatched[href[end - 1]] -= 1
                    end -= 1
                href = href[:end]
                if not url_host(href):
                    continue
                before = text[offset : match.start()]
                if before:
                    result.append({"type": "text", "text": before})
                label = link_label(href, prefix + text[max(0, match.start() - 120) : match.start()])
                result.append(
                    {"tag": "a", "href": href, "children": [{"type": "text", "text": label}]}
                )
                offset = match.start() + len(href)
            if offset < len(text):
                result.append({"type": "text", "text": text[offset:]})
        elif node.get("tag") == "a":
            href = node.get("href")
            if href and BARE_URL.fullmatch(node_text(node).strip()):
                node = dict(node, children=[{"type": "text", "text": link_label(href, prefix)}])
            result.append(node)
        elif node.get("tag") in {"pre", "code"} or "children" not in node:
            result.append(node)
        else:
            result.append(dict(node, children=normalize_article_links(node["children"])))
        prefix = (prefix + node_text(node))[-120:]
    return result
