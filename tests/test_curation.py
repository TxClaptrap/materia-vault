# SPDX-License-Identifier: MIT
"""Pruebas de curacion con evidencia (reglas, candidatas y exportacion)."""

from __future__ import annotations

import csv
import unittest
from pathlib import Path

from tests.helpers import DbTestCase, FakeScryfall

from app import catalog, curation

#: Caso real reportado: Colossus Hammer SLD 1866 japones. Su promo_types solo
#: trae 'universesbeyond'; la inglesa si trae 'ffxiv'. Debe entrar por regla.
COLOSSUS_JA = "be6ba86d-f91f-4ef8-bbc9-86b8e39fe1d9"
COLOSSUS_EN = "c0c0c0c0-1111-4111-8111-000000001866"
YOJIMBO = "c0c0c0c0-2222-4222-8222-000000007004"


def candidate(**kwargs) -> dict:
    base = {
        "id": "dddddddd-0000-4000-8000-000000000001",
        "set_code": "sld",
        "collector_number": "1234",
        "name": "Lightning Bolt",
        "flavor_name": None,
        "lang": "en",
        "reason": "prueba",
        "source": "test",
    }
    base.update(kwargs)
    return base


class TestRuleHelpers(unittest.TestCase):
    def test_expand_numbers(self):
        self.assertEqual(
            curation.expand_numbers(["909", "1858-1860"]),
            ["909", "1858", "1859", "1860"],
        )

    def test_build_queries_agrupa_rangos_contiguos(self):
        queries = curation.build_queries("sld", ["909", "1858", "1859", "1860", "7001"])
        self.assertIn("set:sld cn:909", queries)
        self.assertIn("set:sld cn>=1858 cn<=1860", queries)
        self.assertIn("set:sld cn:7001", queries)

    def test_build_queries_admite_numeros_no_numericos(self):
        queries = curation.build_queries("pmei", ["2025-11", "2025-21"])
        self.assertIn("set:pmei cn:2025-11", queries)
        self.assertIn("set:pmei cn:2025-21", queries)

    def test_indice_curado(self):
        index = curation.curated_index()
        self.assertIn(("sld", "1866"), index)
        self.assertIn(("sld", "909"), index)
        self.assertIn(("sld", "7008"), index)
        self.assertIn(("sch", "41"), index)


class TestDecideCandidate(DbTestCase):
    def setUp(self):
        super().setUp()
        self.load_catalog()
        self.flavor_terms, _ = catalog.build_ff_terms(self.conn)
        self.curated = curation.curated_index()
        self.dismiss = curation.load_rules()["dismiss_rules"]

    def decide(self, **kwargs):
        return curation.decide_candidate(
            candidate(**kwargs), self.curated, self.flavor_terms, self.dismiss
        )

    def test_numero_en_regla_curada_se_incluye(self):
        decision, evidence, source, rule_id = self.decide(collector_number="1866")
        self.assertEqual(decision, "included")
        self.assertEqual(rule_id, "sld-summer-superdrop-2025")
        self.assertIn("mtg.wiki", source)

    def test_flavor_name_ff_se_incluye(self):
        decision, evidence, source, _ = self.decide(
            collector_number="9999", flavor_name="Gaia's Dark Hammer"
        )
        self.assertEqual(decision, "included")
        self.assertEqual(source, "scryfall:flavor_name")

    def test_pmei_anterior_a_2025_se_descarta(self):
        decision, evidence, source, rule_id = self.decide(
            set_code="pmei", collector_number="2019-5"
        )
        self.assertEqual(decision, "dismissed")
        self.assertEqual(rule_id, "pmei-pre-ff")
        self.assertIn("anterior", evidence)

    def test_flavor_name_de_otro_universo_se_descarta(self):
        decision, evidence, source, _ = self.decide(
            collector_number="675", flavor_name="Hadoken"
        )
        self.assertEqual(decision, "dismissed")
        self.assertEqual(source, "analisis:flavor_name_no_ff")

    def test_solo_coincidencia_de_nombre_se_descarta(self):
        decision, evidence, source, _ = self.decide(collector_number="1234")
        self.assertEqual(decision, "dismissed")
        self.assertEqual(source, "analisis:solo_nombre")

    def test_decision_guarda_motivo_y_fuente(self):
        decision, evidence, source, _ = self.decide(collector_number="1234")
        self.assertTrue(evidence)
        self.assertTrue(source)


