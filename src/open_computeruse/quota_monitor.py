"""P3-B quota pool store, alert hysteresis, circuit breaker, daily usage and governance (§5.3.2).

Strict rules:
- All schema tables match §3.3.2 DDL exactly; no legacy table is altered.
- ``pool_key`` uses a local random HMAC salt (never persisted in DB, never returned via API).
- Incremental sources (codex_jsonl, claude_jsonl) ADD on conflict; snapshot sources
  (obsidian_prism_cache, opencode_db) OVERWRITE on conflict.
- Daily usage aggregation skips ``model='__all__'`` when model-level rows exist for
  the same ``(day, source, home_key_hash)``.
- Estimated samples (``is_estimated=1``) NEVER trigger hard exhaustion or circuit open.
- Cloud quota queries and AG cross-HOME spawn redirect default to OFF.
- MCP ``agent_quota`` output strips all ``home_path_resolved`` / local paths / salt.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

QUOTA_SCHEMA_COMPONENT = "p3b"
QUOTA_SCHEMA_VERSION = 4

LOCK_GLOBAL_COLLECTOR = "global_quota_collector"
DEFAULT_LEASE_S = 30.0
DEFAULT_COLLECT_INTERVAL_S = 60.0
MANUAL_COLLECT_MIN_INTERVAL_S = 15.0
DEFAULT_SOFT_REROUTE_THRESHOLD_PCT = 10.0

WINDOW_NATURAL_STALE_SECONDS: dict[str, float] = {
    "direct_file": 1800.0,
    "direct_local_rpc": 600.0,
    "direct_oauth_api": 1800.0,
    "wrapper_ratelimit": 1800.0,
}

QUOTA_SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS quota_pools (
    pool_key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    identity_basis TEXT NOT NULL DEFAULT 'home_dir_assumed'
        CHECK (identity_basis IN ('account_id', 'email_hash', 'home_dir_assumed', 'manual_merged')),
    exhausted INTEGER NOT NULL DEFAULT 0,
    exhausted_reason TEXT NOT NULL DEFAULT '',
    exhausted_since REAL,
    circuit_open_until REAL,
    circuit_failures INTEGER NOT NULL DEFAULT 0,
    half_open_inflight INTEGER NOT NULL DEFAULT 0,
    half_open_probe_msg_id TEXT NOT NULL DEFAULT '',
    half_open_probe_member_key TEXT NOT NULL DEFAULT '',
    half_open_probe_started_at REAL,
    half_open_probe_lease_until REAL,
    manual_disabled INTEGER NOT NULL DEFAULT 0,
    manual_override_until REAL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS instance_quota (
    member_key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    profile_fingerprint TEXT NOT NULL DEFAULT '',
    pool_key TEXT NOT NULL DEFAULT '',
    manual_pool_key TEXT NOT NULL DEFAULT '',
    home_path_resolved TEXT NOT NULL DEFAULT '',
    home_source TEXT NOT NULL DEFAULT '',
    collector_kind TEXT NOT NULL DEFAULT 'unsupported',
    capability TEXT NOT NULL DEFAULT 'unsupported_kind'
        CHECK (capability IN ('direct_remaining', 'direct_when_observed', 'consumption_only', 'unsupported_kind', 'not_logged_in')),
    allow_dispatch_spawn INTEGER NOT NULL DEFAULT 0,
    last_collect_at REAL,
    collect_status TEXT NOT NULL DEFAULT 'pending_observation'
        CHECK (collect_status IN ('ok', 'stale', 'ls_not_running', 'not_logged_in', 'pending_observation', 'oauth_token_expired', 'oauth_error', 'local_quota_unsupported', 'unsupported', 'error')),
    collect_message TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inst_quota_pool ON instance_quota(pool_key);

CREATE TABLE IF NOT EXISTS quota_windows (
    pool_key TEXT NOT NULL,
    window_key TEXT NOT NULL,
    remaining_pct REAL,
    remaining_amount REAL,
    resets_at REAL,
    reset_window_minutes INTEGER,
    is_estimated INTEGER NOT NULL DEFAULT 0 CHECK (is_estimated IN (0, 1)),
    estimate_basis TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'direct_file'
        CHECK (source IN ('direct_file', 'direct_local_rpc', 'direct_oauth_api', 'wrapper_ratelimit', 'runtime_429', 'estimated_budget')),
    confidence TEXT NOT NULL DEFAULT 'medium' CHECK (confidence IN ('high', 'medium', 'low')),
    observed_at REAL NOT NULL DEFAULT 0,
    sampled_at REAL NOT NULL DEFAULT 0,
    stale INTEGER NOT NULL DEFAULT 0,
    exhausted INTEGER NOT NULL DEFAULT 0,
    meta_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (pool_key, window_key)
);

CREATE TABLE IF NOT EXISTS quota_daily_usage (
    day TEXT NOT NULL,
    source TEXT NOT NULL,
    home_key_hash TEXT NOT NULL,
    pool_key TEXT NOT NULL DEFAULT '',
    member_key TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT 'unknown',
    granularity TEXT NOT NULL DEFAULT 'config_home'
        CHECK (granularity IN ('config_home', 'workspace_device_aggregate', 'shared_default_xdg')),
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (day, source, home_key_hash, model)
);
CREATE INDEX IF NOT EXISTS idx_quota_daily_pool_day ON quota_daily_usage(pool_key, day);

CREATE TABLE IF NOT EXISTS quota_usage_minute_buckets (
    source TEXT NOT NULL,
    home_key_hash TEXT NOT NULL,
    pool_key TEXT NOT NULL DEFAULT '',
    minute_ts INTEGER NOT NULL,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY (source, home_key_hash, minute_ts)
);
CREATE INDEX IF NOT EXISTS idx_quota_min_buckets_lookup ON quota_usage_minute_buckets(source, home_key_hash, minute_ts);

CREATE TABLE IF NOT EXISTS quota_alert_state (
    pool_key TEXT NOT NULL,
    window_key TEXT NOT NULL,
    alert_band TEXT NOT NULL DEFAULT 'ok'
        CHECK (alert_band IN ('ok', 'low_20', 'critical_10', 'exhausted')),
    last_alert_at REAL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (pool_key, window_key)
);

CREATE TABLE IF NOT EXISTS quota_alerts (
    alert_id TEXT PRIMARY KEY,
    pool_key TEXT NOT NULL,
    window_key TEXT NOT NULL,
    level TEXT NOT NULL CHECK (level IN ('20', '10', 'exhausted')),
    remaining_pct REAL,
    is_estimated INTEGER NOT NULL DEFAULT 0,
    resets_at REAL,
    triggered_at REAL NOT NULL,
    acknowledged INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_quota_alerts_time ON quota_alerts(triggered_at DESC);

CREATE TABLE IF NOT EXISTS quota_cursors (
    collector_id TEXT PRIMARY KEY,
    byte_offset INTEGER NOT NULL DEFAULT 0,
    file_size INTEGER NOT NULL DEFAULT 0,
    mtime_ns INTEGER NOT NULL DEFAULT 0,
    cursor_meta_json TEXT NOT NULL DEFAULT '{}',
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS quota_scheduler_lease (
    lock_name TEXT PRIMARY KEY,
    owner_pid INTEGER NOT NULL,
    lease_until REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS quota_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""

QUOTA_ACTIONS = frozenset({
    "collect_now",
    "manual_unblock",
    "manual_disable",
    "merge_pools",
    "unmerge_pools",
    "unmerge_pool",
    "set_dispatch_allowed",
    "set_manual_pool",
    "ack_alert",
    "toggle_cloud_api",
    "report_rate_limit",
    "set_pool_budget",
})

_DEFAULT_SETTINGS: dict[str, Any] = {
    "cloud_api_enabled": False,
    "ag_home_redirect_spawn_enabled": False,
    "room_alert_enabled": False,
    "soft_reroute_threshold_pct": DEFAULT_SOFT_REROUTE_THRESHOLD_PCT,
}

_SALT_LOCK = threading.Lock()
_SALT_CACHE: dict[str, bytes] = {}


def _split_ddl_statements(ddl: str) -> list[str]:
    stmts: list[str] = []
    for raw in ddl.split(";"):
        s = raw.strip()
        if s:
            stmts.append(s)
    return stmts


def ensure_quota_schema(conn: sqlite3.Connection) -> None:
    """Idempotently create P3-B quota tables without breaking open transactions.

    Uses individual ``conn.execute()`` calls (never ``conn.executescript()``) so
    an enclosing ``BEGIN IMMEDIATE`` transaction is preserved atomically.
    """
    for stmt in _split_ddl_statements(QUOTA_SCHEMA_DDL):
        conn.execute(stmt)
    existing_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(quota_pools)").fetchall()}
    add_cols = (
        ("half_open_probe_msg_id", "TEXT NOT NULL DEFAULT ''"),
        ("half_open_probe_member_key", "TEXT NOT NULL DEFAULT ''"),
        ("half_open_probe_started_at", "REAL"),
        ("half_open_probe_lease_until", "REAL"),
    )
    for col_name, col_def in add_cols:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE quota_pools ADD COLUMN {col_name} {col_def}")
    now = time.time()
    conn.execute(
        "INSERT INTO room_schema_migrations (component, version, applied_at) VALUES (?, ?, ?) "
        "ON CONFLICT(component) DO UPDATE SET version=MAX(version, excluded.version)",
        (QUOTA_SCHEMA_COMPONENT, QUOTA_SCHEMA_VERSION, now),
    )


def _normalize_home_path(home_path: str) -> str:
    raw = str(home_path or "").strip()
    if not raw:
        return ""
    try:
        resolved = os.path.realpath(raw)
    except OSError:
        resolved = os.path.abspath(raw)
    return os.path.normcase(resolved)


def load_or_create_salt(state_dir: str | Path) -> bytes:
    """Load or create a local 32-byte random HMAC salt under state_dir (never in DB)."""
    key_dir = Path(state_dir)
    key_path = key_dir / "quota-hmac.key"
    cache_key = os.path.normcase(str(key_path))
    with _SALT_LOCK:
        cached = _SALT_CACHE.get(cache_key)
        if cached:
            return cached
        try:
            if key_path.is_file():
                raw = key_path.read_bytes()
                if len(raw) >= 16:
                    _SALT_CACHE[cache_key] = raw
                    return raw
        except OSError:
            pass
        salt = secrets.token_bytes(32)
        try:
            key_dir.mkdir(parents=True, exist_ok=True)
            tmp = key_path.with_name(key_path.name + f".{secrets.token_hex(4)}.tmp")
            tmp.write_bytes(salt)
            os.replace(tmp, key_path)
            if os.name != "nt":
                try:
                    os.chmod(key_path, 0o600)
                except OSError:
                    pass
        except OSError:
            pass
        _SALT_CACHE[cache_key] = salt
        return salt


def compute_pool_key(salt: bytes, kind: str, home_path: str) -> str:
    norm = _normalize_home_path(home_path)
    msg = f"{(kind or 'unknown').strip().lower()}:{norm}".encode("utf-8")
    digest = hmac.new(salt, msg, hashlib.sha256).hexdigest()[:24]
    return f"qpool_{digest}"


def compute_manual_pool_key(salt: bytes, kind: str, group_name: str) -> str:
    msg = f"manual:{(kind or 'unknown').strip().lower()}:{str(group_name or '').strip()}".encode("utf-8")
    digest = hmac.new(salt, msg, hashlib.sha256).hexdigest()[:24]
    return f"qpool_{digest}"


def compute_home_key_hash(norm_home_or_tag: str) -> str:
    norm = _normalize_home_path(norm_home_or_tag) if (os.sep in str(norm_home_or_tag) or "/" in str(norm_home_or_tag) or ":" in str(norm_home_or_tag)) else str(norm_home_or_tag or "").strip().lower()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def format_pool_label(kind: str, pool_key: str) -> str:
    tail = (pool_key or "")[-4:] or "0000"
    return f"{kind or 'unknown'} · 池尾号 {tail}"


def get_setting(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = conn.execute("SELECT value_json FROM quota_settings WHERE key=?", (key,)).fetchone()
    if row is None:
        return _DEFAULT_SETTINGS.get(key, default) if default is None else default
    try:
        return json.loads(row[0])
    except Exception:
        return _DEFAULT_SETTINGS.get(key, default) if default is None else default


def set_setting_tx(conn: sqlite3.Connection, key: str, value: Any, now: float) -> None:
    conn.execute(
        "INSERT INTO quota_settings (key, value_json, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
        (key, json.dumps(value, ensure_ascii=False), float(now)),
    )


def get_pool_budget(conn: sqlite3.Connection, pool_key: str) -> int | None:
    val = get_setting(conn, f"budget:{pool_key}", None)
    if val is None:
        return None
    try:
        iv = int(val)
        return iv if iv > 0 else None
    except (TypeError, ValueError):
        return None


def upsert_pool_tx(
    conn: sqlite3.Connection,
    *,
    pool_key: str,
    kind: str,
    identity_basis: str = "home_dir_assumed",
    now: float,
    label: str | None = None,
) -> None:
    eff_label = label or format_pool_label(kind, pool_key)
    conn.execute(
        """
        INSERT INTO quota_pools (pool_key, kind, label, identity_basis, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(pool_key) DO UPDATE SET
            kind = excluded.kind,
            label = CASE WHEN quota_pools.label = '' THEN excluded.label ELSE quota_pools.label END,
            identity_basis = CASE
                WHEN excluded.identity_basis = 'manual_merged' THEN 'manual_merged'
                WHEN quota_pools.identity_basis = 'manual_merged' THEN 'manual_merged'
                ELSE excluded.identity_basis
            END,
            updated_at = excluded.updated_at
        """,
        (pool_key, kind, eff_label, identity_basis, float(now)),
    )


def upsert_daily_usage_incremental(
    conn: sqlite3.Connection,
    *,
    day: str,
    source: str,
    home_key_hash: str,
    pool_key: str,
    member_key: str,
    kind: str,
    model: str,
    granularity: str = "config_home",
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    reasoning_tokens: int = 0,
    total_tokens: int = 0,
    now: float | None = None,
) -> None:
    """INCREMENTAL UPSERT: adds delta tokens to existing row (for codex_jsonl / claude_jsonl).

    Subscription sources always store ``cost_usd = NULL`` (never fabricated).
    """
    ts = float(now if now is not None else time.time())
    model_norm = str(model or "__all__").strip() or "__all__"
    conn.execute(
        """
        INSERT INTO quota_daily_usage (
            day, source, home_key_hash, pool_key, member_key, kind, model, granularity,
            input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
            reasoning_tokens, total_tokens, cost_usd, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
        ON CONFLICT(day, source, home_key_hash, model) DO UPDATE SET
            pool_key = CASE WHEN excluded.pool_key != '' THEN excluded.pool_key ELSE quota_daily_usage.pool_key END,
            input_tokens = quota_daily_usage.input_tokens + excluded.input_tokens,
            output_tokens = quota_daily_usage.output_tokens + excluded.output_tokens,
            cache_read_tokens = quota_daily_usage.cache_read_tokens + excluded.cache_read_tokens,
            cache_write_tokens = quota_daily_usage.cache_write_tokens + excluded.cache_write_tokens,
            reasoning_tokens = quota_daily_usage.reasoning_tokens + excluded.reasoning_tokens,
            total_tokens = quota_daily_usage.total_tokens + excluded.total_tokens,
            cost_usd = NULL,
            updated_at = excluded.updated_at
        """,
        (
            day, source, home_key_hash, pool_key, member_key, kind, model_norm, granularity,
            int(input_tokens), int(output_tokens), int(cache_read_tokens), int(cache_write_tokens),
            int(reasoning_tokens), int(total_tokens), ts,
        ),
    )


def upsert_daily_usage_snapshot(
    conn: sqlite3.Connection,
    *,
    day: str,
    source: str,
    home_key_hash: str,
    pool_key: str,
    member_key: str,
    kind: str,
    model: str,
    granularity: str = "workspace_device_aggregate",
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    reasoning_tokens: int = 0,
    total_tokens: int = 0,
    cost_usd: float | None = None,
    now: float | None = None,
) -> None:
    """SNAPSHOT UPSERT: overwrites absolute totals (for obsidian_prism_cache / opencode_db).

    Prevents double-counting cumulative snapshot files on repeated polls.
    """
    ts = float(now if now is not None else time.time())
    model_norm = str(model or "__all__").strip() or "__all__"
    cost_val = float(cost_usd) if cost_usd is not None else None
    conn.execute(
        """
        INSERT INTO quota_daily_usage (
            day, source, home_key_hash, pool_key, member_key, kind, model, granularity,
            input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
            reasoning_tokens, total_tokens, cost_usd, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(day, source, home_key_hash, model) DO UPDATE SET
            pool_key = CASE WHEN excluded.pool_key != '' THEN excluded.pool_key ELSE quota_daily_usage.pool_key END,
            granularity = excluded.granularity,
            input_tokens = excluded.input_tokens,
            output_tokens = excluded.output_tokens,
            cache_read_tokens = excluded.cache_read_tokens,
            cache_write_tokens = excluded.cache_write_tokens,
            reasoning_tokens = excluded.reasoning_tokens,
            total_tokens = excluded.total_tokens,
            cost_usd = excluded.cost_usd,
            updated_at = excluded.updated_at
        """,
        (
            day, source, home_key_hash, pool_key, member_key, kind, model_norm, granularity,
            int(input_tokens), int(output_tokens), int(cache_read_tokens), int(cache_write_tokens),
            int(reasoning_tokens), int(total_tokens), cost_val, ts,
        ),
    )


def query_daily_usage(
    conn: sqlite3.Connection,
    *,
    days: int = 7,
    pool_key: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Query daily usage without double-counting ``__all__`` alongside per-model rows."""
    days = max(1, min(90, int(days)))
    ts = float(now if now is not None else time.time())
    cutoff_day = time.strftime("%Y-%m-%d", time.localtime(ts - (days - 1) * 86400))

    if pool_key:
        rows = conn.execute(
            """
            SELECT day, source, home_key_hash, pool_key, kind, model, granularity,
                   input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
                   reasoning_tokens, total_tokens, cost_usd
            FROM quota_daily_usage
            WHERE day >= ? AND pool_key = ?
            ORDER BY day DESC, source ASC, home_key_hash ASC, model ASC
            """,
            (cutoff_day, pool_key),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT day, source, home_key_hash, pool_key, kind, model, granularity,
                   input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
                   reasoning_tokens, total_tokens, cost_usd
            FROM quota_daily_usage
            WHERE day >= ?
            ORDER BY day DESC, source ASC, home_key_hash ASC, model ASC
            """,
            (cutoff_day,),
        ).fetchall()

    # Group by (day, source, home_key_hash) to exclude '__all__' if model rows exist.
    groups: dict[tuple[str, str, str], list[sqlite3.Row]] = {}
    for r in rows:
        gk = (str(r[0]), str(r[1]), str(r[2]))
        groups.setdefault(gk, []).append(r)

    effective_rows: list[dict[str, Any]] = []
    totals_by_day: dict[str, dict[str, Any]] = {}
    grand_tokens = 0
    grand_cost = 0.0
    has_cost = False

    for (day, source, hhash), grows in groups.items():
        has_specific = any(str(gr[5]) != "__all__" for gr in grows)
        chosen = [gr for gr in grows if (str(gr[5]) != "__all__" if has_specific else True)]
        for gr in chosen:
            t_tok = int(gr[12] or 0)
            c_usd = float(gr[13]) if gr[13] is not None else None
            effective_rows.append({
                "day": day,
                "source": source,
                "home_key_hash": hhash,
                "pool_key": str(gr[3] or ""),
                "kind": str(gr[4] or ""),
                "model": str(gr[5] or ""),
                "granularity": str(gr[6] or "config_home"),
                "input_tokens": int(gr[7] or 0),
                "output_tokens": int(gr[8] or 0),
                "cache_read_tokens": int(gr[9] or 0),
                "cache_write_tokens": int(gr[10] or 0),
                "reasoning_tokens": int(gr[11] or 0),
                "total_tokens": t_tok,
                "cost_usd": c_usd,
            })
            d_agg = totals_by_day.setdefault(day, {"day": day, "total_tokens": 0, "cost_usd": None})
            d_agg["total_tokens"] += t_tok
            grand_tokens += t_tok
            if c_usd is not None:
                d_agg["cost_usd"] = round(float(d_agg["cost_usd"] or 0.0) + c_usd, 6)
                grand_cost += c_usd
                has_cost = True

    return {
        "days": days,
        "rows": effective_rows,
        "by_day": [totals_by_day[k] for k in sorted(totals_by_day.keys(), reverse=True)],
        "total_tokens": grand_tokens,
        "cost_usd": round(grand_cost, 6) if has_cost else None,
    }


def upsert_minute_buckets_incremental(
    conn: sqlite3.Connection,
    *,
    source: str,
    home_key_hash: str,
    pool_key: str,
    buckets: list[dict[str, Any]],
    retention_s: float = 48 * 3600.0,
    now: float | None = None,
) -> None:
    """Incrementally persist minute-level token buckets for sliding 5h budget estimation (B03)."""
    if not buckets:
        return
    ts = float(now if now is not None else time.time())
    for b in buckets:
        tok = int(b.get("total_tokens") or 0)
        if tok <= 0:
            continue
        min_ts = int(b.get("minute_ts") or 0)
        if min_ts <= 0:
            continue
        b_src = str(b.get("source") or source)
        b_hash = str(b.get("home_key_hash") or home_key_hash)
        conn.execute(
            """
            INSERT INTO quota_usage_minute_buckets (source, home_key_hash, pool_key, minute_ts, total_tokens, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(source, home_key_hash, minute_ts) DO UPDATE SET
                pool_key = CASE WHEN excluded.pool_key != '' THEN excluded.pool_key ELSE quota_usage_minute_buckets.pool_key END,
                total_tokens = quota_usage_minute_buckets.total_tokens + excluded.total_tokens,
                updated_at = excluded.updated_at
            """,
            (b_src, b_hash, pool_key, min_ts, tok, ts),
        )
    prune_cutoff = int((ts - float(retention_s)) // 60) * 60
    conn.execute(
        "DELETE FROM quota_usage_minute_buckets WHERE source = ? AND home_key_hash = ? AND minute_ts < ?",
        (source, home_key_hash, prune_cutoff),
    )


def query_sliding_window_tokens(
    conn: sqlite3.Connection,
    *,
    source: str,
    home_key_hash: str,
    window_s: float = 5 * 3600.0,
    now: float | None = None,
) -> int:
    """Return total tokens consumed in the trailing sliding window from persisted minute buckets."""
    ts = float(now if now is not None else time.time())
    cutoff_min = int((ts - float(window_s)) // 60) * 60
    max_min = int(ts // 60) * 60 + 60
    row = conn.execute(
        """
        SELECT COALESCE(SUM(total_tokens), 0)
        FROM quota_usage_minute_buckets
        WHERE source = ? AND home_key_hash = ? AND minute_ts >= ? AND minute_ts <= ?
        """,
        (source, home_key_hash, cutoff_min, max_min),
    ).fetchone()
    return int(row[0] or 0) if row is not None else 0


def is_window_naturally_stale(source: str, observed_at: float | None, now: float) -> bool:
    """Return True when an authoritative observation has naturally aged past its freshness TTL."""
    src = str(source or "")
    ttl = WINDOW_NATURAL_STALE_SECONDS.get(src)
    if ttl is None or observed_at is None:
        return False
    obs = float(observed_at)
    if obs <= 0.0:
        return False
    return (float(now) - obs) > ttl


def _get_win_field(wr: Any, key: str, idx: int, default: Any = None) -> Any:
    if isinstance(wr, dict):
        return wr.get(key, default)
    if isinstance(wr, sqlite3.Row):
        try:
            return wr[key]
        except (IndexError, KeyError):
            return default
    try:
        return wr[idx]
    except (IndexError, KeyError, TypeError):
        return default


def is_window_effective_authoritative(wr: Any, now: float) -> bool:
    """Return True iff a quota window row is fresh, unexpired, and authoritative (I01)."""
    w_stale = int(_get_win_field(wr, "stale", 4, 0) or 0)
    if w_stale:
        return False
    w_est = int(_get_win_field(wr, "is_estimated", 2, 0) or 0)
    w_src = str(_get_win_field(wr, "source", 3, "") or "")
    if w_est and w_src != "runtime_429":
        return False
    w_resets = _get_win_field(wr, "resets_at", 1, None)
    if w_resets is not None and float(w_resets) <= float(now):
        return False
    w_obs = _get_win_field(wr, "observed_at", 6, None)
    if is_window_naturally_stale(w_src, w_obs, float(now)):
        return False
    return True


def upsert_window_tx(
    conn: sqlite3.Connection,
    *,
    pool_key: str,
    window_key: str,
    remaining_pct: float | None,
    remaining_amount: float | None = None,
    resets_at: float | None = None,
    reset_window_minutes: int | None = None,
    is_estimated: int = 0,
    estimate_basis: str = "",
    source: str = "direct_file",
    confidence: str = "medium",
    observed_at: float | None = None,
    sampled_at: float | None = None,
    stale: int = 0,
    exhausted: int = 0,
    meta: dict[str, Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Arbitrate and upsert a quota window snapshot, then run alert hysteresis.

    Arbitration: authoritative direct sample beats estimated; newer ``observed_at`` wins.
    Estimated samples NEVER trigger hard pool exhaustion.
    """
    ts = float(now if now is not None else time.time())
    obs_ts = float(observed_at if observed_at is not None else ts)
    samp_ts = float(sampled_at if sampled_at is not None else ts)
    is_est = 1 if int(is_estimated) else 0
    stale_i = 1 if int(stale) else 0
    window_expired = resets_at is not None and float(resets_at) <= ts
    pct_val = None if remaining_pct is None else max(0.0, min(100.0, float(remaining_pct)))
    exh_flag = 0
    if not stale_i and not window_expired and (is_est == 0 or source == "runtime_429"):
        if int(exhausted) or (pct_val is not None and pct_val <= 0.0):
            exh_flag = 1

    prev = conn.execute(
        "SELECT remaining_pct, resets_at, is_estimated, observed_at, sampled_at, source FROM quota_windows "
        "WHERE pool_key=? AND window_key=?",
        (pool_key, window_key),
    ).fetchone()

    window_reset = False
    if prev is not None:
        prev_resets = prev[1]
        prev_est = int(prev[2] or 0)
        prev_obs = float(prev[3] or 0.0)
        prev_samp = float(prev[4] or 0.0)
        # Never overwrite fresher direct reading with an estimated reading.
        if is_est == 1 and prev_est == 0 and source != "runtime_429":
            return {"updated": False, "alert": None}
        # Never overwrite newer observed_at with older observed_at (unless direct replacing estimated).
        if is_est == prev_est and source != "runtime_429":
            if obs_ts < prev_obs or (obs_ts == prev_obs and samp_ts < prev_samp):
                return {"updated": False, "alert": None}
        if prev_resets is not None and resets_at is not None and float(resets_at) > float(prev_resets) + 60.0:
            window_reset = True

    meta_json = json.dumps(meta or {}, ensure_ascii=False)
    conn.execute(
        """
        INSERT INTO quota_windows (
            pool_key, window_key, remaining_pct, remaining_amount, resets_at, reset_window_minutes,
            is_estimated, estimate_basis, source, confidence, observed_at, sampled_at,
            stale, exhausted, meta_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(pool_key, window_key) DO UPDATE SET
            remaining_pct = excluded.remaining_pct,
            remaining_amount = excluded.remaining_amount,
            resets_at = excluded.resets_at,
            reset_window_minutes = excluded.reset_window_minutes,
            is_estimated = excluded.is_estimated,
            estimate_basis = excluded.estimate_basis,
            source = excluded.source,
            confidence = excluded.confidence,
            observed_at = excluded.observed_at,
            sampled_at = excluded.sampled_at,
            stale = excluded.stale,
            exhausted = excluded.exhausted,
            meta_json = excluded.meta_json
        """,
        (
            pool_key, window_key, pct_val, remaining_amount, resets_at, reset_window_minutes,
            is_est, str(estimate_basis or ""), source, confidence, obs_ts, samp_ts,
            stale_i, exh_flag, meta_json,
        ),
    )

    alert = evaluate_alert_hysteresis_tx(
        conn,
        pool_key=pool_key,
        window_key=window_key,
        remaining_pct=pct_val,
        is_estimated=is_est,
        stale=1 if (stale_i or window_expired) else 0,
        exhausted_flag=exh_flag,
        resets_at=resets_at,
        source=source,
        window_reset=window_reset,
        now=ts,
    )

    # Order-independent multi-window exhaustion aggregation (I08/I09).
    recompute_pool_exhaustion_tx(conn, pool_key, now=ts)

    return {"updated": True, "alert": alert}


def recompute_pool_exhaustion_tx(
    conn: sqlite3.Connection,
    pool_key: str,
    *,
    now: float | None = None,
    passive_refresh: bool = False,
) -> bool:
    """Recompute ``quota_pools.exhausted`` from ALL effective authoritative windows.

    A window is effective & authoritative iff:
    - ``stale == 0``
    - ``is_estimated == 0`` or ``source == 'runtime_429'``
    - ``resets_at IS NULL`` or ``resets_at > now`` (expired windows only stay historical)
    - observation age has not exceeded natural source TTL (``WINDOW_NATURAL_STALE_SECONDS``)
    """
    ts = float(now if now is not None else time.time())
    pool_row = conn.execute(
        "SELECT exhausted, exhausted_reason, exhausted_since, circuit_open_until FROM quota_pools WHERE pool_key=?",
        (pool_key,),
    ).fetchone()
    if pool_row is None:
        return False
    cur_exhausted = int(pool_row[0] or 0)
    cur_reason = str(pool_row[1] or "")
    circ_until = pool_row[3]
    circuit_active = circ_until is not None and float(circ_until) > ts
    circuit_half_open_pending = circ_until is not None and float(circ_until) <= ts and cur_exhausted == 1

    win_rows = conn.execute(
        "SELECT remaining_pct, resets_at, is_estimated, source, stale, exhausted, observed_at FROM quota_windows WHERE pool_key=?",
        (pool_key,),
    ).fetchall()
    any_win_exhausted = False
    for wr in win_rows:
        if not is_window_effective_authoritative(wr, ts):
            continue
        w_pct = wr[0]
        w_exh = int(wr[5] or 0)
        if w_exh or (w_pct is not None and float(w_pct) <= 0.0):
            any_win_exhausted = True
            break

    if any_win_exhausted or circuit_active:
        reason = cur_reason or ("runtime_429" if circuit_active else "quota_window_zero")
        conn.execute(
            """
            UPDATE quota_pools
            SET exhausted = 1,
                exhausted_reason = ?,
                exhausted_since = COALESCE(exhausted_since, ?),
                updated_at = ?
            WHERE pool_key = ?
            """,
            (reason, ts, ts, pool_key),
        )
        return True

    if cur_exhausted:
        if passive_refresh:
            # Keep circuit half-open pending pools and windowless/runtime_429 pools exhausted until settled.
            if circuit_half_open_pending or len(win_rows) == 0 or cur_reason == "runtime_429":
                return True
        if circ_until is not None and float(circ_until) <= ts:
            conn.execute(
                """
                UPDATE quota_pools
                SET exhausted = 0,
                    exhausted_reason = '',
                    exhausted_since = NULL,
                    circuit_open_until = NULL,
                    circuit_failures = 0,
                    updated_at = ?
                WHERE pool_key = ?
                """,
                (ts, pool_key),
            )
        else:
            conn.execute(
                """
                UPDATE quota_pools
                SET exhausted = 0,
                    exhausted_reason = '',
                    exhausted_since = NULL,
                    updated_at = ?
                WHERE pool_key = ?
                """,
                (ts, pool_key),
            )
    return False


def recompute_all_pools_exhaustion_tx(conn: sqlite3.Connection, *, now: float | None = None) -> int:
    """Passively clear exhaustion on any pool whose authoritative windows have expired or aged out (I01)."""
    ts = float(now if now is not None else time.time())
    rows = conn.execute("SELECT pool_key FROM quota_pools WHERE exhausted = 1").fetchall()
    cleared = 0
    for r in rows:
        still_exh = recompute_pool_exhaustion_tx(conn, str(r[0]), now=ts, passive_refresh=True)
        if not still_exh:
            cleared += 1
    return cleared


def evaluate_alert_hysteresis_tx(
    conn: sqlite3.Connection,
    *,
    pool_key: str,
    window_key: str,
    remaining_pct: float | None,
    is_estimated: int = 0,
    stale: int = 0,
    exhausted_flag: int = 0,
    resets_at: float | None = None,
    source: str = "direct_file",
    window_reset: bool = False,
    now: float | None = None,
) -> dict[str, Any] | None:
    """20%/10% alert state machine with 25%/15% recovery hysteresis.

    State bands: ``'ok'``, ``'low_20'``, ``'critical_10'``, ``'exhausted'``.
    Never inserts system messages into ``room_messages`` by default.
    """
    if remaining_pct is None or int(stale):
        return None
    if int(is_estimated) and source != "runtime_429":
        # Estimated samples never drive hard threshold alerts / exhaustion.
        return None

    ts = float(now if now is not None else time.time())
    pct = max(0.0, min(100.0, float(remaining_pct)))
    row = conn.execute(
        "SELECT alert_band, last_alert_at FROM quota_alert_state WHERE pool_key=? AND window_key=?",
        (pool_key, window_key),
    ).fetchone()
    old_band = str(row[0]) if row is not None else "ok"
    last_alert_at = row[1] if row is not None else None

    new_band = old_band
    emit_level: str | None = None

    if window_reset and not int(exhausted_flag) and pct >= 25.0:
        new_band = "ok"
    elif int(exhausted_flag) or pct <= 0.0:
        if old_band != "exhausted":
            new_band = "exhausted"
            emit_level = "exhausted"
    elif pct <= 10.0:
        if old_band in ("ok", "low_20"):
            new_band = "critical_10"
            emit_level = "10"
        elif old_band == "exhausted":
            # Keep exhausted until clearly recovered (>= 20%).
            new_band = "exhausted"
    elif pct <= 20.0:
        if old_band == "ok":
            new_band = "low_20"
            emit_level = "20"
        elif old_band == "low_20":
            new_band = "low_20"
        elif old_band == "critical_10":
            new_band = "low_20" if pct >= 15.0 else "critical_10"
        elif old_band == "exhausted":
            new_band = "low_20" if pct >= 20.0 else "exhausted"
    elif pct < 25.0:
        if old_band == "ok":
            new_band = "ok"
        elif old_band == "low_20":
            # Hysteresis: stay in low_20 until >= 25.0.
            new_band = "low_20"
        elif old_band == "critical_10":
            new_band = "low_20"
        elif old_band == "exhausted":
            new_band = "low_20"
    else:
        # >= 25.0 recovers cleanly to ok.
        new_band = "ok"

    alert_record: dict[str, Any] | None = None
    if emit_level is not None:
        alert_id = f"qal_{secrets.token_hex(6)}"
        conn.execute(
            """
            INSERT INTO quota_alerts (
                alert_id, pool_key, window_key, level, remaining_pct,
                is_estimated, resets_at, triggered_at, acknowledged
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (alert_id, pool_key, window_key, emit_level, pct, int(is_estimated), resets_at, ts),
        )
        last_alert_at = ts
        alert_record = {
            "alert_id": alert_id,
            "pool_key": pool_key,
            "window_key": window_key,
            "level": emit_level,
            "remaining_pct": pct,
            "is_estimated": bool(is_estimated),
            "resets_at": resets_at,
            "triggered_at": ts,
            "acknowledged": False,
        }

    conn.execute(
        """
        INSERT INTO quota_alert_state (pool_key, window_key, alert_band, last_alert_at, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(pool_key, window_key) DO UPDATE SET
            alert_band = excluded.alert_band,
            last_alert_at = excluded.last_alert_at,
            updated_at = excluded.updated_at
        """,
        (pool_key, window_key, new_band, last_alert_at, ts),
    )
    return alert_record


def report_rate_limit_tx(
    conn: sqlite3.Connection,
    pool_key: str,
    *,
    resets_at: float | None = None,
    retry_after_s: float | None = None,
    reason: str = "runtime_429",
    window_key: str = "runtime_429",
    now: float | None = None,
) -> dict[str, Any]:
    """Open circuit breaker on authoritative runtime 429 and clear manual override."""
    ts = float(now if now is not None else time.time())
    row = conn.execute(
        "SELECT circuit_failures, exhausted_since FROM quota_pools WHERE pool_key=?",
        (pool_key,),
    ).fetchone()
    if row is None:
        upsert_pool_tx(conn, pool_key=pool_key, kind="unknown", now=ts)
        failures = 1
        exh_since = ts
    else:
        failures = int(row[0] or 0) + 1
        exh_since = float(row[1]) if row[1] is not None else ts

    backoff_s = min(900 * (2 ** max(0, failures - 1)), 7200)
    if resets_at is not None and float(resets_at) > ts:
        open_until = float(resets_at)
    elif retry_after_s is not None and float(retry_after_s) > 0:
        open_until = ts + float(retry_after_s)
    else:
        open_until = ts + float(backoff_s)

    conn.execute(
        """
        UPDATE quota_pools
        SET exhausted = 1,
            exhausted_reason = ?,
            exhausted_since = ?,
            circuit_open_until = ?,
            circuit_failures = ?,
            half_open_inflight = 0,
            manual_override_until = NULL,
            updated_at = ?
        WHERE pool_key = ?
        """,
        (reason, exh_since, open_until, failures, ts, pool_key),
    )
    res = upsert_window_tx(
        conn,
        pool_key=pool_key,
        window_key=window_key,
        remaining_pct=0.0,
        resets_at=open_until,
        is_estimated=0,
        source="runtime_429",
        confidence="high",
        observed_at=ts,
        sampled_at=ts,
        stale=0,
        exhausted=1,
        now=ts,
    )
    return {
        "ok": True,
        "pool_key": pool_key,
        "exhausted": True,
        "circuit_open_until": open_until,
        "circuit_failures": failures,
        "alert": res.get("alert"),
    }


def try_claim_half_open_tx(
    conn: sqlite3.Connection,
    pool_key: str,
    now: float,
    *,
    exhausted_probe_after_s: float = 300.0,
    probe_member_key: str = "",
    probe_message_id: str = "",
    lease_s: float = 360.0,
) -> bool:
    """Atomically claim the single-flight half-open probe slot for a pool."""
    ts = float(now)
    lease_until = ts + max(30.0, float(lease_s))
    cur = conn.execute(
        """
        UPDATE quota_pools
        SET half_open_inflight = 1,
            half_open_probe_msg_id = ?,
            half_open_probe_member_key = ?,
            half_open_probe_started_at = ?,
            half_open_probe_lease_until = ?,
            updated_at = ?
        WHERE pool_key = ?
          AND half_open_inflight = 0
          AND manual_disabled = 0
          AND (
              (circuit_open_until IS NOT NULL AND circuit_open_until <= ?)
              OR (exhausted = 1 AND circuit_open_until IS NULL AND exhausted_since IS NOT NULL AND exhausted_since <= ?)
          )
        """,
        (
            str(probe_message_id or ""),
            str(probe_member_key or ""),
            ts,
            lease_until,
            ts,
            pool_key,
            ts,
            ts - float(exhausted_probe_after_s),
        ),
    )
    return cur.rowcount == 1


def bind_half_open_probe_msg_tx(
    conn: sqlite3.Connection,
    pool_key: str,
    probe_message_id: str,
    probe_member_key: str,
    now: float | None = None,
) -> bool:
    """Bind the persisted delegate ``message_id`` to an already-claimed half-open probe."""
    ts = float(now if now is not None else time.time())
    cur = conn.execute(
        """
        UPDATE quota_pools
        SET half_open_probe_msg_id = ?,
            half_open_probe_member_key = ?,
            updated_at = ?
        WHERE pool_key = ? AND half_open_inflight = 1
        """,
        (str(probe_message_id), str(probe_member_key), ts, pool_key),
    )
    return cur.rowcount == 1


def settle_half_open_probe_tx(
    conn: sqlite3.Connection,
    member_key: str,
    now: float | None = None,
    *,
    probe_message_id: str | None = None,
) -> bool:
    """Close circuit breaker ONLY when the exact bound half-open probe task completes."""
    ts = float(now if now is not None else time.time())
    row = conn.execute(
        "SELECT pool_key FROM instance_quota WHERE member_key=?",
        (member_key,),
    ).fetchone()
    if row is None or not row[0]:
        return False
    pool_key = str(row[0])
    prow = conn.execute(
        "SELECT half_open_inflight, half_open_probe_msg_id, half_open_probe_member_key FROM quota_pools WHERE pool_key=?",
        (pool_key,),
    ).fetchone()
    if prow is None or not int(prow[0] or 0):
        return False
    bound_mid = str(prow[1] or "")
    bound_mk = str(prow[2] or "")
    if bound_mid:
        if probe_message_id != bound_mid:
            return False
        if bound_mk and member_key != bound_mk:
            return False
    elif bound_mk and member_key != bound_mk:
        return False
    cur = conn.execute(
        """
        UPDATE quota_pools
        SET exhausted = 0,
            exhausted_reason = '',
            exhausted_since = NULL,
            circuit_open_until = NULL,
            circuit_failures = 0,
            half_open_inflight = 0,
            half_open_probe_msg_id = '',
            half_open_probe_member_key = '',
            half_open_probe_started_at = NULL,
            half_open_probe_lease_until = NULL,
            updated_at = ?
        WHERE pool_key = ? AND half_open_inflight = 1
        """,
        (ts, pool_key),
    )
    return cur.rowcount == 1


def reset_stale_half_open_tx(
    conn: sqlite3.Connection,
    now: float | None = None,
    *,
    grace_s: float = 60.0,
    max_probe_age_s: float = 360.0,
) -> int:
    """Watchdog: release half-open flags whose bound probe task timed out or vanished."""
    ts = float(now if now is not None else time.time())
    rows = conn.execute(
        "SELECT pool_key, updated_at, half_open_probe_msg_id, half_open_probe_member_key, "
        "half_open_probe_started_at, half_open_probe_lease_until "
        "FROM quota_pools WHERE half_open_inflight = 1"
    ).fetchall()
    reset_count = 0
    has_tasks = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='room_task_states'"
    ).fetchone() is not None
    for pr in rows:
        pk = str(pr[0])
        upd = float(pr[1] or 0.0)
        bound_mid = str(pr[2] or "")
        bound_mk = str(pr[3] or "")
        started_at = float(pr[4]) if pr[4] is not None else upd
        lease_until = float(pr[5]) if pr[5] is not None else (started_at + float(max_probe_age_s))
        still_active = False
        if has_tasks:
            if bound_mid:
                if bound_mk:
                    act = conn.execute(
                        """
                        SELECT 1 FROM room_task_states
                        WHERE message_id = ? AND assignee_member_key = ?
                          AND state IN ('pending', 'in_progress')
                          AND (deadline_at IS NULL OR deadline_at + ? > ?)
                        LIMIT 1
                        """,
                        (bound_mid, bound_mk, float(grace_s), ts),
                    ).fetchone()
                else:
                    act = conn.execute(
                        """
                        SELECT 1 FROM room_task_states
                        WHERE message_id = ?
                          AND state IN ('pending', 'in_progress')
                          AND (deadline_at IS NULL OR deadline_at + ? > ?)
                        LIMIT 1
                        """,
                        (bound_mid, float(grace_s), ts),
                    ).fetchone()
                still_active = act is not None
            else:
                member_rows = conn.execute(
                    "SELECT member_key FROM instance_quota WHERE pool_key=?",
                    (pk,),
                ).fetchall()
                mks = [str(mr[0]) for mr in member_rows]
                if mks:
                    qmarks = ",".join("?" for _ in mks)
                    act = conn.execute(
                        f"""
                        SELECT 1 FROM room_task_states
                        WHERE assignee_member_key IN ({qmarks})
                          AND state IN ('pending', 'in_progress')
                          AND (deadline_at IS NULL OR deadline_at + ? > ?)
                        LIMIT 1
                        """,
                        (*mks, float(grace_s), ts),
                    ).fetchone()
                    still_active = act is not None
        if not still_active or ts >= lease_until:
            conn.execute(
                """
                UPDATE quota_pools
                SET half_open_inflight = 0,
                    half_open_probe_msg_id = '',
                    half_open_probe_member_key = '',
                    half_open_probe_started_at = NULL,
                    half_open_probe_lease_until = NULL,
                    updated_at = ?
                WHERE pool_key = ? AND half_open_inflight = 1
                """,
                (ts, pk),
            )
            reset_count += 1
    return reset_count


def acquire_lease(
    conn: sqlite3.Connection,
    owner_pid: int,
    now: float | None = None,
    *,
    lease_s: float = DEFAULT_LEASE_S,
    lock_name: str = LOCK_GLOBAL_COLLECTOR,
    force_takeover: bool = False,
) -> bool:
    """Cross-process single-active collector lease."""
    ts = float(now if now is not None else time.time())
    until = ts + float(lease_s)
    row = conn.execute(
        "SELECT owner_pid, lease_until FROM quota_scheduler_lease WHERE lock_name=?",
        (lock_name,),
    ).fetchone()
    if row is None:
        cur = conn.execute(
            "INSERT OR IGNORE INTO quota_scheduler_lease (lock_name, owner_pid, lease_until, updated_at) VALUES (?, ?, ?, ?)",
            (lock_name, int(owner_pid), until, ts),
        )
        return cur.rowcount == 1
    if force_takeover:
        cur = conn.execute(
            "UPDATE quota_scheduler_lease SET owner_pid=?, lease_until=?, updated_at=? WHERE lock_name=?",
            (int(owner_pid), until, ts, lock_name),
        )
        return cur.rowcount == 1
    cur_owner = int(row[0])
    cur_until = float(row[1] or 0.0)
    if cur_owner == int(owner_pid) or cur_until <= ts:
        cur = conn.execute(
            "UPDATE quota_scheduler_lease SET owner_pid=?, lease_until=?, updated_at=? "
            "WHERE lock_name=? AND (owner_pid=? OR lease_until<=?)",
            (int(owner_pid), until, ts, lock_name, int(owner_pid), ts),
        )
        return cur.rowcount == 1
    return False


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return False
                return int(exit_code.value) == STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _pool_state_snapshot(conn: sqlite3.Connection, pool_row: sqlite3.Row, now: float) -> dict[str, Any]:
    pk = str(pool_row["pool_key"])
    win_rows = conn.execute(
        """
        SELECT window_key, remaining_pct, remaining_amount, resets_at, reset_window_minutes,
               is_estimated, estimate_basis, source, confidence, observed_at, sampled_at,
               stale, exhausted, meta_json
        FROM quota_windows WHERE pool_key=? ORDER BY window_key ASC
        """,
        (pk,),
    ).fetchall()
    windows: list[dict[str, Any]] = []
    min_auth_pct: float | None = None
    earliest_reset: float | None = None
    any_win_exhausted = False
    for wr in win_rows:
        resets_at = float(wr["resets_at"]) if wr["resets_at"] is not None else None
        countdown_s = max(0, int(resets_at - now)) if resets_at is not None else None
        pct = float(wr["remaining_pct"]) if wr["remaining_pct"] is not None else None
        is_est = bool(wr["is_estimated"])
        w_src = str(wr["source"] or "")
        w_obs = float(wr["observed_at"] or 0.0)
        expired = resets_at is not None and resets_at <= now
        nat_stale = is_window_naturally_stale(w_src, w_obs, now)
        stale_eff = bool(wr["stale"]) or expired or nat_stale
        is_eff_auth = is_window_effective_authoritative(wr, now)
        if pct is not None and is_eff_auth:
            min_auth_pct = pct if min_auth_pct is None else min(min_auth_pct, pct)
        if is_eff_auth and (bool(wr["exhausted"]) or (pct is not None and pct <= 0.0)):
            any_win_exhausted = True
        if resets_at is not None and resets_at > now:
            earliest_reset = resets_at if earliest_reset is None else min(earliest_reset, resets_at)
        try:
            meta_obj = json.loads(wr["meta_json"] or "{}")
        except Exception:
            meta_obj = {}
        windows.append({
            "window_key": str(wr["window_key"]),
            "remaining_pct": pct,
            "remaining_amount": wr["remaining_amount"],
            "resets_at": resets_at,
            "countdown_s": countdown_s,
            "reset_window_minutes": wr["reset_window_minutes"],
            "is_estimated": is_est,
            "estimate_basis": str(wr["estimate_basis"] or ""),
            "source": w_src,
            "confidence": str(wr["confidence"]),
            "observed_at": w_obs,
            "sampled_at": float(wr["sampled_at"] or 0.0),
            "stale": stale_eff,
            "exhausted": bool(wr["exhausted"]) if is_eff_auth else False,
            "meta": meta_obj,
        })

    circ_until = float(pool_row["circuit_open_until"]) if pool_row["circuit_open_until"] is not None else None
    override_until = float(pool_row["manual_override_until"]) if pool_row["manual_override_until"] is not None else None
    override_active = bool(override_until is not None and override_until > now)
    manual_disabled = bool(pool_row["manual_disabled"])
    circ_open = bool(circ_until is not None and circ_until > now)
    circ_half_open_pending = bool(circ_until is not None and circ_until <= now and bool(pool_row["exhausted"]))
    pool_reason = str(pool_row["exhausted_reason"] or "")
    if override_active:
        exhausted = False
    elif circ_open or circ_half_open_pending:
        exhausted = True
    elif len(win_rows) > 0 and pool_reason != "runtime_429":
        exhausted = any_win_exhausted
    else:
        exhausted = bool(pool_row["exhausted"])

    if manual_disabled:
        qstate = "manual_disabled"
    elif circ_open:
        qstate = "circuit_open"
    elif exhausted:
        qstate = "exhausted"
    elif min_auth_pct is not None and min_auth_pct <= 10.0:
        qstate = "critical_10"
    elif min_auth_pct is not None and min_auth_pct <= 20.0:
        qstate = "low_20"
    elif min_auth_pct is not None:
        qstate = "ok"
    else:
        qstate = "unknown"

    return {
        "pool_key": pk,
        "pool_short": pk[-8:],
        "kind": str(pool_row["kind"]),
        "label": str(pool_row["label"] or format_pool_label(str(pool_row["kind"]), pk)),
        "identity_basis": str(pool_row["identity_basis"]),
        "exhausted": exhausted,
        "exhausted_reason": str(pool_row["exhausted_reason"] or ""),
        "exhausted_since": pool_row["exhausted_since"],
        "circuit_open_until": circ_until,
        "circuit_open_in_s": max(0, int(circ_until - now)) if circ_until is not None else 0,
        "circuit_failures": int(pool_row["circuit_failures"] or 0),
        "half_open_inflight": bool(pool_row["half_open_inflight"]),
        "manual_disabled": manual_disabled,
        "manual_override_until": override_until,
        "quota_state": qstate,
        "remaining_pct_worst": min_auth_pct,
        "earliest_reset_at": earliest_reset,
        "earliest_reset_in_s": max(0, int(earliest_reset - now)) if earliest_reset is not None else None,
        "windows": windows,
        "updated_at": float(pool_row["updated_at"] or 0.0),
    }


class QuotaMonitor:
    """High-level coordinator over RoomBus SQLite for P3-B quota management."""

    def __init__(self, bus: Any) -> None:
        self.bus = bus
        self._last_manual_collect = 0.0
        self._last_auto_collect = 0.0
        self._collect_lock = threading.Lock()
        self._collect_exec_lock = threading.Lock()

    def _state_dir(self) -> Path:
        st = getattr(self.bus, "state", None)
        folder = getattr(st, "folder", None) if st is not None else None
        if folder:
            return Path(folder)
        return Path(self.bus.db_path).resolve().parent

    def _is_default_user_state_dir(self) -> bool:
        try:
            from .oauth import default_user_data_dir
            sd = self._state_dir().resolve(strict=False)
            default_dir = default_user_data_dir().resolve(strict=False)
            if os.path.normcase(os.path.realpath(str(sd))) == os.path.normcase(
                os.path.realpath(str(default_dir))
            ):
                return True
            if os.environ.get("PYTEST_CURRENT_TEST"):
                return False
            if sd.name == ".state" and (
                (sd.parent / "pyproject.toml").is_file() or (sd.parent / "start-public.py").is_file()
            ):
                return True
            if sd.name == "OpenComputerUse-FullAccess" or sd.parent.name == "OpenComputerUse-FullAccess":
                return True
            return False
        except Exception:
            return False

    def _extract_profile_home(self, profile_path: Path, kind: str) -> tuple[str, str]:
        """Resolve real desktop profile JSON schemas without falling back to global env vars (B01)."""
        try:
            data = json.loads(profile_path.read_text(encoding="utf-8-sig"))
        except Exception:
            return "", ""
        if not isinstance(data, dict):
            return "", ""

        kind_l = str(kind or "").strip().lower()
        key_order_by_kind: dict[str, tuple[str, ...]] = {
            "antigravity": ("home", "isolation_root", "home_path_resolved", "home_dir", "home_path", "user_data_dir"),
            "codex": ("isolation_root", "codex_home", "home_path_resolved", "home_dir", "home_path", "config_dir", "home", "user_data_dir"),
            "claude-code": ("isolation_root", "claude_config_dir", "home_path_resolved", "home_dir", "home_path", "config_dir", "home", "user_data_dir"),
            "opencode": ("isolation_root", "config_dir", "home_path_resolved", "home_dir", "home_path", "home", "user_data_dir"),
        }
        key_order = key_order_by_kind.get(
            kind_l,
            ("isolation_root", "user_data_dir", "home_path_resolved", "home_dir", "home_path", "config_dir", "home"),
        )
        matched_key = ""
        raw_val = ""
        for k in key_order:
            v = str(data.get(k) or "").strip()
            if v and os.path.isabs(v):
                raw_val = v
                matched_key = k
                break
        if not raw_val:
            return "", ""

        p = Path(raw_val)
        if kind_l == "codex":
            if (p / ".codex").is_dir() and not (
                (p / "sessions").is_dir() or (p / "config.toml").is_file() or (p / "auth.json").is_file()
            ):
                return str(p / ".codex"), f"profile:{matched_key}+.codex"
        elif kind_l == "claude-code":
            if (p / ".credentials.json").is_file() or (p / "projects").is_dir():
                return str(p), f"profile:{matched_key}"
            if (p / ".claude").is_dir() or (p / ".claude.json").is_file():
                return str(p / ".claude"), f"profile:{matched_key}+.claude"
        return str(p), f"profile:{matched_key}"

    def sync_discovered_instances(
        self,
        *,
        now: float | None = None,
        include_default_homes: bool | None = None,
    ) -> int:
        """Populate ``instance_quota`` from profiles, room bindings/members and default CLI homes (B01)."""
        ts = float(now if now is not None else time.time())
        state_dir = self._state_dir()
        discovered: dict[str, dict[str, str]] = {}

        # 1. Profile files under state_dir.
        try:
            from . import instance_identity
            supported_kinds = sorted(instance_identity.SUPPORTED_INSTANCE_KINDS)
        except Exception:
            supported_kinds = ["antigravity", "claude-code", "codex", "opencode"]

        profile_roots: list[Path] = [state_dir]
        if self._is_default_user_state_dir():
            try:
                from .oauth import default_user_data_dir
                user_dir = default_user_data_dir()
                if os.path.normcase(os.path.realpath(str(user_dir))) != os.path.normcase(os.path.realpath(str(state_dir))):
                    profile_roots.append(user_dir)
            except Exception:
                pass

        for p_root in profile_roots:
            for kind in supported_kinds:
                folder = (p_root / "antigravity-profiles") if kind == "antigravity" else (p_root / "agent-profiles" / kind)
                try:
                    if not folder.is_dir() or folder.is_symlink():
                        continue
                    files = sorted(folder.iterdir(), key=lambda p: p.name)
                except OSError:
                    continue
                for rec in files:
                    if rec.suffix.lower() != ".json" or not rec.is_file() or rec.is_symlink():
                        continue
                    stem = rec.stem
                    if len(stem) != 64 or any(c not in "0123456789abcdef" for c in stem.lower()):
                        continue
                    mk = f"inst:{kind}:{stem.lower()}"
                    if mk in discovered:
                        continue
                    home_val, home_src = self._extract_profile_home(rec, kind)
                    discovered[mk] = {
                        "member_key": mk,
                        "kind": kind,
                        "home_path_resolved": home_val,
                        "home_source": home_src,
                    }

        # 2. Bound/active DB members and identity bindings.
        inserted_or_updated = 0
        with self.bus._tx(write=True) as conn:
            ensure_quota_schema(conn)
            for tbl_sql in (
                "SELECT DISTINCT member_key FROM room_identity_bindings WHERE member_kind='instance' AND member_key LIKE 'inst:%'",
                "SELECT DISTINCT member_key FROM room_members WHERE active=1 AND member_kind='instance' AND member_key LIKE 'inst:%'",
            ):
                try:
                    rows = conn.execute(tbl_sql).fetchall()
                except sqlite3.Error:
                    rows = []
                for r in rows:
                    mk = str(r[0] or "").strip()
                    if not mk.startswith("inst:") or mk in discovered:
                        continue
                    rest = mk[5:]
                    kind, _, _ = rest.partition(":")
                    if not kind:
                        continue
                    discovered[mk] = {
                        "member_key": mk,
                        "kind": kind,
                        "home_path_resolved": "",
                        "home_source": "room_binding",
                    }

            # 3. Default CLI homes only for the real default user data dir (never pollute tmp_path tests).
            use_defaults = (
                bool(include_default_homes)
                if include_default_homes is not None
                else (self._is_default_user_state_dir() and os.environ.get("OCU_QUOTA_DISABLE_DEFAULT_HOMES") != "1")
            )
            if use_defaults:
                # Only suppress default CLI home discovery for kinds that actually have a resolved HOME.
                existing_kinds_with_home = {v["kind"] for v in discovered.values() if v.get("home_path_resolved")}
                home_root = Path.home()
                default_candidates = (
                    ("codex", "inst:codex:default", Path(os.environ.get("CODEX_HOME") or (home_root / ".codex"))),
                    ("claude-code", "inst:claude-code:default", Path(os.environ.get("CLAUDE_CONFIG_DIR") or (home_root / ".claude"))),
                    ("opencode", "inst:opencode:default", Path(os.environ.get("OPENCODE_CONFIG_DIR") or (home_root / ".local" / "share" / "opencode"))),
                    ("antigravity", "inst:antigravity:default", home_root / ".gemini" / "antigravity"),
                )
                for d_kind, d_mk, d_path in default_candidates:
                    if d_kind in existing_kinds_with_home:
                        continue
                    try:
                        if d_path.is_dir():
                            discovered[d_mk] = {
                                "member_key": d_mk,
                                "kind": d_kind,
                                "home_path_resolved": str(d_path),
                                "home_source": "default_home",
                            }
                    except OSError:
                        continue

            # Deduplicate default instances whose normalized home matches a discovered profile instance.
            def _norm_home_path(raw: str) -> str:
                if not raw:
                    return ""
                try:
                    return os.path.normcase(os.path.realpath(raw))
                except OSError:
                    return os.path.normcase(raw)

            profile_homes_by_kind: dict[str, set[str]] = {}
            for mk_k, info_v in discovered.items():
                hp_v = info_v.get("home_path_resolved")
                if not mk_k.endswith(":default") and hp_v:
                    bucket = profile_homes_by_kind.setdefault(info_v["kind"], set())
                    bucket.add(_norm_home_path(hp_v))
                    # OpenCode keeps profile config at .config/opencode while opencode.db lives at
                    # .local/share/opencode; treat both as owned by this profile for :default dedup
                    # without rewriting home_path_resolved.
                    if info_v["kind"] == "opencode":
                        hp_p = Path(hp_v)
                        if hp_p.name.lower() == "opencode" and hp_p.parent.name.lower() == ".config":
                            bucket.add(_norm_home_path(str(hp_p.parent.parent / ".local" / "share" / "opencode")))
            for mk_k in list(discovered.keys()):
                if mk_k.endswith(":default"):
                    inf = discovered[mk_k]
                    if _norm_home_path(inf.get("home_path_resolved") or "") in profile_homes_by_kind.get(inf["kind"], set()):
                        del discovered[mk_k]
                        conn.execute("DELETE FROM instance_quota WHERE member_key = ?", (mk_k,))

            # Also remove previously persisted :default DB rows whose normalized home now matches a profile instance.
            if profile_homes_by_kind:
                for db_mk, db_kind, db_home in conn.execute(
                    "SELECT member_key, kind, home_path_resolved FROM instance_quota WHERE member_key LIKE 'inst:%:default'"
                ).fetchall():
                    if _norm_home_path(str(db_home or "")) in profile_homes_by_kind.get(str(db_kind or ""), set()):
                        conn.execute("DELETE FROM instance_quota WHERE member_key = ?", (str(db_mk),))

            for mk, info in discovered.items():
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO instance_quota (
                        member_key, kind, profile_fingerprint, pool_key, manual_pool_key,
                        home_path_resolved, home_source, collector_kind, capability,
                        allow_dispatch_spawn, last_collect_at, collect_status, collect_message, updated_at
                    ) VALUES (?, ?, '', '', '', ?, ?, 'unsupported', 'unsupported_kind', 0, NULL, 'pending_observation', '', ?)
                    """,
                    (mk, info["kind"], info["home_path_resolved"], info["home_source"], ts),
                )
                if cur.rowcount == 1:
                    inserted_or_updated += 1
                elif info["home_path_resolved"]:
                    if info["home_source"].startswith("profile:"):
                        u = conn.execute(
                            """
                            UPDATE instance_quota
                            SET home_path_resolved = ?, home_source = ?, updated_at = ?
                            WHERE member_key = ? AND (home_path_resolved IS NULL OR home_path_resolved = '' OR home_path_resolved != ?)
                            """,
                            (info["home_path_resolved"], info["home_source"], ts, mk, info["home_path_resolved"]),
                        )
                    else:
                        u = conn.execute(
                            """
                            UPDATE instance_quota
                            SET home_path_resolved = ?, home_source = ?, updated_at = ?
                            WHERE member_key = ? AND (home_path_resolved IS NULL OR home_path_resolved = '')
                            """,
                            (info["home_path_resolved"], info["home_source"], ts, mk),
                        )
                    inserted_or_updated += int(u.rowcount or 0)
        return inserted_or_updated

    def _hub_runtime_pid(self) -> int | None:
        try:
            hr_path = Path(self.bus.db_path).resolve().parent / "hub-runtime.json"
            if not hr_path.is_file():
                return None
            obj = json.loads(hr_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(obj, dict):
                pid_val = int(obj.get("pid") or 0)
                return pid_val if pid_val > 0 else None
        except Exception:
            return None
        return None

    def _is_active_hub_process(self) -> bool:
        return self._hub_runtime_pid() == os.getpid()

    def renew_hub_lease_if_owner(self, now: float | None = None, *, lease_s: float = 45.0) -> bool:
        """Keep the global quota collector lease held continuously by the active HTTP hub."""
        if not self._is_active_hub_process():
            return False
        ts = float(now if now is not None else time.time())
        try:
            with self.bus._tx(write=True) as conn:
                ensure_quota_schema(conn)
                return acquire_lease(conn, os.getpid(), now=ts, lease_s=lease_s, force_takeover=True)
        except Exception:
            return False

    def _prune_orphan_home_pools_tx(self, conn: sqlite3.Connection) -> int:
        """Re-link historical daily usage and remove dead orphan home_dir_assumed pools."""
        inst_rows_for_prune = conn.execute(
            "SELECT kind, pool_key, manual_pool_key, home_path_resolved FROM instance_quota"
        ).fetchall()
        referenced_pks: set[str] = set()
        bound_kinds: set[str] = set()
        active_pool_by_kind_home: dict[tuple[str, str], str] = {}
        for ir in inst_rows_for_prune:
            kind_v = str(ir[0] or "").strip().lower()
            pk_v = str(ir[1] or "").strip()
            mpk_v = str(ir[2] or "").strip()
            home_v = str(ir[3] or "").strip()
            eff_v = mpk_v or pk_v
            if pk_v:
                referenced_pks.add(pk_v)
                bound_kinds.add(kind_v)
            if mpk_v:
                referenced_pks.add(mpk_v)
                bound_kinds.add(kind_v)
            if eff_v and home_v:
                active_pool_by_kind_home[(kind_v, compute_home_key_hash(home_v))] = eff_v
        if not bound_kinds:
            return 0
        orphan_pks = [
            str(pr[0])
            for pr in conn.execute(
                "SELECT pool_key, kind, identity_basis FROM quota_pools"
            ).fetchall()
            if str(pr[2] or "") == "home_dir_assumed"
            and str(pr[1] or "").strip().lower() in bound_kinds
            and str(pr[0]) not in referenced_pks
        ]
        if not orphan_pks:
            return 0
        ph = ",".join("?" for _ in orphan_pks)
        if active_pool_by_kind_home:
            for (dkind, dhash), target_pk in active_pool_by_kind_home.items():
                conn.execute(
                    f"UPDATE quota_daily_usage SET pool_key = ? "
                    f"WHERE pool_key IN ({ph}) AND lower(kind) = ? AND home_key_hash = ?",
                    (target_pk, *orphan_pks, dkind, dhash),
                )
        conn.execute(f"DELETE FROM quota_windows WHERE pool_key IN ({ph})", tuple(orphan_pks))
        conn.execute(f"DELETE FROM quota_alerts WHERE pool_key IN ({ph})", tuple(orphan_pks))
        conn.execute(f"DELETE FROM quota_pools WHERE pool_key IN ({ph})", tuple(orphan_pks))
        return len(orphan_pks)

    def _salt(self) -> bytes:
        # Anchor salt beside interop.db so Safe/Full/Desktop modes sharing one DB
        # derive identical pool_keys across restarts (tests stay isolated in tmp_path).
        return load_or_create_salt(Path(self.bus.db_path).resolve().parent)

    def tick(self, now: float | None = None, *, collector_overrides: dict[str, Any] | None = None) -> dict[str, Any]:
        """Run periodic lease-guarded watchdog & local collectors (never calls cloud by default)."""
        ts = float(now if now is not None else time.time())
        hub_pid = self._hub_runtime_pid()
        is_hub = hub_pid == os.getpid()
        with self.bus._tx(write=True) as conn:
            ensure_quota_schema(conn)
            recompute_all_pools_exhaustion_tx(conn, now=ts)
            released = reset_stale_half_open_tx(conn, now=ts)
            if not is_hub and hub_pid is not None and _pid_is_alive(hub_pid):
                return {"ok": True, "ran": False, "reason": "hub_owns_collector", "half_open_released": released}
            got_lease = acquire_lease(
                conn,
                os.getpid(),
                now=ts,
                lease_s=45.0 if is_hub else DEFAULT_LEASE_S,
                force_takeover=is_hub,
            )
        if not got_lease:
            return {"ok": True, "ran": False, "reason": "lease_held_by_other", "half_open_released": released}
        if ts - self._last_auto_collect < DEFAULT_COLLECT_INTERVAL_S and collector_overrides is None:
            return {"ok": True, "ran": False, "reason": "interval_not_elapsed", "half_open_released": released}
        self._last_auto_collect = ts
        res = self.collect_now(now=ts, enforce_throttle=False, collector_overrides=collector_overrides)
        res["half_open_released"] = released
        return res

    def _load_cursors_map(self, conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
        cursors_map: dict[str, dict[str, Any]] = {}
        has_cur_tbl = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='quota_cursors'"
        ).fetchone() is not None
        if not has_cur_tbl:
            return cursors_map
        for cr in conn.execute(
            "SELECT collector_id, byte_offset, file_size, mtime_ns, cursor_meta_json FROM quota_cursors"
        ).fetchall():
            try:
                cmeta = json.loads(cr[4] or "{}")
                if not isinstance(cmeta, dict):
                    cmeta = {}
            except Exception:
                cmeta = {}
            cursors_map[str(cr[0])] = {
                "byte_offset": int(cr[1] or 0),
                "file_size": int(cr[2] or 0),
                "mtime_ns": int(cr[3] or 0),
                "meta": cmeta,
            }
        return cursors_map

    def _source_for_kind(self, kind: str) -> str:
        kl = str(kind or "").lower()
        if kl == "codex":
            return "codex_jsonl"
        if kl in ("claude-code", "claude"):
            return "claude_jsonl"
        return ""

    def _load_prior_5h_tokens(self, conn: sqlite3.Connection, kind: str, home_path: str, ts: float) -> int | None:
        src = self._source_for_kind(kind)
        if not src or not home_path:
            return None
        has_bkt_tbl = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='quota_usage_minute_buckets'"
        ).fetchone() is not None
        if not has_bkt_tbl:
            return 0
        return query_sliding_window_tokens(
            conn,
            source=src,
            home_key_hash=compute_home_key_hash(home_path),
            window_s=5 * 3600.0,
            now=ts,
        )

    def _invalidate_legacy_estimated_5h_windows_tx(
        self,
        conn: sqlite3.Connection,
        *,
        source: str,
        home_key_hash: str,
        pool_key: str,
    ) -> int:
        """Delete stale legacy 5h estimated budget windows while preserving authoritative windows (I01-B)."""
        pool_keys: set[str] = set()
        if pool_key:
            pool_keys.add(pool_key)
        for r in conn.execute(
            "SELECT DISTINCT pool_key FROM quota_daily_usage WHERE source=? AND home_key_hash=? AND pool_key != ''",
            (source, home_key_hash),
        ).fetchall():
            if r[0]:
                pool_keys.add(str(r[0]))
        deleted = 0
        for pk in pool_keys:
            cur = conn.execute(
                """
                DELETE FROM quota_windows
                WHERE pool_key = ?
                  AND is_estimated = 1
                  AND source = 'estimated_budget'
                  AND window_key IN ('codex:estimated_5h', 'five_hour_estimated')
                """,
                (pk,),
            )
            deleted += int(cur.rowcount or 0)
        return deleted

    def _ensure_minute_buckets_backfilled(
        self,
        kind: str,
        home_path: str,
        eff_pk: str,
        cur_snapshot: dict[str, dict[str, Any]],
        ts: float,
    ) -> bool:
        """One-time Schema <=3 -> 4 minute-bucket rebuild for legacy advanced cursors (I01-A/B).

        Returns ``True`` iff historical 5h usage could not be completely reconstructed and
        the 5h estimation must be suppressed until ``valid_after``.
        """
        src = self._source_for_kind(kind)
        if not src or not home_path:
            return False
        home_hash = compute_home_key_hash(home_path)
        bf_key = f"minute_buckets_backfilled:{src}:{home_hash}"
        needs_legacy_cleanup = False

        with self.bus._tx(write=False) as conn:
            has_bkt_tbl = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='quota_usage_minute_buckets'"
            ).fetchone() is not None
            if not has_bkt_tbl:
                return False
            bf_state = get_setting(conn, bf_key, None)
            if isinstance(bf_state, dict):
                if bf_state.get("status") == "insufficient_history":
                    still_suppressed = ts < float(bf_state.get("valid_after") or 0.0)
                    if still_suppressed and not bf_state.get("windows_invalidated"):
                        needs_legacy_cleanup = True
                    else:
                        return still_suppressed
                else:
                    return False
            else:
                has_any_bucket = conn.execute(
                    "SELECT 1 FROM quota_usage_minute_buckets WHERE source=? AND home_key_hash=? LIMIT 1",
                    (src, home_hash),
                ).fetchone() is not None
                if has_any_bucket:
                    return False
                has_legacy_usage = conn.execute(
                    "SELECT 1 FROM quota_daily_usage WHERE source=? AND home_key_hash=? AND total_tokens > 0 LIMIT 1",
                    (src, home_hash),
                ).fetchone() is not None
                if not has_legacy_usage:
                    return False

        # Round-5 Opt 1: idempotently clean legacy 100% estimated windows for pre-existing insufficient_history states.
        if needs_legacy_cleanup:
            with self.bus._tx(write=True) as conn:
                ensure_quota_schema(conn)
                cur_state = get_setting(conn, bf_key, None)
                if isinstance(cur_state, dict) and cur_state.get("status") == "insufficient_history":
                    still_suppressed = ts < float(cur_state.get("valid_after") or 0.0)
                    if still_suppressed and not cur_state.get("windows_invalidated"):
                        self._invalidate_legacy_estimated_5h_windows_tx(
                            conn, source=src, home_key_hash=home_hash, pool_key=eff_pk
                        )
                        updated = dict(cur_state)
                        updated["windows_invalidated"] = True
                        set_setting_tx(conn, bf_key, updated, ts)
                    return still_suppressed
            return False

        from .quota_collectors import backfill_recent_minute_buckets

        backfilled, complete, scanned_by_day = backfill_recent_minute_buckets(
            kind, home_path, cursors=cur_snapshot, window_s=5 * 3600.0, now=ts
        )
        with self.bus._tx(write=True) as conn:
            ensure_quota_schema(conn)
            bf_state = get_setting(conn, bf_key, None)
            if isinstance(bf_state, dict):
                if bf_state.get("status") == "insufficient_history":
                    still_suppressed = ts < float(bf_state.get("valid_after") or 0.0)
                    if still_suppressed and not bf_state.get("windows_invalidated"):
                        self._invalidate_legacy_estimated_5h_windows_tx(
                            conn, source=src, home_key_hash=home_hash, pool_key=eff_pk
                        )
                        updated = dict(bf_state)
                        updated["windows_invalidated"] = True
                        set_setting_tx(conn, bf_key, updated, ts)
                    return still_suppressed
                return False
            has_any_bucket = conn.execute(
                "SELECT 1 FROM quota_usage_minute_buckets WHERE source=? AND home_key_hash=? LIMIT 1",
                (src, home_hash),
            ).fetchone() is not None
            if has_any_bucket:
                return False

            # Round-5 Imp 1: detect partial log deletion by reconciling scanned per-day totals against quota_daily_usage.
            if complete:
                today_str = time.strftime("%Y-%m-%d", time.localtime(ts))
                window_start_day = time.strftime("%Y-%m-%d", time.localtime(ts - 5 * 3600.0))
                for chk_day in sorted({today_str, window_start_day}):
                    d_rows = conn.execute(
                        "SELECT model, total_tokens FROM quota_daily_usage WHERE source=? AND home_key_hash=? AND day=?",
                        (src, home_hash, chk_day),
                    ).fetchall()
                    if not d_rows:
                        continue
                    has_specific = any(str(dr[0] or "") != "__all__" for dr in d_rows)
                    daily_tok = sum(
                        int(dr[1] or 0)
                        for dr in d_rows
                        if (str(dr[0] or "") != "__all__" if has_specific else True)
                    )
                    if daily_tok > 0 and int(scanned_by_day.get(chk_day, 0)) < daily_tok:
                        complete = False
                        break

            if complete and backfilled:
                upsert_minute_buckets_incremental(
                    conn,
                    source=src,
                    home_key_hash=home_hash,
                    pool_key=eff_pk,
                    buckets=backfilled,
                    now=ts,
                )
                set_setting_tx(conn, bf_key, {"ts": ts, "status": "rebuilt"}, ts)
                return False
            if not complete:
                # I01-A/B & R5-Imp 1: never mark partial backfill as rebuilt; invalidate misleading legacy 5h estimates.
                self._invalidate_legacy_estimated_5h_windows_tx(
                    conn, source=src, home_key_hash=home_hash, pool_key=eff_pk
                )
                set_setting_tx(
                    conn,
                    bf_key,
                    {
                        "ts": ts,
                        "status": "insufficient_history",
                        "valid_after": ts + 5 * 3600.0,
                        "windows_invalidated": True,
                    },
                    ts,
                )
                return True
            yesterday = time.strftime("%Y-%m-%d", time.localtime(ts - 86400.0))
            has_recent_usage = conn.execute(
                "SELECT 1 FROM quota_daily_usage WHERE source=? AND home_key_hash=? AND day >= ? AND total_tokens > 0 LIMIT 1",
                (src, home_hash, yesterday),
            ).fetchone() is not None
            if has_recent_usage:
                # I01-B: delete pre-existing misleading 100% estimated 5h window in the same tx.
                self._invalidate_legacy_estimated_5h_windows_tx(
                    conn, source=src, home_key_hash=home_hash, pool_key=eff_pk
                )
                set_setting_tx(
                    conn,
                    bf_key,
                    {
                        "ts": ts,
                        "status": "insufficient_history",
                        "valid_after": ts + 5 * 3600.0,
                        "windows_invalidated": True,
                    },
                    ts,
                )
                return True
            set_setting_tx(conn, bf_key, {"ts": ts, "status": "rebuilt_empty"}, ts)
            return False

    def collect_now(
        self,
        *,
        now: float | None = None,
        enforce_throttle: bool = True,
        collector_overrides: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ts = float(now if now is not None else time.time())
        with self._collect_lock:
            if enforce_throttle and (ts - self._last_manual_collect < MANUAL_COLLECT_MIN_INTERVAL_S):
                return {
                    "ok": True,
                    "collected": 0,
                    "throttled": True,
                    "retry_after_ms": int((MANUAL_COLLECT_MIN_INTERVAL_S - (ts - self._last_manual_collect)) * 1000),
                }
            self._last_manual_collect = ts

        from .quota_collectors import collect_instance_quota

        # B02: serialize the full read -> collect -> commit cycle within this monitor instance.
        with self._collect_exec_lock:
            try:
                self.sync_discovered_instances(now=ts)
            except Exception:
                pass

            with self.bus._tx(write=False) as conn:
                has_tbl = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='instance_quota'"
                ).fetchone() is not None
                if not has_tbl:
                    return {"ok": True, "collected": 0, "instances": []}
                inst_rows = [dict(r) for r in conn.execute("SELECT * FROM instance_quota").fetchall()]
                cloud_enabled = bool(get_setting(conn, "cloud_api_enabled", False))
                budgets = {
                    str(r["pool_key"]): get_pool_budget(conn, str(r["pool_key"]))
                    for r in inst_rows
                    if r.get("pool_key")
                }

            # B02: group instances sharing the same (kind, normalized_home) so each HOME is scanned once.
            groups: list[list[dict[str, Any]]] = []
            group_idx: dict[tuple[str, str], int] = {}
            for inst in inst_rows:
                norm_home = _normalize_home_path(str(inst.get("home_path_resolved") or ""))
                if norm_home:
                    gkey = (str(inst.get("kind") or "").lower(), norm_home)
                    if gkey in group_idx:
                        groups[group_idx[gkey]].append(inst)
                    else:
                        group_idx[gkey] = len(groups)
                        groups.append([inst])
                else:
                    groups.append([inst])

            salt = self._salt()
            collected = 0
            errors = 0
            results: list[dict[str, Any]] = []
            for grp in groups:
                primary = grp[0]
                p_kind = str(primary.get("kind") or "").lower()
                p_home = str(primary.get("home_path_resolved") or "").strip()
                allow_ag_mock = (
                    p_kind == "antigravity"
                    and bool(collector_overrides and collector_overrides.get("ag_rpc_fetcher"))
                )
                # B01: unresolved empty-HOME instances stay pending & uncollected (never share a blank pool).
                if not p_home and not allow_ag_mock:
                    for mem in grp:
                        results.append({
                            "member_key": mem["member_key"],
                            "status": "unresolved_home",
                            "skipped": True,
                        })
                    continue

                eff_pk = str(primary.get("manual_pool_key") or primary.get("pool_key") or "")
                if not eff_pk and p_home:
                    eff_pk = compute_pool_key(salt, p_kind, p_home)
                budget_tok = budgets.get(eff_pk) if eff_pk else None
                try:
                    sample: dict[str, Any] | None = None
                    applied = False
                    for _attempt in range(2):
                        with self.bus._tx(write=False) as conn:
                            cur_snapshot = self._load_cursors_map(conn)
                        suppress_5h = self._ensure_minute_buckets_backfilled(
                            p_kind, p_home, eff_pk, cur_snapshot, ts
                        )
                        with self.bus._tx(write=False) as conn:
                            prior_5h = self._load_prior_5h_tokens(conn, p_kind, p_home, ts)
                            if eff_pk and budget_tok is None:
                                budget_tok = get_pool_budget(conn, eff_pk)
                        expected_cursors = {
                            cid: (int(c["byte_offset"]), int(c["file_size"]), int(c["mtime_ns"]))
                            for cid, c in cur_snapshot.items()
                        }
                        sample = collect_instance_quota(
                            primary,
                            salt=salt,
                            now=ts,
                            budget_tokens=budget_tok,
                            cloud_api_enabled=cloud_enabled,
                            cursors=cur_snapshot,
                            prior_recent_5h_tokens=prior_5h,
                            suppress_5h_estimate=suppress_5h,
                            collector_overrides=collector_overrides,
                        )
                        apply_res = self.apply_collect_result(
                            sample, now=ts, expected_cursors=expected_cursors
                        )
                        if apply_res and apply_res.get("stale_cursor_conflict"):
                            # Another monitor/process advanced the cursor while we scanned; reload and retry once.
                            continue
                        applied = True
                        break
                    if not applied or sample is None:
                        for mem in grp:
                            results.append({
                                "member_key": mem["member_key"],
                                "status": "cursor_conflict",
                                "skipped": True,
                            })
                        continue

                    collected += 1
                    results.append({"member_key": primary["member_key"], "status": sample["collect_status"]})
                    # Propagate instance metadata & pool binding to sibling instances sharing this HOME
                    # WITHOUT re-adding daily_usage, minute_buckets, or re-writing cursors.
                    for sib in grp[1:]:
                        sib_sample = dict(sample)
                        sib_sample["member_key"] = sib["member_key"]
                        sib_sample["daily_usage"] = []
                        sib_sample["minute_buckets"] = []
                        sib_sample["cursors"] = []
                        self.apply_collect_result(sib_sample, now=ts, expected_cursors=None)
                        collected += 1
                        results.append({"member_key": sib["member_key"], "status": sample["collect_status"], "shared_home_deduped": True})
                except Exception as exc:
                    for mem in grp:
                        errors += 1
                        results.append({"member_key": mem["member_key"], "status": "error", "error": type(exc).__name__})
            try:
                with self.bus._tx(write=True) as conn:
                    self._prune_orphan_home_pools_tx(conn)
            except Exception:
                pass
            return {"ok": True, "collected": collected, "errors": errors, "results": results, "cloud_api_enabled": cloud_enabled}

    def apply_collect_result(
        self,
        sample: dict[str, Any],
        *,
        now: float | None = None,
        expected_cursors: dict[str, tuple[int, int, int]] | None = None,
    ) -> dict[str, Any]:
        ts = float(now if now is not None else time.time())
        mk = str(sample["member_key"])
        kind = str(sample.get("kind") or "unknown")
        auto_pk = str(sample.get("pool_key") or "")
        home_path = str(sample.get("home_path_resolved") or "")

        with self.bus._tx(write=True) as conn:
            ensure_quota_schema(conn)
            # B02: optimistic CAS check on persisted cursors to prevent concurrent double-counting.
            if expected_cursors is not None and sample.get("cursors"):
                for cur in sample["cursors"]:
                    cid = str(cur.get("collector_id") or "")
                    if not cid:
                        continue
                    db_row = conn.execute(
                        "SELECT byte_offset, file_size, mtime_ns FROM quota_cursors WHERE collector_id=?",
                        (cid,),
                    ).fetchone()
                    db_sig = None if db_row is None else (
                        int(db_row[0] or 0),
                        int(db_row[1] or 0),
                        int(db_row[2] or 0),
                    )
                    exp_sig = expected_cursors.get(cid)
                    if db_sig != exp_sig:
                        return {"applied": False, "stale_cursor_conflict": True}

            cur_inst = conn.execute(
                "SELECT manual_pool_key, allow_dispatch_spawn FROM instance_quota WHERE member_key=?",
                (mk,),
            ).fetchone()
            manual_pk = str(cur_inst[0] or "") if cur_inst is not None else ""
            allow_spawn = int(cur_inst[1] or 0) if cur_inst is not None else 0
            eff_pk = manual_pk or auto_pk
            basis = "manual_merged" if manual_pk else str(sample.get("identity_basis") or "home_dir_assumed")

            if eff_pk:
                upsert_pool_tx(conn, pool_key=eff_pk, kind=kind, identity_basis=basis, now=ts)

            conn.execute(
                """
                INSERT INTO instance_quota (
                    member_key, kind, profile_fingerprint, pool_key, manual_pool_key,
                    home_path_resolved, home_source, collector_kind, capability,
                    allow_dispatch_spawn, last_collect_at, collect_status, collect_message, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(member_key) DO UPDATE SET
                    kind = excluded.kind,
                    pool_key = CASE WHEN excluded.pool_key != '' THEN excluded.pool_key ELSE instance_quota.pool_key END,
                    home_path_resolved = CASE WHEN excluded.home_path_resolved != '' THEN excluded.home_path_resolved ELSE instance_quota.home_path_resolved END,
                    home_source = CASE WHEN excluded.home_source != '' THEN excluded.home_source ELSE instance_quota.home_source END,
                    collector_kind = excluded.collector_kind,
                    capability = excluded.capability,
                    last_collect_at = excluded.last_collect_at,
                    collect_status = excluded.collect_status,
                    collect_message = excluded.collect_message,
                    updated_at = excluded.updated_at
                """,
                (
                    mk, kind, str(sample.get("profile_fingerprint") or ""), eff_pk, manual_pk,
                    home_path, str(sample.get("home_source") or ""), str(sample.get("collector_kind") or "unsupported"),
                    str(sample.get("capability") or "unsupported_kind"), allow_spawn,
                    ts, str(sample.get("collect_status") or "pending_observation"),
                    str(sample.get("collect_message") or "")[:200], ts,
                ),
            )

            # Never overwrite pool exhaustion for ls_not_running / not_logged_in.
            if eff_pk:
                for w in sample.get("windows") or []:
                    upsert_window_tx(
                        conn,
                        pool_key=eff_pk,
                        window_key=str(w["window_key"]),
                        remaining_pct=w.get("remaining_pct"),
                        remaining_amount=w.get("remaining_amount"),
                        resets_at=w.get("resets_at"),
                        reset_window_minutes=w.get("reset_window_minutes"),
                        is_estimated=int(w.get("is_estimated") or 0),
                        estimate_basis=str(w.get("estimate_basis") or ""),
                        source=str(w.get("source") or "direct_file"),
                        confidence=str(w.get("confidence") or "medium"),
                        observed_at=w.get("observed_at"),
                        sampled_at=w.get("sampled_at") or ts,
                        stale=int(w.get("stale") or 0),
                        exhausted=int(w.get("exhausted") or 0),
                        meta=w.get("meta"),
                        now=ts,
                    )

            for u in sample.get("daily_usage") or []:
                mode = str(u.get("upsert_mode") or "incremental")
                pk_u = eff_pk if str(u.get("granularity") or "config_home") != "workspace_device_aggregate" else str(u.get("pool_key") or "device_local")
                kwargs = dict(
                    day=str(u["day"]),
                    source=str(u["source"]),
                    home_key_hash=str(u["home_key_hash"]),
                    pool_key=pk_u,
                    member_key=str(u.get("member_key") or mk),
                    kind=str(u.get("kind") or kind),
                    model=str(u.get("model") or "__all__"),
                    granularity=str(u.get("granularity") or "config_home"),
                    input_tokens=int(u.get("input_tokens") or 0),
                    output_tokens=int(u.get("output_tokens") or 0),
                    cache_read_tokens=int(u.get("cache_read_tokens") or 0),
                    cache_write_tokens=int(u.get("cache_write_tokens") or 0),
                    reasoning_tokens=int(u.get("reasoning_tokens") or 0),
                    total_tokens=int(u.get("total_tokens") or 0),
                    now=ts,
                )
                if mode == "snapshot":
                    kwargs["cost_usd"] = u.get("cost_usd")
                    upsert_daily_usage_snapshot(conn, **kwargs)
                else:
                    upsert_daily_usage_incremental(conn, **kwargs)

            min_buckets = sample.get("minute_buckets") or []
            if min_buckets:
                b_src = str(min_buckets[0].get("source") or self._source_for_kind(kind))
                b_hash = str(min_buckets[0].get("home_key_hash") or compute_home_key_hash(home_path))
                upsert_minute_buckets_incremental(
                    conn,
                    source=b_src,
                    home_key_hash=b_hash,
                    pool_key=eff_pk,
                    buckets=min_buckets,
                    now=ts,
                )

            for cur in sample.get("cursors") or []:
                conn.execute(
                    """
                    INSERT INTO quota_cursors (collector_id, byte_offset, file_size, mtime_ns, cursor_meta_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(collector_id) DO UPDATE SET
                        byte_offset = excluded.byte_offset,
                        file_size = excluded.file_size,
                        mtime_ns = excluded.mtime_ns,
                        cursor_meta_json = excluded.cursor_meta_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        str(cur["collector_id"]),
                        int(cur.get("byte_offset") or 0),
                        int(cur.get("file_size") or 0),
                        int(cur.get("mtime_ns") or 0),
                        json.dumps(cur.get("meta") or {}, ensure_ascii=False),
                        ts,
                    ),
                )
        return {"applied": True, "stale_cursor_conflict": False}

    def quota_overview(self, *, days: int = 7, now: float | None = None) -> dict[str, Any]:
        """Local-user HTTP overview (includes local ``home_path_resolved`` for diagnostics)."""
        ts = float(now if now is not None else time.time())
        try:
            self.sync_discovered_instances(now=ts)
        except Exception:
            pass
        with self.bus._tx(write=True) as conn:
            ensure_quota_schema(conn)
            recompute_all_pools_exhaustion_tx(conn, now=ts)
            self._prune_orphan_home_pools_tx(conn)
            remote_mks: set[str] = set()
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='room_members'").fetchone() is not None:
                remote_mks = {
                    str(rr[0])
                    for rr in conn.execute("SELECT DISTINCT member_key FROM room_members WHERE member_kind='remote'").fetchall()
                }
            from .web_member_profiles import WEB_MEMBER_SLUGS
            pools = [
                _pool_state_snapshot(conn, r, ts)
                for r in conn.execute("SELECT * FROM quota_pools ORDER BY kind ASC, pool_key ASC").fetchall()
                if str(r["kind"] or "").lower() not in WEB_MEMBER_SLUGS
            ]
            instances = [
                {
                    "member_key": str(r["member_key"]),
                    "kind": str(r["kind"]),
                    "pool_key": str(r["pool_key"]),
                    "manual_pool_key": str(r["manual_pool_key"]),
                    "home_path_resolved": str(r["home_path_resolved"]),
                    "home_source": str(r["home_source"]),
                    "collector_kind": str(r["collector_kind"]),
                    "capability": str(r["capability"]),
                    "allow_dispatch_spawn": bool(r["allow_dispatch_spawn"]),
                    "last_collect_at": r["last_collect_at"],
                    "collect_status": str(r["collect_status"]),
                    "collect_message": str(r["collect_message"]),
                }
                for r in conn.execute("SELECT * FROM instance_quota ORDER BY kind ASC, member_key ASC").fetchall()
                if str(r["member_key"]) not in remote_mks
                and not str(r["member_key"]).startswith("oc:")
                and str(r["kind"] or "").lower() not in WEB_MEMBER_SLUGS
            ]
            alerts = [
                {
                    "alert_id": str(r["alert_id"]),
                    "pool_key": str(r["pool_key"]),
                    "window_key": str(r["window_key"]),
                    "level": str(r["level"]),
                    "remaining_pct": r["remaining_pct"],
                    "is_estimated": bool(r["is_estimated"]),
                    "resets_at": r["resets_at"],
                    "triggered_at": float(r["triggered_at"]),
                    "acknowledged": bool(r["acknowledged"]),
                }
                for r in conn.execute("SELECT * FROM quota_alerts ORDER BY triggered_at DESC LIMIT 50").fetchall()
            ]
            active_alerts = [a for a in alerts if not a["acknowledged"]]
            daily = query_daily_usage(conn, days=days, now=ts)
            settings = {k: get_setting(conn, k, v) for k, v in _DEFAULT_SETTINGS.items()}
        return {
            "ok": True,
            "server_time": ts,
            "pools": pools,
            "instances": instances,
            "alerts": alerts,
            "active_alerts": active_alerts,
            "daily_usage": daily,
            "settings": settings,
            "note": "home_path_resolved 仅限本机 local_user HTTP 诊断返回，MCP agent_quota 永不返回。",
        }

    def mcp_list_quota(self, *, room_id: str | None = None, days: int = 7, now: float | None = None) -> dict[str, Any]:
        """Desensitized quota summary for MCP ``agent_quota`` (zero local paths, zero salt)."""
        ts = float(now if now is not None else time.time())
        with self.bus._tx(write=False) as conn:
            has_tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='quota_pools'").fetchone() is not None
            if not has_tbl:
                return {"ok": True, "server_time": ts, "pools": [], "instances": [], "alerts": [], "daily_usage": {"days": days, "rows": [], "by_day": [], "total_tokens": 0, "cost_usd": None}}
            allowed_mks: set[str] | None = None
            if room_id:
                allowed_mks = {
                    str(r[0])
                    for r in conn.execute("SELECT member_key FROM room_members WHERE room_id=? AND active=1", (room_id,)).fetchall()
                }
            remote_mks: set[str] = set()
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='room_members'").fetchone() is not None:
                remote_mks = {
                    str(rr[0])
                    for rr in conn.execute("SELECT DISTINCT member_key FROM room_members WHERE member_kind='remote'").fetchall()
                }
            from .web_member_profiles import WEB_MEMBER_SLUGS
            inst_rows = conn.execute("SELECT * FROM instance_quota ORDER BY kind ASC, member_key ASC").fetchall()
            instances_out: list[dict[str, Any]] = []
            pool_keys_seen: set[str] = set()
            for r in inst_rows:
                mk = str(r["member_key"])
                rk_kind = str(r["kind"] or "").lower()
                if mk in remote_mks or mk.startswith("oc:") or rk_kind in WEB_MEMBER_SLUGS:
                    continue
                if allowed_mks is not None and mk not in allowed_mks:
                    continue
                pk = str(r["pool_key"] or "")
                if pk:
                    pool_keys_seen.add(pk)
                instances_out.append({
                    "member_key": mk,
                    "kind": str(r["kind"]),
                    "pool_short": pk[-8:] if pk else "",
                    "capability": str(r["capability"]),
                    "collect_status": str(r["collect_status"]),
                    "last_collect_at": r["last_collect_at"],
                })
            pools_out: list[dict[str, Any]] = []
            for pr in conn.execute("SELECT * FROM quota_pools ORDER BY kind ASC, pool_key ASC").fetchall():
                pk = str(pr["pool_key"])
                if allowed_mks is not None and pk not in pool_keys_seen:
                    continue
                snap = _pool_state_snapshot(conn, pr, ts)
                # Strip full pool_key hash? Keep pool_short and safe pool_label (no paths/salt/emails).
                pools_out.append({
                    "pool_short": snap["pool_short"],
                    "pool_label": snap["label"],
                    "kind": snap["kind"],
                    "identity_basis": snap["identity_basis"],
                    "quota_state": snap["quota_state"],
                    "exhausted": snap["exhausted"],
                    "remaining_pct_worst": snap["remaining_pct_worst"],
                    "earliest_reset_at": snap["earliest_reset_at"],
                    "countdown_s": snap["earliest_reset_in_s"],
                    "windows": [
                        {
                            "window_key": w["window_key"],
                            "remaining_pct": w["remaining_pct"],
                            "is_estimated": w["is_estimated"],
                            "resets_at": w["resets_at"],
                            "countdown_s": w["countdown_s"],
                            "stale": w["stale"],
                            "source": w["source"],
                        }
                        for w in snap["windows"]
                    ],
                })
            alerts_out = [
                {
                    "alert_id": str(r["alert_id"]),
                    "pool_short": str(r["pool_key"])[-8:],
                    "window_key": str(r["window_key"]),
                    "level": str(r["level"]),
                    "remaining_pct": r["remaining_pct"],
                    "is_estimated": bool(r["is_estimated"]),
                    "resets_at": r["resets_at"],
                    "triggered_at": float(r["triggered_at"]),
                    "acknowledged": bool(r["acknowledged"]),
                }
                for r in conn.execute("SELECT * FROM quota_alerts WHERE acknowledged=0 ORDER BY triggered_at DESC LIMIT 20").fetchall()
                if allowed_mks is None or str(r["pool_key"]) in pool_keys_seen
            ]
            daily = query_daily_usage(conn, days=days, now=ts)
            daily_safe = {
                "days": daily["days"],
                "by_day": daily["by_day"],
                "total_tokens": daily["total_tokens"],
                "cost_usd": daily["cost_usd"],
            }
        return {
            "ok": True,
            "server_time": ts,
            "pools": pools_out,
            "instances": instances_out,
            "alerts": alerts_out,
            "daily_usage": daily_safe,
        }

    def quota_action(self, body: dict[str, Any], *, now: float | None = None) -> dict[str, Any]:
        """Execute one of the 11 local_user-only governance actions (§4.2.1)."""
        ts = float(now if now is not None else time.time())
        action = str((body or {}).get("action") or "").strip()
        if action not in QUOTA_ACTIONS:
            from .room_bus import INVALID_ARGUMENT, RoomError
            raise RoomError(INVALID_ARGUMENT, f"不支持的额度治理动作: {action[:40]}", status_code=400)

        if action == "collect_now":
            return self.collect_now(now=ts, enforce_throttle=True)

        with self.bus._tx(write=True) as conn:
            ensure_quota_schema(conn)
            if action == "manual_unblock":
                pk = str(body.get("pool_key") or "").strip()
                minutes = max(1, min(1440, int(body.get("minutes") or 30)))
                until = ts + minutes * 60.0
                conn.execute("UPDATE quota_pools SET manual_override_until=?, updated_at=? WHERE pool_key=?", (until, ts, pk))
                return {"ok": True, "action": action, "pool_key": pk, "manual_override_until": until}

            if action == "manual_disable":
                pk = str(body.get("pool_key") or "").strip()
                disabled = 1 if bool(body.get("enabled", True)) else 0
                conn.execute("UPDATE quota_pools SET manual_disabled=?, updated_at=? WHERE pool_key=?", (disabled, ts, pk))
                return {"ok": True, "action": action, "pool_key": pk, "manual_disabled": bool(disabled)}

            if action == "merge_pools":
                pk = str(body.get("pool_key") or "").strip()
                other_pk = str(body.get("other_pool_key") or "").strip()
                if not pk or not other_pk:
                    from .room_bus import INVALID_ARGUMENT, RoomError
                    raise RoomError(INVALID_ARGUMENT, "merge_pools 需要 pool_key 与 other_pool_key。", status_code=400)
                conn.execute(
                    "UPDATE instance_quota SET manual_pool_key=?, pool_key=?, updated_at=? WHERE pool_key=? OR manual_pool_key=?",
                    (pk, pk, ts, other_pk, other_pk),
                )
                conn.execute(
                    "UPDATE instance_quota SET manual_pool_key=?, updated_at=? WHERE pool_key=?",
                    (pk, ts, pk),
                )
                conn.execute("UPDATE quota_pools SET identity_basis='manual_merged', updated_at=? WHERE pool_key=?", (ts, pk))
                return {"ok": True, "action": action, "pool_key": pk, "merged_from": other_pk, "identity_basis": "manual_merged"}

            if action in ("unmerge_pools", "unmerge_pool"):
                pk = str(body.get("pool_key") or "").strip()
                mk = str(body.get("member_key") or "").strip()
                salt = self._salt()
                if mk:
                    rows = conn.execute("SELECT member_key, kind, home_path_resolved FROM instance_quota WHERE member_key=?", (mk,)).fetchall()
                else:
                    rows = conn.execute("SELECT member_key, kind, home_path_resolved FROM instance_quota WHERE manual_pool_key=? OR pool_key=?", (pk, pk)).fetchall()
                unmerged = 0
                for r in rows:
                    auto_pk = compute_pool_key(salt, str(r[1]), str(r[2] or r[0]))
                    upsert_pool_tx(conn, pool_key=auto_pk, kind=str(r[1]), identity_basis="home_dir_assumed", now=ts)
                    conn.execute(
                        "UPDATE instance_quota SET manual_pool_key='', pool_key=?, updated_at=? WHERE member_key=?",
                        (auto_pk, ts, str(r[0])),
                    )
                    unmerged += 1
                return {"ok": True, "action": action, "unmerged": unmerged}

            if action == "set_dispatch_allowed":
                mk = str(body.get("member_key") or "").strip()
                allowed = 1 if bool(body.get("enabled", False)) else 0
                conn.execute("UPDATE instance_quota SET allow_dispatch_spawn=?, updated_at=? WHERE member_key=?", (allowed, ts, mk))
                return {"ok": True, "action": action, "member_key": mk, "allow_dispatch_spawn": bool(allowed)}

            if action == "set_manual_pool":
                mk = str(body.get("member_key") or "").strip()
                group = str(body.get("note") or body.get("manual_pool_key") or body.get("pool_key") or "").strip()
                row = conn.execute("SELECT kind FROM instance_quota WHERE member_key=?", (mk,)).fetchone()
                if row is None:
                    from .room_bus import MEMBER_NOT_FOUND, RoomError
                    raise RoomError(MEMBER_NOT_FOUND, "未找到对应实例的额度记录。", status_code=404)
                kind = str(row[0])
                manual_pk = group if group.startswith("qpool_") else compute_manual_pool_key(self._salt(), kind, group)
                upsert_pool_tx(conn, pool_key=manual_pk, kind=kind, identity_basis="manual_merged", now=ts)
                conn.execute(
                    "UPDATE instance_quota SET manual_pool_key=?, pool_key=?, updated_at=? WHERE member_key=?",
                    (manual_pk, manual_pk, ts, mk),
                )
                return {"ok": True, "action": action, "member_key": mk, "pool_key": manual_pk, "identity_basis": "manual_merged"}

            if action == "ack_alert":
                aid = str(body.get("alert_id") or "").strip()
                conn.execute("UPDATE quota_alerts SET acknowledged=1 WHERE alert_id=?", (aid,))
                return {"ok": True, "action": action, "alert_id": aid, "acknowledged": True}

            if action == "toggle_cloud_api":
                en = bool(body.get("enabled", False))
                set_setting_tx(conn, "cloud_api_enabled", en, ts)
                return {"ok": True, "action": action, "cloud_api_enabled": en}

            if action == "report_rate_limit":
                pk = str(body.get("pool_key") or "").strip()
                if not pk:
                    mk = str(body.get("member_key") or "").strip()
                    r = conn.execute("SELECT pool_key FROM instance_quota WHERE member_key=?", (mk,)).fetchone()
                    pk = str(r[0]) if r and r[0] else ""
                if not pk:
                    from .room_bus import INVALID_ARGUMENT, RoomError
                    raise RoomError(INVALID_ARGUMENT, "report_rate_limit 需要 pool_key 或已绑定的 member_key。", status_code=400)
                resets_at = body.get("resets_at")
                retry_after = body.get("retry_after_s") or body.get("minutes", 0) * 60
                return report_rate_limit_tx(
                    conn, pk,
                    resets_at=float(resets_at) if resets_at is not None else None,
                    retry_after_s=float(retry_after) if retry_after else None,
                    reason=str(body.get("note") or "runtime_429"),
                    now=ts,
                )

            if action == "set_pool_budget":
                pk = str(body.get("pool_key") or "").strip()
                tokens_budget = int(body.get("tokens_budget") or 0)
                set_setting_tx(conn, f"budget:{pk}", tokens_budget if tokens_budget > 0 else None, ts)
                return {"ok": True, "action": action, "pool_key": pk, "tokens_budget": tokens_budget}

        return {"ok": False, "error": "UNHANDLED_ACTION"}
