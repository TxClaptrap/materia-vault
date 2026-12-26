# SPDX-License-Identifier: MIT
"""Pruebas del parser CSV robusto, resolucion por set/numero y orden numerico."""

from __future__ import annotations

import os
import re
import unittest
from pathlib import Path

from tests.helpers import DbTestCase

from app import catalog, collection_ops, groups, lists, transfer

CID = "11111111-1111-4111-8111-111111111111"
CID_JA = "11111111-1111-4111-8111-111111111112"


def card(**kwargs) -> dict:
    base = {
        "id": "aaaaaaaa-0000-4000-8000-000000000001",
        "oracle_id": "bbbbbbbb-0000-4000-8000-000000000001",
        "name": "Carta de prueba",
        "set": "tst",
        "set_name": "Test Set",
        "set_type": "expansion",
        "collector_number": "1",
        "rarity": "common",
        "layout": "normal",
        "lang": "en",
        "finishes": ["nonfoil", "foil"],
        "promo": False,
        "promo_types": [],
        "digital": False,
        "prices": {},
    }
    base.update(kwargs)
    return base


def format_number(value) -> str:
    """Misma logica que formatCollectorNumber de web/app.js."""
    text = str(value or "").strip()
    if not text:
        return ""
    match = re.match(r"^(\d+)(.*)$", text)
    if not match:
        return text
    return match.group(1).zfill(3) + match.group(2)


class TestParser(unittest.TestCase):
    def test_coma(self):
        text = f"scryfall_id,finish,language,quantity\n{CID},nonfoil,en,1\n"
        rows, errors = transfer.parse_csv_rows(text)
        self.assertEqual(errors, [])
        self.assertEqual(rows[0]["scryfall_id"], CID)

    def test_punto_y_coma(self):
        text = f"scryfall_id;finish;language;quantity\n{CID};foil;en;2\n"
        rows, errors = transfer.parse_csv_rows(text)
        self.assertEqual(errors, [])
        self.assertEqual(rows[0]["finish"], "foil")
        self.assertEqual(rows[0]["quantity"], "2")

    def test_tabulador(self):
        text = f"scryfall_id\tfinish\tlanguage\tquantity\n{CID}\tnonfoil\ten\t1\n"
        rows, errors = transfer.parse_csv_rows(text)
        self.assertEqual(errors, [])
        self.assertEqual(rows[0]["scryfall_id"], CID)

    def test_bom_y_cabeceras_manabox(self):
        text = (
            "\ufeffScryfall ID,Foil,Language,Quantity,Set code,Collector number,Name,"
            "Condition,Purchase price,Purchase price currency\n"
            f"{CID},normal,en,1,fin,216,Cid,near_mint,7.27,EUR\n"
        )
        rows, errors = transfer.parse_csv_rows(text)
        self.assertEqual(errors, [])
        row = rows[0]
        self.assertEqual(row["scryfall_id"], CID)
        self.assertEqual(row["finish"], "normal")
        self.assertEqual(row["set_code"], "fin")
        self.assertEqual(row["collector_number"], "216")
        self.assertEqual(row["currency"], "EUR")

    def test_cabecera_desconocida_da_error_claro(self):
        rows, errors = transfer.parse_csv_rows(
            "foo,bar\n1,2\n", required_any={"scryfall_id", "set_code"}
        )
        self.assertEqual(rows, [])
        self.assertIn("Formato no reconocido", errors[0])
        self.assertIn("foo", errors[0])

    def test_ignoradas_no_exige_cabeceras_de_carta(self):
        text = "group_key,finish,reason\nfin|216|abc,nonfoil,no me interesa\n"
        rows, errors = transfer.parse_csv_rows(
            text, required_any={"group_key", "scryfall_id", "set_code"}
        )
        self.assertEqual(errors, [])
        self.assertEqual(rows[0]["group_key"], "fin|216|abc")


