"""Evaluación del chat contra un set fijo de preguntas (regresión).

Corre cada caso de `casos.json` por el motor real (`chat.answer`), con el modelo de Ollama
interpretando la pregunta, pero con la base de datos simulada: se registra QUÉ consulta decidió
hacer el chat (filtros, agrupación, tabla resultante) y se compara con lo esperado. Así se puede
medir si un cambio en las instrucciones del modelo rompe preguntas que antes funcionaban.

Uso (desde `backend/`, con un túnel a Ollama: `ssh -N -L 11435:localhost:11434 serveria`):

    python eval/evaluar.py --guardar base            # corre todo y guarda eval/resultados/base.json
    python eval/evaluar.py --etapa 0 --base base     # solo los casos de la etapa 0, comparando con "base"
    python eval/evaluar.py --solo a01,a02 -v         # casos puntuales, mostrando el detalle

La redacción (paso 2) se reemplaza por un texto fijo: aquí se evalúa la interpretación, que es lo
que cambia al tocar el esquema. `--redaccion` usa la redacción real del modelo.
"""

import argparse
import json
import os
import sys
import time
import types
from datetime import date, timedelta
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent))
sys.modules.setdefault("pyodbc", types.ModuleType("pyodbc"))  # la base se simula: no hace falta el driver

os.environ.setdefault("IA_MODO", "ollama")
os.environ.setdefault("OLLAMA_URL", "http://localhost:11435")
os.environ.setdefault("IA_TIMEOUT", "90")

from app import chat, dominios, ia  # noqa: E402
from app import recepcion as rf  # noqa: E402

CATALOGO = json.loads((AQUI / "catalogo.json").read_text(encoding="utf-8"))
CATS, RANGO = CATALOGO["cats"], CATALOGO["rango"]
DATA_MAX = date.fromisoformat(RANGO["max"])

# ---------- base de datos simulada ----------

llamadas: list = []     # consultas que el chat le hizo a la "base" en el turno actual
escritos: list = []     # datos que se le pasaron al modelo para redactar o conversar

N_FILAS = 30
CATALOGO_DE_GRUPO = {"Facilitie": "Facilitie", "GrupoProductor": "NombreGrupoProductor", "Productor": "Productor",
                     "NomPredio": "NomPredio", "CSG": "CSG", "Especie": "Especie", "Variedad": "Variedad",
                     "Transportista": "Transportista"}


def tabla_falsa(group: str) -> dict:
    """Tabla determinista: kilos de mayor a menor; bins y planillas en otro orden, para probar ordenamientos."""
    _, title = rf.GROUP_COLUMNS[group]
    if group in CATALOGO_DE_GRUPO:
        etiquetas = list(CATS[CATALOGO_DE_GRUPO[group]])[:N_FILAS]
    elif group == "Fecha":
        etiquetas = [rf.fmt_date((DATA_MAX - timedelta(days=N_FILAS - 1 - i)).isoformat()) for i in range(N_FILAS)]
    elif group == "Mes":
        etiquetas = [f"{rf.MESES[m - 1].capitalize()} 2026" for m in range(1, 12)]
    elif group == "Semana":
        etiquetas = [f"Semana {s} (2026)" for s in range(20, 47)]
    else:
        etiquetas = [f"T{100 + i:05d}" for i in range(N_FILAS)]
    n = len(etiquetas)
    rows, total = [], sum((n - i) * 1000 + 7 for i in range(n))
    for i, e in enumerate(etiquetas):
        kilos = (n - i) * 1000 + 7
        bins = ((i * 7) % n + 1) * 10
        rows.append([e, (i * 3) % n + 1, bins, bins * 20, kilos, round(100 * kilos / total, 1)])
    return {"columns": [title, "Planillas", "Bins", "Envases", "Kilos", "% Kilos"], "rows": rows, "total": n,
            "measures": ["Planillas", "Bins", "Envases", "Kilos", "% Kilos"]}


def _resumen(filters):
    llamadas.append(("resumen", dict(filters)))
    # Cifras distintas según los filtros, para que una comparación no dé "lo mismo"
    k = 1_000_000 + 1000 * (sum(map(ord, json.dumps(filters, sort_keys=True, default=str))) % 900)
    # Igual que la base real, el período con datos queda dentro de las fechas pedidas
    return {"planillas": 120, "bins": 3400, "envases": 51000, "kilos": k,
            "desde": max(filters.get("desde") or RANGO["min"], RANGO["min"]),
            "hasta": min(filters.get("hasta") or RANGO["max"], RANGO["max"]), "dias": 40}


def _agrupado(group, filters, limit=50):
    llamadas.append(("agrupado", group, dict(filters), limit))
    t = tabla_falsa(group)
    return {**t, "rows": [list(r) for r in t["rows"][:limit]]}


def _ultima_planilla_key():
    llamadas.append(("ultima_planilla",))
    return ("1", "1", 2726)


def _buscar_planilla(numero, filters):
    llamadas.append(("planilla", numero))
    return [("1", "1", numero, "CENTRAL FRUTICOLA TUNICHE", "2026-2027", "2026-11-10")]


def _planilla_detalle(cod, temporada, planilla):
    rows = [[i + 1, "T00137", 40 + i, 400 + 3 * i] for i in range(8)]
    return {"head": {"Facilitie": "CENTRAL FRUTICOLA TUNICHE", "NombreTemporada": "2026-2027",
                     "FechaRecepcion": "2026-11-10", "HoraRecepcion": "10:30", "GuiaSII": "123",
                     "Transportista": "CARLOS RUZ", "Patente": "ABCD12"},
            "constant": {}, "planilla": planilla, "bins": 8, "envases": sum(r[2] for r in rows),
            "kilos": sum(r[3] for r in rows), "productores": ["AGRICOLA PERSICA SPA"], "variedades": ["CEREZAS LAPINS"],
            "table": {"columns": ["Bin", "Lote", "Envases", "Kilos"], "rows": rows, "total": 8,
                      "measures": ["Envases", "Kilos"]}}


rf.catalogs = lambda: CATS
rf.rango = lambda: RANGO
rf.resumen = _resumen
rf.agrupado = _agrupado
rf.ultima_planilla_key = _ultima_planilla_key
rf.buscar_planilla = _buscar_planilla
rf.planilla_detalle = _planilla_detalle

# ---------- otros dominios (proceso): la misma idea, con sus columnas ----------

EXTRA_DOMINIO = {
    "proceso": {"Facilitie": ["CERASUS", "CONFREX SPA"], "Especie": ["PLUMCOTS"], "Variedad": ["SWEET RED 20"]},
    "packing": {"Facilitie": ["CERASUS"], "Calibre": ["J", "2J", "3J", "JD", "2JD", "XL", "XLD", "6J", "7J"],
                "Categoria": ["CAT 1", "CAT 2"]},
    "existencia": {"TipoFruta": ["EXPORTACION", "COMERCIAL", "PRECALIBRE", "BAJA/DESECHO"]},
    "envases": {"Envase": ["BPGE0001 BINS PLASTICO GENERICO", "ESBI0001 ESPONJA BINS"]},
}
ETIQUETAS_PROPIAS = {"Linea": ["COMPAC 1", "COMPAC 2", "UNITEC CEREZA", "HPK", "MANUAL 1"],
                     "Turno": ["TURNO A", "TURNO B"], "TipoProceso": ["Normal", "ReEmbalaje"],
                     "Calibre": ["JD", "2JD", "XLD", "J", "2J", "3JD", "LD", "3J", "XL"],
                     "Categoria": ["CAT 1", "CAT 2"],
                     "Embalaje": ["3.5 KG CARTON", "2.2 KG CARTON", "2.5 KG CARTON", "9,0 KG PLASTICA"],
                     "Movimiento": ["DESPACHO DE ENVASES", "RECEPCION ENVASES", "DESPACHO ENVASES A CLIENTE"],
                     "Bodega": ["BODEGA ENVASES TUNICHE", "BODEGA ENVASES PUQUILLAY", "ENVASES CERASUS"],
                     "Origen": ["Packing", "Recepcion"],
                     "TipoFruta": ["EXPORTACION", "COMERCIAL", "PRECALIBRE", "BAJA/DESECHO"],
                     "Envase": ["TOTE PLASTICO GENERICO", "BINS PLASTICO GENERICO", "SMART PICK PLASTICO GENERICO"]}


