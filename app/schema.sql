-- Esquema de la base de datos local de ff-mtg (SQLite).
-- Principios:
--   * Una IMPRESION = un Scryfall ID (incluye idioma: cada idioma tiene su ID).
--   * Una VARIANTE = impresion + acabado + idioma (clave logica unica).
--   * La CANTIDAD y la CONDICION viven en collection_items, nunca en la variante.
--   * Las ART CARDS no son propiedad: viven en artcard_review hasta confirmacion.
--   * La inclusion en el catalogo es auditable (catalog_inclusion: motivo + fuente).

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- --------------------------------------------------------------------------
-- Sets de Scryfall (cache de /sets)
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sets (
    code             TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    set_type         TEXT,
    released_at      TEXT,
    card_count       INTEGER,
    digital          INTEGER NOT NULL DEFAULT 0,
    icon_svg_uri     TEXT,
    parent_set_code  TEXT,
    scryfall_set_id  TEXT,
    synced_at        TEXT
);

-- --------------------------------------------------------------------------
-- Impresiones (una fila por Scryfall ID, es decir, por idioma incluido)
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS printings (
    scryfall_id            TEXT PRIMARY KEY,
    oracle_id              TEXT,
    name                   TEXT NOT NULL,
    set_code               TEXT NOT NULL,
    set_name               TEXT,
    set_type               TEXT,
    collector_number       TEXT,
    collector_number_sort  INTEGER,
    rarity                 TEXT,
    layout                 TEXT,
    lang                   TEXT NOT NULL DEFAULT 'en',
    finishes               TEXT,            -- JSON: ["nonfoil","foil","etched"]
    type_line              TEXT,
    oracle_text            TEXT,
    printed_name           TEXT,
    mana_cost              TEXT,
    cmc                    REAL,
    colors                 TEXT,
    color_identity         TEXT,
    promo                  INTEGER NOT NULL DEFAULT 0,
    promo_types            TEXT,            -- JSON: ["ffvii","universesbeyond"]
    digital                INTEGER NOT NULL DEFAULT 0,
    oversized              INTEGER NOT NULL DEFAULT 0,
    full_art               INTEGER NOT NULL DEFAULT 0,
    textless               INTEGER NOT NULL DEFAULT 0,
    is_token               INTEGER NOT NULL DEFAULT 0,
    is_emblem              INTEGER NOT NULL DEFAULT 0,
    is_art_series          INTEGER NOT NULL DEFAULT 0,
    image_small            TEXT,
    image_normal           TEXT,
    image_large            TEXT,
    image_png              TEXT,
    scryfall_uri           TEXT,
    released_at            TEXT,
    is_stub                INTEGER NOT NULL DEFAULT 0,  -- creada desde el CSV, sin datos Scryfall
    source                 TEXT NOT NULL DEFAULT 'scryfall',
    inclusion_source       TEXT,            -- set | group | promo_types | name_match | manual | collection
    raw_json               TEXT,
    fetched_at             TEXT,
    created_at             TEXT,
    updated_at             TEXT
);
CREATE INDEX IF NOT EXISTS idx_printings_name    ON printings(name);
CREATE INDEX IF NOT EXISTS idx_printings_set     ON printings(set_code, collector_number_sort);
CREATE INDEX IF NOT EXISTS idx_printings_oracle  ON printings(oracle_id);
CREATE INDEX IF NOT EXISTS idx_printings_lang    ON printings(lang);
CREATE INDEX IF NOT EXISTS idx_printings_art     ON printings(is_art_series);
-- Clave logica de grupo (impresion): set|numero|oracle_id. Indice de expresion
-- que convierte los GROUP_KEY_SQL = ? / IN (...) en busquedas por indice.
CREATE INDEX IF NOT EXISTS idx_printings_group_key
    ON printings(set_code || '|' || collector_number || '|' || COALESCE(oracle_id, ''));
-- Indice cubriente para conteos de catalogo (fingerprint de cache y cobertura)
-- sin tocar la tabla (que es ancha por raw_json).
CREATE INDEX IF NOT EXISTS idx_printings_flags
    ON printings(is_stub, is_art_series, is_token, is_emblem, inclusion_source);

-- --------------------------------------------------------------------------
-- Variantes: impresion + acabado + idioma. Aqui van los precios Cardmarket EUR.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS variants (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    scryfall_id      TEXT NOT NULL REFERENCES printings(scryfall_id) ON DELETE CASCADE,
    finish           TEXT NOT NULL CHECK (finish IN ('nonfoil','foil','etched')),
    language         TEXT NOT NULL,
    price_eur        REAL,               -- NULL = N/D (sin precio publicado)
    price_currency   TEXT NOT NULL DEFAULT 'EUR',
    price_source     TEXT,               -- 'scryfall:cardmarket'
    price_synced_at  TEXT,
    created_at       TEXT,
    UNIQUE (scryfall_id, finish, language)
);
CREATE INDEX IF NOT EXISTS idx_variants_printing ON variants(scryfall_id);

