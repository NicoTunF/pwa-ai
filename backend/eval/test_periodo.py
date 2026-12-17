"""Pruebas del período por defecto, sin modelo ni base de datos: una pregunta sin fecha, semana ni
temporada es de la temporada actual; el histórico solo si se pide.

    python eval/test_periodo.py
"""

import os
import sys
from pathlib import Path

os.environ["IA_MODO"] = "reglas"
sys.path.insert(0, str(Path(__file__).resolve().parent))

import evaluar  # noqa: E402  (deja la base simulada)
from app import chat, dominios  # noqa: E402
from app import recepcion as rf  # noqa: E402

fallas = 0
ACTUAL, PREVIA = "2026-2027", "2025-2026"


def conversar(*turnos, context=None):
    context, out = dict(context or {}), {}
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


def filtros_consultados():
    """Los filtros de cada consulta que el chat hizo en el último turno."""
    return [c[1] if c[0] == "resumen" else c[2] for c in evaluar.llamadas if c[0] in ("resumen", "agrupado")]


def botones(r):
    return [s["label"] for s in r["answer"].get("suggestions", [])]


check("hay temporada anterior en el catálogo", chat._temporada_anterior(rf.catalogs()), PREVIA)

# ---------- sin período: la temporada actual ----------
r = conversar("kilos de cerezas")
check("resumen: temporada actual", evaluar.llamadas, [("resumen", {"Especie": "CEREZAS", "NombreTemporada": ACTUAL})])
check("resumen: se dice en los filtros", r["answer"]["filters"], ["Especie: CEREZAS", f"Temporada actual: {ACTUAL}"])
check("resumen: queda marcada en el chat", (r["context"].get("NombreTemporada"), r["context"].get("_inferida")), (ACTUAL, True))
check("resumen: botones para salir de la temporada", botones(r)[-2:], [f"Temporada {PREVIA}", "Todas las temporadas"])
check("resumen: quitar filtros sigue (hay un filtro propio)", "Quitar filtros" in botones(r), True)
r = conversar("kilos por productor")
check("ranking: temporada actual", filtros_consultados(), [{"NombreTemporada": ACTUAL}] * 2)
check("ranking: sin filtros propios no ofrece quitarlos", "Quitar filtros" in botones(r), False)
check("ranking: a lo más cinco botones", len(botones(r)) <= 5, True)
r = conversar("¿cómo vamos?")
check("panorama: temporada actual", all(f.get("NombreTemporada") == ACTUAL for f in filtros_consultados()), True)
check("panorama: botones de período", botones(r)[-2:], [f"Temporada {PREVIA}", "Todas las temporadas"])
r = conversar("kilos procesados por variedad")
check("proceso: temporada actual", filtros_consultados(), [{"NombreTemporada": ACTUAL}] * 2)
r = conversar("cajas embaladas por calibre")
check("packing: temporada actual", filtros_consultados(), [{"NombreTemporada": ACTUAL}] * 2)

# ---------- lo que no se acota ----------
r = conversar("existencia por variedad")
check("existencia: foto de hoy, sin temporada", filtros_consultados(), [{}, {}])
check("existencia: sin botones de período", [b for b in botones(r) if "emporada" in b], [])
check("existencia: no queda marcada", "_inferida" in r["context"], False)
r = conversar("saldo de envases por productor")
check("envases: sin temporada", filtros_consultados(), [{}, {}])
r = conversar("planilla 2726")
check("planilla por número: se busca tal cual", evaluar.llamadas, [("planilla", 2726)])

# ---------- el período lo da la pregunta ----------
r = conversar("kilos de cerezas en diciembre")
check("con mes: sin temporada", ["NombreTemporada" in f for f in filtros_consultados()], [False])
# La semana se repite cada año (la 50 está en 2025-2026 y en 2026-2027): sola, va con la temporada actual.
# Antes iba sin temporada y "kilos de la semana 50" sumaba las dos (validación contra la base, 17-12-2026)
r = conversar("kilos de la semana 46")
check("con semana: temporada actual", filtros_consultados(), [{"Semana": 46, "NombreTemporada": ACTUAL}])
r = conversar("kilos de cerezas esta temporada")
check("temporada dicha: etiqueta normal", r["answer"]["filters"], ["Especie: CEREZAS", f"Temporada: {ACTUAL}"])
check("temporada dicha: no va marcada", "_inferida" in r["context"], False)
check("temporada dicha: sin botones de período", [b for b in botones(r) if "emporada" in b], [])
r = conversar("kilos de cerezas la temporada pasada")
check("temporada pasada: la anterior", evaluar.llamadas, [("resumen", {"Especie": "CEREZAS", "NombreTemporada": PREVIA})])
r = conversar("kilos de cerezas de la temporada anterior por variedad")
check("temporada anterior con desglose", filtros_consultados()[-1], {"Especie": "CEREZAS", "NombreTemporada": PREVIA})

# ---------- la pregunta siguiente ----------
r = conversar("kilos de cerezas", "y en diciembre")
check("seguimiento con fecha: la temporada por defecto no se cruza",
      ("NombreTemporada" in evaluar.llamadas[0][1], evaluar.llamadas[0][1].get("Especie"), "desde" in evaluar.llamadas[0][1]),
      (False, "CEREZAS", True))
