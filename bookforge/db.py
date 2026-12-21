# -*- coding: utf-8 -*-
"""SQLite 访问层（WAL，每次操作一个短连接）。"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterable

from . import config

SCHEMA = """
Create Table If Not Exists books (
  id            TEXT Primary Key,
  slug          TEXT Unique Not Null,
  title         TEXT Not Null,
  source_path   TEXT Not Null,
  filename      TEXT Not Null,
  pages         INTEGER,
  size_bytes    INTEGER,
  sha256        TEXT,
  page_w_pt     REAL,
  page_h_pt     REAL,
  kind          TEXT,
  origin_path   TEXT,            -- 文件夹导入时记录的用户原文件绝对路径（回写目标）
  writeback_json TEXT,           -- {"enabled":true,"mode":"new|replace","suffix":"_数字化"}
  writeback_result TEXT,         -- 最近一次回写结果 {"ok","target","mode","at","error"}
  created_at    TEXT Not Null,
  updated_at    TEXT Not Null
);
Create Table If Not Exists jobs (
  id          TEXT Primary Key,
  book_id     TEXT Not Null,
  type        TEXT Not Null,
  status      TEXT Not Null,
  params_json TEXT Not Null Default '{}',
  stage       TEXT,
  progress    REAL Not Null Default 0,
  eta_seconds INTEGER,
  error       TEXT,
  log_path    TEXT,
  queue_order INTEGER,
  created_at  TEXT Not Null,
  started_at  TEXT,
  finished_at TEXT
);
Create Table If Not Exists chunks (
  book_id   TEXT Not Null,
  idx       INTEGER Not Null,
  page_from INTEGER Not Null,
  page_to   INTEGER Not Null,
  status    TEXT Not Null Default 'pending',
  zip_path  TEXT,
  duration_s REAL,
  error     TEXT,
  Primary Key (book_id, idx)
);
Create Table If Not Exists settings (
  key TEXT Primary Key,
  value TEXT Not Null
);
Create Index If Not Exists idx_jobs_book ON jobs(book_id, created_at);
Create Table If Not Exists recipes (
  id          TEXT Primary Key,
  name        TEXT Not Null,
  description TEXT,
  config_json TEXT Not Null,
  version     INTEGER Not Null Default 1,
  created_at  TEXT Not Null,
  updated_at  TEXT Not Null
);
Create Table If Not Exists batches (
  id             TEXT Primary Key,
  name           TEXT,
  type           TEXT Not Null,
  recipe_id      TEXT,
  recipe_name    TEXT,
  recipe_version INTEGER,
  config_json    TEXT,
  created_at     TEXT Not Null
);
Create Table If Not Exists ai_vectors (
  book_id    TEXT Not Null,
  idx        INTEGER Not Null,
  page       INTEGER,
  text       TEXT Not Null,
  dim        INTEGER Not Null,
  vec        BLOB Not Null,
  model      TEXT,
  created_at TEXT Not Null,
  Primary Key (book_id, idx)
);
"""


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


@contextmanager
def connect():
    config.ensure_dirs()
    con = sqlite3.connect(str(config.DB_PATH), timeout=30)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA foreign_keys=ON")
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def init_db() -> None:
    with connect() as con:
        con.executescript(SCHEMA)
        # 轻量迁移：老库补 queue_order 列
        cols = [r[1] for r in con.execute("PRAGMA table_info(jobs)").fetchall()]
        if "queue_order" not in cols:
            con.execute("Alter Table jobs Add Column queue_order INTEGER")
        if "ai_diag" not in cols:
            con.execute("Alter Table jobs Add Column ai_diag TEXT")
        if "batch_id" not in cols:
            con.execute("Alter Table jobs Add Column batch_id TEXT")
        bcols = [r[1] for r in con.execute("PRAGMA table_info(books)").fetchall()]
        for col in ("origin_path", "writeback_json", "writeback_result", "ai_meta", "ai_disabled", "recipe_id"):
            if col not in bcols:
                con.execute(f"Alter Table books Add Column {col} TEXT")


def rows(sql: str, args: Iterable[Any] = ()) -> list[dict]:
    with connect() as con:
        cur = con.execute(sql, tuple(args))
        return [dict(r) for r in cur.fetchall()]


def row(sql: str, args: Iterable[Any] = ()) -> dict | None:
    r = rows(sql, args)
    return r[0] if r else None


def run(sql: str, args: Iterable[Any] = ()) -> int:
    with connect() as con:
        cur = con.execute(sql, tuple(args))
        return cur.rowcount


def get_setting(key: str, default: Any = None) -> Any:
    import json

    r = row("Select value From settings Where key=?", (key,))
    if not r:
        return default
    try:
        return json.loads(r["value"])
    except Exception:
        return default


def set_setting(key: str, value: Any) -> None:
    import json

    with connect() as con:
        con.execute(
            "Insert Into settings(key, value) Values(?, ?) On Conflict(key) Do Update Set value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )