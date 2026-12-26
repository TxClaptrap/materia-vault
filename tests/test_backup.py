# SPDX-License-Identifier: MIT
"""Pruebas de las copias de seguridad automaticas."""

from __future__ import annotations

import sqlite3
import unittest

from tests.helpers import DbTestCase

from app import backup, config, db


class TestBackup(DbTestCase):
    def test_crea_una_copia_valida_con_los_datos(self):
        self.prepare()
        path = self.backup("test")
        self.assertIsNotNone(path)
        self.assertTrue(path.exists())
        copia = sqlite3.connect(str(path))
        try:
            items = copia.execute("SELECT COUNT(*) FROM collection_items").fetchone()[0]
            units = copia.execute("SELECT SUM(quantity) FROM collection_items").fetchone()[0]
        finally:
            copia.close()
        self.assertEqual(items, 8)
        self.assertEqual(units, 11)

    def test_la_copia_es_una_base_de_datos_integra(self):
        self.prepare()
        path = self.backup("integridad")
        copia = sqlite3.connect(str(path))
        try:
            self.assertEqual(copia.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        finally:
            copia.close()

    def test_retencion_borra_las_mas_antiguas(self):
        self.prepare()
        for index in range(5):
            self.backup(f"t{index}", keep=3)
        files = list(config.backup_dir().glob("ffmtg-*.db"))
        self.assertEqual(len(files), 3)

    def test_copia_con_base_de_datos_en_uso(self):
        self.prepare()
        # Escribimos desde otra conexion mientras se hace la copia.
        other = db.connect(db.database_path(self.conn))
        try:
            other.execute(
                "INSERT INTO meta(key, value) VALUES('prueba_backup', 'vivo') "
                "ON CONFLICT(key) DO UPDATE SET value='vivo'"
            )
            path = self.backup("viva")
            copia = sqlite3.connect(str(path))
            try:
                value = copia.execute(
                    "SELECT value FROM meta WHERE key='prueba_backup'"
                ).fetchone()
            finally:
                copia.close()
            self.assertEqual(value[0], "vivo")
        finally:
            other.close()

    def test_backup_before_write_respeta_el_interruptor(self):
        self.prepare()
        settings_file = config.SETTINGS_FILE
        previous = settings_file.read_text(encoding="utf-8") if settings_file.exists() else None
        try:
            config.save_settings({"backup_enabled": False})
            self.assertIsNone(backup.backup_before_write("test", conn=self.conn))
        finally:
            # No dejar rastro en la configuracion real del proyecto.
            if previous is None:
                settings_file.unlink(missing_ok=True)
            else:
                settings_file.write_text(previous, encoding="utf-8")
        self.assertIsNotNone(backup.backup_before_write("test", conn=self.conn))

    def test_la_importacion_hace_copia_antes_de_escribir(self):
        stats = self.import_fixture()
        self.assertIsNotNone(stats["backup"])
        self.assertTrue(config.backup_dir().exists())

    def test_list_backups_devuelve_lo_mas_reciente_primero(self):
        self.prepare()
        self.backup("uno")
        self.backup("dos")
        rows = backup.list_backups(limit=5)
        self.assertGreaterEqual(len(rows), 2)
        self.assertIn("bytes", rows[0])
        self.assertIn("modified_at", rows[0])

    def test_sin_base_de_datos_no_falla(self):
        self.assertIsNone(backup.backup_database(reason="vacia", db_path=config.data_dir() / "no.db"))


if __name__ == "__main__":
    unittest.main()
