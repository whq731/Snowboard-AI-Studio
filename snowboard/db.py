"""SQLite 目录：schema、迁移与连接管理（DESIGN.md §5）。

约定：
- 外键开启，事务写入（调用方 ``with conn:``），迁移版本化（schema_migrations）。
- 原始归档 JSON 永远保留在 ``raw_path`` 指向的文件里，数据库只是可重建的索引。
- 时间列统一存 UTC ISO 文本（``...Z``，秒级）+ 本地偏移文本；毫秒量用 *_ms 整数。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1

_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS snow_day (
    date TEXT PRIMARY KEY,
    timezone TEXT NOT NULL,
    source TEXT,
    fetched_at TEXT,
    raw_path TEXT NOT NULL,
    raw_sha256 TEXT,
    run_count INTEGER,
    report_json TEXT
);

CREATE TABLE IF NOT EXISTS run (
    run_id TEXT PRIMARY KEY,
    day_id TEXT NOT NULL REFERENCES snow_day(date) ON DELETE CASCADE,
    run_index INTEGER NOT NULL,
    start_utc TEXT NOT NULL,
    start_local TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    iq INTEGER,
    score_version TEXT,
    metrics_json TEXT NOT NULL,
    raw_path TEXT,
    has_detail INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_run_day ON run(day_id, run_index);

CREATE TABLE IF NOT EXISTS segment (
    run_id TEXT NOT NULL REFERENCES run(run_id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    start_utc TEXT NOT NULL,
    start_local TEXT NOT NULL,
    end_utc_inferred TEXT NOT NULL,
    end_local_inferred TEXT NOT NULL,
    boundary_source TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    diagnosis_json TEXT,
    highlight_json TEXT,
    PRIMARY KEY (run_id, idx)
);

CREATE TABLE IF NOT EXISTS asset (
    asset_id TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    fingerprint TEXT,
    kind TEXT NOT NULL,
    start_utc TEXT,
    start_local TEXT,
    tz_source TEXT,
    start_source TEXT NOT NULL,
    uncertainty_ms INTEGER,
    duration_ms INTEGER,
    fps REAL,
    width INTEGER,
    height INTEGER,
    projection TEXT,
    probe_json TEXT,
    indexed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS asset_mapping (
    source_id TEXT NOT NULL,
    derivative_id TEXT NOT NULL,
    source_in_ms INTEGER,
    source_out_ms INTEGER,
    derivative_origin_ms INTEGER,
    rate REAL DEFAULT 1.0,
    mapping_status TEXT NOT NULL,
    evidence_json TEXT,
    PRIMARY KEY (source_id, derivative_id)
);

CREATE TABLE IF NOT EXISTS calibration (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device TEXT NOT NULL DEFAULT 'default',
    session TEXT NOT NULL,
    anchor_pairs_json TEXT NOT NULL,
    offset_ms REAL NOT NULL,
    drift REAL NOT NULL DEFAULT 0.0,
    residual_ms REAL,
    confidence TEXT NOT NULL,
    ref_camera_utc TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_calibration_session ON calibration(session, version);

CREATE TABLE IF NOT EXISTS candidate (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    segment_key TEXT NOT NULL,
    asset_id TEXT,
    in_ms INTEGER NOT NULL,
    out_ms INTEGER NOT NULL,
    purpose TEXT NOT NULL,
    score REAL,
    evidence_json TEXT,
    status TEXT NOT NULL DEFAULT 'pending'
);

CREATE TABLE IF NOT EXISTS project (
    id TEXT PRIMARY KEY,
    date TEXT NOT NULL,
    preset TEXT NOT NULL,
    edl_path TEXT NOT NULL,
    input_hash TEXT,
    state TEXT NOT NULL,
    progress REAL NOT NULL DEFAULT 0.0,
    error TEXT,
    output_paths_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS job (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES project(id) ON DELETE CASCADE,
    state TEXT NOT NULL,
    progress REAL NOT NULL DEFAULT 0.0,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    """打开（必要时创建）数据库并开启外键约束。"""
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_schema_version(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    if not row:
        return 0
    got = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
    return int(got["v"] or 0) if got else 0


def init_db(conn: sqlite3.Connection, now_iso: str | None = None) -> int:
    """建表并记录迁移版本；可重复调用（幂等）。返回当前 schema 版本。"""
    with conn:
        conn.executescript(_SCHEMA_V1)
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
            (SCHEMA_VERSION, now_iso or "1970-01-01T00:00:00Z"),
        )
    return get_schema_version(conn)
