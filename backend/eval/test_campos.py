"""Pruebas de los campos de recepción que se reconocen por reglas (el modelo no los conoce): tipo de
envase, tipo de fruta, cuartel, grupo de variedad y tipo de recepción. Sin modelo ni base de datos.

    python eval/test_campos.py
"""

import os
import sys
from pathlib import Path

os.environ["IA_MODO"] = "reglas"
sys.path.insert(0, str(Path(__file__).resolve().parent))

import evaluar  # noqa: E402  (deja la base simulada)
from app import chat  # noqa: E402

TOTE = "TOPL0001 TOTE PLASTICO GENERICO"
CAJA = "CPLA10 CAJA PLASTICA 10KG"
SMART = "SMGE0001 SMART PICK PLASTICO GENERICO"
TRASLADO = "TRASLADO INTER FRIGORIFICO"
fallas = 0


def check(nombre, obtenido, esperado):
    global fallas
    ok = obtenido == esperado
    fallas += not ok
    print(f"{'ok   ' if ok else 'FALLA'} {nombre}" + ("" if ok else f"\n        obtuve   {obtenido}\n        esperaba {esperado}"))


def entidades(texto):
    return chat.find_entities(chat.norm(texto), evaluar.CATS)


def conversar(*turnos):
    context, out = {}, {}
    for t in turnos:
        evaluar.llamadas.clear()
        out = chat.answer(t, context)
        context = out.get("context") or {}
    return out


# ---------- reconocer los valores ----------
check("totes", entidades("kilos recibidos en totes"), {"Envase": TOTE})
check("un tote", entidades("cuántos kilos trae un tote"), {"Envase": TOTE})
check("cajas plásticas", entidades("kilos en cajas plásticas"), {"Envase": CAJA})
check("smart pick", entidades("bins de smart pick"), {"Envase": SMART})
check("envases a secas no es un tipo", entidades("cuántos envases se recibieron"), {})
check("fruta comercial", entidades("kilos de fruta comercial"), {"TipoFruta": "Comercial"})
check("de exportación", entidades("kilos de exportación en diciembre"), {"TipoFruta": "Exportacion"})
check("cuartel", entidades("kilos del cuartel CE LAPINS MI"), {"NomCuartel": "CE LAPINS MI"})
check("cuartel: el más largo que calza", entidades("kilos del cuartel ce early bing mt de noviembre"), {"NomCuartel": "CE EARLY BING MT"})
check("sin la palabra cuartel es la variedad", entidades("kilos de lapins"), {"Variedad": "LAPINS"})
check("grupo de variedad", entidades("kilos de cerezas bicolor"), {"NomGrupoVariedad": "CEREZAS BICOLOR"})
check("duraznos blancos", entidades("kilos de duraznos blancos"), {"NomGrupoVariedad": "DURAZNOS BLANCOS"})
check("la especie sigue siendo especie", entidades("kilos de cerezas"), {"Especie": "CEREZAS"})
check("traslados", entidades("kilos de traslados entre plantas"), {"TipoRecepcion": TRASLADO})
check("combinado", entidades("kilos de cerezas en totes de tuniche"),
      {"Facilitie": "CENTRAL FRUTICOLA TUNICHE", "Especie": "CEREZAS", "Envase": TOTE})

# ---------- desgloses ----------
G = lambda texto: chat.detect_group(chat.norm(texto), {})  # noqa: E731
check("por envase", G("kilos por envase"), "Envase")
check("por tipo de envase", G("bins por tipo de envase"), "Envase")
check("kilos por envase tras una tabla es columna, no desglose", G("agrega los kilos por envase"), None)
check("por tipo de fruta", G("kilos por tipo de fruta"), "TipoFruta")
check("por cuartel", G("kilos por cuartel de cerezas"), "Cuartel")
check("por grupo de variedad", G("kilos por grupo de variedad"), "GrupoVariedad")
check("grupos de variedades no es variedad", G("kilos de los grupos de variedades"), "GrupoVariedad")
check("por tipo de recepción", G("kilos por tipo de recepción"), "TipoRecepcion")
check("por variedad sigue igual", G("kilos por variedad"), "Variedad")
check("grupo productor sigue igual", G("kilos por grupo productor"), "GrupoProductor")

# ---------- conversación ----------
r = conversar("kilos por envase")
check("desglose por envase", (r["answer"]["title"], [c[:2] for c in evaluar.llamadas if c[0] == "agrupado"]),
      ("Kilos por envase", [("agrupado", "Envase")]))
r = conversar("kilos de cerezas en totes")
check("filtro por envase", evaluar.llamadas, [("resumen", {"Especie": "CEREZAS", "Envase": TOTE, "NombreTemporada": "2026-2027"})])
check("etiqueta del filtro", r["answer"]["filters"], ["Especie: CEREZAS", "Temporada actual: 2026-2027", f"Envase: {TOTE}"])
r = conversar("kilos por variedad sin contar traslados")
check("excluir traslados", evaluar.llamadas[0], ("resumen", {"!TipoRecepcion": [TRASLADO], "NombreTemporada": "2026-2027"}))
r = conversar("kilos por cuartel de cerezas")
check("por cuartel con especie", [c[1:3] for c in evaluar.llamadas if c[0] == "agrupado"], [("Cuartel", {"Especie": "CEREZAS", "NombreTemporada": "2026-2027"})])
r = conversar("kilos de totes y cajas plásticas")
check("un solo envase por pregunta (la segunda se ignora)", evaluar.llamadas[0][1].get("Envase") in (TOTE, CAJA, [TOTE, CAJA]), True)
r = conversar("kilos por variedad", "agrega los kilos por envase")
check("columna calculada sigue funcionando", r["table"]["columns"][-1], "Kg por envase")
r = conversar("kilos por tipo de fruta esta temporada")
check("tipo de fruta con temporada", [c[1:3] for c in evaluar.llamadas if c[0] == "agrupado"],
      [("TipoFruta", {"NombreTemporada": "2026-2027"})])

from app import recepcion  # noqa: E402

check("sql con envase", recepcion.where({"Envase": TOTE, "TipoFruta": "Comercial"}),
      (" WHERE Envase = ? AND TipoFruta = ?", [TOTE, "Comercial"]))

print(f"\n{'Todo correcto' if not fallas else f'{fallas} fallas'}")
sys.exit(1 if fallas else 0)
