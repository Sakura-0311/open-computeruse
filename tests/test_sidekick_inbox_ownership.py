"""Windows capsule contracts for isolation of local templates and agent requests."""
from pathlib import Path


DESKTOP = Path(__file__).resolve().parents[1] / "desktop"
BAR = (DESKTOP / "TextBar.cs").read_text(encoding="utf-8")


def test_local_template_cannot_replace_or_consume_pending_agent_request():
    assert "mi.Click += delegate { RunTemplate(tpl); };" in BAR
    console = (DESKTOP / "DesktopApp.cs").read_text(encoding="utf-8")
    assert "if (textBar != null) textBar.RunTemplate(tpl);" in console
    run = BAR.split("internal void RunTemplate(TaskTemplate tpl)", 1)[1].split("private void ShowTemplatesMenu()", 1)[0]
    guard = run.split("if (incoming != null)", 1)[1].split("string errKey;", 1)[0]
    assert 'SetStatus("request", T("request"));' in guard and "return;" in guard
    for mutation in ("instruction.", "incomingRequestId", "DiscardIncomingRequest", "Dismiss(", "Begin("):
        assert mutation not in guard
    assert run.index("if (incoming != null)") < run.index("instruction.Text = tpl.Prompt;") < run.index("Begin(false);")


def test_inbox_checks_for_active_or_paused_task_before_and_after_await():
    gate = BAR.split("private bool CanDisplayIncomingRequest()", 1)[1].split("private async void CheckInbox()", 1)[0]
    assert "cancel == null && !taskPaused" in gate
    poll = BAR.split("private async void CheckInbox()", 1)[1].split("private async Task StopFromUi()", 1)[0]
    assert (poll.index("if (checking || !CanDisplayIncomingRequest()) return;")
            < poll.index('await client.Call("inbox"')
            < poll.index("if (!CanDisplayIncomingRequest()")
            < poll.index("incomingRequestId = requestId;"))
