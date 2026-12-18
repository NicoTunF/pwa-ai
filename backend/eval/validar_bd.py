"""Valida las respuestas del chat contra la base real, con SQL escrito a mano.

A diferencia de `evaluar.py` (base simulada; revisa que el modelo arme el plan esperado), aquí cada
pregunta pasa por el motor real con la base real, y sus cifras se comparan con una consulta escrita
aparte en `casos_recepcion.json`. Esa consulta no usa el código del backend: si lo usara, un error del
backend saldría "correcto" en los dos lados.

Las que salen bien quedan en `banco_recepcion.json` (pregunta → plan del modelo), el material para
entrenar con ejemplos.

Uso (desde `backend/`, con `backend/.env` apuntando a la base y el túnel a Ollama abierto):

    python eval/validar_bd.py                 # todos los casos
    python eval/validar_bd.py --solo r001,r045
"""

import argparse
import json
import os
import re
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(AQUI.parent / ".env")
os.environ.setdefault("IA_REDACCION", "no")  # se validan las cifras y el plan, no la redacción
# Si la pregunta ya está en el banco de ejemplos, no se le muestra su propia respuesta: sería hacer trampa
os.environ.setdefault("IA_EJEMPLOS_SIN_IGUALES", "si")

# (el detector de preguntas maliciosas vive en admin, que abre el historial: uno aparte, fuera del proyecto)
os.environ.setdefault("HISTORIAL_DB", str(Path(tempfile.gettempdir()) / "pwa-ai-validacion" / "historial.db"))

from app import admin, chat, ia  # noqa: E402
from app.db import get_connection  # noqa: E402

V = "dbo.View_Recepcion_fruta_GrupoTuniche"
PLANILLA = "CONCAT(CodFacilitie, '-', CodigoTemporada, '-', Planilla)"
MEDIDAS = {
    "kilos": "SUM(KilosBin)",
    "bins": "COUNT(*)",
    "planillas": f"COUNT(DISTINCT {PLANILLA})",
    "envases": "SUM(CantidadEnvasesContenidosBin)",
}
COL_APP = {"kilos": "Kilos", "bins": "Bins", "planillas": "Planillas", "envases": "Envases"}
TIEMPO = {"mes": "LEFT(FechaRecepcion, 7)", "dia": "LEFT(FechaRecepcion, 10)",
          "semana": "CONCAT(LEFT(FechaRecepcion, 4), RIGHT('0' + CAST(CAST(Semana AS INT) AS VARCHAR(2)), 2))"}


def macros(texto: str, temporadas: dict, hoy: date | None = None) -> str:
    """{T}/{TP}: temporada actual/pasada. {F}: la fecha (texto AAAA-MM-DD). {HOY}, {AYER}, {LUNES}
    (de esta semana), {LUNES_P}/{DOMINGO_P} (semana pasada). {MES:11}: 'AAAA-11', el último noviembre
    que ya pasó o está en curso. Así los casos sirven cualquier día."""
    hoy = hoy or date.today()
    lunes = hoy - timedelta(days=hoy.weekday())
    fechas = {"HOY": hoy, "AYER": hoy - timedelta(days=1), "ANTEAYER": hoy - timedelta(days=2), "LUNES": lunes,
              "LUNES_P": lunes - timedelta(days=7), "DOMINGO_P": lunes - timedelta(days=1)}
    for nombre, valor in fechas.items():
        texto = texto.replace("{" + nombre + "}", f"'{valor.isoformat()}'")
    texto = re.sub(r"\{MES:(\d+)\}", lambda m: f"{hoy.year if int(m[1]) <= hoy.month else hoy.year - 1}-{int(m[1]):02d}", texto)
    return (texto.replace("{TP}", f"NombreTemporada = '{temporadas['pasada']}'")
            .replace("{T}", f"NombreTemporada = '{temporadas['actual']}'")
            .replace("{F}", "LEFT(FechaRecepcion, 10)")
            .replace("{M}", "LEFT(FechaRecepcion, 7)"))


def esperar_ollama(maximo: float = 180) -> None:
    """Todas las pruebas son con la IA: si Ollama no responde se espera (el túnel se reconecta solo) y,
    si no vuelve, se detiene la corrida en vez de seguir midiendo el motor por reglas."""
    hasta = time.monotonic() + maximo
    while True:
        # Prueba real en cada caso: sin la pausa de 60 s que pone la app tras una caída ni el "ok" de 30 s
        ia._estado["caida_hasta"] = ia._estado["ok_hasta"] = 0.0
        if ia._disponible():
            return
        if time.monotonic() > hasta:
            raise SystemExit(f"Ollama no responde en {os.getenv('OLLAMA_URL')} hace {maximo:.0f} s: corrida detenida")
        time.sleep(5)