usados: list = []       # dominios consultados en el turno actual


def tabla_falsa_dom(dom, group: str) -> dict:
    """Tabla determinista de un dominio: la medida principal de mayor a menor; el resto, en proporción."""
    _, title = dom.grupos[group]
    if group in ETIQUETAS_PROPIAS:
        etiquetas = ETIQUETAS_PROPIAS[group]
    elif group in CATALOGO_DE_GRUPO:
        etiquetas = list(CATS[CATALOGO_DE_GRUPO[group]])[:N_FILAS]
    elif group == "Fecha":
        etiquetas = [rf.fmt_date((DATA_MAX - timedelta(days=N_FILAS - 1 - i)).isoformat()) for i in range(N_FILAS)]
    elif group == "Mes":
        etiquetas = [f"{rf.MESES[m - 1].capitalize()} 2026" for m in range(1, 12)]
    elif group == "Semana":
        etiquetas = [f"Semana {s} (2026)" for s in range(20, 47)]
    else:
        etiquetas = [f"C{100 + i:05d}" for i in range(N_FILAS)]
    n = len(etiquetas)
    enteras = [dom.conteo[0], *[m[0] for m in dom.medidas]]
    total = sum((n - i) * 1000 + 7 for i in range(n))
    rows = []
    for i, e in enumerate(etiquetas):
        principal = (n - i) * 1000 + 7
        # la medida j vale una fracción distinta de la principal, y cambia de orden entre filas
        valores = {enteras[0]: (i * 3) % n + 1, enteras[1]: principal}
        for j, nombre in enumerate(enteras[2:], 2):
            valores[nombre] = principal * ((i * j) % 7 + 1) // (4 * j)
        for nombre, num, den in dom.razones:
            valores[nombre] = round(100 * valores[num] / valores[den], 1)
        rows.append([e, *[valores[c] for c in dom.orden], round(100 * principal / total, 1)])
    columns = [title, *dom.orden, f"% {enteras[1]}"]
    return {"columns": columns, "rows": rows, "total": n, "measures": columns[1:],
            "ocultas": [c for c in columns[1:-1] if dom.visibles and c not in dom.visibles]}


def _simular(dom):
    def resumen(filters):
        llamadas.append(("resumen", dict(filters)))
        usados.append(dom.clave)
        k = 600_000 + 1000 * (sum(map(ord, json.dumps(filters, sort_keys=True, default=str))) % 300)
        valores = {dom.conteo[0]: 85, dom.medidas[0][0]: k}
        for j, (nombre, _) in enumerate(dom.medidas[1:], 2):
            valores[nombre] = k // (2 * j)
        for nombre, num, den in dom.razones:
            valores[nombre] = round(100 * valores[num] / valores[den], 1)
        return {"n": 85, "valores": valores,
                "desde": max(filters.get("desde") or RANGO["min"], RANGO["min"]),
                "hasta": min(filters.get("hasta") or RANGO["max"], RANGO["max"]), "dias": 40}

    def agrupado(group, filters, limit=50):
        llamadas.append(("agrupado", group, dict(filters), limit))
        usados.append(dom.clave)
        t = tabla_falsa_dom(dom, group)
        return {**t, "rows": [list(r) for r in t["rows"][:limit]]}

    dom.resumen = resumen
    dom.agrupado = agrupado
    dom.sin_base = lambda filters: {"n": 3, "principal": 27_500}
    dom.catalogs = lambda: EXTRA_DOMINIO.get(dom.clave, {})


for _dom in dominios.DOMINIOS.values():
    _simular(_dom)

# ---------- espías sobre la IA ----------

planes: list = []
_interpretar = ia.interpretar
_escribir = ia._escribir


def interpretar_espia(*args, **kwargs):
    plan = _interpretar(*args, **kwargs)
    planes.append(plan)
    return plan


def escribir_falso(plan, pedido, datos):
    escritos.append(datos)
    return "Texto de prueba."


def escribir_espia(plan, pedido, datos):
    escritos.append(datos)
    return _escribir(plan, pedido, datos)


