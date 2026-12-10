import os
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pyodbc
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import require_user
from app import recognition_repository
from app.comparison_board import router as comparison_router
from app.main import app
from app.recognition_models import RecognitionCheck, RecognitionRecord
from app.snapshot_analysis import AnalysisInput, AnalysisQueue
from app.snapshot_batches import BatchReport


from tests.sqlserver_support import SqlServerArchiveTestCase


class ComparisonFilterTest(unittest.TestCase):
    def setUp(self):
        now = datetime.now(timezone.utc)
        batch = BatchReport(id=uuid4(), started_at=now, status="completed", items=[])
        rows = []
        for shop, flagged, unassessed, baseline in (
            ("001", None, None, True),
            ("002", "signal", None, True),
            ("003", "timestamp", None, True),
            ("004", "scene", None, True),
            ("005", None, "scene", True),
            ("006", None, None, False),
            ("007", "scene", None, False),
        ):
            item_id = uuid4()
            record = RecognitionRecord(
                id=item_id, shop_code=shop, camera_name="Entrance", region="Hong Kong",
                filename="image.jpeg", uploaded_at=now, captured_at=now, width=100, height=100,
                outcome="flagged" if flagged else "needs_review", analyzer_version="vision-llm-v2",
                checks=[RecognitionCheck(
                    category=category,
                    status="flagged" if category == flagged else "not_assessed" if category == unassessed else "pass",
                    explanation="",
                ) for category in ("signal", "scene", "timestamp")],
            )
            analysis = AnalysisInput(id=item_id, shop_code=shop, region="Hong Kong", channel=1,
                                     captured_at=now, path="image.jpeg", digest="digest")
            rows.append({"status": "completed", "input": analysis.model_dump_json(),
                         "result": record.model_dump_json(),
                         "previous_captured_at": now.isoformat() if baseline else None,
                         "has_previous": int(baseline), "ticket_created": int(shop == "004")})
        queue = MagicMock()
        self.rows = rows[::-1]
        queue.connection.return_value.__enter__.return_value.execute.return_value.fetchall.return_value = self.rows
        for target, value in (
            ("app.comparison_board.RecorderSettings", SimpleNamespace(snapshot_dir=Path("."))),
            ("app.comparison_board._reports", [batch]),
            ("app.comparison_board.AnalysisQueue", queue),
        ):
            mock = patch(target, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)
        api = FastAPI()
        api.include_router(comparison_router)
        api.dependency_overrides[require_user] = lambda: "operator"
        self.client = TestClient(api)
        self.addCleanup(self.client.close)

    def get(self, view, **params):
        response = self.client.get("/api/comparison-board", params={"filter": view, **params})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_changed_only_contains_assessed_scene_changes_with_a_baseline(self):
        changed = self.get("changed")
        self.assertEqual([item["shop_code"] for item in changed["items"]], ["004"])
        self.assertEqual(changed["total"], 1)
        self.assertEqual(changed["counts"]["changed"], changed["total"])
        self.assertEqual(self.get("changed", checks="signal:flagged")["total"], 0)

    def test_all_is_shop_ordered_before_pagination_and_includes_unflagged_results(self):
        pages = [self.get("all", page=page, page_size=2) for page in range(1, 5)]
        items = [item for page in pages for item in page["items"]]
        self.assertEqual([item["shop_code"] for item in items], [f"{i:03}" for i in range(1, 8)])
        self.assertEqual(items[0]["outcome"], "needs_review")
        self.assertTrue(all(page["total"] == 7 for page in pages))

    def test_flagged_remains_all_issue_categories_and_counts_are_batch_wide(self):
        flagged = self.get("flagged")
        self.assertEqual([item["shop_code"] for item in flagged["items"]], ["002", "003", "004", "007"])
        self.assertEqual(flagged["counts"]["flagged"], 4)
        self.assertEqual(flagged["counts"], self.get("all")["counts"])
        self.assertEqual(flagged["counts"], self.get("changed")["counts"])

    def test_ticket_status_is_returned_without_changing_flagged_results(self):
        flagged = self.get("flagged")
        self.assertEqual({item["shop_code"]: item["ticket_created"] for item in flagged["items"]},
                         {"002": False, "003": False, "004": True, "007": False})
        self.assertEqual(flagged["counts"]["flagged"], 4)
        self.assertEqual(self.get("changed")["items"][0]["ticket_created"], True)

    def test_numeric_channel_order_in_all_views_and_shop_search_across_pages(self):
        rows = []
        for row in self.rows:
            for channel in (10, 2, 1, 11, 3):
                record = RecognitionRecord.model_validate_json(row["result"])
                analysis = AnalysisInput.model_validate_json(row["input"])
                record.id = analysis.id = uuid4()
                analysis.channel = channel
                record.camera_name = f"Channel {channel}"
                rows.append({**row, "input": analysis.model_dump_json(), "result": record.model_dump_json()})
        self.rows[:] = rows
        expected_shops = {
            "all": ["001", "002", "003", "004", "005", "006", "007"],
            "flagged": ["002", "003", "004", "007"],
            "changed": ["004"],
        }
        with patch("app.comparison_board._matching_snapshot_shops",
                   return_value=[("004", "Hong Kong")]) as lookup:
            for view, shops in expected_shops.items():
                for search in ("", "Central"):
                    with self.subTest(view=view, search=search):
                        expected = [(shop, channel) for shop in (["004"] if search else shops)
                                    for channel in (1, 2, 3, 10, 11)]
                        items = []
                        for page in range(1, (len(expected) + 2) // 3 + 1):
                            result = self.get(view, search=search, page=page, page_size=3)
                            self.assertEqual(result["total"], len(expected))
                            items.extend(result["items"])
                        self.assertEqual([(item["shop_code"], item["channel"]) for item in items], expected)
                        self.assertEqual(len({item["id"] for item in items}), len(expected))
            lookup.assert_called_with("Central", include_numeric=True)


class ComparisonShopSearchTest(unittest.TestCase):
    def test_shop_name_search_applies_before_pagination_and_keeps_regions_separate(self):
        now = datetime.now(timezone.utc)
        batch = BatchReport(id=uuid4(), started_at=now, status="completed", items=[])
        rows = []
        for region in ("Hong Kong", "Macau", "Hong Kong"):
            item_id = uuid4()
            record = RecognitionRecord(
                id=item_id, shop_code="001", camera_name="Entrance", region=region,
                filename="image.jpeg", uploaded_at=now, captured_at=now, width=100, height=100,
                outcome="needs_review", analyzer_version="vision-llm-v1", checks=[],
            )
            analysis = AnalysisInput(id=item_id, shop_code="001", region=region, channel=1,
                                     captured_at=now, path="image.jpeg", digest="digest")
            rows.append({"status": "completed", "input": analysis.model_dump_json(),
                         "result": record.model_dump_json(), "previous_captured_at": None, "has_previous": 0,
                         "ticket_created": 0})
        queue = MagicMock()
        queue.connection.return_value.__enter__.return_value.execute.return_value.fetchall.return_value = rows
        api = FastAPI()
        api.include_router(comparison_router)
        api.dependency_overrides[require_user] = lambda: "operator"
        with patch("app.comparison_board.RecorderSettings", return_value=SimpleNamespace(snapshot_dir=Path("."))), \
             patch("app.comparison_board._reports", return_value=[batch]), \
             patch("app.comparison_board.AnalysisQueue", return_value=queue), \
             patch("app.comparison_board._matching_snapshot_shops", return_value=[("001", "Hong Kong")]) as lookup, \
             TestClient(api) as client:
            response = client.get("/api/comparison-board", params={
                "filter": "all", "search": "Central", "page": 2, "page_size": 1,
            })
            lookup.side_effect = pyodbc.OperationalError("private database")
            failure = client.get("/api/comparison-board", params={"search": "Central"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["total"], 2)
        self.assertEqual(response.json()["items"][0]["region"], "Hong Kong")
        self.assertEqual(lookup.call_count, 2)
        lookup.assert_called_with("Central", include_numeric=True)
        self.assertEqual(failure.status_code, 503)
        self.assertNotIn("private database", failure.text)


@patch.dict(os.environ, {"SNAPSHOT_ANALYSIS_WORKER_ENABLED": "false"})
class ComparisonBoardTest(SqlServerArchiveTestCase):
    def setUp(self):
        super().setUp()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        queue = AnalysisQueue(root)
        batch_id = uuid4()
        self.batch = BatchReport(id=batch_id, started_at=datetime.now(timezone.utc), status="completed", items=[])
        jobs = []
        for index in range(660):
            item_id = uuid4()
            captured = datetime.now(timezone.utc)
            checks = [
                RecognitionCheck(category=category, status="flagged" if flagged else "pass",
                                 explanation=f"{category} explanation")
                for category, flagged in (("signal", index % 3 == 0), ("scene", index % 2 == 0), ("timestamp", False))
            ]
            record = RecognitionRecord(
                id=item_id, shop_code=f"S{index:04}", camera_name=f"Camera {index}", region="Hong Kong",
                filename="image.jpeg", uploaded_at=captured, captured_at=captured, width=100, height=100,
                outcome="flagged" if any(check.status == "flagged" for check in checks) else "needs_review",
                analyzer_version="vision-llm-v1", checks=checks,
            )
            input_data = AnalysisInput(id=item_id, shop_code=record.shop_code, region=record.region,
                                       channel=1, captured_at=captured, path="image.jpeg", digest="digest")
            jobs.append((str(item_id), f"batch:{batch_id}", input_data.model_dump_json(),
                         record.model_dump_json(), float(index)))
        with queue.connection() as db:
            db.executemany("INSERT INTO dbo.snapshot_jobs(id, source, input, status, result, created) VALUES (?, ?, ?, 'completed', ?, ?)", jobs)
        for target, value in (("app.comparison_board.RecorderSettings", SimpleNamespace(snapshot_dir=root)),
                              ("app.comparison_board._reports", [self.batch])):
            mock = patch(target, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)
        app.dependency_overrides[require_user] = lambda: "operator"
        self.addCleanup(app.dependency_overrides.pop, require_user, None)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def get(self, params=None):
        response = self.client.get("/api/comparison-board", params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_checks_and_analyzer_are_returned(self):
        item = self.get({"filter": "all"})["items"][0]
        self.assertEqual(item["analyzer_version"], "vision-llm-v1")
        self.assertEqual({check["category"] for check in item["checks"]}, {"signal", "scene", "timestamp"})
        self.assertEqual({check["explanation"] for check in item["checks"]},
                         {"signal explanation", "scene explanation", "timestamp explanation"})

    def test_ticket_status_persists_without_changing_findings(self):
        first = self.get({"filter": "all"})["items"][0]
        with AnalysisQueue(Path(".")).connection() as db:
            row = db.execute("SELECT result FROM dbo.snapshot_jobs WHERE id=?", (first["id"],)).fetchone()
        record = RecognitionRecord.model_validate_json(row["result"])
        recognition_repository.save_record(record, b"jpeg")
        self.assertFalse(first["ticket_created"])
        self.assertTrue(recognition_repository.mark_support_ticket_created(record.id))
        after = self.get({"filter": "all"})["items"][0]
        self.assertTrue(after["ticket_created"])
        self.assertEqual(after["checks"], first["checks"])
        self.assertEqual(after["outcome"], first["outcome"])

    def test_filters_are_or_and_counts_remain_batch_wide(self):
        scene = self.get([("filter", "flagged"), ("checks", "scene:flagged")])
        self.assertEqual(scene["total"], 330)
        self.assertTrue(all(item["scene"] == "flagged" for item in scene["items"]))
        combined = self.get([("filter", "all"), ("checks", "scene:flagged"), ("checks", "signal:flagged")])
        self.assertEqual(combined["total"], 440)
        self.assertTrue(all(item["scene"] == "flagged" or item["signal"] == "flagged" for item in combined["items"]))
        self.assertEqual(scene["counts"], combined["counts"])
        self.assertEqual(self.get([("filter", "all"), ("checks", "scene:flagged"), ("search", "S0002")])["total"], 1)

    def test_invalid_checks_are_422(self):
        for invalid in ("scene:broken", "scene", "invalid:pass", "scene:flagged:extra", ""):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.client.get("/api/comparison-board", params={"checks": invalid}).status_code, 422)

    def test_pages_are_stable_and_disjoint(self):
        first = self.get({"filter": "all", "page": 1})
        second = self.get({"filter": "all", "page": 2})
        self.assertEqual(first["total"], second["total"])
        self.assertEqual(first["total"], 660)
        self.assertTrue({item["id"] for item in first["items"]}.isdisjoint(item["id"] for item in second["items"]))


if __name__ == "__main__":
    unittest.main()
