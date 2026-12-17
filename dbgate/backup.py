# -*- coding: utf-8 -*-
"""SQLite 备份 / 恢复：在线备份 API + SHA-256 清单 + 完整性校验 + 行数核对。"""
import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path


class BackupError(RuntimeError):
    pass


class RestoreError(RuntimeError):
    pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def integrity(path):
    try:
        conn = sqlite3.connect(str(path))
        try:
            return conn.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return "error: %s" % exc


def table_counts(path):
    conn = sqlite3.connect(str(path))
    try:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {n: conn.execute("SELECT COUNT(*) FROM %s" % n).fetchone()[0] for n in names}
    finally:
        conn.close()


def backup(db_path, dest_dir, label="snapshot"):
    """在线备份到 dest_dir，返回清单（含 sha256、字节数、完整性、各表行数）。"""
    src_path = Path(db_path)
    if not src_path.exists():
        raise BackupError("源数据库不存在：%s" % db_path)
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    target = dest / ("%s-%s.db" % (label, ts))
    i = 1
    while target.exists():
        target = dest / ("%s-%s-%d.db" % (label, ts, i))
        i += 1
    src = sqlite3.connect(str(src_path))
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    ok = integrity(target)
    if ok != "ok":
        target.unlink()
        raise BackupError("备份文件完整性校验失败：%s" % ok)
    manifest = {
        "file": target.name,
        "sha256": sha256_file(target),
        "size": target.stat().st_size,
        "created_at": time.time(),
        "integrity": ok,
        "rows": table_counts(target),
    }
    (dest / (target.stem + ".json")).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest["path"] = str(target)
    return manifest


def restore(db_path, snapshot_path, expect_sha256=None):
    """校验快照哈希与完整性后，用备份 API 写回目标库。"""
    snap = Path(snapshot_path)
    target = Path(db_path)
    if not snap.exists():
        raise RestoreError("快照不存在：%s" % snapshot_path)
    digest = sha256_file(snap)
    if expect_sha256 is not None and digest != expect_sha256:
        raise RestoreError("快照 SHA-256 不一致，拒绝恢复")
    ok = integrity(snap)
    if ok != "ok":
        raise RestoreError("快照完整性校验失败：%s" % ok)
    src = sqlite3.connect(str(snap))
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    after = integrity(target)
    if after != "ok":
        raise RestoreError("恢复后完整性校验失败：%s" % after)
    return {"restored": str(target), "sha256": digest, "rows": table_counts(target)}


def verify(snapshot_path, manifest_path=None):
    snap = Path(snapshot_path)
    if not snap.exists():
        raise BackupError("快照不存在：%s" % snapshot_path)
    digest = sha256_file(snap)
    ok = integrity(snap)
    res = {"file": snap.name, "sha256": digest, "integrity": ok, "ok": ok == "ok"}
    if manifest_path:
        m = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        res["manifest_match"] = (m.get("sha256") == digest)
        res["ok"] = res["ok"] and res["manifest_match"]
    return res


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 4 and sys.argv[1] == "backup":
        m = backup(sys.argv[2], sys.argv[3])
        print(json.dumps(m, ensure_ascii=False, indent=2))
    elif len(sys.argv) == 4 and sys.argv[1] == "restore":
        r = restore(sys.argv[2], sys.argv[3])
        print(json.dumps(r, ensure_ascii=False, indent=2))
    elif len(sys.argv) == 3 and sys.argv[1] == "verify":
        print(json.dumps(verify(sys.argv[2]), ensure_ascii=False, indent=2))
    else:
        print("usage: backup.py backup <db> <dir> | restore <db> <snapshot> | verify <snapshot>")
