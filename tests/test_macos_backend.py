"""Tests for Mac Phase 2 native backend logic, security redaction, diagnostics, and macOS CI Vision OCR."""

from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw, ImageFont
import pytest

from open_computeruse import __main__ as cli_main
from open_computeruse.desktop_backend import TccPermissionStatus
from open_computeruse.macos_backend import (
    MacOSBackend,
    build_mac_doctor_report,
    chunk_unicode_utf16,
    format_mac_doctor_report,
    is_secure_ax_node,
    logical_point_to_pixels,
    parse_macos_shortcut,
    pixel_to_logical_point,
    prune_ax_tree,
    recognize_text_from_image_bytes,
    run_vision_ocr_self_test,
    rect_logical_to_pixels,
    sanitize_ax_node,
    vision_bbox_to_pixel_rect,
)
from open_computeruse.macos_permissions import (
    MACOS_ACCESSIBILITY_DENIED,
    MACOS_ACCESSIBILITY_SETTINGS_URL,
    MACOS_SCREEN_CAPTURE_SETTINGS_URL,
    MACOS_SCREEN_RECORDING_DENIED,
    MacOSPermissionError,
    check_macos_permissions,
    macos_permission_remediation,
)
from open_computeruse.recovery import recovery_text


_MACOS_CJK_FONTS = (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
)


def test_retina_coordinate_roundtrip_and_rect() -> None:
    px = logical_point_to_pixels(150.0, 220.0, 2.0)
    assert px == (300, 440)
    pt = pixel_to_logical_point(300, 440, 2.0)
    assert pt == (150.0, 220.0)

    # Secondary monitor offset (logical origin=(1440, 0), pixel origin=(2880, 0), 2x scale)
    sec_px = logical_point_to_pixels(1540.0, 50.0, 2.0, origin_pt=(1440.0, 0.0), origin_px=(2880, 0))
    assert sec_px == (3080, 100)
    sec_pt = pixel_to_logical_point(3080, 100, 2.0, origin_pt=(1440.0, 0.0), origin_px=(2880, 0))
    assert sec_pt == (1540.0, 50.0)

    assert rect_logical_to_pixels(10.0, 20.0, 100.0, 50.0, 2.0) == [20, 40, 220, 140]


def test_vision_bbox_bottom_left_to_top_left_pixels() -> None:
    # Bottom-left box (x=0.1, y=0.7, w=0.4, h=0.2) in 1000x500 image
    # Top edge in top-left pixels = (1 - (0.7 + 0.2)) * 500 = 50
    # Bottom edge in top-left pixels = (1 - 0.7) * 500 = 150
    rect = vision_bbox_to_pixel_rect(0.1, 0.7, 0.4, 0.2, 1000, 500)
    assert rect == [100, 50, 500, 150]

    # Clamping out-of-bounds values cleanly
    clamped = vision_bbox_to_pixel_rect(-0.2, 0.9, 1.5, 0.3, 800, 600)
    assert clamped == [0, 0, 800, 60]


def test_macos_shortcut_mapping_and_unicode_utf16_chunking() -> None:
    copy_chord = parse_macos_shortcut("cmd+c")
    assert copy_chord.key_code == 0x08
    assert copy_chord.modifier_flags == 0x00100000

    cmd_shift_p = parse_macos_shortcut("Command+Shift+P")
    assert cmd_shift_p.key_code == 0x23
    assert cmd_shift_p.modifier_flags == (0x00100000 | 0x00020000)

    opt_left = parse_macos_shortcut("option+left")
    assert opt_left.key_code == 0x7B
    assert opt_left.modifier_flags == 0x00080000

    with pytest.raises(ValueError):
        parse_macos_shortcut("")
    with pytest.raises(ValueError):
        parse_macos_shortcut("cmd+nonexistentkey")

    # Ensure <= 16 UTF-16 code units per chunk and surrogate pairs stay atomic
    text = "Hello" + ("\U0001F680" * 10) + "你好世界12345"
    chunks = chunk_unicode_utf16(text, max_units=16)
    assert len(chunks) >= 2
    assert "".join(chunks) == text
    for ch_part in chunks:
        assert len(ch_part.encode("utf-16-le")) // 2 <= 16


