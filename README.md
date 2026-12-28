# Piloto Bolsa Multiagente

Aplicación educativa para consultar una acción, recopilar datos de mercado y noticias en paralelo, y generar un informe estratégico en español. La interfaz principal usa Streamlit y Google Agent Development Kit (ADK). Opcionalmente, los dictámenes se guardan en BigQuery y se consultan desde una aplicación Flask separada.

> **Aviso:** este proyecto es un piloto educativo, no asesoramiento financiero. Los datos se obtienen de Yahoo Finance y pueden tener retrasos, errores o limitaciones de disponibilidad.

## Funcionalidades

- Consulta de cotizaciones e histórico de hasta seis meses mediante `yfinance`.
- Cálculo de variaciones, SMA20/SMA50, RSI-14, volatilidad anualizada y drawdown desde el máximo de seis meses; también intenta obtener PER y capitalización.
- Obtención de titulares recientes y resumen de su tono.
- Coordinación ADK: agentes de mercado y noticias trabajan en paralelo; un agente estratega sintetiza sus resultados.
- Interfaz Streamlit con gráficos, consultas sugeridas, trazas opcionales y sesiones de análisis.
- Persistencia opcional de dictámenes en BigQuery.
- Buscador web separado para recuperar los últimos dictámenes, filtrarlos por texto y ticker, y ver su contenido.

## Arquitectura

| Ruta | Responsabilidad |
| --- | --- |
| `app.py` | Aplicación Streamlit principal y coordinación de la ejecución ADK. |
| `analista_bolsa/agent.py` | Definición del equipo de agentes y del modelo Gemini. |
| `analista_bolsa/tools.py` | Herramientas para consultar datos, indicadores y noticias de Yahoo Finance. |
| `storage.py` | Esquema y escritura de dictámenes en BigQuery. |
| `buscador/app.py` | Aplicación Flask de búsqueda de dictámenes almacenados. |
| `requirements.txt` | Dependencias de la aplicación principal. |
| `buscador/requirements.txt` | Dependencias del buscador. |
| `Dockerfile` | Imagen de la aplicación Streamlit. |
| `buscador/Dockerfile` | Imagen del buscador Flask. |
| `test_bolsa_tools.py` | Comprobación manual de las herramientas contra Yahoo Finance. |

El buscador y el analista son servicios independientes. El buscador requiere que ya exista la tabla de BigQuery y que el analista haya guardado al menos un dictamen.

## Requisitos

- Python 3.10 o posterior (las imágenes Docker usan Python 3.12).
- Una clave de Gemini o un proyecto/configuración de Google Cloud compatible con Vertex AI.
- Para persistencia y búsqueda: proyecto de Google Cloud con BigQuery habilitado y credenciales con permisos adecuados.
- Docker solo si se van a construir/ejecutar las imágenes.

## Configuración

La aplicación principal carga `analista_bolsa/.env` al importar el módulo del agente. El buscador carga `buscador/.env`. Crea esos archivos localmente; **no los subas al repositorio**.

### Analista principal

Ejemplo para usar una clave de Gemini:

```dotenv
GOOGLE_GENAI_USE_VERTEXAI=FALSE
GOOGLE_API_KEY=REEMPLAZAR_POR_TU_CLAVE
GEMINI_MODEL=gemini-3.5-flash-lite

# BigQuery es opcional para analizar; necesario para guardar dictámenes.
BQ_PROJECT_ID=tu-proyecto
BQ_DATASET=bolsa_piloto
BQ_TABLE=dictamenes_estrategicos
BQ_LOCATION=us-central1

# Opcional: URL pública del servicio buscador para mostrar un enlace en la interfaz.
BUSCADOR_URL=
```

Si usas Vertex AI en lugar de una clave de Gemini, configura `GOOGLE_GENAI_USE_VERTEXAI=TRUE` y la configuración/credenciales de Google Cloud que requiera tu entorno. No incluyas claves privadas ni archivos de cuentas de servicio en el repositorio.

