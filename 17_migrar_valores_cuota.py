"""Importa los informes CMF de downloads en la base de datos del proyecto."""
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ / "src"))
from el_animal_fm.funds.infrastructure.cmf_sqlite import importar_cuotas


def migrar(raiz: Path):
    base = raiz / "database/el_animal.db"
    archivos = [(p, p.parent.name.split("_")[0])
                for p in sorted((raiz / "downloads").glob("[0-9]*_*/*.txt"))]
    leidas, nuevas = importar_cuotas(base, archivos, progreso=True)
    print(f"Observaciones leídas — {leidas} | nuevas — {nuevas}")
    with closing(sqlite3.connect(base.as_uri() + "?mode=ro", uri=True)) as db:
        for fila in db.execute("""
            SELECT run_fm, nombre, count(DISTINCT serie), count(*), min(fecha), max(fecha)
            FROM valores_cuota JOIN fondos_mutuos USING(run_fm) GROUP BY run_fm
        """):
            print("{} {} — {} series, {} cuotas del {} al {}".format(*fila))
        print("Total de cuotas vigentes por fondo, serie y fecha —",
              db.execute("SELECT count(*) FROM valores_cuota").fetchone()[0])


if __name__ == "__main__":
    migrar(RAIZ)