-- --------------------------------------------------------------------------
-- Coleccion (propiedad real del usuario)
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS collection_items (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    variant_id        INTEGER NOT NULL REFERENCES variants(id) ON DELETE CASCADE,
    quantity          INTEGER NOT NULL CHECK (quantity > 0),
    condition         TEXT NOT NULL DEFAULT 'near_mint',
    purchase_price    REAL,
    purchase_currency TEXT,
    price_at_add      REAL,                          -- precio de la variante al añadirla (revalorización)
    added_at          TEXT,
    manabox_id        TEXT,                          -- ID de la IMPRESION en ManaBox (no de la fila)
    import_key        TEXT,                          -- huella de la fila para reimportar sin duplicar
    misprint          INTEGER NOT NULL DEFAULT 0,
    altered           INTEGER NOT NULL DEFAULT 0,
    signed            INTEGER NOT NULL DEFAULT 0,   -- OJO: NO implica gold stamp
    proxy             INTEGER NOT NULL DEFAULT 0,
    counts_as_owned   INTEGER NOT NULL DEFAULT 1,   -- 0 si resulta ser art card
    notes             TEXT,
    source            TEXT NOT NULL DEFAULT 'manabox',
    import_batch      TEXT,
    raw_json          TEXT,                          -- fila CSV original completa
    created_at        TEXT,
    updated_at        TEXT
);
CREATE INDEX IF NOT EXISTS idx_items_variant ON collection_items(variant_id);
-- OJO: manabox_id NO es unico: la misma impresion en normal y foil lo comparte.
-- La idempotencia de la importacion se hace por huella de fila (import_key).
CREATE UNIQUE INDEX IF NOT EXISTS ux_items_import_key
    ON collection_items(import_key) WHERE import_key IS NOT NULL;

