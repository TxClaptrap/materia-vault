# SPDX-License-Identifier: MIT
"""Pruebas de la API local (sin y con socket real)."""

from __future__ import annotations

import json
import threading
import unittest
import urllib.request
from pathlib import Path

from tests.helpers import DbTestCase

from app import artcards, db
from app.server import Api, create_server


class ApiTestCase(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()
        self.api = Api(db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]))

    def call(self, method, path, query=None, body=None):
        status, payload, headers = self.api.handle(method, path, query or {}, body or {})
        return status, payload, headers


class TestApiBasics(ApiTestCase):
    def test_health(self):
        status, payload, _ = self.call("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        # `instance` permite al lanzador no engancharse a otra instalacion.
        self.assertTrue(payload.get("instance"))
        self.assertGreaterEqual(len(payload["instance"]), 16)

    def test_health_instance_es_estable(self):
        _, first, _ = self.call("GET", "/api/health")
        _, second, _ = self.call("GET", "/api/health")
        self.assertEqual(first["instance"], second["instance"])

    def test_health_publica_la_version_de_la_app(self):
        from app import server

        original = server.__version__
        try:
            server.__version__ = "9.9.9"
            _, payload, _ = self.call("GET", "/api/health")
            self.assertEqual(payload["version"], "9.9.9")
        finally:
            server.__version__ = original

    def test_summary(self):
        status, payload, _ = self.call("GET", "/api/summary")
        self.assertEqual(status, 200)
        self.assertEqual(payload["collection"]["units"], 10)
        self.assertGreater(payload["value"]["total"], 0)
        self.assertGreater(payload["missing"]["total"], 0)
        self.assertEqual(payload["artcards"]["pending"], 1)
        self.assertIn("fin", payload["catalog"]["included_sets"])

    def test_collection_paginada(self):
        status, payload, _ = self.call("GET", "/api/collection", {"per_page": "2"})
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["items"]), 2)
        self.assertGreaterEqual(payload["total"], 5)

    def test_collection_filtro_por_acabado(self):
        status, payload, _ = self.call("GET", "/api/collection", {"finish": "foil"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["items"])
        for item in payload["items"]:
            foil = [f for f in item["finishes"] if f["finish"] == "foil"]
            self.assertTrue(foil and foil[0]["owned"] > 0)

    def test_missing_y_filtros(self):
        status, payload, _ = self.call("GET", "/api/missing", {"language": "ja"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["items"])
        for item in payload["items"]:
            self.assertIn("ja", item["languages"])

    def test_missing_export_csv(self):
        status, payload, headers = self.call("GET", "/api/missing/export.csv", {})
        self.assertEqual(status, 200)
        self.assertIn("text/csv", headers["Content-Type"])
        text = payload.decode("utf-8-sig")
        self.assertTrue(text.startswith("group_key,Set code,Collector number"))

    def test_price_compare(self):
        status, payload, _ = self.call(
            "GET", "/api/price-compare",
            {"scryfall_id": "11111111-1111-4111-8111-111111111111"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["found"])
        self.assertTrue(any(r["price_nd"] for r in payload["rows"]))

    def test_price_compare_sin_parametro(self):
        status, payload, _ = self.call("GET", "/api/price-compare", {})
        self.assertEqual(status, 400)

    def test_artcards_list_y_update(self):
        status, payload, _ = self.call("GET", "/api/artcards", {"status": "pending"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["total"], 1)
        artcard_id = payload["items"][0]["id"]
        status, payload, _ = self.call(
            "POST", f"/api/artcards/{artcard_id}", body={"status": "confirmed"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "confirmed")

    def test_artcards_export(self):
        status, payload, headers = self.call("GET", "/api/artcards/export.csv", {})
        self.assertEqual(status, 200)
        self.assertIn("artcards_revision.csv", headers["Content-Disposition"])

    def test_inclusion_list_y_cambio(self):
        status, payload, _ = self.call("GET", "/api/inclusion", {"scope": "set"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["items"])
        status, _, _ = self.call(
            "POST", "/api/inclusion", body={"scope": "set", "set_code": "sch", "status": "included"}
        )
        self.assertEqual(status, 200)
        row = self.conn.execute(
            "SELECT status, source FROM catalog_inclusion WHERE set_code='sch'"
        ).fetchone()
        self.assertEqual(row["status"], "included")
        self.assertEqual(row["source"], "usuario")

    def test_inclusion_validacion(self):
        status, _, _ = self.call("POST", "/api/inclusion", body={"scope": "otro"})
        self.assertEqual(status, 400)

    def test_imagen_inexistente_da_404(self):
        status, payload, _ = self.call(
            "GET", "/api/image/00000000-0000-4000-8000-000000000000", {"size": "small"}
        )
        self.assertEqual(status, 404)

    def test_ruta_desconocida(self):
        status, _, _ = self.call("GET", "/api/no-existe")
        self.assertEqual(status, 404)

    def test_sync_status(self):
        status, payload, _ = self.call("GET", "/api/sync/status")
        self.assertEqual(status, 200)
        self.assertFalse(payload["running"])

    def test_import_rechaza_rutas_fuera_del_proyecto(self):
        status, payload, _ = self.call(
            "POST", "/api/import", body={"path": "C:/Windows/win.ini"}
        )
        self.assertEqual(status, 400)


class TestApiVacia(unittest.TestCase):
    """Primer arranque: BD recién creada, sin colección ni catálogo."""

    def test_endpoints_no_revientan_sin_datos(self):
        import os
        import tempfile

        from app import catalog, db

        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("FFMTG_DATA_DIR")
            os.environ["FFMTG_DATA_DIR"] = tmp
            try:
                path = Path(tmp) / "vacia.db"
                conn = db.connect(path)
                db.init_db(conn)
                catalog.seed_inclusion(conn)
                conn.close()
                api = Api(db_path=path)
                for endpoint in (
                    "/api/summary",
                    "/api/collection",
                    "/api/missing",
                    "/api/artcards",
                    "/api/filters",
                    "/api/inclusion",
                ):
                    status, payload, _ = api.handle("GET", endpoint, {}, {})
                    self.assertEqual(status, 200, endpoint)
            finally:
                if old is None:
                    os.environ.pop("FFMTG_DATA_DIR", None)
                else:
                    os.environ["FFMTG_DATA_DIR"] = old


class TestHttpServer(ApiTestCase):
    def test_servidor_real_sirve_api_y_web(self):
        server = create_server("127.0.0.1", 0, self.api)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=10) as r:
                self.assertEqual(r.status, 200)
                self.assertTrue(json.loads(r.read().decode())["ok"])
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10) as r:
                html = r.read().decode("utf-8")
                self.assertIn("Materia Vault", html)
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/static/app.js", timeout=10
            ) as r:
                self.assertIn("loadSummary", r.read().decode("utf-8"))
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
