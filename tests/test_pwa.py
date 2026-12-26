# SPDX-License-Identifier: MIT
"""Pruebas del bloque 3: PWA (manifest, iconos, service worker), instalacion en
el movil y acceso desde la red local (allow_lan)."""

from __future__ import annotations

import http.client
import json
import os
import re
import struct
import tempfile
import threading
import unittest
from pathlib import Path

from tests.helpers import ROOT, DbTestCase

from app import config
from app.server import Api, create_server, effective_host, lan_ip

WEB = ROOT / "web"


def png_size(path: Path) -> tuple[int, int]:
    """Lee ancho/alto de la cabecera IHDR (sin Pillow)."""
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path} no es un PNG"
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


class TestManifest(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads((WEB / "manifest.webmanifest").read_text(encoding="utf-8"))

    def test_campos_obligatorios(self):
        m = self.manifest
        self.assertEqual(m["name"], "Materia Vault · Colección Final Fantasy")
        self.assertEqual(m["short_name"], "Materia Vault")
        self.assertEqual(m["lang"], "es")
        self.assertEqual(m["start_url"], "/")
        self.assertEqual(m["scope"], "/")
        self.assertEqual(m["display"], "standalone")
        self.assertEqual(m["orientation"], "portrait-primary")
        self.assertEqual(m["background_color"], "#08080a")
        self.assertEqual(m["theme_color"], "#08080a")
        self.assertTrue(m.get("description"))

    def test_iconos_declarados_existen_y_miden_bien(self):
        sizes = set()
        purposes = set()
        for icon in self.manifest["icons"]:
            path = WEB / icon["src"].lstrip("/")
            self.assertTrue(path.exists(), icon["src"])
            width, height = png_size(path)
            self.assertEqual(icon["sizes"], f"{width}x{height}", icon["src"])
            self.assertEqual(icon["type"], "image/png")
            sizes.add(icon["sizes"])
            purposes.add(icon.get("purpose", "any"))
        self.assertIn("192x192", sizes)
        self.assertIn("512x512", sizes)
        self.assertIn("any", purposes)
        self.assertIn("maskable", purposes)

    def test_iconos_png_validos(self):
        esperados = (
            ("icon-192.png", 192),
            ("icon-512.png", 512),
            ("icon-512-maskable.png", 512),
            ("apple-touch-icon.png", 180),
        )
        for name, expected in esperados:
            path = WEB / "icons" / name
            self.assertTrue(path.exists(), name)
            self.assertEqual(png_size(path), (expected, expected), name)
            data = path.read_bytes()
            self.assertIn(b"IHDR", data[:32])
            self.assertIn(b"IEND", data[-16:])
            self.assertGreater(len(data), 500)

    def test_generador_sin_dependencias(self):
        text = (ROOT / "tools" / "make_icons.py").read_text(encoding="utf-8")
        self.assertIn("zlib", text)
        self.assertIn("struct", text)
        self.assertNotIn("PIL", text)
        self.assertNotIn("from pillow", text.lower())


class TestHtmlPwa(unittest.TestCase):
    def setUp(self):
        self.html = (WEB / "index.html").read_text(encoding="utf-8")

    def test_head_metas(self):
        self.assertIn('<link rel="manifest" href="/manifest.webmanifest">', self.html)
        self.assertIn('<meta name="theme-color" content="#08080a">', self.html)
        self.assertIn('<meta name="apple-mobile-web-app-capable" content="yes">', self.html)
        self.assertIn('<meta name="mobile-web-app-capable" content="yes">', self.html)
        self.assertIn(
            '<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">',
            self.html,
        )
        self.assertIn('<link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">', self.html)
        self.assertIn('name="description"', self.html)
        self.assertIn("viewport-fit=cover", self.html)

    def test_botones_de_instalar_y_ajustes_lan(self):
        self.assertIn('id="install-btn"', self.html)
        self.assertIn("data-install", self.html)
        self.assertIn('id="install-btn-advanced"', self.html)
        self.assertIn('id="ios-install-hint"', self.html)
        self.assertIn('id="pwa-status"', self.html)
        self.assertIn('id="allow-lan"', self.html)
        self.assertIn('id="allow-lan-save"', self.html)
        self.assertIn('id="lan-url"', self.html)
        self.assertIn('id="server-restart-btn"', self.html)

    def test_instrucciones_ios_y_aviso_seguridad(self):
        self.assertIn("Compartir", self.html)
        self.assertIn("Añadir a pantalla de inicio", self.html)
        self.assertIn("Aviso de seguridad", self.html)
        self.assertIn("no tiene autenticación", self.html)
        self.assertIn("red Wi", self.html)

    def test_boton_instalar_oculto_por_defecto(self):
        match = re.search(r'<button[^>]*id="install-btn"[^>]*>', self.html)
        self.assertIsNotNone(match)
        self.assertIn("hidden", match.group(0))


class TestServiceWorker(unittest.TestCase):
    def setUp(self):
        self.sw = (WEB / "sw.js").read_text(encoding="utf-8")
        self.js = (WEB / "app.js").read_text(encoding="utf-8")

    def test_precache_del_shell(self):
        for item in ('"/"', "/static/styles.css", "/static/app.js", "/manifest.webmanifest",
                     "/icons/icon-192.png", "/icons/icon-512.png"):
            self.assertIn(item, self.sw)
        self.assertIn("addAll(SHELL)", self.sw)

    def test_eventos_install_activate_fetch(self):
        for name in ('"install"', '"activate"', '"fetch"'):
            self.assertIn(f"addEventListener({name}", self.sw)
        self.assertRegex(self.sw, r"caches\s*\.keys\(\)")
        self.assertIn("caches.delete(key)", self.sw)
        self.assertIn("skipWaiting", self.sw)
        self.assertIn("clients.claim", self.sw)

    def test_api_nunca_se_cachea(self):
        api_check = self.sw.index('startsWith("/api/")')
        first_cache_write = self.sw.index("cache.put(")
        self.assertLess(api_check, first_cache_write, "el corte de /api/ va antes de cualquier cache.put")
        tail = self.sw[api_check:]
        self.assertRegex(tail[:200], r"\{\s*return;\s*\}", "tras ver /api/ sale sin responder (solo red)")

    def test_navegacion_network_first_con_fallback(self):
        self.assertIn('request.mode === "navigate"', self.sw)
        self.assertIn('caches.match("/")', self.sw)
        self.assertIn("network-first", self.sw.lower())
        # Los estaticos tambien van network-first para no servir CSS/JS viejos.
        self.assertNotIn("cache-first", self.sw.lower())

    def test_version_de_cache_y_limpieza(self):
        self.assertRegex(self.sw, r'CACHE_NAME\s*=\s*"ffmtg-shell-v\d+"')
        self.assertIn("key !== CACHE_NAME", self.sw)

    def test_registro_seguro_sin_service_worker(self):
        self.assertIn('if (!("serviceWorker" in navigator)) return;', self.js)
        self.assertIn('navigator.serviceWorker.register("/sw.js").catch(() => {', self.js)
        self.assertIn("registerServiceWorker();", self.js)

    def test_instalar_prompt_ios(self):
        self.assertIn('addEventListener("beforeinstallprompt"', self.js)
        self.assertIn("deferredInstallPrompt.prompt()", self.js)
        self.assertIn('addEventListener("appinstalled"', self.js)
        self.assertIn("data-install", self.js)
        self.assertIn("iphone|ipad|ipod", self.js)
        self.assertIn('document.getElementById("ios-install-hint")', self.js)
        self.assertIn("initPwa();", self.js)


class TestAllowLan(DbTestCase):
    def setUp(self):
        super().setUp()
        self._old_settings = os.environ.get("FFMTG_SETTINGS_FILE")
        self._tmp_settings = tempfile.TemporaryDirectory(prefix="ffmtg-pwa-")
        os.environ["FFMTG_SETTINGS_FILE"] = str(Path(self._tmp_settings.name) / "settings.json")

    def tearDown(self):
        if self._old_settings is None:
            os.environ.pop("FFMTG_SETTINGS_FILE", None)
        else:
            os.environ["FFMTG_SETTINGS_FILE"] = self._old_settings
        self._tmp_settings.cleanup()
        super().tearDown()

    def api(self) -> Api:
        return Api(db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]))

    def test_por_defecto_lan_desactivado(self):
        self.assertFalse(config.DEFAULTS["allow_lan"])
        settings = config.load_settings()
        self.assertFalse(settings["allow_lan"])
        self.assertEqual(effective_host(settings), "127.0.0.1")

    def test_allow_lan_escucha_en_0000(self):
        config.save_settings({"allow_lan": True})
        self.assertEqual(effective_host(config.load_settings()), "0.0.0.0")
        # Un host explicito (CLI) manda sobre el ajuste.
        self.assertEqual(effective_host(config.load_settings(), "127.0.0.1"), "127.0.0.1")

    def test_api_ajustes_lan(self):
        api = self.api()
        status, payload, _ = api.handle("GET", "/api/settings", {}, {})
        self.assertEqual(status, 200)
        self.assertFalse(payload["allow_lan"])
        self.assertFalse(payload["lan_active"])
        self.assertFalse(payload["restart_required"])
        self.assertIn("lan_url", payload)
        self.assertIn("bound_host", payload)

        status, payload, _ = api.handle("POST", "/api/settings", {}, {"allow_lan": True})
        self.assertEqual(status, 200)
        self.assertTrue(payload["allow_lan"])
        self.assertTrue(payload["restart_required"])
        self.assertTrue(config.load_settings()["allow_lan"])

        status, payload, _ = api.handle("POST", "/api/settings", {}, {"allow_lan": True})
        self.assertFalse(payload["restart_required"])  # no cambio

        status, payload, _ = api.handle("POST", "/api/settings", {}, {"allow_lan": False})
        self.assertFalse(payload["allow_lan"])
        self.assertTrue(payload["restart_required"])

    def test_lan_ip_tiene_forma_de_ip(self):
        ip = lan_ip()
        self.assertTrue(ip is None or re.match(r"^\d{1,3}(\.\d{1,3}){3}$", ip), ip)

    def test_restart_sin_servidor_http(self):
        api = self.api()
        status, payload, _ = api.handle("POST", "/api/server/restart", {}, {})
        self.assertEqual(status, 400)
        self.assertIn("reinicio", payload["error"].lower())

    def test_la_ui_tiene_ajustes_lan(self):
        js = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn('document.getElementById("allow-lan-save").addEventListener("click", saveLanSetting);', js)
        self.assertIn('document.getElementById("server-restart-btn").addEventListener("click", restartServer);', js)
        self.assertIn('api("/api/server/restart"', js)
        self.assertIn("loadPwaSettings()", js)
        self.assertIn('document.getElementById("lan-url")', js)


