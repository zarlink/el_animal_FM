"""Historial de observaciones CMF y última versión por fondo, serie y fecha."""
import csv
import io
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from el_animal_fm.funds.application.cmf.cmf_config import FUND_CATALOG

NOMBRES = {str(f["code"]): f["label"] for f in FUND_CATALOG.values() if f.get("code")}
ESQUEMA = (
    """CREATE TABLE IF NOT EXISTS fondos_mutuos (
        run_fm TEXT PRIMARY KEY, nombre TEXT NOT NULL
    ) STRICT""",
    """CREATE TABLE IF NOT EXISTS historial_valores_cuota (
        run_fm TEXT NOT NULL REFERENCES fondos_mutuos(run_fm),
        serie TEXT NOT NULL,
        fecha TEXT NOT NULL,
        moneda TEXT NOT NULL,
        valor_cuota_exacto TEXT NOT NULL,
        valor_cuota REAL GENERATED ALWAYS AS (CAST(valor_cuota_exacto AS REAL)) VIRTUAL
            CHECK(valor_cuota > 0),
        archivo TEXT NOT NULL,
        modificado_ns INTEGER NOT NULL,
        datos_json TEXT NOT NULL CHECK(json_valid(datos_json)),
        PRIMARY KEY(run_fm, serie, fecha, modificado_ns, archivo)
    ) STRICT""",
    """CREATE INDEX IF NOT EXISTS cuotas_por_fecha ON historial_valores_cuota(fecha)""",
    """CREATE VIEW IF NOT EXISTS valores_cuota AS
       SELECT h.* FROM historial_valores_cuota h
       WHERE h.rowid = (
           SELECT v.rowid FROM historial_valores_cuota v
           WHERE v.run_fm=h.run_fm AND v.serie=h.serie AND v.fecha=h.fecha
           ORDER BY v.modificado_ns DESC, v.archivo DESC LIMIT 1
       )""",
)


def leer_cuotas(ruta: Path, codigo: str):
    marca = ruta.stat().st_mtime_ns
    contenido = ruta.read_bytes()
    if ruta.stat().st_mtime_ns != marca:
        raise ValueError(f"El archivo cambió durante la lectura de {ruta}")
    try:
        texto = contenido.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = contenido.decode("latin-1")
    lector = csv.DictReader(io.StringIO(texto), delimiter=";", strict=True)
    requeridas = {"RUN_FM", "SERIE", "FECHA_INF", "VALOR_CUOTA", "MONEDA"}
    if not requeridas.issubset(lector.fieldnames or []):
        raise ValueError(f"Faltan columnas CMF en {ruta}")
    filas = []
    for fila in lector:
        try:
            if None in fila or None in fila.values():
                raise ValueError("Fila incompleta o con columnas adicionales")
            serie = fila["SERIE"].strip()
            moneda = fila["MONEDA"].strip()
            fecha = fila["FECHA_INF"].strip()
            if fila["RUN_FM"].strip() != codigo or not serie or not moneda or len(fecha) != 8:
                raise ValueError("RUN, serie, moneda o fecha incorrectos")
            dia = datetime.strptime(fecha, "%Y%m%d").date().isoformat()
            valor = Decimal(fila["VALOR_CUOTA"].strip().replace(",", "."))
            if not valor.is_finite() or valor <= 0:
                raise ValueError("Valor cuota inválido")
            filas.append((codigo, serie, dia, moneda, str(valor), ruta.parent.name + "/" + ruta.name,
                          marca, json.dumps(fila, ensure_ascii=False, separators=(",", ":"))))
        except (ValueError, InvalidOperation) as exc:
            raise ValueError(f"{ruta}, línea {lector.line_num} — {exc}") from exc
    if not filas:
        raise ValueError(f"Informe CMF sin registros en {ruta}")
    return filas


def importar_cuotas(base: Path, archivos, *, progreso=False):
    """Importa un lote atómico. Un reintento del mismo archivo no agrega filas."""
    archivos = list(archivos)
    if not archivos:
        raise ValueError("No se encontraron informes de fondos mutuos")
    with closing(sqlite3.connect(base.resolve().as_uri() + "?mode=rw", uri=True, timeout=30)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        if db.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("Se requiere la base de El Animal FM inicializada con el script 15")
        db.execute("BEGIN IMMEDIATE")
        for sql in ESQUEMA:
            db.execute(sql)
        leidas = nuevas = 0
        for i, (ruta, codigo) in enumerate(archivos, 1):
            filas = leer_cuotas(ruta, codigo)
            db.execute("INSERT INTO fondos_mutuos VALUES (?, ?) ON CONFLICT(run_fm) DO NOTHING",
                       (codigo, NOMBRES.get(codigo, ruta.parent.name)))
            cursor = db.executemany("""
                INSERT INTO historial_valores_cuota
                (run_fm, serie, fecha, moneda, valor_cuota_exacto, archivo, modificado_ns, datos_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_fm, serie, fecha, modificado_ns, archivo) DO NOTHING
            """, filas)
            nuevas += cursor.rowcount
            leidas += len(filas)
            if progreso and (i == 1 or i % 10 == 0 or i == len(archivos)):
                print(f"[{i}/{len(archivos)}] {ruta.name} | {leidas} filas leídas", flush=True)
        return leidas, nuevas
