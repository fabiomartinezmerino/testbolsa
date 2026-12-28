import asyncio
import os
import threading
import uuid

import altair as alt
import pandas as pd
import streamlit as st
import yfinance as yf
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

# Importa el equipo multiagente (carga analista_bolsa/.env en local)
from analista_bolsa.agent import MODEL, root_agent
from storage import bq_config, bq_habilitado, guardar_dictamen

st.set_page_config(
    page_title="Bolsa Multiagente · GCP",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
        .block-container {
            padding-top: 1.6rem;
            padding-bottom: 4.5rem;
            max-width: 1120px;
        }
        .hero-card {
            background: linear-gradient(125deg, rgba(14, 165, 233, 0.18), rgba(16, 185, 129, 0.10), rgba(15, 23, 42, 0.85));
            border: 1px solid rgba(56, 189, 248, 0.30);
            border-radius: 16px;
            padding: 1.4rem 1.7rem;
            margin-bottom: 1.2rem;
        }
        .hero-badge {
            display: inline-block;
            font-size: 0.72rem;
            letter-spacing: 0.05em;
            text-transform: uppercase;
            color: #67e8f9;
            background: rgba(34, 211, 238, 0.12);
            border: 1px solid rgba(34, 211, 238, 0.30);
            border-radius: 999px;
            padding: 0.2rem 0.7rem;
            margin-bottom: 0.5rem;
        }
        .hero-title {
            font-size: 1.85rem;
            font-weight: 700;
            margin: 0;
            color: #f8fafc;
        }
        .hero-sub {
            margin: 0.35rem 0 0 0;
            color: #cbd5e1;
            font-size: 0.96rem;
        }
        div[data-testid="stMetric"] {
            background: rgba(15, 27, 45, 0.85);
            border: 1px solid rgba(148, 163, 184, 0.20);
            border-radius: 12px;
            padding: 0.7rem 0.9rem;
        }
        div[data-testid="stMetricValue"] {
            font-size: 1.32rem;
        }
    </style>
    """,
    unsafe_allow_html=True,
)


class AdkBridge:
    """Ejecuta google-adk en un event loop persistente compatible con Streamlit."""

    def __init__(self, agent) -> None:
        self._app_name = "analista_bolsa"
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        self._session_service = InMemorySessionService()
        self._runner = Runner(
            agent=agent,
            app_name=self._app_name,
            session_service=self._session_service,
        )

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    async def _ensure_session(self, user_id: str, session_id: str) -> None:
        session = await self._session_service.get_session(
            app_name=self._app_name,
            user_id=user_id,
            session_id=session_id,
        )
        if session is None:
            await self._session_service.create_session(
                app_name=self._app_name,
                user_id=user_id,
                session_id=session_id,
            )

    @staticmethod
    def _extraer_texto(event) -> str:
        if not event.content or not event.content.parts:
            return ""
        partes = [
            part.text
            for part in event.content.parts
            if getattr(part, "text", None) and not getattr(part, "thought", False)
        ]
        return "\n".join(partes).strip()

    async def _ask_async(self, user_id: str, session_id: str, prompt: str) -> dict:
        await self._ensure_session(user_id, session_id)
        message = types.Content(role="user", parts=[types.Part(text=prompt)])

        trazas: list[dict] = []
        mercado_data: dict | None = None
        noticias_data: dict | None = None
        resumen_mercado = ""
        resumen_noticias = ""
        dictamen_final = ""

        async for event in self._runner.run_async(
            user_id=user_id,
            session_id=session_id,
            new_message=message,
        ):
            autor = getattr(event, "author", "") or "sistema"

            if hasattr(event, "get_function_calls"):
                for call in event.get_function_calls() or []:
                    trazas.append(
                        {
                            "tipo": "llamada",
                            "autor": autor,
                            "herramienta": call.name,
                            "datos": dict(call.args) if call.args else {},
                        }
                    )

            if hasattr(event, "get_function_responses"):
                for resp in event.get_function_responses() or []:
                    payload = (
                        dict(resp.response)
                        if isinstance(resp.response, dict)
                        else {"resultado": str(resp.response)}
                    )
                    trazas.append(
                        {
                            "tipo": "respuesta",
                            "autor": autor,
                            "herramienta": resp.name,
                            "datos": payload,
                        }
                    )
                    if resp.name == "obtener_datos_bolsa" and payload.get("status") == "ok":
                        mercado_data = payload
                    elif resp.name == "obtener_noticias":
                        noticias_data = payload

            if event.is_final_response():
                texto = self._extraer_texto(event)
                if texto:
                    if autor == "agente_mercado":
                        resumen_mercado = texto
                    elif autor == "agente_noticias":
                        resumen_noticias = texto
                    elif autor == "agente_estratega":
                        dictamen_final = texto
                    elif not dictamen_final:
                        dictamen_final = texto

        # Respaldo leyendo session.state si algún agente publicó solo vía output_key
        session = await self._session_service.get_session(
            app_name=self._app_name,
            user_id=user_id,
            session_id=session_id,
        )
        if session and session.state:
            resumen_mercado = resumen_mercado or str(session.state.get("datos_mercado") or "")
            resumen_noticias = resumen_noticias or str(session.state.get("resumen_noticias") or "")

        return {
            "dictamen": dictamen_final or "No se recibió dictamen final del estratega.",
            "mercado": mercado_data,
            "noticias": noticias_data,
            "resumen_mercado": resumen_mercado,
            "resumen_noticias": resumen_noticias,
            "trazas": trazas,
        }

    def analizar(self, user_id: str, session_id: str, prompt: str, timeout: int = 120) -> dict:
        future = asyncio.run_coroutine_threadsafe(
            self._ask_async(user_id, session_id, prompt),
            self._loop,
        )
        return future.result(timeout=timeout)


@st.cache_resource
def get_bridge() -> AdkBridge:
    return AdkBridge(root_agent)


@st.cache_data(ttl=300, show_spinner=False)
def cargar_serie_grafica(ticker: str) -> pd.DataFrame:
    hist = yf.Ticker(ticker).history(period="6mo", auto_adjust=True)
    if hist is None or hist.empty:
        return pd.DataFrame()
    close_col = hist["Close"]
    if getattr(close_col, "ndim", 1) > 1:
        close_col = close_col.iloc[:, 0]
    df = pd.DataFrame({"Cierre": close_col.dropna()})
    df["SMA20"] = df["Cierre"].rolling(20).mean()
    df["SMA50"] = df["Cierre"].rolling(50).mean()
    df = df.reset_index().rename(columns={"Date": "Fecha"})
    df["Fecha"] = pd.to_datetime(df["Fecha"]).dt.tz_localize(None)
    return df


def render_grafico_altair(ticker: str, moneda: str) -> None:
    df = cargar_serie_grafica(ticker)
    if df.empty or len(df) < 5:
        return

    largo = df.melt(
        id_vars=["Fecha"],
        value_vars=["Cierre", "SMA20", "SMA50"],
        var_name="Serie",
        value_name="Precio",
    ).dropna()

    escala_y = alt.Scale(zero=False)
    colores = alt.Scale(
        domain=["Cierre", "SMA20", "SMA50"],
        range=["#22d3ee", "#fbbf24", "#a78bfa"],
    )

    area = (
        alt.Chart(df)
        .mark_area(
            color=alt.Gradient(
                gradient="linear",
                stops=[
                    alt.GradientStop(color="rgba(34, 211, 238, 0.28)", offset=0),
                    alt.GradientStop(color="rgba(34, 211, 238, 0.01)", offset=1),
                ],
                x1=1, x2=1, y1=1, y2=0,
            )
        )
        .encode(
            x=alt.X("Fecha:T", title=None),
            y=alt.Y("Cierre:Q", scale=escala_y, title=f"Precio ({moneda})"),
        )
    )

    lineas = (
        alt.Chart(largo)
        .mark_line(strokeWidth=2)
        .encode(
            x=alt.X("Fecha:T", title=None),
            y=alt.Y("Precio:Q", scale=escala_y),
            color=alt.Color("Serie:N", scale=colores, legend=alt.Legend(orient="top", title=None)),
            strokeDash=alt.condition(
                alt.datum.Serie == "Cierre",
                alt.value([1, 0]),
                alt.value([5, 4]),
            ),
            tooltip=[
                alt.Tooltip("Fecha:T", title="Fecha", format="%Y-%m-%d"),
                alt.Tooltip("Serie:N", title="Serie"),
                alt.Tooltip("Precio:Q", title=f"Precio ({moneda})", format=".2f"),
            ],
        )
    )

    chart = (
        (area + lineas)
        .properties(height=280)
        .interactive()
        .configure_view(stroke=None)
        .configure_axis(gridColor="rgba(148,163,184,0.14)", labelColor="#cbd5e1", titleColor="#cbd5e1")
        .configure_legend(labelColor="#e2e8f0")
    )
    st.altair_chart(chart, use_container_width=True)


def render_resultado(msg: dict, mostrar_trazas: bool) -> None:
    mercado = msg.get("mercado")
    if mercado:
        nombre = mercado.get("nombre") or mercado.get("ticker")
        moneda = mercado.get("moneda", "")
        st.markdown(
            f"**{nombre} (`{mercado['ticker']}`)** · {mercado.get('sector', 'N/D')} · "
            f"Cierre {mercado.get('fecha_ultimo_cierre', 'N/D')}"
        )
        c1, c2, c3, c4, c5 = st.columns(5)
        var1d = mercado.get("variacion_1d_pct")
        c1.metric(
            "Precio",
            f"{mercado.get('precio_actual')} {moneda}",
            delta=f"{var1d:+.2f}% (1D)" if isinstance(var1d, (int, float)) else None,
        )
        c2.metric("Var. 1M", f"{mercado.get('variacion_1m_pct')}%" if mercado.get("variacion_1m_pct") is not None else "N/D")
        c3.metric("RSI-14", f"{mercado.get('rsi_14')}" if mercado.get("rsi_14") is not None else "N/D")
        c4.metric(
            "Volatilidad",
            f"{mercado.get('volatilidad_anualizada_pct')}%" if mercado.get("volatilidad_anualizada_pct") is not None else "N/D",
        )
        c5.metric(
            "Drawdown 6M",
            f"{mercado.get('drawdown_desde_max_6m_pct')}%" if mercado.get("drawdown_desde_max_6m_pct") is not None else "N/D",
        )

    tab_names = ["Dictamen estratégico", "Mercado y técnico", "Noticias"]
    if mostrar_trazas:
        tab_names.append("Trazas ADK")
    tabs = st.tabs(tab_names)

    with tabs[0]:
        st.markdown(msg["content"])
        bq_info = msg.get("bq_status")
        if bq_info:
            if bq_info.get("ok"):
                st.success(f"Guardado en BigQuery · ID `{bq_info['id']}`")
            else:
                st.warning(f"No se guardó en BigQuery: {bq_info.get('error')}")

    with tabs[1]:
        if mercado:
            render_grafico_altair(mercado["ticker"], mercado.get("moneda", ""))
            st.caption(f"Tendencia técnica: **{mercado.get('tendencia_tecnica', 'N/D')}**")
        if msg.get("resumen_mercado"):
            st.markdown(msg["resumen_mercado"])
        elif not mercado:
            st.info("Sin datos técnicos en esta respuesta.")

    with tabs[2]:
        if msg.get("resumen_noticias"):
            st.markdown(msg["resumen_noticias"])
        noticias_raw = (msg.get("noticias") or {}).get("noticias") or []
        if noticias_raw:
            st.divider()
            for item in noticias_raw:
                st.markdown(
                    f"- **{item.get('titulo', 'Sin título')}** · *{item.get('fuente', 'N/D')}* ({item.get('fecha', 'N/D')})"
                )
        elif not msg.get("resumen_noticias"):
            st.info("Sin titulares recientes.")

    if mostrar_trazas:
        with tabs[3]:
            trazas = msg.get("trazas") or []
            if not trazas:
                st.caption("No se registraron llamadas a herramientas.")
            for paso in trazas:
                etiqueta = "Llamada" if paso["tipo"] == "llamada" else "Respuesta"
                st.caption(f"**{etiqueta}** · `{paso['autor']}` → `{paso['herramienta']}`")
                st.json(paso["datos"])


# Estado de sesión
st.session_state.setdefault("user_id", "usuario_web")
st.session_state.setdefault("session_id", str(uuid.uuid4()))
st.session_state.setdefault("messages", [])
st.session_state.setdefault("pending_prompt", None)

modelo_activo = os.getenv("GEMINI_MODEL", MODEL)
cfg_bq = bq_config()
bq_ok = bq_habilitado()
buscador_url = os.getenv("BUSCADOR_URL", "").strip()

SUGERENCIAS = [
    ("🏦 Banco Santander (SAN.MC)", "Analiza Banco Santander (SAN.MC)"),
    ("👗 Inditex (ITX.MC)", "Haz un diagnóstico rápido de Inditex"),
    ("⚡ Iberdrola (IBE.MC)", "Analiza Iberdrola en técnico y noticias"),
    ("🧠 Nvidia (NVDA)", "¿Cómo llega Nvidia (NVDA) a nivel técnico y de noticias?"),
]

with st.sidebar:
    st.markdown("### Panel de control")
    st.caption(f"**Modelo:** `{modelo_activo}`")
    st.caption(f"**BigQuery:** `{cfg_bq['dataset']}.{cfg_bq['table']}`" if bq_ok else "**BigQuery:** sin configurar")
    if buscador_url:
        st.link_button("Abrir buscador histórico", buscador_url, use_container_width=True)
    st.divider()

    guardar_auto = st.toggle(
        "Persistir dictámenes en BigQuery",
        value=bq_ok,
        disabled=not bq_ok,
    )
    mostrar_trazas = st.toggle("Mostrar trazas multiagente", value=True)

    st.markdown("#### Consultas rápidas")
    for idx, (label, texto) in enumerate(SUGERENCIAS):
        if st.button(label, key=f"side_{idx}", use_container_width=True):
            st.session_state.pending_prompt = texto
            st.rerun()

    st.divider()
    if st.button("Nueva sesión de análisis", use_container_width=True):
        st.session_state.session_id = str(uuid.uuid4())
        st.session_state.messages = []
        st.session_state.pending_prompt = None
        st.rerun()

    st.caption("Piloto educativo · Datos Yahoo Finance (no es asesoramiento financiero).")

st.markdown(
    """
    <div class="hero-card">
        <div class="hero-badge">Google ADK · Parallel + Sequential · BigQuery</div>
        <h1 class="hero-title">Centro de Análisis Bursátil Multiagente</h1>
        <p class="hero-sub">
            Ejecuta análisis técnico y de noticias en paralelo, sintetiza el dictamen estratégico y persístelo en BigQuery para búsquedas futuras.
        </p>
    </div>
    """,
    unsafe_allow_html=True,
)

if not st.session_state.messages and not st.session_state.pending_prompt:
    st.caption("Elige una acción para lanzar tu primer análisis multiagente:")
    cols = st.columns(len(SUGERENCIAS))
    for idx, (label, texto) in enumerate(SUGERENCIAS):
        if cols[idx].button(label, key=f"welcome_{idx}", use_container_width=True):
            st.session_state.pending_prompt = texto
            st.rerun()

for msg in st.session_state.messages:
    avatar = "🧑" if msg["role"] == "user" else "📈"
    with st.chat_message(msg["role"], avatar=avatar):
        if msg["role"] == "user":
            st.markdown(msg["content"])
        else:
            render_resultado(msg, mostrar_trazas)

user_input = st.chat_input("Ejemplo: Analiza Apple (AAPL) o BBVA")
prompt = user_input or st.session_state.pop("pending_prompt", None)

if prompt:
    # Nuevo session_id implícito por consulta para no mezclar tickers previos en output_key
    run_session_id = str(uuid.uuid4())
    st.session_state.session_id = run_session_id
    st.session_state.messages.append({"role": "user", "content": prompt})

    with st.chat_message("user", avatar="🧑"):
        st.markdown(prompt)

    bridge = get_bridge()
    with st.chat_message("assistant", avatar="📈"):
        with st.status("Coordinando agentes (mercado + noticias → estratega)...", expanded=False) as status:
            try:
                res = bridge.analizar(
                    user_id=st.session_state.user_id,
                    session_id=run_session_id,
                    prompt=prompt,
                )
            except Exception as exc:
                status.update(label="Error en el equipo multiagente", state="error")
                detalle = str(exc)
                if "429" in detalle:
                    st.warning("Límite temporal de capa gratuita alcanzado (429). Espera unos segundos o cambia ParallelAgent por SequentialAgent.")
                else:
                    st.error(f"Error ejecutando analista_bolsa: {detalle}")
            else:
                bq_status = None
                if guardar_auto and bq_ok:
                    bq_status = guardar_dictamen(
                        pregunta_usuario=prompt,
                        dictamen_final=res["dictamen"],
                        modelo_llm=modelo_activo,
                        mercado_data=res["mercado"],
                        resumen_mercado=res["resumen_mercado"],
                        resumen_noticias=res["resumen_noticias"],
                    )

                n_tools = sum(1 for t in res["trazas"] if t["tipo"] == "llamada")
                status.update(label=f"Análisis completado · {n_tools} herramientas", state="complete")

                assistant_msg = {
                    "role": "assistant",
                    "content": res["dictamen"],
                    "mercado": res["mercado"],
                    "noticias": res["noticias"],
                    "resumen_mercado": res["resumen_mercado"],
                    "resumen_noticias": res["resumen_noticias"],
                    "trazas": res["trazas"],
                    "bq_status": bq_status,
                }
                render_resultado(assistant_msg, mostrar_trazas)
                st.session_state.messages.append(assistant_msg)