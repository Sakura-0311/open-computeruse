"""Conservative admission for the optional cursor-free Button path.

This is intentionally a narrow affordance filter, not proof a provider's action is safe.
The normal foreground authorization, observation and commit gates remain mandatory.
"""
import re
import unicodedata

from .risk import requires_confirmation, is_high_risk_delete_action

FOREGROUND_HIT_FIELDS = (
    "runtime_id", "name", "automation_id", "control_type", "rect",
    "enabled", "offscreen", "password", "pid", "passive_descendant",
)

_DANGEROUS_PROCESSES = {
    "systemsettings.exe", "regedit.exe", "control.exe", "mmc.exe",
    "powershell.exe", "pwsh.exe", "windowsterminal.exe", "cmd.exe",
    "conhost.exe", "wscript.exe", "cscript.exe", "wt.exe", "consent.exe",
    "credentialuibroker.exe", "taskmgr.exe", "msiexec.exe", "lsass.exe", "runas.exe", "rundll32.exe",
}

# The explicit local trust profile must not classify a recognizably
# financial, communications or settings surface as ordinary based on an
# innocuous button or text field name. Normal individual approval is available.
_TRUSTED_PRIVATE_PROCESSES = {
    "wechat.exe", "weixin.exe", "outlook.exe", "olk.exe", "slack.exe",
    "teams.exe", "ms-teams.exe", "msteams.exe", "thunderbird.exe", "hxoutlook.exe",
    "whatsapp.exe", "telegram.exe", "discord.exe", "signal.exe", "mail.exe",
    "messenger.exe", "qq.exe", "qqnt.exe", "dingtalk.exe", "lark.exe", "feishu.exe",
    "bitwarden.exe", "1password.exe", "keepass.exe", "keepassxc.exe",
}
_TRUSTED_PRIVATE_CONTEXT = re.compile(
    r"\b(?:wechat|weixin|outlook|slack|teams|gmail|inbox|mail|email|messages?|messenger|"
    r"whatsapp|telegram|discord|signal|chat|dingtalk|lark|feishu|preferences|settings|"
    r"credit card|debit card|card number|cvv|cvc|banking|finance|billing|invoice|"
    r"recipient|recipient address|routing number|iban|transaction|balance|amount|"
    r"bitwarden|1password|keepass)\b"
    r"|微信|钉钉|飛書|飞书|郵件|邮件|收件箱|私信|聊天|消息|設定|设置|偏好设置|"
    r"银行卡|銀行卡|卡號|卡号|账单|帳單|金额|金額|转账|轉帳|收款人|信用卡|验证码|驗證碼"
    r"|受信トレイ|メール|チャット|設定|カード番号|請求|送金|口座|받은편지함|메일|채팅|설정|카드 번호|결제|계좌"
    r"|\b(?:courriel|messagerie|paramètres|facture|montant|destinataire|"
    r"einstellungen|rechnung|betrag|empfänger|posta|impostazioni|fattura|importo|destinatario|"
    r"почта|сообщения|настройки|сч[её]т|сумма|получатель)\b"
)

# Only unambiguous, ordinary informational UI affordances qualify.
# Generic OK/Continue/Confirm/Approve/Allow and other unknown names never qualify.
_INFORMATION_BUTTONS = frozenset("""
show details|hide details|more details|view details|show information|hide information|help|show help|test button
显示详情|隐藏详情|查看更多详情|查看详情|显示信息|隐藏信息|帮助|显示帮助|测试按钮
顯示詳情|隱藏詳情|查看更多詳情|查看詳情|顯示資訊|隱藏資訊|說明|顯示說明|測試按鈕
詳細を表示|詳細を隠す|詳細を見る|情報を表示|ヘルプ|ヘルプを表示|テストボタン
세부 정보 표시|세부 정보 숨기기|상세 정보 보기|도움말|도움말 표시|테스트 버튼
afficher les détails|masquer les détails|voir les détails|afficher les informations|aide|bouton de test
details anzeigen|details ausblenden|weitere details|informationen anzeigen|hilfe|testschaltfläche
mostra dettagli|nascondi dettagli|visualizza dettagli|mostra informazioni|aiuto|pulsante di prova
показать подробности|скрыть подробности|показать сведения|справка|показать справку|тестовая кнопка
""".replace("\n", "|").strip("|").split("|"))

