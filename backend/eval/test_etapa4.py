"""Pruebas de la etapa 4, sin modelo ni base de datos: varias consultas en un mensaje y panorama
(preguntas abiertas).

    python eval/test_etapa4.py
"""

import os
import sys
from pathlib import Path

os.environ["IA_MODO"] = "reglas"
sys.path.insert(0, str(Path(__file__).resolve().parent))

import evaluar  # noqa: E402  (deja la base simulada)
from app import chat  # noqa: E402

fallas = 0


def conversar(*turnos):
    context, out = {}, {}
    for t in turnos:
        evaluar.llamadas.clear()
        out = chat.answer(t, context)
        context = out.get("context") or {}
    return out


def check(nombre, obtenido, esperado):
    global fallas
    ok = obtenido == esperado
    fallas += not ok
    print(f"{'ok   ' if ok else 'FALLA'} {nombre}" + ("" if ok else f"\n        obtuve   {obtenido}\n        esperaba {esperado}"))


def partir(texto, contexto=None):
    return chat._partir(texto, contexto or {})


# ---------- separar el mensaje ----------
check("y además", partir("kilos de cerezas en diciembre y además el top 5 de transportistas"),
      ["kilos de cerezas en diciembre", "el top 5 de transportistas"])
check("dos preguntas", partir("¿Cuántos kilos se recibieron ayer? ¿Y cuál fue la última planilla?"),
      ["Cuántos kilos se recibieron ayer", "Y cuál fue la última planilla"])
check("punto y coma", partir("kilos por especie; kilos por productor"), ["kilos por especie", "kilos por productor"])
check("también", partir("dame los kilos de tuniche y también los bins de puquillay"),
      ["dame los kilos de tuniche", "los bins de puquillay"])
check("además al inicio de una frase", partir("kilos de cerezas. Además, kilos por productor"),
      ["kilos de cerezas", "kilos por productor"])
check("tres consultas", len(partir("kilos por especie; kilos por productor; kilos por variedad")), 3)
check("cuatro: va entero", len(partir("kilos por especie; por productor; por variedad; por día")), 1)
check("un y suelto no separa", partir("kilos de cerezas y ciruelas"), ["kilos de cerezas y ciruelas"])
check("comparar no se separa", partir("compara cerezas y ciruelas"), ["compara cerezas y ciruelas"])
check("una sola pregunta", partir("¿cuántos kilos se recibieron ayer?"), ["¿cuántos kilos se recibieron ayer?"])
check("el segundo trozo no es consulta", partir("¿cuántos kilos de cerezas? gracias"), ["¿cuántos kilos de cerezas? gracias"])
check("razón social con puntos", partir("kilos de AGRICOLA RINCONADA DE LOS ALAMOS S.A. en diciembre"),
      ["kilos de AGRICOLA RINCONADA DE LOS ALAMOS S.A. en diciembre"])
check("contrapregunta pendiente: no se separa", partir("cerezas; ciruelas", {"_pendiente": {"pregunta": "compara"}}),
      ["cerezas; ciruelas"])
ctx = conversar("kilos por variedad")["context"]
check("ajuste con varias instrucciones: un solo pedido",
      partir("solo kilos y bins, y además ordénala por bins", ctx), ["solo kilos y bins, y además ordénala por bins"])

# ---------- responder varias consultas ----------
r = conversar("kilos de cerezas en diciembre y además el top 5 de transportistas")
check("dos respuestas", (len(r["antes"]), r["antes"][0]["answer"]["title"], r["answer"]["title"]),
      (1, "Resumen de recepción", "Kilos por transportista"))
check("la primera no lleva contexto", "context" in r["antes"][0], False)
check("el top se aplica a la segunda", len(r["table"]["rows"]), 5)
check("consultas hechas", [c[0] for c in evaluar.llamadas], ["resumen", "resumen", "agrupado"])
check("la primera consulta con sus filtros", evaluar.llamadas[0],
      ("resumen", {"desde": "2025-12-01", "hasta": "2025-12-31", "Especie": "CEREZAS"}))
check("quedan los dos turnos en la memoria", [x["pregunta"] for x in r["context"]["_turnos"]],
      ["kilos de cerezas en diciembre", "el top 5 de transportistas"])
r = conversar("kilos por especie; kilos por productor; kilos por variedad")
check("tres respuestas", [x["answer"]["title"] for x in r["antes"]] + [r["answer"]["title"]],
      ["Kilos por especie", "Kilos por productor", "Kilos por variedad"])
r = conversar("kilos por variedad", "solo kilos y bins, y además ordénala por bins")
check("ajuste doble en una respuesta", ("antes" in r, r["table"]["columns"]), (False, ["Variedad", "Kilos", "Bins"]))
r = conversar("kilos de cerezas")
check("un mensaje simple no trae `antes`", "antes" in r, False)

# ---------- panorama ----------
r = conversar("¿cómo viene la temporada?")
a = r["answer"]
check("panorama: título", a["title"], "Panorama de la recepción")
check("panorama: filtro de temporada", a["filters"], ["Temporada: 2026-2027"])
check("panorama: cifras", [s["label"] for s in a["stats"]], ["Kilos", "Bins", "Planillas", "Días con recepción"])
check("panorama: tendencia en los detalles", [d["label"][:14] for d in a["details"]],
      ["Período con da", "Promedio por d", "Últimos 7 días", "Los 7 días ant"])
check("panorama: puntos", [p.split(":")[0][:22] for p in a["points"]],
      ["En los últimos 7 días ", "Principales especies", "Principales productore", "Día de mayor recepción"])
check("panorama: trae tabla por especie", r["table"]["columns"][0], "Especie")
check("panorama: consultas", [c[:2] if c[0] == "agrupado" else c[0] for c in evaluar.llamadas],
      ["resumen", "resumen", "resumen", ("agrupado", "Especie"), ("agrupado", "Productor"), ("agrupado", "Fecha")])
check("panorama: todas con el filtro de temporada",
      all((c[1] if c[0] == "resumen" else c[2]).get("NombreTemporada") == "2026-2027" for c in evaluar.llamadas), True)
check("panorama: sin claves internas", [k for k in r if k.startswith("_")], [])
check("panorama: la tabla se puede ajustar después", "_tabla" in r["context"], True)

r = conversar("dame un panorama de las cerezas")
check("panorama de una especie: desglosa por productor y variedad",
      [c[1] for c in evaluar.llamadas if c[0] == "agrupado"], ["Productor", "Variedad", "Fecha"])
check("panorama de una especie: puntos", [p.split(":")[0] for p in r["answer"]["points"]][1:3],
      ["Principales productores", "Principales variedades"])

r = conversar("¿algo llamativo entre el 01-11-2026 y el 07-11-2026?")
check("panorama de un período corto: compara con el anterior", evaluar.llamadas[1],
      ("resumen", {"desde": "2026-10-25", "hasta": "2026-10-31"}))

r = conversar("kilos por variedad", "¿cómo va por variedad?")
check("con desglose explícito no es panorama", r["answer"]["title"], "Kilos por variedad")
r = conversar("sin filtros, resumen")
check("el atajo de resumen no es panorama", r["answer"]["title"], "Resumen de recepción")

print(f"\n{'Todo correcto' if not fallas else f'{fallas} fallas'}")
sys.exit(1 if fallas else 0)
