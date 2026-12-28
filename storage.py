from datetime import datetime, timezone
import math
import os
import unicodedata
import uuid

from google.cloud import bigquery

SCHEMA = [
    bigquery.SchemaField("id", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("fecha_creacion", "TIMESTAMP", mode="REQUIRED"),
    bigquery.SchemaField("ticker", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("nombre_activo", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("moneda", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("precio_actual", "FLOAT64", mode="NULLABLE"),
    bigquery.SchemaField("variacion_1d_pct", "FLOAT64", mode="NULLABLE"),
    bigquery.SchemaField("tendencia_tecnica", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("rsi_14", "FLOAT64", mode="NULLABLE"),
    bigquery.SchemaField("pregunta_usuario", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("resumen_mercado", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("resumen_noticias", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("dictamen_final", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("modelo_llm", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("texto_busqueda", "STRING", mode="NULLABLE"),
]


def normalizar_texto(texto: str) -> str:
    """Elimina tildes y pasa a minúsculas para búsquedas literales robustas."""
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFD", texto or "")
        if unicodedata.category(c) != "Mn"
    )
    return " ".join(sin_tildes.lower().split())


def _safe_float(valor: object) -> float | None:
    if valor is None or isinstance(valor, bool):
        return None
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return None
    return numero if math.isfinite(numero) else None


def bq_config() -> dict:
    return {
        "project_id": os.getenv("BQ_PROJECT_ID", "").strip(),
        "dataset": os.getenv("BQ_DATASET", "bolsa_piloto").strip(),
        "table": os.getenv("BQ_TABLE", "dictamenes_estrategicos").strip(),
        "location": os.getenv("BQ_LOCATION", "us-central1").strip(),
    }


def bq_habilitado() -> bool:
    cfg = bq_config()
    return bool(cfg["project_id"] and cfg["dataset"] and cfg["table"])


def guardar_dictamen(
    *,
    pregunta_usuario: str,
    dictamen_final: str,
    modelo_llm: str,
    mercado_data: dict | None = None,
    resumen_mercado: str = "",
    resumen_noticias: str = "",
) -> dict:
    """Guarda un dictamen estratégico en BigQuery mediante carga batch gratuita."""
    cfg = bq_config()
    if not cfg["project_id"]:
        return {"ok": False, "error": "Falta la variable BQ_PROJECT_ID."}

    mercado = mercado_data or {}
    ticker = str(mercado.get("ticker") or "").strip().upper() or None
    nombre = str(mercado.get("nombre") or "").strip() or None
    moneda = str(mercado.get("moneda") or "").strip() or None
    tendencia = str(mercado.get("tendencia_tecnica") or "").strip() or None

    dictamen_id = str(uuid.uuid4())
    fecha_iso = datetime.now(timezone.utc).isoformat()

    bloque_busqueda = " ".join(
        parte
        for parte in [
            ticker or "",
            nombre or "",
            tendencia or "",
            pregunta_usuario or "",
            dictamen_final or "",
            resumen_mercado or "",
            resumen_noticias or "",
        ]
        if parte
    )

    fila = {
        "id": dictamen_id,
        "fecha_creacion": fecha_iso,
        "ticker": ticker,
        "nombre_activo": nombre,
        "moneda": moneda,
        "precio_actual": _safe_float(mercado.get("precio_actual")),
        "variacion_1d_pct": _safe_float(mercado.get("variacion_1d_pct")),
        "tendencia_tecnica": tendencia,
        "rsi_14": _safe_float(mercado.get("rsi_14")),
        "pregunta_usuario": (pregunta_usuario or "").strip(),
        "resumen_mercado": (resumen_mercado or "").strip(),
        "resumen_noticias": (resumen_noticias or "").strip(),
        "dictamen_final": (dictamen_final or "").strip(),
        "modelo_llm": (modelo_llm or "").strip(),
        "texto_busqueda": normalizar_texto(bloque_busqueda),
    }

    try:
        client = bigquery.Client(project=cfg["project_id"])
        table_ref = f"{cfg['project_id']}.{cfg['dataset']}.{cfg['table']}"
        job_config = bigquery.LoadJobConfig(
            schema=SCHEMA,
            write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
            create_disposition=bigquery.CreateDisposition.CREATE_IF_NEEDED,
        )
        # Load job batch (gratis) en lugar de insert_rows_json (streaming de pago)
        load_job = client.load_table_from_json(
            [fila],
            table_ref,
            job_config=job_config,
            location=cfg["location"],
        )
        load_job.result(timeout=45)
        return {"ok": True, "id": dictamen_id, "tabla": table_ref}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}