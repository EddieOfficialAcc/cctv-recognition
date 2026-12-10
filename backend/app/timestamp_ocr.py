from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from importlib.resources import files
import re
from threading import Lock
import unicodedata

import numpy as np
from PIL import Image
from pydantic_settings import BaseSettings, SettingsConfigDict


class TimestampOCRSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TIMESTAMP_OCR_", extra="ignore")

    enabled: bool = False


@dataclass(frozen=True)
class TimestampOCRReading:
    reading: str
    confidence: float
    bbox: tuple[int, int, int, int]


_DIGITS = dict(zip("零〇一二三四五六七八九", "00123456789"))
_NUMBER = r"(?:[0-9]{1,3}|[零〇一二三四五六七八九十]{1,3})"
_YEAR = r"[0-9零〇一二三四五六七八九]{4}"
_MONTHS = {
    name: number for number, names in enumerate(
        (("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"),
         ("may",), ("jun", "june"), ("jul", "july"), ("aug", "august"),
         ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"),
         ("dec", "december")), 1,
    ) for name in names
}
_DATE = re.compile(
    rf"(?<![0-9])(?P<year>{_YEAR})\s*(?:年|[-/.])\s*(?P<month>{_NUMBER})"
    rf"\s*(?:月|[-/.])\s*(?P<day>{_NUMBER})\s*(?:日|号|號)?(?![0-9])"
)
_REVERSED_DATE = re.compile(
    r"(?<![0-9])(?P<first>[0-9]{1,2})[-/.](?P<second>[0-9]{1,2})[-/.](?P<year>[0-9]{4})(?![0-9])"
)
_ENGLISH_DATE = re.compile(
    r"(?<![a-z])(?:(?P<month1>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|"
    r"jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|"
    r"dec(?:ember)?)\.?\s+(?P<day1>\d{1,2}),?\s+(?P<year1>\d{4})|"
    r"(?P<day2>\d{1,2})\s+(?P<month2>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|"
    r"apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|"
    r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?,?\s+(?P<year2>\d{4}))(?!\d)",
    re.IGNORECASE,
)
_TIME = re.compile(
    rf"(?<![0-9])(?P<prefix>上午|下午|早上|晚上|am|pm)?\s*(?P<hour>{_NUMBER})"
    rf"\s*(?:[:：]|时|時|点|點)\s*(?P<minute>{_NUMBER})"
    rf"\s*(?:[:：]|分)\s*(?P<second>{_NUMBER})\s*(?:秒)?\s*(?P<suffix>am|pm)?(?![0-9])",
    re.IGNORECASE,
)
_lock = Lock()


def _number(value: str) -> int:
    if "十" not in value:
        return int("".join(_DIGITS.get(char, char) for char in value))
    parts = value.split("十")
    if len(parts) != 2 or any(len(part) > 1 for part in parts):
        raise ValueError("Invalid Chinese numeral.")
    tens = int(_DIGITS.get(parts[0], parts[0])) if parts[0] else 1
    units = int(_DIGITS.get(parts[1], parts[1])) if parts[1] else 0
    return tens * 10 + units


