"""Importa el historial diario en el esquema v1. No modifica los archivos fuente.

Ejecutar con python3 16_migrar_noticias.py. Cada archivo se confirma por separado.
El original diario prevalece al normalizar. Si cambia el texto o la publicación,
se eliminan los enriquecimientos de esa noticia, incluso con --solo-originales.
La ejecución completa importa después los enriquecimientos compatibles disponibles.
Si hay errores, revisar la consola, corregir la causa y repetir el comando.
"""
import argparse
import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ / "src"))
from el_animal_fm.news.infrastructure.article_integrity import article_key, correct_article, CHILE

ORIGINAL = "noticias_dia.txt"
ENRIQUECIDO = "noticias_dia_enriquecidas.txt"
MEDIOS = ("biobio", "mostrador")
CAMPOS = {
    "article_id": "id_externo", "title": "titulo", "subtitle": "subtitulo",
    "lead": "bajada", "author_name": "autor", "main_section": "seccion",
    "subsection": "subseccion", "body_text_raw": "contenido_original",
    "body_text_clean": "contenido_limpio",
}


def serializar(valor):
    return json.dumps(valor, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def utc(valor):
    if not valor or len(valor) == 10:
        return None
    instante = datetime.fromisoformat(valor)
    if instante.tzinfo is None:
        instante = instante.replace(tzinfo=CHILE)
    return instante.astimezone(timezone.utc).isoformat()


def buscar_noticia(db, medio, clave):
    fila = db.execute("""
        SELECT id, medio_id, descarga_utc, fecha_publicacion, hora_publicacion,
               titulo, subtitulo, bajada, coalesce(nullif(contenido_limpio, ''), contenido_original)
        FROM noticias WHERE clave_url=?
    """, (clave,)).fetchone()
    if fila and fila[1] != medio:
        raise ValueError(f"URL asociada a otro medio — {clave}")
    return fila


def datos_enriquecibles(raw):
    return (raw["published_date"], raw["published_time"] or None, raw.get("title"),
            raw.get("subtitle"), raw.get("lead"),
            raw.get("body_text_clean") or raw.get("body_text_raw"))


def guardar_original(db, medio, clave, raw, tecnico, meta, resumen):
    url = (raw.get("url") or "").strip() or raw["canonical_url"].strip()
    canonica = raw.get("canonical_url") or None
    extras = raw.copy()
    campos = {col: extras.pop(k, None) for k, col in CAMPOS.items()}
    for k in ("url", "canonical_url", "published_date", "published_time"):
        extras.pop(k, None)
    campos.update(
        medio_id=medio, clave_url=clave, url=url, url_canonica=canonica,
        fecha_publicacion=raw["published_date"], hora_publicacion=raw["published_time"] or None,
        publicacion_utc=utc(raw["published_at"]), descarga_utc=utc(raw.get("scraped_at")),
        version_parser=tecnico.get("parser_version") or meta.get("parser_version"),
        metadatos_json=serializar(extras), tecnico_json=serializar(tecnico),
    )
    previa = buscar_noticia(db, medio, clave)
    if not previa:
        columnas = ",".join(campos)
        parametros = ",".join(":" + k for k in campos)
        cursor = db.execute(f"INSERT INTO noticias ({columnas}) VALUES ({parametros})", campos)
        noticia = cursor.lastrowid
        resumen["noticias nuevas"] += 1
    else:
        noticia = previa[0]
        if previa[3:] == datos_enriquecibles(raw):
            resumen["noticias existentes"] += 1
        else:
            descarga = campos["descarga_utc"]
            if previa[2] and (not descarga or datetime.fromisoformat(descarga) < datetime.fromisoformat(previa[2])):
                raise ValueError(f"SQLite contiene una descarga más reciente — {clave}")
            if previa[-1] and not (campos["contenido_limpio"] or campos["contenido_original"]):
                raise ValueError(f"Se intentó reemplazar una noticia con texto vacío — {clave}")
            actualizar = ", ".join(f"{k}=:{k}" for k in campos if k not in ("medio_id", "clave_url"))
            db.execute(f"UPDATE noticias SET {actualizar} WHERE id=:id", dict(campos, id=noticia))
            # Todas las versiones dependen del contenido anterior. La transacción
            # diaria revierte también esta invalidación si falla otro artículo.
            invalidados = db.execute(
                "DELETE FROM noticias_enriquecimiento WHERE noticia_id=?", (noticia,)
            ).rowcount
            resumen["enriquecimientos invalidados"] += invalidados
            resumen["noticias actualizadas"] += 1

    cursor = db.execute("""
        INSERT INTO urls (url, medio_id, noticia_id, url_canonica, fecha_deteccion_utc)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(url) DO UPDATE SET noticia_id=excluded.noticia_id
        WHERE urls.noticia_id IS NULL AND urls.medio_id=excluded.medio_id
    """, (url, medio, noticia, canonica, campos["descarga_utc"]))
    if cursor.rowcount:
        resumen["URLs vinculadas"] += 1
    elif db.execute("SELECT medio_id, noticia_id FROM urls WHERE url=?", (url,)).fetchone() != (medio, noticia):
        raise ValueError(f"Enlace en conflicto — {url}")


def guardar_enriquecimiento(db, medio, clave, raw, features, meta, resumen):
    fila = buscar_noticia(db, medio, clave)
    if not fila:
        raise ValueError(f"Falta la noticia original — {clave}")
    noticia = fila[0]
    if fila[3:] != datos_enriquecibles(raw):
        raise ValueError(f"Enriquecimiento desactualizado — {clave}")
    if not isinstance(features, dict) or not features:
        raise ValueError(f"Faltan variables de enriquecimiento — {clave}")
    version = features.get("dictionary_version") or meta.get("features_dictionary_version") or "desconocida"
    algoritmo = meta.get("features_algorithm_version") or "historico_sin_version"
    db.execute("INSERT INTO diccionarios(version) VALUES (?) ON CONFLICT(version) DO NOTHING", (version,))
    cursor = db.execute("""
        INSERT INTO noticias_enriquecimiento
            (noticia_id, diccionario_id, version_algoritmo, procesamiento_utc, features_json)
        SELECT ?, id, ?, ?, ? FROM diccionarios WHERE version=?
        ON CONFLICT(noticia_id, diccionario_id, version_algoritmo) DO NOTHING
    """, (noticia, algoritmo, utc(meta.get("features_generated_at")), serializar(features), version))
    resumen["enriquecimientos nuevos" if cursor.rowcount else "enriquecimientos existentes"] += 1


def importar_archivo(db, ruta, medio):
    with ruta.open(encoding="utf-8-sig") as archivo:
        datos = json.load(archivo)
    if not isinstance(datos, dict) or not isinstance(datos.get("articles"), list):
        raise ValueError("Se esperaba una lista de artículos")
    meta = datos.get("metadata") or {}
    dia = datetime.strptime(ruta.parent.name, "%d_%m_%Y").date()
    resumen = Counter()
    with db:
        db.execute("BEGIN IMMEDIATE")
        for numero, articulo in enumerate(datos["articles"], 1):
            try:
                corregido, fecha = correct_article(articulo)
                if fecha != dia:
                    raise ValueError(f"Publicación de {fecha} en carpeta de {dia}")
                raw = corregido["raw"]
                clave = article_key(corregido)
                if ruta.name == ORIGINAL:
                    guardar_original(db, medio, clave, raw, articulo.get("technical") or {}, meta, resumen)
                else:
                    guardar_enriquecimiento(db, medio, clave, raw, articulo.get("features"), meta, resumen)
            except (ValueError, TypeError, KeyError, AttributeError, sqlite3.IntegrityError) as error:
                raise ValueError(f"Artículo {numero} — {error}") from error
    return resumen


def migrar(raiz, solo_originales=False):
    base = raiz / "database" / "el_animal.db"
    resumen = Counter()
    with closing(sqlite3.connect(base.as_uri() + "?mode=rw", uri=True, timeout=30)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        if db.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("Se requiere la versión 1 del esquema de 15_crear_base_datos.py")
        medios = dict(db.execute("SELECT codigo, id FROM medios"))
        for nombre in MEDIOS:
            if nombre not in medios or not any((raiz / nombre).glob("??_??_????/" + ORIGINAL)):
                raise ValueError(f"Falta el medio o su historial diario — {nombre}")
        for tipo in ([ORIGINAL] if solo_originales else [ORIGINAL, ENRIQUECIDO]):
            for nombre in MEDIOS:
                rutas = sorted((raiz / nombre).glob("??_??_????/" + tipo))
                total = len(rutas)
                print(f"\n{nombre} — {tipo} — {total} archivos", flush=True)
                for i, ruta in enumerate(rutas, 1):
                    try:
                        resumen.update(importar_archivo(db, ruta, medios[nombre]))
                        resumen["archivos procesados"] += 1
                    except (OSError, ValueError) as error:
                        resumen["archivos con error"] += 1
                        print(f"\nArchivo omitido completo — {ruta} — {error}", file=sys.stderr, flush=True)
                    if sys.stdout.isatty() or i == 1 or i % 25 == 0 or i == total:
                        print(f"[{i}/{total}] {i/total:6.1%} | {ruta.parent.name} | "
                              f"{resumen['noticias nuevas']} noticias nuevas | "
                              f"{resumen['noticias actualizadas']} actualizadas | "
                              f"{resumen['enriquecimientos nuevos']} enriquecimientos nuevos",
                              end="\r" if sys.stdout.isatty() and i < total else "\n", flush=True)
        print("\nVerificando la base de datos…", flush=True)
        if db.execute("PRAGMA foreign_key_check").fetchone() or db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("La verificación de integridad de SQLite detectó errores")
        for etiqueta, cantidad in resumen.items():
            print(f"{etiqueta.capitalize()} — {cantidad}")
        for codigo, cantidad in db.execute("""
            SELECT medios.codigo, count(noticias.id) FROM medios
            LEFT JOIN noticias ON noticias.medio_id=medios.id GROUP BY medios.id
        """):
            print(f"Total en SQLite de {codigo} — {cantidad}")
    return int(bool(resumen["archivos con error"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--solo-originales", action="store_true", help="Omitir los archivos enriquecidos")
    args = parser.parse_args()
    try:
        sys.exit(migrar(RAIZ, args.solo_originales))
    except (sqlite3.Error, ValueError, OSError) as error:
        sys.exit(f"Migración detenida — {error}")
    except KeyboardInterrupt:
        sys.exit("Migración interrumpida. Vuelve a ejecutar para continuar.")
