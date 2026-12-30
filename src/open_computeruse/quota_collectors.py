"""P3-B local read-only quota collectors (§5.3.2).

Four local collectors:
1. ``CodexJsonlCollector``: reads ``CODEX_HOME/sessions/**/*.jsonl`` incrementally by
   byte offset (stops at last ``\\n``, handles truncation with LRU 500 dedup).
2. ``ClaudeLocalCollector``: checks ``.credentials.json`` login state (NEVER reports
   100% when not logged in; sets ``not_logged_in`` and ``remaining_pct=None``) and
   reads ``projects/**/*.jsonl`` deduplicated by ``(message.id, requestId)``.
3. ``AntigravityLsCollector``: reads local LS Connect RPC ``RetrieveUserQuotaSummary``
   (``remaining_pct = remaining_fraction * 100``, NEVER ``1 - x``). When LS is not
   running, marks ``ls_not_running`` and NEVER marks pool exhausted. Reads
   ``obsidian-prism-usage-rollup-cache.json`` with SNAPSHOT overwrite semantics.
4. ``OpenCodeDbCollector``: copies ``opencode.db`` to a temp file, opens ``mode=ro``,
   reads ``session_v2`` tokens + real ``cost_usd``, deletes temp copy. Always
   ``consumption_only`` (never fabricates remaining %).

``CloudUsageProbe`` (Claude/AG cloud APIs) is strictly DISABLED by default and never
invoked unless the user explicitly enables ``cloud_api_enabled=True``.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .quota_monitor import compute_home_key_hash, compute_pool_key

MAX_INCREMENTAL_BYTES = 4 * 1024 * 1024
MAX_PRISM_CACHE_BYTES = 8 * 1024 * 1024
DEDUP_LRU_LIMIT = 500
CODEX_STALE_SECONDS = 1800.0
AG_STALE_SECONDS = 600.0


def _clamp_pct(value: float) -> float:
    return max(0.0, min(100.0, float(value)))


def _parse_ts(raw: Any, fallback: float) -> float:
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, str) and raw.strip():
        txt = raw.strip()
        if txt.endswith("Z"):
            txt = txt[:-1] + "+00:00"
        try:
            return datetime.fromisoformat(txt).timestamp()
        except ValueError:
            pass
    if isinstance(raw, dict):
        if "seconds" in raw:
            try:
                return float(raw["seconds"]) + float(raw.get("nanos", 0)) / 1e9
            except (TypeError, ValueError):
                pass
    return float(fallback)


def _day_from_ts(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def _file_cursor_id(path: Path) -> str:
    norm = os.path.normcase(os.path.realpath(str(path)))
    return "file:" + hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _lru_add(seen: list[str], key: str, limit: int = DEDUP_LRU_LIMIT) -> bool:
    """Return True if key is new (and append); False if already seen."""
    if key in seen:
        return False
    seen.append(key)
    if len(seen) > limit:
        del seen[: len(seen) - limit]
    return True


def _advance_past_oversized_line(fh: Any, start_offset: int, size: int, block_size: int = 1024 * 1024) -> int | None:
    """Stream forward from ``start_offset`` until the byte right after the next newline.

    Returns ``None`` if EOF is reached without finding a newline (partial line still being written).
    """
    pos = start_offset
    fh.seek(pos)
    while pos < size:
        block = fh.read(min(block_size, size - pos))
        if not block:
            break
        nl = block.find(b"\n")
        if nl >= 0:
            return pos + nl + 1
        pos += len(block)
    return None


def _read_jsonl_incremental(
    path: Path,
    cursor_state: dict[str, Any] | None,
    *,
    max_bytes: int = MAX_INCREMENTAL_BYTES,
) -> tuple[list[dict[str, Any]], dict[str, Any], bool]:
    """Read complete JSONL lines appended after ``byte_offset``.

    Returns ``(parsed_events, new_cursor_state, was_truncated)``.
    """
    st = path.stat()
    size = int(st.st_size)
    mtime_ns = int(st.st_mtime_ns)
    prev_offset = int((cursor_state or {}).get("byte_offset") or 0)
    prev_mtime_ns = int((cursor_state or {}).get("mtime_ns") or 0)
    meta = dict((cursor_state or {}).get("meta") or {})
    seen_ids = list(meta.get("seen_ids") or [])

    truncated = False
    if size < prev_offset or (prev_mtime_ns and mtime_ns < prev_mtime_ns):
        prev_offset = 0
        truncated = True

    events: list[dict[str, Any]] = []
    new_offset = prev_offset
    if size > prev_offset:
        with path.open("rb") as fh:
            read_from = prev_offset
            # Loop cleanly past single oversized JSONL lines (> max_bytes, e.g. base64 screenshots)
            # instead of freezing the cursor forever.
            for _ in range(8):
                if read_from >= size:
                    break
                fh.seek(read_from)
                chunk = fh.read(max_bytes)
                if not chunk:
                    break
                last_nl = chunk.rfind(b"\n")
                if last_nl >= 0:
                    complete = chunk[: last_nl + 1]
                    new_offset = read_from + len(complete)
                    for raw_line in complete.splitlines():
                        line = raw_line.strip()
                        if not line:
                            continue
                        try:
                            obj = json.loads(line.decode("utf-8", errors="replace"))
                            if isinstance(obj, dict):
                                events.append(obj)
                        except ValueError:
                            continue
                    break
                if len(chunk) == max_bytes and (read_from + len(chunk)) < size:
                    skipped_to = _advance_past_oversized_line(fh, read_from + len(chunk), size)
                    if skipped_to is None:
                        break
                    new_offset = skipped_to
                    read_from = skipped_to
                    continue
                break

    meta["seen_ids"] = seen_ids
    new_cursor = {
        "collector_id": _file_cursor_id(path),
        "byte_offset": new_offset,
        "file_size": size,
        "mtime_ns": mtime_ns,
        "meta": meta,
    }
    return events, new_cursor, truncated


def _extract_codex_rate_limits_from_event(
    ev: dict[str, Any],
    file_mtime: float,
    ts: float,
    windows_by_key: dict[str, dict[str, Any]],
) -> tuple[bool, float]:
    """Extract Codex rate_limits windows from one event_msg/token_count event."""
    if ev.get("type") != "event_msg":
        return False, 0.0
    payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
    if payload.get("type") != "token_count":
        return False, 0.0
    rl = payload.get("rate_limits")
    if not isinstance(rl, dict):
        return False, 0.0
    obs_ts = _parse_ts(ev.get("timestamp"), file_mtime)
    limit_id = str(rl.get("limit_id") or "codex")
    reached = bool(rl.get("rate_limit_reached_type"))
    found = False
    for slot_name in ("primary", "secondary"):
        bucket = rl.get(slot_name)
        if not isinstance(bucket, dict):
            continue
        if bucket.get("used_percent") is None:
            continue
        found = True
        used_pct = float(bucket["used_percent"])
        rem_pct = _clamp_pct(100.0 - used_pct)
        win_mins = int(bucket.get("window_minutes") or (300 if slot_name == "primary" else 10080))
        if bucket.get("resets_at") is not None:
            resets_at = _parse_ts(bucket.get("resets_at"), ts)
        elif bucket.get("resets_in_seconds") is not None:
            resets_at = obs_ts + float(bucket["resets_in_seconds"])
        else:
            resets_at = None
        wkey = f"{limit_id}:{slot_name}_{win_mins}m"
        prev_w = windows_by_key.get(wkey)
        if prev_w is None or obs_ts >= prev_w["observed_at"]:
            expired = resets_at is not None and resets_at <= ts
            stale = 1 if (expired or (ts - obs_ts > CODEX_STALE_SECONDS)) else 0
            windows_by_key[wkey] = {
                "window_key": wkey,
                "remaining_pct": rem_pct,
                "resets_at": resets_at,
                "reset_window_minutes": win_mins,
                "is_estimated": 0,
                "estimate_basis": "",
                "source": "direct_file",
                "confidence": "high",
                "observed_at": obs_ts,
                "sampled_at": ts,
                "stale": stale,
                "exhausted": 1 if (rem_pct <= 0.0 or (slot_name == "primary" and reached)) else 0,
                "meta": {"limit_id": limit_id, "slot": slot_name, "plan_type": rl.get("plan_type")},
            }
    return found, (obs_ts if found else 0.0)


def _scan_codex_latest_rate_limits(
    files: list[Path],
    ts: float,
    *,
    max_files: int = 8,
    max_tail_bytes: int = 8 * 1024 * 1024,
    chunk_bytes: int = 256 * 1024,
) -> tuple[dict[str, dict[str, Any]], float]:
    """Read-only reverse tail scan for latest Codex rate_limits (zero token double-counting)."""
    windows_by_key: dict[str, dict[str, Any]] = {}
    newest_obs = 0.0
    needle = b'"rate_limits"'
    for path in files[:max_files]:
        try:
            st = path.stat()
            size = int(st.st_size)
            file_mtime = float(st.st_mtime)
        except OSError:
            continue
        if size <= 0:
            continue
        scanned = 0
        pos = size
        carry = b""
        found_in_file = False
        try:
            with path.open("rb") as fh:
                while pos > 0 and scanned < max_tail_bytes and not found_in_file:
                    read_len = min(chunk_bytes, pos, max_tail_bytes - scanned)
                    pos -= read_len
                    scanned += read_len
                    fh.seek(pos)
                    buf = fh.read(read_len) + carry
                    lines = buf.split(b"\n")
                    if pos > 0:
                        carry = lines[0]
                        candidates = lines[1:]
                    else:
                        carry = b""
                        candidates = lines
                    for raw_line in reversed(candidates):
                        line = raw_line.strip()
                        if not line or needle not in line:
                            continue
                        try:
                            ev = json.loads(line.decode("utf-8", errors="replace"))
                        except ValueError:
                            continue
                        if not isinstance(ev, dict):
                            continue
                        ok, obs_ts = _extract_codex_rate_limits_from_event(ev, file_mtime, ts, windows_by_key)
                        if ok:
                            newest_obs = max(newest_obs, obs_ts)
                            found_in_file = True
                            break
        except OSError:
            continue
        if found_in_file:
            break
    return windows_by_key, newest_obs


def _merge_usage(acc: dict[tuple[str, str], dict[str, int]], day: str, model: str, *, inp: int, out: int, cache_r: int = 0, cache_w: int = 0, reasoning: int = 0, total: int = 0) -> None:
    if total <= 0:
        total = inp + out + cache_r + cache_w + reasoning
    if total <= 0:
        return
    slot = acc.setdefault((day, model or "__all__"), {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "reasoning_tokens": 0,
        "total_tokens": 0,
    })
    slot["input_tokens"] += int(inp)
    slot["output_tokens"] += int(out)
    slot["cache_read_tokens"] += int(cache_r)
    slot["cache_write_tokens"] += int(cache_w)
    slot["reasoning_tokens"] += int(reasoning)
    slot["total_tokens"] += int(total)


class CloudUsageProbe:
    """Optional cloud OAuth usage probe — STRICTLY DISABLED by default."""

    def __init__(self, *, enabled: bool = False, timeout_s: float = 5.0) -> None:
        self.enabled = bool(enabled)
        self.timeout_s = min(5.0, max(1.0, float(timeout_s)))

    def fetch_claude_usage(self, access_token: str) -> dict[str, Any]:
        if not self.enabled:
            raise RuntimeError("cloud_api_disabled")
        req = urllib.request.Request(
            "https://api.anthropic.com/api/oauth/usage",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                return json.loads(resp.read(65536).decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            return {"_http_status": int(exc.code)}

    def fetch_codex_usage(self, access_token: str, account_id: str | None = None) -> dict[str, Any]:
        if not self.enabled:
            raise RuntimeError("cloud_api_disabled")
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
            "User-Agent": "codex-cli",
        }
        if account_id:
            headers["ChatGPT-Account-Id"] = str(account_id).strip()
        req = urllib.request.Request(
            "https://chatgpt.com/backend-api/wham/usage",
            headers=headers,
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                return json.loads(resp.read(65536).decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            return {"_http_status": int(exc.code)}
        except Exception as exc:
            return {"_error": type(exc).__name__}


class CodexJsonlCollector:
    """Collect Codex rate limits and incremental daily token usage from local jsonl."""

    def _read_auth_tokens(self, home_path: str) -> tuple[str | None, str | None]:
        auth_path = Path(home_path) / "auth.json"
        if not auth_path.is_file():
            return None, None
        try:
            obj = json.loads(auth_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            return None, None
        if not isinstance(obj, dict):
            return None, None
        tokens = obj.get("tokens") if isinstance(obj.get("tokens"), dict) else {}
        access_token = str(tokens.get("access_token") or "").strip() or None
        account_id = str(tokens.get("account_id") or "").strip() or None
        return access_token, account_id

    def collect(
        self,
        *,
        member_key: str,
        home_path: str,
        salt: bytes,
        cursors: dict[str, dict[str, Any]] | None = None,
        budget_tokens: int | None = None,
        prior_recent_5h_tokens: int | None = None,
        suppress_5h_estimate: bool = False,
        cloud_api_enabled: bool = False,
        cloud_probe: CloudUsageProbe | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        ts = float(now if now is not None else time.time())
        pool_key = compute_pool_key(salt, "codex", home_path)
        home_hash = compute_home_key_hash(home_path)
        sessions_dir = Path(home_path) / "sessions"
        files = sorted(sessions_dir.rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True) if sessions_dir.is_dir() else []

        cursor_map = cursors or {}
        new_cursors: list[dict[str, Any]] = []
        windows_by_key: dict[str, dict[str, Any]] = {}
        usage_acc: dict[tuple[str, str], dict[str, int]] = {}
        delta_minute_buckets: dict[int, int] = {}
        delta_recent_5h_tokens = 0
        cursor_recent_5h_tokens = 0
        cutoff_5h_min = int((ts - 5 * 3600.0) // 60) * 60
        max_5h_min = int(ts // 60) * 60 + 60
        prune_6h_min = int((ts - 6 * 3600.0) // 60) * 60
        saw_rate_limits = False
        newest_obs = 0.0

        for path in files:
            cid = _file_cursor_id(path)
            events, cur, _trunc = _read_jsonl_incremental(path, cursor_map.get(cid))
            seen_ids = cur["meta"]["seen_ids"]
            raw_cur_bkts = cur["meta"].get("minute_buckets")
            cur_buckets: dict[str, int] = {}
            if isinstance(raw_cur_bkts, dict):
                for bk_k, bk_v in raw_cur_bkts.items():
                    try:
                        bk_min = int(bk_k)
                        bk_tok = int(bk_v or 0)
                        if bk_min >= prune_6h_min and bk_tok > 0:
                            cur_buckets[str(bk_min)] = bk_tok
                    except (TypeError, ValueError):
                        continue
            current_model = "unknown"
            file_mtime = float(path.stat().st_mtime)

            for ev in events:
                ev_type = ev.get("type")
                payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
                if ev_type == "session_meta" and payload.get("model"):
                    current_model = str(payload["model"])
                if ev_type != "event_msg" or payload.get("type") != "token_count":
                    continue
                obs_ts = _parse_ts(ev.get("timestamp"), file_mtime)
                newest_obs = max(newest_obs, obs_ts)
                if payload.get("model"):
                    current_model = str(payload["model"])

                # Rate limits extraction (direct remaining %).
                found_rl, rl_obs = _extract_codex_rate_limits_from_event(ev, file_mtime, ts, windows_by_key)
                if found_rl:
                    saw_rate_limits = True
                    newest_obs = max(newest_obs, rl_obs)

                # Incremental token usage with dedup LRU.
                info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
                last_u = info.get("last_token_usage") if isinstance(info.get("last_token_usage"), dict) else payload.get("last_token_usage")
                if not isinstance(last_u, dict) and isinstance(payload.get("token_usage"), dict):
                    last_u = payload["token_usage"]
                if isinstance(last_u, dict):
                    tot = int(last_u.get("total_tokens") or 0)
                    turn_id = str(payload.get("turn_id") or "")
                    dedup_key = hashlib.sha256(f"{ev.get('timestamp','')}|{turn_id}|{tot}".encode("utf-8")).hexdigest()[:16]
                    if _lru_add(seen_ids, dedup_key):
                        inp = int(last_u.get("input_tokens") or 0)
                        out = int(last_u.get("output_tokens") or 0)
                        cr = int(last_u.get("cached_input_tokens") or last_u.get("cache_read_tokens") or 0)
                        cw = int(last_u.get("cache_write_input_tokens") or last_u.get("cache_write_tokens") or 0)
                        reas = int(last_u.get("reasoning_tokens") or 0)
                        _merge_usage(usage_acc, _day_from_ts(obs_ts), current_model, inp=inp, out=out, cache_r=cr, cache_w=cw, reasoning=reas, total=tot)
                        eff_tok = tot if tot > 0 else (inp + out + cr + cw + reas)
                        if eff_tok > 0:
                            m_ts = int(obs_ts // 60) * 60
                            delta_minute_buckets[m_ts] = delta_minute_buckets.get(m_ts, 0) + eff_tok
                            cur_buckets[str(m_ts)] = int(cur_buckets.get(str(m_ts), 0)) + eff_tok
                            if cutoff_5h_min <= m_ts <= max_5h_min:
                                delta_recent_5h_tokens += eff_tok

            for bk_k, bk_tok in cur_buckets.items():
                bk_min = int(bk_k)
                if cutoff_5h_min <= bk_min <= max_5h_min:
                    cursor_recent_5h_tokens += int(bk_tok)
            cur["meta"]["seen_ids"] = seen_ids
            cur["meta"]["minute_buckets"] = cur_buckets
            new_cursors.append(cur)

        # Always merge read-only EOF tail scan so mid-file historical chunks never shadow
        # the newest rate_limits snapshot in local JSONL sessions (zero token double-counting).
        if files:
            tail_windows, tail_obs = _scan_codex_latest_rate_limits(files, ts)
            if tail_windows:
                for wkey, wdata in tail_windows.items():
                    prev_w = windows_by_key.get(wkey)
                    if prev_w is None or float(wdata.get("observed_at") or 0.0) >= float(prev_w.get("observed_at") or 0.0):
                        windows_by_key[wkey] = wdata
                saw_rate_limits = True
                newest_obs = max(newest_obs, tail_obs)

        # Optional live OAuth usage API (strictly gated by cloud_api_enabled, OFF by default).
        saw_live_oauth = False
        if cloud_api_enabled:
            access_token, account_id = self._read_auth_tokens(home_path)
            if access_token:
                probe = cloud_probe if cloud_probe is not None else CloudUsageProbe(enabled=True)
                data = probe.fetch_codex_usage(access_token, account_id)
                rl = data.get("rate_limit") if isinstance(data, dict) else None
                if isinstance(rl, dict):
                    live_windows: dict[str, dict[str, Any]] = {}
                    reached = bool(rl.get("limit_reached"))
                    plan_type = data.get("plan_type")
                    for field_name, slot_name, default_mins in (
                        ("primary_window", "primary", 300),
                        ("secondary_window", "secondary", 10080),
                    ):
                        bucket = rl.get(field_name)
                        if not isinstance(bucket, dict) or bucket.get("used_percent") is None:
                            continue
                        rem_pct = _clamp_pct(100.0 - float(bucket["used_percent"]))
                        win_s = bucket.get("limit_window_seconds")
                        win_mins = max(1, int(round(float(win_s) / 60.0))) if win_s else default_mins
                        if bucket.get("reset_at") is not None:
                            resets_at = float(bucket["reset_at"])
                        elif bucket.get("reset_after_seconds") is not None:
                            resets_at = ts + float(bucket["reset_after_seconds"])
                        else:
                            resets_at = None
                        wkey = f"codex:{slot_name}_{win_mins}m"
                        live_windows[wkey] = {
                            "window_key": wkey,
                            "remaining_pct": rem_pct,
                            "resets_at": resets_at,
                            "reset_window_minutes": win_mins,
                            "is_estimated": 0,
                            "estimate_basis": "",
                            "source": "direct_oauth_api",
                            "confidence": "high",
                            "observed_at": ts,
                            "sampled_at": ts,
                            "stale": 0,
                            "exhausted": 1 if (rem_pct <= 0.0 or (slot_name == "primary" and reached)) else 0,
                            "meta": {"limit_id": "codex", "slot": slot_name, "plan_type": plan_type},
                        }
                    if live_windows:
                        windows_by_key = live_windows
                        saw_live_oauth = True
                        saw_rate_limits = True
                        newest_obs = ts

        effective_recent_5h = (
            max(0, int(prior_recent_5h_tokens)) + delta_recent_5h_tokens
            if prior_recent_5h_tokens is not None
            else cursor_recent_5h_tokens
        )
        windows = list(windows_by_key.values())
        if not saw_rate_limits and budget_tokens and budget_tokens > 0 and not suppress_5h_estimate:
            est_pct = _clamp_pct((1.0 - (float(effective_recent_5h) / float(budget_tokens))) * 100.0)
            windows.append({
                "window_key": "codex:estimated_5h",
                "remaining_pct": est_pct,
                "resets_at": ts + 3600.0,
                "reset_window_minutes": 300,
                "is_estimated": 1,
                "estimate_basis": "token_budget_linear",
                "source": "estimated_budget",
                "confidence": "low",
                "observed_at": ts,
                "sampled_at": ts,
                "stale": 0,
                "exhausted": 0,  # Hard rule: estimated NEVER exhausts pool.
                "meta": {"budget_tokens": int(budget_tokens)},
            })

        daily_usage = [
            {
                "day": day,
                "source": "codex_jsonl",
                "home_key_hash": home_hash,
                "pool_key": pool_key,
                "member_key": member_key,
                "kind": "codex",
                "model": model,
                "granularity": "config_home",
                "upsert_mode": "incremental",
                **vals,
            }
            for (day, model), vals in usage_acc.items()
        ]

        capability = "direct_when_observed"
        if saw_live_oauth:
            status = "ok"
            msg = "已通过 Codex 实时额度接口直读。"
            capability = "direct_remaining"
        elif not files:
            status = "pending_observation"
            msg = "未发现 Codex 会话 jsonl。"
        elif saw_rate_limits and newest_obs and (ts - newest_obs > CODEX_STALE_SECONDS):
            status = "stale"
            msg = "Codex jsonl 超过 30 分钟无新 rate_limits 快照。"
        else:
            status = "ok"
            if saw_rate_limits:
                msg = "已直读 rate_limits。"
            elif suppress_5h_estimate and budget_tokens and budget_tokens > 0:
                msg = "历史分钟桶不足，待 5 小时窗口补齐后恢复估算。"
            else:
                msg = "仅采集到本地消耗（无 rate_limits 字段）。"

        minute_buckets = [
            {
                "source": "codex_jsonl",
                "home_key_hash": home_hash,
                "minute_ts": m_ts,
                "total_tokens": tok,
            }
            for m_ts, tok in sorted(delta_minute_buckets.items())
            if tok > 0
        ]
        return {
            "member_key": member_key,
            "kind": "codex",
            "pool_key": pool_key,
            "home_path_resolved": home_path,
            "home_source": "profile_home",
            "identity_basis": "home_dir_assumed",
            "collector_kind": "codex_local",
            "capability": capability,
            "collect_status": status,
            "collect_message": msg,
            "windows": windows,
            "daily_usage": daily_usage,
            "minute_buckets": minute_buckets,
            "cursors": new_cursors,
        }


class ClaudeLocalCollector:
    """Collect Claude local login state and deduplicated jsonl usage (cloud API OFF by default)."""

    def _has_credentials(self, home_path: str) -> tuple[bool, str | None]:
        cred_path = Path(home_path) / ".credentials.json"
        if not cred_path.is_file():
            return False, None
        try:
            raw = cred_path.read_text(encoding="utf-8", errors="replace").strip()
            if not raw:
                return False, None
            obj = json.loads(raw)
            if not isinstance(obj, dict) or not obj:
                return False, None
            oauth = obj.get("claudeAiOauth") if isinstance(obj.get("claudeAiOauth"), dict) else obj
            tok = oauth.get("accessToken") or oauth.get("access_token")
            if isinstance(tok, str) and tok.strip():
                return True, tok.strip()
            return False, None
        except (OSError, ValueError):
            return False, None

    def collect(
        self,
        *,
        member_key: str,
        home_path: str,
        salt: bytes,
        cursors: dict[str, dict[str, Any]] | None = None,
        budget_tokens: int | None = None,
        prior_recent_5h_tokens: int | None = None,
        suppress_5h_estimate: bool = False,
        cloud_api_enabled: bool = False,
        cloud_probe: CloudUsageProbe | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        ts = float(now if now is not None else time.time())
        pool_key = compute_pool_key(salt, "claude-code", home_path)
        home_hash = compute_home_key_hash(home_path)
        logged_in, access_token = self._has_credentials(home_path)

        projects_dir = Path(home_path) / "projects"
        files = sorted(projects_dir.rglob("*.jsonl")) if projects_dir.is_dir() else []
        cursor_map = cursors or {}
        new_cursors: list[dict[str, Any]] = []
        usage_acc: dict[tuple[str, str], dict[str, int]] = {}
        delta_minute_buckets: dict[int, int] = {}
        delta_recent_5h_tokens = 0
        cursor_recent_5h_tokens = 0
        cutoff_5h_min = int((ts - 5 * 3600.0) // 60) * 60
        max_5h_min = int(ts // 60) * 60 + 60
        prune_6h_min = int((ts - 6 * 3600.0) // 60) * 60

        for path in files:
            cid = _file_cursor_id(path)
            events, cur, _trunc = _read_jsonl_incremental(path, cursor_map.get(cid))
            seen_ids = cur["meta"]["seen_ids"]
            raw_cur_bkts = cur["meta"].get("minute_buckets")
            cur_buckets: dict[str, int] = {}
            if isinstance(raw_cur_bkts, dict):
                for bk_k, bk_v in raw_cur_bkts.items():
                    try:
                        bk_min = int(bk_k)
                        bk_tok = int(bk_v or 0)
                        if bk_min >= prune_6h_min and bk_tok > 0:
                            cur_buckets[str(bk_min)] = bk_tok
                    except (TypeError, ValueError):
                        continue
            file_mtime = float(path.stat().st_mtime)

            for ev in events:
                msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
                usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else ev.get("usage")
                if not isinstance(usage, dict):
                    continue
                mid = str(msg.get("id") or ev.get("message_id") or "")
                req_id = str(ev.get("requestId") or ev.get("request_id") or "")
                if mid or req_id:
                    dedup_key = hashlib.sha256(f"{mid}|{req_id}".encode("utf-8")).hexdigest()[:16]
                    if not _lru_add(seen_ids, dedup_key):
                        continue
                obs_ts = _parse_ts(ev.get("timestamp"), file_mtime)
                model = str(msg.get("model") or ev.get("model") or "unknown")
                inp = int(usage.get("input_tokens") or 0)
                out = int(usage.get("output_tokens") or 0)
                cr = int(usage.get("cache_read_input_tokens") or usage.get("cache_read_tokens") or 0)
                cw = int(usage.get("cache_creation_input_tokens") or usage.get("cache_write_tokens") or 0)
                tot = inp + out + cr + cw
                _merge_usage(usage_acc, _day_from_ts(obs_ts), model, inp=inp, out=out, cache_r=cr, cache_w=cw, total=tot)
                if tot > 0:
                    m_ts = int(obs_ts // 60) * 60
                    delta_minute_buckets[m_ts] = delta_minute_buckets.get(m_ts, 0) + tot
                    cur_buckets[str(m_ts)] = int(cur_buckets.get(str(m_ts), 0)) + tot
                    if cutoff_5h_min <= m_ts <= max_5h_min:
                        delta_recent_5h_tokens += tot

            for bk_k, bk_tok in cur_buckets.items():
                bk_min = int(bk_k)
                if cutoff_5h_min <= bk_min <= max_5h_min:
                    cursor_recent_5h_tokens += int(bk_tok)
            cur["meta"]["seen_ids"] = seen_ids
            cur["meta"]["minute_buckets"] = cur_buckets
            new_cursors.append(cur)

        effective_recent_5h = (
            max(0, int(prior_recent_5h_tokens)) + delta_recent_5h_tokens
            if prior_recent_5h_tokens is not None
            else cursor_recent_5h_tokens
        )

        windows: list[dict[str, Any]] = []
        if not logged_in:
            # Hard rule: never report 100% when not logged in.
            capability = "not_logged_in"
            status = "not_logged_in"
            msg_txt = "未登录 Claude 凭据（剩余额度未知，绝不显示 100%）。"
        elif cloud_api_enabled and access_token:
            probe = cloud_probe or CloudUsageProbe(enabled=True)
            data = probe.fetch_claude_usage(access_token)
            if data.get("_http_status") == 401:
                capability = "consumption_only"
                status = "oauth_token_expired"
                msg_txt = "Claude OAuth token 已过期，请在官方 CLI 中刷新。"
            elif data.get("_http_status"):
                capability = "consumption_only"
                status = "oauth_error"
                msg_txt = f"Claude 云端用量查询返回 HTTP {data['_http_status']}。"
            else:
                capability = "direct_remaining"
                status = "ok"
                msg_txt = "已通过授权云端接口直读额度。"
                for wk in ("five_hour", "seven_day", "seven_day_opus", "seven_day_sonnet"):
                    b = data.get(wk)
                    if not isinstance(b, dict) or b.get("utilization") is None:
                        continue
                    util = float(b["utilization"])
                    # Claude OAuth usage API reports utilization strictly as a 0..100 percentage.
                    pct = _clamp_pct(100.0 - util)
                    windows.append({
                        "window_key": wk,
                        "remaining_pct": pct,
                        "resets_at": _parse_ts(b.get("resets_at"), ts) if b.get("resets_at") else None,
                        "is_estimated": 0,
                        "source": "direct_oauth_api",
                        "confidence": "high",
                        "observed_at": ts,
                        "sampled_at": ts,
                        "stale": 0,
                        "exhausted": 1 if pct <= 0.0 else 0,
                    })
        else:
            capability = "consumption_only"
            status = "ok" if files else "pending_observation"
            msg_txt = "默认纯本地模式，仅采集 token 消耗（云端查询默认关闭）。"
            if budget_tokens and budget_tokens > 0 and suppress_5h_estimate:
                msg_txt = "历史分钟桶不足，待 5 小时窗口补齐后恢复估算。"
            elif budget_tokens and budget_tokens > 0:
                est_pct = _clamp_pct((1.0 - (float(effective_recent_5h) / float(budget_tokens))) * 100.0)
                windows.append({
                    "window_key": "five_hour_estimated",
                    "remaining_pct": est_pct,
                    "resets_at": ts + 5 * 3600.0,
                    "reset_window_minutes": 300,
                    "is_estimated": 1,
                    "estimate_basis": "token_budget_linear",
                    "source": "estimated_budget",
                    "confidence": "low",
                    "observed_at": ts,
                    "sampled_at": ts,
                    "stale": 0,
                    "exhausted": 0,  # Estimated never hard-exhausts.
                })

        daily_usage = [
            {
                "day": day,
                "source": "claude_jsonl",
                "home_key_hash": home_hash,
                "pool_key": pool_key,
                "member_key": member_key,
                "kind": "claude-code",
                "model": model,
                "granularity": "config_home",
                "upsert_mode": "incremental",
                **vals,
            }
            for (day, model), vals in usage_acc.items()
        ]
        minute_buckets = [
            {
                "source": "claude_jsonl",
                "home_key_hash": home_hash,
                "minute_ts": m_ts,
                "total_tokens": tok,
            }
            for m_ts, tok in sorted(delta_minute_buckets.items())
            if tok > 0
        ]
        return {
            "member_key": member_key,
            "kind": "claude-code",
            "pool_key": pool_key,
            "home_path_resolved": home_path,
            "home_source": "profile_home",
            "identity_basis": "home_dir_assumed",
            "collector_kind": "claude_local",
            "capability": capability,
            "collect_status": status,
            "collect_message": msg_txt,
            "windows": windows,
            "daily_usage": daily_usage,
            "minute_buckets": minute_buckets,
            "cursors": new_cursors,
        }


class AntigravityLsCollector:
    """Collect Antigravity quota from local LS Connect RPC and obsidian-prism rollup cache."""

    @staticmethod
    def _is_pid_alive(pid: int) -> bool:
        if pid <= 0:
            return False
        if os.name == "nt":
            try:
                import ctypes
                from ctypes import wintypes

                kernel32 = ctypes.windll.kernel32
                handle = kernel32.OpenProcess(0x1000, False, int(pid))
                if not handle:
                    return False
                try:
                    code = wintypes.DWORD(0)
                    if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                        return int(code.value) == 259  # STILL_ACTIVE
                    return True
                finally:
                    kernel32.CloseHandle(handle)
            except Exception:
                return False
        try:
            os.kill(int(pid), 0)
            return True
        except OSError:
            return False

    def _discover_hub_descriptors(self, home_path: str) -> list[dict[str, Any]]:
        daemon_dir = Path(home_path) / ".gemini" / "antigravity" / "daemon"
        if not daemon_dir.is_dir():
            return []
        files = sorted(daemon_dir.glob("hub_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:15]
        alive: list[dict[str, Any]] = []
        others: list[dict[str, Any]] = []
        for fp in files:
            try:
                obj = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
                if isinstance(obj, dict) and obj.get("httpPort") and obj.get("csrfToken"):
                    pid_raw = obj.get("pid")
                    pid = int(pid_raw) if isinstance(pid_raw, (int, float)) else 0
                    if pid > 0 and self._is_pid_alive(pid):
                        alive.append(obj)
                    else:
                        others.append(obj)
            except (OSError, ValueError):
                continue
        return alive + others

    def _discover_hub_descriptor(self, home_path: str) -> dict[str, Any] | None:
        descs = self._discover_hub_descriptors(home_path)
        return descs[0] if descs else None

    def _default_rpc_call(self, desc: dict[str, Any]) -> dict[str, Any] | None:
        port = int(desc.get("httpPort") or 0)
        csrf = str(desc.get("csrfToken") or "")
        if not (1 <= port <= 65535 and csrf):
            return None
        for endpoint in (
            "/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary",
            "/exa.language_server_pb.LanguageServerService/GetUserQuotaSummary",
            "/exa.language_server_pb.LanguageServerService/RetrieveUserQuota",
        ):
            url = f"http://127.0.0.1:{port}{endpoint}"
            for content_type in ("application/json", "application/connect+json"):
                req = urllib.request.Request(
                    url,
                    data=b"{}",
                    headers={
                        "Content-Type": content_type,
                        "Connect-Protocol-Version": "1",
                        "x-codeium-csrf-token": csrf,
                    },
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(req, timeout=2.0) as resp:
                        return json.loads(resp.read(65536).decode("utf-8", errors="replace"))
                except urllib.error.HTTPError as exc:
                    if exc.code == 415 and content_type == "application/json":
                        continue
                    if exc.code in (404, 501):
                        break
                    return None
                except Exception:
                    return None
        return None

    def _read_prism_cache(self, home_path: str) -> list[dict[str, Any]]:
        cache_path = Path(home_path) / ".gemini" / "config" / "obsidian-prism-usage-rollup-cache.json"
        if not cache_path.is_file():
            return []
        try:
            if cache_path.stat().st_size > MAX_PRISM_CACHE_BYTES:
                return []
            raw = json.loads(cache_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            return []
        if not isinstance(raw, dict):
            return []
        scopes = raw.get("scopes") if isinstance(raw.get("scopes"), dict) else {}
        local_items = scopes.get("local")
        if not isinstance(local_items, list):
            local_items = [local_items] if isinstance(local_items, dict) else []
        device_hash = compute_home_key_hash("device_local")
        usage_acc: dict[tuple[str, str], dict[str, int]] = {}
        for item in local_items:
            if not isinstance(item, dict):
                continue
            record = item.get("record") if isinstance(item.get("record"), dict) else item
            days = record.get("days") if isinstance(record.get("days"), dict) else {}
            for day_str, dval in days.items():
                if not isinstance(dval, dict):
                    continue
                models = dval.get("models") if isinstance(dval.get("models"), dict) else None
                if models:
                    for mname, mval in models.items():
                        if not isinstance(mval, dict):
                            continue
                        _merge_usage(
                            usage_acc, str(day_str), str(mname),
                            inp=int(mval.get("input") or 0),
                            out=int(mval.get("output") or 0),
                            cache_r=int(mval.get("cacheRead") or 0),
                            cache_w=int(mval.get("cacheWrite") or 0),
                            total=int(mval.get("total") or 0),
                        )
                else:
                    _merge_usage(
                        usage_acc, str(day_str), "__all__",
                        inp=int(dval.get("input") or 0),
                        out=int(dval.get("output") or 0),
                        cache_r=int(dval.get("cacheRead") or 0),
                        cache_w=int(dval.get("cacheWrite") or 0),
                        total=int(dval.get("total") or 0),
                    )
        return [
            {
                "day": day,
                "source": "obsidian_prism_cache",
                "home_key_hash": device_hash,
                "pool_key": "device_local",
                "member_key": "",
                "kind": "antigravity",
                "model": model,
                "granularity": "workspace_device_aggregate",
                "upsert_mode": "snapshot",
                "cost_usd": None,
                **vals,
            }
            for (day, model), vals in usage_acc.items()
        ]

    def collect(
        self,
        *,
        member_key: str,
        home_path: str,
        salt: bytes,
        rpc_fetcher: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
        ls_probe: Callable[[dict[str, Any]], bool] | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        ts = float(now if now is not None else time.time())
        pool_key = compute_pool_key(salt, "antigravity", home_path)
        daily_usage = self._read_prism_cache(home_path)

        descs = self._discover_hub_descriptors(home_path)
        rpc_data: dict[str, Any] | None = None
        if rpc_fetcher is not None:
            desc = descs[0] if descs else None
            if ls_probe is None or (desc is not None and ls_probe(desc)):
                rpc_data = rpc_fetcher(desc or {})
        else:
            for desc in descs:
                if ls_probe is not None and not ls_probe(desc):
                    continue
                rpc_data = self._default_rpc_call(desc)
                if isinstance(rpc_data, dict):
                    break

        if rpc_data is None:
            # Hard rule: ls_not_running is "unable to observe", NEVER exhausted.
            return {
                "member_key": member_key,
                "kind": "antigravity",
                "pool_key": pool_key,
                "home_path_resolved": home_path,
                "home_source": "profile_home",
                "identity_basis": "home_dir_assumed",
                "collector_kind": "antigravity_local_ls",
                "capability": "direct_remaining",
                "collect_status": "ls_not_running",
                "collect_message": "本地 language_server.exe 未运行，暂无法直读实时配额（不代表额度耗尽）。",
                "windows": [],
                "daily_usage": daily_usage,
                "cursors": [],
            }

        bucket_items: list[tuple[dict[str, Any], str]] = []
        payload_roots: list[dict[str, Any]] = [rpc_data]
        nested_resp = rpc_data.get("response")
        if isinstance(nested_resp, dict):
            payload_roots.insert(0, nested_resp)
        for root in payload_roots:
            for key in ("buckets", "quota_buckets"):
                raw_b = root.get(key)
                if isinstance(raw_b, list):
                    for item in raw_b:
                        if isinstance(item, dict):
                            bucket_items.append((item, ""))
            groups = root.get("groups")
            if isinstance(groups, list):
                for grp in groups:
                    if not isinstance(grp, dict):
                        continue
                    gname = str(grp.get("displayName") or grp.get("display_name") or "")
                    gb = grp.get("buckets") or grp.get("quota_buckets")
                    if isinstance(gb, list):
                        for item in gb:
                            if isinstance(item, dict):
                                bucket_items.append((item, gname))
            if bucket_items:
                break

        windows: list[dict[str, Any]] = []
        for b, group_name in bucket_items:
            if b.get("disabled") is True:
                continue
            rem_frac = b.get("remaining_fraction")
            if rem_frac is None:
                rem_frac = b.get("remainingFraction")
            # HARD RULE: remaining_fraction IS the remaining ratio; multiply by 100 directly!
            rem_pct = _clamp_pct(float(rem_frac) * 100.0) if rem_frac is not None else None
            rem_amt = b.get("remaining_amount") if b.get("remaining_amount") is not None else b.get("remainingAmount")
            bid = str(b.get("bucket_id") or b.get("bucketId") or b.get("model_id") or b.get("modelId") or "default")
            win = str(b.get("window") or "default")
            wkey = f"{bid}:{win}"
            reset_raw = b.get("reset_time") if b.get("reset_time") is not None else b.get("resetTime")
            resets_at = _parse_ts(reset_raw, ts) if reset_raw is not None else None
            meta_obj: dict[str, Any] = {
                "bucket_id": bid,
                "model_id": str(b.get("model_id") or b.get("modelId") or ""),
                "window": win,
            }
            if group_name:
                meta_obj["group"] = group_name
            disp_name = b.get("displayName") or b.get("display_name")
            if disp_name:
                meta_obj["display_name"] = str(disp_name)
            windows.append({
                "window_key": wkey,
                "remaining_pct": rem_pct,
                "remaining_amount": float(rem_amt) if rem_amt is not None else None,
                "resets_at": resets_at,
                "is_estimated": 0,
                "source": "direct_local_rpc",
                "confidence": "high",
                "observed_at": ts,
                "sampled_at": ts,
                "stale": 0,
                "exhausted": 1 if (rem_pct is not None and rem_pct <= 0.0) else 0,
                "meta": meta_obj,
            })

        return {
            "member_key": member_key,
            "kind": "antigravity",
            "pool_key": pool_key,
            "home_path_resolved": home_path,
            "home_source": "profile_home",
            "identity_basis": "home_dir_assumed",
            "collector_kind": "antigravity_local_ls",
            "capability": "direct_remaining",
            "collect_status": "ok",
            "collect_message": "已通过本地 LS Connect RPC 直读额度。",
            "windows": windows,
            "daily_usage": daily_usage,
            "cursors": [],
        }


class OpenCodeDbCollector:
    """Read-only collector for OpenCode ``session_v2`` (copies DB to temp, never writes source)."""

    def collect(
        self,
        *,
        member_key: str,
        home_path: str,
        salt: bytes,
        budget_tokens: int | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        ts = float(now if now is not None else time.time())
        pool_key = compute_pool_key(salt, "opencode", home_path)
        home_hash = compute_home_key_hash(home_path)
        candidates = [
            Path(home_path) / "opencode.db",
            Path(home_path) / "opencode" / "opencode.db",
            Path(home_path) / ".local" / "share" / "opencode" / "opencode.db",
        ]
        hp_p = Path(home_path)
        if hp_p.name.lower() == "opencode" and hp_p.parent.name.lower() == ".config":
            candidates.append(hp_p.parent.parent / ".local" / "share" / "opencode" / "opencode.db")
        db_src = next((p for p in candidates if p.is_file()), None)
        if db_src is None:
            return {
                "member_key": member_key,
                "kind": "opencode",
                "pool_key": pool_key,
                "home_path_resolved": home_path,
                "home_source": "profile_home",
                "identity_basis": "home_dir_assumed",
                "collector_kind": "opencode_local_db",
                "capability": "consumption_only",
                "collect_status": "unsupported",
                "collect_message": "未找到本地 opencode.db 数据源。",
                "windows": [],
                "daily_usage": [],
                "cursors": [],
            }

        usage_acc: dict[tuple[str, str], dict[str, Any]] = {}
        tmp_dir = tempfile.mkdtemp(prefix="ocu-oc-ro-")
        try:
            tmp_db = Path(tmp_dir) / "opencode.db"
            shutil.copy2(db_src, tmp_db)
            for ext in ("-wal", "-shm"):
                side = db_src.with_name(db_src.name + ext)
                if side.is_file():
                    shutil.copy2(side, tmp_db.with_name(tmp_db.name + ext))
            uri = tmp_db.resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=5.0)
            try:
                cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(session_v2)").fetchall()}
                if cols:
                    ts_col = next(
                        (c for c in ("time_updated", "updated_at", "time_created", "created_at") if c in cols),
                        None,
                    )
                    model_col = "model" if "model" in cols else None
                    sel = [
                        "COALESCE(tokens_input, 0)" if "tokens_input" in cols else "0",
                        "COALESCE(tokens_output, 0)" if "tokens_output" in cols else "0",
                        "COALESCE(tokens_reasoning, 0)" if "tokens_reasoning" in cols else "0",
                        "COALESCE(tokens_cache_read, 0)" if "tokens_cache_read" in cols else "0",
                        "COALESCE(tokens_cache_write, 0)" if "tokens_cache_write" in cols else "0",
                        "cost" if "cost" in cols else "NULL",
                        model_col if model_col else "'unknown'",
                        ts_col if ts_col else "NULL",
                    ]
                    for r in conn.execute(f"SELECT {', '.join(sel)} FROM session_v2").fetchall():
                        inp, out, reas, cr, cw = int(r[0]), int(r[1]), int(r[2]), int(r[3]), int(r[4])
                        cost_v = float(r[5]) if r[5] is not None else None
                        model_raw = str(r[6] or "unknown").strip()
                        model_v = model_raw or "unknown"
                        if model_v.startswith("{"):
                            try:
                                m_obj = json.loads(model_v)
                                if isinstance(m_obj, dict):
                                    mid = str(m_obj.get("id") or m_obj.get("model") or m_obj.get("name") or "").strip()
                                    prov = str(m_obj.get("providerID") or m_obj.get("provider") or "").strip()
                                    if mid:
                                        model_v = f"{prov}/{mid}" if (prov and prov.lower() != "opencode") else mid
                            except (ValueError, TypeError):
                                pass
                        row_ts = _parse_ts(r[7], ts) if r[7] is not None else ts
                        if row_ts > 1e12:
                            row_ts /= 1000.0
                        day = _day_from_ts(row_ts)
                        slot = usage_acc.setdefault((day, model_v), {
                            "input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0,
                            "cache_write_tokens": 0, "reasoning_tokens": 0, "total_tokens": 0, "cost_usd": None,
                        })
                        slot["input_tokens"] += inp
                        slot["output_tokens"] += out
                        slot["reasoning_tokens"] += reas
                        slot["cache_read_tokens"] += cr
                        slot["cache_write_tokens"] += cw
                        slot["total_tokens"] += inp + out + reas + cr + cw
                        if cost_v is not None:
                            slot["cost_usd"] = round(float(slot["cost_usd"] or 0.0) + cost_v, 6)
            finally:
                conn.close()
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        windows: list[dict[str, Any]] = []
        if budget_tokens and budget_tokens > 0:
            tot_all = sum(v["total_tokens"] for v in usage_acc.values())
            windows.append({
                "window_key": "opencode:estimated_budget",
                "remaining_pct": _clamp_pct((1.0 - float(tot_all) / float(budget_tokens)) * 100.0),
                "is_estimated": 1,
                "estimate_basis": "token_budget_linear",
                "source": "estimated_budget",
                "confidence": "low",
                "observed_at": ts,
                "sampled_at": ts,
                "stale": 0,
                "exhausted": 0,
            })

        daily_usage = [
            {
                "day": day,
                "source": "opencode_db",
                "home_key_hash": home_hash,
                "pool_key": pool_key,
                "member_key": member_key,
                "kind": "opencode",
                "model": model,
                "granularity": "config_home",
                "upsert_mode": "snapshot",
                **vals,
            }
            for (day, model), vals in usage_acc.items()
        ]
        return {
            "member_key": member_key,
            "kind": "opencode",
            "pool_key": pool_key,
            "home_path_resolved": home_path,
            "home_source": "profile_home",
            "identity_basis": "home_dir_assumed",
            "collector_kind": "opencode_local_db",
            "capability": "consumption_only",
            "collect_status": "ok",
            "collect_message": "仅支持读取本地消耗与成本（剩余额度本地不可直读）。",
            "windows": windows,
            "daily_usage": daily_usage,
            "cursors": [],
        }


def _scan_jsonl_prefix_for_backfill(
    path: Path,
    max_offset: int,
    on_event: Callable[[dict[str, Any]], None],
    *,
    chunk_bytes: int = 256 * 1024,
    max_total_bytes: int = 256 * 1024 * 1024,
) -> bool:
    """Stream complete JSONL lines from bytes [0, max_offset) without truncating at 4 MiB (I01-A).

    Returns ``True`` only when the entire consumed prefix ``[0, max_offset)`` was read;
    returns ``False`` if the file shrank/truncated, exceeded ``max_total_bytes``, or errored.
    """
    target = int(max_offset or 0)
    if target <= 0:
        return True
    if target > int(max_total_bytes):
        return False
    try:
        size = int(path.stat().st_size)
        if size < target:
            return False
        remaining = target
        pending = b""
        with path.open("rb") as fh:
            while remaining > 0:
                to_read = min(int(chunk_bytes), remaining)
                chunk = fh.read(to_read)
                if not chunk:
                    return False
                remaining -= len(chunk)
                buf = pending + chunk
                last_nl = buf.rfind(b"\n")
                if last_nl < 0:
                    pending = buf
                    continue
                complete_block = buf[: last_nl + 1]
                pending = buf[last_nl + 1 :]
                for raw_line in complete_block.splitlines():
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line.decode("utf-8", errors="replace"))
                        if isinstance(obj, dict):
                            on_event(obj)
                    except ValueError:
                        continue
    except OSError:
        return False
    return True


def backfill_codex_recent_minute_buckets(
    home_path: str,
    *,
    cursors: dict[str, dict[str, Any]] | None = None,
    window_s: float = 5 * 3600.0,
    now: float | None = None,
) -> tuple[list[dict[str, Any]], bool, dict[str, int]]:
    """Rebuild trailing 5h Codex minute buckets from already-consumed [0, byte_offset) bytes (I01-A).

    Returns ``(buckets, complete, scanned_by_day)``. ``complete`` is ``False`` if any relevant
    file could not be scanned completely up to its legacy cursor offset. ``scanned_by_day`` lets
    the caller reconcile against ``quota_daily_usage`` to detect partially deleted log files.
    """
    ts = float(now if now is not None else time.time())
    cur_map = cursors or {}
    sessions_dir = Path(home_path) / "sessions"
    if not sessions_dir.is_dir():
        return [], True, {}
    home_hash = compute_home_key_hash(home_path)
    cutoff_min = int((ts - float(window_s)) // 60) * 60
    max_min = int(ts // 60) * 60 + 60
    today_start_ts = time.mktime(time.strptime(_day_from_ts(ts), "%Y-%m-%d"))
    win_start_day_ts = time.mktime(time.strptime(_day_from_ts(ts - float(window_s)), "%Y-%m-%d"))
    mtime_floor = min(ts - float(window_s) - 3600.0, today_start_ts - 60.0, win_start_day_ts - 60.0)
    buckets: dict[int, int] = {}
    scanned_by_day: dict[str, int] = {}
    all_complete = True

    for path in sorted(sessions_dir.rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            st = path.stat()
        except OSError:
            all_complete = False
            continue
        if float(st.st_mtime) < mtime_floor:
            continue
        cid = _file_cursor_id(path)
        prev_cur = cur_map.get(cid)
        if not prev_cur:
            continue
        prev_offset = int(prev_cur.get("byte_offset") or 0)
        if prev_offset <= 0:
            continue
        seen_ids: list[str] = []
        file_mtime = float(st.st_mtime)

        def _handle_codex_ev(ev: dict[str, Any], _seen: list[str] = seen_ids, _fm: float = file_mtime) -> None:
            payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
            if ev.get("type") != "event_msg" or payload.get("type") != "token_count":
                return
            obs_ts = _parse_ts(ev.get("timestamp"), _fm)
            info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
            last_u = info.get("last_token_usage") if isinstance(info.get("last_token_usage"), dict) else payload.get("last_token_usage")
            if not isinstance(last_u, dict) and isinstance(payload.get("token_usage"), dict):
                last_u = payload["token_usage"]
            if not isinstance(last_u, dict):
                return
            tot = int(last_u.get("total_tokens") or 0)
            turn_id = str(payload.get("turn_id") or "")
            dedup_key = hashlib.sha256(f"{ev.get('timestamp','')}|{turn_id}|{tot}".encode("utf-8")).hexdigest()[:16]
            if not _lru_add(_seen, dedup_key):
                return
            inp = int(last_u.get("input_tokens") or 0)
            out = int(last_u.get("output_tokens") or 0)
            cr = int(last_u.get("cached_input_tokens") or last_u.get("cache_read_tokens") or 0)
            cw = int(last_u.get("cache_write_input_tokens") or last_u.get("cache_write_tokens") or 0)
            reas = int(last_u.get("reasoning_tokens") or 0)
            eff_tok = tot if tot > 0 else (inp + out + cr + cw + reas)
            if eff_tok > 0:
                ev_day = _day_from_ts(obs_ts)
                scanned_by_day[ev_day] = scanned_by_day.get(ev_day, 0) + eff_tok
                m_ts = int(obs_ts // 60) * 60
                if cutoff_min <= m_ts <= max_min:
                    buckets[m_ts] = buckets.get(m_ts, 0) + eff_tok

        if not _scan_jsonl_prefix_for_backfill(path, prev_offset, _handle_codex_ev):
            all_complete = False

    out_buckets = [
        {"source": "codex_jsonl", "home_key_hash": home_hash, "minute_ts": m_ts, "total_tokens": tok}
        for m_ts, tok in sorted(buckets.items())
        if tok > 0
    ]
    return out_buckets, all_complete, scanned_by_day


def backfill_claude_recent_minute_buckets(
    home_path: str,
    *,
    cursors: dict[str, dict[str, Any]] | None = None,
    window_s: float = 5 * 3600.0,
    now: float | None = None,
) -> tuple[list[dict[str, Any]], bool, dict[str, int]]:
    """Rebuild trailing 5h Claude minute buckets from already-consumed [0, byte_offset) bytes (I01-A)."""
    ts = float(now if now is not None else time.time())
    cur_map = cursors or {}
    projects_dir = Path(home_path) / "projects"
    if not projects_dir.is_dir():
        return [], True, {}
    home_hash = compute_home_key_hash(home_path)
    cutoff_min = int((ts - float(window_s)) // 60) * 60
    max_min = int(ts // 60) * 60 + 60
    today_start_ts = time.mktime(time.strptime(_day_from_ts(ts), "%Y-%m-%d"))
    win_start_day_ts = time.mktime(time.strptime(_day_from_ts(ts - float(window_s)), "%Y-%m-%d"))
    mtime_floor = min(ts - float(window_s) - 3600.0, today_start_ts - 60.0, win_start_day_ts - 60.0)
    buckets: dict[int, int] = {}
    scanned_by_day: dict[str, int] = {}
    all_complete = True

    for path in sorted(projects_dir.rglob("*.jsonl")):
        try:
            st = path.stat()
        except OSError:
            all_complete = False
            continue
        if float(st.st_mtime) < mtime_floor:
            continue
        cid = _file_cursor_id(path)
        prev_cur = cur_map.get(cid)
        if not prev_cur:
            continue
        prev_offset = int(prev_cur.get("byte_offset") or 0)
        if prev_offset <= 0:
            continue
        seen_ids: list[str] = []
        file_mtime = float(st.st_mtime)

        def _handle_claude_ev(ev: dict[str, Any], _seen: list[str] = seen_ids, _fm: float = file_mtime) -> None:
            msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
            usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else ev.get("usage")
            if not isinstance(usage, dict):
                return
            mid = str(msg.get("id") or ev.get("message_id") or "")
            req_id = str(ev.get("requestId") or ev.get("request_id") or "")
            if mid or req_id:
                dedup_key = hashlib.sha256(f"{mid}|{req_id}".encode("utf-8")).hexdigest()[:16]
                if not _lru_add(_seen, dedup_key):
                    return
            obs_ts = _parse_ts(ev.get("timestamp"), _fm)
            inp = int(usage.get("input_tokens") or 0)
            out = int(usage.get("output_tokens") or 0)
            cr = int(usage.get("cache_read_input_tokens") or usage.get("cache_read_tokens") or 0)
            cw = int(usage.get("cache_creation_input_tokens") or usage.get("cache_write_tokens") or 0)
            tot = inp + out + cr + cw
            if tot > 0:
                ev_day = _day_from_ts(obs_ts)
                scanned_by_day[ev_day] = scanned_by_day.get(ev_day, 0) + tot
                m_ts = int(obs_ts // 60) * 60
                if cutoff_min <= m_ts <= max_min:
                    buckets[m_ts] = buckets.get(m_ts, 0) + tot

        if not _scan_jsonl_prefix_for_backfill(path, prev_offset, _handle_claude_ev):
            all_complete = False

    out_buckets = [
        {"source": "claude_jsonl", "home_key_hash": home_hash, "minute_ts": m_ts, "total_tokens": tok}
        for m_ts, tok in sorted(buckets.items())
        if tok > 0
    ]
    return out_buckets, all_complete, scanned_by_day


def backfill_recent_minute_buckets(
    kind: str,
    home_path: str,
    *,
    cursors: dict[str, dict[str, Any]] | None = None,
    window_s: float = 5 * 3600.0,
    now: float | None = None,
) -> tuple[list[dict[str, Any]], bool, dict[str, int]]:
    kl = str(kind or "").strip().lower()
    if kl == "codex":
        return backfill_codex_recent_minute_buckets(home_path, cursors=cursors, window_s=window_s, now=now)
    if kl in ("claude-code", "claude"):
        return backfill_claude_recent_minute_buckets(home_path, cursors=cursors, window_s=window_s, now=now)
    return [], True, {}


def collect_instance_quota(
    inst: dict[str, Any],
    *,
    salt: bytes,
    now: float | None = None,
    budget_tokens: int | None = None,
    cloud_api_enabled: bool = False,
    cursors: dict[str, dict[str, Any]] | None = None,
    prior_recent_5h_tokens: int | None = None,
    suppress_5h_estimate: bool = False,
    collector_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    mk = str(inst["member_key"])
    kind = str(inst.get("kind") or "unknown").lower()
    home_path = str(inst.get("home_path_resolved") or "").strip()
    overrides = collector_overrides or {}

    # Hard guard: web AI room members never fall into local CLI quota collectors or fake 100%.
    from .web_member_profiles import WEB_MEMBER_SLUGS
    if kind in WEB_MEMBER_SLUGS or mk.startswith("oc:"):
        return {
            "member_key": mk,
            "kind": kind,
            "pool_key": "",
            "home_path_resolved": "",
            "home_source": "",
            "identity_basis": "web_remote_unknown",
            "collector_kind": "web_remote_unknown",
            "capability": "unsupported_kind",
            "collect_status": "unavailable",
            "collect_message": "网页端平台不开放额度查询接口，额度未知。",
            "note": "web_platform_quota_unknown",
            "remaining_pct": None,
            "windows": [],
            "daily_usage": [],
            "minute_buckets": [],
            "cursors": [],
        }

    if kind in ("codex", "claude-code", "claude", "antigravity", "opencode") and not home_path:
        if not (kind == "antigravity" and overrides.get("ag_rpc_fetcher") is not None):
            return {
                "member_key": mk,
                "kind": kind,
                "pool_key": "",
                "home_path_resolved": "",
                "home_source": str(inst.get("home_source") or ""),
                "identity_basis": "home_dir_assumed",
                "collector_kind": "unresolved_home",
                "capability": "unsupported_kind",
                "collect_status": "pending_observation",
                "collect_message": "未解析到实例 HOME 目录，暂无法采集额度。",
                "windows": [],
                "daily_usage": [],
                "minute_buckets": [],
                "cursors": [],
            }

    if kind == "codex":
        return CodexJsonlCollector().collect(
            member_key=mk, home_path=home_path, salt=salt,
            cursors=cursors, budget_tokens=budget_tokens,
            prior_recent_5h_tokens=prior_recent_5h_tokens,
            suppress_5h_estimate=suppress_5h_estimate,
            cloud_api_enabled=cloud_api_enabled,
            cloud_probe=overrides.get("codex_cloud_probe"),
            now=now,
        )
    if kind in ("claude-code", "claude"):
        return ClaudeLocalCollector().collect(
            member_key=mk, home_path=home_path, salt=salt,
            cursors=cursors, budget_tokens=budget_tokens,
            prior_recent_5h_tokens=prior_recent_5h_tokens,
            suppress_5h_estimate=suppress_5h_estimate,
            cloud_api_enabled=cloud_api_enabled,
            cloud_probe=overrides.get("claude_cloud_probe"),
            now=now,
        )
    if kind == "antigravity":
        return AntigravityLsCollector().collect(
            member_key=mk, home_path=home_path, salt=salt,
            rpc_fetcher=overrides.get("ag_rpc_fetcher"),
            ls_probe=overrides.get("ag_ls_probe"),
            now=now,
        )
    if kind == "opencode":
        return OpenCodeDbCollector().collect(
            member_key=mk, home_path=home_path, salt=salt,
            budget_tokens=budget_tokens, now=now,
        )
    return {
        "member_key": mk,
        "kind": kind,
        "pool_key": "",
        "home_path_resolved": home_path,
        "home_source": str(inst.get("home_source") or ""),
        "identity_basis": "home_dir_assumed",
        "collector_kind": "unsupported",
        "capability": "unsupported_kind",
        "collect_status": "unsupported",
        "collect_message": "当前实例类型暂不支持本地额度采集。",
        "windows": [],
        "daily_usage": [],
        "minute_buckets": [],
        "cursors": [],
    }
