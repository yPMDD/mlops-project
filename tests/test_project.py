"""Vérifications des points de régression du pipeline et de l'API."""
import hashlib
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import HTTPException
import openpyxl
import yaml

import app
from audit import observations
from pipeline import evaluated, refresh

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data" / "parc_internet.xlsx"

class Releases(unittest.TestCase):
    def setUp(self):
        self.config = yaml.safe_load((ROOT / "params.yaml").read_text(encoding="utf-8"))
        self.temp = TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name) / "state"
        environment = patch.dict(os.environ, {"MLFLOW_TRACKING_URI": ""})
        environment.start()
        self.addCleanup(environment.stop)

    def test_series_and_training(self):
        raw = SOURCE.read_bytes()
        series = observations(io.BytesIO(raw))
        self.assertEqual(len(series), 83)
        self.assertEqual(int(series.ftth.count()), 44)
        self.assertEqual(int(series.adsl.iloc[-1]), 1303000)
        summary, scores = evaluated(series, raw, self.config)
        self.assertEqual(summary["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(len(scores), 20)
        self.assertEqual(summary["previsions"]["tendance_4t"], 1733684)
        self.assertGreater(summary["mae"]["test"]["ridge"], summary["mae"]["test"]["tendance_4t"])

    def test_publish_score_and_repeat(self):
        workbook = openpyxl.load_workbook(io.BytesIO(SOURCE.read_bytes()))
        sheet = workbook["Parc_Internet"]
        last = next(cell.row for cell in sheet["A"] if cell.value == "T3-2026")
        sheet.delete_rows(last)
        older = Path(self.temp.name) / "precedent.xlsx"
        workbook.save(older)
        workbook.close()
        refresh(self.state, older, self.config, track_snapshot=False)
        before = json.loads((self.state / "active.json").read_text(encoding="utf-8"))
        self.assertEqual(before["forecast"]["quarter"], "2026Q3")
        refresh(self.state, SOURCE, self.config, track_snapshot=False)
        result = (self.state / "active.json").read_bytes()
        refresh(self.state, SOURCE, self.config, track_snapshot=False)
        self.assertEqual((self.state / "active.json").read_bytes(), result)
        self.assertEqual(len(list((self.state / "releases").glob("*.json"))), 2)
        self.assertEqual(len(list((self.state / "snapshots").glob("*.xlsx"))), 2)
        after = json.loads(result)
        self.assertEqual(after["verified"][0]["value"], before["forecast"]["value"])
        self.assertEqual(after["verified"][0]["error"], abs(1645726 - before["forecast"]["value"]))
        self.assertEqual(after["forecast"]["quarter"], "2026Q4")

    def test_api_and_invalid_update(self):
        invalid = Path(self.temp.name) / "incorrect.xlsx"
        invalid.write_text("page HTML", encoding="utf-8")
        refresh(self.state, SOURCE, self.config, track_snapshot=False)
        initial = (self.state / "active.json").read_bytes()
        with self.assertRaises(ValueError):
            refresh(self.state, invalid, self.config, track_snapshot=False)
        self.assertEqual(initial, (self.state / "active.json").read_bytes())
        with patch.object(app, "STATE", self.state):
            self.assertEqual(app.ready()["status"], "ready")
            self.assertEqual(app.observatoire()["forecast"]["method"], "tendance_4t")
            (self.state / "active.json").write_text("{}", encoding="utf-8")
            with self.assertRaises(HTTPException) as failure:
                app.ready()
            self.assertEqual(failure.exception.status_code, 503)

if __name__ == "__main__":
    unittest.main()
