# SPDX-License-Identifier: MIT
"""Pruebas del runtime portable y del generador de ZIP (sin red)."""

from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

from tests.helpers import ROOT

RUNTIME = ROOT / "runtime" / "python.exe"
SCRIPT = ROOT / "crear-portable.ps1"
LAUNCHER = ROOT / "iniciar.ps1"
EXE_LAUNCHER = ROOT / "tools" / "launcher" / "FFMTG.cs"


class TestVersion(unittest.TestCase):
    def test_version_es_la_fuente_de_la_app(self):
        path = ROOT / "VERSION"
        self.assertTrue(path.exists(), "falta el fichero VERSION")
        version = path.read_text(encoding="utf-8").strip()
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        from app import __version__

        self.assertEqual(__version__, version)

    def test_changelog_tiene_unreleased(self):
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## [Unreleased]", text)


@unittest.skipUnless(RUNTIME.exists(), "runtime/python.exe no instalado")
class TestRuntime(unittest.TestCase):
    def test_ejecuta_y_tiene_sqlite(self):
        result = subprocess.run(
            [str(RUNTIME), "-c", "import sqlite3, sys; print(sys.version_info[0], sqlite3.sqlite_version)"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        parts = result.stdout.split()
        self.assertGreaterEqual(int(parts[0]), 3)
        self.assertTrue(parts[1].startswith("3."))

    def test_el_proyecto_esta_en_sys_path(self):
        result = subprocess.run(
            [str(RUNTIME), "-c", "import app; print(app.__version__)"],
            capture_output=True,
            text=True,
            timeout=60,
            cwd=str(ROOT),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.strip())

    def test_cli_stats_funciona(self):
        result = subprocess.run(
            [str(RUNTIME), "-m", "app.cli", "stats"],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(ROOT),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("collection", result.stdout)


class TestPortableScript(unittest.TestCase):
    def test_existe_el_generador(self):
        self.assertTrue(SCRIPT.exists())

    def test_incluye_la_cache_de_imagenes_por_defecto(self):
        text = SCRIPT.read_text(encoding="utf-8")
        # Las imagenes van dentro (app 100% offline) salvo que se pida lo contrario.
        self.assertIn("SinCacheImagenes", text)
        self.assertIn('@("images", "icons")', text)
        self.assertIn("data\\cache\\$sub", text)
        # Lo regenerable sigue fuera.
        for excluded in ("data/cache/bulk", "data/backups", "data/logs"):
            self.assertIn(excluded, text)

    def test_incluye_lo_necesario(self):
        text = SCRIPT.read_text(encoding="utf-8")
        for item in ("app", "web", "config", "fixtures", "runtime", "README.md", "ffmtg.db"):
            self.assertIn(item, text)

    def test_no_sobrescribe_zip(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("stamp", text)
        self.assertIn("Move-Item", text)

    def test_incluye_version(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('"VERSION"', text)

    def test_limpio_excluye_settings_personal(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn(
            '$personalSettings = Join-Path $build "config\\settings.json"',
            text,
        )

    def test_el_lanzador_exe_actualiza_ficheros_de_version(self):
        text = EXE_LAUNCHER.read_text(encoding="utf-8")
        for name in ('"VERSION"', '"LICENSE"', '"ATTRIBUTION.md"', '"CHANGELOG.md"'):
            self.assertIn(name, text)

    def test_el_lanzador_exe_no_pisa_settings_al_actualizar(self):
        text = EXE_LAUNCHER.read_text(encoding="utf-8")
        self.assertIn("skipSettings", text)
        self.assertIn('"settings.json"', text)

    def test_launcher_prefiere_el_runtime(self):
        text = LAUNCHER.read_text(encoding="utf-8")
        self.assertIn("runtime\\python.exe", text)
        # La primera opcion debe ser el runtime.
        first = text.index("runtime\\python.exe")
        self.assertLess(first, text.index("Get-Command py"))


if __name__ == "__main__":
    unittest.main()
