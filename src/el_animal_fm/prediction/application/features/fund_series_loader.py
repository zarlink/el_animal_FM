from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from el_animal_fm.prediction.application.config.prediction_config import FUND_CONFIG, FUND_DATA_SOURCE
from el_animal_fm.prediction.application.shared.prediction_utils import safe_float
from el_animal_fm.prediction.infrastructure.output_paths import DATABASE_PATH, DOWNLOADS_DIR

def discover_fund_files(fund_key: str) -> list[Path]:
    config = FUND_CONFIG[fund_key]
    folder = DOWNLOADS_DIR / str(config["folder"])
    # The CMF catalog may use a different label for the same RUN_FM.
    folders = {folder}
    folders.update(path for path in DOWNLOADS_DIR.glob(f"{config['run_fm']}_*") if path.is_dir())
    files = sorted({path for directory in folders for path in directory.glob("*.txt")})
    if not files:
        print(f"[WARN] No hay archivos CMF para RUN_FM={config['run_fm']}: {DOWNLOADS_DIR}")
    return files

def read_cmf_file(path: Path) -> pd.DataFrame:
    try:
        return pd.read_csv(path, sep=";", dtype=str, encoding="utf-8", engine="python", on_bad_lines="skip")
    except UnicodeDecodeError:
        return pd.read_csv(path, sep=";", dtype=str, encoding="latin-1", engine="python", on_bad_lines="skip")

def choose_series(df: pd.DataFrame, fund_key: str) -> str:
    preferred = [str(x) for x in FUND_CONFIG[fund_key]["preferred_series"]]
    available = sorted(df["SERIE"].dropna().astype(str).unique().tolist())

    for serie in preferred:
        if serie in available:
            return serie

    tmp = df.copy()
    if "PATRIMONIO_NETO" in tmp.columns:
        tmp["PATRIMONIO_NETO_NUM"] = tmp["PATRIMONIO_NETO"].map(safe_float)
    else:
        tmp["PATRIMONIO_NETO_NUM"] = np.nan

    by_series = tmp.groupby("SERIE")["PATRIMONIO_NETO_NUM"].mean().sort_values(ascending=False)

    if not by_series.empty:
        selected = str(by_series.index[0])
        print(f"[WARN] Serie preferida no encontrada para {fund_key}. Uso: {selected}")
        return selected

    raise RuntimeError(f"No se pudo escoger serie para {fund_key}. Disponibles: {available}")

def _load_txt(fund_key: str) -> tuple[pd.DataFrame, str]:
    cfg = FUND_CONFIG[fund_key]
    run_fm = str(cfg["run_fm"])
    files = discover_fund_files(fund_key)

    if not files:
        raise RuntimeError(f"No hay archivos para {fund_key}")

    frames = []
    for p in files:
        df = read_cmf_file(p)
        df.columns = [str(c).strip() for c in df.columns]

        if "RUN_FM" not in df.columns or "FECHA_INF" not in df.columns:
            print(f"[WARN] Archivo sin RUN_FM/FECHA_INF, omitido: {p}")
            continue

        df = df[df["RUN_FM"].astype(str) == run_fm]
        if not df.empty:
            frames.append(df)

    if not frames:
        raise RuntimeError(f"No se encontraron filas RUN_FM={run_fm} para {fund_key}")

    df = pd.concat(frames, ignore_index=True).drop_duplicates()
    serie = choose_series(df, fund_key)

    return df[df["SERIE"].astype(str) == serie].copy(), serie


def _load_sqlite(fund_key: str, start: date, end: date) -> tuple[pd.DataFrame, str]:
    run = str(FUND_CONFIG[fund_key]["run_fm"])
    try:
        with closing(sqlite3.connect(DATABASE_PATH.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            # Elegir sobre el historial completo, igual que el lector TXT.
            disponibles = {r[0] for r in db.execute(
                "SELECT DISTINCT serie FROM valores_cuota WHERE run_fm=?", (run,)
            )}
            if not disponibles:
                raise RuntimeError(f"Sin datos SQLite para RUN_FM={run}. Ejecuta 17_migrar_valores_cuota.py")
            serie = next((s for s in FUND_CONFIG[fund_key]["preferred_series"] if s in disponibles), None)
            if serie is None:
                patrimonio = pd.read_sql_query("""
                    SELECT serie AS SERIE, json_extract(datos_json, '$.PATRIMONIO_NETO') AS PATRIMONIO_NETO
                    FROM valores_cuota WHERE run_fm=?
                """, db, params=(run,))
                serie = choose_series(patrimonio, fund_key)
            filas = db.execute("""
                SELECT fecha, valor_cuota_exacto, datos_json FROM valores_cuota
                WHERE run_fm=? AND serie=? AND fecha BETWEEN ? AND ? ORDER BY fecha
            """, (run, serie, start.isoformat(), end.isoformat()))
            # Conservar los campos CMF adicionales y el orden de columnas del informe.
            registros = []
            for fecha, valor, datos in filas:
                registro = json.loads(datos)
                registro.update(RUN_FM=run, SERIE=serie, FECHA_INF=fecha.replace("-", ""), VALOR_CUOTA=valor)
                registros.append(registro)
            df = pd.DataFrame.from_records(registros)
    except (sqlite3.Error, pd.errors.DatabaseError) as exc:
        raise RuntimeError(f"Error al consultar {DATABASE_PATH}. Verifica la migración 17. {exc}") from exc
    if df.empty:
        raise RuntimeError(f"Sin cuotas para {fund_key}, serie {serie}, entre {start} y {end}")
    return df.replace("", np.nan), serie


def load_fund_data(fund_key: str, start: date, end: date, *, source: str | None = None) -> tuple[pd.DataFrame, str]:
    origen = FUND_DATA_SOURCE if source is None else source
    if origen == "sqlite":
        df, serie = _load_sqlite(fund_key, start, end)
    elif origen == "txt":
        df, serie = _load_txt(fund_key)
    else:
        raise ValueError(f"FUND_DATA_SOURCE debe ser sqlite o txt. Se recibió {origen!r}")

    df["date"] = pd.to_datetime(df["FECHA_INF"], format="%Y%m%d", errors="coerce")
    df = df.dropna(subset=["date"])
    df = df[(df["date"] >= pd.Timestamp(start)) & (df["date"] <= pd.Timestamp(end))].copy()

    for col in [
        "VALOR_CUOTA", "PATRIMONIO_NETO", "ACTIVO_TOT",
        "CUOTAS_APORTADAS", "CUOTAS_RESCATADAS", "CUOTAS_EN_CIRCULACION",
        "NUM_PARTICIPES", "REM_FIJA", "REM_VARIABLE", "GASTOS_AFECTOS",
        "GASTOS_NO_AFECTOS", "COMISION_INVERSION", "COMISION_RESCATE",
    ]:
        if col in df.columns:
            df[col] = df[col].map(safe_float)

    df = df.sort_values("date").drop_duplicates(subset=["date"], keep="last").set_index("date")
    df["valor_cuota"] = df["VALOR_CUOTA"].astype(float)
    df = df[df["valor_cuota"].notna() & (df["valor_cuota"] > 0)].copy()

    print(f"  [{origen}] {fund_key}: {len(df)} filas, serie={serie}")
    return df, serie
