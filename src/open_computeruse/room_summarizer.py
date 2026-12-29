"""P3-A local extractive context summarization for OCU group-chat rooms.

Design constraints (§2.1.6, §3.3.1, §5.3.1):
- Zero network requests and zero model quota consumption by default (``backend='extractive'``).
  Optional ``llm`` backend is disabled by default and never runs automatically.
- Public-room isolation: ``scope`` is restricted to ``'public_room'`` by DDL ``CHECK``;
  summarization SQL filters strictly to ``visibility='room' AND revoked_at IS NULL``.
  Targeted/private messages never enter summaries.
- Member boundary isolation: context assembly filters summaries by
  ``start_seq >= rm.history_floor_seq`` so newly joined or rejoined members never
  receive pre-join or pre-leave summaries.
- Contiguous, gap-free, non-overlapping chains: empty or chitchat-only intervals
  still emit a constant placeholder segment (no side channel for private messages).
- Double secret-morphology scan via ``interop.scan_secret_morphology`` before storing.
- Strict "prepare outside write tx, commit inside short write tx" discipline.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping

from .interop import scan_secret_morphology

SUMMARY_SCHEMA_COMPONENT = "p3a"
SUMMARY_SCHEMA_VERSION = 3

SCOPE_PUBLIC_ROOM = "public_room"
SOURCE_EXTRACTIVE = "extractive"
EMPTY_PUBLIC_SEGMENT_TEXT = "（本区间无公共广播摘要要点）"
EMPTY_PUBLIC_SEGMENT_TOKENS = 10
SECRET_REDACTED_SEGMENT_TEXT = "[本段摘要触发密钥形态脱敏保护，相关片段已省略]"
SECRET_REDACTED_LINE = "[已按密钥形态脱敏保护省略]"
SUMMARY_NOTE = "摘要仅覆盖公共广播消息，定向消息请见下方原文；更早入房前或历史区间未包含在内"
TASK_LEDGER_NOTE = "任务状态请结合实时状态，本摘要仅反映段内文本"
TOKEN_ESTIMATE_METHOD = "chars_div_3_ceil"

SUMMARY_SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS room_context_summaries (
    segment_id TEXT PRIMARY KEY,
    room_id TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT 'public_room' CHECK (scope IN ('public_room')),
    start_seq INTEGER NOT NULL,
    end_seq INTEGER NOT NULL,
    summary_text TEXT NOT NULL,
    structured_json TEXT NOT NULL DEFAULT '{}',
    token_estimate INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'extractive' CHECK (source IN ('extractive', 'llm')),
    summary_version INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    UNIQUE (room_id, scope, start_seq, end_seq)
);
CREATE INDEX IF NOT EXISTS idx_room_sum_lookup ON room_context_summaries(room_id, scope, start_seq);

CREATE TABLE IF NOT EXISTS room_summary_cursor (
    room_id TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT 'public_room',
    next_start_seq INTEGER NOT NULL DEFAULT 1,
    last_run_at REAL NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY (room_id, scope)
);
"""

# ---------------------------------------------------------------------------
# Deterministic extraction patterns
# ---------------------------------------------------------------------------
_EDGE_PUNCT_RE = re.compile(r"^[\s，。！？；：、,.!?;:~～`\"'()（）\[\]{}【】<>《》—\-_=+*/\\|]+|[\s，。！？；：、,.!?;:~～`\"'()（）\[\]{}【】<>《》—\-_=+*/\\|]+$")
_CHITCHAT_RE = re.compile(
    r"^(?:收到|好的|好|好呀|好哒|好的呢|行|可以|没问题|嗯|嗯嗯|哦|啊|明白|了解|知道了|"
    r"赞|谢谢|感谢|辛苦了|收到啦|\+1|1|ok|okay|k|roger|ack|got it|lgtm|thx|thanks|yes|yep|sure|nice|cool)$",
    re.IGNORECASE,
)

_DECISION_RE = re.compile(
    r"(?:决定|方案定为|结论|拍板|采用|架构|最终方案|确认采用|共识|选定|确定为|"
    r"\bdecided\b|\bconclusion\b|\barchitecture\b|\bdecision\b)",
    re.IGNORECASE,
)
_CONSTRAINT_RE = re.compile(
    r"(?:禁止|不得|红线|不要改|约束|必须|严禁|不可|不准|勿改|不要动|"
    r"\bmust\b|\bnever\b|\bforbid\b|\bprohibit\b|do not modify|don't modify)",
    re.IGNORECASE,
)
_FILE_PATH_RE = re.compile(
    r"(?:(?:src|desktop|tests|docs|scripts)/[A-Za-z0-9_./-]+(?::\d+(?:-\d+)?)?)"
    r"|(?:[A-Za-z0-9_.-]+\.(?:py|cs|xaml|json|md|sql|ps1)(?::\d+(?:-\d+)?)?)"
)
_INTERFACE_RE = re.compile(
    r"(?:CREATE\s+TABLE|ALTER\s+TABLE|/_hub/|"
    r"\b(?:agent_sync|room_send|room_manage|agent_wait|room_file|agent_quota|hub_dispatch)\b)",
    re.IGNORECASE,
)
_TASK_RE = re.compile(
    r"(?:完成|验收|失败|报错|超时|待确认|待定|待办|阻塞|进度|交付|"
    r"\bTODO\b|\bFIXME\b|\bblocked\b|\bdone\b|\bfailed\b|\btimeout\b)",
    re.IGNORECASE,
)
_WHITESPACE_RE = re.compile(r"\s+")
_ALIAS_SAFE_RE = re.compile(r"[0-9a-fA-F]{40,}")