r = conversar("kilos de cerezas", "por variedad")
check("seguimiento sin fecha: sigue la temporada actual", filtros_consultados()[-1], {"Especie": "CEREZAS", "NombreTemporada": ACTUAL})
r = conversar("kilos de cerezas", f"por variedad, temporada {PREVIA}")
check("botón temporada anterior", filtros_consultados()[-1], {"Especie": "CEREZAS", "NombreTemporada": PREVIA})
check("botón temporada anterior: desglosa", [c[1] for c in evaluar.llamadas if c[0] == "agrupado"], ["Variedad"])
check("botón temporada anterior: etiqueta", r["answer"]["filters"], ["Especie: CEREZAS", f"Temporada: {PREVIA}"])
r = conversar("kilos de cerezas", "ayuda")
check("sin consulta nueva: los filtros siguen igual", (r["context"].get("NombreTemporada"), r["context"].get("_inferida")), (ACTUAL, True))
r = conversar("kilos por variedad", "solo kilos y bins")
check("ajuste de tabla: los filtros siguen igual", (r["context"].get("NombreTemporada"), r["context"].get("_inferida")), (ACTUAL, True))

# ---------- histórico: solo si se pide ----------
r = conversar("kilos históricos por productor")
check("histórico: sin temporada", filtros_consultados(), [{}, {}])
check("histórico: se dice", r["answer"]["filters"][0].startswith("Todo el registro ("), True)
check("histórico: queda en el chat", r["context"].get("_historico"), True)
r = conversar("kilos de cerezas", "resumen, todas las temporadas")
check("botón todas las temporadas", evaluar.llamadas, [("resumen", {"Especie": "CEREZAS"})])
check("botón todas las temporadas: etiqueta", r["answer"]["filters"], ["Especie: CEREZAS", "Todas las temporadas"])
r = conversar("kilos de cerezas", "resumen, todas las temporadas", "por variedad")
check("histórico: sigue en la pregunta siguiente", filtros_consultados()[-1], {"Especie": "CEREZAS"})
r = conversar("kilos de cerezas", "resumen, todas las temporadas", "sin filtros, resumen")
check("quitar filtros vuelve a la temporada actual", evaluar.llamadas, [("resumen", {"NombreTemporada": ACTUAL})])
check("quitar filtros: ya no es histórico", "_historico" in r["context"], False)
r = conversar("resumen de todo el registro")
check("todo el registro", evaluar.llamadas, [("resumen", {})])
r = conversar("kilos de cerezas", "panorama, todas las temporadas")
check("botón del panorama", all("NombreTemporada" not in f for f in filtros_consultados()), True)

# ---------- comparaciones ----------
r = conversar("comparar cerezas y ciruelas")
check("comparar: los dos lados en la temporada actual", evaluar.llamadas[:2],
      [("resumen", {"Especie": "CEREZAS", "NombreTemporada": ACTUAL}), ("resumen", {"Especie": "CIRUELAS", "NombreTemporada": ACTUAL})])
check("comparar: queda marcada", r["context"].get("_inferida"), True)
r = conversar("comparar cerezas y ciruelas", "por variedad", "kilos de cerezas en diciembre")
check("comparar y luego fecha: la temporada no se cruza", "NombreTemporada" in evaluar.llamadas[0][1], False)
r = conversar("comparar noviembre vs diciembre")
check("comparar meses: sin temporada", ["NombreTemporada" in c[1] for c in evaluar.llamadas[:2]], [False, False])

# ---------- la temporada actual no tiene datos ----------
resumen_real = rf.resumen


def solo_en_la_anterior(filters):
    s = resumen_real(filters)
    return {**s, "bins": 0, "kilos": 0, "planillas": 0} if filters.get("NombreTemporada") == ACTUAL else s


rf.resumen = solo_en_la_anterior
r = conversar("kilos de damascos")
check("sin datos esta temporada: se avisa", r["answer"]["title"], "Sin datos esta temporada")
check("sin datos esta temporada: dice que en el registro sí hay", "En el registro completo sí" in r["answer"]["lead"], True)
check("sin datos esta temporada: ofrece verlo", botones(r), [f"Temporada {PREVIA}", "Todas las temporadas"])
r = conversar("kilos de damascos", "resumen, todas las temporadas")
check("sin datos esta temporada: el botón responde", (r["answer"]["title"], evaluar.llamadas[0]),
      ("Resumen de recepción", ("resumen", {"Especie": "DAMASCOS"})))
r = conversar("kilos del lote T00137")
check("lote de otra temporada: se responde con él", r["answer"]["title"], "Resumen de recepción")
check("lote de otra temporada: se avisa", r["answer"]["points"][0].startswith("Este lote no es de la temporada actual"), True)
check("lote de otra temporada: no deja la temporada en el chat", "NombreTemporada" in r["context"], False)


def nada(filters):
    return {**resumen_real(filters), "bins": 0, "kilos": 0, "planillas": 0}


rf.resumen = nada
r = conversar("kilos de damascos")
check("sin datos en ninguna temporada", r["answer"]["title"], "Sin resultados")
rf.resumen = resumen_real

proceso = dominios.PROCESO
proceso_real = proceso.resumen
proceso.resumen = lambda f: ({**proceso_real(f), "n": 0} if f.get("NombreTemporada") == ACTUAL else proceso_real(f))
r = conversar("kilos procesados de damascos")
check("proceso sin datos esta temporada", r["answer"]["title"], "Sin datos esta temporada")
proceso.resumen = proceso_real

print()
print("Todo correcto" if not fallas else f"{fallas} fallas")
sys.exit(1 if fallas else 0)
