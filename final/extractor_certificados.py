"""
extractor_certificados.py
=========================

Procesador de **certificados de libertad y tradición** (Superintendencia de
Notariado y Registro de Colombia).

Dada una carpeta con archivos PDF de certificados, extrae para cada uno los
siguientes campos y los guarda en un CSV con el mismo formato que
`certificados_extraidos.csv`:

    - Matrícula inmobiliaria
    - Código catastral
    - Área de terreno
    - Dirección del inmueble
    - NUPRE
    - Área de construcción
    - Nombre del último propietario

Cómo funciona (resumen)
-----------------------
1. **Lectura del texto**: se intenta con `pdfplumber` (PDF con texto nativo).
   Si el texto extraído es muy corto (PDF escaneado), se rasteriza cada página
   con `pypdfium2` y se aplica OCR con `rapidocr-onnxruntime`.
2. **Extracción de campos**: sobre el texto se aplican las expresiones
   regulares definidas en las constantes `RE_*` (ver sección "Constantes").
   Las reglas más complejas (dirección y último propietario) se resuelven con
   funciones dedicadas que recorren el bloque correspondiente del documento.
3. **Salida**: se escribe un CSV (UTF-8 con BOM, para abrirlo bien en Excel)
   con una fila por PDF. El `ID` es el nombre del archivo sin extensión.

Uso
---
Opción A - ubicarse en la carpeta con los PDF y ejecutar el script sin argumentos:

    cd ruta/a/la/carpeta
    python extractor_certificados.py

   Si en el directorio actual no hay PDF, el script pide la ruta de la carpeta.

Opción B - pasar la carpeta como argumento:

    python extractor_certificados.py ruta/a/la/carpeta --salida resultado.csv

Opción C - desde Python:

    from extractor_certificados import procesar_carpeta, guardar_csv
    filas = procesar_carpeta("ruta/a/la/carpeta")
    guardar_csv(filas, "salida.csv")

Dependencias
------------
    pip install pdfplumber pypdfium2 rapidocr-onnxruntime
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import sys
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Configuración general
# ---------------------------------------------------------------------------

#: Columnas del CSV de salida, en el orden exacto de `certificados_extraidos.csv`.
COLUMNAS_SALIDA: List[str] = [
    "ID",
    "Matrícula inmobiliaria",
    "Código catastral",
    "Área de terreno",
    "Dirección del inmueble",
    "NUPRE",
    "Área de construcción",
    "Nombre del último propietario",
]

#: Si el texto nativo del PDF tiene menos caracteres que esto, se asume
#: que es un escaneo y se usa OCR.
UMBRAL_CARACTERES_TEXTO = 200

#: Factor de escala al rasterizar páginas escaneadas para el OCR.
ESCALA_RASTERIZADO = 3

# ---------------------------------------------------------------------------
# Constantes: expresiones regulares para cada dato
# ---------------------------------------------------------------------------
# Todas se compilan con IGNORECASE. Los nombres siguen el patrón RE_<CAMPO>.

# Matrícula inmobiliaria: aparece como "Nro Matrícula: 100-252118" en la
# primera página. Formato típico: 2-3 dígitos, guion, 3 o más dígitos.
RE_MATRICULA = r"N[ro]*\.?\s*MATR[IÍ]CULA\s*:?\s*([\dOo]{2,3}\s*-\s*[\dOo]{3,})"

# Código catastral: "CODIGO CATASTRAL: 630010101000002650018000000000".
# Puede traer guiones (ej. 01-00-0108-0003-000). Se excluye "COD CATASTRAL ANT".
RE_CODIGO_CATASTRAL = r"C[OÓ]DIGO\s*CATASTRAL\s*:?\s*([0-9][0-9\-]{7,}[0-9])"

# NUPRE: código alfanumérico de 11 caracteres (3 letras, dígitos, letras).
# El límite de 8 a 12 caracteres evita capturar palabras como "ACTIVO".
RE_NUPRE = r"NUPRE\s*:?\s*([A-Z0-9]{8,12})\b"

# Área de terreno: en la descripción del inmueble aparece como
# "con área de 36.75 M2" (o "un área de 59.89 MTS2"). Se permiten espacios
# faltantes porque el OCR suele pegar las palabras ("conareade36.75M2").
RE_AREA_TERRENO = (
    r"(?:con|un)\s*[aá]\s*rea\s*(?:d\s*e\s*)?([0-9]+(?:[.,][0-9]+)?)"
    r"\s*(?:M\s*2|MTRS?\s*2|MTS\s*2|MTS|M²)"
)

# Área construida con valor decimal: "AREA CONSTRUIDA DE 51.71 M2".
RE_AREA_CONSTRUCCION = (
    r"AREA\s*CONSTRUIDA\s*DE\s*([0-9]+(?:[.,][0-9]+)?)\s*M\s*2"
)

# Área construida en el bloque "AREA Y COEFICIENTE", dividida en metros y
# centímetros cuadrados: "AREA CONSTRUIDA - METROS CUADRADOS: 55 CENTIMETROS:"
# y en la línea siguiente "CUADRADOS79" (= 55.79 m2). Si no hay número, vacío.
RE_AREA_CONSTRUCCION_METROS = (
    r"AREA\s*CONSTRUIDA\s*-?\s*METROS\s*CUADRADOS\s*:?\s*(\d+)"
    r"\s*CENTIMETROS\s*:?\s*(?:CUADRADOS)?\s*:?\s*(\d{1,2})?"
)

# Inicio y fin del bloque "DIRECCION DEL INMUEBLE".
RE_DIRECCION_INICIO = r"DIRECC\w*\s*(?:DEL\s*)?INMUEBLE"
RE_DIRECCION_FIN = (
    r"DETERMINACI|DESTINACI|MATRICULA\s*ABIERTA|ANOTACI|NRO\s*TOTAL|SALVEDADES|COMPLEMENTACI"
)
# Líneas que se ignoran dentro del bloque de dirección: tipo de predio y
# encabezados/pies de página que se repiten en cada hoja del certificado.
RE_DIRECCION_IGNORAR = (
    r"TIPO\s*(?:DE)?\s*PREDIO|TP[OI]\s*(?:DE)?\s*PREDIO|VALIDEZ|OFICINA\s*DE\s*REGISTRO|SUPERINTENDENCIA|"
    r"CERTIFICADO\s*DE\s*TRADICI|CAMSCANNER|MATRICULA\s*INMOBILIARIA|LA\s*GUARDA|"
    r"CERTIFICADO\s*GENERADO|PAGINA\s*\d|IMPRESO|TURNO"
)
# Prefijo de enumeración de direcciones: "1) ", "2) ", etc.
RE_PREFIJO_ENUMERACION = r"^\s*\d+\)\s*"

# Anotaciones: cada una empieza con "ANOTACION: Nro 003 Fecha: ...".
#   La tolerancia "ANOTA\w*" cubre errores típicos del OCR ("ANOTAClON").
RE_ANOTACION = r"ANOTA\w*\s*:?\s*N\w*\s*[.:]?\s*(\d+)"
# Fin del bloque de anotaciones (no pertenece a la última anotación).
RE_FIN_ANOTACIONES = r"NRO\s*TOTAL\s*DE\s*ANOTACIONES|SALVEDADES|SUPERINTENDENCIA|LA\s*GUARDA"
# Anotaciones que NO transfieren el dominio (hipotecas, embargos, limitaciones,
# cancelaciones...). En ellas el "A:" es un acreedor o beneficiario, no el dueño.
RE_ANOTACION_NO_DOMINIO = (
    r"HIPOTECA|GRAVAMEN|EMBARGO|LIMITACI|AFECTACI|PATRIMONIO|CANCELA|"
    r"DEMANDA|PROHIBICI|ACLARA|PATRIMONIO|SERVIDUMBRE|VALORIZACI"
)
# Parte compradora/titular en una anotación: "A: NOMBRE CC# 123".
RE_PROPIETARIO_A = r"\bA:\s*(.+?)(?=\s*\bA:|$)"
# Tokens que se eliminan del nombre (documento de identidad y marca "X").
RE_DOCUMENTO_IDENTIDAD = r"\b(?:NIT|CC|C\.C\.|T\.I\.|TI)\s*[#.:]*\s*[\d.\-]*"
RE_MARCA_X = r"\s+X\s*$"

# Nota: los campos que no tienen patrón de expresión regular propio (ej. el
# propietario, la dirección) usan las funciones `extraer_direccion` y
# `extraer_propietario`, que recorren bloques completos del documento.

#: Nombre de cada campo tal como aparece en el CSV. Sirve para ordenar las
#: columnas y para que el notebook use los mismos nombres.
CAMPO_MATRICULA = "Matrícula inmobiliaria"
CAMPO_CODIGO_CATASTRAL = "Código catastral"
CAMPO_AREA_TERRENO = "Área de terreno"
CAMPO_DIRECCION = "Dirección del inmueble"
CAMPO_NUPRE = "NUPRE"
CAMPO_AREA_CONSTRUCCION = "Área de construcción"
CAMPO_PROPIETARIO = "Nombre del último propietario"

#: Campos extraídos (todas las columnas excepto el ID).
CAMPOS: List[str] = [c for c in COLUMNAS_SALIDA if c != "ID"]

# ---------------------------------------------------------------------------
# Lectura del texto de los PDF (texto nativo y OCR)
# ---------------------------------------------------------------------------

_ocr_motor = None  # se crea una sola vez porque cargar el modelo tarda


def _obtener_ocr():
    """Devuelve el motor de OCR, creándolo la primera vez (carga perezosa)."""
    global _ocr_motor
    if _ocr_motor is None:
        from rapidocr_onnxruntime import RapidOCR

        _ocr_motor = RapidOCR()
    return _ocr_motor


def leer_texto_nativo(ruta_pdf: str) -> str:
    """Extrae el texto embebido de un PDF usando `pdfplumber`.

    Args:
        ruta_pdf: ruta al archivo PDF.

    Returns:
        Texto de todas las páginas separadas por saltos de línea.
    """
    import pdfplumber

    with pdfplumber.open(ruta_pdf) as pdf:
        return "\n".join((pagina.extract_text() or "") for pagina in pdf.pages)


def ocr_pdf(ruta_pdf: str, escala: float = ESCALA_RASTERIZADO) -> str:
    """Aplica OCR a todas las páginas de un PDF escaneado.

    Cada página se rasteriza con `pypdfium2` y se pasa a `rapidocr`. Las líneas
    reconocidas se unen con saltos de línea.

    Args:
        ruta_pdf: ruta al PDF escaneado.
        escala: factor de rasterizado (más alto = más resolución y más lento).

    Returns:
        Texto reconocido de todas las páginas.
    """
    import numpy as np
    import pypdfium2 as pdfium

    motor = _obtener_ocr()
    documento = pdfium.PdfDocument(ruta_pdf)
    paginas = []
    for i in range(len(documento)):
        imagen = documento[i].render(scale=escala).to_pil().convert("RGB")
        resultado, _ = motor(np.array(imagen))
        paginas.append("\n".join(linea[1] for linea in (resultado or [])))
    return "\n".join(paginas)


def leer_texto_pdf(ruta_pdf: str, cache_dir: Optional[str] = None) -> Tuple[str, str]:
    """Devuelve el texto de un PDF y su fuente ("texto" u "OCR").

    Si `cache_dir` se indica, el texto se guarda en `<cache_dir>/<nombre>.txt`
    y se reutiliza en ejecuciones posteriores (evita repetir el OCR, que es lo
    más lento).

    Args:
        ruta_pdf: ruta al PDF.
        cache_dir: carpeta opcional para cachear el texto.

    Returns:
        Tupla (texto, fuente) donde fuente es "texto" u "OCR".
    """
    nombre = os.path.splitext(os.path.basename(ruta_pdf))[0]
    ruta_cache = os.path.join(cache_dir, nombre + ".txt") if cache_dir else None

    if ruta_cache and os.path.exists(ruta_cache):
        with open(ruta_cache, encoding="utf-8") as f:
            contenido = f.read()
        # La primera línea guarda la fuente: "#fuente=texto" u "#fuente=OCR"
        fuente, _, texto = contenido.partition("\n")
        return texto, fuente.replace("#fuente=", "")

    texto = leer_texto_nativo(ruta_pdf)
    fuente = "texto"
    if len(texto.strip()) < UMBRAL_CARACTERES_TEXTO:
        texto = ocr_pdf(ruta_pdf)
        fuente = "OCR"

    if ruta_cache:
        os.makedirs(cache_dir, exist_ok=True)
        with open(ruta_cache, "w", encoding="utf-8") as f:
            f.write(f"#fuente={fuente}\n{texto}")
    return texto, fuente


# ---------------------------------------------------------------------------
# Limpieza de valores
# ---------------------------------------------------------------------------


def _buscar(patron: str, texto: str) -> Optional[str]:
    """Devuelve el primer grupo capturado por `patron` o None si no hay coincidencia."""
    coincidencia = re.search(patron, texto, re.IGNORECASE)
    return coincidencia.group(1).strip() if coincidencia else None


def limpiar_matricula(valor: Optional[str]) -> str:
    """Normaliza la matrícula: quita espacios y cambia la letra O por cero."""
    if not valor:
        return ""
    limpio = re.sub(r"\s+", "", valor).replace("O", "0").replace("o", "0")
    return limpio


def limpiar_codigo_catastral(valor: Optional[str]) -> str:
    """Devuelve el código catastral tal como viene (solo dígitos y guiones)."""
    return valor.replace(" ", "") if valor else ""


def limpiar_nupre(valor: Optional[str]) -> str:
    """Normaliza el NUPRE en mayúsculas.

    En el formato del NUPRE, las posiciones 4 a 7 son dígitos. El OCR suele
    leer ceros como la letra O en esa zona, así que se corrigen.
    """
    if not valor:
        return ""
    valor = valor.upper()
    if len(valor) == 11:
        valor = valor[:3] + valor[3:7].replace("O", "0") + valor[7:]
    return valor


def limpiar_area(valor: Optional[str]) -> str:
    """Normaliza un área a texto con punto decimal (ej. '36,75' -> '36.75').

    Un área igual a cero se considera "no informada" y devuelve "".
    """
    if not valor:
        return ""
    valor = valor.strip().replace(",", ".")
    # Caso OCR "57.0o": solo conservamos el número.
    coincidencia = re.match(r"\d+(?:\.\d+)?", valor)
    if not coincidencia or float(coincidencia.group(0)) == 0:
        return ""
    return coincidencia.group(0)


def area_metros_centimetros(metros: str, centimetros: Optional[str]) -> str:
    """Combina metros y centímetros cuadrados en un solo valor decimal.

    Ejemplo: metros='55' y centímetros='79' -> '55.79'.
    Sin centímetros devuelve solo los metros.
    """
    if not centimetros:
        return limpiar_area(metros)
    return limpiar_area(f"{int(metros)}.{int(centimetros):02d}")


def extraer_area_construccion(texto: str) -> str:
    """Extrae el área construida probando primero el valor decimal y luego metros+centímetros."""
    valor = _buscar(RE_AREA_CONSTRUCCION, texto)
    if valor:
        return limpiar_area(valor)
    coincidencia = re.search(RE_AREA_CONSTRUCCION_METROS, texto, re.IGNORECASE)
    if not coincidencia:
        return ""
    return area_metros_centimetros(coincidencia.group(1), coincidencia.group(2))


# ---------------------------------------------------------------------------
# Extracción de los campos
# ---------------------------------------------------------------------------


def extraer_direccion(texto: str) -> str:
    """Extrae la dirección del inmueble del bloque "DIRECCION DEL INMUEBLE".

    Recorre las líneas que siguen al encabezado hasta encontrar el siguiente
    bloque del certificado. Quita la enumeración ("1) ", "2) ") y une las
    direcciones encontradas con " | ".

    Returns:
        Direcciones separadas por " | ", o "" si no hay bloque de dirección.
    """
    lineas = texto.splitlines()
    direcciones: List[str] = []
    dentro = False
    for linea in lineas:
        if not dentro:
            if re.search(RE_DIRECCION_INICIO, linea, re.IGNORECASE):
                dentro = True
            continue
        if re.search(RE_DIRECCION_FIN, linea, re.IGNORECASE):
            break
        if re.search(RE_DIRECCION_IGNORAR, linea, re.IGNORECASE):
            continue
        limpia = re.sub(RE_PREFIJO_ENUMERACION, "", linea).strip()
        if len(limpia) >= 4:
            direcciones.append(limpia)
    return " | ".join(direcciones)


def extraer_propietario(texto: str) -> str:
    """Extrae el nombre del último propietario.

    Busca la anotación con el número más alto ("ANOTACION: Nro 00N") que tenga
    partes "A:" (compradoras o titulares) y devuelve esos nombres separados
    por "; ". Los documentos de identificación (NIT, CC, etc.) se eliminan.

    Returns:
        Nombres separados por "; ", o "" si no se encuentra.
    """
    anotaciones = list(re.finditer(RE_ANOTACION, texto, re.IGNORECASE))
    mejor_nro, mejor_bloque = -1, ""
    for i, coincidencia in enumerate(anotaciones):
        inicio = coincidencia.end()
        fin = anotaciones[i + 1].start() if i + 1 < len(anotaciones) else len(texto)
        bloque = texto[inicio:fin]
        corte = re.search(RE_FIN_ANOTACIONES, bloque, re.IGNORECASE)
        if corte:
            bloque = bloque[: corte.start()]
        # Unimos las líneas para que un nombre partido en dos líneas quede completo.
        bloque = re.sub(r"\s+", " ", bloque)
        if not re.search(r"\bA:", bloque):
            continue
        # Se mira solo la especificación del acto (texto antes de "PERSONAS").
        especificacion = re.split(r"PERSONAS\s*QUE", bloque, flags=re.IGNORECASE)[0]
        if re.search(RE_ANOTACION_NO_DOMINIO, especificacion, re.IGNORECASE):
            continue
        nro = int(coincidencia.group(1))
        if nro >= mejor_nro:
            mejor_nro, mejor_bloque = nro, bloque

    if not mejor_bloque:
        return ""
    nombres = []
    for nombre in re.findall(RE_PROPIETARIO_A, mejor_bloque, re.IGNORECASE):
        # Se quitan NIT/CC y la marca "X" que aparece al final de cada parte.
        limpio = re.sub(RE_DOCUMENTO_IDENTIDAD, "", nombre, flags=re.IGNORECASE)
        limpio = re.sub(RE_MARCA_X, "", limpio)
        limpio = re.sub(r"\s+", " ", limpio).strip(" ;,")
        if limpio:
            nombres.append(limpio)
    return "; ".join(dict.fromkeys(nombres))  # quita duplicados conservando el orden


def extraer_campos(texto: str) -> Dict[str, str]:
    """Aplica todas las reglas de extracción sobre el texto de un certificado.

    Args:
        texto: texto completo del certificado (nativo u OCR).

    Returns:
        Diccionario {nombre_campo: valor}. Un campo no encontrado queda en "".
    """
    return {
        CAMPO_MATRICULA: limpiar_matricula(_buscar(RE_MATRICULA, texto)),
        CAMPO_CODIGO_CATASTRAL: limpiar_codigo_catastral(_buscar(RE_CODIGO_CATASTRAL, texto)),
        CAMPO_AREA_TERRENO: limpiar_area(_buscar(RE_AREA_TERRENO, texto)),
        CAMPO_DIRECCION: extraer_direccion(texto),
        CAMPO_NUPRE: limpiar_nupre(_buscar(RE_NUPRE, texto)),
        CAMPO_AREA_CONSTRUCCION: extraer_area_construccion(texto),
        CAMPO_PROPIETARIO: extraer_propietario(texto),
    }


# ---------------------------------------------------------------------------
# Procesamiento de carpetas y salida
# ---------------------------------------------------------------------------


def listar_pdfs(carpeta: str) -> List[str]:
    """Devuelve los nombres de los PDF de una carpeta, ordenados."""
    return sorted(
        f for f in os.listdir(carpeta) if f.lower().endswith(".pdf")
    )


def procesar_pdf(ruta_pdf: str, cache_dir: Optional[str] = None) -> Dict[str, str]:
    """Procesa un único PDF y devuelve su fila de resultados.

    La fila incluye la columna "ID" y los campos de `CAMPOS`, más la clave
    "Fuente del texto" ("texto" u "OCR") para analizar la calidad.
    """
    texto, fuente = leer_texto_pdf(ruta_pdf, cache_dir=cache_dir)
    fila = {"ID": os.path.splitext(os.path.basename(ruta_pdf))[0]}
    fila.update(extraer_campos(texto))
    fila["Fuente del texto"] = fuente
    return fila


def procesar_carpeta(
    carpeta: str,
    cache_dir: Optional[str] = None,
    verbose: bool = True,
) -> List[Dict[str, str]]:
    """Procesa todos los PDF de una carpeta.

    Args:
        carpeta: carpeta que contiene los certificados en PDF.
        cache_dir: carpeta opcional para cachear el texto (acelera re-ejecuciones).
        verbose: si es True, imprime el progreso.

    Returns:
        Lista de diccionarios (una fila por PDF), en orden alfabético por archivo.
    """
    filas = []
    nombres = listar_pdfs(carpeta)
    for i, nombre in enumerate(nombres, start=1):
        if verbose:
            print(f"[{i}/{len(nombres)}] {nombre}", flush=True)
        filas.append(procesar_pdf(os.path.join(carpeta, nombre), cache_dir=cache_dir))
    return filas


def guardar_csv(filas: List[Dict[str, str]], ruta_salida: str) -> None:
    """Guarda las filas en CSV con el mismo formato de `certificados_extraidos.csv`.

    Se usa codificación UTF-8 con BOM para que Excel muestre bien las tildes.
    Solo se escriben las columnas de `COLUMNAS_SALIDA` (las internas se omiten).
    """
    with open(ruta_salida, "w", encoding="utf-8-sig", newline="") as f:
        escritor = csv.DictWriter(f, fieldnames=COLUMNAS_SALIDA, extrasaction="ignore")
        escritor.writeheader()
        escritor.writerows(filas)


def _pedir_carpeta() -> str:
    """Pide al usuario la ruta de la carpeta hasta que contenga PDF."""
    while True:
        ruta = input("Ruta de la carpeta con los certificados (PDF): ").strip().strip('"')
        ruta = os.path.expanduser(ruta)
        if os.path.isdir(ruta) and listar_pdfs(ruta):
            return ruta
        print("  -> No encontré PDF en esa carpeta. Intenta de nuevo.")


def main(argv: Optional[List[str]] = None) -> int:
    """Punto de entrada por línea de comandos.

    Si no se pasa carpeta y el directorio actual tiene PDF, los procesa.
    Si no tiene PDF, pide la ruta de la carpeta.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("carpeta", nargs="?", help="carpeta con los PDF (opcional)")
    parser.add_argument(
        "--salida", default="certificados_extraidos.csv",
        help="nombre del CSV de salida (se guarda dentro de la carpeta procesada)",
    )
    parser.add_argument(
        "--cache", default=None,
        help="carpeta para cachear el texto leído (evita repetir el OCR)",
    )
    args = parser.parse_args(argv)

    if args.carpeta:
        carpeta = args.carpeta
    elif listar_pdfs(os.getcwd()):
        carpeta = os.getcwd()
        print(f"Procesando los PDF del directorio actual: {carpeta}")
    else:
        print("No hay PDF en el directorio actual.")
        print("Puedes ubicarte en la carpeta (cd) y volver a ejecutar, o indicar la ruta aquí.")
        carpeta = _pedir_carpeta()

    if not os.path.isdir(carpeta) or not listar_pdfs(carpeta):
        print(f"Error: no se encontraron PDF en {carpeta}", file=sys.stderr)
        return 1

    filas = procesar_carpeta(carpeta, cache_dir=args.cache)
    ruta_salida = os.path.join(carpeta, args.salida)
    guardar_csv(filas, ruta_salida)
    print(f"Listo: {len(filas)} certificados -> {ruta_salida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
