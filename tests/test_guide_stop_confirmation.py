"""Offline source contracts for the desktop Guide/Stop dispatch boundary.

No WPF activation, real user32 interaction, model, or action is involved.
"""
import json
import re
import unittest
from pathlib import Path

D = Path(__file__).resolve().parents[1] / "desktop"
TEXT = (D / "TextBar.cs").read_text(encoding="utf-8")
CAPSULE = (D / "CapsuleSurface.cs").read_text(encoding="utf-8")


def section(start, end):
    a = TEXT.index(start)
    return TEXT[a:TEXT.index(end, a)]


class GuideStopContracts(unittest.TestCase):
    def test_guide_unavailable_never_confirms_and_pauses_after_retirement(self):
        waiter = section("private async Task<string> WaitForGuideConfirmation", "private bool ShouldConfirmWithGuide")
        self.assertIn('if (session == null) return "unavailable";', waiter)
        self.assertIn('if (!guideOverlay.ShowCandidate(pinnedTarget, action, summary))', waiter)
        self.assertEqual(waiter.count('return "confirm"'), 1)
        self.assertLess(waiter.index('!= "guide_confirmed"'), waiter.index('return "confirm"'))
        self.assertIn('guideSession.Call("guide_begin"', waiter)
        self.assertIn('guideSession.Call("guide_decision"', waiter)
        self.assertIn('{ "decision", "end" }', waiter)
        self.assertIn('pendingGuide.Task.Result ? "confirm" : "cancel"', waiter)
        gate = section("private async Task<string> ConfirmCandidate", "private async Task PreviewGuide")
        self.assertLess(gate.index('await CloseActiveStep();'), gate.index('if (decision == "unavailable")'))
        unavailable = gate[gate.index('if (decision == "unavailable")'):gate.index('else if (decision != "stale")')]
        self.assertIn('lastState = "paused";', unavailable)
        self.assertIn('taskPaused = true;', unavailable)
        self.assertIn('T("guide_unavailable")', unavailable)

    def test_waiter_expands_hidden_confirmation_panel(self):
        waiter = section("private async Task<string> WaitForGuideConfirmation", "private bool ShouldConfirmWithGuide")
        self.assertLess(waiter.index('guideConfirmPanel.Visibility = Visibility.Visible;'), waiter.index('capsule.SetExpanded(true);'))
        self.assertLess(waiter.index('capsule.SetExpanded(true);'), waiter.index('while (!pendingGuide.Task.IsCompleted)'))
        self.assertIn('confirmGuideBtn.Click += delegate { ResolveGuide(true); };', TEXT)
        self.assertIn('cancelGuideBtn.Click += delegate { ResolveGuide(false); };', TEXT)

    def test_guide_display_uses_candidate_not_model_metadata(self):
        for start, end in (
            ("private async Task<string> WaitForGuideConfirmation", "private bool ShouldConfirmWithGuide"),
            ("private async Task PreviewGuide", "private static bool CandidateRefExists"),
        ):
            code = section(start, end)
            self.assertIn("GuideCandidate.Derive(view, " + ("candidate" if "PreviewGuide" in start else "turn.CandidateJson") + ")", code)
            self.assertIn("guideOverlay.ShowCandidate", code)
            self.assertNotIn("turn.GuideBox", code)
            self.assertNotIn("turn.GuideLabel", code)
            self.assertNotIn("turn.GuideArrowFrom", code)
            self.assertNotIn("subtitle.ShowMessage(speak", code)
        code = (D / "GuideCandidate.cs").read_text(encoding="utf-8")
        self.assertIn("result.SummaryArg = count;", code)
        self.assertNotIn("result.SummaryArg = value;", code)
        for p in (D / "locales").glob("*.json"):
            locale = json.loads(p.read_text(encoding="utf-8"))
            for name in ("element", "click", "drag", "type", "key", "key_named", "scroll_up", "scroll_down"):
                self.assertTrue(locale["bar.guide_action_" + name].strip(), p.name)
    def test_missing_geometry_cannot_silently_downgrade_user_policy(self):
        policy = section("private bool ShouldConfirmWithGuide", "private async Task<string> ConfirmCandidate")
        self.assertNotIn('GuideBox', policy)
        self.assertNotIn('FindControlPhysicalRect', policy)
        self.assertIn('return true;', policy)
        self.assertNotIn('guideConfirmCheck', TEXT)
        self.assertNotIn('GuideEnabled', policy)
        self.assertIn('sidekickSettings.DirectControl', policy)

    def test_visual_switch_does_not_bypass_click_or_target_freshness(self):
        waiter = section("private async Task<string> WaitForGuideConfirmation", "private bool ShouldConfirmWithGuide")
        visual = waiter[waiter.index("bool drawGuide"):waiter.index("Func<bool> targetIsFresh")]
        self.assertIn("sidekickSettings.GuideEnabled", visual)
        self.assertIn("if (drawGuide)", visual)
        self.assertIn("guideOverlay.ShowCandidate", visual)
        self.assertNotIn("guide_begin", visual)
        self.assertIn("action.Viewport", waiter[:waiter.index("bool drawGuide")])
        freshness = waiter[waiter.index("Func<bool> targetIsFresh"):waiter.index("var guideSession")]
        self.assertIn("GetForegroundWindow() == pinnedTarget", freshness)
        for edge in ("Left", "Top", "Right", "Bottom"):
            self.assertIn(f"currentRect.{edge} == initialRect.{edge}", freshness)
        self.assertIn("!drawGuide || (guideOverlay != null && !guideOverlay.IsTargetMoved())", freshness)
        self.assertEqual(waiter.count("!targetIsFresh()"), 5)
        self.assertIn('GuideButtonBounds(confirmGuideBtn)', waiter)
        self.assertIn('GuideButtonBounds(cancelGuideBtn)', waiter)
        self.assertIn('{ "confirm", yes }, { "cancel", no }', waiter)
        self.assertIn('if (!targetIsFresh()) return "stale";\n                currentGuideNonce = nonce;', waiter)

    def test_every_execute_call_in_multistep_has_a_distinct_guide_barrier(self):
        step = section("private async Task RunMultiStep", "private async Task CloseActiveStep")
        calls = list(re.finditer(r'await ExecuteTurn\(', step))
        dispatch = section("private async Task<Json> ExecuteTurn", "private async Task PreviewGuide")
        self.assertIn('session.Call(batch ? "execute_batch" : "execute", token, fields)', dispatch)
        self.assertIn('!ShouldConfirmWithGuide() && currentGuideNonce == null', step)
        self.assertIn('batch = false;', step)
        self.assertEqual(len(calls), 2)
        pairs = [('guideDecision', 'ConfirmCandidate(view, snapshot["snapshot"], turn, speak, token)'),
                 ('relocatedDecision', 'ConfirmCandidate(relocatedView, snapshot["snapshot"], relocated, relocatedSpeak, token)')]
        offset = 0
        for call, (name, expression) in zip(calls, pairs):
            segment = step[offset:call.start()]
            self.assertIn(expression, segment)
            self.assertIn(f'if ({name} == "stale")', segment)
            self.assertIn("retries < 2 && await ReobserveStale(token)", segment)
            self.assertIn(f'if ({name} != "confirm") return;', segment)
            self.assertIn('EnsurePinnedPlanner(token);', segment)
            offset = call.end()
        self.assertIn('var relocatedView = snapshot["view"] as Json;', step)

    def test_guide_requests_cancel_and_end_is_bounded_without_delaying_stop(self):
        waiter = section("private async Task<string> WaitForGuideConfirmation", "private bool ShouldConfirmWithGuide")
        self.assertNotIn("CancellationToken.None", waiter)
        self.assertEqual(waiter.count("CancellationTokenSource.CreateLinkedTokenSource(token)"), 3)
        self.assertEqual(waiter.count("deadline.CancelAfter(TimeSpan.FromSeconds(5))"), 2)
        self.assertIn("deadline.CancelAfter(TimeSpan.FromSeconds(2))", waiter)
        self.assertLess(waiter.index("guideConfirmPanel.Visibility = Visibility.Collapsed;"),
                        waiter.index("if (!confirmed && nonce != null && !token.IsCancellationRequested)"))
        self.assertIn('ExceptionDispatchInfo.Capture(failure).Throw()', waiter)

    def test_guide_requires_unclipped_buttons_and_wakes_on_real_choice(self):
        bounds = section("private static bool GuideViewportContains", "private static bool SameGuideBounds")
        self.assertIn("ScrollContentPresenter", bounds)
        self.assertIn("ClipToBounds", bounds)
        self.assertIn("VisualTreeHelper.GetClip(ancestor)", bounds)
        self.assertIn("Contains(relative)", bounds)
        waiter = section("private async Task<string> WaitForGuideConfirmation", "private bool ShouldConfirmWithGuide")
        self.assertIn("SameGuideBounds(yes, GuideButtonBounds(confirmGuideBtn))", waiter)
        self.assertIn("SameGuideBounds(no, GuideButtonBounds(cancelGuideBtn))", waiter)
        self.assertIn("await Task.WhenAny(pendingGuide.Task, Task.Delay(150, token))", waiter)

    def test_unknown_execute_receipt_blocks_relocation_and_stale_retry(self):
        run = section("private async Task RunMultiStep", "private async Task CloseActiveStep")
        direct_guard = 'if (result.ContainsKey("unknown") && (!(result["unknown"] is bool) || (bool)result["unknown"])) return;'
        self.assertEqual(run.count(direct_guard), 2)
        self.assertLess(run.index(direct_guard), run.index('if (execState == "locate_failed"'))
        self.assertLess(run.rindex(direct_guard), run.index('else if (execState == "paused"'))
        close = section("private async Task CloseActiveStep", "private static string FormatStepEvidence")
        self.assertIn('SidekickStopReceipt.Valid(ack,false)', close)
        self.assertIn('lastState = "unknown";', close)
        self.assertIn('throw new OperationCanceledException();', close)

    def test_voice_stop_never_claims_stopped_before_receipt(self):
        self.assertIn("if (SubtitleSanitizer.IsStopPhrase(text))", TEXT)
        self.assertNotIn("voiceSettings.VoiceStopEnabled &&", TEXT)
        self.assertNotIn("voiceStopToggle", (D / "SidekickPage.cs").read_text(encoding="utf-8-sig"))
        branch = section('SubtitleSanitizer.IsStopPhrase(text)', '// A remote ASR transcript')
        self.assertIn('if (cancel != null) Interrupt("stop");', branch)
        self.assertIn('else await StopFromUi();', branch)
        self.assertNotIn('SetStatus("stopped"', branch)
        interrupt = section('private void Interrupt(string op,', 'private async Task<long> PickTarget')
        self.assertLess(interrupt.index('cancel.Cancel();'), interrupt.index('SetStatus("stopping"'))
        status = section('private void SetStatus(string phase', 'private bool CanPauseTask')
        self.assertIn('else if(cancel!=null && cancel.IsCancellationRequested){phase="stopping";', status)
        self.assertIn('if(unconfirmedStop!=null){phase="unknown";', status)
        self.assertIn('if(phase=="stopping") capsule.SetCaption(state.Text,false);', status)
        finish = TEXT[TEXT.index('private async Task Finish('):]
        self.assertLess(finish.index('SidekickStopReceipt.Valid'), finish.index('cancel = null;'))
        self.assertIn('catch { MarkStopUnconfirmed(session); }', finish)
        self.assertIn('if (ack.ContainsKey("unknown") && (bool)ack["unknown"]) lastState="unknown";', finish)
        self.assertIn('else if(phase=="stopping"){key="stopping";', CAPSULE)

    def test_all_nine_locale_messages(self):
        paths = list((D / "locales").glob("*.json"))
        self.assertEqual(len(paths), 9)
        for p in paths:
            locale = json.loads(p.read_text(encoding="utf-8"))
            self.assertTrue(locale['bar.guide_unavailable'].strip(), p.name)
            self.assertEqual(locale['capsule.stopping'], locale['state.stopping_short'], p.name)
            self.assertNotEqual(locale['capsule.stopping'], locale['capsule.stopped'], p.name)


if __name__ == '__main__':
    unittest.main()
