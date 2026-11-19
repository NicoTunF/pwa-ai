"""Pruebas del ajuste de tablas y de la memoria del chat, sin modelo ni base de datos.

Corren con el motor por reglas y la base simulada de `evaluar.py`:

    python eval/test_ajuste.py
"""

import os
import sys
from pathlib import Path

os.environ["IA_MODO"] = "reglas"
sys.path.insert(0, str(Path(__file__).resolve().parent))

import evaluar  # noqa: E402  (deja la base simulada)
from app import chat  # noqa: E402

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


# ---------- lectura del texto ----------
check("solo kilos y bins", leer("muéstrame solo los kilos y los bins"), {"columnas": ["Kilos", "Bins"]})
check("quita envases", leer("quita los envases"), {"quitar": ["Envases"]})
check("sin porcentaje ni planillas", leer("sin el porcentaje ni las planillas"), {"quitar": ["% Kilos", "Planillas"]})
check("solo y sin", leer("solo kilos y bins, sin porcentaje"), {"columnas": ["Kilos", "Bins"], "quitar": ["% Kilos"]})
check("menor a mayor", leer("ordénala de menor a mayor"), {"sentido": "asc"})
check("ordena por bins", leer("ordena la tabla por bins"), {"orden": "Bins"})
check("alfabético", leer("ahora ordénala alfabéticamente"), {"sentido": "asc", "orden": "Variedad"})
check("5 primeros", leer("déjame solo los 5 primeros"), {"top": 5})
check("todas las columnas", leer("vuelve a mostrar todas las columnas"), {"reset": True})
check("orden y columna", leer("ordénala por kilos de menor a mayor y deja solo la columna de kilos"),
      {"orden": "Kilos", "columnas": ["Kilos"], "sentido": "asc"})
check("filtro no es ajuste", leer("solo las lapins"), {})
check("filtro no es ajuste 2", leer("ahora solo cerezas"), {})
check("sin filtros no es ajuste", leer("sin filtros, resumen"), {})
check("pregunta normal", leer("¿y cuántos bins?"), {})
check("pregunta normal 2", leer("kilos por variedad de cerezas"), {})
check("consulta nueva: los que menos", leer("¿qué transportistas trajeron menos kilos?", consulta_nueva=True), {"sentido": "asc"})
check("consulta nueva: al menos no pide orden",
      "sentido" in leer("productores con al menos 3 planillas", consulta_nueva=True), False)
check("consulta nueva: top no se repite", leer("top 5 transportistas", consulta_nueva=True), {})
check("comparación: quita variación",
      leer("quita la columna de variación", ["Variedad", "CEREZAS (kg)", "CIRUELAS (kg)", "Diferencia", "Var. %"]),
      {"quitar": ["Var. %"]})
check("comparación: solo cerezas es columna",
      leer("solo la columna de cerezas", ["Variedad", "CEREZAS (kg)", "CIRUELAS (kg)", "Diferencia", "Var. %"]),
      {"columnas": ["CEREZAS (kg)"]})

# ---------- nombres que escribe el modelo ----------
check("modelo: porcentaje", chat._columna("porcentaje", COLS), "% Kilos")
check("modelo: % Kilos", chat._columna("% Kilos", COLS), "% Kilos")
check("modelo: kilo", chat._columna("Kilo", COLS), "Kilos")
check("modelo: kg", chat._columna("kg", COLS), "Kilos")
check("modelo: desconocida", chat._columna("precio", COLS), None)
check("modelo: plan", chat._ajuste_plan({"columnas": ["kilos", "Bins", "variedad"], "quitar": [], "ordenar_por": "bins",
                                         "sentido": "asc", "top": 0}, COLS),
      {"columnas": ["Kilos", "Bins"], "orden": "Bins", "sentido": "asc"})
check("modelo: todas", chat._ajuste_plan({"columnas": ["todas"]}, COLS), {"reset": True})

# ---------- conversación completa (motor por reglas) ----------
base = evaluar.tabla_falsa("Variedad")
r = conversar("kilos por variedad", "solo kilos y bins")
check("tabla con dos columnas", r["table"]["columns"], ["Variedad", "Kilos", "Bins"])
check("no consulta de nuevo", evaluar.llamadas, [])
check("misma cantidad de filas", len(r["table"]["rows"]), 30)
check("sin claves internas en la respuesta", [k for k in r if k.startswith("_")], [])

