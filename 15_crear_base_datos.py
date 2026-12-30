"""Inicializa la base SQLite de El Animal FM sin importar noticias."""
import sqlite3
from contextlib import closing
from pathlib import Path

DIRECTORIO = Path(__file__).resolve().parent / "database"
BASE = DIRECTORIO / "el_animal.db"


def inicializar(ruta: Path = BASE) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(ruta, isolation_level=None)) as conexion:
        conexion.execute("PRAGMA foreign_keys = ON")
        conexion.execute("BEGIN IMMEDIATE")
        version = conexion.execute("PRAGMA user_version").fetchone()[0]
        if version == 1:
            print("El esquema v1 ya está instalado.")
            return
        if version != 0 or conexion.execute(
            "SELECT 1 FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' LIMIT 1"
        ).fetchone():
            raise RuntimeError("La base contiene un esquema desconocido. No se hicieron cambios.")

        # Ejecutar cada sentencia dentro de la misma transacción. Al cerrar
        # sin confirmar, SQLite revierte el esquema completo si hay un error.
        sentencia = ""
        for linea in (DIRECTORIO / "esquema_v1.sql").read_text(encoding="utf-8").splitlines(True):
            sentencia += linea
            if sqlite3.complete_statement(sentencia):
                conexion.execute(sentencia)
                sentencia = ""
        if sentencia.strip():
            raise ValueError("Sentencia SQL incompleta")
        conexion.commit()
        print(f"Esquema v1 creado en {ruta}")


if __name__ == "__main__":
    inicializar()