def test_ax_secure_text_field_redaction_and_pruning() -> None:
    secret_role = {"role": "AXSecureTextField", "name": "Password", "AXValue": "s3cr3t!", "children": []}
    secret_subrole = {"role": "AXTextField", "subrole": "AXSecureTextField", "value": "topsecret", "children": []}
    normal = {"role": "AXTextField", "name": "Search", "value": "hello", "children": []}

    assert is_secure_ax_node(secret_role) is True
    assert is_secure_ax_node(secret_subrole) is True
    assert is_secure_ax_node(normal) is False

    sanitized_a = sanitize_ax_node(secret_role)
    assert sanitized_a["password"] is True
    assert sanitized_a["redacted"] is True
    assert sanitized_a["AXValue"] == ""

    sanitized_b = sanitize_ax_node(secret_subrole)
    assert sanitized_b["password"] is True
    assert sanitized_b["value"] == ""

    tree = {
        "role": "AXApplication",
        "children": [
            secret_role,
            {"role": "AXGroup", "children": [secret_subrole, normal, {"role": "AXButton", "name": "OK"}]},
        ],
    }
    pruned = prune_ax_tree(tree, max_depth=3, max_nodes=4)
    assert pruned["children"][0]["password"] is True
    assert pruned["children"][0]["AXValue"] == ""
    # max_nodes=4 caps children cleanly
    assert len(pruned["children"][1]["children"]) <= 1


def test_tcc_permission_remediation_and_recovery_links() -> None:
    status = check_macos_permissions(
        accessibility_checker=lambda: False,
        screen_capture_checker=lambda: False,
    )
    assert status.accessibility is False
    assert status.screen_recording is False
    assert status.all_granted is False
    assert MACOS_ACCESSIBILITY_DENIED in status.detail
    assert MACOS_SCREEN_RECORDING_DENIED in status.detail

    rem = macos_permission_remediation(status)
    codes = {item["code"]: item for item in rem}
    assert MACOS_ACCESSIBILITY_DENIED in codes
    assert MACOS_SCREEN_RECORDING_DENIED in codes
    assert codes[MACOS_ACCESSIBILITY_DENIED]["settings_url"] == MACOS_ACCESSIBILITY_SETTINGS_URL
    assert codes[MACOS_SCREEN_RECORDING_DENIED]["settings_url"] == MACOS_SCREEN_CAPTURE_SETTINGS_URL

    ax_recovery = recovery_text(MACOS_ACCESSIBILITY_DENIED, "Accessibility denied.", tool="observe_ui")
    assert '"retryable":false' in ax_recovery
    assert MACOS_ACCESSIBILITY_SETTINGS_URL in ax_recovery

    sc_recovery = recovery_text(MACOS_SCREEN_RECORDING_DENIED, "Screen capture denied.", tool="observe_window")
    assert '"retryable":false' in sc_recovery
    assert MACOS_SCREEN_CAPTURE_SETTINGS_URL in sc_recovery


def test_screencapture_cleanup_and_macos15_fallback(tmp_path: Path) -> None:
    backend = MacOSBackend()
    created_dirs: list[Path] = []
    real_mkdtemp = tempfile_dir_tracker(tmp_path, created_dirs)

    denied = TccPermissionStatus(screen_recording=False, accessibility=True, automation=True)
    with (
        patch("open_computeruse.macos_backend.is_macos", return_value=True),
        patch("open_computeruse.macos_backend.check_macos_permissions", return_value=denied),
    ):
        with pytest.raises(MacOSPermissionError) as err:
            backend.screenshot(101)
        assert err.value.code == MACOS_SCREEN_RECORDING_DENIED
        assert err.value.settings_url == MACOS_SCREEN_CAPTURE_SETTINGS_URL

    granted = TccPermissionStatus(screen_recording=True, accessibility=True, automation=True)
    with (
        patch("open_computeruse.macos_backend.is_macos", return_value=True),
        patch("open_computeruse.macos_backend.check_macos_permissions", return_value=granted),
        patch.object(backend, "window_info", return_value={"hwnd": 101, "rect": [0, 0, 200, 100], "scale_factor": 2.0}),
        patch.object(backend, "_uniform_scale", return_value=2.0),
        patch.object(backend, "_require_capture_context"),
        patch("open_computeruse.macos_backend.tempfile.mkdtemp", side_effect=real_mkdtemp),
        patch(
            "open_computeruse.macos_backend.subprocess.run",
            return_value=subprocess.CompletedProcess(args=["screencapture"], returncode=1, stdout=b"", stderr=b"fail"),
        ),
        patch.dict(sys.modules, {"Quartz": MagicMock(CGWindowListCreateImage=None)}),
    ):
        with pytest.raises(RuntimeError, match="Failed to capture macOS window 101"):
            backend.screenshot(101)

    # Temp dir was cleaned up in finally: even when capture failed and Quartz lacked CGWindowListCreateImage
    assert created_dirs and not created_dirs[0].exists()


