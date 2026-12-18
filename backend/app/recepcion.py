"""Consultas sobre [cloudf].[dbo].[View_Recepcion_fruta]."""

import re
import time
from datetime import date, datetime

from app import ia
from app.db import get_connection

VIEW = "dbo.View_Recepcion_fruta_GrupoTuniche"
FECHA = "LEFT(FechaRecepcion, 10)"
# El número de planilla se repite entre facilities y temporadas
PLANILLA_KEY = "CONCAT(CodFacilitie, '-', CodigoTemporada, '-', Planilla)"

# Columnas por las que se puede filtrar (lista blanca: se usan en el SQL)
FILTER_COLUMNS = ["Facilitie", "NombreGrupoProductor", "Productor", "NomPredio", "CSG", "Especie", "Variedad",
                  "NombreTemporada", "Transportista", "Lote", "Semana",
                  "Envase", "TipoFruta", "NomCuartel", "NomGrupoVariedad", "TipoRecepcion"]
# Campos que el modelo no conoce: se reconocen en el texto con reglas propias (ver chat.find_entities)
SPECIAL_COLUMNS = ("Envase", "TipoFruta", "NomCuartel", "NomGrupoVariedad", "TipoRecepcion")
# Las que tienen pocos valores y se reconocen por nombre (Lote y Semana se escriben directo)
CATALOG_COLUMNS = [c for c in FILTER_COLUMNS if c not in ("Lote", "Semana")]

MES = "LEFT(FechaRecepcion, 7)"
# Semana con su año, para que la 47 de una temporada no se mezcle con la 47 de otra
SEMANA = "CONCAT(LEFT(FechaRecepcion, 4), '-S', RIGHT('0' + CAST(CAST(Semana AS INT) AS VARCHAR(2)), 2))"

# Columnas por las que se puede agrupar → (expresión SQL, título)
GROUP_COLUMNS = {
    "Facilitie": ("Facilitie", "Planta"),
    "GrupoProductor": ("NombreGrupoProductor", "Grupo productor"),
    "Productor": ("Productor", "Productor"),
    "NomPredio": ("NomPredio", "Huerto"),
    "CSG": ("CSG", "CSG"),
    "Especie": ("Especie", "Especie"),
    "Variedad": ("Variedad", "Variedad"),
    "Transportista": ("Transportista", "Transportista"),
    "Lote": ("Lote", "Lote"),
    "Envase": ("Envase", "Envase"),
    "TipoFruta": ("TipoFruta", "Tipo de fruta"),
    "Cuartel": ("NomCuartel", "Cuartel"),
    "GrupoVariedad": ("NomGrupoVariedad", "Grupo de variedad"),
    "TipoRecepcion": ("TipoRecepcion", "Tipo de recepción"),
    "Fecha": (FECHA, "Fecha"),
    "Semana": (SEMANA, "Semana"),
    "Mes": (MES, "Mes"),
}
# Agrupaciones de tiempo: se ordenan por fecha, no por kilos
TIME_GROUPS = ("Fecha", "Semana", "Mes")
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre"]

# Cómo se nombra cada filtro dentro de una frase
FILTER_LABELS = {
    "Facilitie": "en la planta",
    "NombreGrupoProductor": "del grupo",
    "Productor": "del productor",
    "NomPredio": "del huerto",
    "CSG": "del CSG",
    "Especie": "de la especie",
    "Variedad": "de la variedad",
    "NombreTemporada": "en la temporada",
    "Transportista": "con el transportista",
    "Lote": "del lote",
    "Semana": "en la semana",
    "Envase": "en el envase",
    "TipoFruta": "de tipo",
    "NomCuartel": "del cuartel",
    "NomGrupoVariedad": "del grupo de variedad",
    "TipoRecepcion": "del tipo de recepción",
}


# ---------- utilidades ----------

def clean(value):
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    return value


def fmt_int(n) -> str:
    return f"{int(round(n or 0)):,}".replace(",", ".")


def fmt_date(iso: str | None) -> str:
    if not iso:
        return "—"
    y, m, d = iso[:10].split("-")
    return f"{d}-{m}-{y}"


# Regla del charter: nunca se muestra cliente, etiqueta, nave, nota de venta ni orden de embarque.
# Se aplica aquí, en la única puerta a la base: ni la consulta puede nombrar esas columnas ni el
# resultado puede traerlas (un SELECT * tampoco pasa).
PROHIBIDO_RE = re.compile(r"etiqueta|eti\b|plu\b|client|recibidor|consignatari|\bnave|notaventa|nota_venta|ordenembarque"
                          r"|orden_embarque|embarque|full_cargo", re.IGNORECASE)


class DatoRestringido(Exception):
    pass


MAX_CONSULTAS_ANOTADAS = 15


