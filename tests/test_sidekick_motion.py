"""No live windows, pointer injection or application sessions. Exercise the pure guard with synthetic surfaces."""
import sys, importlib.util
from pathlib import Path
from threading import Event,RLock
from types import SimpleNamespace
from unittest import TestCase,main
from unittest.mock import patch
root=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('guard_local_test',root/'src'/'open_computeruse'/'foreground_guard.py')
g=importlib.util.module_from_spec(spec)
sys.modules[spec.name]=g
spec.loader.exec_module(g)
class TestMotion(TestCase):
    def surface(self,dpi=96,origin=(479,107),buttons=None,xoffset=0):
        # Synthetic surface, no native hook installation or real pointer.
        scale=dpi/96
        self.pt=lambda x,y:g.wt.POINT(round(x*scale)+xoffset,round(y*scale))
        def rect(l,t,r,b):
            p,q=self.pt(l,t),self.pt(r,b)
            return (p.x,p.y,q.x,q.y)
        self.rect=rect(0,0,680,356)
        self.buttons=buttons or {"confirm":rect(24,174,123,212),"cancel":rect(136,174,216,212)}
        self.dpi=dpi
        self.top=17
        guard=object.__new__(g.ForegroundGuard)
        guard._inline_target=None
        guard._inline_lock=RLock()
        guard._guide_window_rect=guard._guide_rects=guard._guide_origin=guard._guide_dpi=None
        guard._guide_down=guard._guide_choice=None
        guard._capsule_rect=lambda hw:self.rect
        guard._effective_dpi=lambda hw:self.dpi
        guard.dialog=None
        xy=self.pt(*origin)
        guard.takeover=g.Takeover(xy.x,xy.y)
        guard.interrupted=guard.takeover.interrupted
        guard.changed=Event()
        self.assertTrue(guard.begin_inline(17,guide_rects=self.buttons))
        self.guard=guard
    def setUp(self):
        for attr,method in [('_root',lambda hw,n:hw),('_hit',lambda pt:self.top)]:
            patcher=patch.object(g,attr,method);patcher.start();self.addCleanup(patcher.stop)
        self.surface()
    def motion(self,x,y):
        self.guard.mouse_event(0x200,self.pt(x,y),injected=False)
    def approach(self,points):
        for x,y in points:
            self.motion(x,y)
            self.assertFalse(self.guard.interrupted.is_set(),(x,y))
            self.assertFalse(self.guard.guide_clicked("confirm"))
            self.assertFalse(self.guard.guide_clicked("cancel"))
    def test_direct(self):
        self.approach([(460,108),(300,144),(161,172),(64,191)])
    def test_curved_over_text(self):
        self.approach([(450,97),(388,88),(290,91),(223,115),(171,148),(63,193)])
    def test_down_then_left(self):
        self.approach([(478,128),(470,162),(449,187),(326,202),(158,201),(74,193)])
    def test_pass_cancel_then_correct(self):
        self.approach([(350,130),(230,166),(195,184),(151,143),(127,155),(80,192)])
    def test_reach_cancel_from_left(self):
        self.surface(origin=(34,120))
        self.approach([(43,151),(65,187),(112,145),(177,191)])
    def test_wide_display_negative_origin(self):
        for dpi in (96,120,144,192,240):
            with self.subTest(dpi=dpi):
                self.surface(dpi,xoffset=-2150)
                self.approach([(479,135),(454,181),(336,203),(128,190),(60,190)])
    def test_straight_exterior(self):
        self.surface(origin=(73,612))
        self.approach([(69,550),(64,320),(76,211)])
    def test_exterior_tangential_motion_pauses(self):
        self.surface(origin=(73,612))
        self.motion(287,593)
        self.assertTrue(self.guard.interrupted.is_set())
    def test_away_from_capsule_pauses(self):
        self.motion(650,440)
        self.assertTrue(self.guard.interrupted.is_set())
    def test_covered_hover_cannot_use_local_path(self):
        self.top=24
        self.motion(333,72)
        self.assertTrue(self.guard.interrupted.is_set())
    def test_post_press_drift_pauses(self):
        self.guard._guide_down="confirm"
        self.motion(151,181)
        self.assertTrue(self.guard.interrupted.is_set())
    def test_post_release_drift_pauses(self):
        self.guard._guide_choice="confirm"
        self.motion(151,188)
        self.assertTrue(self.guard.interrupted.is_set())
    def test_dpi_change_pauses(self):
        self.dpi=144
        self.motion(400,120)
        self.assertTrue(self.guard.interrupted.is_set())
    def test_window_shift_pauses(self):
        self.rect=(1,0,681,356)
        self.motion(401,121)
        self.assertTrue(self.guard.interrupted.is_set())
    def test_injection_pauses(self):
        self.guard.mouse_event(0x200,self.pt(79,195),injected=True)
        self.assertTrue(self.guard.interrupted.is_set())
        self.assertFalse(self.guard.guide_clicked("confirm"))
    def test_unrelated_click_pauses(self):
        self.guard.mouse_event(0x201,self.pt(415,166),injected=False)
        self.assertTrue(self.guard.interrupted.is_set())
        self.assertFalse(self.guard.guide_clicked("confirm"))
    def test_mismatched_release_pauses(self):
        self.guard._guide_down="confirm"
        self.guard.mouse_event(0x202,self.pt(170,187),injected=False)
        self.assertTrue(self.guard.interrupted.is_set())
        self.assertFalse(self.guard.guide_clicked("confirm"))
    def test_no_gate_normal_takeover(self):
        self.guard.end_inline()
        self.motion(405,105)
        self.assertTrue(self.guard.interrupted.is_set())
    def test_keyboard_interrupts(self):
        self.guard.keyboard_event(injected=False,key=0x20,modified=False)
        self.assertTrue(self.guard.interrupted.is_set())
    def test_move_far_above_button_route_pauses(self):
        self.motion(435,8)
        self.assertTrue(self.guard.interrupted.is_set())
    def test_hover_unrelated_edge_pauses(self):
        self.motion(639,317)
        self.assertTrue(self.guard.interrupted.is_set())
if __name__=='__main__':main()