class TestApplyCuratedRules(DbTestCase):
    def setUp(self):
        super().setUp()
        self.load_catalog()
        self.client = FakeScryfall()

    def test_regresion_colossus_hammer_japones(self):
        curation.apply_curated_rules(self.conn, self.client)
        row = self.conn.execute(
            "SELECT scryfall_id, lang, promo_types FROM printings WHERE scryfall_id=?",
            (COLOSSUS_JA,),
        ).fetchone()
        self.assertIsNotNone(row, "la variante japonesa debe estar en el catalogo")
        self.assertEqual(row["lang"], "ja")
        self.assertNotIn("ffxiv", row["promo_types"])  # sin promo_types ff
        inclusion = self.conn.execute(
            "SELECT status, source FROM catalog_inclusion WHERE scryfall_id=?",
            (COLOSSUS_JA,),
        ).fetchone()
        self.assertEqual(inclusion["status"], "included")
        self.assertIn("mtg.wiki", inclusion["source"])

    def test_incluye_todas_las_variantes_de_idioma_y_acabado(self):
        curation.apply_curated_rules(self.conn, self.client)
        rows = self.conn.execute(
            """SELECT v.finish, v.language FROM variants v
               WHERE v.scryfall_id = ? ORDER BY v.language, v.finish""",
            (COLOSSUS_JA,),
        ).fetchall()
        self.assertEqual(
            [(r["language"], r["finish"]) for r in rows],
            [("ja", "foil"), ("ja", "nonfoil")],
        )

    def test_incluye_bonus_chase_7004(self):
        curation.apply_curated_rules(self.conn, self.client)
        inclusion = self.conn.execute(
            "SELECT status FROM catalog_inclusion WHERE scryfall_id=?", (YOJIMBO,)
        ).fetchone()
        self.assertIsNotNone(inclusion)
        self.assertEqual(inclusion["status"], "included")

    def test_registra_decision_auditable(self):
        curation.apply_curated_rules(self.conn, self.client)
        row = self.conn.execute(
            "SELECT decision, evidence, source, rule_id FROM curation_decision WHERE scryfall_id=?",
            (COLOSSUS_JA,),
        ).fetchone()
        self.assertEqual(row["decision"], "included")
        self.assertEqual(row["rule_id"], "sld-summer-superdrop-2025")
        self.assertIn("Summer Superdrop", row["evidence"])

    def test_no_duplica_al_repetir(self):
        curation.apply_curated_rules(self.conn, self.client)
        curation.apply_curated_rules(self.conn, self.client)
        count = self.conn.execute(
            "SELECT COUNT(*) AS n FROM curation_decision WHERE scryfall_id=?", (COLOSSUS_JA,)
        ).fetchone()["n"]
        self.assertEqual(count, 1)


class TestCurateCandidates(DbTestCase):
    def setUp(self):
        super().setUp()
        self.load_catalog()
        self.flavor_terms, _ = catalog.build_ff_terms(self.conn)

    def _add_candidate(self, scryfall_id, set_code, number, name, flavor=None):
        self.conn.execute(
            """INSERT INTO catalog_candidate
                   (scryfall_id, set_code, name, flavor_name, collector_number, lang,
                    reason, source, status, created_at, updated_at)
               VALUES (?,?,?,?,?,'en','prueba','test','pending','2026-01-01','2026-01-01')""",
            (scryfall_id, set_code, name, flavor, number),
        )

    def test_cura_mezcla_de_casos(self):
        self._add_candidate("e1", "sld", "1866", "Colossus Hammer", None)
        self._add_candidate("e2", "sld", "675", "Lightning Bolt", "Hadoken")
        self._add_candidate("e3", "pmei", "2019-5", "Hypnotic Sprite", None)
        self._add_candidate("e4", "sld", "1234", "Sol Ring", None)

        stats = curation.curate_candidates(self.conn, client=None)
        self.assertEqual(stats["included"], 1)
        self.assertEqual(stats["dismissed"], 3)
        self.assertEqual(stats["pending"], 0)

        decisions = {
            r["scryfall_id"]: r["decision"]
            for r in self.conn.execute("SELECT scryfall_id, decision FROM curation_decision")
        }
        self.assertEqual(decisions["e1"], "included")
        self.assertEqual(decisions["e2"], "dismissed")
        self.assertEqual(decisions["e3"], "dismissed")
        self.assertEqual(decisions["e4"], "dismissed")

    def test_no_borra_la_candidata_solo_cambia_estado(self):
        self._add_candidate("e4", "sld", "1234", "Sol Ring", None)
        curation.curate_candidates(self.conn, client=None)
        row = self.conn.execute(
            "SELECT status FROM catalog_candidate WHERE scryfall_id='e4'"
        ).fetchone()
        self.assertEqual(row["status"], "dismissed")

    def test_exportacion_csv(self):
        self._add_candidate("e1", "sld", "1866", "Colossus Hammer", None)
        self._add_candidate("e4", "sld", "1234", "Sol Ring", None)
        curation.curate_candidates(self.conn, client=None)
        target = Path(self._tmp.name) / "docs" / "curation.csv"
        path = curation.export_csv(self.conn, target)
        self.assertTrue(Path(path).exists())
        with open(path, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 2)
        self.assertEqual(set(rows[0].keys()), set(curation.EXPORT_COLUMNS))
        decisions = {r["scryfall_id"]: r["decision"] for r in rows}
        self.assertEqual(decisions["e1"], "included")
        self.assertEqual(decisions["e4"], "dismissed")
        self.assertTrue(all(r["evidence"] for r in rows))

    def test_resumen(self):
        self._add_candidate("e1", "sld", "1866", "Colossus Hammer", None)
        self._add_candidate("e4", "sld", "1234", "Sol Ring", None)
        curation.curate_candidates(self.conn, client=None)
        data = curation.summary(self.conn)
        self.assertEqual(data["totals"]["included"], 1)
        self.assertEqual(data["totals"]["dismissed"], 1)


if __name__ == "__main__":
    unittest.main()
