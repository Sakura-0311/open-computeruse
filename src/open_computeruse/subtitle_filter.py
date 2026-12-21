"""Safety filtering and formatting for the top-of-screen subtitle layer."""

from __future__ import annotations

import re
import unicodedata

# Common secret / token / credential patterns that must never appear on screen.
_SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bgcu-[A-Za-z0-9._-]{8,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{8,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bBearer\s+\S+", re.IGNORECASE),
    re.compile(
        r"(?:api[_-]?key|access[_-]?token|auth[_-]?token|token|secret|password|passwd|密码|令牌|密钥|口令)"
        r"\s*[:=：]\s*[^\s,;，；\"']+",
        re.IGNORECASE,
    ),
    re.compile(r"\b[A-Fa-f0-9]{24,}\b"),
    re.compile(r"\b[A-Za-z0-9+/_-]{32,}={0,2}\b"),
)

# Full filesystem paths (Windows drive paths, UNC paths, and common Unix root paths).
_PATH_PATTERNS = (
    re.compile(r"[A-Za-z]:\\(?:[^\\/:*?\"<>|\r\n]+\\)+[^\\/:*?\"<>|\r\n]*"),
    re.compile(r"[A-Za-z]:/(?:[^/:*?\"<>|\r\n\s]+/)+[^/:*?\"<>|\r\n\s]*"),
    re.compile(r"\\\\[^\\/\s]+\\[^\\/\s]+\\[^\s\"']+"),
    re.compile(r"(?<![A-Za-z0-9:])/(?:Users|home|etc|var|opt|tmp|root|private)/[^\s\"'，。；：、]+"),
)

_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?；;\n])|(?<=\.)\s+")

_STOP_PHRASES = frozenset({
    "停", "停下", "停止", "停止操作", "停止任务", "停止执行", "停下吧", "暂停任务",
    "别动", "快停", "停下来", "暂停一下", "给我停", "马上停", "立刻停", "住手",
    "stop", "cancel", "abort", "halt", "stop now", "please stop",
})

DETAIL_HINT_ZH = "（详情在悬浮栏）"


def _strip_control_and_bidi(text: str) -> str:
    cleaned = []
    for ch in text:
        if ch in ("\n", "\r", "\t"):
            cleaned.append(" ")
            continue
        cat = unicodedata.category(ch)
        if cat[0] == "C" or cat in ("Zl", "Zp"):
            continue
        cleaned.append(ch)
    return re.sub(r"\s+", " ", "".join(cleaned)).strip()


def sanitize_subtitle(text: str, max_chars: int = 120) -> str:
    """Redact credentials, tokens, and full paths, strip control chars, and truncate."""
    if not isinstance(text, str):
        return ""
    value = _strip_control_and_bidi(text)
    if not value:
        return ""
    for pattern in _PATH_PATTERNS:
        value = pattern.sub("[已隐藏路径]", value)
    for pattern in _SECRET_PATTERNS:
        value = pattern.sub("[已隐藏敏感信息]", value)
    # Collapse repeated placeholders.
    value = re.sub(r"(?:\[已隐藏敏感信息\]\s*){2,}", "[已隐藏敏感信息] ", value).strip()
    value = re.sub(r"(?:\[已隐藏路径\]\s*){2,}", "[已隐藏路径] ", value).strip()
    if max_chars > 1 and len(value) > max_chars:
        return value[: max_chars - 1].rstrip() + "…"
    return value


def split_conclusion_and_detail(full_text: str, max_subtitle_chars: int = 72) -> tuple[str, str | None]:
    """Keep subtitles concise (1-2 sentences); put longer answers into the expandable bar pane."""
    if not isinstance(full_text, str):
        return "", None
    raw = full_text.strip()
    if not raw:
        return "", None
    sanitized_full = sanitize_subtitle(raw, max_chars=2000)
    parts = [p.strip() for p in _SENTENCE_SPLIT.split(sanitized_full) if p.strip()]
    if len(sanitized_full) <= max_subtitle_chars and len(parts) <= 2:
        return sanitized_full, None

    budget = max(16, max_subtitle_chars - len(DETAIL_HINT_ZH))
    picked = ""
    for part in parts[:2]:
        candidate = (picked + part) if not picked else (picked + " " + part if part[0].isascii() else picked + part)
        if len(candidate) <= budget:
            picked = candidate
        elif not picked:
            picked = part[: budget - 1].rstrip() + "…"
            break
        else:
            break
    if not picked:
        picked = sanitized_full[: budget - 1].rstrip() + "…"
    return picked + DETAIL_HINT_ZH, raw


def format_high_risk_subtitle(
    action: str,
    target: str,
    step_index: int | None = None,
    total_steps: int | None = None,
) -> str:
    """Build a neutral, factual subtitle matching the native high-risk confirmation dialog."""
    safe_action = sanitize_subtitle(action or "敏感操作", max_chars=36)
    safe_target = sanitize_subtitle(target or "当前对象", max_chars=36)
    prefix = ""
    if isinstance(step_index, int) and isinstance(total_steps, int) and step_index > 0 and total_steps >= step_index:
        prefix = f"第 {step_index}/{total_steps} 步："
    return sanitize_subtitle(f"{prefix}高风险操作「{safe_action}」目标「{safe_target}」，等你确认", max_chars=120)


def is_stop_phrase(text: str) -> bool:
    """Return True when the utterance is an immediate stop command."""
    if not isinstance(text, str):
        return False
    normalized = _strip_control_and_bidi(text).casefold()
    # Strip leading/trailing punctuation and filler whitespace.
    normalized = re.sub(r"^[\s，。！？、,.!?;；:：\"'“”‘’「」『』（）()]+", "", normalized)
    normalized = re.sub(r"[\s，。！？、,.!?;；:：\"'“”‘’「」『』（）()]+$", "", normalized)
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized in _STOP_PHRASES
