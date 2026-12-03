from io import BytesIO
import json
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from app.inspection import analyze_screenshot
from app.recognition_models import RecognitionCheck, ModelReview, VerificationEvidence
from app.signal_analysis import local_signal_check
from app.vision_analysis import AnalysisError, RetryableAnalysisError, VisionAnalysisResult


def encoded(image):
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


class SignalAnalysisTest(unittest.TestCase):
    def test_solid_frames_with_small_overlay_are_flagged_without_live_feed_claim(self):
        for colour in ("black", "gray", "blue", "white"):
            with self.subTest(colour=colour):
                image = Image.new("RGB", (640, 360), colour)
                ImageDraw.Draw(image).text((10, 10), "2026-12-03 14:00:00", fill="red")
                check = local_signal_check(image)
                self.assertEqual(check.status, "flagged")
                evidence = json.loads(check.explanation)
                self.assertEqual(evidence["source"], "local-pixels-v1")
                self.assertGreaterEqual(evidence["uniform_fraction"], 0.97)
                self.assertGreaterEqual(evidence["uniform_tiles"], 60)

    def test_uniform_fraction_threshold_including_equality(self):
        for changed, expected in ((299, True), (300, True), (301, False)):
            with self.subTest(changed=changed):
                image = Image.new("RGB", (100, 100), "black")
                for index in range(changed):
                    image.putpixel((index % 10, index // 10), (255, 255, 255))
                self.assertEqual(local_signal_check(image) is not None, expected)

    def test_tiles_reject_distributed_detail_despite_high_global_uniformity(self):
        image = Image.new("RGB", (160, 160), "black")
        for index in range(5):
            ImageDraw.Draw(image).rectangle((index * 20, 0, index * 20 + 4, 9), fill="white")
        self.assertIsNone(local_signal_check(image))

    def test_textured_dark_scene_and_large_overlay_defer_to_ai(self):
        for base, detail in ((0, 30), (80, 200)):
            with self.subTest(base=base):
                image = Image.new("RGB", (320, 320), (base,) * 3)
                draw = ImageDraw.Draw(image)
                for y in range(0, 320, 20):
                    for x in range(0, 320, 20):
                        if (x + y) % 40 == 0:
                            draw.rectangle((x, y, x + 19, y + 19), fill=(detail,) * 3)
                self.assertIsNone(local_signal_check(image))
        image = Image.new("RGB", (320, 320), "black")
        ImageDraw.Draw(image).rectangle((0, 0, 319, 40), fill="white")
        self.assertIsNone(local_signal_check(image))
        self.assertIsNone(local_signal_check(Image.new("RGB", (32, 24), "black")))
        self.assertIsNone(local_signal_check(Image.new("RGB", (64, 10000), "black")))

    def ai_result(self, dual=False):
        checks = [RecognitionCheck(category=category, status="pass", explanation="AI finding")
                  for category in ("signal", "timestamp", "scene")]
        verification = VerificationEvidence(reviews=[
            ModelReview(provider=provider, model=provider, checks=checks)
            for provider in ("primary", "secondary")
        ]) if dual else None
        return VisionAnalysisResult(checks, verification)

    def test_local_runs_before_ai_and_overrides_only_signal_preserving_dual_evidence(self):
        for dual in (False, True):
            with self.subTest(dual=dual):
                image = encoded(Image.new("RGB", (640, 360), "black"))
                order = []
                original = self.ai_result(dual)
                def local(image):
                    order.append("local")
                    return local_signal_check(image)
                def ai(*args, **kwargs):
                    order.append("ai")
                    return original
                with patch("app.inspection.local_signal_check", side_effect=local), patch(
                    "app.inspection.analyze", side_effect=ai,
                ) as request:
                    result = analyze_screenshot(image, previous_capture=image, daily=True)
                self.assertEqual(order, ["local", "ai"])
                request.assert_called_once()
                self.assertEqual([check.status for check in result.checks], ["flagged", "pass", "pass"])
                self.assertIs(result.verification, original.verification)
                if dual:
                    self.assertTrue(all(review.checks[0].status == "pass" for review in result.verification.reviews))

    def test_inconclusive_local_result_preserves_ai_signal(self):
        original = self.ai_result()
        with patch("app.inspection.analyze", return_value=original):
            result = analyze_screenshot(encoded(Image.new("RGB", (32, 24), "gray")))
        self.assertEqual(result.checks, original.checks)

    def test_ai_failure_carries_independent_local_result_without_becoming_success(self):
        for error in (AnalysisError("Rejected"), RetryableAnalysisError("Timeout")):
            with self.subTest(error=type(error).__name__), patch("app.inspection.analyze", side_effect=error):
                with self.assertRaises(type(error)) as raised:
                    analyze_screenshot(encoded(Image.new("RGB", (640, 360), "black")), daily=True)
            self.assertEqual(raised.exception.local_signal.status, "flagged")