_SENSITIVE_CONTEXT = re.compile(
    r"\b(?:password|passcode|pin|otp|credential|credentials|secret|security|account|administrator|admin|"
    r"purchase|buy|cart|payment|checkout|pay|order|transfer|withdraw|confirm|confirmation|approve|approval|allow|"
    r"authorization|authorize|permission|permissions|install|uninstall|restart|shutdown|factory reset|"
    r"renew|subscription|cancel subscription|bank|wallet|token|verification|mfa)\b"
    r"|密码|口令|凭据|秘密|安全|账户|账号|支付|付款|购买|订单|转账|批准|授权|允许|确认|安装|卸载|重启|关机|订阅|验证"
    r"|密碼|帳戶|帳號|憑據|安全|支付|付款|購買|訂單|轉帳|批准|授權|允許|確認|安裝|解除安裝|重新啟動|訂閱|驗證"
    r"|パスワード|認証|アカウント|購入|支払い|承認|確認|許可|インストール|セキュリティ"
    r"|비밀번호|암호|인증|계정|구매|결제|승인|확인|권한|설치|보안"
    r"|\b(?:mot de passe|paiement|achat|autorisation|confirmer|compte|installer|sécurité|"
    r"passwort|zahlung|kauf|genehmigung|bestätigen|konto|installieren|sicherheit|"
    r"pagamento|acquisto|autorizzazione|conferma|conto|installare|sicurezza|"
    r"пароль|плат[её]ж|покупка|подтвердить|подтверждение|разрешение|аккаунт|установка|безопасность)\b"
)


def _normalized(value):
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKC", value)
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    return " ".join(re.sub(r"[_-]+", " ", text).casefold().split())


def _sensitive(*values):
    return requires_confirmation(*values) or any(_SENSITIVE_CONTEXT.search(_normalized(value)) for value in values)


def _trusted_bounded(value, limit, *, allow_empty=False):
    if not isinstance(value, str) or "\x00" in value or (not allow_empty and not value.strip()):
        return False
    try:
        return len(value.encode("utf-16-le", errors="strict")) // 2 < limit
    except UnicodeError:
        return False


def trusted_label_context(*values):
    return not (_sensitive(*values)
                or any(_TRUSTED_PRIVATE_CONTEXT.search(_normalized(value)) for value in values))


def trusted_window_context(window):
    """Ordinary local trust is only available for a complete non-sensitive context."""
    if not isinstance(window, dict) or window.get("password") or window.get("is_pwd"):
        return False
    title, process = window.get("title"), window.get("process")
    if (not _trusted_bounded(title, 256) or not _trusted_bounded(process, 256)
            or not process.casefold().endswith(".exe") or "/" in process or "\\" in process
            or process.casefold() in _DANGEROUS_PROCESSES):
        return False
    return process.casefold() not in _TRUSTED_PRIVATE_PROCESSES and trusted_label_context(title, process)


def trusted_tree_context(window, tree, *, complete=True):
    """Bounded metadata-only tree proof; incomplete/unknown providers are not trust."""
    if (not trusted_window_context(window) or not isinstance(tree, dict)
            or type(tree.get("truncated")) is not bool or (complete and tree["truncated"])):
        return False
    # inspect_state samples focus separately from the element walk. It can be
    # outside a truncated returned tree and differ from the live pre/post focus.
    # A missing key is normal for metadata-only inspect_ui; an explicit None
    # from inspect_state means its own focused context was not established.
    if "focused_element" in tree and not trusted_focus_context(window, tree["focused_element"]):
        return False
    elements = tree.get("elements")
    if not isinstance(elements, list) or not 1 <= len(elements) <= 300:
        return False
    for item in elements:
        if not isinstance(item, dict) or type(item.get("offscreen")) is not bool:
            return False
        if (item.get("pid") != window.get("pid") or item.get("password") is not False
                or not _trusted_bounded(item.get("name"), 256, allow_empty=True)
                or not _trusted_bounded(item.get("automation_id"), 128, allow_empty=True)
                or item.get("is_pwd") or not trusted_label_context(item["name"], item["automation_id"])
                or not isinstance(item.get("control_type"), str)
                or not item["control_type"] or item["control_type"].isdigit()):
            return False
        if (not item["name"].strip() and not item["automation_id"].strip()
                and item["control_type"] in {"Edit", "ComboBox", "Spinner", "Slider", "Custom", "DataItem"}):
            return False
    return True


def trusted_scroll_context(window, path):
    """A wheel targets its actual hit ancestry, not the keyboard focus."""
    if (not trusted_window_context(window) or native_context_scopes(window, path) != []):
        return False
    safe_roles = {"Window", "Pane", "Group", "Document", "List", "ListItem", "Tree", "TreeItem",
                  "DataGrid", "DataItem", "Table", "Text", "Image", "ScrollBar", "Button", "Header", "HeaderItem"}
    seen = set()
    for item in path:
        runtime = item.get("runtime_id")
        if (not isinstance(runtime, list) or not runtime or any(type(v) is not int for v in runtime)
                or tuple(runtime) in seen or item.get("pid") != window.get("pid")
                or item.get("password") is not False or item.get("offscreen") is not False
                or item.get("enabled") is not True or item.get("control_type") not in safe_roles
                or not _trusted_bounded(item.get("name"), 256, allow_empty=True)
                or not _trusted_bounded(item.get("automation_id"), 128, allow_empty=True)
                or not trusted_label_context(item["name"], item["automation_id"])):
            return False
        seen.add(tuple(runtime))
    return True