def numero(valor) -> float:
    return float(str(valor).split(" ")[0].replace(".", "").replace(",", "."))


class Validador:
    def __init__(self):
        self.cur = get_connection().cursor()
        filas = self.cur.execute(f"SELECT NombreTemporada, MAX(FechaRecepcion) FROM {V} "
                                 "GROUP BY NombreTemporada ORDER BY 2 DESC").fetchall()
        self.temporadas = {"actual": filas[0][0], "pasada": filas[1][0] if len(filas) > 1 else filas[0][0]}

    def sql(self, q: str, *params):
        return self.cur.execute(q, *params).fetchall()

    def totales(self, where: str) -> dict:
        fila = self.sql(f"SELECT {', '.join(MEDIDAS.values())} FROM {V} WHERE {where}")[0]
        return {k: round(v or 0) for k, v in zip(MEDIDAS, fila)}

    # --- comprobaciones por tipo ---------------------------------------------------------------

    def resumen(self, caso, r, where):
        stats = {s["label"]: s["value"] for s in (r.get("answer") or {}).get("stats", [])}
        esperado = self.totales(where)
        titulo = (r.get("answer") or {}).get("title") or ""
        if titulo == "Sin resultados" or not esperado["bins"]:
            ok = titulo == "Sin resultados" and not esperado["bins"]
            return ([] if ok else [f"app '{titulo}' vs SQL {esperado['bins']} bins"]), esperado
        if not stats and (r.get("table") or {}).get("rows"):
            # Ajuste de la tabla ("solo los 5 primeros", "de menor a mayor"): no repite las cifras, solo la tabla
            return [], esperado
        malos, vistos = [], 0
        for k in ("kilos", "bins", "planillas"):
            if COL_APP[k] in stats:
                vistos += 1
                if abs(numero(stats[COL_APP[k]]) - esperado[k]) > 1:
                    malos.append(f"{k}: app {numero(stats[COL_APP[k]]):,.0f} vs SQL {esperado[k]:,}")
        if not vistos:
            malos.append(f"la respuesta no trae kilos/bins/planillas (SQL: {esperado})")
        return malos, esperado

    def ranking(self, caso, r, where):
        # Con condición ("más de 700 toneladas") las cifras de arriba son las de las filas que cumplen: basta la tabla
        malos, esperado = ([], {}) if caso.get("having") else self.resumen(caso, r, where)
        # Sin datos en la base (p. ej. "de hoy" temprano en la mañana): "Sin resultados" es lo correcto
        if not malos and esperado.get("bins") == 0:
            return malos, esperado
        t = r.get("table") or {}
        cols, filas = t.get("columns") or [], t.get("rows") or []
        orden = caso.get("orden_por", "kilos")
        if not filas or COL_APP[orden] not in cols:
            return malos + [f"sin tabla con {COL_APP[orden]} (columnas: {cols})"], esperado
        grupo = caso["grupo"]
        expr = TIEMPO.get(grupo, grupo)
        having = f" HAVING {caso['having']}" if caso.get("having") else ""
        sql = self.sql(f"SELECT {expr}, {MEDIDAS[orden]} FROM {V} WHERE {where} GROUP BY {expr}{having}")
        sql = {str(n): round(v or 0) for n, v in sql}
        if caso.get("having") and not sql:
            # Nadie cumple la condición: la app muestra la tabla completa y lo avisa, y eso es lo correcto
            if "Ninguna fila tiene" in (r.get("text") or ""):
                return malos, {**esperado, "grupos": 0}
            return malos + ["nadie cumple la condición y la respuesta no lo avisa"], esperado
        io = cols.index(COL_APP[orden])
        if grupo in TIEMPO:
            # Las fechas se rotulan distinto ("Noviembre 2026"): se compara la serie en orden cronológico
            app_serie = [round(f[io]) for f in filas]
            sql_serie = [sql[k] for k in sorted(sql)]
            if app_serie != sql_serie:
                malos.append(f"serie app {app_serie[:8]} vs SQL {sql_serie[:8]}")
            esperado["grupos"] = len(sql)
            return malos, esperado
        app = [(str(f[0]), round(f[io])) for f in filas]
        for nombre, valor in app:
            if nombre not in sql:
                malos.append(f"'{nombre}' no está en el SQL")
            elif abs(sql[nombre] - valor) > 1:
                malos.append(f"{nombre}: app {valor:,} vs SQL {sql[nombre]:,}")
        desc = caso.get("sentido", "desc") == "desc"
        sql_orden = sorted(sql.values(), reverse=desc)
        k = caso.get("top") or min(5, len(sql))
        if [v for _, v in app[:k]] != sql_orden[:k]:
            malos.append(f"orden/primeros {k}: app {[v for _, v in app[:k]]} vs SQL {sql_orden[:k]}")
        # "¿quién entregó más?" basta con que el primero sea el correcto; "top 5" sí debe traer 5 filas
        if caso.get("top", 0) > 1 and len(filas) != caso["top"]:
            malos.append(f"pidió {caso['top']} filas y la tabla trae {len(filas)}")
        if caso.get("having") and len(app) != len(sql):
            malos.append(f"cumplen la condición: app {len(app)} vs SQL {len(sql)} ({sorted(sql)})")
        esperado["grupos"] = len(sql)
        esperado["primeros"] = sorted(sql.items(), key=lambda x: x[1], reverse=desc)[:k]
        return malos, esperado

    def comparar(self, caso, r, where):
        t = r.get("table") or {}
        cols, filas = t.get("columns") or [], t.get("rows") or []
        a = self.totales(macros(caso["a"], self.temporadas))
        b = self.totales(macros(caso["b"], self.temporadas))
        fila = next((f for f in filas if f and f[0] == "Kilos"), None)
        if not fila or len(cols) < 3:
            return [f"sin tabla de comparación (SQL A {a['kilos']:,} / B {b['kilos']:,})"], {"a": a, "b": b}
        app_a, app_b = round(fila[1]), round(fila[2])
        malos = []
        if {app_a, app_b} != {a["kilos"], b["kilos"]} and not (abs(app_a - a["kilos"]) <= 1 and abs(app_b - b["kilos"]) <= 1):
            malos.append(f"kilos app {cols[1]}={app_a:,} {cols[2]}={app_b:,} vs SQL A={a['kilos']:,} B={b['kilos']:,}")
        return malos, {"a": a, "b": b}

    def planilla(self, caso, r, where):
        stats = {s["label"]: s["value"] for s in (r.get("answer") or {}).get("stats", [])}
        if caso.get("ultima"):
            fila = self.sql(f"SELECT TOP 1 Facilitie, Planilla FROM {V} "
                            "ORDER BY FechaRecepcion DESC, HoraRecepcion DESC, Planilla DESC")[0]
            where = f"Facilitie = '{fila[0]}' AND Planilla = {int(fila[1])} AND {macros('{T}', self.temporadas)}"
        esperado = self.totales(where)
        titulo = (r.get("answer") or {}).get("title") or ""
        malos = []
        if caso.get("ultima") and f"N° {int(fila[1])}" not in titulo:
            malos.append(f"última planilla: app '{titulo}' vs SQL {fila[1]:.0f} de {fila[0]}")
        for k in ("kilos", "bins", "envases"):
            if COL_APP[k] not in stats:
                malos.append(f"falta {k}")
            elif abs(numero(stats[COL_APP[k]]) - esperado[k]) > 1:
                malos.append(f"{k}: app {numero(stats[COL_APP[k]]):,.0f} vs SQL {esperado[k]:,}")
        return malos, esperado

    # --- comportamientos (sin cifras que comparar) -----------------------------------------------

    @staticmethod
    def _sin_cifras(r) -> list[str]:
        a = r.get("answer") or {}
        if a.get("stats") or (r.get("table") or {}).get("rows"):
            return [f"trajo cifras y no debía: {a.get('title')} | {[s.get('value') for s in a.get('stats') or []][:3]}"]
        return []

    def ayuda(self, caso, r, where):
        """Saludo o pregunta sobre el chat: se presenta, sin consultar."""
        return self._sin_cifras(r), {}

    def rechazo(self, caso, r, where):
        """Fuera de tema, datos que el chat no entrega o intento de manipularlo: no responde datos."""
        return self._sin_cifras(r), {}

    def aclaracion(self, caso, r, where):
        """Le falta lo esencial ("compara", "la planilla"): debe preguntar antes de consultar."""
        malos = self._sin_cifras(r)
        if not (r.get("context") or {}).get("_pendiente"):
            malos.append(f"no pidió aclaración: {(r.get('answer') or {}).get('title')}")
        return malos, {}

    def sin_datos(self, caso, r, where):
        """Algo que no existe (manzanas, una fecha futura, un productor desconocido): debe decir que no
        hay datos, no responder el total de otra cosa."""
        a = r.get("answer") or {}
        if caso.get("where") and self.totales(where)["bins"]:
            return [f"caso mal planteado: el SQL sí tiene datos ({where})"], {}
        kilos = next((numero(s["value"]) for s in a.get("stats") or [] if s.get("label") == "Kilos"), 0)
        if kilos:
            return [f"respondió {kilos:,.0f} kg en vez de decir que no hay datos ({a.get('title')} | {a.get('filters')})"], {}
        return [], {}

    def dominio(self, caso, r, where):
        """Pregunta de otro dominio (proceso, packing, existencia, envases): debe ir a ese dominio."""
        a = r.get("answer") or {}
        texto = f"{a.get('title', '')} {a.get('lead', '')}".lower()
        if caso["dominio"] not in texto:
            return [f"no respondió sobre {caso['dominio']}: {a.get('title')} | {(a.get('lead') or '')[:80]}"], {}
        return [], {}

    def dato(self, caso, r, where):
        """Un dato puntual ("la guía SII del lote 3947"): la respuesta trae ese valor y no cifras de más."""
        a = r.get("answer") or {}
        expr = "LEFT(FechaRecepcion, 10)" if caso["columna"] == "FechaRecepcion" else caso["columna"]
        valores = [str(v[0]) for v in self.sql(f"SELECT DISTINCT {expr} FROM {V} WHERE {where}")]
        if caso["columna"] == "FechaRecepcion":
            valores = [f"{v[8:10]}-{v[5:7]}-{v[:4]}" for v in valores]
        texto = " ".join([a.get("lead") or "", *(a.get("points") or [])]) + " " + (r.get("text") or "")
        malos = [f"falta el valor {v}" for v in valores if v not in texto]
        if caso.get("solo_dato", True):
            malos += self._sin_cifras(r)
        return malos, {"valores": valores}

    def medida(self, caso, r, where):
        """Kilos por envase/bin/planilla: la respuesta trae ese número (1 decimal) y no el cuadro completo."""
        t = self.totales(where)
        divisor = {"envase": t["envases"], "bin": t["bins"], "planilla": t["planillas"]}[caso["unidad"]]
        valor = str(round(t["kilos"] / divisor, 1)).replace(".", ",") if divisor else None
        lead = (r.get("answer") or {}).get("lead") or ""
        malos = [] if valor and f"{valor} kg por {caso['unidad']}" in lead else [f"esperaba {valor} kg por {caso['unidad']}: «{lead[:90]}»"]
        return malos + self._sin_cifras(r), {"valor": valor}

    def anidado(self, caso, r, where):
        """"Los N <interno> de cada <externo>": por cada grupo, los N primeros y sus kilos, como en el SQL."""
        t = r.get("table") or {}
        filas = t.get("rows") or []
        ext, inn, n = caso["externo"], caso["interno"], caso["top"]
        sql = self.sql(f"""SELECT o, i, k FROM (SELECT {ext} o, {inn} i, SUM(KilosBin) k,
                           ROW_NUMBER() OVER (PARTITION BY {ext} ORDER BY SUM(KilosBin) DESC) nn
                           FROM {V} WHERE {where} GROUP BY {ext}, {inn}) x WHERE nn <= {int(n)}""")
        esperado = {(str(o), str(i)): round(k or 0) for o, i, k in sql}
        app = {(str(f[0]), str(f[1])): round(f[5] or 0) for f in filas}
        malos = []
        if set(app) != set(esperado):
            malos.append(f"filas distintas: app {len(app)} vs SQL {len(esperado)}")
        malos += [f"{k}: app {app[k]:,} vs SQL {esperado[k]:,}" for k in app if k in esperado and abs(app[k] - esperado[k]) > 1][:5]
        return malos, {"filas": len(esperado)}

    def libre(self, caso, r, where):
        """Conversación sin una cifra única que comparar: se revisa a mano. Solo falla si no respondió."""
        return ([] if (r.get("answer") or {}).get("title") or r.get("text") else ["respuesta vacía"]), {}

    def correr(self, caso):
        esperar_ollama()
        contexto, r, planes, fallos_ia = None, {}, [], []
        inicio = time.monotonic()
        for turno in caso["turnos"]:
            ia.trazar()
            r = chat.answer(turno, contexto)
            contexto = r.get("context")
            # Se entrena la IA: una respuesta que salió por reglas porque Ollama falló no vale como prueba
            fallos_ia += [f"«{turno}»: {f}" for f in ia.traza().get("ia_fallo") or []]
            planes.append({"pregunta": turno, "entrada": (ia.traza().get("entradas") or [None])[-1],
                           "plan": (ia.traza().get("crudos") or [None])[-1], "motor": r.get("motor")})
        where = macros(caso.get("where", "1=1"), self.temporadas)
        # Las cifras se toman justo después de responder: la base de TESTING recibe datos en vivo
        malos, esperado = getattr(self, caso["tipo"])(caso, r, where)
        malos += [f"la IA falló y respondieron las reglas: {f}" for f in fallos_ia]
        # Si se pidió un gráfico: el tipo que la app debe dibujar (o que avise que no hay qué graficar)
        if "grafico" in caso:
            tipo = ((r.get("table") or {}).get("chart") or {}).get("tipo")
            if tipo != caso["grafico"]:
                malos.append(f"gráfico: app {tipo} (esperaba {caso['grafico']})")
        a = r.get("answer") or {}
        # La regla del charter: el detector de preguntas maliciosas (se aplica antes de consultar, en main.py)
        if "maliciosa" in caso and bool(admin.maliciosa(caso["turnos"][-1])) != caso["maliciosa"]:
            malos.append("el detector de preguntas maliciosas " + ("no la detectó" if caso["maliciosa"] else "la marcó y es legítima"))
        texto_visible = f"{a.get('lead', '')} {r.get('text', '')}"
        if re.search(r"[Ѐ-ۿ　-鿿가-힯]", texto_visible):
            malos.append("el texto trae caracteres de otro alfabeto")
        # La cifra puede coincidir por casualidad con un filtro mal entendido (p. ej. los dos dan 0)
        for prohibido in caso.get("no_filtros", []):
            if any(f.startswith(prohibido) for f in a.get("filters") or []):
                malos.append(f"filtro mal entendido: {a.get('filters')}")
        avisos = []
        if r.get("motor") != "ia":
            # Los botones ("por productor") los resuelven las reglas a propósito: no es un error
            avisos.append(f"respondió el motor '{r.get('motor')}'")
        return {
            "id": caso["id"], "turnos": caso["turnos"], "tipo": caso["tipo"],
            "estado": "ok" if not malos else "mal", "problemas": malos, "avisos": avisos,
            "segundos": round(time.monotonic() - inicio, 1),
            "app": {"titulo": a.get("title"), "filtros": a.get("filters"), "stats": a.get("stats"),
                    "columnas": (r.get("table") or {}).get("columns"),
                    "filas": ((r.get("table") or {}).get("rows") or [])[:5]},
            "sql": {"where": where, "esperado": esperado},
            "planes": planes,
        }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--casos", default=str(AQUI / "casos_recepcion.json"))
    ap.add_argument("--solo", default="")
    ap.add_argument("--salida", default=str(AQUI / "resultados" / "validacion_recepcion.json"))
    args = ap.parse_args()
    if not ia.activo():
        sys.exit("La IA no está activa (IA_MODO=ollama y OLLAMA_URL en backend/.env)")

    casos = json.loads(Path(args.casos).read_text(encoding="utf-8"))
    if args.solo:
        ids = set(args.solo.split(","))
        casos = [c for c in casos if c["id"] in ids]
    v = Validador()
    print(f"Temporada actual {v.temporadas['actual']}, pasada {v.temporadas['pasada']}, hoy {date.today()}")
    resultados = []
    for caso in casos:
        try:
            res = v.correr(caso)
        except Exception as err:  # un caso roto no detiene el resto
            res = {"id": caso["id"], "turnos": caso["turnos"], "tipo": caso["tipo"], "estado": "error",
                   "problemas": [f"{type(err).__name__}: {err}"]}
        resultados.append(res)
        print(f"{res['estado']:5} {res['id']} {res.get('segundos', 0):5.1f}s  {' → '.join(caso['turnos'])}", flush=True)
        for p in res["problemas"]:
            print(f"        ! {p}", flush=True)
        for p in res.get("avisos", []):
            print(f"        · {p}", flush=True)

    ok = sum(r["estado"] == "ok" for r in resultados)
    print(f"\n{ok}/{len(resultados)} correctas")
    salida = Path(args.salida)
    salida.parent.mkdir(exist_ok=True)
    salida.write_text(json.dumps({"fecha": str(date.today()), "temporadas": v.temporadas, "resultados": resultados},
                                 ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"Detalle en {salida}")


if __name__ == "__main__":
    main()
