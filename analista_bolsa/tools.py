from datetime import datetime, timezone
import math
import yfinance as yf


def _safe_float(valor: object, decimales: int = 2) -> float | None:
    if valor is None or isinstance(valor, bool):
        return None
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return None
    if math.isfinite(numero):
        return round(numero, decimales)
    return None


def obtener_datos_bolsa(ticker: str) -> dict:
    """Obtiene precio, variaciones, indicadores técnicos y fundamentales básicos.

    Args:
        ticker: Símbolo bursátil en formato Yahoo Finance (ej. 'AAPL', 'MSFT',
            'SAN.MC' para Banco Santander, 'ITX.MC' para Inditex, 'IBE.MC' para Iberdrola).

    Returns:
        Diccionario con datos de mercado, medias móviles, RSI-14, volatilidad
        anualizada, drawdown de 6 meses y métricas fundamentales básicas.
    """
    simbolo = ticker.strip().upper()
    if not simbolo:
        return {"status": "error", "error": "No se indicó ningún ticker."}

    try:
        activo = yf.Ticker(simbolo)
        hist = activo.history(period="6mo", auto_adjust=True)

        if hist is None or hist.empty:
            return {
                "status": "error",
                "ticker": simbolo,
                "error": f"No se encontraron cotizaciones para '{simbolo}'. Verifica el sufijo (ej. .MC para España).",
            }

        close_col = hist["Close"]
        if getattr(close_col, "ndim", 1) > 1:
            close_col = close_col.iloc[:, 0]
        closes = close_col.dropna()

        if len(closes) < 2:
            return {
                "status": "error",
                "ticker": simbolo,
                "error": f"Histórico insuficiente para calcular indicadores de '{simbolo}'.",
            }

        precio_actual = round(float(closes.iloc[-1]), 2)
        precio_anterior = round(float(closes.iloc[-2]), 2)
        var_1d_pct = round(((precio_actual / precio_anterior) - 1) * 100, 2)
        var_1m_pct = (
            round(((precio_actual / float(closes.iloc[-22])) - 1) * 100, 2)
            if len(closes) >= 22
            else None
        )
        var_6m_pct = round(((precio_actual / float(closes.iloc[0])) - 1) * 100, 2)

        sma20 = round(float(closes.tail(20).mean()), 2) if len(closes) >= 20 else None
        sma50 = round(float(closes.tail(50).mean()), 2) if len(closes) >= 50 else None

        # RSI-14 simple (medias móviles de ganancias y pérdidas)
        rsi_14 = None
        if len(closes) >= 15:
            delta = closes.diff()
            ganancia = float(delta.clip(lower=0).rolling(window=14).mean().iloc[-1])
            perdida = float((-delta.clip(upper=0)).rolling(window=14).mean().iloc[-1])
            if math.isfinite(ganancia) and math.isfinite(perdida):
                if perdida == 0:
                    rsi_14 = 100.0
                else:
                    rs = ganancia / perdida
                    rsi_14 = round(100.0 - (100.0 / (1.0 + rs)), 2)

        # Volatilidad anualizada (%)
        retornos = closes.pct_change().dropna()
        vol_anual_pct = None
        if len(retornos) >= 10:
            std = float(retornos.std())
            if math.isfinite(std):
                vol_anual_pct = round(std * math.sqrt(252) * 100, 2)

        max_6m = round(float(closes.max()), 2)
        min_6m = round(float(closes.min()), 2)
        drawdown_6m_pct = round(((precio_actual / max_6m) - 1) * 100, 2) if max_6m > 0 else None

        if sma20 is not None and sma50 is not None:
            if precio_actual > sma20 > sma50:
                tendencia = "Alcista (precio > SMA20 > SMA50)"
            elif precio_actual < sma20 < sma50:
                tendencia = "Bajista (precio < SMA20 < SMA50)"
            else:
                tendencia = "Mixta / consolidación"
        else:
            tendencia = "Sin suficientes sesiones para comparar SMA20 y SMA50"

        # Fundamentales opcionales (si Yahoo limita .info no rompe el análisis técnico)
        info: dict = {}
        try:
            info = activo.info or {}
        except Exception:
            info = {}

        cap_raw = _safe_float(info.get("marketCap"), 0)
        cap_b = round(cap_raw / 1e9, 2) if cap_raw is not None else None

        return {
            "status": "ok",
            "ticker": simbolo,
            "nombre": str(info.get("shortName") or info.get("longName") or simbolo),
            "moneda": str(info.get("currency") or "N/D"),
            "sector": str(info.get("sector") or "N/D"),
            "fecha_ultimo_cierre": str(closes.index[-1].date()),
            "precio_actual": precio_actual,
            "variacion_1d_pct": var_1d_pct,
            "variacion_1m_pct": var_1m_pct,
            "variacion_6m_pct": var_6m_pct,
            "maximo_6m": max_6m,
            "minimo_6m": min_6m,
            "drawdown_desde_max_6m_pct": drawdown_6m_pct,
            "sma20": sma20,
            "sma50": sma50,
            "tendencia_tecnica": tendencia,
            "rsi_14": rsi_14,
            "volatilidad_anualizada_pct": vol_anual_pct,
            "per_trailing": _safe_float(info.get("trailingPE"), 2),
            "capitalizacion_miles_mill": cap_b,
        }
    except Exception as exc:
        return {"status": "error", "ticker": simbolo, "error": f"Error consultando {simbolo}: {exc}"}