@dataclass(frozen=True)
class SummaryConfig:
    """Configuration for local deterministic context summarization."""

    keep_recent: int = 40
    seg_span: int = 200
    min_backlog: int = 160
    token_budget: int = 8000
    backend: str = SOURCE_EXTRACTIVE
    max_summary_chars: int = 12000
    max_gap_messages: int = 20
    max_gap_text_chars: int = 200
    recent_public_guard: int = 30
    max_line_chars: int = 220


def ensure_summary_schema(conn: sqlite3.Connection) -> None:
    """Idempotently create P3-A summary tables without breaking open transactions.

    Uses individual ``conn.execute()`` calls (never ``conn.executescript()``) so
    an enclosing ``BEGIN IMMEDIATE`` transaction is preserved atomically.
    """
    for raw in SUMMARY_SCHEMA_DDL.split(";"):
        stmt = raw.strip()
        if stmt:
            conn.execute(stmt)
    now = time.time()
    conn.execute(
        "INSERT INTO room_schema_migrations (component, version, applied_at) VALUES (?, ?, ?) "
        "ON CONFLICT(component) DO UPDATE SET version=MAX(version, excluded.version)",
        (SUMMARY_SCHEMA_COMPONENT, SUMMARY_SCHEMA_VERSION, now),
    )


def _compute_segment_source_digest(conn: sqlite3.Connection, room_id: str, start_seq: int, end_seq: int) -> str:
    """Compute a deterministic digest of source rows in ``[start_seq, end_seq]`` for TOCTOU guard."""
    rows = conn.execute(
        "SELECT seq, visibility, revoked_at, LENGTH(text) FROM room_messages "
        "WHERE room_id=? AND seq BETWEEN ? AND ? ORDER BY seq ASC",
        (room_id, int(start_seq), int(end_seq)),
    ).fetchall()
    payload = json.dumps(
        [(int(r[0]), str(r[1] or ""), r[2] is not None, int(r[3] or 0)) for r in rows],
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def invalidate_summaries_for_seqs_tx(
    conn: sqlite3.Connection,
    room_id: str,
    seqs: list[int] | set[int],
    now: float | None = None,
    *,
    prune_up_to_seq: int | None = None,
) -> int:
    """Invalidate summary segments overlapping revoked/pruned seqs inside the caller's tx (B09)."""
    has_tbl = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='room_context_summaries'"
    ).fetchone() is not None
    if not has_tbl:
        return 0
    ts = float(now if now is not None else time.time())
    deleted = 0
    seq_list = sorted({int(s) for s in (seqs or []) if s is not None})
    if prune_up_to_seq is not None:
        cur = conn.execute(
            "DELETE FROM room_context_summaries WHERE room_id=? AND scope=? AND end_seq <= ?",
            (room_id, SCOPE_PUBLIC_ROOM, int(prune_up_to_seq)),
        )
        deleted += int(cur.rowcount or 0)
    for s in seq_list:
        cur = conn.execute(
            "DELETE FROM room_context_summaries WHERE room_id=? AND scope=? AND start_seq <= ? AND end_seq >= ?",
            (room_id, SCOPE_PUBLIC_ROOM, s, s),
        )
        deleted += int(cur.rowcount or 0)

    if deleted > 0:
        has_cur = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='room_summary_cursor'"
        ).fetchone() is not None
        if has_cur:
            row_max = conn.execute(
                "SELECT MAX(end_seq) FROM room_context_summaries WHERE room_id=? AND scope=?",
                (room_id, SCOPE_PUBLIC_ROOM),
            ).fetchone()
            new_next = (int(row_max[0]) + 1) if (row_max is not None and row_max[0] is not None) else 1
            conn.execute(
                "UPDATE room_summary_cursor SET next_start_seq=?, updated_at=? WHERE room_id=? AND scope=?",
                (new_next, ts, room_id, SCOPE_PUBLIC_ROOM),
            )
    return deleted


