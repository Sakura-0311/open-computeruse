"""Encode a captured PNG for transport without changing the stored observation."""

from contextlib import nullcontext
from io import BytesIO
import os
from typing import Any, Literal

from .phase_timing import capture_phase


def _load_pil_image():
    try:
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError(
            "缺少图像处理依赖 Pillow，无法编码截图。请安装 pillow 后重试（pip install pillow）。"
        ) from exc
    return Image


ScreenshotFormat = Literal["png", "webp", "jpeg"]
DEFAULT_IMAGE_QUALITY = 80
DEFAULT_IMAGE_MAX_EDGE = 1280

# Experimental, local-only opt-in. Do not change the auto codec selection.
_LARGE_FRAME_PIXELS = 4_000_000
_LARGE_FRAME_ENV = "OCU_LARGE_FRAME_THUMBNAIL"


def encode_capture(
    data: bytes, image_format: ScreenshotFormat, quality: int, max_edge: int | None,
) -> tuple[bytes, tuple[int, int]]:
    Image = _load_pil_image()
    with Image.open(BytesIO(data), formats=["PNG"]) as image:
        resize = max_edge is not None and max(image.size) > max_edge
        if image_format == "png" and not resize:
            return data, image.size
        if resize:
            with capture_phase("transport_resize"):
                image.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
        return _encode_image(image, image_format, quality), image.size


def encode_capture_auto(
    data: bytes, quality: int, max_edge: int | None,
) -> tuple[bytes, tuple[int, int], ScreenshotFormat]:
    """Choose a smaller PNG or WebP without exceeding the requested dimensions."""
    Image = _load_pil_image()
    with Image.open(BytesIO(data), formats=["PNG"]) as source:
        if max_edge is None or max(source.size) <= max_edge:
            webp = _encode_image(source, "webp", quality)
            if len(webp) < len(data):
                return webp, source.size, "webp"
            return data, source.size, "png"

        inplace = (
            os.environ.get(_LARGE_FRAME_ENV) == "1"
            and source.width * source.height >= _LARGE_FRAME_PIXELS
            and not getattr(source, "is_animated", False)
        )
        if inplace:
            # Match copy()'s decode-before-resize timing boundary, but avoid
            # keeping a second full raster. thumbnail() retains Pillow defaults.
            source.load()
        with (nullcontext(source) if inplace else source.copy()) as image:
            orig_mode = source.mode
            orig_transparency = "transparency" in source.info
            with capture_phase("transport_resize"):
                image.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
            size = image.size
            webp = _encode_image(image, "webp", quality)
            png = _encode_image(image, "png", quality)

        # Antialiasing can make a dense, low-color screenshot less compressible
        # than its capture. Test one indexed PNG candidate that keeps the colors
        # of the nearest-sampled pixels without quantizing arbitrary color images.
        if min(len(webp), len(png)) > len(data) and orig_mode in {"RGB", "L"} and not orig_transparency:
            if inplace:
                # The original pixel grid is needed for nearest sampling. Reopen
                # the unchanged bytes only on this uncommon fallback path.
                source.close()
            with (Image.open(BytesIO(data), formats=["PNG"]) if inplace else nullcontext(source)) as orig:
                with orig.resize(size, Image.Resampling.NEAREST) as sampled:
                    if sampled.getcolors(maxcolors=256) is not None:
                        with sampled.convert("P", palette=Image.Palette.ADAPTIVE, dither=Image.Dither.NONE) as indexed:
                            compact = _encode_image(indexed, "png", quality)
                        if len(compact) < len(png):
                            png = compact
        if len(webp) < len(png):
            return webp, size, "webp"
        return png, size, "png"


def _encode_image(image: Any, image_format: ScreenshotFormat, quality: int) -> bytes:
    Image = _load_pil_image()
    with capture_phase("transport_" + image_format + "_encode"), BytesIO() as output:
        if image_format == "webp":
            image.save(output, "WEBP", quality=quality, method=2)
        elif image_format == "jpeg":
            # Keep full chroma resolution for colored text and remove any
            # hidden color data beneath transparent pixels.
            if image.mode in {"RGB", "L"} and "transparency" not in image.info:
                image.save(output, "JPEG", quality=quality, subsampling=0)
            else:
                with image.convert("RGBA") as rgba, Image.new("RGB", image.size, "white") as rgb:
                    rgb.paste(rgba, mask=rgba.getchannel("A"))
                    rgb.save(output, "JPEG", quality=quality, subsampling=0)
        else:
            image.save(output, "PNG", compress_level=3)
        return output.getvalue()