def anotar_consulta(sql: str, params, filas: int, ms: int, guardada: bool = False) -> None:
    """Deja en la traza de la pregunta en curso qué se le consultó a la base: con esto una respuesta se puede
    reproducir y revisar. Fuera de una pregunta (precarga de catálogos, portada) no anota nada.
    `guardada`: el resultado salió de la memoria del dominio, sin ir a la base."""
    if len(ia.traza().get("consultas", [])) >= MAX_CONSULTAS_ANOTADAS:
        return
    ia.anotar("consultas", {"sql": " ".join(sql.split())[:2000], "params": [str(p)[:80] for p in list(params)[:40]],
                            "filas": filas, "ms": ms, **({"guardada": True} if guardada else {})})


def run(sql: str, params=(), anotar: bool = True):
    """Ejecuta la consulta. `anotar=False` es para lo que no responde la pregunta sino que prepara el terreno
    (catálogos de nombres, rango de fechas): si se anotara, llenaría el cupo y dejaría fuera la consulta que importa."""
    if PROHIBIDO_RE.search(sql):
        raise DatoRestringido("La consulta nombra una columna que el charter prohíbe mostrar")
    inicio = time.monotonic()
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(sql, *params)
        columns = [col[0] for col in cur.description]
        vetadas = [c for c in columns if PROHIBIDO_RE.search(c)]
        if vetadas:
            raise DatoRestringido(f"El resultado trae columnas que el charter prohíbe mostrar: {vetadas}")
        rows = [[clean(v) for v in row] for row in cur.fetchall()]
    if anotar:
        anotar_consulta(sql, params, len(rows), int((time.monotonic() - inicio) * 1000))
    return columns, rows


def where(filters: dict) -> tuple[str, list]:
    clauses, params = [], []
    if filters.get("desde"):
        clauses.append(f"{FECHA} >= ?")
        params.append(filters["desde"])
    if filters.get("hasta"):
        clauses.append(f"{FECHA} <= ?")
        params.append(filters["hasta"])
    for col in FILTER_COLUMNS:
        # Un valor, o una lista ("cerezas y ciruelas")
        valores = _lista(filters.get(col))
        if len(valores) == 1:
            clauses.append(f"{col} = ?")
            params.append(valores[0])
        elif valores:
            clauses.append(f"{col} IN ({', '.join('?' * len(valores))})")
            params.extend(valores)
        # Exclusión ("todo menos cerezas"): viaja con la clave "!Columna"
        fuera = _lista(filters.get("!" + col))
        if fuera:
            clauses.append(f"({col} NOT IN ({', '.join('?' * len(fuera))}) OR {col} IS NULL)")
            params.extend(fuera)
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def _lista(valor) -> list:
    if valor is None or valor == "" or valor == []:
        return []
    return list(valor) if isinstance(valor, (list, tuple)) else [valor]


def describe_filters(filters: dict) -> str:
    parts = []
    desde, hasta = filters.get("desde"), filters.get("hasta")
    if desde and hasta:
        parts.append(f"el {fmt_date(desde)}" if desde == hasta else f"entre el {fmt_date(desde)} y el {fmt_date(hasta)}")
    elif desde:
        parts.append(f"desde el {fmt_date(desde)}")
    elif hasta:
        parts.append(f"hasta el {fmt_date(hasta)}")
    for col in FILTER_COLUMNS:
        if filters.get(col):
            parts.append(f"{FILTER_LABELS[col]} {' o '.join(map(str, _lista(filters[col])))}")
        if filters.get("!" + col):
            parts.append(f"sin contar {' ni '.join(map(str, _lista(filters['!' + col])))}")
    return " ".join(parts)


# ---------- catálogos (para reconocer nombres en el chat) ----------

_catalog_cache: dict = {"at": 0.0, "data": None}


def catalogs() -> dict:
    """Valores distintos de las columnas filtrables, cacheados 10 minutos."""
    if _catalog_cache["data"] and time.time() - _catalog_cache["at"] < 600:
        return _catalog_cache["data"]
    data = {}
    for col in CATALOG_COLUMNS:
        _, rows = run(f"SELECT DISTINCT {col} FROM {VIEW} WHERE {col} IS NOT NULL AND {col} <> ''", anotar=False)
        data[col] = [r[0] for r in rows]
    _, rows = run(f"SELECT TOP 1 NombreTemporada FROM {VIEW} ORDER BY FechaRecepcion DESC", anotar=False)
    data["temporada_actual"] = rows[0][0] if rows else None
    _catalog_cache.update(at=time.time(), data=data)
    return data


def rango() -> dict:
    _, rows = run(f"SELECT MIN({FECHA}), MAX({FECHA}) FROM {VIEW}", anotar=False)
    return {"min": rows[0][0], "max": rows[0][1]}


