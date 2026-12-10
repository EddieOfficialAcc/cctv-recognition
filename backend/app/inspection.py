from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
import logging
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

from app.recognition_models import RecognitionCheck, VerificationEvidence
from app.timestamp_ocr import TimestampOCRSettings, recognize_timestamp
from app.vision_analysis import AnalysisError, analyze

logger = logging.getLogger(__name__)
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
ANALYZER_VERSION = "vision-llm-v2"


class InvalidScreenshot(ValueError):
    pass


@dataclass
class ScreenshotAnalysis:
    evidence: bytes
    width: int
    height: int
    checks: list[RecognitionCheck]
    analyzer_version: str
    verification: VerificationEvidence | None = None


def _decode_screenshot(content: bytes) -> Image.Image:
    if not content or len(content) > MAX_UPLOAD_BYTES:
        raise InvalidScreenshot("Upload a non-empty image up to 10 MB.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content)) as source:
                if source.format not in {"JPEG", "PNG", "WEBP"}:
                    raise InvalidScreenshot("Only JPEG, PNG and WebP screenshots are supported.")
                if source.width * source.height > MAX_IMAGE_PIXELS:
                    raise InvalidScreenshot("Screenshot resolution must not exceed 20 megapixels.")
                if getattr(source, "n_frames", 1) != 1:
                    raise InvalidScreenshot("Upload a single screenshot, not an animated image.")
                source.load()
                return ImageOps.exif_transpose(source).convert("RGB")
    except (
        UnidentifiedImageError, OSError, Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as error:
        raise InvalidScreenshot("The screenshot is corrupt or cannot be decoded safely.") from error


def _jpeg(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def prepare_screenshot(content: bytes) -> bytes:
    return _jpeg(_decode_screenshot(content))


def _timestamp_details(image: Image.Image) -> tuple[bytes, bytes]:
    height = max(1, (image.height + 3) // 4)
    width = min(image.width * 3, 2048)
    size = (width, max(1, round(height * width / image.width)))
    top = image.crop((0, 0, image.width, height)).resize(size, Image.Resampling.LANCZOS)
    bottom = image.crop((0, image.height - height, image.width, image.height)).resize(
        size, Image.Resampling.LANCZOS,
    )
    return _jpeg(top), _jpeg(bottom)


def analyze_screenshot(
    content: bytes, captured_at: datetime | None = None,
    *, previous_capture: bytes | None = None, daily: bool = False,
) -> ScreenshotAnalysis:
    image = _decode_screenshot(content)
    evidence = content if daily else _jpeg(image)
    ocr_enabled = TimestampOCRSettings().enabled
    ocr_reading = None
    if ocr_enabled:
        try:
            from rapidocr.inference_engine.onnxruntime.main import ONNXRuntimeError
        except ImportError as error:
            logger.error("Timestamp OCR dependencies are unavailable (%s).", type(error).__name__)
            raise AnalysisError("Timestamp OCR is unavailable; check the backend logs.") from error

        try:
            ocr_reading = recognize_timestamp(image)
        except (OSError, RuntimeError, ValueError, ONNXRuntimeError) as error:
            logger.error("Timestamp OCR failed (%s).", type(error).__name__)
            raise AnalysisError("Timestamp OCR is unavailable; check the backend logs.") from error
    result = analyze(
        evidence, [], captured_at, None, previous_capture=previous_capture, daily=daily,
        timestamp_details=_timestamp_details(image),
        timestamp_ocr_enabled=ocr_enabled, timestamp_ocr_reading=ocr_reading,
    )
    version = "vision-llm-daily-v1" if daily else ANALYZER_VERSION
    if result.verification is not None:
        version = "vision-llm-daily-dual-v1" if daily else "vision-llm-dual-v1"
    return ScreenshotAnalysis(
        evidence=evidence, width=image.width, height=image.height,
        analyzer_version=version, checks=result.checks, verification=result.verification,
    )
