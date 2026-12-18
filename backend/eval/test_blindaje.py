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

print("\nTodo correcto" if not fallas else f"\n{fallas} fallas")
sys.exit(1 if fallas else 0)
