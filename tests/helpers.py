# SPDX-License-Identifier: MIT
"""Utilidades comunes de las pruebas (BD temporal y fixtures)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import artcards, catalog, config, db, importer  # noqa: E402

FIXTURES = ROOT / "fixtures"


def load_fixture_cards() -> list[dict]:
    return json.loads((FIXTURES / "scryfall_cards.json").read_text(encoding="utf-8"))


@contextmanager
def aislar_settings():
    """Usa un config/settings.json temporal para no tocar el real."""
    old = os.environ.get("FFMTG_SETTINGS_FILE")
    with tempfile.TemporaryDirectory(prefix="ffmtg-settings-") as tmp:
        os.environ["FFMTG_SETTINGS_FILE"] = str(Path(tmp) / "settings.json")
        try:
            yield Path(tmp) / "settings.json"
        finally:
            if old is None:
                os.environ.pop("FFMTG_SETTINGS_FILE", None)
            else:
                os.environ["FFMTG_SETTINGS_FILE"] = old


class DbTestCase(unittest.TestCase):
    """BD SQLite en un directorio temporal: nunca toca los datos reales."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="ffmtg-test-")
        self._old_data_dir = os.environ.get("FFMTG_DATA_DIR")
        os.environ["FFMTG_DATA_DIR"] = self._tmp.name
        self.conn = db.connect(Path(self._tmp.name) / "test.db")
        db.init_db(self.conn)
        catalog.seed_inclusion(self.conn)

    def tearDown(self) -> None:
        self.conn.close()
        if self._old_data_dir is None:
            os.environ.pop("FFMTG_DATA_DIR", None)
        else:
            os.environ["FFMTG_DATA_DIR"] = self._old_data_dir
        self._tmp.cleanup()

    # -- helpers -----------------------------------------------------------
    def load_catalog(self, cards: list[dict] | None = None) -> None:
        """Carga las cartas y aplica la misma clasificacion que el sincronizador."""
        cards = cards if cards is not None else load_fixture_cards()
        included = set(catalog.included_sets(self.conn))
        pending = set(catalog.pending_sets(self.conn))
        for card in cards:
            if card["set"] in included:
                catalog.upsert_printing(self.conn, card, inclusion_source="set")
                continue
            catalog.upsert_printing(self.conn, card)
            status, reason, source = catalog.classify(card, included, pending)
            if status == "included":
                catalog.record_card_inclusion(
                    self.conn, card["id"], "included", reason, source
                )
                catalog.upsert_printing(self.conn, card, inclusion_source="promo_types")

    def import_fixture(self, name: str = "manabox_sample.csv") -> dict:
        return importer.import_csv(self.conn, FIXTURES / name)

    def backup(self, reason: str = "test", keep: int | None = None):
        """Copia la BD de este test (no la del proyecto)."""
        from app import backup as backup_module

        return backup_module.backup_database(
            reason=reason, keep=keep, db_path=db.database_path(self.conn)
        )

    def prepare(self) -> dict:
        """Catalogo + importacion + deteccion de art cards."""
        self.load_catalog()
        stats = self.import_fixture()
        artcards.flag_artcard_ownership(self.conn)
        return stats


class FakeScryfall:
    """Cliente falso: mismas llamadas que ScryfallClient, sin red."""

    def __init__(self, cards: list[dict] | None = None):
        self.cards = cards if cards is not None else load_fixture_cards()
        self.calls: list[str] = []

    def sets(self) -> list[dict]:
        self.calls.append("/sets")
        codes = sorted({c["set"] for c in self.cards})
        return [
            {
                "id": f"set-{code}",
                "code": code,
                "name": code.upper(),
                "set_type": "expansion",
                "released_at": "2025-06-13",
                "card_count": len([c for c in self.cards if c["set"] == code]),
                "digital": False,
            }
            for code in codes
        ]

    def search(self, query: str, **kwargs):
        self.calls.append(query)
        code = None
        if "set:" in query:
            code = query.split("set:", 1)[1].split()[0].strip("()")
        cards = [c for c in self.cards if code is None or c["set"] == code]
        page_cb = kwargs.get("page_cb")
        if page_cb:
            page_cb(1, len(cards), len(cards))
        for card in cards:
            yield card

    def card(self, scryfall_id: str) -> dict:
        self.calls.append(f"/cards/{scryfall_id}")
        for card in self.cards:
            if card["id"] == scryfall_id:
                return card
        raise KeyError(scryfall_id)