# ---------- consultas ----------

def listado(limit: int, offset: int) -> dict:
    _, total_rows = run(f"SELECT COUNT(*) FROM {VIEW}")
    columns, rows = run(
        f"""
        SELECT * FROM {VIEW}
        ORDER BY FechaRecepcion DESC, HoraRecepcion DESC, Planilla DESC, CorrelativoBin DESC
        OFFSET ? ROWS FETCH NEXT ? ROWS ONLY
        """,
        (offset, limit),
    )
    return {"columns": columns, "rows": rows, "total": total_rows[0][0]}


def agrupado_anidado(externo: str, interno: str, filters: dict, top: int) -> dict:
    """Los `top` de `interno` con más kilos dentro de cada `externo` ("los 10 mayores lotes de cada productor").
    Los grupos externos van del que más kilos tiene al que menos."""
    (eo, to), (ei, ti) = GROUP_COLUMNS[externo], GROUP_COLUMNS[interno]
    w, params = where(filters)
    _, rows = run(
        f"""
        WITH g AS (
            SELECT {eo} AS o, {ei} AS i, COUNT(DISTINCT {PLANILLA_KEY}) AS pl, COUNT(*) AS b,
                   SUM(CantidadEnvasesContenidosBin) AS e, SUM(KilosBin) AS k
            FROM {VIEW}{w}
            GROUP BY {eo}, {ei}
        ), r AS (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY o ORDER BY k DESC) AS n, SUM(k) OVER (PARTITION BY o) AS tot
            FROM g
        )
        SELECT o, i, pl, b, e, k, CAST(100.0 * k / NULLIF(tot, 0) AS DECIMAL(5, 1))
        FROM r WHERE n <= ? ORDER BY tot DESC, o, n
        """,
        [*params, int(top)],
    )
    return {"columns": [to, ti, "Planillas", "Bins", "Envases", "Kilos", "% del grupo"], "rows": rows,
            "total": len(rows), "measures": ["Planillas", "Bins", "Envases", "Kilos", "% del grupo"], "anidada": True}


# Datos puntuales que se pueden pedir de un lote o planilla ("¿cuál es la guía SII del lote 3947?")
DATO_COLUMNS = ("GuiaSII", "Patente", "HoraRecepcion", "FechaRecepcion", "Planilla", "CSG", "Productor", "NomPredio",
                "NomCuartel", "Variedad", "Especie", "Transportista", "Facilitie")


def datos_puntuales(col: str, filters: dict, planilla: int | None = None, limite: int = 12) -> tuple[int, list]:
    """Los valores distintos de `col` con esos filtros, cada uno con su planilla, planta, fecha y lote, y
    cuántos hay en total. Solo columnas de DATO_COLUMNS (el nombre va al SQL)."""
    if col not in DATO_COLUMNS:
        raise ValueError(f"columna no permitida: {col}")
    w, params = where(filters)
    if planilla is not None:
        w = (w + " AND " if w else " WHERE ") + "Planilla = ?"
        params = [*params, planilla]
    valor = FECHA if col == "FechaRecepcion" else col
    _, rows = run(
        f"""
        SELECT {valor}, Planilla, Facilitie, {FECHA}, MIN(HoraRecepcion), MIN(Lote), COUNT(*) OVER ()
        FROM {VIEW}{w}
        GROUP BY {valor}, Planilla, Facilitie, {FECHA}
        ORDER BY {FECHA} DESC, Planilla DESC
        OFFSET 0 ROWS FETCH NEXT {int(limite)} ROWS ONLY
        """,
        params,
    )
    return (rows[0][6] if rows else 0), [r[:6] for r in rows]


def resumen(filters: dict) -> dict:
    w, params = where(filters)
    _, rows = run(
        f"""
        SELECT COUNT(DISTINCT {PLANILLA_KEY}), COUNT(*), SUM(CantidadEnvasesContenidosBin),
               SUM(KilosBin), MIN({FECHA}), MAX({FECHA}), COUNT(DISTINCT {FECHA})
        FROM {VIEW}{w}
        """,
        params,
    )
    planillas, bins, envases, kilos, desde, hasta, dias = rows[0]
    return {"planillas": planillas, "bins": bins, "envases": envases or 0, "kilos": kilos or 0,
            "desde": desde, "hasta": hasta, "dias": dias}


def meses() -> list[str]:
    """Meses con recepción, del más reciente al más antiguo (ej. 'noviembre 2025')."""
    _, rows = run(f"SELECT DISTINCT LEFT(FechaRecepcion, 7) FROM {VIEW} WHERE FechaRecepcion IS NOT NULL", anotar=False)
    nombres = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
               "septiembre", "octubre", "noviembre", "diciembre"]
    out = []
    for (ym,) in sorted(rows, reverse=True):
        y, m = ym.split("-")
        out.append(f"{nombres[int(m) - 1]} {y}")
    return out


