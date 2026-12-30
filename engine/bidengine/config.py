from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any


ENGINE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = ENGINE_DIR.parent


@dataclass(frozen=True)
class DatabaseConfig:
    host: str
    port: int
    user: str
    password: str
    name: str


@dataclass(frozen=True)
class Settings:
    database: DatabaseConfig
    data_root: Path
    max_upload_bytes: int = 500 * 1024 * 1024
    internal_token: str = "dev-bid-doc-local-token"


def _load_file() -> dict[str, Any]:
    path = Path(os.environ.get("BIDDOC_CONFIG", ENGINE_DIR / "config.local.json"))
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_settings() -> Settings:
    raw = _load_file()
    db = dict(raw.get("database") or {})
    db.update(
        {
            "host": os.environ.get("BIDDOC_DB_HOST", db.get("host", "127.0.0.1")),
            "port": int(os.environ.get("BIDDOC_DB_PORT", db.get("port", 3306))),
            "user": os.environ.get("BIDDOC_DB_USER", db.get("user", "root")),
            "password": os.environ.get("BIDDOC_DB_PASSWORD", db.get("password", "")),
            "name": os.environ.get("BIDDOC_DB_NAME", db.get("name", "bid_doc")),
        }
    )
    data_root = Path(
        os.environ.get("BIDDOC_DATA_ROOT") or raw.get("dataRoot") or (REPO_DIR / "data")
    ).resolve()
    configured_limit = raw.get("maxUploadBytes", 500 * 1024 * 1024)
    env_limit = os.environ.get("BIDDOC_MAX_UPLOAD_MB")
    if env_limit:
        configured_limit = int(float(env_limit) * 1024 * 1024)
    return Settings(
        database=DatabaseConfig(**db),
        data_root=data_root,
        max_upload_bytes=int(configured_limit),
        internal_token=str(os.environ.get("BIDDOC_INTERNAL_TOKEN") or raw.get("internalToken") or "dev-bid-doc-local-token"),
    )


settings = load_settings()
