import unittest
import os
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

from app.timestamp_ocr import TimestampOCRSettings, parse_timestamp, recognize_timestamp


class TimestampOCRTest(unittest.TestCase):
    def test_ocr_is_enabled_by_default_and_can_be_explicitly_disabled(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertTrue(TimestampOCRSettings().enabled)
        with patch.dict(os.environ, {"TIMESTAMP_OCR_ENABLED": "false"}, clear=True):
            self.assertFalse(TimestampOCRSettings().enabled)

    def test_parses_chinese_and_english_dates_without_using_capture_time(self):
        examples = {
            "2026-12-10 14:35:01": "2026-12-10 14:35:01",
            "2026-12-1014:35:01": "2026-12-10 14:35:01",
            "２０２６年１２月１０日 １４時３５分０１秒": "2026-12-10 14:35:01",
            "2026年12月10日星期四14:35:01": "2026-12-10 14:35:01",
            "二零二六年十二月十日 下午二时三十五分一秒": "2026-12-10 14:35:01",
            "Dec 10, 2026 02:35:01 PM": "2026-12-10 14:35:01",
            "10 December 2026 12:05:01 AM": "2026-12-10 00:05:01",
            "13/12/2026 14:35:01": "2026-12-13 14:35:01",
            "12/13/2026 14:35:01": "2026-12-13 14:35:01",
        }
        for text, expected in examples.items():
            with self.subTest(text=text):
                self.assertEqual(parse_timestamp(text), expected)

    def test_rejects_incomplete_ambiguous_and_invalid_dates(self):
        for text in (
            "10/12/2026 14:35:01",
            "2026-12-10 14:35",
            "2026-02-30 14:35:01",
            "2026-12-10 14:35:01 15:35:01",
            "2026-12-10 2026-12-11 14:35:01",
            "2026年12月10日 下午14时35分01秒",
        ):
            with self.subTest(text=text):
                self.assertIsNone(parse_timestamp(text))

    def test_detects_corners_and_rejects_conflicting_or_low_confidence_readings(self):
        def result(text, score):
            return SimpleNamespace(
                boxes=np.array([[[10, 10], [200, 10], [200, 30], [10, 30]]]),
                txts=(text,), scores=(score,),
            )

        empty = SimpleNamespace(boxes=None, txts=None, scores=None)
        image = Image.new("RGB", (800, 400), "black")
        chinese = result("2026年12月10日 14:35:01", 0.96)
        english = result("Dec 10, 2026 02:35:01 PM", 0.9)
        conflict = result("2026-12-10 14:35:02", 0.99)
        for output, expected in (
            ([empty, chinese], "2026-12-10 14:35:01"),
            ([chinese, english], "2026-12-10 14:35:01"),
            ([chinese, conflict], None),
            ([result("2026-12-10 14:35:01", 0.79), empty], None),
        ):
            with self.subTest(output=output), patch("app.timestamp_ocr._engine") as factory:
                factory.return_value.side_effect = output
                reading = recognize_timestamp(image)
                self.assertEqual(reading.reading if reading else None, expected)
                if reading and output[0] is empty:
                    self.assertGreaterEqual(reading.bbox[1], 300)

    def test_combines_adjacent_date_and_time_boxes(self):
        split = SimpleNamespace(
            boxes=np.array([
                [[10, 10], [130, 10], [130, 30], [10, 30]],
                [[135, 10], [240, 10], [240, 30], [135, 30]],
            ]),
            txts=("2026年12月10日", "14:35:01"), scores=(0.96, 0.92),
        )
        empty = SimpleNamespace(boxes=None, txts=None, scores=None)
        with patch("app.timestamp_ocr._engine") as factory:
            factory.return_value.side_effect = [split, empty]
            reading = recognize_timestamp(Image.new("RGB", (800, 400)))
        self.assertEqual(reading.reading, "2026-12-10 14:35:01")
        self.assertEqual(reading.confidence, 0.92)


if __name__ == "__main__":
    unittest.main()
