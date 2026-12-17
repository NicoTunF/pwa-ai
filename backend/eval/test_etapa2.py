"""Pruebas de la etapa 2, sin modelo ni base de datos: condiciones sobre las filas, columnas
calculadas, filtros con varios valores, exclusiones y afirmaciones sin respaldo.

    python eval/test_etapa2.py
"""

import os
import sys
from pathlib import Path

os.environ["IA_MODO"] = "reglas"
sys.path.insert(0, str(Path(__file__).resolve().parent))

import evaluar  # noqa: E402  (deja la base simulada)
from app import chat, recepcion  # noqa: E402

COLS = ["Variedad", "Planillas", "Bins", "Envases", "Kilos", "% Kilos"]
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


def leer(texto, columns=COLS, **kw):
    return chat._leer_ajuste(chat.norm(texto), columns, **kw)


def F(col, op, valor, dicho, unidad):
    return {"filtro": {"col": col, "op": op, "valor": valor, "dicho": dicho, "unidad": unidad}}


# ---------- condiciones sobre las filas ----------
check("umbral: más de 50 toneladas", leer("productores con más de 50 toneladas", consulta_nueva=True),
      F("Kilos", ">", 50000.0, 50.0, "toneladas"))
check("umbral: menos de 5 planillas no pide orden", leer("transportistas con menos de 5 planillas", consulta_nueva=True),
      F("Planillas", "<", 5.0, 5.0, "planillas"))
check("umbral: 1.000 kilos con miles", leer("solo las que tienen más de 1.000 kilos"), F("Kilos", ">", 1000.0, 1000.0, "kg"))
check("umbral: 2 mil kilos", leer("los que tienen al menos 2 mil kilos"), F("Kilos", ">=", 2000.0, 2000.0, "kg"))
check("umbral: 1,5 toneladas", leer("como máximo 1,5 toneladas"), F("Kilos", "<=", 1500.0, 1.5, "toneladas"))
check("umbral: porcentaje", leer("los que pesan más de 5%"), F("% Kilos", ">", 5.0, 5.0, "%"))
check("umbral: sin unidad no es condición", leer("más de 50"), {})
check("umbral: fecha no es condición", leer("kilos hasta el 05-12-2025", consulta_nueva=True), {})
check("condición en texto", chat._condicion(F("Kilos", ">", 50000.0, 50.0, "toneladas")["filtro"]), "más de 50 toneladas")
check("condición con decimales", chat._condicion(F("Kilos", "<=", 1500.0, 1.5, "toneladas")["filtro"]),
      "como máximo 1,5 toneladas")

r = conversar("transportistas con más de 20 toneladas")
check("consulta con umbral: filas", len(r["table"]["rows"]), 11)
check("consulta con umbral: total", r["table"]["total"], 11)
check("consulta con umbral: frase", r["answer"]["lead"], "11 de 30 tienen más de 20 toneladas. Suman 275.077 kg (59,1% del total).")
r = conversar("kilos por variedad", "solo las que tienen más de 10.000 kilos")
check("umbral sobre la tabla anterior", len(r["table"]["rows"]), 21)
check("umbral: no toca las columnas", r["table"]["columns"], COLS)
check("umbral: no consulta", evaluar.llamadas, [])
r = conversar("kilos por variedad", "solo las que tienen más de 10.000 kilos", "ordénala de menor a mayor")
check("umbral se mantiene al ordenar", (len(r["table"]["rows"]), r["table"]["rows"][0][4]), (21, 10007))
r = conversar("kilos por variedad", "solo las que tienen más de 10.000 kilos", "muéstrame todas las filas")
check("todas las filas quita la condición", len(r["table"]["rows"]), 30)
r = conversar("kilos por variedad", "solo las que tienen más de 900 toneladas")
check("umbral sin filas: no se aplica", len(r["table"]["rows"]), 30)
check("umbral sin filas: avisa", "Ninguna fila tiene más de 900 toneladas" in r["text"], True)
r = conversar("kilos por transportista", "deja los que tienen menos de 5 planillas")
check("umbral por planillas", len(r["table"]["rows"]), 6)

# ---------- columnas calculadas ----------
r = conversar("kilos por variedad")
check("calculadas ocultas al inicio", r["table"]["columns"], COLS)
check("calculadas guardadas", r["context"]["_tabla"]["ocultas"], ["Kg por bin", "Kg por planilla", "Kg por envase"])
r = conversar("kilos por variedad", "agrega los kilos por bin")
check("agrega kg por bin", r["table"]["columns"], [*COLS, "Kg por bin"])
fila = r["table"]["rows"][0]
check("kg por bin bien calculado", fila[6], round(fila[4] / fila[2]))
check("agregar: frase", r["answer"]["lead"], "Dejé la tabla con la columna Kg por bin agregada.")
r = conversar("kilos por variedad", "agrega los kilos por bin", "quita los envases")
check("agrega y quita", r["table"]["columns"], ["Variedad", "Planillas", "Bins", "Kilos", "% Kilos", "Kg por bin"])
r = conversar("kilos por variedad", "ordénala por kilos por bin")
check("ordenar por calculada la muestra", r["table"]["columns"][-1], "Kg por bin")
check("ordenar por calculada", r["table"]["rows"][0][-1], max(x[-1] for x in r["table"]["rows"]))
r = conversar("kilos por variedad", "solo kilos y kilos por planilla")
check("solo kilos y kilos por planilla", r["table"]["columns"], ["Variedad", "Kilos", "Kg por planilla"])
r = conversar("kilos por variedad", "solo kilos", "agrega los bins")
check("agregar una columna normal", r["table"]["columns"], ["Variedad", "Kilos", "Bins"])
r = conversar("kilos por variedad", "muestra la columna de kilos por envase")
check("muestra la columna calculada: se suma", r["table"]["columns"], [*COLS, "Kg por envase"])
check("agregar una que ya se ve no es ajuste", leer("¿y además cuántos bins?"), {})
check("suman no es agregar", leer("¿cuánto suman los kilos?"), {})
ctx = conversar("kilos por variedad")["context"]
d = chat._datos_conversar(ctx, chat.norm("¿cuál tiene más kilos por bin?"))
check("conversar: la calculada llega al modelo", d["tabla"]["columnas"][-1], "Kg por bin")
r = conversar("cuántos kilos en total")
check("resumen con promedios", [x["label"] for x in r["answer"]["details"]][1:],
      ["Promedio por bin", "Promedio por planilla", "Promedio por día con recepción"])
r = conversar("kilos por variedad")
check("ranking con promedio", r["answer"]["details"][0]["label"], "Promedio por variedad")


# ---------- varios valores y exclusiones ----------
def filtros_de(texto, previos=None):
    f = dict(previos or {})
    chat._varios_y_excluidos(f, chat.norm(texto), evaluar.CATS)
    return f


check("varios: cerezas y ciruelas", filtros_de("kilos de cerezas y ciruelas en diciembre"), {"Especie": ["CEREZAS", "CIRUELAS"]})
check("varios: tres especies", filtros_de("kilos de cerezas, ciruelas y duraznos"),
      {"Especie": ["CEREZAS", "CIRUELAS", "DURAZNOS"]})
check("varios: plantas", filtros_de("kilos de tuniche y puquillay por especie"),
      {"Facilitie": ["CENTRAL FRUTICOLA TUNICHE", "CENTRAL FRUTICOLA PUQUILLAY"]})
check("varios: productores", filtros_de("kilos de santa rosa y libertad"),
      {"Productor": ["SOCIEDAD AGRICOLA SANTA ROSA SPA", "SOCIEDAD AGRICOLA LIBERTAD SPA"]})
check("uno solo no es lista", filtros_de("kilos de cerezas en diciembre"), {})
check("campos distintos no son lista", filtros_de("kilos de cerezas y de tuniche"), {})
check("excluir: todo menos cerezas", filtros_de("kilos de todo menos cerezas", {"Especie": "CEREZAS"}), {"!Especie": ["CEREZAS"]})
check("excluir: sin contar tuniche", filtros_de("kilos por especie sin contar tuniche"),
      {"!Facilitie": ["CENTRAL FRUTICOLA TUNICHE"]})
check("excluir: excepto dos", filtros_de("kilos por especie excepto cerezas y ciruelas"), {"!Especie": ["CEREZAS", "CIRUELAS"]})
check("excluir: la planta", filtros_de("kilos de cerezas menos la planta tuniche", {"Especie": "CEREZAS"}),
      {"Especie": "CEREZAS", "!Facilitie": ["CENTRAL FRUTICOLA TUNICHE"]})
