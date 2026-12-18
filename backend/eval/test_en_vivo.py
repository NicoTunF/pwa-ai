"""Prueba de la respuesta en vivo (los eventos de /api/chat/stream), con el modelo real y la base
simulada. Necesita el túnel a Ollama, igual que `evaluar.py`:

    python eval/test_en_vivo.py
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import evaluar  # noqa: E402  (deja la base simulada)
from app import chat, ia  # noqa: E402

fallas = 0


def check(nombre, ok, detalle=""):
    global fallas
    fallas += not ok
    print(f"{'ok   ' if ok else 'FALLA'} {nombre}" + ("" if ok else f"  → {detalle}"))


def preguntar(mensaje, contexto):
    """Lo mismo que hace el endpoint: responde con un receptor de eventos puesto."""
    eventos = []
    inicio = time.monotonic()
    ia.escuchar(lambda e: eventos.append((round(time.monotonic() - inicio, 1), e)))
    try:
        respuesta = chat.answer(mensaje, contexto)
    finally:
        ia.escuchar(None)
    return eventos, respuesta, round(time.monotonic() - inicio, 1)


if not ia._disponible():
    print("Ollama no responde. ¿Está abierto el túnel?")
    sys.exit(2)

# ---------- consulta con datos ----------
eventos, r, total = preguntar("kilos por variedad de cerezas", {})
tipos = [e["tipo"] for _, e in eventos]
pasos = [e["paso"] for _, e in eventos if e["tipo"] == "estado"]
check("avisa los tres pasos en orden", pasos == ["entendiendo", "consultando", "redactando"], pasos)
check("entrega las cifras antes del texto", "datos" in tipos and tipos.index("datos") < tipos.index("texto"), tipos[:8])
datos = next(e for _, e in eventos if e["tipo"] == "datos")["respuesta"]
# Con las cifras llega un resumen provisional (para mostrar algo de inmediato); la redacción lo reemplaza
check("las cifras llegan con un resumen provisional",
      bool(datos["answer"].get("stats")) and (not datos["answer"].get("lead") or datos.get("lead_provisional")),
      datos["answer"].keys())
check("la tabla llega con las cifras", bool(datos.get("table")))
trozos = [e["delta"] for _, e in eventos if e["tipo"] == "texto"]
check("el texto llega en varios trozos", len(trozos) > 5, len(trozos))
escrito = "".join(trozos).strip()
lead = r["answer"]["lead"]
check("el texto final es el que se fue escribiendo (o la plantilla, si se descartó)",
      lead == escrito or lead.startswith(("30 variedades", "6 variedades")), (lead[:60], escrito[:60]))
t_datos = next(t for t, e in eventos if e["tipo"] == "datos")
t_texto = next(t for t, e in eventos if e["tipo"] == "texto")
print(f"        cifras a los {t_datos}s, primer texto a los {t_texto}s, fin a los {total}s")
print(f"        texto: {escrito[:200]}")
check("la respuesta no lleva claves internas", not [k for k in r if k.startswith("_")])

# ---------- una fila por su posición: la responde la IA (en vivo), nombrando la fila correcta ----------
eventos, rp, _ = preguntar("¿cuál fue el segundo?", r["context"])
tipos = [e["tipo"] for _, e in eventos]
segunda = str(r["table"]["rows"][1][0])
check("posición: la IA la escribe en vivo, sin volver a consultar, y nombra la segunda fila",
      "datos" not in tipos and "texto" in tipos and rp.get("motor") == "ia" and segunda.lower() in rp["text"].lower(),
      (tipos[:6], rp.get("motor"), segunda, rp["text"][:120]))

# ---------- conversar sobre la respuesta ----------
eventos, r2, _ = preguntar("¿y eso es mucho comparado con el resto?", r["context"])
tipos = [e["tipo"] for _, e in eventos]
check("conversar: escribe en vivo sin volver a consultar", "texto" in tipos and "datos" not in tipos, tipos[:6])
check("conversar: el texto final coincide", r2["text"] == "".join(e["delta"] for _, e in eventos if e["tipo"] == "texto").strip()
      or r2["text"].startswith("No puedo responder"), r2["text"][:80])

# ---------- ajuste de tabla: no hay nada que redactar ----------
eventos, r3, t3 = preguntar("solo kilos y bins", r["context"])
check("ajuste: sin texto en vivo", "texto" not in [e["tipo"] for _, e in eventos])
check("ajuste: tabla ajustada", r3["table"]["columns"] == ["Variedad", "Kilos", "Bins"], r3["table"]["columns"])

# ---------- ayuda ----------
eventos, r4, _ = preguntar("¿qué puedes hacer?", {})
tipos = [e["tipo"] for _, e in eventos]
# Como en cualquier chat: la ayuda es solo texto (sin tarjeta, lista ni botones), escrito en vivo
check("ayuda: solo texto, escrito en vivo", "datos" not in tipos and "texto" in tipos and not r4.get("answer")
      and bool(r4.get("text")), (tipos[:6], bool(r4.get("answer"))))

# ---------- formato libre ----------
eventos, r5, _ = preguntar("explícame en detalle, con una lista, cómo se reparten los kilos por especie", {})
texto = r5.get("answer", {}).get("lead") or r5.get("text", "")
print(f"        detalle pedido ({len(texto)} caracteres): {texto[:400]!r}")
eventos, r6, _ = preguntar("¿cuántos kilos de cerezas se recibieron?", {})
corto = r6["answer"]["lead"]
check("pregunta puntual: respuesta corta y sin lista", len(corto) < 450 and "\n-" not in corto, (len(corto), corto[:120]))

# ---------- sin receptor: todo igual que antes ----------
r7 = chat.answer("kilos por variedad de cerezas", {})
check("sin receptor responde igual", bool(r7["answer"].get("lead")) and r7["table"]["columns"][0] == "Variedad")

print(f"\n{'Todo correcto' if not fallas else f'{fallas} fallas'}")
sys.exit(1 if fallas else 0)
