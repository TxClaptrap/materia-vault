# SPDX-License-Identifier: MIT
"""Pruebas de rendimiento y de las optimizaciones (sin red, BD temporal)."""

from __future__ import annotations

import http.client
import json
import unittest
from pathlib import Path

from tests.helpers import DbTestCase

from app import collection, collection_ops, config, coverage, db, groups, images
from app.server import Api, create_server


def _strip_time(data: dict) -> dict:
    out = dict(data)
    out.pop("generated_at", None)
    return out


class PerfTestCase(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()

    def db_file(self) -> Path:
        return Path(self.conn.execute("PRAGMA database_list").fetchone()["file"])

    def all_group_keys(self) -> list[str]:
        return [
            r[0]
            for r in self.conn.execute(
                f"SELECT DISTINCT {groups.GROUP_KEY_SQL} FROM printings p ORDER BY 1"
            ).fetchall()
        ]


# --------------------------------------------------------------------------
# 1) _finish_data_bulk == _finish_data
# --------------------------------------------------------------------------
class TestFinishDataBulk(PerfTestCase):
    def assert_bulk_matches(self, keys):
        bulk = groups._finish_data_bulk(self.conn, keys)
        self.assertEqual(set(bulk), {k for k in keys if k})
        for key in keys:
            expected = groups._finish_data(self.conn, key)
            self.assertEqual(bulk.get(key, {}), expected, key)

    def test_equivalencia_con_varios_grupos(self):
        keys = self.all_group_keys()
        self.assertGreater(len(keys), 2)
        self.assert_bulk_matches(keys)

    def test_equivalencia_con_ignoradas(self):
        keys = self.all_group_keys()
        # Ignorar un acabado de un grupo y comparar de nuevo.
        detail = groups.group_detail(self.conn, keys[0])
        finish = detail["finishes"][0]["finish"]
        groups.ignore_group(self.conn, keys[0], finish, "prueba")
        bulk = groups._finish_data_bulk(self.conn, keys)
        self.assertTrue(bulk[keys[0]][finish]["ignored"])
        self.assertTrue(groups._finish_data(self.conn, keys[0])[finish]["ignored"])
        self.assert_bulk_matches(keys)

    def test_claves_vacias_o_desconocidas(self):
        self.assertEqual(groups._finish_data_bulk(self.conn, []), {})
        self.assertEqual(groups._finish_data_bulk(self.conn, ["", None]), {})
        bulk = groups._finish_data_bulk(self.conn, ["no|existe|nada"])
        self.assertEqual(bulk, {})

    def test_payload_identico_al_anterior_en_coleccion(self):
        data = groups.collection_groups(self.conn, per_page=200)
        self.assertTrue(data["items"])
        for row in data["items"]:
            reference = groups._finishes_payload(groups._finish_data(self.conn, row["group_key"]))
            self.assertEqual(row["finishes"], reference, row["group_key"])

    def test_payload_identico_al_anterior_en_faltantes(self):
        for target in (1, 2):
            data = groups.missing_groups(self.conn, target_quantity=target, per_page=200)
            self.assertTrue(data["items"])
            for row in data["items"]:
                reference = groups._finishes_payload(
                    groups._finish_data(self.conn, row["group_key"]), target=target
                )
                self.assertEqual(row["finishes"], reference, (row["group_key"], target))
                self.assertEqual(
                    row["missing_finishes"],
                    [f["finish"] for f in reference if f["missing"]],
                )

    def test_orden_de_acabados_es_ui_finishes(self):
        data = groups.collection_groups(self.conn, per_page=200)
        for row in data["items"]:
            order = [f["finish"] for f in row["finishes"]]
            self.assertEqual(order, [f for f in groups.UI_FINISHES if f in order])


# --------------------------------------------------------------------------
# 2) Conteo ligero de faltantes
# --------------------------------------------------------------------------
class TestMissingCountLight(PerfTestCase):
    def test_mismo_numero_que_missing_groups(self):
        for target in (0, 1, 2, 3):
            esperado = groups.missing_groups(
                self.conn, target_quantity=target, per_page=1
            )["total"]
            self.assertEqual(groups.count_missing_groups(self.conn, target), esperado, target)

    def test_mismo_numero_por_idioma(self):
        for target in (1, 2):
            for lang in ("en", "ja", "es"):
                esperado = groups.missing_groups(
                    self.conn, target_quantity=target, language=lang, per_page=1
                )["total"]
                self.assertEqual(
                    groups.count_missing_groups(self.conn, target, language=lang),
                    esperado,
                    (target, lang),
                )

    def test_by_language_en_una_pasada(self):
        counts = groups.count_missing_groups_by_language(self.conn, 1)
        self.assertEqual(counts["total"], groups.count_missing_groups(self.conn, 1))
        self.assertEqual(counts["en"], groups.count_missing_groups(self.conn, 1, language="en"))
        raros = groups.count_missing_groups_by_language(self.conn, 1, languages=("en", "ja"))
        self.assertEqual(raros["total"], counts["total"])
        self.assertEqual(raros["en"], counts["en"])
        self.assertEqual(raros["ja"], groups.count_missing_groups(self.conn, 1, language="ja"))

    def test_summary_usa_el_conteo_ligero(self):
        summary = collection.summary(self.conn)
        self.assertEqual(summary["missing"]["total"], groups.count_missing_groups(self.conn, 1))
        self.assertEqual(
            summary["missing"]["english"], groups.count_missing_groups(self.conn, 1, language="en")
        )

    def test_ignorar_y_restaurar_cambia_el_conteo(self):
        data = groups.missing_groups(self.conn, per_page=200)
        row = data["items"][0]
        antes = groups.count_missing_groups(self.conn, 1)
        for finish in row["missing_finishes"]:
            groups.ignore_group(self.conn, row["group_key"], finish, "no")
        despues = groups.count_missing_groups(self.conn, 1)
        self.assertLessEqual(despues, antes)
        groups.restore_group_all(self.conn, row["group_key"])
        self.assertEqual(groups.count_missing_groups(self.conn, 1), antes)

    def test_missing_groups_se_puede_llamar_dos_veces(self):
        # La tabla temporal de la primera llamada no debe chocar con la segunda.
        a = groups.missing_groups(self.conn, per_page=10)
        b = groups.missing_groups(self.conn, per_page=10)
        self.assertEqual(a["total"], b["total"])
        self.assertEqual(len(a["items"]), len(b["items"]))
        temp = self.conn.execute(
            "SELECT name FROM sqlite_temp_master WHERE name = '_missing_base'"
        ).fetchall()
        self.assertEqual(temp, [])


# --------------------------------------------------------------------------
# 3) Cache de cobertura con invalidacion por huella
# --------------------------------------------------------------------------
class TestCoverageCache(PerfTestCase):
    def setUp(self):
        super().setUp()
        coverage.clear_cache()

    def test_cache_devuelve_lo_mismo(self):
        first = coverage.build_coverage(self.conn)
        second = coverage.build_coverage(self.conn)
        self.assertEqual(_strip_time(first), _strip_time(second))

    def test_cache_devuelve_copia(self):
        first = coverage.build_coverage(self.conn)
        first["reliable"] = "MUTADO"
        first["by_set"].clear()
        again = coverage.build_coverage(self.conn)
        self.assertNotEqual(again["reliable"], "MUTADO")
        self.assertTrue(again["by_set"])

    def test_se_invalida_al_insertar_candidata(self):
        before = coverage.build_coverage(self.conn)
        self.conn.execute(
            """INSERT INTO catalog_candidate
                   (scryfall_id, set_code, name, reason, source, status, created_at, updated_at)
               VALUES ('x-1','sld','Dudosa','prueba','test','pending','2026-01-01','2026-01-01')"""
        )
        after = coverage.build_coverage(self.conn)
        self.assertEqual(after["candidates_pending"], before["candidates_pending"] + 1)

    def test_se_invalida_al_cambiar_meta(self):
        before = coverage.build_coverage(self.conn)
        db.set_meta(self.conn, "bulk_audit_type", "all_cards")
        db.set_meta(self.conn, "bulk_audit_pending_ids", "0")
        db.set_meta(self.conn, "bulk_audit_pending_variants", "0")
        db.set_meta(self.conn, "bulk_audit_at", "2026-01-01T00:00:00+00:00")
        after = coverage.build_coverage(self.conn)
        self.assertEqual(before["audit"].get("type"), None)

    def test_se_invalida_al_anadir_a_coleccion(self):
        before = coverage.build_coverage(self.conn)
        data = groups.missing_groups(self.conn, per_page=1)
        detail = groups.group_detail(self.conn, data["items"][0]["group_key"])
        finish = detail["finishes"][0]
        lang = finish["languages"][0]
        collection_ops.add_to_collection(self.conn, lang["variant_id"], 1)
        after = coverage.build_coverage(self.conn)
        self.assertGreaterEqual(after["collection"]["total_ids"], before["collection"]["total_ids"])

    def test_se_invalida_al_resetear_coleccion(self):
        before = coverage.build_coverage(self.conn)
        self.assertGreater(before["collection"]["total_ids"], 0)
        collection_ops.reset_collection(self.conn)
        after = coverage.build_coverage(self.conn)
        self.assertEqual(after["collection"]["total_ids"], 0)

    def test_se_invalida_al_sincronizar_prints(self):
        before = coverage.build_coverage(self.conn)
        from app import catalog

        catalog.upsert_printing(
            self.conn,
            {
                "id": "bbbbbbbb-0000-4000-8000-0000000000ff",
                "oracle_id": "bbbbbbbb-0000-4000-8000-0000000000fe",
                "name": "Nueva de prueba",
                "set": "fin",
                "set_name": "Final Fantasy",
                "set_type": "expansion",
                "collector_number": "999",
                "rarity": "common",
                "layout": "normal",
                "lang": "en",
                "finishes": ["nonfoil"],
                "promo": False,
                "promo_types": [],
                "digital": False,
                "prices": {},
            },
            inclusion_source="set",
        )
        after = coverage.build_coverage(self.conn)
        self.assertEqual(after["totals"]["printings"], before["totals"]["printings"] + 1)

    def test_fingerprint_cambia(self):
        fp1 = coverage.data_fingerprint(self.conn)
        self.conn.execute(
            """INSERT INTO catalog_candidate
                   (scryfall_id, set_code, name, reason, source, status, created_at, updated_at)
               VALUES ('x-2','sld','Otra','prueba','test','pending','2026-01-01','2026-01-01')"""
        )
        self.assertNotEqual(fp1, coverage.data_fingerprint(self.conn))


# --------------------------------------------------------------------------
# 4) Indices y PRAGMAs
# --------------------------------------------------------------------------
class TestIndexesAndPragmas(PerfTestCase):
    def test_indices_existen(self):
        names = {
            r["name"]
            for r in self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"
            )
        }
        self.assertIn("idx_printings_group_key", names)
        self.assertIn("idx_printings_flags", names)

    def test_init_db_es_idempotente(self):
        db.init_db(self.conn)
        db.init_db(self.conn)

    def test_plan_usa_indice_de_grupo(self):
        sql = (
            "SELECT v.finish FROM variants v JOIN printings p "
            "ON p.scryfall_id = v.scryfall_id "
            f"WHERE {groups.GROUP_KEY_SQL} = ? GROUP BY v.finish"
        )
        plan = " ".join(
            str(tuple(r)) for r in self.conn.execute("EXPLAIN QUERY PLAN " + sql, ("fin|1|x",))
        )
        self.assertIn("idx_printings_group_key", plan)

    def test_plan_bulk_usa_indice_de_grupo(self):
        sql = (
            "SELECT v.finish FROM variants v JOIN printings p "
            "ON p.scryfall_id = v.scryfall_id "
            f"WHERE ({groups.GROUP_KEY_SQL}) IN ('a','b') GROUP BY v.finish"
        )
        plan = " ".join(
            str(tuple(r)) for r in self.conn.execute("EXPLAIN QUERY PLAN " + sql)
        )
        self.assertIn("idx_printings_group_key", plan)

    def test_pragmas_de_conexion(self):
        conn = db.connect(Path(self._tmp.name) / "pragmas.db")
        try:
            db.init_db(conn)
            self.assertEqual(conn.execute("PRAGMA temp_store").fetchone()[0], 2)  # MEMORY
            self.assertLess(conn.execute("PRAGMA cache_size").fetchone()[0], 0)
            self.assertGreater(conn.execute("PRAGMA mmap_size").fetchone()[0], 0)
            self.assertEqual(
                str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower(), "wal"
            )
            self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        finally:
            conn.close()


