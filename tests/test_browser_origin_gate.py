"""Origin and capability-bound approval regression; no real browser/network."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from open_computeruse.browser import BrowserError, CdpAttachedBrowser, browser_origin, _SnapshotState, _ElementRef
from open_computeruse.core import Controls
from open_computeruse.desktop_auth import ClientScope
from open_computeruse.scope_auth import ScopedActions
from open_computeruse.input_devices import ActionRejected
import time


class OriginGateTests(TestCase):
    def controls(self, *, scoped=True):
        receipts = []
        d = SimpleNamespace(scopes=SimpleNamespace(enabled=scoped), _request=SimpleNamespace(receipts=receipts),
                            transport=ClientScope("client", "generation"), approve=Mock(), require_running=Mock())
        def grant(category, action, target, details, **kw):
            receipts.append({"scope":{"boundary":kw["boundary"],"action":category}})
        d._authorize_scope = Mock(side_effect=grant)
        c = SimpleNamespace(desktop=d, _cdp_browser=None, _cdp_grant="cdp", browser_grant="isolated")
        c._browser_context=lambda *a,**kw: Controls._browser_context(c,*a,**kw)
        c._browser_boundary=Controls._browser_boundary
        return c

    def test_origin_normalization(self):
        self.assertEqual(browser_origin("https://EXAMPLE.com:443/a?q=x"), "https://example.com")
        self.assertEqual(browser_origin("http://example.com:8080/a"), "http://example.com:8080")
        for bad in ["file:///tmp/x", "https://user:pass@example.com", "https://example.com:bad", "https://example.com\\evil"]:
            with self.assertRaises(BrowserError):
                browser_origin(bad)

    def test_grant_changes_with_origin_backend_and_frame(self):
        c=self.controls()
        b=SimpleNamespace(authorization_context=Mock(return_value={"origin":"https://alpha.invalid","epoch":1,"frames":["https://embed.invalid"]}))
        Controls._browser_observation(c,"task",b)
        self.assertEqual([x.kwargs["boundary"] for x in c.desktop._authorize_scope.call_args_list],
                         ["Browser isolated https://alpha.invalid","Browser isolated https://embed.invalid"])
        Controls._browser_observation(c,"task",b)
        self.assertEqual(c.desktop._authorize_scope.call_count,2)
        b.authorization_context.return_value={"origin":"https://beta.invalid","epoch":2}
        Controls._browser_observation(c,"task",b)
        self.assertEqual(c.desktop._authorize_scope.call_args.kwargs["boundary"],"Browser isolated https://beta.invalid")
        c._cdp_browser=b
        Controls._browser_observation(c,"task",b)
        self.assertEqual(c.desktop._authorize_scope.call_args.kwargs["boundary"],"Browser cdp https://beta.invalid")

    def test_changed_document_during_prompt_fails_closed(self):
        c=self.controls()
        b=SimpleNamespace(authorization_context=Mock(side_effect=[{"origin":"https://alpha.invalid","epoch":1},{"origin":"https://alpha.invalid","epoch":2}]))
        with self.assertRaisesRegex(BrowserError,"document changed"):
            Controls._browser_observation(c,"task",b)

    def test_legacy_lease_and_client_isolate_grants(self):
        c=self.controls(scoped=False)
        b=SimpleNamespace(authorization_context=Mock(return_value={"origin":"https://alpha.invalid","epoch":1}))
        Controls._browser_observation(c,"task",b)
        Controls._browser_observation(c,"task",b)
        self.assertEqual(c.desktop.approve.call_count,1)
        c.browser_grant="replacement-lease"
        Controls._browser_observation(c,"task",b)
        c.desktop.transport=ClientScope("client","other-generation")
        Controls._browser_observation(c,"task",b)
        self.assertEqual(c.desktop.approve.call_count,3)
        self.assertTrue(c.desktop.approve.call_args.kwargs["require_confirmation"])

    def test_anonymous_legacy_grants_do_not_survive_request(self):
        c=self.controls(scoped=False)
        c.desktop.transport=None
        b=SimpleNamespace(authorization_context=Mock(return_value={"origin":"https://alpha.invalid","epoch":1}))
        Controls._browser_observation(c,"task",b)
        Controls._browser_observation(c,"task",b)
        c.desktop._request=SimpleNamespace(receipts=[])
        Controls._browser_observation(c,"task",b)
        self.assertEqual(c.desktop.approve.call_count,2)

    def test_source_scope_uses_authenticated_generation(self):
        a=SimpleNamespace(transport=ClientScope("same-label","first-generation"))
        b=SimpleNamespace(transport=ClientScope("same-label","second-generation"))
        self.assertNotEqual(ScopedActions._source(a),ScopedActions._source(b))

    def test_cdp_refs_stale_after_external_navigation_and_host_change(self):
        browser=CdpAttachedBrowser(["alpha.invalid","beta.invalid"])
        browser._browser=object()
        page=SimpleNamespace(url="https://alpha.invalid/path",frames=[],main_frame=object())
        browser._page=page
        browser._page_epoch=1
        browser._snapshots["snapshot"]=_SnapshotState("snapshot",page.url,1,time.monotonic(),{"e1":_ElementRef("e1","button","Read",1,None,False)})
        self.assertEqual(browser.ref_name("snapshot","e1"),"Read")
        page.url="https://beta.invalid/path"
        browser._frame_navigated(page.main_frame)
        self.assertEqual(browser.authorization_context()["origin"],"https://beta.invalid")
        with self.assertRaises(BrowserError):
            browser.ref_name("snapshot","e1")
        page.url="https://denied.invalid/path"
        with self.assertRaises(BrowserError):
            browser.authorization_context()

    def test_cdp_fixed_node_must_not_dispatch_after_document_change(self):
        browser=CdpAttachedBrowser(["alpha.invalid","beta.invalid"])
        browser._browser=object()
        session=Mock()
        session.send.side_effect=lambda command, params=None: ({"object":{"objectId":"node"}} if command == "DOM.resolveNode" else
            {"node":{"backendNodeId":1}} if command == "DOM.describeNode" else {})
        page=SimpleNamespace(url="https://alpha.invalid/path",frames=[],main_frame=object(),
                             context=SimpleNamespace(new_cdp_session=Mock(return_value=session)))
        browser._page=page
        browser._page_epoch=1
        browser._snapshots["snapshot"]=_SnapshotState("snapshot",page.url,1,time.monotonic(),{"e1":_ElementRef("e1","button","Read",1,None,False)})
        binding=browser.bind_ref("snapshot","e1","click")
        page.url="https://beta.invalid/path"
        browser._frame_navigated(page.main_frame)
        with self.assertRaises(BrowserError):
            browser.click_ref("snapshot","e1",binding=binding)
        self.assertFalse(any(c.args[0] == "Runtime.callFunctionOn" for c in session.send.call_args_list))

    def test_cross_origin_download_redirect_never_dispatches_second_get(self):
        from contextlib import nullcontext
        from pathlib import Path
        from open_computeruse.browser import IsolatedBrowser
        browser=IsolatedBrowser(["alpha.invalid", "beta.invalid"])
        browser.validate_download=Mock()
        browser._download_directory=Mock(return_value=Path("."))
        response=Mock()
        response.status=302
        response.getheader.return_value="https://beta.invalid/file.txt"
        response.__enter__=Mock(return_value=response)
        response.__exit__=Mock(return_value=False)
        conn=Mock()
        conn.getresponse.return_value=response
        with patch("open_computeruse.browser._DownloadConnection",return_value=conn) as make, patch(
                "open_computeruse.browser._close_at_deadline",return_value=nullcontext()):
            with self.assertRaisesRegex(BrowserError,"different origin"):
                browser.download("https://alpha.invalid/start.txt")
            make.assert_called_once()
            conn.request.assert_called_once()

    def test_unbound_press_and_scroll_refuse_cross_origin_frame(self):
        from open_computeruse.browser import IsolatedBrowser
        b=IsolatedBrowser(["alpha.invalid","beta.invalid"])
        page=SimpleNamespace(keyboard=Mock(),mouse=Mock())
        b._active_page=Mock(return_value=page)
        b.authorization_context=Mock(return_value={"origin":"https://alpha.invalid","epoch":1,
                                                   "frames":["https://beta.invalid"]})
        for fn,args in [(b.press_key,("Enter",)), (b.scroll,(100,))]:
            with self.assertRaises(BrowserError):
                fn(*args)
        page.keyboard.press.assert_not_called()
        page.mouse.wheel.assert_not_called()
