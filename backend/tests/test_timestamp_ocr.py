from datetime import datetime
from io import BytesIO
import unittest
from unittest.mock import patch

from PIL import Image

from app.timestamp_ocr import _candidates, read_timestamp_fallback


def text_result(text, confidence=0.99, x=10, y=10):
    return ([[x, y], [x + 180, y], [x + 180, y + 24], [x, y + 24]], text, confidence)


class TimestampOcrTest(unittest.TestCase):
    def setUp(self):
        buffer = BytesIO()
        Image.new("RGB", (640, 360), "black").save(buffer, "JPEG")
        self.image = buffer.getvalue()
        self.captured = datetime.fromisoformat("2026-12-03T12:00:00+08:00")

    def test_top_or_bottom_and_left_or_right_candidates_ignore_clock_drift(self):
        for edge in ("top", "bottom"):
            for x in (10, 800):
                with self.subTest(edge=edge, x=x):
                    text = [text_result("2026/12/01 10:30:00", x=x)]
                    calls = [text, text, [], []] if edge == "top" else [[], [], text, text]
                    with patch("app.timestamp_ocr._read_text", side_effect=calls) as reader:
                        result = read_timestamp_fallback(self.image, self.captured)
                    self.assertEqual(reader.call_count, 4)
                    self.assertEqual(result.state, "readable")
                    self.assertEqual(result.reading, "2026-12-01 10:30:00")
                    self.assertEqual(result.difference_seconds, -178200)

    def test_split_date_and_time_are_joined_only_on_same_line(self):
        for x, y, expected in ((220, 12, {"2026-12-03 12:00:00"}), (220, 60, set()), (450, 12, set())):
            with self.subTest(x=x, y=y), patch("app.timestamp_ocr._read_text", return_value=[
                text_result("2026-12-03"), text_result("12:00:00", x=x, y=y),
            ]):
                observed, confident = _candidates(Image.new("RGB", (640, 90)))
            self.assertEqual(observed, expected)
            self.assertEqual(confident, expected)

    def test_incomplete_invalid_ambiguous_date_order_and_low_confidence_are_not_readable(self):
        for text, score in [
            ("2026-12-03 12:00", 0.99), ("2026-02-30 12:00:00", 0.99),
            ("03/12/2026 12:00:00", 0.99), ("2026-12-03 12:00:00", 0.979),
        ]:
            with self.subTest(text=text, score=score), patch(
                "app.timestamp_ocr._read_text", return_value=[text_result(text, score)],
            ):
                result = read_timestamp_fallback(self.image, self.captured)
            self.assertEqual(result.state, "unreadable")
            self.assertIsNone(result.reading)

    def test_conflicting_passes_or_overlays_are_ambiguous(self):
        first = [text_result("2026-12-03 12:00:00")]
        second = [text_result("2026-12-03 12:00:01")]
        for calls in ([first, second, [], []], [first, first, second, second]):
            with patch("app.timestamp_ocr._read_text", side_effect=calls):
                result = read_timestamp_fallback(self.image, self.captured)
            self.assertEqual(result.state, "ambiguous")
            self.assertIsNone(result.reading)

    def test_single_pass_candidate_is_not_accepted(self):
        with patch("app.timestamp_ocr._read_text", side_effect=[
            [text_result("2026-12-03 12:00:00")], [], [], [],
        ]):
            self.assertEqual(read_timestamp_fallback(self.image, None).state, "unreadable")

    def test_engine_failure_is_logged_and_reported_without_hiding_ai_failure(self):
        with patch("app.timestamp_ocr._read_text", side_effect=RuntimeError("test")), self.assertLogs(
            "app.timestamp_ocr", level="ERROR",
        ):
            result = read_timestamp_fallback(self.image, self.captured)
        self.assertEqual(result.state, "unavailable")