class TestResolution(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()

    def test_fallback_set_numero_idioma(self):
        # Sin scryfall_id: se resuelve por set + número + idioma (ja).
        text = "set_code,collector_number,language,finish,quantity\nfin,216,ja,nonfoil,1\n"
        stats = transfer.import_collection_csv(self.conn, text, mode="merge")
        self.assertEqual(stats["imported"], 1)
        self.assertEqual(stats["errors"], [])
        vid = self.conn.execute(
            "SELECT id FROM variants WHERE scryfall_id=? AND finish='nonfoil' AND language='ja'",
            (CID_JA,),
        ).fetchone()
        self.assertIsNotNone(vid)

    def test_desconocida_da_error_claro(self):
        text = "set_code,collector_number,finish,quantity\nfin,99999,nonfoil,1\n"
        stats = transfer.import_collection_csv(self.conn, text, mode="merge")
        self.assertEqual(stats["imported"], 0)
        self.assertIn("no encontrada", stats["errors"][0])

    def test_ambigua_sin_idioma_ni_nombre(self):
        catalog.upsert_printing(
            self.conn, card(id="cccccccc-0000-4000-8000-000000000001", set="tst",
                            collector_number="1", lang="en")
        )
        catalog.upsert_printing(
            self.conn, card(id="cccccccc-0000-4000-8000-000000000002", set="tst",
                            collector_number="1", lang="ja")
        )
        sid, error = transfer._resolve_scryfall_id(
            self.conn, {"set_code": "tst", "collector_number": "1", "language": "fr"}
        )
        self.assertIsNone(sid)
        self.assertIn("ambigua", error)

    def test_ambigua_se_resuelve_por_nombre(self):
        catalog.upsert_printing(
            self.conn, card(id="cccccccc-0000-4000-8000-000000000003", set="tst",
                            collector_number="2", lang="en", name="Alfa")
        )
        catalog.upsert_printing(
            self.conn, card(id="cccccccc-0000-4000-8000-000000000004", set="tst",
                            collector_number="2", lang="ja", name="Beta")
        )
        sid, error = transfer._resolve_scryfall_id(
            self.conn, {"set_code": "tst", "collector_number": "2", "language": "fr",
                        "name": "Beta"}
        )
        self.assertEqual(sid, "cccccccc-0000-4000-8000-000000000004")
        self.assertIsNone(error)


class TestErrorCount(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()

    def test_error_count_mayor_que_la_muestra(self):
        lines = ["scryfall_id,finish,language,quantity"]
        for i in range(60):
            lines.append(f"no-existe-{i},nonfoil,en,1")
        stats = transfer.import_collection_csv(self.conn, "\n".join(lines), mode="merge")
        self.assertEqual(stats["imported"], 0)
        self.assertEqual(stats["skipped"], 60)
        self.assertEqual(stats["error_count"], 60)
        self.assertEqual(len(stats["errors"]), 50)

    def test_formato_invalido_no_genera_94_errores(self):
        text = "columna1,columna2\n" + "\n".join(f"a{i},b{i}" for i in range(94))
        stats = transfer.import_collection_csv(self.conn, text, mode="merge")
        self.assertEqual(stats["imported"], 0)
        self.assertEqual(stats["rows"], 0)
        self.assertEqual(len(stats["errors"]), 1)
        self.assertIn("Formato no reconocido", stats["errors"][0])


class TestOrder(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()
        numbers = ["1", "7", "17", "172", "1F", "551f"]
        for index, number in enumerate(numbers):
            catalog.upsert_printing(
                self.conn,
                card(
                    id=f"dddddddd-0000-4000-8000-00000000000{index}",
                    oracle_id=f"eeeeeeee-0000-4000-8000-00000000000{index}",
                    name=f"Orden {number}",
                    set="fin",
                    collector_number=number,
                ),
            )
            vid = collection_ops.resolve_variant(
                self.conn, f"dddddddd-0000-4000-8000-00000000000{index}", "nonfoil", "en"
            )
            collection_ops.add_to_collection(self.conn, vid, 1)

    def test_orden_numerico_por_set(self):
        data = groups.collection_groups(self.conn, q="Orden", sort="set", per_page=50)
        numbers = [i["collector_number"] for i in data["items"]]
        self.assertEqual(numbers, ["1", "1F", "7", "17", "172", "551f"])

    def test_orden_numerico_por_nombre(self):
        data = groups.collection_groups(self.conn, q="Orden", sort="name", per_page=50)
        # El nombre "Orden 1" < "Orden 17" < "Orden 172" < "Orden 1F"...
        numbers = [i["collector_number"] for i in data["items"]]
        self.assertEqual(numbers, ["1", "17", "172", "1F", "551f", "7"])

    def test_collector_number_sort_se_guarda(self):
        row = self.conn.execute(
            "SELECT collector_number_sort FROM printings WHERE collector_number='551f'"
        ).fetchone()
        self.assertEqual(row["collector_number_sort"], 551)


class TestFFFilter(DbTestCase):
    NON_FF = "ffffffff-1111-4111-8111-0000000000ff"

    def setUp(self):
        super().setUp()
        self.prepare()
        catalog.upsert_printing(
            self.conn,
            card(
                id=self.NON_FF,
                oracle_id="ffffffff-2222-4222-8222-0000000000ff",
                name="Grizzly Bears",
                set="mkm",
                set_name="Murders at Karlov Manor",
                collector_number="1",
            ),
        )

    def test_mixta_importa_solo_ff(self):
        text = (
            "scryfall_id,finish,language,quantity\n"
            f"{CID_JA},nonfoil,ja,1\n"
            f"{self.NON_FF},nonfoil,en,1\n"
        )
        stats = transfer.import_collection_csv(self.conn, text, mode="merge")
        self.assertEqual(stats["imported"], 1)
        self.assertEqual(stats["rejected_not_ff"], 1)
        self.assertEqual(stats["skipped"], 0)
        self.assertEqual(stats["error_count"], 0)

    def test_solo_no_ff_no_importa_nada(self):
        text = f"scryfall_id,finish,language,quantity\n{self.NON_FF},nonfoil,en,1\n"
        stats = transfer.import_collection_csv(self.conn, text, mode="merge")
        self.assertEqual(stats["imported"], 0)
        self.assertEqual(stats["rejected_not_ff"], 1)
        self.assertEqual(stats["error_count"], 0)

    def test_no_ff_en_lista_no_toca_la_lista(self):
        text = f"list_name,scryfall_id,finish,language,quantity\nPre,{self.NON_FF},nonfoil,en,1\n"
        stats = transfer.import_list_items_csv(self.conn, text, override_list="Pre", mode="merge")
        self.assertEqual(stats["imported"], 0)
        self.assertEqual(stats["rejected_not_ff"], 1)
        self.assertEqual(lists.list_lists(self.conn), [])

    def test_ff_fuera_del_catalogo_da_mensaje_claro(self):
        text = (
            "scryfall_id,finish,language,quantity\n"
            "00000000-0000-4000-8000-000000000000,nonfoil,en,1\n"
        )
        stats = transfer.import_collection_csv(self.conn, text, mode="merge")
        self.assertEqual(stats["imported"], 0)
        self.assertEqual(stats["rejected_not_ff"], 0)
        self.assertIn("no consta en el catálogo FF actual", stats["errors"][0])


class TestOtrosGestores(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()

    def test_moxfield(self):
        text = "Name,Set,Collector Number,Foil,Language,Quantity,Condition\nCid,fin,216,normal,en,1,Near Mint\n"
        rows, errors = transfer.parse_csv_rows(text)
        self.assertEqual(errors, [])
        self.assertEqual(rows[0]["set_code"], "fin")
        self.assertEqual(rows[0]["collector_number"], "216")
        self.assertEqual(rows[0]["finish"], "normal")

    def test_archidekt(self):
        text = "Card,Set Code,Collector #,Finish,Lang,Count\nCid,fin,216,foil,en,1\n"
        rows, errors = transfer.parse_csv_rows(text)
        self.assertEqual(errors, [])
        self.assertEqual(rows[0]["collector_number"], "216")
        self.assertEqual(rows[0]["language"], "en")

    def test_cardmarket_punto_y_coma_con_decimales(self):
        text = (
            "Name;Edition;Number;Foil;Language;Quantity;Price;Currency\n"
            "Cid;fin;216;normal;en;1;7,27;EUR\n"
        )
        rows, errors = transfer.parse_csv_rows(text)
        self.assertEqual(errors, [])
        self.assertEqual(rows[0]["purchase_price"], "7,27")
        self.assertEqual(rows[0]["currency"], "EUR")

    def test_deckbox(self):
        text = "Name,Set,Number,Count,Condition,Language\nCid,fin,216,1,Near Mint,English\n"
        rows, errors = transfer.parse_csv_rows(text)
        self.assertEqual(errors, [])
        self.assertEqual(rows[0]["quantity"], "1")

    def test_id_uuid_se_usa_como_scryfall(self):
        text = f"id,name,finish,language,quantity\n{CID_JA},Cid,nonfoil,ja,1\n"
        stats = transfer.import_collection_csv(self.conn, text, mode="merge")
        self.assertEqual(stats["imported"], 1)
        self.assertEqual(stats["error_count"], 0)


class TestPreReleaseReal(DbTestCase):
    CSV = Path(os.environ["FFMTG_TEST_CSV"]) if os.environ.get("FFMTG_TEST_CSV") else None

    def test_parser_del_csv_real(self):
        if not self.CSV or not self.CSV.exists():
            self.skipTest("Pre Release.csv no disponible (FFMTG_TEST_CSV)")
        text = self.CSV.read_text(encoding="utf-8-sig")
        rows, errors = transfer.parse_csv_rows(text)
        self.assertEqual(errors, [])
        self.assertEqual(len(rows), 94)
        self.assertEqual(rows[0]["set_code"], "PFIN")
        self.assertTrue(rows[0]["scryfall_id"])

    def test_94_filas_sinteticas_a_lista(self):
        # Mismo volumen que el CSV real, con cartas del catálogo de prueba.
        for i in range(94):
            catalog.upsert_printing(
                self.conn,
                card(
                    id=f"99999999-0000-4000-8000-{i:012d}",
                    oracle_id=f"88888888-0000-4000-8000-{i:012d}",
                    name=f"Pre {i}",
                    set="fin",
                    collector_number=str(i + 1),
                ),
            )
        lines = ["list_name,scryfall_id,finish,language,quantity"]
        for i in range(94):
            lines.append(f"Pre,99999999-0000-4000-8000-{i:012d},nonfoil,en,1")
        before = self.conn.execute(
            "SELECT COUNT(*) AS n, SUM(quantity) AS u FROM collection_items"
        ).fetchone()
        stats = transfer.import_list_items_csv(
            self.conn, "\n".join(lines), override_list="Pre", mode="merge"
        )
        self.assertEqual(stats["imported"], 94)
        self.assertEqual(stats["units"], 94)
        self.assertEqual(stats["skipped"], 0)
        self.assertEqual(stats["errors"], [])
        after = self.conn.execute(
            "SELECT COUNT(*) AS n, SUM(quantity) AS u FROM collection_items"
        ).fetchone()
        self.assertEqual((before["n"], before["u"]), (after["n"], after["u"]))


class TestNormalAlias(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()

    def test_manabox_normal_se_importa_como_nonfoil(self):
        text = f"scryfall_id,finish,language,quantity\n{CID_JA},normal,ja,1\n"
        stats = transfer.import_collection_csv(self.conn, text, mode="merge")
        self.assertEqual(stats["imported"], 1)
        self.assertEqual(stats["error_count"], 0)
        row = self.conn.execute(
            "SELECT finish FROM variants WHERE scryfall_id=? AND language='ja' AND finish='nonfoil'",
            (CID_JA,),
        ).fetchone()
        self.assertIsNotNone(row)

    def test_alias_non_foil_y_regular(self):
        for alias in ("non foil", "regular", "NF", "false"):
            text = f"scryfall_id,finish,language,quantity\n{CID_JA},{alias},ja,1\n"
            stats = transfer.import_collection_csv(self.conn, text, mode="merge")
            self.assertEqual(stats["error_count"], 0, alias)
            self.assertIn(stats["imported"] + stats["duplicates"], (0, 1), alias)

    def test_foil_true_y_1(self):
        for alias in ("true", "1", "yes"):
            text = f"scryfall_id,finish,language,quantity\n{CID_JA},{alias},ja,1\n"
            stats = transfer.import_collection_csv(self.conn, text, mode="merge")
            self.assertEqual(stats["error_count"], 0, alias)

    def test_acabado_invalido_sigue_dando_error(self):
        text = f"scryfall_id,finish,language,quantity\n{CID_JA},holo,ja,1\n"
        stats = transfer.import_collection_csv(self.conn, text, mode="merge")
        self.assertEqual(stats["imported"], 0)
        self.assertEqual(stats["error_count"], 1)
        self.assertIn("acabado no válido", stats["errors"][0])


class TestFormatCollectorNumber(unittest.TestCase):
    def test_casos(self):
        self.assertEqual(format_number("7"), "007")
        self.assertEqual(format_number("17"), "017")
        self.assertEqual(format_number("172"), "172")
        self.assertEqual(format_number("1"), "001")
        self.assertEqual(format_number("1F"), "001F")
        self.assertEqual(format_number("551f"), "551f")
        self.assertEqual(format_number("2025-11"), "2025-11")
        self.assertEqual(format_number("J2"), "J2")
        self.assertEqual(format_number(""), "")

    def test_la_ui_usa_la_funcion_comun(self):
        from tests.helpers import ROOT

        js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("function formatCollectorNumber", js)
        self.assertIn("padStart(3", js)
        # No debe quedar ningun collector_number crudo en las plantillas.
        self.assertNotIn("#${esc(it.collector_number)}", js)
        self.assertNotIn("#${esc(a.collector_number", js)


if __name__ == "__main__":
    unittest.main()
