# SPDX-License-Identifier: MIT
"""Clave logica de variante: Scryfall ID + acabado + idioma.

Regla del proyecto: NUNCA se compara una carta solo por nombre. Dos cartas con
el mismo nombre pueden ser impresiones distintas (set, numero de coleccionista,
arte) y, dentro de la misma impresion, el acabado (nonfoil/foil/etched) y el
idioma son variantes independientes con precio y existencia propios.
"""

from __future__ import annotations

#: Acabados canonicos que usa la app.
FINISHES = ("nonfoil", "foil", "etched")

_FINISH_ALIASES = {
    "normal": "nonfoil",
    "nonfoil": "nonfoil",
    "non foil": "nonfoil",
    "non-foil": "nonfoil",
    "nonfoil ": "nonfoil",
    "nofoil": "nonfoil",
    "regular": "nonfoil",
    "nf": "nonfoil",
    "false": "nonfoil",
    "0": "nonfoil",
    "no": "nonfoil",
    "foil": "foil",
    "true": "foil",
    "1": "foil",
    "yes": "foil",
    "y": "foil",
    "n": "nonfoil",
    "si": "foil",
    "sí": "foil",
    "etched": "etched",
    "etched foil": "etched",
    "foil etched": "etched",
}

_LANGUAGE_ALIASES = {
    "en": "en",
    "english": "en",
    "es": "es",
    "spanish": "es",
    "de": "de",
    "german": "de",
    "fr": "fr",
    "french": "fr",
    "it": "it",
    "italian": "it",
    "ja": "ja",
    "jp": "ja",
    "japanese": "ja",
    "ko": "ko",
    "korean": "ko",
    "pt": "pt",
    "portuguese": "pt",
    "ru": "ru",
    "russian": "ru",
    "zhs": "zhs",
    "zht": "zht",
    "zh": "zhs",
    "chinese": "zhs",
    "chinese simplified": "zhs",
    "chinese traditional": "zht",
    "cs": "cs",
    "czech": "cs",
}


#: Condiciones canonicas (minusculas). Las apps usan nombres, codigos o numeros:
#: aqui se normaliza todo a una de estas.
CONDITIONS = (
    "mint",
    "near_mint",
    "excellent",
    "good",
    "lightly_played",
    "moderately_played",
    "heavily_played",
    "played",
    "poor",
    "damaged",
)

_CONDITION_ALIASES = {
    "near mint": "near_mint",
    "near_mint": "near_mint",
    "nearmint": "near_mint",
    "nm": "near_mint",
    "mt": "mint",
    "mint": "mint",
    "ex": "excellent",
    "excellent": "excellent",
    "good": "good",
    "gd": "good",
    "light played": "lightly_played",
    "lightly played": "lightly_played",
    "lightly_played": "lightly_played",
    "light_played": "lightly_played",
    "lp": "lightly_played",
    "moderately played": "moderately_played",
    "moderately_played": "moderately_played",
    "mp": "moderately_played",
    "heavily played": "heavily_played",
    "heavily_played": "heavily_played",
    "hp": "heavily_played",
    "played": "played",
    "pl": "played",
    "poor": "poor",
    "po": "poor",
    "damaged": "damaged",
    "d": "damaged",
}

#: Nombres en ingles (Moxfield, Deckbox, Cardmarket listado).
CONDITION_ENGLISH = {
    "mint": "Near Mint",
    "near_mint": "Near Mint",
    "excellent": "Lightly Played",
    "good": "Moderately Played",
    "lightly_played": "Lightly Played",
    "moderately_played": "Moderately Played",
    "heavily_played": "Heavily Played",
    "played": "Heavily Played",
    "poor": "Damaged",
    "damaged": "Damaged",
}

#: Codigos cortos (Archidekt).
CONDITION_SHORT = {
    "mint": "NM",
    "near_mint": "NM",
    "excellent": "LP",
    "good": "MP",
    "lightly_played": "LP",
    "moderately_played": "MP",
    "heavily_played": "HP",
    "played": "HP",
    "poor": "D",
    "damaged": "D",
}