def parse_timestamp(text: str) -> str | None:
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"(?<![0-9])([0-9]{4}[-/.][0-9]{2}[-/.][0-9]{2})(?=[0-9]{2}:[0-9]{2}:[0-9]{2})",
                  r"\1 ", text)
    date_matches = list(_DATE.finditer(text))
    english_dates = list(_ENGLISH_DATE.finditer(text))
    reversed_dates = list(_REVERSED_DATE.finditer(text))
    times = list(_TIME.finditer(text))
    if len(date_matches) + len(english_dates) + len(reversed_dates) != 1 or len(times) != 1:
        return None
    try:
        if date_matches:
            date = date_matches[0]
            year, month, day = (_number(date.group(key)) for key in ("year", "month", "day"))
        elif english_dates:
            date = english_dates[0]
            year = int(date.group("year1") or date.group("year2"))
            month = _MONTHS[(date.group("month1") or date.group("month2")).lower()]
            day = int(date.group("day1") or date.group("day2"))
        else:
            date = reversed_dates[0]
            year, first, second = (int(date.group(key)) for key in ("year", "first", "second"))
            if first > 12 and second <= 12:
                day, month = first, second
            elif second > 12 and first <= 12:
                month, day = first, second
            else:
                return None
        time = times[0]
        hour, minute, second = (_number(time.group(key)) for key in ("hour", "minute", "second"))
        marker = (time.group("prefix") or time.group("suffix") or "").lower()
        if time.group("prefix") and time.group("suffix"):
            return None
        if marker:
            if not 1 <= hour <= 12:
                return None
            hour = hour % 12 + (12 if marker in {"下午", "晚上", "pm"} else 0)
        return datetime(year, month, day, hour, minute, second).isoformat(sep=" ")
    except (ValueError, KeyError):
        return None


@lru_cache(maxsize=1)
def _engine():
    from rapidocr import RapidOCR

    models = files("rapidocr").joinpath("models")
    paths = {
        "Det.model_path": models.joinpath("PP-OCRv6_det_small.onnx"),
        "Rec.model_path": models.joinpath("PP-OCRv6_rec_small.onnx"),
    }
    if not all(path.is_file() for path in paths.values()):
        raise RuntimeError("Bundled timestamp OCR models are missing.")
    return RapidOCR(params={
        **{key: str(path) for key, path in paths.items()},
        "Global.use_cls": False,
        "Global.log_level": "warning",
        "Det.limit_type": "max",
        "Det.limit_side_len": 1600,
        "EngineConfig.onnxruntime.intra_op_num_threads": 2,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    })


def recognize_timestamp(image: Image.Image) -> TimestampOCRReading | None:
    height = max(1, (image.height + 3) // 4)
    candidates: list[TimestampOCRReading] = []
    with _lock:
        engine = _engine()
        for top in (0, image.height - height):
            crop = image.crop((0, top, image.width, top + height))
            scale = min(2.0, 1600 / crop.width)
            crop = crop.resize((max(1, round(crop.width * scale)),
                                max(1, round(crop.height * scale))), Image.Resampling.LANCZOS)
            result = engine(np.asarray(crop.convert("RGB"))[:, :, ::-1])
            if result.boxes is None or result.txts is None or result.scores is None:
                continue
            segments = [
                (text, float(score), float(min(box[:, 0])), float(min(box[:, 1])),
                 float(max(box[:, 0])), float(max(box[:, 1])))
                for box, text, score in zip(result.boxes, result.txts, result.scores, strict=True)
            ]
            for index in range(len(segments)):
                text, score, left, upper, right, lower = segments[index]
                for next_index in range(index, min(index + 3, len(segments))):
                    if next_index != index:
                        next_text, next_score, x1, y1, x2, y2 = segments[next_index]
                        height_min = min(lower - upper, y2 - y1)
                        if (height_min <= 0 or x1 < left or x1 - right > height_min * 3
                                or min(lower, y2) - max(upper, y1) < height_min / 2):
                            break
                        text += " " + next_text
                        score = min(score, next_score)
                        right, upper, lower = max(right, x2), min(upper, y1), max(lower, y2)
                    reading = parse_timestamp(text)
                    if reading is not None and 0.8 <= score <= 1:
                        candidates.append(TimestampOCRReading(
                            reading=reading, confidence=round(score, 4),
                            bbox=(max(0, round(left / scale)), max(0, top + round(upper / scale)),
                                  min(image.width, round(right / scale)),
                                  min(image.height, top + round(lower / scale))),
                        ))
    if len({candidate.reading for candidate in candidates}) != 1:
        return None
    return max(candidates, key=lambda candidate: candidate.confidence, default=None)