def obtener_noticias(ticker: str, max_items: int = 5) -> dict:
    """Obtiene los titulares recientes asociados a un ticker en Yahoo Finance.

    Args:
        ticker: Símbolo bursátil en formato Yahoo Finance (ej. 'AAPL' o 'SAN.MC').
        max_items: Número máximo de titulares a devolver (entre 1 y 8).

    Returns:
        Diccionario con lista de noticias (título, fuente, fecha y resumen breve).
    """
    simbolo = ticker.strip().upper()
    if not simbolo:
        return {"status": "error", "error": "No se indicó ningún ticker."}

    limite = max(1, min(int(max_items), 8))
    try:
        raw_news = yf.Ticker(simbolo).news or []
        titulares: list[dict] = []

        for item in raw_news[:limite]:
            if not isinstance(item, dict):
                continue
            # Compatible tanto con el formato anidado nuevo ('content') como con el clásico
            content = item.get("content") if isinstance(item.get("content"), dict) else {}
            titulo = content.get("title") or item.get("title")
            if not titulo:
                continue

            provider = content.get("provider") if isinstance(content.get("provider"), dict) else {}
            fuente = provider.get("displayName") or item.get("publisher") or "N/D"

            fecha_raw = content.get("pubDate") or item.get("providerPublishTime")
            if isinstance(fecha_raw, (int, float)):
                fecha = datetime.fromtimestamp(fecha_raw, tz=timezone.utc).strftime("%Y-%m-%d")
            elif isinstance(fecha_raw, str):
                fecha = fecha_raw[:10]
            else:
                fecha = "N/D"

            resumen = str(content.get("summary") or "")[:240]
            titulares.append(
                {
                    "titulo": str(titulo),
                    "fuente": str(fuente),
                    "fecha": fecha,
                    "resumen": resumen,
                }
            )

        if not titulares:
            return {
                "status": "sin_noticias",
                "ticker": simbolo,
                "total": 0,
                "noticias": [],
                "nota": "Yahoo Finance no devolvió titulares recientes para este ticker.",
            }

        return {
            "status": "ok",
            "ticker": simbolo,
            "total": len(titulares),
            "noticias": titulares,
        }
    except Exception as exc:
        return {"status": "error", "ticker": simbolo, "error": f"Error leyendo noticias: {exc}"}