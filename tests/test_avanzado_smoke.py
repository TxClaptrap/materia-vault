# SPDX-License-Identifier: MIT
"""Smoke HTTP (Api.handle) de los endpoints de Avanzado."""

from __future__ import annotations

import unittest
from pathlib import Path

from tests.helpers import DbTestCase

from app.server import Api


class TestAvanzadoSmoke(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()
        self.api = Api(
            db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]),
            settings={"allow_image_download": False, "scryfall_user_agent": "test"},
        )

    def get(self, path, query=None):
        return self.api.handle("GET", path, query or {}, {})

    def post(self, path, body=None):
        return self.api.handle("POST", path, {}, body or {})

    def test_lecturas_de_avanzado(self):
        for path in (
            "/api/coverage", "/api/coverage.md", "/api/candidates",
            "/api/curation", "/api/curation.csv", "/api/inclusion",
            "/api/bulk", "/api/backups", "/api/sync/status", "/api/sync/log",
            "/api/value-history", "/api/artcards/candidates",
            "/api/artcards/export.csv", "/api/settings",
        ):
            status, payload, _ = self.get(path)
            self.assertEqual(status, 200, path)

    def test_inclusion_y_backup_extra(self):
        status, payload, _ = self.post(
            "/api/inclusion",
            {"scope": "set", "set_code": "sld", "status": "pending", "reason": "smoke"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        status, payload, _ = self.post(
            "/api/inclusion",
            {"scope": "set", "set_code": "sld", "status": "included", "reason": "smoke"},
        )
        self.assertEqual(status, 200)
        status, payload, _ = self.post(
            "/api/backups/extra/test", {"dir": str(Path(self._tmp.name) / "extra")}
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])

    def test_coverage_report_y_curation_csv(self):
        status, payload, _ = self.post("/api/coverage/report")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        status, payload, headers = self.get("/api/curation.csv")
        self.assertEqual(status, 200)
        self.assertIn("text/csv", headers["Content-Type"])


if __name__ == "__main__":
    unittest.main()