r = conversar("kilos por variedad", "solo kilos y bins", "ordénala por bins")
check("acumula: columnas", r["table"]["columns"], ["Variedad", "Kilos", "Bins"])
check("acumula: orden por bins", r["table"]["rows"][0][2], max(x[2] for x in base["rows"]))

r = conversar("kilos por variedad", "solo kilos y bins", "ordénala por bins", "tabla completa")
check("tabla completa: columnas", r["table"]["columns"], COLS)
check("tabla completa: orden original", r["table"]["rows"][0][0], base["rows"][0][0])

r = conversar("kilos por variedad", "ordénala de menor a mayor")
check("menor a mayor", r["table"]["rows"][0][0], base["rows"][-1][0])

r = conversar("kilos por variedad", "solo los 5 primeros")
check("5 primeros", len(r["table"]["rows"]), 5)

r = conversar("kilos por variedad", "solo kilos", "ordénala alfabéticamente")
check("alfabético", r["table"]["rows"][0][0], sorted(x[0] for x in base["rows"])[0])

r = conversar("top 5 transportistas", "ordénala de menor a mayor")
check("top 5 y luego orden: usa la tabla completa", r["table"]["rows"][0][0], evaluar.tabla_falsa("Transportista")["rows"][-1][0])
check("top 5 y luego orden: sigue mostrando 5", len(r["table"]["rows"]), 5)

r = conversar("kilos por variedad solo con kilos y bins")
check("consulta nueva con columnas", r["table"]["columns"], ["Variedad", "Kilos", "Bins"])

r = conversar("¿qué transportistas trajeron menos kilos?")
menor = evaluar.tabla_falsa("Transportista")["rows"][-1]
check("los que menos: primera fila", r["table"]["rows"][0][0], menor[0])
check("los que menos: la frase nombra al menor", f"El que menos tiene es {menor[0]}" in r["answer"]["lead"], True)

r = conversar("kilos por variedad", "solo kilos y bins", "kilos por productor")
check("consulta nueva vuelve a la tabla completa", r["table"]["columns"][1:], COLS[1:])

r = conversar("kilos por variedad", "solo kilos", "cuántos kilos en total, sin filtros")
check("un resumen borra la tabla guardada", "_tabla" in r["context"], False)

r = conversar("kilos por día", "ordénala de la más reciente a la más antigua")
check("fechas: más reciente primero", r["table"]["rows"][0][0], evaluar.tabla_falsa("Fecha")["rows"][-1][0])

r = conversar("comparar cerezas vs ciruelas por variedad", "quita la columna de variación")
check("comparación sin variación", r["table"]["columns"], ["Variedad", "CEREZAS (kg)", "CIRUELAS (kg)", "Diferencia"])

# ---------- memoria ----------
r = conversar("kilos de cerezas en diciembre", "kilos de ciruelas en enero", "kilos por productor")
turnos = r["context"]["_turnos"]
check("guarda los turnos", [x["pregunta"] for x in turnos],
      ["kilos de cerezas en diciembre", "kilos de ciruelas en enero", "kilos por productor"])
check("turno con filtros del modelo", turnos[0]["filtros"],
      {"desde": "2025-12-01", "hasta": "2025-12-31", "especie": "CEREZAS"})
r = conversar(*["kilos por variedad"] * 6)
check("máximo de turnos", len(r["context"]["_turnos"]), chat.MAX_TURNOS)

r = conversar("kilos por variedad", "hola")
check("la ayuda conserva la tabla", "_tabla" in r["context"], True)

# ---------- datos para conversar ----------
ctx = conversar("kilos por variedad")["context"]
d = chat._datos_conversar(ctx, chat.norm("¿quién está en el puesto 20?"))
check("incluye la fila 20", [f[0] for f in d["tabla"]["filas"]], [*range(1, 13), 20])
d = chat._datos_conversar(ctx, chat.norm("¿cuántos kilos tuvo la variedad boreal?"))
check("incluye la fila nombrada", d["tabla"]["filas"][-1][1], "BOREAL")
d = chat._datos_conversar(ctx, chat.norm("¿cuál fue el último?"))
check("incluye las últimas", [f[0] for f in d["tabla"]["filas"]][-3:], [28, 29, 30])

print(f"\n{'Todo correcto' if not fallas else f'{fallas} fallas'}")
sys.exit(1 if fallas else 0)