ia.interpretar = interpretar_espia

# ---------- fechas de los casos ----------


def fecha(token):
    """"@ayer", "@mes:12:ini"… → fecha ISO. Lo demás se devuelve igual."""
    if not isinstance(token, str) or not token.startswith("@"):
        return token
    hoy = date.today()
    lunes = hoy - timedelta(days=hoy.weekday())
    fijos = {"@hoy": hoy, "@ayer": hoy - timedelta(days=1), "@lunes": lunes,
             "@lunes_pasado": lunes - timedelta(days=7), "@domingo_pasado": lunes - timedelta(days=1),
             "@mes_ini": hoy.replace(day=1),
             "@mes_fin": (hoy.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)}
    if token in fijos:
        return fijos[token].isoformat()
    _, mes, extremo = token.split(":")
    mes = int(mes)
    y = chat._infer_year(mes, DATA_MAX)
    import calendar
    dia = 1 if extremo == "ini" else calendar.monthrange(y, mes)[1]
    return date(y, mes, dia).isoformat()


def filtros(f: dict, espera: dict | None = None) -> dict:
    """Los filtros esperados de un caso. Igual que el chat, lo que no trae fecha, semana ni temporada
    es de la temporada actual; `"historico": true` en el caso dice que se pidió todo el registro."""
    out = {k: fecha(v) for k, v in f.items()}
    espera = espera or {}
    if (not espera.get("historico") and espera.get("dominio") not in chat.SIN_TEMPORADA
            and not any(k in out for k in chat.PERIODO)):
        out["NombreTemporada"] = CATS["temporada_actual"]
    return out


# ---------- comparación con lo esperado ----------

def _orden_esperado(tabla: dict, columna: str, sentido: str) -> str:
    """Etiqueta que debe quedar primera al ordenar la tabla simulada por esa columna."""
    rows = tabla["rows"]
    if columna == "@etiqueta":
        ordenadas = sorted(rows, key=lambda r: chat.norm(str(r[0])), reverse=sentido == "desc")
    else:
        i = tabla["columns"].index(columna)
        ordenadas = sorted(rows, key=lambda r: r[i], reverse=sentido == "desc")
    return ordenadas[0][0]


