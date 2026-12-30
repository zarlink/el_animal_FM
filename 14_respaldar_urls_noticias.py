"""Añade al respaldo las URL nuevas de los archivos diarios de ambos medios.

Ejecutar una vez al mes con python3 14_respaldar_urls_noticias.py.
"""

import csv
import json
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit


RAIZ = Path(__file__).resolve().parent
RESPALDO = RAIZ / "respaldo_urls_noticias.csv"
COLUMNAS = ["medio", "fecha_publicacion", "url", "url_canonica"]
MEDIOS = ("biobio", "mostrador")


def leer_respaldo():
    conocidas = set()
    if not RESPALDO.exists() or RESPALDO.stat().st_size == 0:
        return conocidas, True, False

    with RESPALDO.open(encoding="utf-8-sig", newline="") as archivo:
        lector = csv.reader(archivo, strict=True)
        if next(lector, None) != COLUMNAS:
            raise ValueError(f"Encabezado incompatible en {RESPALDO}")
        for fila in lector:
            if not fila:
                continue
            if len(fila) != len(COLUMNAS) or not fila[2].strip():
                raise ValueError(f"Fila incompleta en {RESPALDO}, línea {lector.line_num}")
            conocidas.add(fila[2].strip())

    with RESPALDO.open("rb") as archivo:
        archivo.seek(-1, 2)
        falta_salto = archivo.read(1) not in (b"\n", b"\r")
    return conocidas, False, falta_salto


def main():
    print("Leyendo el respaldo de URLs…", flush=True)
    conocidas, escribir_encabezado, falta_salto = leer_respaldo()
    print(f"URLs ya respaldadas — {len(conocidas)}", flush=True)
    interactivo = sys.stdout.isatty()
    nuevas = []
    cantidades = Counter()
    for medio in MEDIOS:
        archivos = sorted((RAIZ / medio).glob("??_??_????/noticias_dia.txt"))
        if not archivos:
            raise FileNotFoundError(f"No se encontraron archivos diarios de {medio}")
        total = len(archivos)
        print(f"Revisando {total} archivos diarios de {medio}…", flush=True)
        for indice, ruta in enumerate(archivos, 1):
            with ruta.open(encoding="utf-8-sig") as archivo:
                datos = json.load(archivo)
            for numero, articulo in enumerate(datos["articles"], 1):
                raw = articulo.get("raw", articulo)
                canonica = (raw.get("canonical_url") or "").strip()
                url = (raw.get("url") or "").strip() or canonica
                partes = urlsplit(url)
                if partes.scheme not in ("http", "https") or not partes.hostname:
                    raise ValueError(f"URL inválida en {ruta}, artículo {numero}")
                if url in conocidas:
                    continue
                conocidas.add(url)
                nuevas.append((medio, raw.get("published_date") or "", url, canonica))
                cantidades[medio] += 1
            if interactivo or indice == 1 or indice % 25 == 0 or indice == total:
                print(
                    f"{medio} [{indice}/{total}] {indice / total:6.1%} | "
                    f"{ruta.parent.name} | {cantidades[medio]} URLs nuevas",
                    end="\r" if interactivo and indice < total else "\n",
                    flush=True,
                )

    # Completar la lectura antes de abrir el respaldo para escritura.
    if nuevas:
        print(f"Agregando {len(nuevas)} URLs al CSV…", flush=True)
        with RESPALDO.open("a", encoding="utf-8", newline="") as archivo:
            escritor = csv.writer(archivo)
            if falta_salto:
                archivo.write("\n")
            if escribir_encabezado:
                escritor.writerow(COLUMNAS)
            escritor.writerows(sorted(nuevas))
    else:
        print("El respaldo ya está al día.")

    for medio in MEDIOS:
        print(f"{medio} — {cantidades[medio]} URL nuevas")
    print(f"Total de URL únicas en el respaldo — {len(conocidas)}")
    print(RESPALDO)


if __name__ == "__main__":
    main()