def estimate_tokens(text: str) -> int:
    """Deterministic local token estimate without external tokenizers."""
    if not text:
        return 0
    return max(1, (len(text) + 2) // 3)


def _row_get(row: Any, key: str, default: Any = None) -> Any:
    if isinstance(row, Mapping):
        return row.get(key, default)
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return default


def _compact_one_line(text: str, max_chars: int = 220) -> str:
    compact = _WHITESPACE_RE.sub(" ", str(text or "")).strip()
    if len(compact) > max_chars:
        return compact[: max(1, max_chars - 1)] + "…"
    return compact


def _safe_alias(raw_alias: Any, sender_kind: str = "agent") -> str:
    if sender_kind == "local_user":
        return "我（本机用户）"
    if sender_kind == "system":
        return "系统"
    alias = _compact_one_line(str(raw_alias or "").strip(), 48)
    if not alias:
        return "成员"
    # Never expose raw long credential fingerprints in summaries.
    if _ALIAS_SAFE_RE.search(alias):
        return f"成员-{alias[-4:]}"
    return alias


def _is_chitchat(text: str) -> bool:
    raw = str(text or "").strip()
    if not raw:
        return True
    cleaned = _EDGE_PUNCT_RE.sub("", raw)
    if not cleaned:
        return True
    if len(cleaned) < 8 and _CHITCHAT_RE.match(cleaned):
        return True
    # Also filter bare "+1" / "收到" variants with trailing punctuation already stripped.
    if len(raw) < 8 and _CHITCHAT_RE.match(raw):
        return True
    return False


def _strip_paths_recursive(value: Any, strip_fn: Callable[[str], str]) -> Any:
    if isinstance(value, str):
        return strip_fn(value)
    if isinstance(value, list):
        return [_strip_paths_recursive(v, strip_fn) for v in value]
    if isinstance(value, dict):
        return {k: _strip_paths_recursive(v, strip_fn) for k, v in value.items()}
    return value


def _extract_file_refs(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in _FILE_PATH_RE.finditer(text):
        ref = match.group(0).rstrip(".,;:!?)）】]>'\"")
        if ref and ref not in seen:
            seen.add(ref)
            found.append(ref)
    return found


def _render_markdown(
    decisions: list[str],
    constraints: list[str],
    open_tasks: list[str],
    task_ledger: list[str],
    files_touched: list[str],
    member_notes: list[str],
) -> str:
    sections: list[str] = []
    if decisions:
        sections.append("### 决策与结论\n" + "\n".join(decisions))
    if constraints:
        sections.append("### 约束与红线\n" + "\n".join(constraints))
    if open_tasks:
        sections.append(
            f"### 段内未闭环委派（{TASK_LEDGER_NOTE}）\n" + "\n".join(open_tasks)
        )
    if task_ledger:
        sections.append("### 任务动态\n" + "\n".join(task_ledger))
    if files_touched:
        sections.append("### 涉及文件/引用\n" + ", ".join(files_touched))
    if member_notes:
        sections.append("### 成员要点\n" + "\n".join(member_notes))
    return "\n\n".join(sections).strip()


def extractive_summary(
    rows: Iterable[Any],
    *,
    max_chars: int = 12000,
    max_line_chars: int = 220,
    alias_resolver: Callable[[str, str], str] | None = None,
) -> tuple[str, dict[str, Any], int]:
    """Deterministically summarize public-room rows into Markdown + structured dict.

    Zero network calls, zero LLM calls. Rows with non-public ``visibility`` or
    ``revoked_at`` are defensively skipped even if the caller forgot to filter.
    """
    max_chars = max(200, int(max_chars))
    max_line_chars = max(60, int(max_line_chars))

    # Defensive filter + collect reply targets for open-task ledger tracking.
    public_rows: list[Any] = []
    replied_result_ids: set[str] = set()
    for row in rows:
        vis = _row_get(row, "visibility", "room")
        if vis is not None and str(vis) != "room":
            continue
        if _row_get(row, "revoked_at") is not None:
            continue
        public_rows.append(row)
        msg_type = str(_row_get(row, "msg_type", "chat") or "chat")
        reply_to = _row_get(row, "reply_to_message_id")
        if msg_type == "result" and reply_to:
            replied_result_ids.add(str(reply_to))

    if not public_rows:
        return EMPTY_PUBLIC_SEGMENT_TEXT, {}, EMPTY_PUBLIC_SEGMENT_TOKENS

    decisions: list[tuple[int, int, str]] = []
    constraints: list[tuple[int, int, str]] = []
    task_ledger: list[tuple[int, int, str]] = []
    open_tasks: list[tuple[int, int, str]] = []
    files_touched: list[str] = []
    files_seen: set[str] = set()
    member_latest: dict[str, tuple[int, int, str]] = {}
    substantive_count = 0

    for row in public_rows:
        seq = int(_row_get(row, "seq", 0) or 0)
        msg_id = str(_row_get(row, "id", "") or "")
        msg_type = str(_row_get(row, "msg_type", "chat") or "chat")
        sender_key = str(_row_get(row, "sender_member_key", "") or "")
        sender_kind = str(_row_get(row, "sender_kind", "agent") or "agent")
        text = str(_row_get(row, "text", "") or "")

        if _is_chitchat(text):
            continue
        substantive_count += 1

        if alias_resolver is not None:
            alias = _safe_alias(alias_resolver(sender_key, sender_kind), sender_kind)
        else:
            raw_alias = _row_get(row, "sender_alias") or _row_get(row, "alias") or sender_key
            alias = _safe_alias(raw_alias, sender_kind)

        # First-pass secret scan on raw message text before placing into summary.
        if scan_secret_morphology(text):
            line = f"- [seq {seq}] {alias}: {SECRET_REDACTED_LINE}"
            task_ledger.append((1, seq, line))
            continue

        compact_text = _compact_one_line(text, max_line_chars)
        line = f"- [seq {seq}] {alias}: {compact_text}"

        has_decision = bool(_DECISION_RE.search(text))
        has_constraint = bool(_CONSTRAINT_RE.search(text))
        file_refs = _extract_file_refs(text)
        has_file = bool(file_refs)
        has_iface = bool(_INTERFACE_RE.search(text))
        has_task = msg_type in ("delegate", "result", "system") or bool(_TASK_RE.search(text))

        score = (
            (5 if has_decision else 0)
            + (5 if has_constraint else 0)
            + (4 if has_file else 0)
            + (3 if has_iface else 0)
            + (3 if has_task else 0)
        )

        if has_decision:
            decisions.append((score, seq, line))
        if has_constraint:
            constraints.append((score, seq, line))
        if file_refs:
            for ref in file_refs:
                if ref not in files_seen:
                    files_seen.add(ref)
                    files_touched.append(ref)
        if has_iface and not has_decision and not has_constraint:
            decisions.append((score, seq, line))
        if msg_type == "delegate" and msg_id and msg_id not in replied_result_ids:
            anchor = msg_id[:8]
            open_tasks.append((score + 2, seq, f"- [seq {seq}] {alias} (#{anchor}): {compact_text}"))
        if has_task:
            task_ledger.append((score, seq, line))

        if sender_key or alias:
            mkey = sender_key or alias
            prev = member_latest.get(mkey)
            if prev is None or score > prev[0] or (score == prev[0] and seq >= prev[1]):
                member_latest[mkey] = (score, seq, line)

    if substantive_count == 0:
        return EMPTY_PUBLIC_SEGMENT_TEXT, {}, EMPTY_PUBLIC_SEGMENT_TOKENS

    # Deduplicate exact lines within each bucket while preserving seq order.
    def _sort_lines(items: list[tuple[int, int, str]], cap: int = 80) -> list[str]:
        items_sorted = sorted(items, key=lambda x: (x[1], -x[0]))
        out: list[str] = []
        seen: set[str] = set()
        for _sc, _sq, ln in items_sorted:
            if ln not in seen:
                seen.add(ln)
                out.append(ln)
        if len(out) > cap:
            out = out[-cap:]
        return out

    dec_lines = _sort_lines(decisions)
    con_lines = _sort_lines(constraints)
    open_lines = _sort_lines(open_tasks, cap=40)
    task_lines = _sort_lines(task_ledger, cap=60)
    file_list = files_touched[:80]
    member_lines = _sort_lines(list(member_latest.values()), cap=30)

    # Trim lowest-priority buckets first if rendered Markdown exceeds max_chars.
    def _build_text() -> str:
        return _render_markdown(dec_lines, con_lines, open_lines, task_lines, file_list, member_lines)

    summary_text = _build_text()
    trim_order = [member_lines, task_lines, file_list, open_lines, con_lines, dec_lines]
    for bucket in trim_order:
        while len(summary_text) > max_chars and bucket:
            bucket.pop(0)
            summary_text = _build_text()

    if len(summary_text) > max_chars:
        summary_text = summary_text[: max(1, max_chars - 1)] + "…"

    if not summary_text.strip():
        return EMPTY_PUBLIC_SEGMENT_TEXT, {}, EMPTY_PUBLIC_SEGMENT_TOKENS

    structured: dict[str, Any] = {
        "decisions": dec_lines,
        "open_tasks": open_lines,
        "constraints": con_lines,
        "files_touched": file_list,
        "member_notes": member_lines,
        "task_ledger": task_lines,
    }
    if open_lines:
        structured["task_ledger_note"] = TASK_LEDGER_NOTE

    # Second-pass secret scan on final summary payload (double guard).
    structured_dump = json.dumps(structured, ensure_ascii=False)
    if scan_secret_morphology(summary_text) or scan_secret_morphology(structured_dump):
        return SECRET_REDACTED_SEGMENT_TEXT, {}, estimate_tokens(SECRET_REDACTED_SEGMENT_TEXT)

    return summary_text, structured, estimate_tokens(summary_text)


# ---------------------------------------------------------------------------
# Background / explicit compression tick (prepare outside write tx)
# ---------------------------------------------------------------------------
def _effective_config(config: SummaryConfig | None) -> SummaryConfig:
    if config is None:
        return SummaryConfig()
    # Optional LLM summarizer is disabled by default; never silently make external calls.
    if config.backend != SOURCE_EXTRACTIVE:
        return SummaryConfig(
            keep_recent=config.keep_recent,
            seg_span=config.seg_span,
            min_backlog=config.min_backlog,
            token_budget=config.token_budget,
            backend=SOURCE_EXTRACTIVE,
            max_summary_chars=config.max_summary_chars,
            max_gap_messages=config.max_gap_messages,
            max_gap_text_chars=config.max_gap_text_chars,
            recent_public_guard=config.recent_public_guard,
            max_line_chars=config.max_line_chars,
        )
    return config


def _load_alias_map(conn: sqlite3.Connection, room_id: str) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for row in conn.execute(
        "SELECT member_key, alias FROM room_members WHERE room_id=?",
        (room_id,),
    ).fetchall():
        mk = str(row["member_key"] if isinstance(row, sqlite3.Row) else row[0])
        al = str((row["alias"] if isinstance(row, sqlite3.Row) else row[1]) or "")
        if mk and al:
            aliases[mk] = al
    return aliases


def _prepare_one_segment(
    conn: sqlite3.Connection,
    room_id: str,
    cfg: SummaryConfig,
) -> dict[str, Any] | None:
    meta = conn.execute(
        "SELECT last_seq FROM room_meta WHERE room_id=?",
        (room_id,),
    ).fetchone()
    if meta is None:
        return None
    meta_last = int(meta[0] or 0)
    msg_bounds = conn.execute(
        "SELECT MIN(seq), MAX(seq) FROM room_messages WHERE room_id=?",
        (room_id,),
    ).fetchone()
    msg_min = int(msg_bounds[0]) if msg_bounds and msg_bounds[0] is not None else None
    msg_max = int(msg_bounds[1]) if msg_bounds and msg_bounds[1] is not None else 0
    max_seq = max(meta_last, msg_max)
    if max_seq <= 0:
        return None

    cur_row = conn.execute(
        "SELECT next_start_seq FROM room_summary_cursor WHERE room_id=? AND scope=?",
        (room_id, SCOPE_PUBLIC_ROOM),
    ).fetchone()
    if cur_row is not None:
        start_seq = int(cur_row[0] or 1)
    else:
        start_seq = msg_min if msg_min is not None else 1

    if max_seq - start_seq < int(cfg.min_backlog):
        return None
    end_seq = min(start_seq + int(cfg.seg_span) - 1, max_seq - int(cfg.keep_recent))
    if end_seq < start_seq:
        return None

    # Public-room-only SQL filter (targeted/private messages strictly excluded).
    raw_rows = conn.execute(
        """
        SELECT seq, id, sender_member_key, sender_kind, msg_type, visibility,
               reply_to_message_id, text, revoked_at, created_at
        FROM room_messages
        WHERE room_id = ? AND seq BETWEEN ? AND ?
          AND visibility = 'room' AND revoked_at IS NULL
        ORDER BY seq ASC
        """,
        (room_id, start_seq, end_seq),
    ).fetchall()
    rows = [
        {
            "seq": r[0],
            "id": r[1],
            "sender_member_key": r[2],
            "sender_kind": r[3],
            "msg_type": r[4],
            "visibility": r[5],
            "reply_to_message_id": r[6],
            "text": r[7],
            "revoked_at": r[8],
            "created_at": r[9],
        }
        for r in raw_rows
    ]
    alias_map = _load_alias_map(conn, room_id)
    source_digest = _compute_segment_source_digest(conn, room_id, start_seq, end_seq)
    return {
        "room_id": room_id,
        "start_seq": start_seq,
        "end_seq": end_seq,
        "rows": rows,
        "alias_map": alias_map,
        "source_digest": source_digest,
    }


def _commit_one_segment(
    conn: sqlite3.Connection,
    room_id: str,
    start_seq: int,
    end_seq: int,
    summary_text: str,
    structured: dict[str, Any],
    token_est: int,
    now_ts: float,
    *,
    expected_source_digest: str | None = None,
) -> dict[str, Any] | None:
    cur_row = conn.execute(
        "SELECT next_start_seq FROM room_summary_cursor WHERE room_id=? AND scope=?",
        (room_id, SCOPE_PUBLIC_ROOM),
    ).fetchone()
    if cur_row is not None and int(cur_row[0] or 1) > start_seq:
        # Another process already advanced past this interval; skip stale write.
        return None
    if expected_source_digest is not None:
        live_digest = _compute_segment_source_digest(conn, room_id, start_seq, end_seq)
        if live_digest != expected_source_digest:
            # Source rows changed (revoked/pruned/modified) between prepare and commit.
            return None

    seg_id = f"rseg_{secrets.token_hex(6)}"
    structured_json = json.dumps(structured, ensure_ascii=False)
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO room_context_summaries (
            segment_id, room_id, scope, start_seq, end_seq,
            summary_text, structured_json, token_estimate,
            source, summary_version, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
        """,
        (
            seg_id,
            room_id,
            SCOPE_PUBLIC_ROOM,
            start_seq,
            end_seq,
            summary_text,
            structured_json,
            int(token_est),
            SOURCE_EXTRACTIVE,
            now_ts,
        ),
    )
    next_start = end_seq + 1
    conn.execute(
        """
        INSERT INTO room_summary_cursor (room_id, scope, next_start_seq, last_run_at, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(room_id, scope) DO UPDATE SET
            next_start_seq = MAX(room_summary_cursor.next_start_seq, excluded.next_start_seq),
            last_run_at = excluded.last_run_at,
            updated_at = excluded.updated_at
        """,
        (room_id, SCOPE_PUBLIC_ROOM, next_start, now_ts, now_ts),
    )
    inserted = cur.rowcount == 1
    return {
        "segment_id": seg_id if inserted else None,
        "room_id": room_id,
        "start_seq": start_seq,
        "end_seq": end_seq,
        "next_start_seq": next_start,
        "token_estimate": int(token_est),
        "source": SOURCE_EXTRACTIVE,
        "inserted": inserted,
    }


def _tick_summaries_conn(
    conn: sqlite3.Connection,
    cfg: SummaryConfig,
    now_ts: float,
    *,
    room_id: str | None = None,
    max_segments_per_room: int = 1,
) -> list[dict[str, Any]]:
    in_tx = conn.in_transaction
    if not in_tx:
        ensure_summary_schema(conn)
        conn.commit()
    else:
        sp_init = f"sp_sum_init_{secrets.token_hex(4)}"
        conn.execute(f"SAVEPOINT {sp_init}")
        try:
            ensure_summary_schema(conn)
            conn.execute(f"RELEASE {sp_init}")
        except Exception:
            conn.execute(f"ROLLBACK TO {sp_init}")
            conn.execute(f"RELEASE {sp_init}")
            raise

    if room_id is not None:
        room_ids = [room_id]
    else:
        room_ids = [
            str(r[0])
            for r in conn.execute(
                "SELECT room_id FROM room_meta WHERE archived = 0 ORDER BY room_id ASC"
            ).fetchall()
        ]

    created: list[dict[str, Any]] = []
    for rid in room_ids:
        for _ in range(max(1, int(max_segments_per_room))):
            prep = _prepare_one_segment(conn, rid, cfg)
            if prep is None:
                break
            alias_map = prep["alias_map"]
            summary_text, structured, tok_est = extractive_summary(
                prep["rows"],
                max_chars=cfg.max_summary_chars,
                max_line_chars=cfg.max_line_chars,
                alias_resolver=lambda mk, sk, _am=alias_map: _am.get(mk, mk),
            )
            if conn.in_transaction:
                sp = f"sp_sum_{secrets.token_hex(4)}"
                conn.execute(f"SAVEPOINT {sp}")
                try:
                    rec = _commit_one_segment(
                        conn, rid, prep["start_seq"], prep["end_seq"],
                        summary_text, structured, tok_est, now_ts,
                    )
                    conn.execute(f"RELEASE {sp}")
                except Exception:
                    conn.execute(f"ROLLBACK TO {sp}")
                    conn.execute(f"RELEASE {sp}")
                    raise
            else:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    rec = _commit_one_segment(
                        conn, rid, prep["start_seq"], prep["end_seq"],
                        summary_text, structured, tok_est, now_ts,
                    )
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
            if rec is None:
                break
            created.append(rec)
    return created


def tick_summaries(
    target: Any,
    config: SummaryConfig | None = None,
    now: float | None = None,
    *,
    room_id: str | None = None,
    max_segments_per_room: int = 1,
) -> list[dict[str, Any]]:
    """Run one summary compression tick on a ``RoomBus`` or raw ``sqlite3.Connection``.

    When given a ``RoomBus``, message reads and CPU summarization happen strictly
    outside write transactions; only the final ``INSERT OR IGNORE`` and cursor
    ``MAX`` advance run inside a short ``BEGIN IMMEDIATE`` transaction.
    """
    cfg = _effective_config(config)
    now_ts = float(now if now is not None else time.time())

    if isinstance(target, sqlite3.Connection):
        return _tick_summaries_conn(
            target, cfg, now_ts,
            room_id=room_id, max_segments_per_room=max_segments_per_room,
        )

    # RoomBus path: prepare outside write tx, commit in short write tx.
    bus = target
    with bus._tx(write=False) as conn:
        if room_id is not None:
            room_ids = [room_id]
        else:
            room_ids = [
                str(r[0])
                for r in conn.execute(
                    "SELECT room_id FROM room_meta WHERE archived = 0 ORDER BY room_id ASC"
                ).fetchall()
            ]

    created: list[dict[str, Any]] = []
    for rid in room_ids:
        for _ in range(max(1, int(max_segments_per_room))):
            with bus._tx(write=False) as conn:
                prep = _prepare_one_segment(conn, rid, cfg)
            if prep is None:
                break
            # Compute deterministic summary strictly outside any SQLite transaction.
            alias_map = prep["alias_map"]
            summary_text, structured, tok_est = extractive_summary(
                prep["rows"],
                max_chars=cfg.max_summary_chars,
                max_line_chars=cfg.max_line_chars,
                alias_resolver=lambda mk, sk, _am=alias_map: _am.get(mk, mk),
            )
            with bus._tx(write=True) as conn:
                ensure_summary_schema(conn)
                rec = _commit_one_segment(
                    conn, rid, prep["start_seq"], prep["end_seq"],
                    summary_text, structured, tok_est, now_ts,
                    expected_source_digest=prep.get("source_digest"),
                )
            if rec is None:
                break
            created.append(rec)
    return created


# ---------------------------------------------------------------------------
# Context bundle assembly (contiguous, non-overlapping, floor-filtered)
# ---------------------------------------------------------------------------
def _contiguous_tail_chain(rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    if not rows:
        return []
    chain: list[sqlite3.Row] = [rows[-1]]
    expected_end = int(rows[-1]["start_seq"]) - 1
    for idx in range(len(rows) - 2, -1, -1):
        cand = rows[idx]
        if int(cand["end_seq"]) == expected_end:
            chain.append(cand)
            expected_end = int(cand["start_seq"]) - 1
        elif int(cand["end_seq"]) < expected_end:
            break
    chain.reverse()
    return chain


def _serialize_summary_segment(
    row: sqlite3.Row,
    *,
    is_remote: bool,
    strip_local_paths_fn: Callable[[str], str] | None,
) -> dict[str, Any]:
    raw_text = str(row["summary_text"] or "")
    try:
        structured = json.loads(row["structured_json"] or "{}")
        if not isinstance(structured, dict):
            structured = {}
    except Exception:
        structured = {}
    if is_remote and strip_local_paths_fn is not None:
        raw_text = strip_local_paths_fn(raw_text)
        structured = _strip_paths_recursive(structured, strip_local_paths_fn)
    return {
        "segment_id": str(row["segment_id"]),
        "start_seq": int(row["start_seq"]),
        "end_seq": int(row["end_seq"]),
        "summary_text": raw_text,
        "structured_json": structured,
        "token_estimate": int(row["token_estimate"] or estimate_tokens(raw_text)),
        "source": str(row["source"] or SOURCE_EXTRACTIVE),
        "summary_version": int(row["summary_version"] or 1),
    }


def _serialize_msg(
    row: sqlite3.Row,
    *,
    is_remote: bool,
    alias_map: dict[str, tuple[str, str]],
    origin_type_fn: Callable[[str], str] | None,
    local_sender_alias: str,
    system_alias: str,
    strip_local_paths_fn: Callable[[str], str] | None,
    max_text_chars: int | None = None,
) -> dict[str, Any]:
    sender_kind = str(row["sender_kind"] or "agent")
    sender_mk = str(row["sender_member_key"] or "")
    if sender_kind == "local_user":
        alias = local_sender_alias
    elif sender_kind == "system":
        alias = system_alias
    else:
        entry = alias_map.get(sender_mk)
        alias = (entry[0] if entry and entry[0] else sender_mk)
    text = str(row["text"] or "")
    if max_text_chars is not None and len(text) > max_text_chars:
        text = text[: max(1, max_text_chars - 1)] + "…"
    if is_remote and strip_local_paths_fn is not None:
        text = strip_local_paths_fn(text)
    origin_type = (
        origin_type_fn(sender_kind)
        if origin_type_fn is not None
        else ("user_local" if sender_kind == "local_user" else ("system_local" if sender_kind == "system" else "agent_peer"))
    )
    return {
        "id": str(row["id"]),
        "seq": int(row["seq"]),
        "sender_member_key": sender_mk,
        "sender_alias": alias,
        "sender_kind": sender_kind,
        "origin_type": origin_type,
        "msg_type": str(row["msg_type"] or "chat"),
        "text": text,
        "created_at": row["created_at"],
    }


def _truncate_text_to_budget(text: str, budget_tokens: int) -> str:
    """Strictly truncate a single oversized message so estimate_tokens(text) <= budget_tokens (O01)."""
    if estimate_tokens(text) <= budget_tokens:
        return text
    suffix = "…[已按预算截断]"
    max_chars = max(1, budget_tokens * 3 - 2)
    keep = max(0, max_chars - len(suffix))
    if keep <= 0:
        return text[: max(1, budget_tokens * 3 - 2)]
    cand = text[:keep] + suffix
    while keep > 0 and estimate_tokens(cand) > budget_tokens:
        keep = max(0, keep - max(1, (estimate_tokens(cand) - budget_tokens) * 3))
        cand = text[:keep] + suffix
    return cand


def _enforce_single_item_budget(items: list[dict[str, Any]], budget: int) -> int:
    total = sum(estimate_tokens(str(it.get("text") or "")) for it in items)
    if len(items) == 1 and total > budget:
        items[0]["text"] = _truncate_text_to_budget(str(items[0].get("text") or ""), budget)
        total = estimate_tokens(items[0]["text"])
    return total


def build_summary_context(
    conn: sqlite3.Connection,
    room_id: str,
    member_row: Any,
    upper_seq: int,
    token_budget: int = 8000,
    *,
    max_recent: int = 40,
    context_mode: str = "summary_plus_recent",
    is_remote: bool = False,
    alias_map: dict[str, tuple[str, str]] | None = None,
    origin_type_fn: Callable[[str], str] | None = None,
    local_sender_alias: str = "我（本机用户）",
    system_alias: str = "系统",
    strip_local_paths_fn: Callable[[str], str] | None = None,
    config: SummaryConfig | None = None,
) -> dict[str, Any]:
    """Assemble a non-overlapping, gap-free ``context_bundle`` for one member.

    Priority when enforcing ``token_budget``:
    ``recent_messages`` > ``older_gap_messages`` > newer summaries > older summaries.
    """
    cfg = _effective_config(config)
    budget = max(500, min(32000, int(token_budget)))
    max_recent = max(1, min(100, int(max_recent)))
    upper_seq = int(upper_seq)
    floor_seq = int(_row_get(member_row, "history_floor_seq", 1) or 1)
    me = str(_row_get(member_row, "member_key", "") or "")
    amap = alias_map or {}

    has_summary_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='room_context_summaries'"
    ).fetchone() is not None

    vis_join = "JOIN room_members rm ON rm.room_id = m.room_id AND rm.member_key = :me AND rm.active = 1"
    vis_where = (
        "m.revoked_at IS NULL "
        "AND m.seq >= rm.history_floor_seq "
        "AND (m.visibility = 'room' OR m.sender_member_key = :me "
        "OR EXISTS (SELECT 1 FROM room_message_targets t "
        "WHERE t.message_id = m.id AND t.member_key = :me AND t.revoked_at IS NULL))"
    )

    if context_mode != "summary_plus_recent" or not has_summary_table or upper_seq < floor_seq:
        raw_hist = conn.execute(
            f"""
            SELECT m.* FROM room_messages m
            {vis_join}
            WHERE m.room_id = :rid AND m.seq <= :up AND {vis_where}
            ORDER BY m.seq DESC LIMIT :lim
            """,
            {"me": me, "rid": room_id, "up": upper_seq, "lim": max_recent + 50},
        ).fetchall()
        chosen: list[sqlite3.Row] = []
        tok_used = 0
        omitted = 0
        for hm in raw_hist:
            t_est = estimate_tokens(str(hm["text"] or ""))
            if len(chosen) >= max_recent or (chosen and tok_used + t_est > budget):
                omitted += 1
                continue
            tok_used += t_est
            chosen.append(hm)
        chosen.reverse()
        recent_items = [
            _serialize_msg(
                hm, is_remote=is_remote, alias_map=amap, origin_type_fn=origin_type_fn,
                local_sender_alias=local_sender_alias, system_alias=system_alias,
                strip_local_paths_fn=strip_local_paths_fn,
            )
            for hm in chosen
        ]
        tok_used = _enforce_single_item_budget(recent_items, budget)
        return {
            "room_id": room_id,
            "mode": "recent",
            "requested_mode": context_mode,
            "summary_available": has_summary_table,
            "token_budget": budget,
            "token_estimate": tok_used,
            "token_estimate_method": TOKEN_ESTIMATE_METHOD,
            "summary": None,
            "older_gap_messages": [],
            "recent_messages": recent_items,
            "recent_window_from_seq": recent_items[0]["seq"] if recent_items else None,
            "recent_window_to_seq": recent_items[-1]["seq"] if recent_items else None,
            "omitted_messages_count": omitted,
        }

    # Check if older summaries exist before this member's history_floor_seq.
    omitted_before_join = conn.execute(
        """
        SELECT 1 FROM room_context_summaries
        WHERE room_id = ? AND scope = ? AND start_seq < ?
        LIMIT 1
        """,
        (room_id, SCOPE_PUBLIC_ROOM, floor_seq),
    ).fetchone() is not None

    # Candidate summaries strictly within [floor_seq, upper_seq].
    cand_rows = conn.execute(
        """
        SELECT segment_id, start_seq, end_seq, summary_text, structured_json,
               token_estimate, source, summary_version, created_at
        FROM room_context_summaries
        WHERE room_id = ? AND scope = ? AND start_seq >= ? AND end_seq <= ?
        ORDER BY start_seq ASC
        """,
        (room_id, SCOPE_PUBLIC_ROOM, floor_seq, upper_seq),
    ).fetchall()
    full_chain = _contiguous_tail_chain(cand_rows)

    # Determine recent-window protection line P_line = max(floor_seq, min(vis_min, pub_min)).
    vis_tail = conn.execute(
        f"""
        SELECT m.seq FROM room_messages m
        {vis_join}
        WHERE m.room_id = :rid AND m.seq <= :up AND {vis_where}
        ORDER BY m.seq DESC LIMIT :lim
        """,
        {"me": me, "rid": room_id, "up": upper_seq, "lim": max_recent},
    ).fetchall()
    pub_guard_lim = min(int(cfg.recent_public_guard), max_recent)
    pub_tail = conn.execute(
        """
        SELECT seq FROM room_messages
        WHERE room_id = ? AND seq BETWEEN ? AND ?
          AND visibility = 'room' AND revoked_at IS NULL
        ORDER BY seq DESC LIMIT ?
        """,
        (room_id, floor_seq, upper_seq, pub_guard_lim),
    ).fetchall()

    candidates_min: list[int] = []
    if vis_tail:
        candidates_min.append(int(vis_tail[-1][0]))
    if pub_tail:
        candidates_min.append(int(pub_tail[-1][0]))
    p_line = max(floor_seq, min(candidates_min)) if candidates_min else floor_seq

    # Seamless handoff: if summaries already cover past p_line, start recent right after S_end
    # so summaries and recent_messages never overlap.
    if full_chain:
        s_end = int(full_chain[-1]["end_seq"])
        if p_line <= s_end < upper_seq:
            p_line = s_end + 1

    raw_recent = conn.execute(
        f"""
        SELECT m.* FROM room_messages m
        {vis_join}
        WHERE m.room_id = :rid AND m.seq BETWEEN :lo AND :up AND {vis_where}
        ORDER BY m.seq DESC LIMIT :lim
        """,
        {"me": me, "rid": room_id, "lo": p_line, "up": upper_seq, "lim": max_recent + 20},
    ).fetchall()

    chosen_recent: list[sqlite3.Row] = []
    recent_tokens = 0
    omitted_recent = 0
    for hm in raw_recent:
        t_est = estimate_tokens(str(hm["text"] or ""))
        if len(chosen_recent) >= max_recent or (chosen_recent and recent_tokens + t_est > budget):
            omitted_recent += 1
            continue
        recent_tokens += t_est
        chosen_recent.append(hm)
    chosen_recent.reverse()

    recent_items = [
        _serialize_msg(
            hm, is_remote=is_remote, alias_map=amap, origin_type_fn=origin_type_fn,
            local_sender_alias=local_sender_alias, system_alias=system_alias,
            strip_local_paths_fn=strip_local_paths_fn,
        )
        for hm in chosen_recent
    ]
    recent_tokens = _enforce_single_item_budget(recent_items, budget)

    recent_start_seq = recent_items[0]["seq"] if recent_items else (upper_seq + 1)

    # Strictly select summary segments ending BEFORE recent_start_seq (zero overlap).
    non_overlap_rows = [r for r in cand_rows if int(r["end_seq"]) < recent_start_seq]
    chain = _contiguous_tail_chain(non_overlap_rows)

    remaining_budget = max(0, budget - recent_tokens)

    # Fill any small unsummarized gap between chain[-1].end_seq and recent_start_seq - 1.
    gap_items: list[dict[str, Any]] = []
    gap_tokens = 0
    omitted_gap = 0
    if chain:
        gap_lo = max(floor_seq, int(chain[-1]["end_seq"]) + 1)
        gap_hi = recent_start_seq - 1
        if gap_lo <= gap_hi:
            gap_rows_desc = conn.execute(
                """
                SELECT * FROM room_messages
                WHERE room_id = ? AND seq BETWEEN ? AND ?
                  AND visibility = 'room' AND revoked_at IS NULL
                ORDER BY seq DESC
                """,
                (room_id, gap_lo, gap_hi),
            ).fetchall()
            chosen_gap: list[sqlite3.Row] = []
            for gm in gap_rows_desc:
                g_text = str(gm["text"] or "")
                if len(g_text) > cfg.max_gap_text_chars:
                    g_text = g_text[: max(1, cfg.max_gap_text_chars - 1)] + "…"
                t_est = estimate_tokens(g_text)
                if len(chosen_gap) >= cfg.max_gap_messages or gap_tokens + t_est > remaining_budget:
                    omitted_gap += 1
                    continue
                gap_tokens += t_est
                chosen_gap.append(gm)
            chosen_gap.reverse()
            gap_items = [
                _serialize_msg(
                    gm, is_remote=is_remote, alias_map=amap, origin_type_fn=origin_type_fn,
                    local_sender_alias=local_sender_alias, system_alias=system_alias,
                    strip_local_paths_fn=strip_local_paths_fn,
                    max_text_chars=cfg.max_gap_text_chars,
                )
                for gm in chosen_gap
            ]
            remaining_budget = max(0, remaining_budget - gap_tokens)

    # Budget-drop oldest summaries first while keeping the retained suffix contiguous.
    kept_rev: list[dict[str, Any]] = []
    sum_tokens = 0
    for row in reversed(chain):
        seg_tok = int(row["token_estimate"] or estimate_tokens(str(row["summary_text"] or "")))
        if sum_tokens + seg_tok > remaining_budget:
            break
        sum_tokens += seg_tok
        kept_rev.append(
            _serialize_summary_segment(
                row, is_remote=is_remote, strip_local_paths_fn=strip_local_paths_fn,
            )
        )
    kept_rev.reverse()
    dropped_older = len(chain) - len(kept_rev)

    total_tokens = recent_tokens + gap_tokens + sum_tokens

    summary_payload: dict[str, Any] | None = None
    if chain or omitted_before_join:
        summary_payload = {
            "segments": kept_rev,
            "token_estimate": sum_tokens,
            "dropped_older_segments": dropped_older,
            "covers_from_seq": kept_rev[0]["start_seq"] if kept_rev else None,
            "covers_up_to_seq": kept_rev[-1]["end_seq"] if kept_rev else None,
            "omitted_before_join": omitted_before_join,
            "note": SUMMARY_NOTE,
        }

    return {
        "room_id": room_id,
        "mode": "summary_plus_recent",
        "requested_mode": context_mode,
        "summary_available": True,
        "token_budget": budget,
        "token_estimate": total_tokens,
        "token_estimate_method": TOKEN_ESTIMATE_METHOD,
        "summary": summary_payload,
        "older_gap_messages": gap_items,
        "recent_messages": recent_items,
        "recent_window_from_seq": recent_items[0]["seq"] if recent_items else None,
        "recent_window_to_seq": recent_items[-1]["seq"] if recent_items else None,
        "omitted_messages_count": omitted_recent + omitted_gap,
    }
