"""Local timestamp candidates for saved snapshots whose AI review failed."""
from datetime import datetime
import logging
import re
from threading import Lock
from typing import TYPE_CHECKING, Literal

from PIL import Image, ImageOps
from pydantic import BaseModel

from app.inspection import _decode_screenshot
from app.vision_analysis import HONG_KONG

logger = logging.getLogger(__name__)
if TYPE_CHECKING:
    from rapidocr_onnxruntime import RapidOCR

_lock = Lock()
_engine: "RapidOCR | None" = None
_timestamp = re.compile(
    r"(?<!\d)(\d{4})[-/](\d{2})[-/](\d{2})\s+"
    r"(\d{2}):(\d{2}):(\d{2})(?!\d)"
)


class TimestampOcrFallback(BaseModel):
    state: Literal["readable", "unreadable", "ambiguous", "unavailable"]
    reading: str | None = None
    difference_seconds: int | None = None


def _read_text(image: Image.Image) -> list[tuple[list[list[float]], str, float]]:
    from cv2 import error as OpenCVError
    from rapidocr_onnxruntime import RapidOCR
    from rapidocr_onnxruntime.ch_ppocr_det.utils import ResizeImgError as DetectionResizeError
    from rapidocr_onnxruntime.utils.infer_engine import ONNXRuntimeError
    from rapidocr_onnxruntime.utils.load_image import LoadImageError
    from rapidocr_onnxruntime.utils.process_img import ResizeImgError
    from onnxruntime.capi.onnxruntime_pybind11_state import (
        Fail, InvalidArgument, InvalidGraph, NoSuchFile, NotImplemented, RuntimeException,
    )

    global _engine
    with _lock:
        try:
            if _engine is None:
                _engine = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)
            result, _ = _engine(image)
        except (OpenCVError, DetectionResizeError, ResizeImgError, ONNXRuntimeError, LoadImageError,
                Fail, InvalidArgument, InvalidGraph, NoSuchFile, NotImplemented, RuntimeException) as error:
            raise RuntimeError(f"OCR engine failed ({type(error).__name__}).") from error
    return result or []


def _candidates(image: Image.Image) -> tuple[set[str], set[str]]:
    lines: list[list[tuple[list[list[float]], str, float]]] = []
    for box, text, confidence in sorted(_read_text(image), key=lambda item: min(p[1] for p in item[0])):
        top, bottom = min(p[1] for p in box), max(p[1] for p in box)
        for line in lines:
            first = line[0][0]
            line_top, line_bottom = min(p[1] for p in first), max(p[1] for p in first)
            if min(bottom, line_bottom) - max(top, line_top) >= min(
                bottom - top, line_bottom - line_top,
            ) * 0.5:
                line.append((box, text, confidence))
                break
        else:
            lines.append([(box, text, confidence)])
    observed, confident = set(), set()
    for line in lines:
        line.sort(key=lambda item: min(p[0] for p in item[0]))
        groups: list[list[tuple[list[list[float]], str, float]]] = []
        for item in line:
            box = item[0]
            if groups:
                previous = groups[-1][-1][0]
                gap = min(p[0] for p in box) - max(p[0] for p in previous)
                height = max(p[1] for p in box) - min(p[1] for p in box)
                if gap <= height * 2:
                    groups[-1].append(item)
                    continue
            groups.append([item])
        for group in groups:
            text = " ".join(item[1] for item in group)
            for match in _timestamp.finditer(text):
                try:
                    reading = datetime(*(int(part) for part in match.groups())).strftime("%Y-%m-%d %H:%M:%S")
                except ValueError:
                    continue
                observed.add(reading)
                if all(item[2] >= 0.98 for item in group):
                    confident.add(reading)
    return observed, confident


def read_timestamp_fallback(content: bytes, captured_at: datetime | None) -> TimestampOcrFallback:
    image = _decode_screenshot(content)
    if captured_at is not None and captured_at.utcoffset() is None:
        logger.error("Timestamp OCR fallback capture time has no timezone.")
        return TimestampOcrFallback(state="unavailable")
    height = max(1, (image.height + 3) // 4)
    observed: set[str] = set()
    agreed: set[str] = set()
    try:
        for top in (0, image.height - height):
            crop = image.crop((0, top, image.width, top + height))
            width = min(image.width * 2, 2560)
            enlarged = crop.resize(
                (width, max(1, round(height * width / image.width))), Image.Resampling.LANCZOS,
            )
            first, first_confident = _candidates(enlarged)
            second, second_confident = _candidates(ImageOps.grayscale(enlarged).convert("RGB"))
            observed.update(first | second)
            agreed.update(first_confident & second_confident)
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        logger.error("Timestamp OCR fallback failed (%s).", type(error).__name__)
        return TimestampOcrFallback(state="unavailable")
    if len(observed) > 1:
        return TimestampOcrFallback(state="ambiguous")
    if len(agreed) != 1 or observed != agreed:
        return TimestampOcrFallback(state="unreadable")
    reading = next(iter(agreed))
    camera_time = datetime.strptime(reading, "%Y-%m-%d %H:%M:%S").replace(tzinfo=HONG_KONG)
    return TimestampOcrFallback(
        state="readable", reading=reading,
        difference_seconds=round((camera_time - captured_at).total_seconds()) if captured_at is not None else None,
    )
