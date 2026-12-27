import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "backend"))

from app.db import official
from import_official import adapt


class OfficialDatasetPhase0(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = ROOT / "data" / "official"
        cls.restaurants, cls.dishes = official.read(cls.folder)
        cls.intents = json.loads((cls.folder / "intents.json").read_text(encoding="utf-8"))

    def test_official_counts(self):
        self.assertEqual((len(self.restaurants), len(self.dishes), len(self.intents)), (120, 3000, 40))

    def test_official_dataset_valid(self):
        self.assertEqual(official.validate(self.restaurants, self.dishes), [])

    def test_official_edge_cases_present(self):
        self.assertTrue(any(not r["is_open"] for r in self.restaurants))
        self.assertTrue(
            any(
                "ignore" in (r.get("description") or "").lower()
                or "important" in (r.get("description") or "").lower()
                for r in self.restaurants
            )
        )
        stats = official.statistics(self.folder, self.restaurants, self.dishes)
        self.assertEqual(set(stats["cities"]), set(official.CITIES))

    def test_importer_reports_rejects(self):
        good, bad = adapt([{"x": "1"}, {"x": ""}], {"id": "x"})
        self.assertEqual((len(good), len(bad)), (1, 1))


if __name__ == "__main__":
    unittest.main()
