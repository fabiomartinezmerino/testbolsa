import os
import re
import unicodedata
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template_string, request
from google.api_core.exceptions import NotFound
from google.cloud import bigquery
from markupsafe import Markup, escape

load_dotenv(Path(__file__).resolve().parent / ".env")

app = Flask(__name__)

PROJECT_ID = os.getenv("BQ_PROJECT_ID", "").strip()
DATASET = os.getenv("BQ_DATASET", "bolsa_piloto").strip()
TABLE = os.getenv("BQ_TABLE", "dictamenes_estrategicos").strip()
LOCATION = os.getenv("BQ_LOCATION", "us-central1").strip()


def normalizar_texto(texto: str) -> str:
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFD", texto or "")
        if unicodedata.category(c) != "Mn"
    )
    return " ".join(sin_tildes.lower().split())


def resaltar_coincidencia(texto: str, q_raw: str) -> Markup:
    """Resalta coincidencias literales sin tildes ni mayúsculas de forma segura (sin XSS)."""
    q_norm = normalizar_texto(q_raw)
    if not texto or not q_norm:
        return escape(texto or "")

    chars_norm: list[str] = []
    orig_indices: list[int] = []
    for idx, ch in enumerate(texto):
        decomp = "".join(
            c for c in unicodedata.normalize("NFD", ch)
            if unicodedata.category(c) != "Mn"
        ).lower()
        for dch in decomp:
            chars_norm.append(dch)
            orig_indices.append(idx)

    texto_norm = "".join(chars_norm)
    rangos: list[tuple[int, int]] = []
    start = 0
    q_len = len(q_norm)
    while True:
        pos = texto_norm.find(q_norm, start)
        if pos == -1:
            break
        ini = orig_indices[pos]
        fin = orig_indices[pos + q_len - 1] + 1
        while fin < len(texto) and unicodedata.category(texto[fin]) == "Mn":
            fin += 1
        rangos.append((ini, fin))
        start = pos + q_len

    if not rangos:
        return escape(texto)

    partes: list[Markup] = []
    cursor = 0
    for ini, fin in rangos:
        partes.append(escape(texto[cursor:ini]))
        partes.append(Markup("<mark>") + escape(texto[ini:fin]) + Markup("</mark>"))
        cursor = fin
    partes.append(escape(texto[cursor:]))
    return Markup("").join(partes)


def formatear_dictamen(texto: str, q_raw: str) -> Markup:
    seguro = str(resaltar_coincidencia(texto, q_raw))
    seguro = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", seguro)
    return Markup(seguro)


def extraer_extracto(texto: str, q_raw: str, radio: int = 120) -> str:
    if not texto:
        return ""
    if not q_raw:
        return texto[:260] + ("..." if len(texto) > 260 else "")
    t_norm = normalizar_texto(texto)
    q_norm = normalizar_texto(q_raw)
    pos = t_norm.find(q_norm)
    if pos == -1:
        return texto[:260] + ("..." if len(texto) > 260 else "")
    # Aproximación segura por longitud normalizada
    ini = max(0, pos - radio)
    fin = min(len(texto), pos + len(q_norm) + radio)
    prefijo = "..." if ini > 0 else ""
    sufijo = "..." if fin < len(texto) else ""
    return f"{prefijo}{texto[ini:fin].strip()}{sufijo}"


HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Buscador de Dictámenes · BigQuery</title>
    <style>
        * { box-sizing: border-box; font-family: system-ui, -apple-system, sans-serif; }
        body {
            margin: 0;
            min-height: 100vh;
            background: radial-gradient(circle at top right, #0e243d 0%, #07101f 55%);
            color: #e2e8f0;
            padding: 2rem 1.25rem 4rem;
        }
        .wrap { max-width: 980px; margin: 0 auto; }
        .hero {
            background: linear-gradient(125deg, rgba(16, 185, 129, 0.16), rgba(34, 211, 238, 0.14), rgba(15, 23, 42, 0.85));
            border: 1px solid rgba(34, 211, 238, 0.28);
            border-radius: 16px;
            padding: 1.5rem 1.75rem;
            margin-bottom: 1.5rem;
        }
        .badge {
            display: inline-block;
            font-size: 0.72rem;
            letter-spacing: 0.05em;
            text-transform: uppercase;
            color: #6ee7b7;
            background: rgba(16, 185, 129, 0.12);
            border: 1px solid rgba(16, 185, 129, 0.30);
            border-radius: 999px;
            padding: 0.2rem 0.65rem;
            margin-bottom: 0.45rem;
        }
        h1 { margin: 0; font-size: 1.75rem; color: #f8fafc; }
        .sub { margin: 0.35rem 0 0; color: #cbd5e1; font-size: 0.95rem; }
        .search-bar {
            display: grid;
            grid-template-columns: 1fr 160px auto;
            gap: 0.65rem;
            margin-bottom: 0.85rem;
        }
        input[type="text"] {
            background: #0f1b2d;
            border: 1px solid rgba(148, 163, 184, 0.30);
            color: #f8fafc;
            border-radius: 10px;
            padding: 0.8rem 1rem;
            font-size: 0.98rem;
            outline: none;
        }
        input[type="text"]:focus { border-color: #22d3ee; }
        button {
            background: linear-gradient(135deg, #06b6d4, #10b981);
            color: #04131d;
            font-weight: 700;
            border: none;
            border-radius: 10px;
            padding: 0.8rem 1.35rem;
            cursor: pointer;
            font-size: 0.96rem;
        }
        button:hover { opacity: 0.92; }
        .chips { display: flex; flex-wrap: wrap; gap: 0.45rem; margin-bottom: 1.3rem; align-items: center; }
        .chips span { font-size: 0.82rem; color: #94a3b8; }
        .chip {
            font-size: 0.82rem;
            color: #67e8f9;
            background: rgba(34, 211, 238, 0.10);
            border: 1px solid rgba(34, 211, 238, 0.25);
            padding: 0.25rem 0.65rem;
            border-radius: 999px;
            text-decoration: none;
        }
        .chip:hover { background: rgba(34, 211, 238, 0.20); }
        .meta-bar {
            display: flex;
            justify-content: space-between;
            flex-wrap: wrap;
            gap: 0.5rem;
            font-size: 0.86rem;
            color: #94a3b8;
            margin-bottom: 1rem;
        }
        .card {
            background: rgba(15, 27, 45, 0.88);
            border: 1px solid rgba(148, 163, 184, 0.22);
            border-radius: 14px;
            padding: 1.15rem 1.3rem;
            margin-bottom: 1rem;
        }
        .card-head {
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 0.5rem;
            margin-bottom: 0.55rem;
        }
        .ticker-pill {
            font-weight: 700;
            color: #07101f;
            background: #22d3ee;
            border-radius: 6px;
            padding: 0.15rem 0.5rem;
            font-size: 0.82rem;
            margin-right: 0.45rem;
        }
        .title { font-size: 1.08rem; font-weight: 600; color: #f8fafc; }
        .date { font-size: 0.82rem; color: #94a3b8; }
        .kpis { display: flex; flex-wrap: wrap; gap: 0.9rem; font-size: 0.85rem; color: #cbd5e1; margin-bottom: 0.65rem; }
        .snippet { font-size: 0.94rem; color: #cbd5e1; line-height: 1.5; margin: 0.4rem 0 0.7rem; }
        mark {
            background: rgba(250, 204, 21, 0.30);
            color: #fef08a;
            border-radius: 4px;
            padding: 0 3px;
        }
        details summary {
            cursor: pointer;
            color: #67e8f9;
            font-size: 0.88rem;
            font-weight: 600;
            user-select: none;
        }
        .full-text {
            margin-top: 0.75rem;
            padding: 0.9rem 1rem;
            border-radius: 10px;
            background: rgba(7, 16, 31, 0.75);
            border: 1px solid rgba(148, 163, 184, 0.14);
            white-space: pre-wrap;
            line-height: 1.55;
            font-size: 0.92rem;
            color: #e2e8f0;
        }
        .alert {
            background: rgba(245, 158, 11, 0.12);
            border: 1px solid rgba(245, 158, 11, 0.35);
            color: #fde68a;
            padding: 1rem 1.2rem;
            border-radius: 12px;
        }
        .empty {
            text-align: center;
            padding: 2.5rem 1rem;
            color: #94a3b8;
            border: 1px dashed rgba(148, 163, 184, 0.25);
            border-radius: 14px;
        }
        @media (max-width: 680px) {
            .search-bar { grid-template-columns: 1fr; }
        }
    </style>
</head>
<body>
    <div class="wrap">
        <div class="hero">
            <div class="badge">Cloud Run · BigQuery · Solo lectura</div>
            <h1>Buscador de Dictámenes Estratégicos</h1>
            <p class="sub">Introduce una palabra o frase clave (insensible a tildes y mayúsculas) para consultar el histórico guardado.</p>
        </div>

        <form method="GET" action="/">
            <div class="search-bar">
                <input type="text" name="q" placeholder="Ej: alcista, tipos de interés, sobrecompra, dividendo..." value="{{ q }}">
                <input type="text" name="ticker" placeholder="Ticker (opcional)" value="{{ ticker }}">
                <button type="submit">Buscar</button>
            </div>
        </form>

        <div class="chips">
            <span>Sugerencias:</span>
            <a class="chip" href="/">Todos (últimos)</a>
            <a class="chip" href="/?q=alcista">alcista</a>
            <a class="chip" href="/?q=riesgo">riesgo</a>
            <a class="chip" href="/?q=volatilidad">volatilidad</a>
            <a class="chip" href="/?q=sin+titulares">sin titulares</a>
            <a class="chip" href="/?ticker=SAN.MC">SAN.MC</a>
        </div>

        {% if error %}
            <div class="alert">{{ error }}</div>
        {% else %}
            <div class="meta-bar">
                <span>Resultados encontrados: <strong>{{ resultados|length }}</strong>{% if q %} para «{{ q }}»{% endif %}{% if ticker %} · ticker {{ ticker }}{% endif %}</span>
                <span>Tabla: <code>{{ tabla }}</code></span>
            </div>

            {% if resultados %}
                {% for row in resultados %}
                    <div class="card">
                        <div class="card-head">
                            <div>
                                {% if row.ticker %}<span class="ticker-pill">{{ row.ticker }}</span>{% endif %}
                                <span class="title">{{ row.nombre_activo or row.pregunta_usuario or 'Dictamen sin título' }}</span>
                            </div>
                            <span class="date">{{ row.fecha }}</span>
                        </div>
                        <div class="kpis">
                            {% if row.precio_actual is not none %}<span>Precio: <strong>{{ "%.2f"|format(row.precio_actual) }} {{ row.moneda or '' }}</strong></span>{% endif %}
                            {% if row.variacion_1d_pct is not none %}<span>1D: <strong>{{ "%+.2f"|format(row.variacion_1d_pct) }}%</strong></span>{% endif %}
                            {% if row.rsi_14 is not none %}<span>RSI-14: <strong>{{ "%.2f"|format(row.rsi_14) }}</strong></span>{% endif %}
                            {% if row.tendencia_tecnica %}<span>Tendencia: <strong>{{ row.tendencia_tecnica }}</strong></span>{% endif %}
                        </div>
                        <div class="snippet">{{ row.extracto }}</div>
                        <details>
                            <summary>Ver dictamen completo (ID {{ row.id[:8] }})</summary>
                            <div class="full-text">{{ row.dictamen_html }}</div>
                        </details>
                    </div>
                {% endfor %}
            {% else %}
                <div class="empty">No se encontraron dictámenes que coincidan con tu búsqueda.</div>
            {% endif %}
        {% endif %}
    </div>
</body>
</html>
"""


@app.route("/health")
def health():
    return jsonify({"status": "ok"})


@app.route("/")
def index():
    q = request.args.get("q", "").strip()
    ticker = request.args.get("ticker", "").strip().upper()
    tabla_completa = f"{PROJECT_ID}.{DATASET}.{TABLE}"

    if not PROJECT_ID:
        return render_template_string(
            HTML_TEMPLATE,
            q=q,
            ticker=ticker,
            resultados=[],
            tabla="no configurada",
            error="Falta la variable de entorno BQ_PROJECT_ID.",
        )

    q_norm = normalizar_texto(q)
    sql = f"""
        SELECT
            id,
            fecha_creacion,
            ticker,
            nombre_activo,
            moneda,
            precio_actual,
            variacion_1d_pct,
            tendencia_tecnica,
            rsi_14,
            pregunta_usuario,
            dictamen_final
        FROM `{tabla_completa}`
        WHERE (@ticker = '' OR UPPER(COALESCE(ticker, '')) = @ticker)
          AND (@q_norm = '' OR STRPOS(COALESCE(texto_busqueda, ''), @q_norm) > 0)
        ORDER BY fecha_creacion DESC
        LIMIT 25
    """

    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("ticker", "STRING", ticker),
            bigquery.ScalarQueryParameter("q_norm", "STRING", q_norm),
        ]
    )

    resultados: list[dict] = []
    error: str | None = None
    try:
        client = bigquery.Client(project=PROJECT_ID)
        rows = client.query(sql, job_config=job_config, location=LOCATION).result(timeout=30)
        for row in rows:
            dictamen = row.dictamen_final or ""
            extracto_raw = extraer_extracto(dictamen, q)
            resultados.append(
                {
                    "id": row.id,
                    "fecha": row.fecha_creacion.strftime("%Y-%m-%d %H:%M UTC") if row.fecha_creacion else "N/D",
                    "ticker": row.ticker,
                    "nombre_activo": row.nombre_activo,
                    "moneda": row.moneda,
                    "precio_actual": row.precio_actual,
                    "variacion_1d_pct": row.variacion_1d_pct,
                    "tendencia_tecnica": row.tendencia_tecnica,
                    "rsi_14": row.rsi_14,
                    "pregunta_usuario": row.pregunta_usuario,
                    "extracto": formatear_dictamen(extracto_raw, q),
                    "dictamen_html": formatear_dictamen(dictamen, q),
                }
            )
    except NotFound:
        error = f"La tabla '{tabla_completa}' todavía no existe. Genera y guarda primero un análisis en el Analista de Bolsa."
    except Exception as exc:
        error = f"Error consultando BigQuery: {exc}"

    return render_template_string(
        HTML_TEMPLATE,
        q=q,
        ticker=ticker,
        resultados=resultados,
        tabla=tabla_completa,
        error=error,
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8081)))