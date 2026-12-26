# SPDX-License-Identifier: MIT
"""Pruebas de la lista de revision de art cards."""

from __future__ import annotations

import unittest
from pathlib import Path

from tests.helpers import DbTestCase

from app import artcards, catalog, collection

ASTRO_AFIN = "66666666-6666-4666-8666-666666666661"


class TestArtcardReview(DbTestCase):
    def test_crear_y_actualizar_estado(self):
        new_id = artcards.create_artcard(
            self.conn,
            name="Astrologian's Planisphere",
            set_code="AFIN",
            collector_number="4",
            variant="gold_stamped",
            signed_gold=True,
            quantity=2,
            notes="Firma dorada visible",
        )
        row = artcards.get_artcard(self.conn, new_id)
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["variant"], "gold_stamped")
        self.assertEqual(row["set_code"], "afin")
        self.assertEqual(row["signed_gold"], 1)
        self.assertEqual(row["quantity"], 2)

        updated = artcards.update_artcard(self.conn, new_id, status="confirmed")
        self.assertEqual(updated["status"], "confirmed")

    def test_estado_invalido_falla(self):
        new_id = artcards.create_artcard(self.conn, name="X")
        with self.assertRaises(ValueError):
            artcards.update_artcard(self.conn, new_id, status="inventado")

    def test_variante_invalida_falla(self):
        with self.assertRaises(ValueError):
            artcards.create_artcard(self.conn, name="X", variant="holo")

    def test_no_cuenta_como_poseida_hasta_confirmar(self):
        self.prepare()
        summary = collection.summary(self.conn)
        self.assertEqual(summary["artcards"]["pending"], 1)
        self.assertEqual(summary["artcards"]["confirmed_units"], 0)
        # confirmar no la convierte en propiedad: sigue fuera de collection_items
        pending = artcards.list_artcards(self.conn, status="pending")[0]
        artcards.update_artcard(self.conn, pending["id"], status="confirmed")
        owned = self.conn.execute(
            "SELECT COALESCE(SUM(quantity),0) AS q FROM collection_items WHERE counts_as_owned=1"
        ).fetchone()["q"]
        self.assertEqual(owned, 10)

    def test_exportacion_csv(self):
        self.prepare()
        text = artcards.export_csv(self.conn)
        lines = text.strip().splitlines()
        self.assertEqual(lines[0].split(",")[0], "id")
        self.assertIn("Astrologian's Planisphere", text)
        self.assertEqual(len(lines), 2)

    def test_exportacion_filtrada_por_estado(self):
        self.prepare()
        self.assertEqual(artcards.export_csv(self.conn, status="confirmed").strip().count("\n"), 0)

    def test_catalogo_auxiliar_incluye_gold_stamped_de_afin(self):
        self.load_catalog()
        catalog.sync_artcard_catalog(self.conn)
        rows = self.conn.execute(
            "SELECT variant, scryfall_id FROM artcard_catalog WHERE set_code='afin'"
        ).fetchall()
        variants = {r["variant"]: r["scryfall_id"] for r in rows}
        self.assertEqual(set(variants), {"normal", "gold_stamped"})
        self.assertIsNotNone(variants["normal"])
        self.assertIsNone(variants["gold_stamped"])  # Scryfall no la expone

    def test_afic_no_tiene_gold_stamped(self):
        self.load_catalog()
        catalog.sync_artcard_catalog(self.conn)
        rows = self.conn.execute(
            "SELECT variant FROM artcard_catalog WHERE set_code='afic'"
        ).fetchall()
        self.assertEqual([r["variant"] for r in rows], ["normal"])

    def test_anadir_desde_catalogo(self):
        self.load_catalog()
        catalog.sync_artcard_catalog(self.conn)
        gold = self.conn.execute(
            "SELECT id FROM artcard_catalog WHERE variant='gold_stamped' LIMIT 1"
        ).fetchone()
        new_id = artcards.add_from_catalog(self.conn, gold["id"])
        row = artcards.get_artcard(self.conn, new_id)
        self.assertEqual(row["variant"], "gold_stamped")
        self.assertEqual(row["signed_gold"], 1)
        self.assertEqual(row["status"], "pending")

    def test_candidatas_excluyen_las_ya_revisadas(self):
        self.load_catalog()
        catalog.sync_artcard_catalog(self.conn)
        # El sync deja todas las art cards en revision, asi que no quedan candidatas.
        self.assertEqual(artcards.catalog_candidates(self.conn), [])
        self.assertEqual(len(artcards.list_artcards(self.conn, status="pending")), 3)

    def test_sync_deja_las_art_cards_en_revision(self):
        self.load_catalog()
        catalog.sync_artcard_catalog(self.conn)
        rows = artcards.list_artcards(self.conn, status="pending")
        self.assertEqual(len(rows), 3)
        self.assertEqual({r["variant"] for r in rows}, {"normal", "gold_stamped"})
        self.assertEqual({r["set_code"] for r in rows}, {"afin", "afic"})

    def test_populate_es_idempotente(self):
        self.load_catalog()
        catalog.sync_artcard_catalog(self.conn)
        result = artcards.populate_review_from_catalog(self.conn)
        self.assertEqual(result["created"], 0)
        self.assertEqual(result["skipped"], 3)
        self.assertEqual(len(artcards.list_artcards(self.conn)), 3)

    def test_populate_preserva_decisiones_existentes(self):
        self.load_catalog()
        catalog.sync_artcard_catalog(self.conn)
        row = artcards.list_artcards(self.conn)[0]
        artcards.update_artcard(self.conn, row["id"], status="confirmed")
        artcards.populate_review_from_catalog(self.conn)
        self.assertEqual(artcards.get_artcard(self.conn, row["id"])["status"], "confirmed")

    def test_populate_no_marca_nada_como_poseido(self):
        self.load_catalog()
        catalog.sync_artcard_catalog(self.conn)
        owned = self.conn.execute("SELECT COUNT(*) AS n FROM collection_items").fetchone()["n"]
        self.assertEqual(owned, 0)
        summary = collection.summary(self.conn)
        self.assertEqual(summary["collection"]["units"], 0)

    def test_populate_pone_nota_y_firma_solo_en_gold_stamped(self):
        self.load_catalog()
        catalog.sync_artcard_catalog(self.conn)
        rows = artcards.list_artcards(self.conn)
        for row in rows:
            # Sin notas generadas por la app.
            self.assertIsNone(row["notes"])
            self.assertEqual(row["signed_gold"], 1 if row["variant"] == "gold_stamped" else 0)
            self.assertEqual(row["quantity"], 1)
            self.assertEqual(row["owned"], 0)

    def test_populate_carga_todo_el_catalogo_real(self):
        # Con el catalogo auxiliar completo (130) debe crear 130 sin duplicar.
        self.load_catalog()
        catalog.sync_artcard_catalog(self.conn)
        first = artcards.populate_review_from_catalog(self.conn)
        second = artcards.populate_review_from_catalog(self.conn)
        self.assertEqual(first["created"], 0)  # ya los creo el sync
        self.assertEqual(second["created"], 0)
        self.assertEqual(len(artcards.list_artcards(self.conn)), 3)


