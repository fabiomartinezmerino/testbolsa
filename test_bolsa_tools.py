import json
from analista_bolsa.tools import obtener_datos_bolsa, obtener_noticias

for ticker in ("SAN.MC", "AAPL"):
    print(f"\n=== {ticker} ===")
    print("Datos:", json.dumps(obtener_datos_bolsa(ticker), indent=2, ensure_ascii=False))
    print("Noticias:", json.dumps(obtener_noticias(ticker, max_items=3), indent=2, ensure_ascii=False))