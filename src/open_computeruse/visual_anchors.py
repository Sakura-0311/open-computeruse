"""Client-side visual icon anchor storage and OpenCV multi-scale template matching."""

from __future__ import annotations

import io
import json
import logging
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_UNSET = object()
cv2: Any = _UNSET
np: Any = _UNSET


def _load_pillow():
    try:
        from PIL import Image, ImageStat
    except ImportError as exc:
        raise VisualAnchorError(
            "缺少图像处理依赖 Pillow，无法裁剪或读取视觉锚点截图。请安装 pillow 后重试（pip install pillow）。",
            code="PILLOW_UNAVAILABLE",
        ) from exc
    return Image, ImageStat


def _load_opencv():
    global cv2, np
    if cv2 is _UNSET or np is _UNSET:
        try:
            import cv2 as _cv2  # type: ignore[import-not-found]
            import numpy as _np  # type: ignore[import-not-found]
        except Exception:  # pragma: no cover - optional runtime fallback
            cv2 = None
            np = None
        else:
            if cv2 is _UNSET:
                cv2 = _cv2
            if np is _UNSET:
                np = _np
    return cv2, np

logger = logging.getLogger(__name__)

ICON_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
MIN_ICON_SIZE = 16
MAX_ICON_SIZE = 128
DEFAULT_ICON_SIZE = 40
DEFAULT_SCALES: tuple[float, ...] = (0.8, 0.9, 1.0, 1.1, 1.25)
LOW_TEXTURE_STD_THRESHOLD = 5.0


from .remote_commit import remote_commit_guard


class VisualAnchorError(RuntimeError):
    """Structured error raised by visual anchor operations."""

    def __init__(self, message: str, *, code: str = "visual_anchor_error") -> None:
        super().__init__(message)
        self.code = code


@dataclass(slots=True)
class _Candidate:
    x1: int
    y1: int
    x2: int
    y2: int
    score: float
    scale: float


def opencv_available() -> bool:
    """Return True when OpenCV and NumPy are importable."""
    cv2_mod, np_mod = _load_opencv()
    return cv2_mod is not None and np_mod is not None


def validate_icon_id(icon_id: str) -> str:
    """Validate an icon anchor identifier against path-safe naming rules."""
    if not isinstance(icon_id, str) or not ICON_ID_RE.fullmatch(icon_id):
        raise VisualAnchorError(
            "icon_id must match ^[a-zA-Z0-9_-]{1,64}$.",
            code="INVALID_ICON_ID",
        )
    return icon_id


def crop_icon_slice(
    image_bytes: bytes,
    capture_x: int,
    capture_y: int,
    *,
    size: int = DEFAULT_ICON_SIZE,
    min_std: float = LOW_TEXTURE_STD_THRESHOLD,
    skip_low_texture: bool = False,
) -> dict[str, Any] | None:
    """Crop an edge-clamped icon slice around (capture_x, capture_y) in capture pixel space.

    Records (offset_x, offset_y) when edge clamping shifts the slice center away from the
    original click point so scaled template matching can still click the exact target.
    Returns None when skip_low_texture=True and grayscale stddev < min_std.
    """
    if not (MIN_ICON_SIZE <= size <= MAX_ICON_SIZE):
        raise VisualAnchorError(
            f"Icon slice size must be between {MIN_ICON_SIZE} and {MAX_ICON_SIZE} pixels.",
            code="INVALID_ICON_SLICE",
        )
    Image, ImageStat = _load_pillow()
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            img_w, img_h = img.size
            if img_w < MIN_ICON_SIZE or img_h < MIN_ICON_SIZE:
                if skip_low_texture:
                    return None
                raise VisualAnchorError(
                    "Window capture is smaller than minimum icon slice dimensions.",
                    code="INVALID_ICON_SLICE",
                )
            eff_w = min(size, img_w)
            eff_h = min(size, img_h)
            half_w = eff_w // 2
            half_h = eff_h // 2

            cx = max(0, min(img_w - 1, int(capture_x)))
            cy = max(0, min(img_h - 1, int(capture_y)))

            left = max(0, min(img_w - eff_w, cx - half_w))
            top = max(0, min(img_h - eff_h, cy - half_h))
            right = left + eff_w
            bottom = top + eff_h

            patch = img.crop((left, top, right, bottom)).convert("RGBA")
    except VisualAnchorError:
        raise
    except Exception as exc:
        if skip_low_texture:
            return None
        raise VisualAnchorError(f"Failed to crop icon slice: {exc}", code="INVALID_ICON_SLICE") from exc

    gray_std = float(ImageStat.Stat(patch.convert("L")).stddev[0])
    if skip_low_texture and gray_std < min_std:
        return None

    center_x = left + eff_w / 2.0
    center_y = top + eff_h / 2.0
    offset_x = round(float(cx) - center_x, 2)
    offset_y = round(float(cy) - center_y, 2)

    buf = io.BytesIO()
    patch.save(buf, format="PNG")
    return {
        "png_bytes": buf.getvalue(),
        "width": eff_w,
        "height": eff_h,
        "offset_x": offset_x,
        "offset_y": offset_y,
        "gray_std": round(gray_std, 2),
        "crop_rect": [left, top, right, bottom],
    }


