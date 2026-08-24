from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app.backend.indexer import IndexingService, find_packaging_files
from app.config.settings import AppConfig


class WorkbookMatchingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.config = AppConfig(workbook_path=str(self.root))
        self.service = IndexingService(self.config, Mock())

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    @staticmethod
    def part(part_id: int, ipn: str, workbook_path: str | None = None) -> dict[str, object]:
        return {"id": part_id, "ipn": ipn, "workbook_path": workbook_path}

    def test_matches_complete_hyphenated_stem_case_insensitively(self) -> None:
        nested = self.root / "nested"
        nested.mkdir()
        expected = nested / "12345-6.XLSM"
        expected.touch()
        (nested / "12345.xlsx").touch()
        (nested / "12345-6-extra.xlsx").touch()

        matches, errors, authoritative = self.service._build_workbook_map(
            [self.part(1, "12345-6")]
        )

        self.assertEqual(matches, {"12345-6": str(expected)})
        self.assertEqual(errors, [])
        self.assertTrue(authoritative)

    def test_matching_is_case_insensitive_for_alphanumeric_ipns(self) -> None:
        expected = self.root / "AbC-17.xlsx"
        expected.touch()

        matches, _, _ = self.service._build_workbook_map([self.part(1, "abc-17")])

        self.assertEqual(matches["abc-17"], str(expected))

    def test_newest_duplicate_wins_across_supported_extensions(self) -> None:
        older = self.root / "one" / "12345-6.xls"
        newer = self.root / "two" / "12345-6.xlsx"
        older.parent.mkdir()
        newer.parent.mkdir()
        older.touch()
        newer.touch()
        os.utime(older, (100, 100))
        os.utime(newer, (200, 200))

        matches, _, _ = self.service._build_workbook_map([self.part(1, "12345-6")])

        self.assertEqual(matches["12345-6"], str(newer))

    def test_archive_old_and_draft_trees_are_ignored(self) -> None:
        for folder_name in ("Archive", "Archived Files", "old revisions", "DRAFT"):
            folder = self.root / folder_name
            folder.mkdir()
            (folder / "12345-6.xlsx").touch()

        matches, errors, authoritative = self.service._build_workbook_map(
            [self.part(1, "12345-6")]
        )

        self.assertEqual(matches, {})
        self.assertEqual(errors, [])
        self.assertTrue(authoritative)

    def test_missing_root_preserves_existing_association(self) -> None:
        self.config.workbook_path = str(self.root / "missing")

        matches, errors, authoritative = self.service._build_workbook_map(
            [self.part(1, "12345-6", "C:/previous.xlsx")]
        )

        self.assertEqual(matches, {})
        self.assertFalse(authoritative)
        self.assertEqual(len(errors), 1)
        updates = self.service._document_updates(
            self.part(1, "12345-6", "C:/previous.xlsx"),
            {"workbook"},
            workbook_map=matches,
            workbook_authoritative=authoritative,
        )
        self.assertNotIn("workbook_path", updates)

    def test_accessible_root_clears_a_missing_workbook(self) -> None:
        part = self.part(1, "12345-6", "C:/previous.xlsx")
        matches, _, authoritative = self.service._build_workbook_map([part])

        updates = self.service._document_updates(
            part,
            {"workbook"},
            workbook_map=matches,
            workbook_authoritative=authoritative,
        )

        self.assertEqual(updates["workbook_path"], None)

    def test_inaccessible_matching_file_is_reported_and_not_authoritative(self) -> None:
        target = self.root / "12345-6.xlsx"
        target.touch()
        real_stat = Path.stat

        def selective_stat(path: Path, *args, **kwargs):
            if path == target:
                raise OSError("access denied")
            return real_stat(path, *args, **kwargs)

        with patch.object(Path, "stat", selective_stat):
            matches, errors, authoritative = self.service._build_workbook_map(
                [self.part(1, "12345-6")]
            )

        self.assertEqual(matches, {})
        self.assertFalse(authoritative)
        self.assertTrue(any("inaccessible" in error.lower() for error in errors))


class PackagingDuplicateTests(unittest.TestCase):
    def test_empty_duplicate_is_skipped_for_folder_containing_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            populated = root / "first" / "12345"
            empty = root / "second" / "12345"
            populated.mkdir(parents=True)
            empty.mkdir(parents=True)
            expected = populated / "standard pack.pdf"
            expected.touch()

            result = find_packaging_files("12345", str(root))

            self.assertEqual(result["12345"]["folder"], str(populated))
            self.assertEqual(result["12345"]["standard"], str(expected))

    def test_folder_with_only_empty_subdirectories_is_treated_as_empty(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            empty = root / "empty" / "12345"
            populated = root / "populated" / "12345"
            (empty / "child").mkdir(parents=True)
            populated.mkdir(parents=True)
            marker = populated / "readme.txt"
            marker.touch()

            result = find_packaging_files("12345", str(root))

            self.assertEqual(result["12345"]["folder"], str(populated))


class CombinedScanTests(unittest.TestCase):
    def test_related_scan_runs_after_recoverable_cad_errors(self) -> None:
        service = IndexingService(AppConfig(), Mock())
        order: list[str] = []
        service.scan_cad_roots = Mock(
            side_effect=lambda **_: (
                order.append("cad")
                or {"errors": ["missing root"], "cancelled": False}
            )
        )
        service.update_document_links = Mock(
            side_effect=lambda **_: (
                order.append("documents")
                or {"scanned": 2, "updated": 1, "errors": [], "cancelled": False}
            )
        )

        result = service.scan_all()

        self.assertEqual(order, ["cad", "documents"])
        self.assertEqual(result["doc_parts_scanned"], 2)
        self.assertEqual(result["errors"], ["missing root"])

    def test_related_scan_does_not_run_after_cancellation(self) -> None:
        service = IndexingService(AppConfig(), Mock())
        service.scan_cad_roots = Mock(return_value={"errors": [], "cancelled": True})
        service.update_document_links = Mock()

        result = service.scan_all()

        self.assertTrue(result["cancelled"])
        service.update_document_links.assert_not_called()


if __name__ == "__main__":
    unittest.main()
