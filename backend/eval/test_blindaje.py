"""Reglas que corrigen planes del modelo que varían de una corrida a otra, sin modelo ni base de datos.

Cada caso le pasa al chat el plan exacto que el modelo devolvió alguna vez (y que hizo fallar el examen)
y revisa con qué filtros se consultó. Los casos de control llevan planes correctos que no deben cambiar.

    python eval/test_blindaje.py
"""

import os
import sys
from pathlib import Path

os.environ["IA_MODO"] = "reglas"
sys.path.insert(0, str(Path(__file__).resolve().parent))

import evaluar  # noqa: E402  (deja la base simulada)
from app import chat, ia  # noqa: E402

fallas = 0
ia._escribir = evaluar.escribir_falso  # la redacción no se prueba aquí


def check(nombre, obtenido, esperado):
    global fallas
    ok = obtenido == esperado
    fallas += not ok
    print(f"{'ok   ' if ok else 'FALLA'} {nombre}" + ("" if ok else f"\n        obtuve   {obtenido}\n        esperaba {esperado}"))


def con_plan(pregunta, plan):
    """Responde la pregunta como si el modelo hubiera devuelto `plan`; da los filtros de la consulta."""
    activo, interpretar = ia.activo, ia.interpretar
    ia.activo = lambda: True
    ia.interpretar = lambda *a, **k: dict(plan)
    try:
        evaluar.llamadas.clear()
        chat.answer(pregunta, {})
    finally:
        ia.activo, ia.interpretar = activo, interpretar
    consultas = [c[1] if c[0] == "resumen" else c[2] for c in evaluar.llamadas if c[0] in ("resumen", "agrupado")]
    return consultas[0] if consultas else None


def fechas(f):
    return {k: f[k] for k in ("desde", "hasta") if f and k in f}


# ---------- b41: rango abierto que el modelo cerraba con el fin de mes ----------

f = con_plan("kilos recibidos desde el 01-10-2026",
             {"intencion": "resumen", "desde": "2026-10-01", "hasta": "2026-10-31"})
check("«desde el 01-10-2026»: sin el «hasta» que agregó el modelo", fechas(f), {"desde": "2026-10-01"})

f = con_plan("kilos a partir de noviembre",
             {"intencion": "resumen", "desde": "2026-11-01", "hasta": "2026-11-30"})
check("«a partir de noviembre»: queda abierto", fechas(f), {"desde": "2026-11-01"})

f = con_plan("kilos hasta el 15-11-2026",
             {"intencion": "resumen", "desde": "2026-11-01", "hasta": "2026-11-15"})
check("«hasta el 15-11-2026»: sin el «desde» que agregó el modelo", fechas(f), {"hasta": "2026-11-15"})

# controles: rangos cerrados que dijo el usuario
f = con_plan("kilos desde el 01-10-2026 hasta el 31-10-2026",
             {"intencion": "resumen", "desde": "2026-10-01", "hasta": "2026-10-31"})
check("control: «desde … hasta …» queda cerrado", fechas(f), {"desde": "2026-10-01", "hasta": "2026-10-31"})

f = con_plan("kilos del 01-10-2026 al 15-10-2026",
             {"intencion": "resumen", "desde": "2026-10-01", "hasta": "2026-10-15"})
check("control: «del … al …» queda cerrado", fechas(f), {"desde": "2026-10-01", "hasta": "2026-10-15"})

f = con_plan("kilos en octubre",
             {"intencion": "resumen", "desde": "2026-10-01", "hasta": "2026-10-31"})
check("control: «en octubre» es el mes completo", fechas(f), {"desde": "2026-10-01", "hasta": "2026-10-31"})

# ---------- DAT-01 y DAT-02: con varias fechas, o con días de la semana, manda el plan de la IA ----------

f = con_plan("kilos desde el 1 hasta el 15 de noviembre",
             {"intencion": "resumen", "desde": "2026-11-01", "hasta": "2026-11-15"})
check("DAT-01: «desde el 1 hasta el 15 de noviembre» conserva el rango de la IA", fechas(f),
      {"desde": "2026-11-01", "hasta": "2026-11-15"})
f = con_plan("kilos desde noviembre hasta el 10 de diciembre",
             {"intencion": "resumen", "desde": "2026-11-01", "hasta": "2026-12-10"})
check("DAT-01: «desde noviembre hasta el 10 de diciembre» conserva el rango de la IA", fechas(f),
      {"desde": "2026-11-01", "hasta": "2026-12-10"})
