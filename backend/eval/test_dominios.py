"""Pruebas de los dominios distintos de la recepción (proceso). Sin modelo ni base de datos: corre
los casos de la etapa 6 por el motor por reglas y revisa cómo se decide de qué dominio habla una pregunta.

    python eval/test_dominios.py
"""

import json
import os
import sys
from pathlib import Path

os.environ["IA_MODO"] = "reglas"
sys.path.insert(0, str(Path(__file__).resolve().parent))

import evaluar  # noqa: E402  (deja la base simulada)
from app import chat, dominios  # noqa: E402

fallas = 0


def check(nombre, obtenido, esperado):
    global fallas
    ok = obtenido == esperado
    fallas += not ok
    print(f"{'ok   ' if ok else 'FALLA'} {nombre}" + ("" if ok else f"\n        obtuve   {obtenido}\n        esperaba {esperado}"))


def dominio(texto, context=None):
    d = dominios.detectar(chat.norm(texto), context or {})
    return d.clave if d else "recepcion"


# ---------- de qué dominio habla la pregunta ----------
check("procesados", dominio("kilos procesados por variedad"), "proceso")
check("se procesó", dominio("¿cuánto se procesó ayer?"), "proceso")
check("rendimiento", dominio("rendimiento de las cerezas"), "proceso")
check("merma", dominio("¿cuánta merma hubo?"), "proceso")
check("cajas producidas", dominio("cajas producidas en diciembre"), "proceso")
check("por línea", dominio("kilos por línea"), "proceso")
check("recibidos", dominio("kilos recibidos por variedad"), "recepcion")
check("planilla", dominio("planilla 2726"), "recepcion")
check("sin pistas: recepción", dominio("kilos de cerezas en diciembre"), "recepcion")
check("sin pistas: sigue el chat", dominio("¿y por variedad?", {"_dominio": "proceso"}), "proceso")
check("vuelve a recepción", dominio("¿y cuánto se recibió?", {"_dominio": "proceso"}), "recepcion")
check("recepción a proceso es un tipo de recepción", dominio("kilos de recepción fruta a proceso"), "recepcion")
check("cajas plásticas es un envase", dominio("kilos en cajas plásticas"), "recepcion")
check("fruta de exportación sigue en recepción", dominio("kilos de fruta de exportación"), "recepcion")
check("nombra las dos: manda la primera", dominio("kilos procesados de lo recibido en diciembre"), "proceso")

# ---------- filtros que el dominio no tiene ----------
propios, ajenos = dominios.PROCESO.separar({"Especie": "CEREZAS", "Transportista": "X", "!Envase": ["Y"], "desde": "2026-01-01"})
check("separa los filtros propios", propios, {"Especie": "CEREZAS", "desde": "2026-01-01"})
check("y los que no tiene", ajenos, ["Transportista", "Envase"])
w, params = dominios.PROCESO.where({"Especie": ["CEREZAS", "CIRUELAS"], "!Facilitie": ["CERASUS"], "desde": "2026-01-01"})
check("where: siempre solo cerrados", w.startswith(" WHERE Estado = 'CERRADO' AND "), True)
check("where: parámetros", params, ["2026-01-01", "CERASUS", "CEREZAS", "CIRUELAS"])

# ---------- los casos de la etapa 6, por reglas ----------
casos = [c for c in json.loads((evaluar.AQUI / "casos.json").read_text(encoding="utf-8")) if c["etapa"] in (6, 7)]
for caso in casos:
    r = evaluar.correr(caso)
    problemas = evaluar.revisar(caso["espera"], r)
    check(f"{caso['id']} {' → '.join(caso['turnos'])}", problemas, [])

# ---------- más dominios ----------
check("calibre es packing", dominio("cajas por calibre"), "packing")
check("pallets es packing", dominio("¿cuántos pallets hay de cerezas?"), "packing")
check("existencia", dominio("fruta en existencia"), "existencia")
check("sin procesar es existencia aunque diga recibida", dominio("fruta recibida sin procesar"), "existencia")
check("saldo de envases", dominio("saldo de envases de santa rosa"), "envases")
check("totes despachados", dominio("totes despachados en noviembre"), "envases")
check("envases recibidos sigue en recepción", dominio("¿cuántos envases se recibieron?"), "recepcion")
check("bins recibidos sigue en recepción", dominio("bins recibidos por productor"), "recepcion")

# ---------- regla del charter: la capa de datos no deja pasar cliente, etiqueta ni nave ----------
from app import recepcion as rf  # noqa: E402

for sql in ("SELECT NomEtiqueta FROM x", "SELECT CodVariedadEti FROM x", "SELECT RECIBIDOR FROM dbo.view_full_cargo",
            "SELECT NAVE FROM x", "SELECT CodPLU FROM x", "SELECT * FROM dbo.view_full_cargo"):
    try:
        rf.run(sql)
        check(f"bloquea: {sql}", "pasó", "bloqueada")
    except rf.DatoRestringido:
        check(f"bloquea: {sql}", "bloqueada", "bloqueada")
    except Exception as e:  # noqa: BLE001  (sin base: si llegó hasta la conexión, no la bloqueó)
        check(f"bloquea: {sql}", "bloqueada" if "full_cargo" in sql and False else f"pasó ({type(e).__name__})", "bloqueada")
for dom in dominios.DOMINIOS.values():
    w, _ = dom.where({k: "x" for k in dom.columnas})
    sqls = [f"SELECT {dom._select()} FROM {dom.vista}{w}", *[e for e, _ in dom.grupos.values()]]
    check(f"{dom.clave}: sus consultas no nombran columnas prohibidas", [q for q in sqls if rf.PROHIBIDO_RE.search(q)], [])

# ---------- la recepción no cambia ----------
out = chat.answer("kilos por variedad de cerezas", {})
check("recepción: mismas columnas", out["table"]["columns"], ["Variedad", "Planillas", "Bins", "Envases", "Kilos", "% Kilos"])
check("recepción: sin marca de dominio", "_dominio" in out["context"], False)

# ---------- textos de plantilla del proceso ----------
out = chat.answer("kilos procesados por variedad", {})
a = out["answer"]
check("título", a["title"], "Kilos procesados por variedad")
check("destaca la exportación", [s["label"] for s in a["stats"]][:2], ["Kilos procesados", "Exportación"])
check("avisa que son solo cerrados", a["details"][-1]["label"], "Solo procesos cerrados")
out = chat.answer("kilos procesados de cerezas del transportista CARLOS RUZ", {})
check("avisa el filtro que no existe", any("no tienen este filtro" in p for p in out["answer"].get("points", [])), True)

print()
print("Todo bien." if not fallas else f"{fallas} fallas.")
sys.exit(1 if fallas else 0)