check("no excluye: los que menos entregaron cerezas", filtros_de("productores que menos entregaron cerezas"), {})
check("no excluye: sin filtros", filtros_de("sin filtros, resumen"), {})
check("no excluye: menos de 5 toneladas", filtros_de("variedades de cerezas con menos de 5 toneladas"), {})
check("no excluye: sin los envases", filtros_de("sin los envases"), {})

r = conversar("kilos de cerezas y ciruelas")
check("varios: consulta", evaluar.llamadas, [("resumen", {"Especie": ["CEREZAS", "CIRUELAS"], "NombreTemporada": "2026-2027"})])
check("varios: etiqueta", r["answer"]["filters"], ["Especie: CEREZAS y CIRUELAS", "Temporada actual: 2026-2027"])
r = conversar("kilos por especie excepto cerezas")
check("excluir: etiqueta", r["answer"]["filters"], ["Especie: todo menos CEREZAS", "Temporada actual: 2026-2027"])
check("excluir: menos no ordena al revés", r["table"]["rows"][0][0], evaluar.tabla_falsa("Especie")["rows"][0][0])
r = conversar("kilos de cerezas", "kilos de todo menos cerezas")
check("excluir reemplaza al filtro anterior", evaluar.llamadas[0], ("resumen", {"!Especie": ["CEREZAS"], "NombreTemporada": "2026-2027"}))
r = conversar("kilos de todo menos cerezas", "kilos de cerezas")
check("incluir reemplaza a la exclusión", evaluar.llamadas[0], ("resumen", {"Especie": "CEREZAS", "NombreTemporada": "2026-2027"}))
r = conversar("comparar cerezas y ciruelas")
check("comparar no arma lista", evaluar.llamadas[:2], [("resumen", {"Especie": "CEREZAS", "NombreTemporada": "2026-2027"}), ("resumen", {"Especie": "CIRUELAS", "NombreTemporada": "2026-2027"})])
r = conversar("kilos de santa rosa y libertad por productor")
check("varios productores sí se desglosan", [c[:2] for c in evaluar.llamadas if c[0] == "agrupado"], [("agrupado", "Productor")])

check("sql: un valor", recepcion.where({"Especie": "CEREZAS"}), (" WHERE Especie = ?", ["CEREZAS"]))
check("sql: lista", recepcion.where({"Especie": ["CEREZAS", "CIRUELAS"]}), (" WHERE Especie IN (?, ?)", ["CEREZAS", "CIRUELAS"]))
check("sql: exclusión", recepcion.where({"!Especie": ["CEREZAS"], "desde": "2025-12-01"}),
      (" WHERE LEFT(FechaRecepcion, 10) >= ? AND (Especie NOT IN (?) OR Especie IS NULL)", ["2025-12-01", "CEREZAS"]))
check("sql: clave desconocida se ignora", recepcion.where({"!Otra": ["x"], "Otra": "y"}), ("", []))

# ---------- afirmaciones sin respaldo ----------
D = {"title": "Kilos por variedad", "filters": ["Especie: CEREZAS"], "stats": [{"label": "Kilos", "value": "1.000 kg"}]}
check("temporada sin filtro de temporada", chat._afirma_de_mas("Esta temporada se recibieron 1.000 kg.", D), True)
check("temporada con filtro", chat._afirma_de_mas("Esta temporada van 1.000 kg.", {**D, "filters": ["Temporada: 2026-2027"]}), False)
check("promedio que no está en los datos", chat._afirma_de_mas("Está bajo el promedio.", D), True)
check("promedio que sí está", chat._afirma_de_mas("El promedio por bin es 400 kg.",
                                                 {**D, "details": [{"label": "Promedio por bin", "value": "400 kg"}]}), False)
check("lo preguntó el usuario", chat._afirma_de_mas("Sí, es más de la mitad.", D, chat.norm("¿es más de la mitad?")), False)
check("texto normal", chat._afirma_de_mas("Se recibieron 1.000 kg de cerezas.", D), False)

print(f"\n{'Todo correcto' if not fallas else f'{fallas} fallas'}")
sys.exit(1 if fallas else 0)