class TestHttpPwa(DbTestCase):
    def setUp(self):
        super().setUp()
        self.api = Api(db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]))
        self.httpd = create_server("127.0.0.1", 0, self.api)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        super().tearDown()

    def _get(self, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("GET", path, headers=headers or {})
            resp = conn.getresponse()
            return (
                resp.status,
                {k.lower(): v for k, v in resp.getheaders()},
                resp.read(),
            )
        finally:
            conn.close()

    def test_manifest_con_content_type(self):
        status, headers, body = self._get("/manifest.webmanifest")
        self.assertEqual(status, 200)
        self.assertTrue(headers["content-type"].startswith("application/manifest+json"))
        self.assertEqual(json.loads(body.decode("utf-8"))["short_name"], "Materia Vault")

    def test_sw_con_content_type_y_cache_no_cache(self):
        status, headers, body = self._get("/sw.js")
        self.assertEqual(status, 200)
        self.assertTrue(headers["content-type"].startswith("application/javascript"))
        self.assertEqual(headers["cache-control"], "no-cache")
        self.assertEqual(headers.get("service-worker-allowed"), "/")
        self.assertIn(b"CACHE_NAME", body)

    def test_iconos_png_con_cache_razonable(self):
        for name in ("icon-192.png", "icon-512.png", "icon-512-maskable.png", "apple-touch-icon.png"):
            status, headers, body = self._get(f"/icons/{name}")
            self.assertEqual(status, 200, name)
            self.assertEqual(headers["content-type"], "image/png", name)
            self.assertIn("max-age=86400", headers["cache-control"], name)
            self.assertEqual(body[:8], b"\x89PNG\r\n\x1a\n", name)

    def test_revalidacion_de_estaticos_sigue(self):
        status, headers, _ = self._get("/manifest.webmanifest")
        etag = headers["etag"]
        status2, _, body2 = self._get("/manifest.webmanifest", {"If-None-Match": etag})
        self.assertEqual(status2, 304)
        self.assertEqual(body2, b"")

    def test_html_sirve_manifest_y_theme_color(self):
        status, _, body = self._get("/")
        self.assertEqual(status, 200)
        page = body.decode("utf-8")
        self.assertIn('rel="manifest"', page)
        self.assertIn('name="theme-color"', page)


if __name__ == "__main__":
    unittest.main()
