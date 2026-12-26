"""Optional visual theme for the native dialog. It cannot approve or cancel anything."""
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path


def _prefer_dark():
    # Visual preferences must never trigger migration or create a state folder.
    try:
        custom = os.environ.get("GEMINI_MCP_STATE_DIR", "").strip()
        root = Path(custom) if custom else Path(os.environ["LOCALAPPDATA"]) / "OpenComputerUse"
        with (root / "ui-theme.txt").open("rb") as stream:
            preference = stream.read(32).decode("utf-8-sig").strip()
        if preference == "system":
            import winreg
            key = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
                return winreg.QueryValueEx(handle, "AppsUseLightTheme")[0] == 0
        return preference == "dark"
    except (KeyError, OSError, UnicodeError, ImportError):
        return False


class _HighContrast(c.Structure):
    _fields_ = [("size", w.UINT), ("flags", w.DWORD), ("scheme", w.LPWSTR)]


class _LogFont(c.Structure):
    _fields_ = [
        ("height", w.LONG), ("width", w.LONG), ("escapement", w.LONG),
        ("orientation", w.LONG), ("weight", w.LONG), ("italic", w.BYTE),
        ("underline", w.BYTE), ("strikeout", w.BYTE), ("charset", w.BYTE),
        ("out_precision", w.BYTE), ("clip_precision", w.BYTE),
        ("quality", w.BYTE), ("pitch_family", w.BYTE), ("face", w.WCHAR * 32),
    ]


def _rgb(value):
    return int(value[0:2],16) | (int(value[2:4],16)<<8) | (int(value[4:6],16)<<16)


class ApprovalDialogTheme:
    """Use native controls, system high-contrast mode, and short-lived GDI resources."""

    def __init__(self, hwnd, summary, *, risk=None):
        self.user = c.WinDLL("user32", use_last_error=True)
        self.gdi = c.WinDLL("gdi32", use_last_error=True)
        self.brushes = {}
        self.fonts = []
        self.enabled = False
        try:
            u, g = self.user, self.gdi
            u.SystemParametersInfoW.argtypes = (w.UINT, w.UINT, c.c_void_p, w.UINT)
            u.SystemParametersInfoW.restype = w.BOOL
            hc = _HighContrast(c.sizeof(_HighContrast), 0, None)
            if not u.SystemParametersInfoW(0x42, c.sizeof(hc), c.byref(hc), 0) or hc.flags & 1:
                return
            u.GetDlgItem.argtypes = (w.HWND, c.c_int)
            u.GetDlgItem.restype = w.HWND
            u.GetDlgCtrlID.argtypes = (w.HWND,)
            u.GetDlgCtrlID.restype = c.c_int
            u.SendMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
            u.SendMessageW.restype = c.c_ssize_t
            g.GetObjectW.argtypes = (w.HANDLE, c.c_int, c.c_void_p)
            g.GetObjectW.restype = c.c_int
            g.CreateFontIndirectW.argtypes = (c.POINTER(_LogFont),)
            g.CreateFontIndirectW.restype = w.HANDLE
            g.CreateSolidBrush.argtypes = (w.DWORD,)
            g.CreateSolidBrush.restype = w.HANDLE
            g.DeleteObject.argtypes = (w.HANDLE,)
            g.SetTextColor.argtypes = (w.HDC, w.DWORD)
            g.SetBkColor.argtypes = (w.HDC, w.DWORD)
            if risk is None:
                risk = next((line.removeprefix("风险级别　") for line in summary.split("\r\n")
                             if line.startswith("风险级别　")), "")
            dark = _prefer_dark()
            self.base, self.paper, self.ink = (
                ("151516", "212123", "F5F5F2") if dark else ("F7F7F5", "FFFFFF", "1A1A18")
            )
            # Risk remains explicit in the bold native label, independent of color.
            self.risk_bg, self.risk_ink = self.paper, self.ink
            for color in (self.base, self.paper):
                if color not in self.brushes:
                    brush = g.CreateSolidBrush(_rgb(color))
                    if not brush:
                        raise OSError("Could not create theme brush")
                    self.brushes[color] = brush
            # A bold heading and risk line; all controls retain their native behavior.
            for cid, scale in ((104, 1.20), (105, 1.0)):
                ctrl = u.GetDlgItem(hwnd, cid)
                font = u.SendMessageW(ctrl, 0x31, 0, 0) if ctrl else 0
                desc = _LogFont()
                if font and g.GetObjectW(font, c.sizeof(desc), c.byref(desc)):
                    desc.weight = 650
                    desc.height = round(desc.height * scale)
                    new = g.CreateFontIndirectW(c.byref(desc))
                    if new:
                        self.fonts.append(new)
                        u.SendMessageW(ctrl, 0x30, new, 1)
            self.enabled = True
        except Exception:
            # Visual failure must never change the underlying approval decision.
            self.enabled = False

    def color(self, message, hdc, child):
        if not self.enabled:
            return None
        try:
            if message == 0x136:  # WM_CTLCOLORDLG
                return self.brushes[self.base]
            if message not in (0x138, 0x135):  # STATIC / BUTTON; read-only edit is STATIC
                return None
            cid = self.user.GetDlgCtrlID(child)
            bg, ink = self.base, self.ink
            if cid == 105:
                bg, ink = self.risk_bg, self.risk_ink
            elif cid == 102:
                bg, ink = self.paper, self.ink
            self.gdi.SetTextColor(hdc, _rgb(ink))
            self.gdi.SetBkColor(hdc, _rgb(bg))
            return self.brushes[bg]
        except Exception:
            return None

    def close(self):
        for obj in list(self.brushes.values()) + self.fonts:
            try:
                self.gdi.DeleteObject(obj)
            except Exception:
                pass
        self.brushes.clear()
        self.fonts.clear()