def _iou(a: _Candidate, b: _Candidate) -> float:
    ix1 = max(a.x1, b.x1)
    iy1 = max(a.y1, b.y1)
    ix2 = min(a.x2, b.x2)
    iy2 = min(a.y2, b.y2)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = float((ix2 - ix1) * (iy2 - iy1))
    area_a = float((a.x2 - a.x1) * (a.y2 - a.y1))
    area_b = float((b.x2 - b.x1) * (b.y2 - b.y1))
    denom = area_a + area_b - inter
    return inter / denom if denom > 0 else 0.0


def _nms(candidates: list[_Candidate], iou_threshold: float) -> list[_Candidate]:
    ordered = sorted(candidates, key=lambda c: c.score, reverse=True)
    kept: list[_Candidate] = []
    for cand in ordered:
        if all(_iou(cand, prev) <= iou_threshold for prev in kept):
            kept.append(cand)
    return kept


def match_icon(
    screenshot_bytes: bytes,
    template_bytes: bytes,
    *,
    threshold: float = 0.85,
    scales: tuple[float, ...] = DEFAULT_SCALES,
    offset_x: float = 0.0,
    offset_y: float = 0.0,
    iou_threshold: float = 0.35,
) -> dict[str, Any]:
    """Run multi-scale normalized cross-correlation template matching with NMS."""
    cv2_mod, np_mod = _load_opencv()
    if cv2_mod is None or np_mod is None:
        raise VisualAnchorError(
            "当前环境未安装 OpenCV/NumPy（cv2/numpy），无法执行视觉锚点匹配。请安装 opencv-python-headless numpy 后重试。",
            code="VISUAL_ANCHOR_UNAVAILABLE",
        )
    if not (0.6 <= float(threshold) <= 0.99):
        raise VisualAnchorError("threshold must be between 0.6 and 0.99.", code="INVALID_THRESHOLD")

    screen_arr = np_mod.frombuffer(screenshot_bytes, dtype=np_mod.uint8)
    tmpl_arr = np_mod.frombuffer(template_bytes, dtype=np_mod.uint8)
    screen_img = cv2_mod.imdecode(screen_arr, cv2_mod.IMREAD_GRAYSCALE)
    tmpl_img = cv2_mod.imdecode(tmpl_arr, cv2_mod.IMREAD_GRAYSCALE)
    if screen_img is None or tmpl_img is None:
        raise VisualAnchorError("Failed to decode screenshot or icon template.", code="INVALID_ICON_SLICE")

    sh, sw = screen_img.shape[:2]
    th, tw = tmpl_img.shape[:2]
    if th <= 0 or tw <= 0 or sh <= 0 or sw <= 0:
        raise VisualAnchorError("Empty screenshot or icon template.", code="INVALID_ICON_SLICE")
    if float(np_mod.std(tmpl_img)) < 1e-3:
        raise VisualAnchorError(
            "Icon template has zero texture variance and cannot be matched reliably.",
            code="INVALID_ICON_SLICE",
        )

    best_score = -1.0
    candidates: list[_Candidate] = []

    for scale in scales:
        rw = int(round(tw * scale))
        rh = int(round(th * scale))
        if rw < 8 or rh < 8 or rw > sw or rh > sh:
            continue
        interp = cv2_mod.INTER_AREA if scale < 1.0 else cv2_mod.INTER_LINEAR
        resized = tmpl_img if (rw == tw and rh == th) else cv2_mod.resize(tmpl_img, (rw, rh), interpolation=interp)
        res = cv2_mod.matchTemplate(screen_img, resized, cv2_mod.TM_CCOEFF_NORMED)
        res = np_mod.nan_to_num(res, nan=0.0, posinf=0.0, neginf=0.0)
        _, max_val, _, _ = cv2_mod.minMaxLoc(res)
        if float(max_val) > best_score:
            best_score = float(max_val)

        ys, xs = np_mod.where(res >= float(threshold))
        if len(xs) == 0:
            continue
        scores = res[ys, xs]
        if len(scores) > 200:
            top_idx = np_mod.argpartition(scores, -200)[-200:]
            xs = xs[top_idx]
            ys = ys[top_idx]
            scores = scores[top_idx]
        for x, y, sc in zip(xs.tolist(), ys.tolist(), scores.tolist()):
            candidates.append(_Candidate(x1=x, y1=y, x2=x + rw, y2=y + rh, score=float(sc), scale=float(scale)))

    kept = _nms(candidates, iou_threshold)
    if not kept:
        raise VisualAnchorError(
            json.dumps(
                {
                    "code": "ICON_NOT_FOUND",
                    "message": "No icon anchor match met the threshold.",
                    "best_score": round(best_score, 4),
                    "threshold": float(threshold),
                },
                ensure_ascii=False,
            ),
            code="ICON_NOT_FOUND",
        )

    matches: list[dict[str, Any]] = []
    for cand in kept:
        cx = (cand.x1 + cand.x2) / 2.0 + float(offset_x) * cand.scale
        cy = (cand.y1 + cand.y2) / 2.0 + float(offset_y) * cand.scale
        cx = max(0.0, min(float(sw - 1), cx))
        cy = max(0.0, min(float(sh - 1), cy))
        matches.append(
            {
                "x": cx,
                "y": cy,
                "rect": [cand.x1, cand.y1, cand.x2, cand.y2],
                "score": round(cand.score, 4),
                "scale": round(cand.scale, 3),
            }
        )

    matches.sort(key=lambda m: (-round(m["score"], 1), int(round(m["y"] / 12.0)), float(m["x"])))
    return {
        "best_score": round(best_score, 4),
        "matches": matches,
        "capture_size": [sw, sh],
    }