f = con_plan("kilos del lunes", {"intencion": "resumen", "desde": "2026-12-14", "hasta": "2026-12-14"})
check("DAT-02: «kilos del lunes» conserva la fecha de la IA", fechas(f), {"desde": "2026-12-14", "hasta": "2026-12-14"})
f = con_plan("cuánta fruta llegó el miércoles", {"intencion": "resumen", "desde": "2026-12-16", "hasta": "2026-12-16"})
check("DAT-02: «el miércoles» conserva la fecha de la IA", fechas(f), {"desde": "2026-12-16", "hasta": "2026-12-16"})
check("DAT-02: la IA recibe la fecha de cada día de la semana",
      all(f"- el {d}:" in ia._fechas_de_referencia(__import__("datetime").date(2026, 12, 18)) for d in ia.DIAS_SEMANA), True)

# ---------- c04: lo excluido no queda como filtro en otro campo ----------

f = con_plan("kilos por especie sin contar tuniche",
             {"intencion": "ranking", "agrupar_por": "especie", "huerto": "TUNICHE FRUIT"})
check("«sin contar tuniche»: sin el predio TUNICHE FRUIT que agregó el modelo",
      ("NomPredio" in f, f.get("!Facilitie")), (False, ["CENTRAL FRUTICOLA TUNICHE"]))

f = con_plan("kilos por especie sin contar tuniche",
             {"intencion": "ranking", "agrupar_por": "especie", "columnas": ["Kilos"]})
check("«sin contar tuniche» con el plan correcto: igual", ("NomPredio" in f, f.get("!Facilitie")),
      (False, ["CENTRAL FRUTICOLA TUNICHE"]))

# controles: lo nombrado antes de la exclusión sigue siendo filtro
f = con_plan("kilos del predio tuniche fruit sin contar cerezas",
             {"intencion": "resumen", "huerto": "TUNICHE FRUIT"})
check("control: «del predio tuniche fruit sin contar cerezas» mantiene el predio",
      (f.get("NomPredio"), f.get("!Especie")), ("TUNICHE FRUIT", ["CEREZAS"]))

f = con_plan("kilos de persica por especie sin contar cerezas",
             {"intencion": "ranking", "agrupar_por": "especie", "productor": "AGRICOLA PERSICA SPA"})
check("control: «de persica … sin contar cerezas» mantiene el productor",
      (f.get("Productor"), f.get("!Especie")), ("AGRICOLA PERSICA SPA", ["CEREZAS"]))

# ---------- u065: aclaración con otro alfabeto ----------

aclarar = ia.aclarar
ia.aclarar = lambda plan: ("¿Cuál es el detalle que te gustaría ver? ¿es de una planilla o quieres un resumen de"
                           "某种特定类型的水果的详细信息？")
activo, interpretar = ia.activo, ia.interpretar
ia.activo, ia.interpretar = (lambda: True), (lambda *a, **k: {"intencion": "aclarar"})
try:
    r = chat.answer("dame el detalle", {})
finally:
    ia.aclarar, ia.activo, ia.interpretar = aclarar, activo, interpretar
check("aclaración en otro alfabeto: se cambia por la pregunta fija",
      (r.get("text") == chat.ACLARACION_FIJA, bool((r.get("context") or {}).get("_pendiente"))), (True, True))

# ---------- u078: posición en la tabla anterior, sin IA ----------


def conversar(*turnos):
    context, out = {}, {}
    for t in turnos:
        evaluar.llamadas.clear()
        out = chat.answer(t, context)
        context = out.get("context") or {}
    return out


base = conversar("top 5 transportistas")
filas = (base.get("table") or {}).get("rows") or []
columnas = (base.get("table") or {}).get("columns") or []
k = columnas.index("Kilos") if "Kilos" in columnas else None
check("control: «top 5 transportistas» muestra 5 filas", len(filas), 5)


def fila_txt(i):
    return f"{filas[i][0]}, con {chat.fmt_int(filas[i][k])} kg"


r = conversar("top 5 transportistas", "¿y el último?")
check("«¿y el último?» con top 5: el quinto, sin IA",
      (r.get("text"), r.get("motor")), (f"El último de la tabla (5.º lugar) es {fila_txt(4)}.", "reglas"))