def test_screenshot_security_checks_before_capture_and_before_release(tmp_path: Path) -> None:
    backend = MacOSBackend()
    permitted = TccPermissionStatus(screen_recording=True, accessibility=True, automation=True)
    win = {"hwnd": 101, "rect": [0, 0, 200, 100], "scale_factor": 2.0}
    reject = MacOSPermissionError("sensitive_window", "protected or unverified")
    with (patch("open_computeruse.macos_backend.is_macos", return_value=True),
          patch("open_computeruse.macos_backend.check_macos_permissions", return_value=permitted),
          patch.object(backend, "window_info", return_value=win),
          patch.object(backend, "_uniform_scale", return_value=2.0),
          patch.object(backend, "_require_capture_context", side_effect=reject),
          patch("open_computeruse.macos_backend.subprocess.run") as capture):
        with pytest.raises(MacOSPermissionError, match="protected or unverified"):
            backend.screenshot(101)
        capture.assert_not_called()

    created_dirs = []
    def fake_capture(argv, **_):
        Image.new("RGB", (200, 100)).save(argv[-1])
        return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
    with (patch("open_computeruse.macos_backend.is_macos", return_value=True),
          patch("open_computeruse.macos_backend.check_macos_permissions", return_value=permitted),
          patch.object(backend, "window_info", return_value=win),
          patch.object(backend, "_uniform_scale", return_value=2.0),
          patch.object(backend, "_require_capture_context", side_effect=[None, reject]) as guard,
          patch("open_computeruse.macos_backend.tempfile.mkdtemp", side_effect=tempfile_dir_tracker(tmp_path, created_dirs)),
          patch("open_computeruse.macos_backend.subprocess.run", side_effect=fake_capture)):
        with pytest.raises(MacOSPermissionError, match="protected or unverified"):
            backend.screenshot(101)
        assert guard.call_count == 2
        assert created_dirs and not created_dirs[0].exists()


def tempfile_dir_tracker(base: Path, out: list[Path]):
    counter = 0

    def _mkdtemp(prefix: str = "") -> str:
        nonlocal counter
        counter += 1
        d = base / f"{prefix}{counter}"
        d.mkdir(parents=True, exist_ok=True)
        out.append(d)
        return str(d)

    return _mkdtemp


