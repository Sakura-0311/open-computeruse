"""Render synthetic native approval layouts without showing or approving a real dialog."""
import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import sys
from PIL import Image

from open_computeruse import approval
from open_computeruse.approval_theme import ApprovalDialogTheme

user = c.WinDLL("user32", use_last_error=True)
gdi = c.WinDLL("gdi32", use_last_error=True)
proc_type = c.WINFUNCTYPE(c.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
user.CreateDialogIndirectParamW.argtypes = (w.HINSTANCE, c.c_void_p, w.HWND, proc_type, w.LPARAM)
user.CreateDialogIndirectParamW.restype = w.HWND
user.DestroyWindow.argtypes = (w.HWND,)
user.GetClientRect.argtypes = (w.HWND, c.POINTER(w.RECT))
user.GetClientRect.restype = w.BOOL
user.GetWindowRect.argtypes = (w.HWND, c.POINTER(w.RECT))
user.GetWindowRect.restype = w.BOOL
user.GetDC.argtypes = (w.HWND,)
user.GetDC.restype = w.HDC
user.ReleaseDC.argtypes = (w.HWND, w.HDC)
user.PrintWindow.argtypes = (w.HWND, w.HDC, w.UINT)
user.PrintWindow.restype = w.BOOL
user.IsWindowVisible.argtypes = (w.HWND,)
user.IsWindowVisible.restype = w.BOOL
user.SendMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
user.SendMessageW.restype = c.c_ssize_t
user.CheckRadioButton.argtypes = (w.HWND, c.c_int, c.c_int, c.c_int)
user.SetDlgItemTextW.argtypes = (w.HWND, c.c_int, w.LPCWSTR)
user.GetDlgItem.argtypes = (w.HWND, c.c_int)
user.GetDlgItem.restype = w.HWND
user.IsDlgButtonChecked.argtypes = (w.HWND, c.c_int)
user.IsDlgButtonChecked.restype = w.UINT
user.GetWindowTextLengthW.argtypes = (w.HWND,)
user.GetWindowTextLengthW.restype = c.c_int
user.GetWindowTextW.argtypes = (w.HWND,w.LPWSTR,c.c_int)
user.GetWindowTextW.restype = c.c_int
user.ScreenToClient.argtypes = (w.HWND,c.POINTER(w.POINT))
user.ScreenToClient.restype = w.BOOL
gdi.CreateCompatibleDC.argtypes = (w.HDC,)
gdi.CreateCompatibleDC.restype = w.HDC
gdi.CreateDIBSection.argtypes = (w.HDC, c.c_void_p, w.UINT, c.POINTER(c.c_void_p), w.HANDLE, w.DWORD)
gdi.CreateDIBSection.restype = w.HANDLE
gdi.SelectObject.argtypes = (w.HDC, w.HANDLE)
gdi.SelectObject.restype = w.HANDLE
gdi.DeleteObject.argtypes = (w.HANDLE,)
gdi.DeleteDC.argtypes = (w.HDC,)

def render(path, risk, durations):
    summary = "\r\n\r\n".join(("请求来源　Open Computer Use（预览）", "风险级别　"+risk,
        "操作　"+("点击普通控件" if durations else "点击发送按钮"),
        "目标　C:\\Preview\\DemoFixture.exe",
        "影响及参数　"+("仅示例应用的前台点击。此为静态预览，不会执行动作。" if durations else
                         "示例外部发送。此为静态预览，不会执行动作。")))
    tmpl = c.create_string_buffer(approval._dialog_template(summary, durations=durations))

    theme = None

    @proc_type
    def preview(hwnd,message,wparam,lparam):
        nonlocal theme
        if message == approval._WM_INITDIALOG:
            user.SetDlgItemTextW(hwnd, approval._COUNTDOWN, "25 秒后自动拒绝")
            if durations: user.CheckRadioButton(hwnd, approval._FIRST_DURATION,
                                               approval._FIRST_DURATION+4, approval._FIRST_DURATION+3)
            theme = ApprovalDialogTheme(hwnd, summary)
            return 1
        if theme is not None:
            brush = theme.color(message,wparam,lparam)
            if brush is not None: return brush
        return 0

    hwnd = user.CreateDialogIndirectParamW(None, tmpl, None, preview, 0)
    if not hwnd: raise OSError("could not create preview")
    try:
        assert not user.IsWindowVisible(hwnd), "Preview must stay hidden"
        if durations:
            assert user.IsDlgButtonChecked(hwnd,approval._FIRST_DURATION+3)==1
        else:
            assert not user.GetDlgItem(hwnd,approval._FIRST_DURATION)
        edit=user.GetDlgItem(hwnd, 102)
        buffer=c.create_unicode_buffer(user.GetWindowTextLengthW(edit)+1)
        user.GetWindowTextW(edit,buffer,len(buffer))
        assert buffer.value == summary
        client=w.RECT()
        assert user.GetClientRect(hwnd,c.byref(client))
        _,_,layout=approval._dialog_layout(summary,durations=durations)
        for _,_,cid,_,_ in layout:
            child=user.GetDlgItem(hwnd,cid)
            bounds=w.RECT()
            assert child and user.GetWindowRect(child,c.byref(bounds)),cid
            point=w.POINT(bounds.left,bounds.top)
            assert user.ScreenToClient(hwnd,c.byref(point))
            assert 0<=point.x and 0<=point.y and point.x+bounds.right-bounds.left<=client.right and point.y+bounds.bottom-bounds.top<=client.bottom,cid
        rect=w.RECT()
        assert user.GetWindowRect(hwnd,c.byref(rect))
        width,height=rect.right-rect.left,rect.bottom-rect.top
        assert width>0 and height>0
        dc=user.GetDC(hwnd);mem=gdi.CreateCompatibleDC(dc)
        info=(c.c_byte*40)()
        import struct
        raw=struct.pack("<IiiHHIIiiII",40,width,-height,1,32,0,width*height*4,0,0,0,0)
        c.memmove(info,raw,40)
        bits=c.c_void_p();bmp=gdi.CreateDIBSection(mem,info,0,c.byref(bits),None,0)
        if not bmp: raise OSError("DIB allocation failed")
        old=gdi.SelectObject(mem,bmp)
        try:
            # WM_PRINT without PRF_CHECKVISIBLE paints the hidden test window without showing it.
            user.SendMessageW(hwnd, 0x0317, mem, 0x1E)
            data=c.string_at(bits,width*height*4)
            im=Image.frombytes("RGB",(width,height),data,"raw","BGRX")
            assert len(im.getcolors(width*height))>5, "Blank preview"
            im.save(path)
            print(path.name, width,height, "hidden preview, no approval")
        finally:
            gdi.SelectObject(mem,old);gdi.DeleteObject(bmp);gdi.DeleteDC(mem);user.ReleaseDC(hwnd,dc)
    finally:
        user.DestroyWindow(hwnd)
        if theme is not None: theme.close()

if __name__=="__main__":
    out=Path(sys.argv[1]).resolve()
    out.mkdir(parents=True,exist_ok=True)
    render(out/"approval-l2.png","L2",True)
    render(out/"approval-l3.png","L3",False)
