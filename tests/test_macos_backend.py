"""Tests for Mac Phase 2 native backend logic, security redaction, diagnostics, and macOS CI Vision OCR."""

from __future__ import annotations

from io import BytesIO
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
    doctor_ocr = run_vision_ocr_self_test()
    assert doctor_ocr["ok"], doctor_ocr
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
    draw.text((30, 35), "GEMINI MCP PHASE 2 TEST", fill=(0, 0, 0), font=en_font)
    if cjk_font is not None:
        draw.text((30, 110), "跨平台测试成功", fill=(0, 0, 0), font=cjk_font)

    buf = BytesIO()
    img.save(buf, format="PNG")
    result = recognize_text_from_image_bytes(buf.getvalue())

    assert result["engine"] == "apple_vision"
    recognized = result["text"].upper()
    assert "GEMINI" in recognized
    assert "PHASE" in recognized
    assert result["lines"]
    for item in result["lines"]:
        l, t, r, b = item["rect"]
        assert 0 <= l < r <= 720
        assert 0 <= t < b <= 220
    if cjk_font is not None:
        assert any(ch in result["text"] for ch in ("跨", "平", "台", "测", "试", "成", "功"))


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
