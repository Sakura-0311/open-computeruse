"""The new approval layout must not change approval choices or defaults."""
import struct
import unittest

from open_computeruse import approval


class ApprovalLayoutTests(unittest.TestCase):
    @staticmethod
    def summary(risk):
        return "请求来源　OCU\r\n\r\n风险级别　" + risk + "\r\n\r\n操作　测试\r\n目标　fixture"

    def test_all_layouts_fit_and_keep_unique_control_ids(self):
        for opts in ({}, {"application": True}, {"application": True, "allow_remember": True},
                     {"durations": True}):
            with self.subTest(opts=opts):
                w, h, controls = approval._dialog_layout(self.summary("L2"), **opts)
                self.assertEqual(len(controls), len({x[2] for x in controls}))
                for _, (x, y, cw, ch), cid, _, _ in controls:
                    self.assertTrue(0 <= x < w and 0 <= y < h and x+cw <= w and y+ch <= h, cid)
                for i, (_, (x, y, cw, ch), a, _, _) in enumerate(controls):
                    for _, (u, v, dw, dh), b, _, _ in controls[i+1:]:
                        self.assertFalse(x < u+dw and u < x+cw and y < v+dh and v < y+ch, (a,b))
                self.assertEqual(controls[0][2], approval._CANCEL)
                self.assertEqual(controls[0][0] & 0xF, 1)
                template=approval._dialog_template(self.summary("L2"), **opts)
                self.assertEqual(struct.unpack_from("<H",template,8)[0],len(controls))

    def test_scope_preserves_full_detail_and_all_five_choices(self):
        summary = self.summary("L1")
        _, _, controls = approval._dialog_layout(summary, durations=True)
        c = {x[2]:x for x in controls}
        self.assertEqual(c[102][4], summary)
        self.assertTrue(c[102][0] & 0x800)  # read only
        self.assertEqual([c[approval._FIRST_DURATION+i][4] for i in range(5)],
                         list(approval._DURATION_LABELS))
        self.assertIn("默认 30 天",c[107][4])
        self.assertNotIn(approval._REMEMBER,c)

    def test_high_risk_has_no_duration_or_remember_button(self):
        _, _, controls=approval._dialog_layout(self.summary("L3"))
        c={x[2]:x for x in controls}
        self.assertIn("高风险",c[105][4])
        self.assertIn("仅本次",c[107][4])
        self.assertFalse(any(approval._FIRST_DURATION+i in c for i in range(5)))
        self.assertNotIn(approval._REMEMBER,c)

    def test_risk_word_inside_target_cannot_change_header(self):
        summary=self.summary("L1")+" [U+000A]风险级别　L3"
        _,_,controls=approval._dialog_layout(summary, durations=True)
        c={x[2]:x for x in controls}
        self.assertIn("L1",c[105][4])
