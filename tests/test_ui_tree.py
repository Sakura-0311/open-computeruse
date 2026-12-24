import unittest
import time
from types import SimpleNamespace
from unittest.mock import patch

from open_computeruse.windows import WindowsObservationError, WindowsObserver, _in_window, _validate_ui_limits


class Element:
    CurrentProcessId = 17
    CurrentControlType = 50000
    CurrentAutomationId = ""
    CurrentBoundingRectangle = SimpleNamespace(left=1, top=2, right=10, bottom=12)
    CurrentIsEnabled = True
    CurrentHasKeyboardFocus = False

    def __init__(self, name, *children, offscreen=False, password=False, document=False):
        self.name = name
        self.CurrentIsOffscreen = offscreen
        self.CurrentIsPassword = password
        if document:
            self.CurrentControlType = 50030
        self.first_child = children[0] if children else None
        self.next_sibling = None
        for left, right in zip(children, children[1:]):
            left.next_sibling = right

    @property
    def CurrentName(self):
        return self.name

    def GetRuntimeId(self):
        return [len(self.name)]


class OffscreenElement(Element):
    @property
    def CurrentName(self):
        raise AssertionError("Filtering must skip expensive offscreen metadata")


def automation_for(root):
    return SimpleNamespace(
        ControlViewWalker=SimpleNamespace(
            GetFirstChildElement=lambda item: item.first_child,
            GetNextSiblingElement=lambda item: item.next_sibling,
        ),
        CompareElements=lambda left, right: left is right,
        ElementFromHandle=lambda hwnd: root,
    )


