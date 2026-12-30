from __future__ import annotations

import sqlite3
import sys
from contextlib import ExitStack
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMessageBox

from el_animal_fm.ui.main_window import MainWindow

DB_PATH = Path(__file__).resolve().parents[3] / "database" / "el_animal.db"


def main() -> None:
    """Run the desktop dashboard application."""
    app = QApplication(sys.argv)
    app.setApplicationName("El Animal FM Dashboard")

    with ExitStack() as resources:
        try:
            DB_PATH.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(DB_PATH)
            resources.callback(connection.close)
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA schema_version").fetchone()
        except (OSError, sqlite3.Error) as exc:
            resources.close()
            connection = None
            QMessageBox.warning(
                None, "SQLite",
                f"No se pudo abrir {DB_PATH}.\n{exc}\nLa interfaz continuará sin conexión.",
            )
        else:
            print(f"Conexión SQLite establecida en {DB_PATH}", flush=True)

        window = MainWindow(db_connection=connection)
        window.show()
        raise SystemExit(app.exec())