def trusted_focus_context(window, focus):
    """Check actual scoped UIA metadata, never the field's value."""
    if not trusted_window_context(window) or not isinstance(focus, dict):
        return False
    runtime = focus.get("runtime_id")
    name, aid = focus.get("name"), focus.get("automation_id")
    if (not isinstance(runtime, list) or not runtime
            or any(type(part) is not int or not -(2**31) <= part < 2**31 for part in runtime)
            or type(focus.get("pid")) is not int or focus["pid"] != window.get("pid")
            or focus.get("focused") is not True or focus.get("enabled") is not True
            or focus.get("offscreen") is not False or focus.get("password") is not False
            or not _trusted_bounded(name, 256, allow_empty=True)
            or not _trusted_bounded(aid, 128, allow_empty=True)
            or focus.get("control_type") not in {
                "Button", "TabItem", "List", "ListItem", "Pane", "Edit", "Document", "Text", "Tree", "TreeItem",
                "MenuItem", "Hyperlink", "CheckBox", "RadioButton", "ToolBar", "ComboBox", "Window",
                "DataItem", "DataGrid", "ScrollBar", "Slider", "Spinner", "Header", "HeaderItem"}):
        return False
    editor = (window["process"].casefold() == "notepad.exe" and focus.get("editable") is True
              and focus.get("multiline") is True and focus.get("control_type") in {"Edit", "Document"})
    if not (name.strip() or aid.strip() or editor):
        return False
    return not focus.get("is_pwd") and trusted_label_context(name, aid)


def trusted_text_focus(window, focus):
    if not trusted_focus_context(window, focus) or focus.get("editable") is not True:
        return False
    # Allow the well-understood plain Notepad editor and explicitly named
    # search/find fields. Generic text fields may submit data to a third party.
    if (window["process"].casefold() == "notepad.exe" and focus.get("multiline") is True
            and focus.get("control_type") in {"Edit", "Document"}):
        return True
    names = {"search", "search box", "search field", "find", "find text", "searchbox",
             "搜索", "搜尋", "查找", "検索", "検索ボックス", "검색", "찾기", "rechercher", "suche",
             "cerca", "поиск"}
    return focus.get("control_type") == "Edit" and _normalized(focus.get("name")) in names


def foreground_hit_signature(path):
    return [{key: item.get(key) for key in FOREGROUND_HIT_FIELDS} for item in path]


def _bounded_labels(window, path):
    # The ordinary Win32 title and UIA labels are capped by the observer.
    # Exactly at a cap we cannot tell whether a sensitive suffix was lost.
    title = window.get("title")
    if window.get("password") or window.get("is_pwd") or not isinstance(title, str) or len(title) >= 256:
        return False
    # GetWindowTextW's 257-character buffer holds at most 256 UTF-16
    # code units, not Python Unicode code points. An astral prefix can
    # occupy every unit while hiding a sensitive suffix.
    try:
        if len(title.encode("utf-16-le", errors="strict")) // 2 >= 256:
            return False
    except UnicodeError:
        return False
    if not isinstance(path, list) or not 1 <= len(path) <= 16:
        return False
    for item in path:
        if not isinstance(item, dict) or item.get("password") or item.get("is_pwd"):
            return False
        name, automation_id = item.get("name"), item.get("automation_id")
        if (not isinstance(name, str) or len(name) >= 256
                or not isinstance(automation_id, str) or len(automation_id) >= 128):
            return False
    return True


def native_context_scopes(window, path):
    """Existing scopes for known sensitive contexts; None means fail closed.

    This is independent of the semantic button allowlist. Never silently
    classify a recognizably sensitive but unmapped context as ordinary L2.
    """
    if not _bounded_labels(window, path):
        return None
    scopes = []
    contexts = [(window["title"],)] + [
        (item["name"], item["automation_id"]) for item in path
    ]
    for labels in contexts:
        if is_high_risk_delete_action(*labels):
            scope = "destructive_delete"
        elif requires_confirmation(*labels):
            scope = "sensitive_actions"
        elif _sensitive(*labels):
            return None
        else:
            continue
        if scope not in scopes:
            scopes.append(scope)
    return scopes


def semantic_button_allowed(window, button, path=None):
    """Reject ambiguous names and any sensitive visible context; never grant permission."""
    title, process = window.get("title"), window.get("process")
    if (not _bounded_labels(window, [button]) or not title.strip() or not isinstance(process, str)
            or process.casefold() in _DANGEROUS_PROCESSES | {
                "keepass.exe", "keepassxc.exe", "bitwarden.exe", "1password.exe"
            } or _sensitive(title, process)):
        return False
    if (button.get("control_type") != "Button" or _normalized(button.get("name")) not in _INFORMATION_BUTTONS
            or button.get("password") or _sensitive(button.get("name"), button.get("automation_id"))):
        return False
    if path is not None:
        if not _bounded_labels(window, path):
            return False
        for item in path:
            if not isinstance(item, dict) or item.get("password") or _sensitive(item.get("name"), item.get("automation_id")):
                return False
    return True