-- --------------------------------------------------------------------------
-- Inclusion en catalogo (auditable: que entra, por que y de donde sale)
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS catalog_inclusion (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    scope        TEXT NOT NULL CHECK (scope IN ('set','card')),
    set_code     TEXT,
    scryfall_id  TEXT,
    status       TEXT NOT NULL CHECK (status IN ('included','excluded','pending')),
    reason       TEXT NOT NULL,
    source       TEXT NOT NULL,
    auto         INTEGER NOT NULL DEFAULT 0,   -- 1 = lo decidio el sincronizador
    decided_by   TEXT,
    decided_at   TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_incl_set
    ON catalog_inclusion(set_code) WHERE scope = 'set';
CREATE UNIQUE INDEX IF NOT EXISTS ux_incl_card
    ON catalog_inclusion(scryfall_id) WHERE scope = 'card';
CREATE INDEX IF NOT EXISTS idx_incl_status ON catalog_inclusion(scope, status);

-- --------------------------------------------------------------------------
-- Candidatas a curar: cartas de sets genericos (SLD, PMEI, SCH, SLP, SLC) que
-- podrian ser Final Fantasy pero NO se han incluido automaticamente. Se
-- guardan aqui en vez de en `printings` para no llenar el catalogo de cartas
-- ajenas. El usuario las promueve o las descarta.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS catalog_candidate (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    scryfall_id      TEXT NOT NULL UNIQUE,
    set_code         TEXT NOT NULL,
    name             TEXT,
    flavor_name      TEXT,
    collector_number TEXT,
    lang             TEXT,
    reason           TEXT NOT NULL,
    source           TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending','promoted','dismissed')),
    created_at       TEXT,
    updated_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_candidate_status ON catalog_candidate(status, set_code);

-- --------------------------------------------------------------------------
-- Decisiones de curacion: por que entra o no entra cada carta dudosa.
-- Es la auditoria que se exporta a docs/curation.csv.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS curation_decision (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    scryfall_id      TEXT NOT NULL UNIQUE,
    set_code         TEXT,
    collector_number TEXT,
    name             TEXT,
    language         TEXT,
    decision         TEXT NOT NULL CHECK (decision IN ('included','dismissed','pending')),
    evidence         TEXT NOT NULL,
    source           TEXT NOT NULL,
    rule_id          TEXT,
    decided_by       TEXT,
    created_at       TEXT,
    updated_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_curation_decision ON curation_decision(decision, set_code);

-- --------------------------------------------------------------------------
-- Listas personalizadas (Vender, Repetidas, Imposibles...). Son independientes
-- de la coleccion: mover entre listas NO cambia la propiedad ni los faltantes.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS custom_lists (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    description TEXT,
    created_at  TEXT,
    updated_at  TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_custom_lists_name
    ON custom_lists(name COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS custom_list_items (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    list_id    INTEGER NOT NULL REFERENCES custom_lists(id) ON DELETE CASCADE,
    variant_id INTEGER NOT NULL REFERENCES variants(id) ON DELETE CASCADE,
    quantity   INTEGER NOT NULL DEFAULT 1 CHECK (quantity > 0),
    notes      TEXT,
    created_at TEXT,
    updated_at TEXT,
    UNIQUE (list_id, variant_id)
);
CREATE INDEX IF NOT EXISTS idx_list_items_list ON custom_list_items(list_id);

-- --------------------------------------------------------------------------
-- Variantes ignoradas en faltantes ("no me interesa"). No borran nada del
-- catalogo ni de la coleccion: solo dejan de pedirse.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ignored_missing (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    variant_id INTEGER NOT NULL UNIQUE REFERENCES variants(id) ON DELETE CASCADE,
    reason     TEXT,
    created_at TEXT
);

-- --------------------------------------------------------------------------
-- Ignoradas por GRUPO + ACABADO (todas las traducciones del mismo print).
-- Sustituye a ignored_missing en la logica nueva; la tabla antigua se conserva
-- y se migra de forma idempotente.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ignored_groups (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    group_key  TEXT NOT NULL,
    finish     TEXT NOT NULL,
    reason     TEXT,
    created_at TEXT,
    UNIQUE (group_key, finish)
);

-- --------------------------------------------------------------------------
-- Catalogo auxiliar de art cards (incluye gold_stamped, que Scryfall no expone)
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS artcard_catalog (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    set_code         TEXT NOT NULL,
    collector_number TEXT,
    name             TEXT NOT NULL,
    variant          TEXT NOT NULL CHECK (variant IN ('normal','gold_stamped')),
    scryfall_id      TEXT,          -- NULL en gold_stamped: no existe en Scryfall
    image_normal     TEXT,
    image_art_crop   TEXT,          -- art_crop de la carta base (AFIN normal, sin firma)
    image_art        TEXT,          -- arte completo webp (para el visor, size=large)
    image_crop_bottom INTEGER NOT NULL DEFAULT 0,  -- recortar 10% inferior (artes saga)
    source           TEXT NOT NULL,
    notes            TEXT,
    created_at       TEXT,
    UNIQUE (set_code, collector_number, variant)
);

-- --------------------------------------------------------------------------
-- Revision de art cards del usuario (pendiente / confirmada / descartada)
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS artcard_review (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    status           TEXT NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending','confirmed','discarded')),
    name             TEXT,
    set_code         TEXT,
    collector_number TEXT,
    variant          TEXT NOT NULL DEFAULT 'normal'
                     CHECK (variant IN ('normal','gold_stamped')),
    scryfall_id      TEXT,
    language         TEXT,
    quantity         INTEGER NOT NULL DEFAULT 1,
    signed_gold      INTEGER NOT NULL DEFAULT 0,
    paired_playable  TEXT,          -- p.ej. "FIC 444" si la caja trae carta usable
    notes            TEXT,
    source           TEXT,
    created_at       TEXT,
    updated_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_artcard_status ON artcard_review(status);

-- --------------------------------------------------------------------------
-- Historico de precios por variante y del valor de la coleccion
-- (una fila por dia; el historico empieza el dia en que la app empieza a
-- guardar fotos: Scryfall no da historico retroactivo)
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS price_history (
    variant_id INTEGER NOT NULL REFERENCES variants(id) ON DELETE CASCADE,
    day        TEXT NOT NULL,                 -- YYYY-MM-DD (hora local)
    price_eur  REAL NOT NULL,
    PRIMARY KEY (variant_id, day)
);
CREATE INDEX IF NOT EXISTS idx_price_history_day ON price_history(day);

CREATE TABLE IF NOT EXISTS value_history (
    day              TEXT PRIMARY KEY,        -- YYYY-MM-DD (hora local)
    total_eur        REAL NOT NULL DEFAULT 0,
    nd_units         INTEGER NOT NULL DEFAULT 0,
    priced_units     INTEGER NOT NULL DEFAULT 0,
    collection_units INTEGER NOT NULL DEFAULT 0
);

-- --------------------------------------------------------------------------
-- Alertas de precio: "avisame si baja de X EUR" por grupo + acabado
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS price_alerts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    group_key    TEXT NOT NULL,
    finish       TEXT NOT NULL,
    max_price    REAL NOT NULL CHECK (max_price > 0),
    active       INTEGER NOT NULL DEFAULT 1,
    triggered_at TEXT,
    created_at   TEXT,
    UNIQUE (group_key, finish)
);

-- --------------------------------------------------------------------------
-- Historial de acciones reversibles (deshacer / rehacer)
-- undo_json guarda la foto "antes" y "despues" de las filas tocadas.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS activity_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        TEXT NOT NULL,
    kind      TEXT NOT NULL,
    summary   TEXT NOT NULL,
    undo_json TEXT,
    undone_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_activity_ts ON activity_log(ts DESC);

-- --------------------------------------------------------------------------
-- Registro de sincronizaciones (catalogo, precios, imagenes, importacion)
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sync_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('running','ok','error','partial')),
    started_at  TEXT,
    finished_at TEXT,
    detail      TEXT,
    message     TEXT
);
CREATE INDEX IF NOT EXISTS idx_sync_kind ON sync_log(kind, started_at DESC);
