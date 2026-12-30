from __future__ import annotations

import hashlib
import re
from pathlib import Path


CLAUSE_RE = re.compile(
    r"^\s*(\d+(?:\.\d+){1,8})(?![\d.％%])[\s　、.．)]*\s*(.+)$"
)
HEADING_RE = re.compile(r"^\s*(\d+(?:\.\d+){0,8})[\s　]+[、.．)]?\s*(.{1,100})$")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compact_ws(text: str) -> str:
    return re.sub(r"[ \t\r\f\v]+", " ", text or "").strip()


def parse_clause(text: str):
    text = compact_ws(text)
    match = CLAUSE_RE.match(text)
    if not match:
        return None
    number, body = match.groups()
    return number, body.strip()


def safe_filename(name: str) -> str:
    base = Path(name or "未命名文件").name
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .")
    return base[:180] or "未命名文件"


def clip(text: str, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[:limit] + "\n…（已截断）"