#: Codigos de Cardmarket (MT/NM/EX/GD/LP/PL/PO).
CONDITION_CARDMARKET = {
    "mint": "MT",
    "near_mint": "NM",
    "excellent": "EX",
    "good": "GD",
    "lightly_played": "LP",
    "moderately_played": "LP",
    "heavily_played": "PL",
    "played": "PL",
    "poor": "PO",
    "damaged": "PO",
}

#: Nombres en ingles de los idiomas (Moxfield, Archidekt, Deckbox).
LANGUAGE_ENGLISH = {
    "en": "English",
    "es": "Spanish",
    "de": "German",
    "fr": "French",
    "it": "Italian",
    "ja": "Japanese",
    "ko": "Korean",
    "pt": "Portuguese",
    "ru": "Russian",
    "cs": "Czech",
    "zhs": "Chinese Simplified",
    "zht": "Chinese Traditional",
    "he": "Hebrew",
    "la": "Latin",
    "sa": "Sanskrit",
    "ar": "Arabic",
}

#: idLanguage de Cardmarket -> codigo ISO.
CARDMARKET_LANGUAGES = {
    1: "en", 2: "fr", 3: "de", 4: "es", 5: "it", 6: "cs",
    7: "ja", 8: "pt", 9: "ru", 10: "ko", 11: "zht",
}


def normalize_condition(value: str | None) -> str:
    """'Near Mint' / 'LP' / 'EX' -> condicion canonica. Vacio -> near_mint."""
    key = (value or "").strip().lower()
    if not key:
        return "near_mint"
    if key in _CONDITION_ALIASES:
        return _CONDITION_ALIASES[key]
    text = key.replace("_", " ")
    if text in _CONDITION_ALIASES:
        return _CONDITION_ALIASES[text]
    raise ValueError(f"Condición desconocida: {value!r}")


def condition_english(value: str | None) -> str:
    try:
        key = normalize_condition(value)
    except ValueError:
        key = "near_mint"
    return CONDITION_ENGLISH.get(key, "Near Mint")


def condition_short(value: str | None) -> str:
    try:
        key = normalize_condition(value)
    except ValueError:
        key = "near_mint"
    return CONDITION_SHORT.get(key, "NM")


def condition_cardmarket(value: str | None) -> str:
    try:
        key = normalize_condition(value)
    except ValueError:
        key = "near_mint"
    return CONDITION_CARDMARKET.get(key, "NM")


def language_english(value: str | None) -> str:
    key = normalize_language(value)
    return LANGUAGE_ENGLISH.get(key, key.upper())


def normalize_finish(value: str | None) -> str:
    """'normal' (ManaBox) -> 'nonfoil'. Lanza ValueError si no se reconoce."""
    key = (value or "").strip().lower()
    if key not in _FINISH_ALIASES:
        raise ValueError(f"Acabado desconocido: {value!r}")
    return _FINISH_ALIASES[key]


def normalize_language(value: str | None) -> str:
    """Codigo de idioma ISO-639-1 en minusculas. 'jp' -> 'ja'."""
    key = (value or "en").strip().lower()
    return _LANGUAGE_ALIASES.get(key, key or "en")


def variant_key(scryfall_id: str, finish: str, language: str) -> str:
    """Clave logica estable de una variante."""
    if not scryfall_id:
        raise ValueError("variant_key necesita un Scryfall ID")
    return f"{scryfall_id.strip()}|{normalize_finish(finish)}|{normalize_language(language)}"


def finishes_from_scryfall(card: dict) -> list[str]:
    """Acabados disponibles segun el objeto de carta de Scryfall."""
    raw = card.get("finishes")
    if not raw:
        # Cartas antiguas: Scryfall expone nonfoil/foil como booleanos.
        raw = []
        if card.get("nonfoil"):
            raw.append("nonfoil")
        if card.get("foil"):
            raw.append("foil")
    out: list[str] = []
    for item in raw:
        try:
            finish = normalize_finish(item)
        except ValueError:
            continue
        if finish not in out:
            out.append(finish)
    return out or ["nonfoil"]


def price_for_finish(prices: dict | None, finish: str) -> float | None:
    """Precio Cardmarket EUR del acabado indicado, o None (N/D)."""
    if not prices:
        return None
    key = {"nonfoil": "eur", "foil": "eur_foil", "etched": "eur_etched"}.get(finish)
    if not key:
        return None
    value = prices.get(key)
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