def agrupado(group: str, filters: dict, limit: int = 50) -> dict:
    expr, title = GROUP_COLUMNS[group]
    w, params = where(filters)
    order = f"{expr}" if group in TIME_GROUPS else "SUM(KilosBin) DESC"
    columns, rows = run(
        f"""
        SELECT {expr} AS [{title}],
               COUNT(DISTINCT {PLANILLA_KEY}) AS Planillas,
               COUNT(*) AS Bins,
               SUM(CantidadEnvasesContenidosBin) AS Envases,
               SUM(KilosBin) AS Kilos,
               CAST(100.0 * SUM(KilosBin) / NULLIF(SUM(SUM(KilosBin)) OVER (), 0) AS DECIMAL(5, 1)) AS [% Kilos]
        FROM {VIEW}{w}
        GROUP BY {expr}
        ORDER BY {order}
        """,
        params,
    )
    if group == "Fecha":
        rows = [[fmt_date(r[0]), *r[1:]] for r in rows]
    elif group == "Mes":
        rows = [[f"{MESES[int(r[0][5:7]) - 1].capitalize()} {r[0][:4]}" if r[0] else "—", *r[1:]] for r in rows]
    elif group == "Semana":
        rows = [[f"Semana {int(r[0][6:])} ({r[0][:4]})" if r[0] and r[0][6:].isdigit() else "—", *r[1:]] for r in rows]
    for r in rows:
        r[-1] = float(r[-1]) if r[-1] is not None else None
    total = len(rows)
    return {"columns": columns, "rows": rows[:limit], "total": total,
            "measures": ["Planillas", "Bins", "Envases", "Kilos", "% Kilos"]}


def ultima_planilla_key():
    _, rows = run(
        f"""
        SELECT TOP 1 CodFacilitie, CodigoTemporada, Planilla FROM {VIEW}
        ORDER BY FechaRecepcion DESC, HoraRecepcion DESC, Modificacion DESC, Planilla DESC
        """
    )
    return tuple(rows[0]) if rows else None


def buscar_planilla(numero: int, filters: dict) -> list:
    w, params = where({k: v for k, v in filters.items() if k in ("Facilitie", "NombreTemporada")})
    w = (w + " AND " if w else " WHERE ") + "Planilla = ?"
    _, rows = run(
        f"""
        SELECT CodFacilitie, CodigoTemporada, Planilla, Facilitie, NombreTemporada, MAX(FechaRecepcion)
        FROM {VIEW}{w}
        GROUP BY CodFacilitie, CodigoTemporada, Planilla, Facilitie, NombreTemporada
        ORDER BY MAX(FechaRecepcion) DESC
        """,
        [*params, numero],
    )
    return rows


def planilla_detalle(cod_facilitie, temporada, planilla) -> dict:
    columns, rows = run(
        f"""
        SELECT CorrelativoBin AS Bin, Lote, Productor, NomPredio AS Predio, NomCuartel AS Cuartel,
               Especie, Variedad, Envase, CantidadEnvasesContenidosBin AS Envases, KilosBin AS Kilos,
               TipoFruta AS [Tipo fruta], FechaCosecha AS [Fecha cosecha],
               Facilitie, NombreTemporada, FechaRecepcion, HoraRecepcion, GuiaSII, Transportista, Patente
        FROM {VIEW}
        WHERE CodFacilitie = ? AND CodigoTemporada = ? AND Planilla = ?
        ORDER BY CorrelativoBin
        """,
        (cod_facilitie, temporada, planilla),
    )
    visible = 12  # el resto son datos de cabecera, iguales en todas las filas
    head = dict(zip(columns[visible:], rows[0][visible:])) if rows else {}

    # Columnas con el mismo valor en todos los bins: van a la ficha, no a la tabla
    always = {"Bin", "Envases", "Kilos"}
    keep, constant = [], {}
    for j, col in enumerate(columns[:visible]):
        values = {r[j] for r in rows}
        if col in always or len(values) > 1:
            keep.append(j)
        elif rows and rows[0][j] not in (None, ""):
            constant[col] = rows[0][j]

    return {
        "head": head,
        "constant": constant,
        "planilla": clean(planilla),
        "bins": len(rows),
        "envases": sum(r[8] or 0 for r in rows),
        "kilos": sum(r[9] or 0 for r in rows),
        "productores": sorted({r[2] for r in rows if r[2]}),
        "variedades": sorted({f"{r[5]} {r[6]}" for r in rows if r[6]}),
        "table": {"columns": [columns[j] for j in keep], "rows": [[r[j] for j in keep] for r in rows],
                  "total": len(rows), "measures": ["Envases", "Kilos"]},
    }