# --------------------------------------------------------------------------
# 5) Estaticos con revalidacion (ETag / Last-Modified -> 304)
# --------------------------------------------------------------------------
class TestStaticCaching(PerfTestCase):
    def setUp(self):
        super().setUp()
        self.api = Api(db_path=self.db_file())
        self.httpd = create_server("127.0.0.1", 0, self.api)
        self.port = self.httpd.server_address[1]
        import threading

        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        super().tearDown()

    def _request(self, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("GET", path, headers=headers or {})
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read()
        finally:
            conn.close()

    def test_estatico_lleva_etag_y_no_cache(self):
        status, headers, body = self._request("/static/app.js")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Cache-Control"), "no-cache")
        self.assertIn("ETag", headers)
        self.assertIn("Last-Modified", headers)
        self.assertIn(b"loadSummary", body)

    def test_if_none_match_devuelve_304(self):
        _, headers, _ = self._request("/static/app.js")
        etag = headers["ETag"]
        status, headers2, body = self._request("/static/app.js", {"If-None-Match": etag})
        self.assertEqual(status, 304)
        self.assertEqual(body, b"")
        self.assertEqual(headers2.get("ETag"), etag)

    def test_if_modified_since_devuelve_304(self):
        _, headers, _ = self._request("/static/styles.css")
        last = headers["Last-Modified"]
        status, _, body = self._request("/static/styles.css", {"If-Modified-Since": last})
        self.assertEqual(status, 304)
        self.assertEqual(body, b"")

    def test_etag_distinto_sirve_200(self):
        status, _, body = self._request("/static/app.js", {"If-None-Match": '"otro-etag"'})
        self.assertEqual(status, 200)
        self.assertTrue(body)

    def test_index_y_html(self):
        status, headers, body = self._request("/")
        self.assertEqual(status, 200)
        self.assertIn("Materia Vault", body.decode("utf-8"))
        self.assertIn("ETag", headers)


# --------------------------------------------------------------------------
# 6) Prefetch de imagenes (sin red: descarga simulada)
# --------------------------------------------------------------------------
class TestImagePrefetch(PerfTestCase):
    def setUp(self):
        super().setUp()
        self.db_path = self.db_file()
        self.sid = self.conn.execute(
            "SELECT scryfall_id FROM printings WHERE image_normal IS NOT NULL LIMIT 1"
        ).fetchone()[0]
        self.downloads: list[str] = []
        self._original = images._download_bytes

        def fake_download(url, user_agent):
            self.downloads.append(url)
            return b"\xff\xd8fake-jpeg-bytes"

        images._download_bytes = fake_download

    def tearDown(self):
        images.wait_for_prefetch(10)
        images._download_bytes = self._original
        super().tearDown()

    def _api(self, allow_download: bool) -> Api:
        settings = dict(config.load_settings())
        settings["allow_image_download"] = allow_download
        settings["scryfall_user_agent"] = "ff-mtg-test"
        return Api(db_path=self.db_path, settings=settings)

    def test_prefetch_descarga_y_cachea(self):
        result = images.prefetch(self.db_path, [self.sid], size="normal")
        self.assertEqual(result["queued"], 1)
        self.assertTrue(images.wait_for_prefetch(10))
        path = images.cache_path(self.sid, "normal")
        self.assertTrue(path.exists())
        self.assertEqual(len(self.downloads), 1)

        again = images.prefetch(self.db_path, [self.sid], size="normal")
        self.assertEqual(again["queued"], 0)
        self.assertEqual(again["cached"], 1)
        self.assertEqual(len(self.downloads), 1)

    def test_prefetch_desactivado(self):
        result = images.prefetch(self.db_path, [self.sid], allow_download=False)
        self.assertTrue(result["disabled"])
        self.assertEqual(result["queued"], 0)
        self.assertEqual(self.downloads, [])

    def test_prefetch_respeta_el_tope(self):
        ids = [f"id-{i}" for i in range(10)]
        result = images.prefetch(self.db_path, ids, limit=3)
        self.assertEqual(result["requested"], 3)
        self.assertEqual(result["queued"], 3)
        images.wait_for_prefetch(10)

    def test_prefetch_deduplica_ids(self):
        result = images.prefetch(self.db_path, [self.sid, self.sid, self.sid])
        self.assertEqual(result["requested"], 1)
        self.assertEqual(result["queued"], 1)
        images.wait_for_prefetch(10)
        self.assertEqual(len(self.downloads), 1)

    def test_endpoint_prefetch(self):
        api = self._api(True)
        status, payload, _ = api.handle(
            "POST", "/api/images/prefetch", {}, {"scryfall_ids": [self.sid], "size": "normal"}
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["queued"], 1)
        self.assertTrue(images.wait_for_prefetch(10))
        self.assertTrue(images.cache_path(self.sid, "normal").exists())

    def test_endpoint_prefetch_desactivado(self):
        api = self._api(False)
        status, payload, _ = api.handle(
            "POST", "/api/images/prefetch", {}, {"scryfall_ids": [self.sid]}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["queued"], 0)
        self.assertTrue(payload["disabled"])
        self.assertEqual(self.downloads, [])

    def test_endpoint_prefetch_tamano_invalido(self):
        api = self._api(True)
        status, payload, _ = api.handle(
            "POST", "/api/images/prefetch", {}, {"scryfall_ids": [self.sid], "size": "gigante"}
        )
        self.assertEqual(status, 400)

    def test_endpoint_prefetch_lista_vacia(self):
        api = self._api(True)
        status, payload, _ = api.handle("POST", "/api/images/prefetch", {}, {"scryfall_ids": []})
        self.assertEqual(status, 200)
        self.assertEqual(payload["queued"], 0)

    def test_cache_stats_ve_la_imagen(self):
        before = images.cache_stats()
        images.prefetch(self.db_path, [self.sid], size="normal")
        self.assertTrue(images.wait_for_prefetch(10))
        images._invalidate_stats()
        after = images.cache_stats()
        self.assertGreater(after["files"], before["files"])


# --------------------------------------------------------------------------
# 7) UI: decoding async y prefetch
# --------------------------------------------------------------------------
class TestUiPerf(unittest.TestCase):
    def setUp(self):
        from tests.helpers import ROOT

        self.js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    def test_decoding_async_en_rejillas(self):
        self.assertIn('class="card-thumb" loading="lazy" decoding="async"', self.js)
        self.assertIn('loading="lazy" decoding="async"', self.js)
        self.assertIn("/api/artcards/${item.artcard_id}/image?size=normal", self.js)

    def test_prefetch_en_la_pagina_actual(self):
        self.assertIn("function prefetchImages", self.js)
        self.assertIn("/api/images/prefetch", self.js)
        self.assertGreaterEqual(self.js.count("prefetchImages(data.items.map"), 3)
        self.assertNotIn("/api/images/prefetch", self.js.split("function prefetchImages")[0])


if __name__ == "__main__":
    unittest.main()
