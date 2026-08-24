from __future__ import annotations

import unittest

from app.config.settings import (
    AppConfig,
    DEFAULT_CAD_SEARCH_ROOTS,
    DEFAULT_IPN_SETUP_ROOT,
    DEFAULT_PACKAGING_ROOT,
    DEFAULT_WORKBOOK_ROOT,
)


class DefaultSettingsTests(unittest.TestCase):
    def test_approved_search_paths_are_preconfigured(self) -> None:
        config = AppConfig()

        self.assertEqual(config.scan_paths, list(DEFAULT_CAD_SEARCH_ROOTS))
        self.assertEqual(config.packaging_instructions_path, DEFAULT_PACKAGING_ROOT)
        self.assertEqual(config.ipn_setup_folder_roots, [DEFAULT_IPN_SETUP_ROOT])
        self.assertEqual(config.workbook_path, DEFAULT_WORKBOOK_ROOT)


if __name__ == "__main__":
    unittest.main()