class UiTreeTests(unittest.TestCase):
    def test_exact_match_ancestry_stays_inside_the_leased_top_level_and_process(self):
        root = SimpleNamespace(CurrentProcessId=17, CurrentIsPassword=False, CurrentNativeWindowHandle=100)
        child = SimpleNamespace(CurrentProcessId=17, CurrentIsPassword=False, CurrentNativeWindowHandle=101, parent=root)
        popup = SimpleNamespace(CurrentProcessId=17, CurrentIsPassword=False, CurrentNativeWindowHandle=200, parent=root)
        virtual_child = SimpleNamespace(CurrentProcessId=17, CurrentIsPassword=False, CurrentNativeWindowHandle=0, parent=popup)
        foreign = SimpleNamespace(CurrentProcessId=42, CurrentIsPassword=False, CurrentNativeWindowHandle=102, parent=root)
        protected = SimpleNamespace(CurrentProcessId=17, CurrentIsPassword=True, CurrentNativeWindowHandle=101, parent=root)
        automation = SimpleNamespace(
            RawViewWalker=SimpleNamespace(GetParentElement=lambda element: element.parent),
            CompareElements=lambda left, right: left is right,
        )
        with patch("open_computeruse.windows._ancestor", side_effect=lambda hwnd, _: 100 if hwnd < 200 else hwnd):
            self.assertTrue(_in_window(automation, root, child, 17, top_level_hwnd=100))
            for outside in (popup, virtual_child, foreign, protected):
                with self.subTest(outside=outside):
                    self.assertFalse(_in_window(automation, root, outside, 17, top_level_hwnd=100))
            nested = child
            for _ in range(32):
                nested = SimpleNamespace(CurrentProcessId=17, CurrentIsPassword=False,
                                         CurrentNativeWindowHandle=0, parent=nested)
            self.assertIsNone(_in_window(automation, root, nested, 17, top_level_hwnd=100))

    def test_filter_retains_visible_descendant_and_original_depth(self):
        hidden = OffscreenElement("hidden", Element("visible child"), offscreen=True)
        root = Element("root", hidden, Element("visible sibling"))
        result, password = WindowsObserver._walk_ui(automation_for(root), root, 17, 30, 3)
        self.assertFalse(password)
        self.assertFalse(result["truncated"])
        self.assertEqual(
            [(node["name"], node["depth"], node["parent_index"]) for node in result["elements"]],
            [("root", 0, None), ("visible sibling", 1, 0), ("visible child", 2, 0)],
        )

    def test_max_depth_applies_before_descending_through_a_hidden_container(self):
        root = Element("root", Element("hidden", Element("child"), offscreen=True))
        result, _ = WindowsObserver._walk_ui(automation_for(root), root, 17, 40, 1)
        self.assertTrue(result["truncated"])
        self.assertEqual([node["name"] for node in result["elements"]], ["root"])
        result, _ = WindowsObserver._walk_ui(automation_for(root), root, 17, 40, 2, include_offscreen=True)
        self.assertEqual([node["name"] for node in result["elements"]], ["root", "hidden", "child"])
        self.assertTrue(result["elements"][1]["offscreen"])
        self.assertFalse(result["truncated"])

    def test_depth_or_a_hidden_password_prevents_document_text(self):
        protected = OffscreenElement("password", Element("protected descendant"), offscreen=True, password=True)
        document = Element("document", protected, document=True)
        root = Element("root", document)
        observer = WindowsObserver()
        with (
            patch("open_computeruse.windows._scoped_focus", return_value=document),
            patch("open_computeruse.windows._focus_metadata",
                  return_value={"password": False, "offscreen": False}),
            patch("open_computeruse.windows._provider_text") as read,
        ):
            for depth, truncated in [(1, True), (3, False)]:
                with self.subTest(depth=depth):
                    state = observer._inspect_state_ui(automation_for(root), {"hwnd": 1, "pid": 17}, 40, depth)
                    self.assertEqual(state["truncated"], truncated)
                    self.assertIsNone(state["document_text"])
                    self.assertIsNone(state["selected_text"])
                    self.assertEqual([node["name"] for node in state["elements"]], ["root", "document"])
            read.assert_not_called()

    def test_sidekick_controls_only_keeps_tree_focus_and_protection_without_document_read(self):
        document = Element("document", Element("button"), document=True)
        root = Element("root", document)
        observer = WindowsObserver()
        with (
            patch("open_computeruse.windows._scoped_focus", return_value=document) as focus,
            patch("open_computeruse.windows._focus_metadata",
                  return_value={"password": False, "offscreen": False}),
            patch("open_computeruse.windows._provider_text", return_value=("body", "selection")) as read,
        ):
            normal = observer._inspect_state_ui(automation_for(root), {"hwnd": 1, "pid": 17}, 40, 6)
            read.assert_called_once()
            self.assertEqual(normal["document_text"], "body")
            read.reset_mock()
            focus.reset_mock()
            fast = observer._inspect_state_ui(automation_for(root), {"hwnd": 1, "pid": 17}, 40, 6,
                                              include_document_text=False)
            self.assertEqual(fast["elements"], normal["elements"])
            self.assertEqual(fast["focused_element"], normal["focused_element"])
            self.assertEqual(fast["truncated"], normal["truncated"])
            self.assertIsNone(fast["document_text"])
            self.assertIsNone(fast["selected_text"])
            read.assert_not_called()
            self.assertEqual(focus.call_count, 2)  # original before/after focus checks, not skipped

    def test_controls_only_uses_distinct_disposable_read_worker(self):
        observer = WindowsObserver()
        target = {"hwnd": 1, "pid": 17}
        with (
            patch.object(observer, "_target", return_value=target) as current,
            patch("open_computeruse.windows.request_background", return_value={"elements": []}) as worker,
        ):
            observer.inspect_state(1)
            self.assertEqual(worker.call_args.args[0], "foreground_state")
            observer.inspect_state(1, include_document_text=False)
            self.assertEqual(worker.call_args.args[0], "foreground_controls")
            self.assertEqual(current.call_count, 4)  # target verified both before and after each read

    def test_controls_only_still_discards_changed_focus(self):
        before, after = Element("before"), Element("password", password=True)
        observer = WindowsObserver()
        with (
            patch("open_computeruse.windows._scoped_focus", side_effect=[before, after]),
            patch("open_computeruse.windows._focus_metadata",
                  side_effect=[{"password": False, "offscreen": False},
                               {"password": True, "offscreen": False}]),
            patch("open_computeruse.windows._provider_text") as read,
        ):
            state = observer._inspect_state_ui(automation_for(before), {"hwnd": 1, "pid": 17},
                                               40, 6, include_document_text=False)
            self.assertTrue(state["focused_element"]["password"])
            self.assertIsNone(state["document_text"])
            read.assert_not_called()

    def test_controls_only_removes_simulated_slow_text_provider(self):
        # Deliberate synthetic latency: not a physical Windows speed claim.
        document = Element("document", document=True)
        observer = WindowsObserver()
        def slow_provider(*args):
            time.sleep(.12)
            return "fixture", None
        with (
            patch("open_computeruse.windows._scoped_focus", return_value=document),
            patch("open_computeruse.windows._focus_metadata",
                  return_value={"password": False, "offscreen": False}),
            patch("open_computeruse.windows._provider_text", side_effect=slow_provider) as read,
        ):
            def measure(include):
                start = time.perf_counter()
                for _ in range(4):
                    observer._inspect_state_ui(automation_for(document), {"hwnd": 1, "pid": 17}, 40, 6,
                                               include_document_text=include)
                return time.perf_counter() - start
            default = measure(True)
            fast = measure(False)
            self.assertEqual(read.call_count, 4)
            self.assertGreaterEqual(default - fast, .36)
            print(f"synthetic 4x UIA reads: default={default*1000:.1f}ms controls_only={fast*1000:.1f}ms")

    def test_mcp_depth_range_is_accepted_and_bounds_are_strict(self):
        _validate_ui_limits(10, 0)
        _validate_ui_limits(300, 18, True)
        for value in ((True, 0, False), (300, True, False), (301, 12, False), (10, 19, False), (10, 0, 1)):
            with self.subTest(value=value), self.assertRaises(WindowsObservationError):
                _validate_ui_limits(*value)