def test_mac_doctor_report_and_cli_exit_zero(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    report = build_mac_doctor_report(
        permissions_fn=lambda: TccPermissionStatus(
            screen_recording=False,
            accessibility=True,
            automation=True,
        ),
        ocr_fn=lambda: {"ok": True, "elapsed_ms": 18.4, "recognized_preview": "GEMINI MCP 2026"},
        window_count_fn=lambda: 7,
        scale_fn=lambda: 2.0,
        tailscale_fn=lambda: "/opt/homebrew/bin/tailscale",
    )
    assert report["screen_scale_factor"] == 2.0
    assert report["visible_windows_count"] == 7
    assert report["permissions"]["accessibility"] is True
    assert report["permissions"]["screen_recording"] is False
    assert report["tailscale_cli"] == "/opt/homebrew/bin/tailscale"
    assert len(report["remediation"]) == 1
    assert report["remediation"][0]["code"] == MACOS_SCREEN_RECORDING_DENIED

    formatted = format_mac_doctor_report(report)
    assert "2.0x" in formatted
    assert MACOS_SCREEN_RECORDING_DENIED in formatted
    assert MACOS_SCREEN_CAPTURE_SETTINGS_URL in formatted

    monkeypatch.setattr(sys, "argv", ["gemini-computer-use", "--mac-doctor"])
    rc = cli_main.main()
    assert rc == 0
    captured = capsys.readouterr().out
    assert "Mac Doctor" in captured
    # JSON payload is also printed cleanly
    json_start = captured.index("{")
    parsed = json.loads(captured[json_start:])
    assert "permissions" in parsed and "vision_ocr_self_test" in parsed


@pytest.mark.skipif(sys.platform != "darwin", reason="Real Apple Vision / TCC checks require macOS")
def test_macos_live_vision_ocr_and_permissions_non_crashing() -> None:
    report = run_vision_ocr_self_test()
    assert report["ok"], report
    status = check_macos_permissions()
    assert isinstance(status, TccPermissionStatus)

    screen = MacOSBackend().screen_state(include_dpi=True)
    assert "virtual_rect" in screen and "dpi" in screen

    # Draw a clean high-contrast image containing English baseline text (+ Chinese when system CJK font exists)
    cjk_font = None
    for font_path in _MACOS_CJK_FONTS:
        if Path(font_path).is_file():
            try:
                cjk_font = ImageFont.truetype(font_path, size=34)
                break
            except OSError:
                continue

    img = Image.new("RGB", (720, 220), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    en_font = cjk_font or ImageFont.load_default()
    draw.text((30, 35), "OPEN COMPUTER USE 2026", fill=(0, 0, 0), font=en_font)
    if cjk_font is not None:
        draw.text((30, 110), "跨平台测试成功", fill=(0, 0, 0), font=cjk_font)

    buf = BytesIO()
    img.save(buf, format="PNG")
    result = recognize_text_from_image_bytes(buf.getvalue())

    assert result["engine"] == "apple_vision"
    recognized = result["text"].upper()
    assert "OPEN COMPUTER USE" in " ".join(recognized.split())
    assert result["coordinate_space"] == "image_pixels"
    assert result["words"] == result["lines"]
    assert result["words"]
    for item in result["lines"]:
        l, t, r, b = item["rect"]
        assert 0 <= l < r <= 720
        assert 0 <= t < b <= 220
    if cjk_font is not None:
        assert any(ch in result["text"] for ch in ("跨", "平", "台", "测", "试", "成", "功"))


def test_mac_doctor_fixture_checks_the_text_actually_rendered() -> None:
    with patch("open_computeruse.macos_backend.is_macos", return_value=True):
        for text, expected in (("OPEN COMPUTER USE 2026", True), ("GEMINI MCP 2026", False)):
            with patch("open_computeruse.macos_backend.recognize_text_from_image_bytes",
                       return_value={"text": text, "lines": []}):
                assert run_vision_ocr_self_test()["ok"] is expected


class _AXFixture:
    kAXValueCGPointType = 1
    kAXValueCGSizeType = 2

    def __init__(self, windows):
        self.app = {"AXWindows": windows, "AXRole": "AXApplication"}
        self.reads = []

    def AXUIElementCreateApplication(self, pid):
        return self.app

    def AXUIElementCopyAttributeValue(self, node, attr, ignored):
        self.reads.append((node, attr))
        return (0, node[attr]) if attr in node else (-25205, None)

    @staticmethod
    def AXUIElementGetPid(node, ignored):
        return 0, node.get("fixture_pid", 42)

    @staticmethod
    def AXValueGetValue(value, typ, ignored):
        return True, value


def _ax_fixture_window(title="A", x=10, children=None):
    return {"AXRole": "AXWindow", "AXTitle": title,
            "AXPosition": SimpleNamespace(x=x, y=20),
            "AXSize": SimpleNamespace(width=100, height=80),
            "AXChildren": list(children or []), "AXEnabled": True}


def _window_fixture_info():
    return {"hwnd": 7, "pid": 42, "title": "A", "logical_rect": [10, 20, 110, 100],
            "rect": [20, 40, 220, 200], "scale_factor": 2.0, "foreground": True}


def test_mac_scoped_ax_contract_secure_descendants_and_unverified_visibility():
    backend = MacOSBackend()
    secure = {"AXRole": "AXTextField", "AXSubrole": "AXSecureTextField", "AXTitle": "secret",
              "AXValue": "secret", "AXChildren": [{"AXRole": "AXButton", "AXTitle": "secret child"}]}
    other = _ax_fixture_window("B", children=[{"AXRole": "AXButton", "AXTitle": "other-window"}])
    ax = _AXFixture([_ax_fixture_window(children=[secure]), other])
    with (patch.object(backend, "_require_ax", return_value=ax),
          patch.object(backend, "window_info", return_value=_window_fixture_info()),
          patch.object(backend, "_uniform_scale", return_value=2.0)):
        state = backend.inspect_state(7, include_offscreen=True, include_document_text=False, cancelled=lambda: None)
        assert state["password_protected"] is True
        assert state["truncated"] is False
        assert state["focused_element"] is state["document_text"] is state["selected_text"] is None
        assert len(state["elements"]) == 2
        assert state["elements"][1]["password"] and state["elements"][1]["name"] == ""
        assert not any(node is secure and attr in {"AXValue", "AXTitle", "AXChildren", "AXIdentifier"} for node, attr in ax.reads)
        assert "other-window" not in str(state) and "secret" not in str(state)
        assert backend.find_exact(7, "secret") == {"elements": [], "truncated": True}
        with pytest.raises(MacOSPermissionError, match="interrupted"):
            backend.inspect_ui(7, cancelled=lambda: True)
        with pytest.raises(MacOSPermissionError, match="security context"):
            backend._require_capture_context(7, _window_fixture_info())
        capped = backend.inspect_ui(7, max_nodes=1, include_offscreen=True)
        assert capped["truncated"]


def test_mac_find_exact_only_verified_visible_elements():
    backend = MacOSBackend()
    element = {"AXRole": "AXButton", "AXTitle": "Go", "AXIdentifier": "g", "AXEnabled": True,
               "AXHidden": False, "AXPosition": SimpleNamespace(x=20, y=30),
               "AXSize": SimpleNamespace(width=15, height=12)}
    root = _ax_fixture_window(children=[element])
    ax = _AXFixture([root])
    ax.app["AXFocusedWindow"] = root
    with (patch.object(backend, "_require_ax", return_value=ax),
          patch.object(backend, "window_info", return_value=_window_fixture_info()),
          patch.object(backend, "_uniform_scale", return_value=2.0)):
        found = backend.find_exact(7, "Go", "g", control_type="AXButton")
        assert len(found["elements"]) == 1 and not found["truncated"]
        assert found["elements"][0]["rect"] == [40, 60, 70, 84]
        assert found["elements"][0]["runtime_id"] == []
        element.pop("AXHidden")
        assert backend.find_exact(7, "Go") == {"elements": [], "truncated": True}
        element["fixture_pid"] = 99
        ax.reads.clear()
        observed = backend.inspect_ui(7, include_offscreen=True)
        assert observed["truncated"] and len(observed["elements"]) == 1
        assert not any(node is element for node, attr in ax.reads)


def test_mac_ax_ambiguous_or_missing_root_and_cancelled_ocr_fail_closed():
    backend = MacOSBackend()
    with (patch.object(backend, "_require_ax", return_value=_AXFixture([_ax_fixture_window(), _ax_fixture_window()])),
          patch.object(backend, "window_info", return_value=_window_fixture_info())):
        with pytest.raises(MacOSPermissionError, match="uniquely matched"):
            backend.inspect_ui(7)
    with patch("open_computeruse.macos_backend.recognize_text_from_image_bytes") as recognize:
        with pytest.raises(MacOSPermissionError, match="interrupted"):
            backend.ocr_image(b"not used", cancelled=lambda: True)
        recognize.assert_not_called()
        recognize.return_value = {"words": [{"text": "test", "rect": [0, 0, 1, 1]}], "coordinate_space": "image_pixels"}
        assert backend.ocr_image(b"fixture")["coordinate_space"] == "image_pixels"


def test_mac_foreground_never_guesses_or_fabricates_identity_and_mixed_dpi_rejected():
    backend = MacOSBackend()
    with patch.object(backend, "list_windows", return_value=[{"foreground": False, "hwnd": 1}]):
        assert backend.foreground_window() is None
        assert backend.foreground_window(require_complete_identity=True) is None
    with patch.object(backend, "list_windows", return_value=[_window_fixture_info()]):
        assert backend.foreground_window()["hwnd"] == 7
        assert backend.foreground_window(require_complete_identity=True) is None
    screens = [SimpleNamespace(backingScaleFactor=lambda: 1.0), SimpleNamespace(backingScaleFactor=lambda: 2.0)]
    appkit = SimpleNamespace(NSScreen=SimpleNamespace(screens=lambda: screens))
    with patch("open_computeruse.macos_backend.is_macos", return_value=True), patch.dict(sys.modules, {"AppKit": appkit}):
        with pytest.raises(MacOSPermissionError, match="Mixed-DPI"):
            backend._uniform_scale()


def test_macos_phase3_swiftpm_bundle_and_workflows_layout() -> None:
    import yaml

    repo_root = Path(__file__).resolve().parent.parent
    pkg_dir = repo_root / "macos" / "GeminiMCPApp"

    package_swift = (pkg_dir / "Package.swift").read_text(encoding="utf-8")
    assert ".macOS(.v13)" in package_swift
    assert '.library(' in package_swift and '"GeminiMCPCore"' in package_swift
    assert '.executableTarget(' in package_swift and 'dependencies: ["GeminiMCPCore"]' in package_swift
    assert '.testTarget(' in package_swift

    core_dir = pkg_dir / "Sources" / "GeminiMCPCore"
    for fname in ("Localization.swift", "TccPermissions.swift", "HubAdminClient.swift", "DaemonLauncher.swift"):
        assert (core_dir / fname).is_file(), f"Missing Swift core module: {fname}"
    app_dir = pkg_dir / "Sources" / "GeminiMCPApp"
    for fname in ("GeminiMCPApp.swift", "MenuBarView.swift"):
        assert (app_dir / fname).is_file(), f"Missing Swift app file: {fname}"
    assert (pkg_dir / "Tests" / "GeminiMCPAppTests" / "GeminiMCPCoreTests.swift").is_file()

    admin_src = (core_dir / "HubAdminClient.swift").read_text(encoding="utf-8")
    assert "/_hub/admin/tunnel-extension/stop" in admin_src
    assert "/_hub/admin/emergency-stop" in admin_src
    assert "keep_config=1" in admin_src

    launcher_src = (core_dir / "DaemonLauncher.swift").read_text(encoding="utf-8")
    assert "stopTunnelSyncOnShutdown" in launcher_src
    assert "NSWorkspace.willPowerOffNotification" in launcher_src
    assert "~/.local/bin" in launcher_src
    assert "/opt/homebrew/bin" in launcher_src
    assert "/Applications/Tailscale.app/Contents/MacOS/Tailscale" in launcher_src

    build_sh_bytes = (repo_root / "macos" / "build_app.sh").read_bytes()
    assert b"\r\n" not in build_sh_bytes, "macos/build_app.sh must use LF line endings"
    build_sh = build_sh_bytes.decode("utf-8")
    assert "com.sakura.opencomputeruse" in build_sh
    assert "LSUIElement" in build_sh
    assert "codesign --force --deep --sign -" in build_sh
    # The actual signature verification moved to the shared universal-archive gate.
    verify_sh_bytes = (repo_root / "macos" / "verify_universal.sh").read_bytes()
    assert b"\r\n" not in verify_sh_bytes
    verify_sh = verify_sh_bytes.decode("utf-8")
    assert 'codesign --verify --deep --strict --all-architectures "$2"' in verify_sh
    assert 'lipo "$binary" -verify_arch arm64 x86_64' in verify_sh
    assert '"arm64 x86_64"|"x86_64 arm64"' in verify_sh
    signed_app_gate = 'bash "$SCRIPT_DIR/verify_universal.sh" --app "$APP_BUNDLE"'
    archive_gate = 'bash "$SCRIPT_DIR/verify_universal.sh" --archive "$STAGED_ZIP" "$VERSION"'
    assert build_sh.index('codesign --force --deep --sign -') < build_sh.index(signed_app_gate)
    assert build_sh.index(signed_app_gate) < build_sh.index(archive_gate) < build_sh.index('mv -f "$STAGED_ZIP" "$ZIP_PATH"')
    assert "ditto -c -k --keepParent" in build_sh
    assert 'xattr -cr "/Applications/Open Computer Use.app"' in build_sh

    macos_ci = yaml.safe_load((repo_root / ".github" / "workflows" / "macos-ci.yml").read_text(encoding="utf-8"))
    ci_runs = " ".join(str(step.get("run", "")) for step in macos_ci["jobs"]["macos-verify"]["steps"])
    assert "swift test --package-path macos/GeminiMCPApp" in ci_runs
    assert "bash macos/build_app.sh" in ci_runs
    assert "bash macos/verify_universal.sh --archive" in ci_runs

    release_wf = yaml.safe_load((repo_root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
    assert "build-macos" in release_wf["jobs"]
    assert release_wf["jobs"]["build-macos"]["runs-on"] == macos_ci["jobs"]["macos-verify"]["runs-on"] == "macos-15-intel"
    assert "build-macos" in release_wf["jobs"]["publish-github-release"]["needs"]
