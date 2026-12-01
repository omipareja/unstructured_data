# Datos no estructurados — Taller 1

Análisis de los tuits de la campaña electoral de Estados Unidos en 2016 (`election-tweets-2016`). El trabajo está en `taller_1.ipynb`.

El corpus tiene 6444 tuits. El texto original queda en `data/election_tweets_2016.csv`.

## Qué hace el notebook

1. **Procesamiento del corpus.** Pasa el texto a minúsculas, quita URLs, emojis y caracteres especiales, tokeniza, elimina stopwords, lematiza y aplica stemming. Con los stems arma un inventario de términos.
2. **Análisis sintáctico.** Con spaCy (`en_core_web_sm`) etiqueta las categorías gramaticales (POS), identifica sujeto, verbo principal y objetos, y dibuja el árbol de dependencias de tres tuits cortos. Esta parte usa el texto procesado, que conserva el orden de las palabras.
3. **Entidades nombradas.** Detecta personas, organizaciones y lugares sobre el texto original (`df["Content"]`). El texto lematizado ya no tiene mayúsculas ni puntuación, y spaCy las necesita para reconocer esas entidades. El notebook resume las entidades más frecuentes, la distribución por tipo (conteo y porcentaje) y muestra ejemplos anotados.

## Cómo ejecutarlo

El entorno usa **Python 3.12** y [uv](https://docs.astral.sh/uv/).

```bash
# Instalar uv si no está en el sistema
curl -LsSf https://astral.sh/uv/install.sh | sh

# Fijar el intérprete del proyecto
uv python install 3.12
uv python pin 3.12

# Crear el entorno e instalar dependencias
uv venv --python 3.12
uv pip install -r requirements.txt

# Datos de NLTK que usa el notebook
uv run python -m nltk.downloader punkt stopwords wordnet

# Abrir el taller
uv run jupyter notebook taller_1.ipynb
```

`uv python pin 3.12` deja un archivo `.python-version`. A partir de ahí, `uv run` usa esa versión.

El modelo de inglés `en_core_web_sm` está en `requirements.txt`. La primera celda carga el corpus con Orange Text; si ese paquete no está instalado, el CSV de `data/` ya tiene los tuits.

Ejecuta las celdas en orden. Las estadísticas de entidades usan el resultado de la celda de NER.

## Material de clase

- `notebook_ADNE_01.ipynb`
- `notebook_ADNE_02.ipynb`
- `notebook_ADNE_03_collocations.ipynb`
