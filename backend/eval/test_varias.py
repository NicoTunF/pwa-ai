"""Pedidos múltiples: la IA separa el mensaje en consultas y el chat responde cada una (sin modelo ni base).

Se simula lo que devuelve la IA (su plan, con la lista «consultas») y se revisa qué consultas hizo el chat.

    python eval/test_varias.py
"""

import os
import sys
from pathlib import Path

os.environ["IA_MODO"] = "reglas"
sys.path.insert(0, str(Path(__file__).resolve().parent))

import evaluar  # noqa: E402  (deja la base simulada)
from app import chat, ia  # noqa: E402

fallas = 0
ia._escribir = evaluar.escribir_falso


def check(nombre, obtenido, esperado):
    global fallas
    ok = obtenido == esperado
    fallas += not ok
    print(f"{'ok   ' if ok else 'FALLA'} {nombre}" + ("" if ok else f"\n        obtuve   {obtenido}\n        esperaba {esperado}"))


def con_planes(mensaje, planes, context=None):
    """Responde como si la IA devolviera `planes[pregunta]` para cada pregunta que se le hace."""
    vistas = []

    def interpretar(m, *a, **k):
        vistas.append(m)
        return dict(planes.get(m) or {"intencion": "resumen", "agrupar_por": "ninguno", "desde": "", "hasta": ""})

    guardado = ia.activo, ia.interpretar
    ia.activo, ia.interpretar = (lambda: True), interpretar
    try:
        evaluar.llamadas.clear()
        out = chat.answer(mensaje, dict(context or {}))
    finally:
        ia.activo, ia.interpretar = guardado
    return out, vistas


def grupos_consultados():
    return [c[1] for c in evaluar.llamadas if c[0] == "agrupado"]


def filtros_de(i):
    consultas = [c for c in evaluar.llamadas if c[0] in ("resumen", "agrupado")]
    c = consultas[i]
    return c[1] if c[0] == "resumen" else c[2]


# ---------- «reporte de cerezas: por variedad, por productor y por planta» ----------
msg = "genera un reporte de las cerezas: kilos por variedad, por productor y por planta"
partes = ["kilos de cerezas por variedad", "kilos de cerezas por productor", "kilos de cerezas por planta"]
planes = {
    msg: {"intencion": "ranking", "agrupar_por": "variedad", "especie": "CEREZAS", "consultas": partes},
    partes[0]: {"intencion": "ranking", "agrupar_por": "variedad", "especie": "CEREZAS"},
    partes[1]: {"intencion": "ranking", "agrupar_por": "productor", "especie": "CEREZAS"},
    partes[2]: {"intencion": "ranking", "agrupar_por": "facility", "especie": "CEREZAS"},
}
out, vistas = con_planes(msg, planes)
check("tres consultas → tres respuestas (dos en «antes» y la última)", len(out.get("antes") or []) + 1, 3)
check("cada consulta la interpreta la IA (mensaje + 3 consultas)", vistas, [msg, *partes])
check("los desgloses pedidos, en orden", grupos_consultados(), ["Variedad", "Productor", "Facilitie"])
check("las tres son de cerezas", [filtros_de(i).get("Especie") for i in range(3)], ["CEREZAS"] * 3)
check("el pedido queda recordado para «lo mismo»", (out.get("context") or {}).get("_pedido", {}).get("consultas"), partes)

# ---------- cada consulta parte del contexto del chat: un filtro no se cuela en la siguiente ----------
msg = "kilos de ayer en tuniche y por especie de este mes"
partes = ["kilos de ayer en Tuniche", "kilos por especie de este mes"]
planes = {
    msg: {"intencion": "resumen", "consultas": partes},
    partes[0]: {"intencion": "resumen", "desde": "2026-12-17", "hasta": "2026-12-17",
                "facility": "CENTRAL FRUTICOLA TUNICHE", "usa_filtros_anteriores": False},
    partes[1]: {"intencion": "ranking", "agrupar_por": "especie", "desde": "2026-12-01", "hasta": "2026-12-18",
                "usa_filtros_anteriores": True},
}
out, _ = con_planes(msg, planes)
check("la segunda consulta no hereda la planta de la primera", "Facilitie" in filtros_de(1), False)