`GEMINI_MODEL` es opcional; si no se define, el agente utiliza `gemini-3.5-flash-lite`. `BQ_PROJECT_ID` es obligatorio para habilitar BigQuery. El resto de los valores de BigQuery tienen los valores predeterminados indicados arriba.

### Buscador

Crea `buscador/.env`:

```dotenv
BQ_PROJECT_ID=tu-proyecto
BQ_DATASET=bolsa_piloto
BQ_TABLE=dictamenes_estrategicos
BQ_LOCATION=us-central1
```

El buscador consulta BigQuery en modo lectura. La aplicación principal necesita permisos para crear/cargar en la tabla; el buscador necesita permisos para ejecutar consultas y leerla. Para desarrollo local con Google Cloud, configura Application Default Credentials, por ejemplo con `gcloud auth application-default login`.

## Ejecución local en Windows (PowerShell)

Desde la raíz del proyecto:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
streamlit run app.py
```

Abre la URL local que Streamlit muestre, normalmente `http://localhost:8501`.

Para ejecutar también el buscador, abre otra terminal:

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install -r buscador\requirements.txt
python buscador\app.py
```

El buscador escucha por defecto en el puerto `8081`; abre `http://localhost:8081`. Si prefieres iniciarlo desde la carpeta `buscador`, activa el entorno virtual con `..\.venv\Scripts\Activate.ps1`, instala `requirements.txt` y ejecuta `python app.py`.

## Prueba manual

```powershell
.\.venv\Scripts\Activate.ps1
python test_bolsa_tools.py
```

Este archivo no es una prueba unitaria aislada: realiza consultas reales a Yahoo Finance y requiere conexión de red. Yahoo puede limitar o cambiar la respuesta. No ejecuta por sí mismo el flujo completo de los agentes ni escribe en BigQuery.

## Datos guardados en BigQuery

La aplicación escribe en la tabla configurada como `BQ_PROJECT_ID.BQ_DATASET.BQ_TABLE`, creándola si no existe. Cada fila almacena el identificador y fecha del dictamen, ticker, nombre, moneda, precio, variación diaria, tendencia, RSI, pregunta, resúmenes de mercado/noticias, dictamen, modelo y texto normalizado para búsquedas. El buscador devuelve como máximo los 25 resultados más recientes y permite filtrar por ticker y coincidencia literal en el texto normalizado.

## Docker

Construye y ejecuta el analista desde la raíz:

```powershell
docker build -t piloto-bolsa .
docker run --rm -p 8080:8080 --env-file analista_bolsa\.env piloto-bolsa
```

El analista escucha en el puerto `8080` del contenedor. Construye el buscador usando `buscador` como contexto:

```powershell
docker build -t piloto-buscador .\buscador
docker run --rm -p 8081:8081 --env-file buscador\.env piloto-buscador
```

Los archivos `.env` deben existir localmente al ejecutar `docker run`; las reglas `.dockerignore` evitan incluirlos en las imágenes. Para despliegues en Cloud Run u otro servicio, configura las variables y credenciales mediante el gestor de secretos/identidad del entorno, no copiando secretos dentro de la imagen.

## Seguridad y publicación

- No guardes claves en código, README, capturas, historial de comandos ni archivos versionados.
- `.gitignore` excluye entornos virtuales, cachés, archivos `.env` (con excepción de `.env.example`), estado local de ADK, secretos de Streamlit y formatos comunes de claves/credenciales.
- Los `.dockerignore` también excluyen los secretos de los contextos de construcción.
- Las reglas de ignore no eliminan archivos que ya estén versionados ni detectan toda credencial escrita directamente en código. Antes de publicar, revisa `git status` y los archivos preparados para el commit.
- Si una clave se subió alguna vez, revócala o rótala en el proveedor aunque después la borres del repositorio.