class VisualAnchorStore:
    """Thread-safe persistent store for visual icon anchors under LocalState.folder/icons."""

    def __init__(self, state_folder: Path) -> None:
        self.root = Path(state_folder) / "icons"
        self._lock = threading.Lock()

    def _paths(self, icon_id: str) -> tuple[Path, Path]:
        safe_id = validate_icon_id(icon_id)
        root_resolved = self.root.resolve()
        png_path = (root_resolved / f"{safe_id}.png").resolve()
        meta_path = (root_resolved / f"{safe_id}.json").resolve()
        if png_path.parent != root_resolved or meta_path.parent != root_resolved:
            raise VisualAnchorError("Invalid icon_id path.", code="INVALID_ICON_ID")
        return png_path, meta_path

    def _atomic_write_bytes(self, target: Path, data: bytes) -> None:
        tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)

    def save(
        self,
        icon_id: str,
        png_bytes: bytes,
        *,
        metadata: dict[str, Any] | None = None,
        raise_on_io_error: bool = False,
    ) -> dict[str, Any] | None:
        """Persist an icon PNG slice and its JSON metadata atomically."""
        png_path, meta_path = self._paths(icon_id)
        meta = dict(metadata or {})
        meta["icon_id"] = icon_id
        meta_bytes = (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        try:
            with self._lock, remote_commit_guard():
                self.root.mkdir(parents=True, exist_ok=True)
                self._atomic_write_bytes(png_path, png_bytes)
                self._atomic_write_bytes(meta_path, meta_bytes)
        except OSError as exc:
            logger.warning("Failed to persist visual icon anchor %s: %s", icon_id, exc)
            if raise_on_io_error:
                raise VisualAnchorError(f"Failed to save icon anchor {icon_id}: {exc}", code="ICON_SAVE_FAILED") from exc
            return None
        return {
            "icon_id": icon_id,
            "path": str(png_path),
            "width": meta.get("width"),
            "height": meta.get("height"),
            "offset_x": meta.get("offset_x", 0.0),
            "offset_y": meta.get("offset_y", 0.0),
        }

    def load(self, icon_id: str) -> tuple[bytes, dict[str, Any]]:
        """Load an icon PNG slice and its metadata."""
        png_path, meta_path = self._paths(icon_id)
        if not png_path.is_file():
            raise VisualAnchorError(
                json.dumps({"code": "ICON_NOT_FOUND", "message": f"Icon anchor {icon_id!r} not found."}, ensure_ascii=False),
                code="ICON_NOT_FOUND",
            )
        png_bytes = png_path.read_bytes()
        meta: dict[str, Any] = {"icon_id": icon_id, "offset_x": 0.0, "offset_y": 0.0}
        if meta_path.is_file():
            try:
                loaded = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    meta.update(loaded)
            except (OSError, json.JSONDecodeError):
                pass
        return png_bytes, meta

    def exists(self, icon_id: str) -> bool:
        """Return True when the icon PNG exists."""
        try:
            png_path, _ = self._paths(icon_id)
        except VisualAnchorError:
            return False
        return png_path.is_file()

    def delete(self, icon_id: str) -> bool:
        """Delete an icon PNG and metadata if present."""
        png_path, meta_path = self._paths(icon_id)
        removed = False
        with self._lock:
            for p in (png_path, meta_path):
                try:
                    if p.exists():
                        p.unlink()
                        removed = True
                except OSError as exc:
                    logger.warning("Failed to delete %s: %s", p, exc)
        return removed