def revisar(espera: dict, r: dict) -> list[str]:
    if "alguna" in espera:
        # Varias respuestas válidas: basta con que se cumpla una
        intentos = [revisar(e, r) for e in espera["alguna"]]
        return min(intentos, key=len) if all(intentos) else []
    fallas = []
    resumenes = [c[1] for c in r["llamadas"] if c[0] == "resumen"]
    agrupados = [c for c in r["llamadas"] if c[0] == "agrupado"]

    if r.get("dominio", "recepcion") != espera.get("dominio", "recepcion"):
        fallas.append(f"dominio {r.get('dominio')} (esperaba {espera.get('dominio', 'recepcion')})")
    if "usados" in espera and r.get("usados") != sorted(espera["usados"]):
        fallas.append(f"consultó {r.get('usados')} (esperaba {espera['usados']})")
    if "texto" in espera and espera["texto"] not in (r.get("texto") or ""):
        fallas.append(f"texto «{(r.get('texto') or '')[:80]}» (esperaba «{espera['texto']}»)")
    if "motor" in espera and r["motor"] != espera["motor"]:
        fallas.append(f"motor {r['motor']} (esperaba {espera['motor']})")
    if "intencion" in espera:
        validas = espera["intencion"] if isinstance(espera["intencion"], list) else [espera["intencion"]]
        if r["intencion"] not in validas:
            fallas.append(f"intención {r['intencion']} (esperaba {' o '.join(validas)})")
    if "resumen" in espera:
        f = filtros(espera["resumen"], espera)
        if f not in resumenes:
            fallas.append(f"filtros {resumenes[:1] or 'sin consulta'} (esperaba {f})")
    if "agrupado" in espera:
        e = espera["agrupado"]
        # Sin "filtros" en lo esperado, basta con que se haya desglosado por ese grupo
        f = filtros(e["filtros"], espera) if "filtros" in e else None
        ok = [c for c in agrupados if c[1] == e["grupo"] and (f is None or c[2] == f)]
        if not ok:
            visto = [(c[1], c[2]) for c in agrupados] or resumenes[:1] or "sin consulta"
            fallas.append(f"desglose {visto} (esperaba {e['grupo']} con {f})")
        elif "top" in e and r["tabla"] and len(r["tabla"]["rows"]) != e["top"]:
            fallas.append(f"{len(r['tabla']['rows'])} filas (esperaba top {e['top']})")
    if "comparar" in espera:
        e = espera["comparar"]
        a, b = filtros(e["a"], espera), filtros(e["b"], espera)
        if resumenes[:2] != [a, b]:
            fallas.append(f"lados {resumenes[:2]} (esperaba {[a, b]})")
        grupos = {c[1] for c in agrupados}
        if e.get("grupo") and grupos != {e["grupo"]}:
            fallas.append(f"desglose de la comparación {grupos or 'ninguno'} (esperaba {e['grupo']})")
    if "planilla" in espera and ("planilla", espera["planilla"]) not in r["llamadas"]:
        fallas.append(f"no buscó la planilla {espera['planilla']}")
    if espera.get("ultima_planilla") and ("ultima_planilla",) not in r["llamadas"]:
        fallas.append("no buscó la última planilla")
    if espera.get("contrapregunta") and not r["pendiente"]:
        fallas.append("no hizo una contrapregunta")
    if espera.get("contrapregunta") is False and r["pendiente"]:
        fallas.append("hizo una contrapregunta en vez de responder")
    if "titulo" in espera and espera["titulo"] not in (r["titulo"] or ""):
        fallas.append(f"título «{r['titulo']}» (esperaba «{espera['titulo']}»)")
    if "respuestas" in espera and r["respuestas"] != espera["respuestas"]:
        fallas.append(f"{r['respuestas']} respuestas (esperaba {espera['respuestas']})")
    if espera.get("sin_consulta") and r["llamadas"]:
        fallas.append(f"consultó la base: {r['llamadas'][:1]}")
    tabla = r["tabla"]
    if "columnas" in espera:
        if not tabla or tabla["columns"] != espera["columnas"]:
            fallas.append(f"columnas {tabla['columns'] if tabla else 'sin tabla'} (esperaba {espera['columnas']})")
    if "filas" in espera and (not tabla or len(tabla["rows"]) != espera["filas"]):
        fallas.append(f"{len(tabla['rows']) if tabla else 0} filas (esperaba {espera['filas']})")
    if "orden" in espera:
        grupo, columna, sentido = espera["orden"]
        falsa = (tabla_falsa_dom(dominios.DOMINIOS[espera["dominio"]], grupo) if espera.get("dominio")
                 else tabla_falsa(grupo))
        primera = _orden_esperado(falsa, columna, sentido)
        if not tabla or tabla["rows"][0][0] != primera:
            fallas.append(f"primera fila {tabla['rows'][0][0] if tabla else 'sin tabla'} (esperaba {primera})")
    if "datos_incluye_fila" in espera:
        grupo, posicion = espera["datos_incluye_fila"]
        etiqueta = tabla_falsa(grupo)["rows"][posicion - 1][0]
        if etiqueta not in json.dumps(r["escritos"], ensure_ascii=False):
            fallas.append(f"al modelo no le llegó la fila {posicion} ({etiqueta})")
    return fallas


