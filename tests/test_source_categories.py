"""片源分类：默认值、旧配置兼容、spec 源分类与保存。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.categories import category_label, normalize_category
from juhe.config import Settings
from juhe.domain import Source
from juhe.sites.spec import spec_sources


class CategoryValueTest(unittest.TestCase):
    def test_default_and_unknown_fall_back_to_drama(self) -> None:
        self.assertEqual(normalize_category(None), "drama")
        self.assertEqual(normalize_category(""), "drama")
        self.assertEqual(normalize_category("OTHER"), "other")
        self.assertEqual(normalize_category("all"), "all")
        self.assertEqual(normalize_category("adult"), "drama")
        self.assertEqual(category_label("other"), "其他")
        self.assertEqual(category_label("all"), "全部")

    def test_source_defaults_to_drama(self) -> None:
        self.assertEqual(Source("s", "源", "https://s.test").category, "drama")


class SettingsCategoryTest(unittest.TestCase):
    def test_old_json_without_category_loads_drama(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "jy_sources.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump([{"id": "old", "name": "旧源", "base": "https://old.test",
                            "kind": "generic", "enabled": True}], fh)
            with patch("juhe.config.SOURCES_FILE", path), \
                    patch("juhe.sites.spec.spec_sources", return_value=[]):
                sources = Settings().load_sources()
        self.assertEqual(sources[0].category, "drama")

    def test_category_round_trips_through_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "jy_sources.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump([], fh)
            with patch("juhe.config.SOURCES_FILE", path), \
                    patch("juhe.sites.spec.spec_sources", return_value=[]):
                settings = Settings()
                settings.save_sources([Source("new", "新源", "https://new.test",
                                              category="other")])
                sources = settings.load_sources()
        self.assertEqual(sources[0].category, "other")


class SpecCategoryTest(unittest.TestCase):
    def test_spec_source_can_declare_category(self) -> None:
        spec = {"id": "spec-other", "name": "声明站", "base": "https://spec.test",
                "kind": "spec-other", "category": "other"}
        with patch("juhe.sites.spec.list_specs", return_value=[spec]):
            rows = spec_sources()
        self.assertEqual(rows[0]["category"], "other")


if __name__ == "__main__":
    unittest.main()
