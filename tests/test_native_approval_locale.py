"""Synthetic native-dialog locale and duration checks. No actual UI or state access."""
import struct
import time
import unittest
from unittest.mock import Mock, patch

from open_computeruse import approval
from open_computeruse.approval_locale import TEXT


class NativeApprovalLocaleTests(unittest.TestCase):
    def test_all_locales_and_control_contract(self):
        self.assertEqual(set(TEXT), {"zh-CN", "zh-TW", "en-US", "ja-JP", "ko-KR", "fr-FR",
                                     "de-DE", "it-IT", "ru-RU"})
        for locale, t in TEXT.items():
            self.assertEqual(set(t), set(TEXT["en-US"]))
            for risk, reusable, once in (("L2", True, False), ("L3", True, True), ("L3", False, False)):
                with self.subTest(locale=locale, risk=risk, reusable=reusable):
                    summary = approval._approval_summary("fixture", "example.exe", "sample", risk, locale)
                    self.assertIn(t["risk"] + "　" + risk, summary)
                    w, h, rows = approval._dialog_layout(summary, durations=reusable, default_once=once, locale=locale)
                    c = {r[2]: r for r in rows}
                    self.assertEqual(len(c), len(rows))
                    self.assertEqual(rows[0][2], approval._CANCEL)
                    self.assertEqual(rows[0][0] & 0xf, 1)
                    self.assertEqual(c[approval._CANCEL][4], t["deny"])
                    self.assertEqual(c[102][4], summary)
                    self.assertEqual(c[105][4], risk+" · "+t["risk3_launch" if once else "risk3" if risk=="L3" else "risk2"])
                    self.assertEqual(c[107][4], t["default_once" if once else "default30" if reusable else "hint_once"])
                    self.assertNotIn(approval._REMEMBER,c)
                    self.assertEqual(c[115][4],t["launch_instance"]) if once else None
                    for i,key in enumerate(("once","session","seven","thirty","forever")):
                        if reusable:
                            self.assertEqual(c[approval._FIRST_DURATION+i][4], t[key])
                        else:
                            self.assertNotIn(approval._FIRST_DURATION+i,c)
                    for i, (_, (x,y,cw,ch), cid, _, _) in enumerate(rows):
                        self.assertTrue(0 <= x and 0 <= y and x+cw <= w and y+ch <= h, cid)
                        for _, (u,v,dw,dh), other, _, _ in rows[i+1:]:
                            self.assertFalse(x<u+dw and u<x+cw and y<v+dh and v<y+ch,(cid,other))
                    blob=approval._dialog_template(summary,durations=reusable,default_once=once,locale=locale)
                    self.assertEqual(struct.unpack_from("<H",blob,8)[0],len(rows))
                    for row in rows:
                        self.assertIn(row[4].encode("utf-16-le"),blob)
                    self.assertIn(t["title"].encode("utf-16-le"),blob)

    def test_callback_picks_matching_default_and_timeout_text(self):
        for locale,t in TEXT.items():
            for risk, once, expected in (("L3",True,"once"),("L2",False,"30d")):
                with self.subTest(locale=locale, risk=risk):
                    summary=approval._approval_summary("fixture","example.exe","sample",risk,locale)
                    fake=Mock()
                    fake.GetForegroundWindow.return_value=100
                    fake.CheckRadioButton.return_value=1
                    fake.SetTimer.return_value=1
                    fake.SetDlgItemTextW.return_value=1
                    fake.EndDialog.return_value=1
                    def dialog(_, template, owner, callback, parameter):
                        callback(200,approval._WM_INITDIALOG,0,0)
                        callback(200,approval._WM_CLOSE,0,0)
                        return approval._CANCEL
                    fake.DialogBoxIndirectParamW.side_effect=dialog
                    with patch.object(approval.ctypes,"WinDLL",return_value=fake), patch.object(approval,"ApprovalDialogTheme") as theme:
                        theme.return_value.color.return_value=None
                        result=approval._show_confirmation(summary,time.monotonic()+10,None,durations=True,
                                                           default_once=once,locale=locale)
                    self.assertEqual(result,approval._CANCEL)
                    self.assertEqual(fake.CheckRadioButton.call_args.args[-1],
                                     approval._FIRST_DURATION+approval._DURATIONS.index(expected))
                    self.assertIn(t["countdown_live"].format(seconds=10),
                                  [call.args[2] for call in fake.SetDlgItemTextW.call_args_list])

    def test_request_routes_locale_and_keeps_l3_one_shot_options_absent(self):
        for locale,t in TEXT.items():
            with patch.object(approval,"local_locale",return_value=locale), patch.object(approval,"_show_confirmation",
                    return_value=approval._APPROVE) as show:
                self.assertEqual(approval.confirm_scope("fixture","target","details","L3",None,False),"once")
                self.assertEqual(show.call_args.kwargs["locale"],locale)
                self.assertFalse(show.call_args.kwargs.get("durations",False))
            with patch.object(approval,"local_locale",return_value=locale), patch.object(approval,"_show_confirmation",
                    return_value=approval._FIRST_DURATION) as show:
                self.assertEqual(approval.confirm_scope("fixture","target","details","L3",None,True),"once")
                self.assertTrue(show.call_args.kwargs["default_once"])
                self.assertIn(t["launch_action"],show.call_args.args[0])
                self.assertNotIn("\r\n"+t["risk"]+"　L1",show.call_args.args[0])

    def test_localized_approval_windows_still_excluded_from_full_access(self):
        from open_computeruse import BRAND_NAME
        from open_computeruse.application_policy import eligible_full_access_window
        for locale,t in TEXT.items():
            with self.subTest(locale=locale):
                self.assertFalse(eligible_full_access_window({
                    "process":"python.exe", "title":f"{BRAND_NAME} — {t['title']}",
                    "class_name":"#32770", "owner_hwnd":None,
                }))

    def test_source_locale_precedence_read_only(self):
        from open_computeruse import approval_locale, updater
        from pathlib import Path
        with patch.dict(approval_locale.os.environ,{"GEMINI_MCP_STATE_DIR":r"C:\\synthetic"}), \
             patch.object(updater,"_read_locale_marker",side_effect=lambda path:"de-DE" if path.name=="ui-preferences.json" else "fr-FR") as marker, \
             patch.object(updater,"_detect_os_locale",return_value="ru-RU") as os_locale:
            self.assertEqual(approval_locale.local_locale(),"de-DE")
            self.assertEqual(marker.call_args.args[0].name,"ui-preferences.json")
            self.assertEqual(marker.call_count,1)
            os_locale.assert_not_called()
