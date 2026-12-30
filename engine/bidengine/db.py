from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from pathlib import Path
from typing import Iterator

import pymysql
from pymysql.cursors import DictCursor

from .config import ENGINE_DIR, settings


MIGRATIONS_DIR = ENGINE_DIR / "migrations"


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds") + "Z"
    return value


def connect(with_database: bool = True):
    kw = dict(
        host=settings.database.host,
        port=settings.database.port,
        user=settings.database.user,
        password=settings.database.password,
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=False,
        connect_timeout=6,
        read_timeout=90,
        write_timeout=90,
    )
    if with_database:
        kw["database"] = settings.database.name
    return pymysql.connect(**kw)


def init_database() -> None:
    name = settings.database.name
    if not name or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_" for c in name):
        raise ValueError("BIDDOC_DB_NAME 只允许字母、数字与下划线")
    conn = connect(with_database=False)
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{name}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        conn.commit()
    finally:
        conn.close()

    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "CREATE TABLE IF NOT EXISTS bp_schema_migrations ("
                "version VARCHAR(120) NOT NULL PRIMARY KEY,"
                "checksum CHAR(64) NOT NULL,"
                "applied_at DATETIME NOT NULL"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
            )
            conn.commit()
            applied = {}
            cur.execute("SELECT version,checksum FROM bp_schema_migrations")
            for row in cur.fetchall():
                applied[row["version"]] = row["checksum"]
            for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
                content = path.read_text(encoding="utf-8")
                digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
                version = path.stem
                if version in applied:
                    if applied[version] != digest:
                        raise RuntimeError(
                            f"数据库迁移 {version} 的校验和发生变化；已应用的迁移不可改写"
                        )
                    continue
                for statement in content.split(";"):
                    if statement.strip():
                        cur.execute(statement)
                cur.execute(
                    "INSERT INTO bp_schema_migrations(version,checksum,applied_at) VALUES(%s,%s,%s)",
                    (version, digest, utcnow()),
                )
                conn.commit()
    finally:
        conn.close()
    # M23：规则策略模板默认库。种子有独立标记，项目里删除/修改模板后重启不会反复覆盖。
    from .policy_library import seed_builtin_policy_templates
    seed_builtin_policy_templates()
    settings.data_root.mkdir(parents=True, exist_ok=True)


@contextmanager
def transaction() -> Iterator:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def cursor(commit: bool = False) -> Iterator:
    conn = connect()
    try:
        with conn.cursor() as cur:
            yield cur
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def event(conn, project_id: int, event_type: str, message: str, payload: str | None = None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO bp_events(project_id,event_type,message,payload,created_at) "
            "VALUES(%s,%s,%s,%s,%s)",
            (project_id, event_type, message[:500], payload, utcnow()),
        )


def bump_project(conn, project_id: int, stage: str | None = None) -> None:
    if stage:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE bp_projects SET stage=%s, updated_at=%s WHERE id=%s",
                (stage, utcnow(), project_id),
            )
    else:
        with conn.cursor() as cur:
            cur.execute("UPDATE bp_projects SET updated_at=%s WHERE id=%s", (utcnow(), project_id))
