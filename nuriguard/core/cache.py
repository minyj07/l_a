"""간단한 SQLite 기반 키-값 캐시 (OCR/sLLM 결과 재사용으로 재검사 시간 단축)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


def make_key(*parts: Any) -> str:
    h = hashlib.sha1()
    for part in parts:
        if isinstance(part, bytes):
            h.update(part)
        else:
            h.update(str(part).encode("utf-8", "surrogatepass"))
        h.update(b"\x1f")
    return h.hexdigest()


class KVCache:
    def __init__(self, path: Path | str, enabled: bool = True) -> None:
        self.path = Path(path)
        self.enabled = enabled
        self._local = threading.local()
        self._lock = threading.Lock()
        self._ok = False
        if enabled:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                conn = self._conn()
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS kv (ns TEXT, k TEXT, v TEXT, ts REAL, PRIMARY KEY(ns, k))"
                )
                conn.commit()
                self._ok = True
            except sqlite3.Error:
                self._ok = False

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.path), timeout=5, check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn
        return conn

    def get(self, ns: str, key: str, max_age_sec: float | None = None) -> Any:
        if not (self.enabled and self._ok):
            return None
        try:
            row = self._conn().execute("SELECT v, ts FROM kv WHERE ns=? AND k=?", (ns, key)).fetchone()
        except sqlite3.Error:
            return None
        if not row:
            return None
        value, ts = row
        if max_age_sec is not None and time.time() - ts > max_age_sec:
            return None
        try:
            return json.loads(value)
        except ValueError:
            return None

    def set(self, ns: str, key: str, value: Any) -> None:
        if not (self.enabled and self._ok):
            return
        try:
            data = json.dumps(value, ensure_ascii=False)
            with self._lock:
                conn = self._conn()
                conn.execute(
                    "INSERT OR REPLACE INTO kv (ns, k, v, ts) VALUES (?, ?, ?, ?)", (ns, key, data, time.time())
                )
                conn.commit()
        except (sqlite3.Error, TypeError, ValueError):
            pass

    def clear(self, ns: str | None = None) -> None:
        if not (self.enabled and self._ok):
            return
        with self._lock:
            conn = self._conn()
            if ns:
                conn.execute("DELETE FROM kv WHERE ns=?", (ns,))
            else:
                conn.execute("DELETE FROM kv")
            conn.commit()

    def prune(self, max_age_days: float) -> None:
        if not (self.enabled and self._ok):
            return
        cutoff = time.time() - max_age_days * 86400
        with self._lock:
            conn = self._conn()
            conn.execute("DELETE FROM kv WHERE ts < ?", (cutoff,))
            conn.commit()

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
            self._local.conn = None