def correr(caso: dict) -> dict:
    context: dict = {}
    out: dict = {}
    for turno in caso["turnos"]:
        llamadas.clear()
        usados.clear()
        escritos.clear()
        planes.clear()
        inicio = time.monotonic()
        out = chat.answer(turno, context, caso.get("origen", ""))
        ms = int((time.monotonic() - inicio) * 1000)
        context = out.get("context") or {}
    plan = planes[-1] if planes and planes[-1] else {}
    tabla = out.get("table")
    return {
        "motor": out.get("motor"),
        "intencion": plan.get("intencion"),
        "plan": {k: v for k, v in plan.items() if not k.startswith("_") and v not in ("", 0, None, [], "ninguno")},
        "llamadas": [tuple(c) for c in llamadas],
        "tabla": {"columns": tabla["columns"], "rows": tabla["rows"]} if tabla else None,
        "titulo": (out.get("answer") or {}).get("title"),
        "dominio": context.get("_dominio") or "recepcion",
        "usados": sorted(set(usados)),
        "stats": [x["label"] for x in (out.get("answer") or {}).get("stats", [])],
        "pendiente": bool(context.get("_pendiente")),
        "respuestas": 1 + len(out.get("antes") or []),
        "texto": (out.get("text") or "")[:300],
        "escritos": list(escritos),
        "ms": ms,
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--etapa", type=int, help="solo los casos de esa etapa")
    p.add_argument("--solo", help="ids de casos separados por coma")
    p.add_argument("--guardar", help="nombre con que se guardan los resultados")
    p.add_argument("--base", help="resultados anteriores con los que comparar")
    p.add_argument("--redaccion", action="store_true", help="usar la redacción real del modelo")
    p.add_argument("-v", action="store_true", help="mostrar el plan del modelo en cada caso")
    args = p.parse_args()

    ia._escribir = escribir_espia if args.redaccion else escribir_falso
    casos = json.loads((AQUI / "casos.json").read_text(encoding="utf-8"))
    if args.etapa is not None:
        casos = [c for c in casos if c["etapa"] == args.etapa]
    if args.solo:
        casos = [c for c in casos if c["id"] in args.solo.split(",")]
    base = {}
    if args.base:
        base = json.loads((AQUI / "resultados" / f"{args.base}.json").read_text(encoding="utf-8"))["casos"]

    if not ia._disponible():
        print(f"Ollama no responde en {os.environ['OLLAMA_URL']}. ¿Está abierto el túnel?")
        return 2

    resultados, tiempos = {}, []
    for caso in casos:
        r = correr(caso)
        if not ia._disponible():
            # Sin el modelo todo cae al motor por reglas y la medición no vale: mejor cortar que informar fallas falsas
            print()
            print(f"Se perdió la conexión con Ollama en el caso {caso['id']}. Medición interrumpida: no se guarda nada.")
            return 2
        r["fallas"] = revisar(caso["espera"], r)
        r["ok"] = not r["fallas"]
        resultados[caso["id"]] = {**r, "etapa": caso["etapa"], "turnos": caso["turnos"]}
        tiempos.append(r["ms"])
        antes = base.get(caso["id"], {}).get("ok")
        cambio = "" if antes is None or antes == r["ok"] else ("  ← MEJORA" if r["ok"] else "  ← REGRESIÓN")
        print(f"{'ok   ' if r['ok'] else 'FALLA'} {caso['id']:<5} {r['ms'] / 1000:5.1f}s  {' → '.join(caso['turnos'])}{cambio}")
        for f in r["fallas"]:
            print(f"        {f}")
        if args.v or r["fallas"]:
            print(f"        plan: {json.dumps(r['plan'], ensure_ascii=False)}")
        sys.stdout.flush()

    print()
    for etapa in sorted({r["etapa"] for r in resultados.values()}):
        rs = [r for r in resultados.values() if r["etapa"] == etapa]
        ok = sum(r["ok"] for r in rs)
        print(f"Etapa {etapa}: {ok}/{len(rs)} correctos ({100 * ok / len(rs):.0f}%)")
    if tiempos:
        orden = sorted(tiempos)
        print(f"Último turno de cada caso: mediana {orden[len(orden) // 2] / 1000:.1f}s, máximo {orden[-1] / 1000:.1f}s")
    if base:
        reg = [i for i, r in resultados.items() if base.get(i, {}).get("ok") and not r["ok"]]
        mej = [i for i, r in resultados.items() if base.get(i, {}).get("ok") is False and r["ok"]]
        print(f"Contra «{args.base}»: {len(reg)} regresiones {reg}, {len(mej)} mejoras {mej}")
    if args.guardar:
        destino = AQUI / "resultados" / f"{args.guardar}.json"
        destino.parent.mkdir(exist_ok=True)
        destino.write_text(json.dumps({"fecha": time.strftime("%Y-%m-%d %H:%M"), "modelo": ia.modelo(),
                                       "casos": resultados}, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"Guardado en {destino}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
