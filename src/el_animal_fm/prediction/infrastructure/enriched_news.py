"""Consultas de noticias para predicción, sin crear ni modificar la base."""
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import date
from itertools import groupby

from el_animal_fm.news.application.normalization.news_normalizer import normalized_quote_count
from el_animal_fm.prediction.infrastructure.output_paths import DATABASE_PATH


@contextmanager
def open_news_database():
    try:
        with closing(sqlite3.connect(DATABASE_PATH.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            yield db
    except sqlite3.Error as exc:
        raise RuntimeError(
            f"No se pudieron leer noticias de {DATABASE_PATH}. Verifica los pasos 15 y 16. {exc}"
        ) from exc


def common_news_dates(sources):
    """Días con al menos un artículo enriquecido en cada medio solicitado."""
    with open_news_database() as db:
        common = None
        for source in sources:
            days = {date.fromisoformat(row[0]) for row in db.execute("""
                SELECT DISTINCT n.fecha_publicacion
                FROM medios m JOIN noticias n ON m.id=n.medio_id
                WHERE m.codigo=? AND EXISTS (
                    SELECT 1 FROM noticias_enriquecimiento e WHERE e.noticia_id=n.id
                )
            """, (source,))}
            common = days if common is None else common & days
        return common or set()


def enriched_days(db, source, start, end):
    # Una sola versión por noticia. Los instantes sin fecha quedan al final.
    rows = db.execute("""
        SELECT n.fecha_publicacion, n.hora_publicacion, n.metadatos_json, e.features_json, n.contenido_limpio
        FROM medios m JOIN noticias n ON m.id=n.medio_id
        JOIN noticias_enriquecimiento e ON e.rowid=(
            SELECT v.rowid FROM noticias_enriquecimiento v WHERE v.noticia_id=n.id
            ORDER BY v.procesamiento_utc DESC, v.rowid DESC LIMIT 1
        )
        WHERE m.codigo=? AND n.fecha_publicacion BETWEEN ? AND ?
        ORDER BY n.fecha_publicacion, n.id
    """, (source, start.isoformat(), end.isoformat()))
    for day, group in groupby(rows, key=lambda row: row[0]):
        articles = []
        for _, clock, metadata, features, body in group:
            raw = json.loads(metadata)
            raw.update(published_date=day, published_time=clock)
            # Las primeras migraciones podían conservar el contador del parser
            # cuando la normalización cambiaba solo los metadatos.
            if body and "quote_count" in raw:
                raw["quote_count"] = normalized_quote_count(body)
            articles.append({"raw": raw, "features": json.loads(features)})
        yield date.fromisoformat(day), articles
