# SPDX-License-Identifier: MIT
"""Pruebas del cliente de Scryfall: parametros, rate limit y reintentos.

Sin red: se inyecta un `fetch` falso, un `sleeper` falso y un reloj falso, asi
que las pruebas son instantaneas y deterministas.
"""

from __future__ import annotations

import json
import unittest
import urllib.parse

from tests.helpers import ROOT  # noqa: F401  (ajusta sys.path)

from app.scryfall import (
    CARD_MIN_INTERVAL,
    SEARCH_MIN_INTERVAL,
    ScryfallClient,
    ScryfallError,
    ScryfallNotFound,
    ScryfallRateLimited,
    build_search_url,
)


class FakeTime:
    """Reloj + sleeper simulados: dormir avanza el reloj."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def page(cards=None, total=None, has_more=False, next_page=None):
    return {
        "object": "list",
        "total_cards": total if total is not None else len(cards or []),
        "has_more": has_more,
        "next_page": next_page,
        "data": cards or [],
    }


class TestSearchUrl(unittest.TestCase):
    def test_incluye_los_tres_include_por_defecto(self):
        url = build_search_url("set:fin")
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        self.assertEqual(query["include_extras"], ["true"])
        self.assertEqual(query["include_multilingual"], ["true"])
        self.assertEqual(query["include_variations"], ["true"])
        self.assertEqual(query["unique"], ["prints"])

    def test_se_pueden_desactivar(self):
        url = build_search_url("set:fin", include_extras=False, include_variations=False)
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        self.assertNotIn("include_extras", query)
        self.assertNotIn("include_variations", query)
        self.assertEqual(query["include_multilingual"], ["true"])


class TestSearchRequests(unittest.TestCase):
    def setUp(self):
        self.time = FakeTime()
        self.urls: list[str] = []

        def fetch(url):
            self.urls.append(url)
            return page([{"id": "abc", "set": "fin"}], total=1)

        self.client = ScryfallClient(
            fetch=fetch, sleeper=self.time.sleep, clock=self.time.clock
        )

    def test_search_envia_extras_multilingual_y_variations(self):
        list(self.client.search("set:fin"))
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.urls[0]).query)
        self.assertEqual(query["include_extras"], ["true"])
        self.assertEqual(query["include_multilingual"], ["true"])
        self.assertEqual(query["include_variations"], ["true"])

    def test_paginacion_reutiliza_next_page(self):
        next_url = "https://api.scryfall.com/cards/search?q=set%3Afin&page=2"

        def fetch(url):
            self.urls.append(url)
            if len(self.urls) == 1:
                return page([{"id": "a"}], total=2, has_more=True, next_page=next_url)
            return page([{"id": "b"}], total=2)

        client = ScryfallClient(fetch=fetch, sleeper=self.time.sleep, clock=self.time.clock)
        cards = list(client.search("set:fin"))
        self.assertEqual([c["id"] for c in cards], ["a", "b"])
        self.assertEqual(self.urls[1], next_url)

    def test_page_cb_recibe_el_total(self):
        seen = []
        list(self.client.search("set:fin", page_cb=lambda p, n, t: seen.append((p, n, t))))
        self.assertEqual(seen, [(1, 1, 1)])


class TestRateLimit(unittest.TestCase):
    def setUp(self):
        self.time = FakeTime()
        self.urls: list[str] = []

        def fetch(url):
            self.urls.append(url)
            return page([{"id": "abc"}], total=1)

        self.client = ScryfallClient(
            fetch=fetch, sleeper=self.time.sleep, clock=self.time.clock
        )

    def test_intervalo_de_busqueda_es_al_menos_500ms(self):
        self.assertGreaterEqual(self.client.search_delay, 0.5)
        self.assertGreaterEqual(SEARCH_MIN_INTERVAL, 0.5)
        list(self.client.search("set:fin"))
        list(self.client.search("set:fic"))
        # La segunda busqueda debe haber esperado el intervalo completo.
        self.assertTrue(self.time.sleeps)
        self.assertGreaterEqual(max(self.time.sleeps), 0.5)

    def test_intervalo_de_carta_es_mas_agil(self):
        self.assertLess(self.client.card_delay, self.client.search_delay)
        self.assertLessEqual(self.client.card_delay, CARD_MIN_INTERVAL + 0.001)
        self.client.card("abc")
        self.client.card("def")
        self.assertTrue(self.time.sleeps)
        self.assertLess(max(self.time.sleeps), 0.5)

    def test_dos_peticiones_seguidas_esperan_el_intervalo(self):
        list(self.client.search("set:fin"))
        list(self.client.search("set:fin"))
        self.assertAlmostEqual(max(self.time.sleeps), self.client.search_delay, places=3)

    def test_429_respeta_retry_after(self):
        attempts = {"n": 0}

        def fetch(url):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise ScryfallRateLimited(url, retry_after=3.0)
            return page([{"id": "ok"}], total=1)

        client = ScryfallClient(fetch=fetch, sleeper=self.time.sleep, clock=self.time.clock)
        cards = list(client.search("set:fin"))
        self.assertEqual(cards[0]["id"], "ok")
        self.assertIn(3.0, self.time.sleeps)
        self.assertEqual(client.rate_limit_hits, 1)

    def test_429_sin_retry_after_usa_backoff(self):
        attempts = {"n": 0}

        def fetch(url):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise ScryfallRateLimited(url)
            return page([{"id": "ok"}], total=1)

        client = ScryfallClient(fetch=fetch, sleeper=self.time.sleep, clock=self.time.clock)
        list(client.search("set:fin"))
        self.assertTrue(any(s >= 2.0 for s in self.time.sleeps))

    def test_429_agota_intentos(self):
        def fetch(url):
            raise ScryfallRateLimited(url, retry_after=0.1)

        client = ScryfallClient(
            fetch=fetch, sleeper=self.time.sleep, clock=self.time.clock, max_attempts=3
        )
        with self.assertRaises(ScryfallError):
            list(client.search("set:fin"))
        self.assertEqual(client.rate_limit_hits, 3)

    def test_compatibilidad_con_delay_unico(self):
        client = ScryfallClient(delay=0.7, fetch=lambda url: page([]), sleeper=self.time.sleep)
        self.assertEqual(client.search_delay, 0.7)
        self.assertEqual(client.card_delay, 0.7)

    def test_404_se_propaga(self):
        def fetch(url):
            raise ScryfallNotFound(url)

        client = ScryfallClient(fetch=fetch, sleeper=self.time.sleep, clock=self.time.clock)
        self.assertEqual(list(client.search("set:nada")), [])

    def test_count_devuelve_total_sin_paginar(self):
        client = ScryfallClient(
            fetch=lambda url: page([], total=5948),
            sleeper=self.time.sleep,
            clock=self.time.clock,
        )
        self.assertEqual(client.count("(g:fin or g:fic)"), 5948)


class TestCollectionEndpoint(unittest.TestCase):
    """POST /cards/collection: lote maximo 75 y rate limit de 2/s."""

    def setUp(self):
        self.time = FakeTime()
        self.calls: list[tuple[str, bytes | None]] = []

        def fetch(url, data=None):
            self.calls.append((url, data))
            ids = json.loads(data)["identifiers"] if data else []
            return {
                "object": "list",
                "data": [{"id": i["id"], "prices": {"eur": "1.00"}} for i in ids],
                "not_found": [],
            }

        self.client = ScryfallClient(
            fetch=fetch, sleeper=self.time.sleep, clock=self.time.clock
        )

    def test_envia_post_con_identifiers(self):
        result = self.client.collection(["abc", "def"])
        self.assertEqual(len(result["data"]), 2)
        url, data = self.calls[0]
        self.assertIn("/cards/collection", url)
        payload = json.loads(data)
        self.assertEqual(payload["identifiers"], [{"id": "abc"}, {"id": "def"}])

    def test_rechaza_mas_de_75(self):
        with self.assertRaises(ValueError):
            self.client.collection([f"id-{i}" for i in range(76)])

    def test_respeta_el_intervalo_de_500ms(self):
        self.client.collection(["abc"])
        self.client.collection(["def"])
        self.assertGreaterEqual(max(self.time.sleeps), 0.5)

    def test_lote_vacio_no_hace_peticion(self):
        result = self.client.collection([])
        self.assertEqual(result["data"], [])
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
