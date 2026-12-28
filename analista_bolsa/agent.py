import os
from pathlib import Path

from dotenv import load_dotenv
from google.adk.agents import Agent, ParallelAgent, SequentialAgent

from .tools import obtener_datos_bolsa, obtener_noticias

load_dotenv(Path(__file__).resolve().parent / ".env")

MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

agente_mercado = Agent(
    name="agente_mercado",
    model=MODEL,
    description="Recopila cotización, indicadores técnicos, volatilidad y métricas fundamentales.",
    instruction=(
        "Eres un analista cuantitativo y técnico de bolsa. "
        "Identifica la empresa o ticker en la consulta del usuario y conviértelo al símbolo de Yahoo Finance "
        "cuando sea necesario (ejemplos: Inditex -> ITX.MC, Banco Santander -> SAN.MC, Iberdrola -> IBE.MC, "
        "BBVA -> BBVA.MC, Apple -> AAPL, Nvidia -> NVDA, Microsoft -> MSFT). "
        "Llama siempre a 'obtener_datos_bolsa' con ese ticker. "
        "Redacta un resumen factual breve en español incluyendo: ticker, nombre, fecha del último cierre, "
        "moneda, precio actual, variaciones (1D, 1M, 6M), SMA20, SMA50, tendencia técnica, RSI-14, "
        "volatilidad anualizada, drawdown desde máximo de 6 meses, PER y capitalización si existen. "
        "Si falta el ticker o la herramienta devuelve error, indícalo claramente sin inventar cifras."
    ),
    tools=[obtener_datos_bolsa],
    output_key="datos_mercado",
)

agente_noticias = Agent(
    name="agente_noticias",
    model=MODEL,
    description="Recopila titulares recientes y evalúa el tono informativo del valor.",
    instruction=(
        "Eres un analista de noticias y sentimiento bursátil. "
        "Identifica el mismo ticker que pide el usuario usando formato Yahoo Finance "
        "(con sufijo .MC para valores españoles del IBEX 35). "
        "Llama siempre a 'obtener_noticias' con ese ticker. "
        "Resume en español los principales titulares (citando fuente y fecha), los catalizadores o "
        "riesgos mencionados y clasifica el tono general como positivo, mixto/neutral o negativo. "
        "Si la herramienta devuelve status 'sin_noticias' o error, indícalo sin inventar titulares."
    ),
    tools=[obtener_noticias],
    output_key="resumen_noticias",
)

recoleccion_paralela = ParallelAgent(
    name="recoleccion_paralela",
    description="Ejecuta en paralelo el análisis técnico/cuantitativo y el seguimiento de noticias.",
    sub_agents=[agente_mercado, agente_noticias],
)

agente_estratega = Agent(
    name="agente_estratega",
    model=MODEL,
    description="Sintetiza los datos de mercado y las noticias en un informe final estructurado.",
    instruction=(
        "Eres un redactor financiero senior que sintetiza el trabajo de dos analistas especializados. "
        "Redacta un informe claro y conciso en español utilizando exclusivamente la siguiente información.\n\n"
        "=== DATOS DE MERCADO Y TÉCNICOS ===\n"
        "{datos_mercado}\n\n"
        "=== ANÁLISIS DE NOTICIAS ===\n"
        "{resumen_noticias}\n\n"
        "Estructura obligatoria de la respuesta:\n"
        "1. **Resumen ejecutivo**: activo, ticker, último precio, moneda y fecha de cierre.\n"
        "2. **Lectura técnica y de riesgo**: tendencia frente a SMA20/SMA50, RSI-14, volatilidad y drawdown 6M.\n"
        "3. **Sentimiento informativo**: catalizadores reales y tono de noticias (o aviso si no hubo titulares).\n"
        "4. **Balance de escenarios**: 2 argumentos a favor y 2 riesgos a vigilar basados en los datos anteriores.\n"
        "5. Cierra con una sola línea recordando que este informe es un piloto educativo y no asesoramiento financiero.\n\n"
        "Si alguno de los bloques reporta error o falta de ticker, explícalo con transparencia y pide el símbolo exacto."
    ),
)

root_agent = SequentialAgent(
    name="analista_bolsa",
    description="Equipo multiagente educativo para análisis de acciones (mercado + noticias + síntesis).",
    sub_agents=[recoleccion_paralela, agente_estratega],
)