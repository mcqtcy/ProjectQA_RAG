# -*- coding: utf-8 -*-
"""按文件名顺序应用 SQL 迁移，记录校验和；已应用的跳过，文件被改过则报错。"""
import hashlib
import os
import sqlite3
import time
from pathlib import Path

MIGRATIONS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "migrations")


class MigrationError(RuntimeError):
    pass


def _q(s):
    return "'" + s.replace("'", "''") + "'"


def ensure_migration_table(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version TEXT PRIMARY KEY, checksum TEXT NOT NULL, applied_at REAL NOT NULL)"
    )


def apply_migrations(conn, migrations_dir=None):
    """返回本次新应用的迁移文件名列表。"""
    d = Path(migrations_dir or MIGRATIONS_DIR)
    ensure_migration_table(conn)
    applied = []
    for f in sorted(d.glob("*.sql")):
        sql = f.read_text(encoding="utf-8")
        checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
        row = conn.execute(
            "SELECT checksum FROM schema_migrations WHERE version=?", (f.name,)
        ).fetchone()
        if row is not None:
            if row[0] != checksum:
                raise MigrationError(
                    "%s 校验和不一致：文件已被修改，已应用的迁移不能改" % f.name
                )
            continue
        script = (
            "BEGIN IMMEDIATE;\n"
            + sql
            + "\nINSERT INTO schema_migrations(version, checksum, applied_at) VALUES ("
            + _q(f.name)
            + ", "
            + _q(checksum)
            + ", "
            + repr(time.time())
            + ");\nCOMMIT;"
        )
        try:
            conn.executescript(script)
        except sqlite3.Error as exc:
            try:
                if conn.in_transaction:
                    conn.rollback()
            except sqlite3.Error:
                pass
            raise MigrationError("%s 执行失败，已回滚：%s" % (f.name, exc)) from exc
        applied.append(f.name)
    return applied


def current_version(conn):
    ensure_migration_table(conn)
    rows = conn.execute(
        "SELECT version FROM schema_migrations ORDER BY version"
    ).fetchall()
    return [r[0] for r in rows]