r = conversar("top 5 transportistas", "¿y el segundo cuánto tiene?")
check("«¿y el segundo cuánto tiene?»", r.get("text"), f"El segundo es {fila_txt(1)}.")
r = conversar("top 5 transportistas", "y el penúltimo")
check("«y el penúltimo»", r.get("text"), f"El penúltimo de la tabla (4.º lugar) es {fila_txt(3)}.")
r = conversar("top 5 transportistas", "¿quién es el tercero?")
check("«¿quién es el tercero?»", r.get("text"), f"El tercero es {fila_txt(2)}.")
r = conversar("top 5 transportistas", "el puesto 4")
check("«el puesto 4»", r.get("text"), f"El cuarto es {fila_txt(3)}.")
r = conversar("top 5 transportistas", "¿y el segundo transportista?")
check("«¿y el segundo transportista?» (nombra la columna)", r.get("text"), f"El segundo es {fila_txt(1)}.")
# controles: no es una posición en esta tabla
r = conversar("top 5 transportistas", "¿y el último mes?")
check("control: «¿y el último mes?» no es una fila de esta tabla",
      (r.get("text") or "").startswith("El último de la tabla"), False)
r = conversar("¿y el último?")
check("control: sin tabla anterior no responde por posición",
      (r.get("text") or "").startswith("El último de la tabla"), False)
r = conversar("top 5 transportistas", "¿y por especie?")
check("control: «¿y por especie?» sigue siendo un desglose", bool((r.get("table") or {}).get("rows")), True)

# ---------- IA primero: con la IA activa, ella responde; las reglas corrigen y respaldan ----------


def con_ia(pregunta, context, plan, **falsos):
    """Responde con la IA "activa": interpretar devuelve `plan` y las funciones de redacción dadas en `falsos`."""
    guardados = {k: getattr(ia, k) for k in ["activo", "interpretar", "redaccion_activa", *falsos]}
    ia.activo, ia.redaccion_activa = (lambda: True), (lambda: True)
    ia.interpretar = lambda *a, **k: dict(plan)
    for k, f in falsos.items():
        setattr(ia, k, f)
    try:
        evaluar.llamadas.clear()
        return chat.answer(pregunta, dict(context))
    finally:
        for k, f in guardados.items():
            setattr(ia, k, f)


ctx_top5 = conversar("top 5 transportistas").get("context") or {}
recibidos = {}


def conversar_bien(plan, datos):
    recibidos["fila"] = (datos.get("fila_pedida") or {}).get("fila")
    return f"El quinto transportista es {filas[4][0]}."


r = con_ia("¿y el último?", ctx_top5, {"intencion": "aclarar"}, posicion=conversar_bien)
check("IA: «¿y el último?» lo responde la IA (la intención se corrige a conversar)",
      (r.get("motor"), r.get("text")), ("ia", f"El quinto transportista es {filas[4][0]}."))
check("IA: recibe la fila pedida (la quinta, no la última de todo el ranking)",
      list((recibidos.get("fila") or {}).values())[:1], [filas[4][0]])
r = con_ia("¿y el último?", ctx_top5, {"intencion": "conversar"},
           posicion=lambda plan, datos: f"El último es {filas[0][0]}.")
check("IA: si nombra otra fila, la regla la corrige", r.get("text"), f"El último de la tabla (5.º lugar) es {fila_txt(4)}.")
r = con_ia("¿y el último?", ctx_top5, {"intencion": "conversar"},
           posicion=lambda plan, datos: f"El quinto es {filas[4][0]}; lidera {filas[0][0]}.")
check("IA: si además nombra otra fila (quién lidera), también se corrige", r.get("text"), f"El último de la tabla (5.º lugar) es {fila_txt(4)}.")
check("IA: sin consultar de nuevo la base", evaluar.llamadas, [])

r = con_ia("gracias", {}, {"intencion": "otro"}, charlar=lambda plan: "¡De nada! Cuando quieras seguimos con la fruta.")
check("IA: la charla la escribe la IA", (r.get("motor"), r.get("text"), bool(r.get("answer"))),
      ("ia", "¡De nada! Cuando quieras seguimos con la fruta.", False))
r = con_ia("gracias", {}, {"intencion": "otro"}, charlar=lambda plan: "不客气！")
check("IA: charla en otro alfabeto → frase de respaldo", r.get("text"), "De nada. Cuando quieras seguimos.")

intentos = iter(["¿Qué detalle quieres? 某种特定的", "¿De qué planilla o lote quieres el detalle?"])
r = con_ia("dame el detalle", {}, {"intencion": "aclarar"}, aclarar=lambda plan: next(intentos))
check("IA: aclaración en otro alfabeto → se le pide de nuevo a la IA",
      (r.get("text"), r.get("motor")), ("¿De qué planilla o lote quieres el detalle?", "ia"))

print("\nTodo correcto" if not fallas else f"\n{fallas} fallas")
sys.exit(1 if fallas else 0)