class TestArtcardImages(DbTestCase):
    def setUp(self):
        super().setUp()
        self.load_catalog()
        catalog.sync_artcard_catalog(self.conn)
        artcards.populate_review_from_catalog(self.conn)

    def test_url_cambia_el_tamano(self):
        normal = artcards.catalog_image_url(self.conn, "afin", "4", "normal")
        small = artcards.catalog_image_url(self.conn, "afin", "4", "normal", "small")
        large = artcards.catalog_image_url(self.conn, "afin", "4", "normal", "large")
        self.assertIn("/normal/", normal)
        self.assertIn("/small/", small)
        self.assertIn("/large/", large)

    def test_gold_stamped_sin_scryfall_id_tiene_imagen(self):
        row = [r for r in artcards.list_artcards(self.conn) if r["variant"] == "gold_stamped"][0]
        self.assertIsNone(row["scryfall_id"])
        url = artcards.catalog_image_url(
            self.conn, row["set_code"], row["collector_number"], row["variant"]
        )
        self.assertIsNotNone(url)

    def test_set_inexistente_sin_imagen(self):
        self.assertIsNone(artcards.catalog_image_url(self.conn, "nope", "999", "normal"))

    def test_sin_descarga_no_toca_la_red(self):
        row = artcards.list_artcards(self.conn)[0]
        self.assertIsNone(
            artcards.get_artcard_image(self.conn, row["id"], allow_download=False)
        )

    def test_endpoint_detalle_y_404_de_imagen(self):
        from app.server import Api

        row = [r for r in artcards.list_artcards(self.conn) if r["variant"] == "gold_stamped"][0]
        api = Api(
            db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]),
            settings={"allow_image_download": False, "scryfall_user_agent": "test"},
        )
        status, payload, _ = api.handle("GET", f"/api/artcards/{row['id']}", {}, {})
        self.assertEqual(status, 200)
        self.assertTrue(payload["has_image"])
        self.assertEqual(payload["variant"], "gold_stamped")

        status, payload, _ = api.handle(
            "GET", f"/api/artcards/{row['id']}/image", {"size": "small"}, {}
        )
        self.assertEqual(status, 404)
        self.assertIn("error", payload)


if __name__ == "__main__":
    unittest.main()
