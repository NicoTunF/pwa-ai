"""Ejemplos resueltos que se le muestran al modelo junto a cada pregunta (few-shot dinámico).

El banco (`ejemplos_recepcion.json`) son preguntas ya validadas contra la base, cada una con el plan
correcto. Para cada pregunta nueva se buscan las más parecidas con el modelo de embeddings de Ollama
(bge-m3) y se le entregan al modelo como conversaciones previas: así aprende de casos concretos sin
alargar las instrucciones, que ya no tienen espacio. Se arma con `eval/armar_banco.py`.

Las fechas y temporadas del banco están como marcas ({AYER}, {MES:11:ini}, {TEMPORADA}...) y se
completan con la fecha de hoy al usarlas: un ejemplo de "ayer" guardado con una fecha fija le
enseñaría al modelo una fecha equivocada desde el día siguiente.

Si algo falla (Ollama sin el modelo de embeddings, banco ausente), se sigue sin ejemplos.
"""

import calendar
import json
import logging
import math
import os
import re
import threading
import time
import unicodedata
import urllib.request
from datetime import date, timedelta
from pathlib import Path

log = logging.getLogger("ia")

ARCHIVO = Path(__file__).with_name("ejemplos_recepcion.json")
UMBRAL = 0.55  # parecido mínimo (coseno) para mostrar un ejemplo: bajo eso confunde más de lo que ayuda

_lock = threading.Lock()
_banco: dict = {"ejemplos": None, "vectores": None}
_caida_hasta = [0.0]


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def activos() -> bool:
    # Apagado por defecto: medido el 2026-12-17 (eval/validar_bd.py), con ejemplos salió 130/135 y sin
    # ellos 132/135. Se enciende con IA_EJEMPLOS=si cuando el banco crezca y vuelva a medirse mejor.
    return _env("IA_EJEMPLOS", "no").lower() in ("si", "1", "true") and ARCHIVO.exists()


def _cuantos() -> int:
    try:
        return max(0, int(_env("IA_EJEMPLOS_K", "4")))
    except ValueError:
        return 4


def normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto.lower())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", texto))


def _embeddings(textos: list[str]) -> list[list[float]]:
    pedido = urllib.request.Request(
        _env("OLLAMA_URL").rstrip("/") + "/api/embed",
        data=json.dumps({"model": _env("OLLAMA_EMBED_MODELO", "bge-m3"), "input": textos,
                         "keep_alive": _env("OLLAMA_KEEP_ALIVE", "30m")}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(pedido, timeout=float(_env("IA_EJEMPLOS_TIMEOUT", "15"))) as res:
        vectores = json.load(res)["embeddings"]
    return [_unitario(v) for v in vectores]


def _unitario(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _cargar() -> None:
    with _lock:
        if _banco["vectores"] is not None:
            return
        ejemplos = json.loads(ARCHIVO.read_text(encoding="utf-8"))
        vectores = _embeddings([e["pregunta"] for e in ejemplos]) if ejemplos else []
        _banco["ejemplos"], _banco["vectores"] = ejemplos, vectores
        log.info("Banco de ejemplos cargado: %d", len(ejemplos))


def marcas(hoy: date, temporada: str = "", temporada_pasada: str = "") -> dict[str, str]:
    """Valor de cada marca en la fecha `hoy`. Un mes sin año es el último que ya empezó."""
    lunes = hoy - timedelta(days=hoy.weekday())
    out = {"HOY": hoy, "AYER": hoy - timedelta(days=1), "LUNES": lunes,
           "LUNES_P": lunes - timedelta(days=7), "DOMINGO_P": lunes - timedelta(days=1)}
    out = {k: v.isoformat() for k, v in out.items()}
    for m in range(1, 13):
        anio = hoy.year if m <= hoy.month else hoy.year - 1
        out[f"MES:{m}:ini"] = date(anio, m, 1).isoformat()
        out[f"MES:{m}:fin"] = date(anio, m, calendar.monthrange(anio, m)[1]).isoformat()
    if temporada:
        out["TEMPORADA"] = temporada
    if temporada_pasada:
        out["TEMPORADA_P"] = temporada_pasada
    return out


def completar(texto: str, valores: dict[str, str]) -> str:
    return re.sub(r"\{([A-Z_]+(?::\d+:(?:ini|fin))?)\}", lambda m: valores.get(m[1], m[0]), texto)


def buscar(pregunta: str, cats: dict | None = None, hoy: date | None = None) -> list[dict]:
    """Los ejemplos más parecidos a la pregunta, del menos al más parecido (el más útil queda junto a
    la pregunta). Cada uno: {"id", "entrada", "plan" (texto JSON), "parecido"}."""
    if not activos() or not pregunta.strip() or time.monotonic() < _caida_hasta[0]:
        return []
    try:
        _cargar()
        if not _banco["ejemplos"]:
            return []
        q = _embeddings([pregunta.strip()])[0]
    except Exception as err:  # sin ejemplos se responde igual, como antes
        log.warning("Ejemplos no disponibles por 60 s: %s", err)
        _caida_hasta[0] = time.monotonic() + 60
        return []
    # Para validar con el mismo banco sin hacer trampa: se salta el ejemplo de la misma pregunta
    sin_iguales = _env("IA_EJEMPLOS_SIN_IGUALES").lower() in ("si", "1", "true")
    propia = normalizar(pregunta)
    puntajes = []
    for ej, v in zip(_banco["ejemplos"], _banco["vectores"]):
        if sin_iguales and normalizar(ej["pregunta"]) == propia:
            continue
        puntajes.append((sum(a * b for a, b in zip(q, v)), ej))
    puntajes.sort(key=lambda p: p[0], reverse=True)
    elegidos = [(s, ej) for s, ej in puntajes[:_cuantos()] if s >= UMBRAL]

    temporadas = sorted((cats or {}).get("NombreTemporada") or [])
    actual = (cats or {}).get("temporada_actual") or (temporadas[-1] if temporadas else "")
    pasada = temporadas[temporadas.index(actual) - 1] if actual in temporadas and temporadas.index(actual) else ""
    valores = marcas(hoy or date.today(), actual, pasada)
    return [{"id": ej.get("id"), "parecido": round(s, 3),
             "entrada": completar(ej["entrada"], valores),
             "plan": completar(json.dumps(ej["plan"], ensure_ascii=False), valores)}
            for s, ej in reversed(elegidos)]


def como_mensajes(ejemplos: list[dict]) -> list[dict]:
    """Cada ejemplo como un turno previo: el usuario pregunta y el asistente responde el JSON correcto."""
    out = []
    for ej in ejemplos:
        out.append({"role": "user", "content": ej["entrada"]})
        out.append({"role": "assistant", "content": ej["plan"]})
    return out
