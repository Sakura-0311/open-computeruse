"""Offline request expiry, draft recovery, and integration wiring."""
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from open_computeruse.agent_planning import PlannerConnection


ROOT = Path(__file__).resolve().parents[1]


def test_request_expires_at_90_seconds_and_same_text_replacement_stays_queued():
    with patch("open_computeruse.agent_planning.time.monotonic") as now:
        now.return_value = 100
        planner = PlannerConnection()
        assert planner.handle("request", {"instruction": "Same"})["state"] == "queued"
        old = planner.handle("inbox", {})["request_id"]
        now.return_value = 189.999
        assert planner.matches_request(old)
        now.return_value = 190
        assert not planner.matches_request(old)
        assert planner.handle("request", {"instruction": "Same"})["state"] == "queued"
        replacement = planner.handle("inbox", {})
        assert replacement["request_id"] != old
        assert not planner.bind(SimpleNamespace(), "user-edited draft", old)
        assert planner.handle("inbox", {}) == replacement


def test_windows_draft_recovery_is_only_wired_to_the_first_observe_and_confirmed_retirement():
    bar = (ROOT / "desktop/TextBar.cs").read_text(encoding="utf-8")
    begin = bar.split("private async void Begin(", 1)[1].split("private ", 1)[0]
    assert begin.index("string entered = instruction.Text") < begin.index("instruction.Clear()")
    assert "questionDraftRevision != incomingDraftRevision" in begin
    assert "saved.Model == incomingPairingCode ? incomingRequestId : null" in begin
    assert begin.index("instruction.Clear()") < begin.index("new SidekickIncomingSubmission(")
    assert "new SidekickIncomingSubmission(editedIncoming ? entered : null, questionDraftRevision)" in begin
    assert "await Finish(incomingSubmission)" in begin
    observe = bar.split("private async Task RunMultiStep(", 1)[1].split("private async Task CloseActiveStep(", 1)[0]
    assert 'fields["request_id"] = presentedRequestId;' in observe
    assert 'if (iteration == 0 && incomingSubmission != null)' in observe
    assert 'incomingSubmission.RecordFirstObserveReply(observeState, unknown, expired);' in observe
    assert observe.count('incomingSubmission.RecordFirstObserveReply(') == 1
    finish = bar.split("private async Task Finish(", 1)[1]
    assert finish.index("SidekickStopReceipt.Valid") < finish.index("incomingSubmission.DraftToRestore")
    assert "unconfirmedStop == null && !closing && !stopRequired" in finish
    assert "instruction.Text = restoredDraft;" in finish
    assert 'T("request_expired")' in finish
    assert "Begin(" not in finish


@pytest.mark.parametrize("route", ["answer", "done", "clarify"])
def test_agent_result_does_not_clear_draft_edited_after_submission(route):
    bar = (ROOT / "desktop/TextBar.cs").read_text(encoding="utf-8")
    begin = bar.split("private async void Begin(", 1)[1].split("private ", 1)[0]
    assert begin.index("if (!resuming) instruction.Clear();") < begin.index("await RunMultiStep(")
    assert begin.index("instruction.IsEnabled = true;") < begin.index("await RunMultiStep(")

    run = bar.split("private async Task RunMultiStep(", 1)[1].split("private async Task CloseActiveStep(", 1)[0]
    result = run.split(f'if (turn.Mode == "{route}")', 1)[1].split("return;", 1)[0]
    assert ("taskPaused = true;" if route == "clarify" else "taskCompleted = true;") in result
    assert "instruction.Clear();" not in result

    # The same retirement path serves all results, including failed, paused
    # and unknown outcomes. It may restore a rejected draft, never clear one.
    finish = bar.split("private async Task Finish(", 1)[1]
    assert "instruction.Clear();" not in finish
    assert "instruction.Text = restoredDraft;" in finish

    interrupt = bar.split("private void Interrupt(", 1)[1].split("private ", 1)[0]
    assert 'if (op == "stop")' in interrupt
    assert "instruction.Clear();" in interrupt


def test_windows_draft_state_matrix():
    compiler = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if os.name != "nt" or not compiler.exists():
        pytest.skip("Windows C# compiler unavailable")
    with tempfile.TemporaryDirectory() as directory:
        out = Path(directory) / "draft-fixture.exe"
        subprocess.run([
            str(compiler), "/nologo", "/langversion:5", f"/out:{out}",
            str(ROOT / "desktop/SidekickIncomingSubmission.cs"),
            str(ROOT / "tests/fixtures/sidekick_incoming_submission_fixture.cs"),
        ], check=True, capture_output=True, text=True)
        run = subprocess.run([str(out)], check=True, capture_output=True, text=True)
        assert "17 draft assertions passed" in run.stdout