# ---------- validación de la lista ----------
check("vacías, repetidas e igual al mensaje se descartan",
      chat._consultas_del_plan({"consultas": ["kilos por especie", "", "Kilos por especie", "x", "MENSAJE"]}, "mensaje"),
      ["kilos por especie", "x"])
check("máximo 5 consultas", len(chat._consultas_del_plan({"consultas": [f"kilos por {g}" for g in "abcdefg"]}, "m")), 5)
check("una sola consulta no se separa", chat._consultas_del_plan({"consultas": ["kilos por especie"]}, "m"), [])
check("sin el campo, nada cambia", chat._consultas_del_plan({"intencion": "resumen"}, "m"), [])

# ---------- dentro de una consulta separada no se vuelve a separar ----------
msg = "kilos por especie y por planta"
partes = ["kilos por especie", "kilos por planta"]
planes = {
    msg: {"intencion": "ranking", "agrupar_por": "especie", "consultas": partes},
    partes[0]: {"intencion": "ranking", "agrupar_por": "especie", "consultas": ["otra", "más"]},
    partes[1]: {"intencion": "ranking", "agrupar_por": "facility"},
}
out, vistas = con_planes(msg, planes)
check("no separa dentro de una consulta ya separada", (len(out.get("antes") or []) + 1, vistas), (2, [msg, *partes]))

# ---------- sin consultas: igual que antes ----------
out, vistas = con_planes("kilos por especie", {"kilos por especie": {"intencion": "ranking", "agrupar_por": "especie"}})
check("un pedido simple sigue siendo una sola respuesta", (out.get("antes"), grupos_consultados()), (None, ["Especie"]))

# ---------- «hazme un gráfico de torta» sobre la tabla anterior ----------
base = chat.answer("kilos por especie", {})   # sin IA: tabla por especie
planes = {"hazme un grafico de torta": {"intencion": "resumen", "agrupar_por": "ninguno", "usa_filtros_anteriores": True,
                                       "columnas": ["Kilos"]}}
out, _ = con_planes("hazme un grafico de torta", planes, base.get("context"))
check("gráfico de la tabla anterior: misma tabla, sin consultar de nuevo, con torta",
      ((out.get("table") or {}).get("columns", [None])[0], ((out.get("table") or {}).get("chart") or {}).get("tipo"),
       evaluar.llamadas), ("Especie", "torta", []))

# ---------- un pedido nuevo no arrastra la fruta de la pregunta anterior ----------
msg = "quiero un reporte de la semana pasada por planta y por especie"
partes = ["kilos de ciruelas por planta la semana pasada", "kilos de ciruelas por especie la semana pasada"]
planes = {
    msg: {"intencion": "ranking", "agrupar_por": "facility", "desde": "2026-12-07", "hasta": "2026-12-13",
          "usa_filtros_anteriores": False, "consultas": partes},
    partes[0]: {"intencion": "ranking", "agrupar_por": "facility", "especie": "CIRUELAS",
                "desde": "2026-12-07", "hasta": "2026-12-13"},
    partes[1]: {"intencion": "ranking", "agrupar_por": "especie", "especie": "CIRUELAS",
                "desde": "2026-12-07", "hasta": "2026-12-13"},
}
out, _ = con_planes(msg, planes, {"Especie": "CIRUELAS"})
check("pedido nuevo: las consultas no arrastran la fruta de la pregunta anterior (no arrastra la fruta)",
      [filtros_de(i).get("Especie") for i in range(2)], [None, None])
out, _ = con_planes("kilos de ciruelas por planta y por especie", {
    "kilos de ciruelas por planta y por especie": {"intencion": "ranking", "agrupar_por": "facility", "especie": "CIRUELAS",
                                                   "usa_filtros_anteriores": False,
                                                   "consultas": ["kilos de ciruelas por planta", "kilos de ciruelas por especie"]},
    "kilos de ciruelas por planta": {"intencion": "ranking", "agrupar_por": "facility", "especie": "CIRUELAS"},
    "kilos de ciruelas por especie": {"intencion": "ranking", "agrupar_por": "especie", "especie": "CIRUELAS"}})
check("control: si el mensaje nombra la fruta, se mantiene", [filtros_de(i).get("Especie") for i in range(2)],
      ["CIRUELAS", "CIRUELAS"])

print("\nTodo correcto" if not fallas else f"\n{fallas} fallas")
sys.exit(1 if fallas else 0)
