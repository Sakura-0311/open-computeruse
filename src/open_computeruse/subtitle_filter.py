"""Safety filtering and formatting for the top-of-screen subtitle layer."""

from __future__ import annotations

import re
import unicodedata

# Common secret / token / credential patterns that must never appear on screen.
_SECRET_PATTERNS = (
    re.compile('["\\x27](?:type|key)["\\x27]\\s*:\\s*(?:"(?:\\\\.|[^"\\\\])*"?|\\x27(?:\\\\.|[^\\x27\\\\])*\\x27?)', re.IGNORECASE),
    re.compile('(?:api[_ -]?key|access[_ -]?token|auth[_ -]?token|token|secret|password|passwd|otp|verification[_ -]?code|local[_ -]?code|one[_ -]?time[_ -]?code|\\u5bc6\\u7801|\\u53e3\\u4ee4|\\u4ee4\\u724c|\\u5bc6\\u94a5|\\u91d1\\u9470|\\u9a8c\\u8bc1\\u7801|\\u9a57\\u8b49\\u78bc)["\\x27]?\\s*[:=\\uff1a]\\s*(?:"(?:\\\\.|[^"\\\\])*"?|\\x27(?:\\\\.|[^\\x27\\\\])*\\x27?|(?:Bearer|Basic)\\s+[^\\s,;\\uff0c\\uff1b"\\x27{}\\[\\]]+|[^\\s,;\\uff0c\\uff1b"\\x27{}\\[\\]]+)', re.IGNORECASE),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bgcu-[A-Za-z0-9._-]{8,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{8,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{12,}\b"),
    re.compile('\\b(?:Bearer|Basic)\\s+[^\\s,;"\\x27}]+', re.IGNORECASE),
    re.compile('\\b(?:AKIA|ASIA)[A-Z0-9]{16}\\b', re.IGNORECASE),
    re.compile('\\b(?:xox[baprs]-|github_pat_)[A-Za-z0-9_-]+', re.IGNORECASE),
    re.compile('(?:\\bOTP\\b|\\bverification code\\b|\\blocal code\\b|\\bone.time code\\b|\\u9a8c\\u8bc1\\u7801|\\u9a57\\u8b49\\u78bc)\\s*(?:(?:is\\b|\\u4e3a|\\u70ba|\\u662f)\\s*)?[:=\\uff1a]?\\s*\\d{4,10}\\b', re.IGNORECASE),
    re.compile(r"\b[A-Fa-f0-9]{24,}\b"),
    re.compile(r"\b[A-Za-z0-9+/_-]{32,}={0,2}\b"),
)

# Full filesystem paths (Windows drive paths, UNC paths, and common Unix root paths).
_PATH_PATTERNS = (
    re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:\\(?:[^\\/:*?\"<>|\r\n]+\\)*[^\\/:*?\"<>|\r\n]*"),
    re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:/(?:[^/:*?\"<>|\r\n\s]+/)*[^/:*?\"<>|\r\n\s]*"),
    re.compile(r"\\\\[^\\/\s]+\\[^\\/\s]+\\[^\s\"']+"),
    re.compile(r"(?<![A-Za-z0-9:])/(?:Users|home|etc|var|opt|tmp|root|private)/[^\s\"'，。；：、]+"),
)

_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?；;\n])|(?<=\.)\s+")

# Normalized stop commands (lowercase, no spaces, no punctuation) across all 9 UI locales + Spanish.
_STOP_PHRASES = frozenset({
    # zh-CN (简体中文)
    "停", "停下", "停止", "停止操作", "停止任务", "停止执行", "停下吧",
    "暂停任务", "暂停一下", "别动", "快停", "停下来", "给我停", "马上停",
    "立刻停", "住手", "取消", "取消任务", "取消操作", "中止", "中止任务",
    # zh-TW (繁體中文)
    "停止任務", "停止執行", "暫停任務", "暫停一下", "別動", "停下來",
    "給我停", "馬上停", "取消任務", "中止任務",
    # en-US (English)
    "stop", "halt", "cancel", "abort", "stopnow", "stopit",
    "pleasestop", "stopplease", "stopall", "stoptask", "stopthetask",
    "stopexecution", "stopoperation", "canceltask", "aborttask", "holdon",
    # ja-JP (日本語)
    "止まれ", "とまれ", "ストップ", "すとっぷ", "中止", "キャンセル", "きゃんせる",
    "やめて", "止めて", "とめて", "ストップして", "停止して", "止まって", "とまって",
    "操作を停止", "タスクを停止",
    # ko-KR (한국어)
    "멈춰", "멈춰줘", "멈춰라", "멈추기", "중지", "중지해", "중지해줘",
    "중단", "중단해", "중단해줘", "그만", "그만해", "취소", "취소해",
    "스톱", "정지", "정지해",
    # fr-FR (Français)
    "arrête", "arrete", "arrêtez", "arretez", "arrêter", "arreter",
    "arrêtetoi", "arretetoi", "arrêteça", "arreteca", "annule", "annuler",
    "annulez", "stoppe", "stopper", "stoppez", "interromps", "interrompre",
    # de-DE (Deutsch)
    "stopp", "stoppen", "stoppe", "anhalten", "haltan", "abbrechen",
    "abbruch", "brichab", "beenden", "aufhören", "aufhoeren", "hörauf",
    "hoerauf", "sofortstoppen", "bittestoppen",
    # es (Español)
    "detente", "deten", "detén", "detener", "detenga", "deténgase",
    "detengase", "alto", "para", "parar", "cancela", "cancelar",
    "aborta", "abortar", "basta", "porfavordetente",
    # it-IT (Italiano)
    "fermati", "ferma", "fermare", "fermate", "fermatiora", "fermatutto",
    "annulla", "annullare", "interrompi", "interrompere", "alt",
    "smetti", "smettila",
    # ru-RU (Русский)
    "стоп", "остановись", "останови", "остановить", "остановка",
    "отмена", "отмени", "отменить", "прерви", "прервать", "хватит",
    "прекрати", "прекратить", "стой", "постой",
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
    for pattern in _SECRET_PATTERNS:
        value = pattern.sub("[已隐藏敏感信息]", value)
    for pattern in _PATH_PATTERNS:
        value = pattern.sub("[已隐藏路径]", value)
    # Collapse repeated placeholders.
    value = re.sub(r"(?:\[已隐藏敏感信息\]\s*){2,}", "[已隐藏敏感信息] ", value).strip()
    value = re.sub(r"(?:\[已隐藏路径\]\s*){2,}", "[已隐藏路径] ", value).strip()
    if max_chars > 1 and len(value) > max_chars:
        return value[: max_chars - 1].rstrip() + "…"
    return value


_REPLAY_LURE = re.compile('(?:click|press|choose|select|tap|confirm|grant|please|you must|you should|need you to)\\s+(?:(?:the|on|this|now)\\s+)*(?:allow|approve|yes|authorize|permission|confirmation)|(?:点(?:击|擊)?|按下|选择|選擇|请点|請點|必须|必須|直接)\\s*(?:允许|允許|批准|同意|确认|確認|确定|確定|授权|授權)|(?:許可|承認|同意).{0,10}(?:クリック|押して)|(?:허용|승인).{0,10}(?:클릭|누르)|(?:cliquez|appuyez).{0,16}(?:autoriser|approuver|oui)|(?:klick|drück|wähl).{0,16}(?:zulassen|bestätigen|genehmigen)|(?:clicca|premi).{0,16}(?:consenti|approva|sì)|(?:нажм|выбер).{0,16}(?:разреш|одобр|подтверд)|(?:enter|send|provide|paste|tell me|输入|輸入|发送|發送|提供).{0,20}(?:password|api.?key|token|密码|密碼|密钥|金鑰|令牌)', re.IGNORECASE)
_REPLAY_TOKEN = re.compile(r"\b(?:sk-|gcu-|ghp_|github_pat_|AIza|Bearer\s+)\S*", re.IGNORECASE)
_REPLAY_PERSONAL = re.compile(r"[A-Z0-9.%+_-]+@[A-Z0-9.-]+\.[A-Z]{2,}|(?<!\d)(?:\d[ -]?){13,19}(?!\d)", re.IGNORECASE)


def sanitize_replay(text: str, max_chars: int = 240) -> str:
    """Use the capsule's additional display redaction for persisted replay, without
    changing planner inputs or trusted native approval text."""
    value = sanitize_subtitle(text, max_chars=0)
    value = _REPLAY_TOKEN.sub("[已隐藏敏感信息]", value)
    value = _REPLAY_PERSONAL.sub("[已隐藏敏感信息]", value)
    if _REPLAY_LURE.search(value):
        value = "[已隐藏模型权限诱导文字]"
    if max_chars > 1 and len(value) > max_chars:
        return value[:max_chars-1].rstrip() + "…"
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
    return picked + DETAIL_HINT_ZH, sanitized_full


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


def normalize_stop_phrase(text: str) -> str:
    """Normalize text for stop-command matching: NFKC, lowercase, strip all punctuation and whitespace."""
    if not isinstance(text, str):
        return ""
    value = unicodedata.normalize("NFKC", text).casefold()
    out = []
    for ch in value:
        cat = unicodedata.category(ch)
        # Drop whitespace, separators, control/format chars, and all punctuation/symbol marks.
        if cat[0] in ("C", "Z", "P"):
            continue
        out.append(ch)
    return "".join(out)


def is_stop_phrase(text: str) -> bool:
    """Return True when the utterance is an immediate stop command."""
    normalized = normalize_stop_phrase(text)
    return bool(normalized) and normalized in _STOP_PHRASES
