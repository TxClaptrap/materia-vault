# SPDX-License-Identifier: MIT
"""Cliente minimo de la API de Scryfall (solo biblioteca estandar).

Politica de uso responsable, segun la documentacion oficial:

  * ``GET /cards/search``  -> **2 peticiones/segundo (500 ms)**.
    https://scryfall.com/docs/api/cards/search
  * Resto de endpoints (``/cards/:id``, ``/sets``...) -> 10 peticiones/segundo.
  * ``User-Agent`` identificable obligatorio.
  * En 429 se respeta ``Retry-After`` si viene; si no, backoff exponencial.

Ademas, ``/cards/search`` trae tres interruptores que por defecto estan a
``false`` y que aqui se activan SIEMPRE para no perder material:

  * ``include_extras``      -> tokens, emblemas, planes, art series...
  * ``include_multilingual``-> todas las impresiones en todos los idiomas
  * ``include_variations``  -> variantes raras (Hairy Runesword y similares)
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://api.scryfall.com"

#: Intervalo minimo documentado para /cards/search (2/s con margen).
SEARCH_MIN_INTERVAL = 0.55
#: Intervalo para el resto de endpoints (10/s con margen).
CARD_MIN_INTERVAL = 0.12
#: /cards/collection tambien es 2/s, pero con 75 IDs por POST conviene ir mas
#: despacio para no encadenar 429 (comprobado en real).
COLLECTION_MIN_INTERVAL = 1.0


class ScryfallError(RuntimeError):
    """Error de red o de la API."""


class ScryfallNotFound(ScryfallError):
    """404: la busqueda no devuelve resultados o la carta no existe."""


class ScryfallRateLimited(ScryfallError):
    """429: demasiadas peticiones. Puede traer Retry-After."""

    def __init__(self, url: str, retry_after: float | None = None) -> None:
        super().__init__(f"429 Too Many Requests: {url}")
        self.url = url
        self.retry_after = retry_after


class ScryfallHTTPError(ScryfallError):
    """Otro codigo HTTP de error."""

    def __init__(self, url: str, status: int) -> None:
        super().__init__(f"HTTP {status}: {url}")
        self.url = url
        self.status = status


def is_search_url(url: str) -> bool:
    return "/cards/search" in url


def is_slow_url(url: str) -> bool:
    """Endpoints con rate limit de 2/s (500 ms)."""
    return "/cards/search" in url or "/cards/collection" in url


def build_search_url(
    query: str,
    unique: str = "prints",
    include_multilingual: bool = True,
    include_extras: bool = True,
    include_variations: bool = True,
) -> str:
    """URL de /cards/search con los tres include_* activados por defecto."""
    params = {"q": query, "unique": unique}
    if include_multilingual:
        params["include_multilingual"] = "true"
    if include_extras:
        params["include_extras"] = "true"
    if include_variations:
        params["include_variations"] = "true"
    return f"{BASE}/cards/search?{urllib.parse.urlencode(params)}"


class ScryfallClient:
    def __init__(
        self,
        user_agent: str = "ff-mtg/0.2",
        delay: float | None = None,
        timeout: int = 30,
        fetch=None,
        sleeper=time.sleep,
        clock=time.monotonic,
        search_delay: float | None = None,
        card_delay: float | None = None,
        collection_delay: float | None = None,
        max_attempts: int = 5,
    ) -> None:
        self.user_agent = user_agent
        self.timeout = timeout
        self._fetch = fetch or self._http_fetch
        self._sleep = sleeper
        self._clock = clock
        self.max_attempts = max(1, int(max_attempts))

        # `delay` se mantiene por compatibilidad: fija ambos intervalos.
        if delay is not None:
            search_delay = delay if search_delay is None else search_delay
            card_delay = delay if card_delay is None else card_delay
        self.search_delay = max(0.0, float(search_delay if search_delay is not None else SEARCH_MIN_INTERVAL))
        self.card_delay = max(0.0, float(card_delay if card_delay is not None else CARD_MIN_INTERVAL))
        self.collection_delay = max(
            0.0,
            float(collection_delay if collection_delay is not None else COLLECTION_MIN_INTERVAL),
        )

        self._last_request_at: float | None = None
        self.requests = 0
        self.rate_limit_hits = 0
        self.sleeps: list[float] = []

    # -- transporte --------------------------------------------------------
    def _http_fetch(self, url: str, data: bytes | None = None) -> dict:
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise ScryfallNotFound(url) from exc
            if exc.code == 429:
                retry_after = None
                try:
                    raw = exc.headers.get("Retry-After") if exc.headers else None
                    if raw is not None:
                        retry_after = float(raw)
                except (TypeError, ValueError):
                    retry_after = None
                raise ScryfallRateLimited(url, retry_after=retry_after) from exc
            raise ScryfallHTTPError(url, exc.code) from exc

    def interval_for(self, url: str) -> float:
        """Intervalo minimo entre peticiones para esa URL."""
        if "/cards/collection" in url:
            return self.collection_delay
        return self.search_delay if is_slow_url(url) else self.card_delay

    def _throttle(self, url: str) -> None:
        """Duerme lo necesario para respetar el intervalo del endpoint."""
        interval = self.interval_for(url)
        if interval <= 0:
            return
        now = self._clock()
        if self._last_request_at is not None:
            wait = interval - (now - self._last_request_at)
            if wait > 0:
                self._sleep(wait)
                self.sleeps.append(wait)
                now = self._clock()
        self._last_request_at = now

    def _get(self, url: str, data: bytes | None = None) -> dict:
        last: Exception | None = None
        for attempt in range(self.max_attempts):
            try:
                self._throttle(url)
                result = self._fetch(url) if data is None else self._fetch(url, data)
                self.requests += 1
                return result
            except ScryfallNotFound:
                raise
            except ScryfallRateLimited as exc:
                self.rate_limit_hits += 1
                last = exc
                wait = exc.retry_after if exc.retry_after is not None else min(30.0, 2.0 * (2**attempt))
                wait = min(max(0.0, wait), 60.0)  # tope: no dormir 5 minutos
                self._sleep(wait)
                self.sleeps.append(wait)
                continue
            except Exception as exc:  # red, 5xx, JSON roto...
                last = exc
                if attempt == self.max_attempts - 1:
                    break
                wait = min(30.0, 1.5 * (2**attempt))
                self._sleep(wait)
                self.sleeps.append(wait)
        raise ScryfallError(f"No se pudo consultar {url}: {last}") from last

    # -- endpoints ---------------------------------------------------------
    def sets(self) -> list[dict]:
        return self._get(f"{BASE}/sets").get("data", [])

    def card(self, scryfall_id: str) -> dict:
        return self._get(f"{BASE}/cards/{urllib.parse.quote(scryfall_id)}")

    def collection(self, identifiers: list[str], batch_size: int = 75) -> dict:
        """POST /cards/collection (maximo 75 IDs por peticion, rate limit 2/s).

        Devuelve el objeto tal cual: `data` con las cartas y `not_found` con los
        identificadores que Scryfall no conoce.
        """
        if not identifiers:
            return {"data": [], "not_found": []}
        if len(identifiers) > batch_size:
            raise ValueError(
                f"/cards/collection admite como maximo {batch_size} IDs por peticion"
            )
        payload = json.dumps({"identifiers": [{"id": i} for i in identifiers]}).encode("utf-8")
        return self._get(f"{BASE}/cards/collection", data=payload)

    def search(
        self,
        query: str,
        unique: str = "prints",
        include_multilingual: bool = True,
        include_extras: bool = True,
        include_variations: bool = True,
        max_pages: int | None = None,
        page_cb=None,
    ):
        """Itera cartas de una busqueda, paginando.

        ``page_cb(pagina, tamano, total_cards)`` se llama tras cada pagina.
        """
        url = build_search_url(
            query,
            unique=unique,
            include_multilingual=include_multilingual,
            include_extras=include_extras,
            include_variations=include_variations,
        )
        pages = 0
        while url:
            try:
                data = self._get(url)
            except ScryfallNotFound:
                return
            total = data.get("total_cards")
            for card in data.get("data", []):
                yield card
            pages += 1
            if page_cb:
                page_cb(pages, len(data.get("data", [])), total)
            if not data.get("has_more"):
                return
            if max_pages is not None and pages >= max_pages:
                return
            url = data.get("next_page")

    def count(self, query: str, **kwargs) -> int:
        """Total de resultados de una busqueda (1 sola peticion)."""
        url = build_search_url(query, **kwargs)
        try:
            return int(self._get(url).get("total_cards") or 0)
        except ScryfallNotFound:
            return 0
