"""Motor de conversación por reglas sobre la recepción de fruta.

Interpreta la pregunta (fechas, nombres conocidos, palabras clave), decide qué
consulta hacer y redacta una respuesta corta con los datos. Los filtros de la
respuesta se devuelven como `context` para que la siguiente pregunta del mismo
chat los herede ("¿y por variedad?").
"""

import calendar
import difflib
import logging
import re
import unicodedata
from datetime import date, timedelta

from app import ia
from app import recepcion as rf
from app.recepcion import fmt_date, fmt_int

log = logging.getLogger("chat")

MONTHS = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7,
    "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
}

# Palabras que no sirven para reconocer un nombre por sí solas
STOP_TOKENS = {
    "agricola", "spa", "ltda", "limitada", "sociedad", "comercial", "fruits", "frutas", "fruticola",
    "central", "packing", "mercado", "interno", "exportadora", "inversiones", "de", "del", "la", "los",
}

# Palabra clave → agrupación. Las formas fuertes (plural o "por X") pesan más.
GROUP_KEYWORDS = [
    (r"\bgrupos? (?:de )?productor(?:es)?\b|\bpor grupos?\b", "GrupoProductor", True),
    (r"\bhuertos\b|\bpor huerto\b", "NomPredio", True),
    (r"\bpor csg\b|\bcsgs\b", "CSG", True),
    (r"\blotes\b|\bpor lote\b", "Lote", True),
    (r"\bpor semana\b|\bsemanal(?:es|mente)?\b|\bcada semana\b|\bsemana a semana\b", "Semana", True),
    (r"\bpor mes\b|\bmensual(?:es|mente)?\b|\bcada mes\b|\bmes a mes\b", "Mes", True),
    (r"\bfacilit(?:ies|ys|is)\b|\bplantas\b|\bcentrales\b|\bpackings\b", "Facilitie", True),
    (r"\bpor (?:facilit\w*|planta|central)\b", "Facilitie", True),
    (r"\bproductores\b|\bpor productor\b", "Productor", True),
    (r"\bespecies\b|\bpor especie\b", "Especie", True),
    (r"\bvariedades\b|\bpor variedad\b", "Variedad", True),
    (r"\btransportistas\b|\bpor transportista\b", "Transportista", True),
    (r"\bpredios\b|\bpor predio\b", "NomPredio", True),
    (r"\bpor dia\b|\bpor fecha\b|\bdiari[oa]s?\b|\bcada dia\b|\bdia a dia\b", "Fecha", True),
    (r"\bfacilit\w*\b|\bplanta\b", "Facilitie", False),
    (r"\bproductor\b", "Productor", False),
    (r"\bespecie\b", "Especie", False),
    (r"\bvariedad\b", "Variedad", False),
    (r"\btransportista\b", "Transportista", False),
]

GROUP_NAMES = {
    "Facilitie": ("facility", "facilities"),
    "Productor": ("productor", "productores"),
    "Especie": ("especie", "especies"),
    "Variedad": ("variedad", "variedades"),
    "Transportista": ("transportista", "transportistas"),
    "NomPredio": ("huerto", "huertos"),
    "Fecha": ("día", "días"),
    "GrupoProductor": ("grupo productor", "grupos productores"),
    "CSG": ("CSG", "CSG"),
    "Lote": ("lote", "lotes"),
    "Semana": ("semana", "semanas"),
    "Mes": ("mes", "meses"),
}

EXAMPLES = [
    "Dame la última planilla guardada",
    "Facilities entre 01-11-2025 y 30-11-2025",
    "¿Cuántos kilos de cerezas se recibieron en diciembre?",
    "Productores con más kilos esta temporada",
    "Kilos por variedad de ciruelas",
    "Planilla 2726",
]


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", text).strip()


# ---------- extracción de fechas ----------

def _year(y: str) -> int:
    n = int(y)
    return n + 2000 if n < 100 else n


def _safe_date(y, m, d):
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _infer_year(month: int, data_max: date) -> int:
    # Sin año explícito: el mes más reciente que no supere el último dato
    return data_max.year if month <= data_max.month else data_max.year - 1


def parse_dates(t: str, data_max: date) -> tuple[str | None, str | None] | None:
    found: list[tuple[int, date, date]] = []  # (posición, inicio, fin)

    for m in re.finditer(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", t):
        d = _safe_date(int(m[1]), int(m[2]), int(m[3]))
        if d:
            found.append((m.start(), d, d))
    for m in re.finditer(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})\b", t):
        d = _safe_date(_year(m[3]), int(m[2]), int(m[1]))
        if d:
            found.append((m.start(), d, d))
    for m in re.finditer(r"\b(\d{1,2}) de (" + "|".join(MONTHS) + r")(?:,? (?:de |del )?(\d{4}))?", t):
        month = MONTHS[m[2]]
        d = _safe_date(int(m[3]) if m[3] else _infer_year(month, data_max), month, int(m[1]))
        if d:
            found.append((m.start(), d, d))
    if not found:
        for m in re.finditer(r"\b(" + "|".join(MONTHS) + r")\b(?:,? (?:de |del )?(\d{4}))?", t):
            month = MONTHS[m[1]]
            year = int(m[2]) if m[2] else _infer_year(month, data_max)
            last = calendar.monthrange(year, month)[1]
            found.append((m.start(), date(year, month, 1), date(year, month, last)))

    today = date.today()
    if re.search(r"\bhoy\b", t):
        found.append((t.index("hoy"), today, today))
    if re.search(r"\bayer\b", t):
        y = today - timedelta(days=1)
        found.append((t.index("ayer"), y, y))

    if not found:
        return None
    found.sort()
    if len(found) == 1:
        pos, start, end = found[0]
        before = t[max(0, pos - 12):pos]
        if re.search(r"\b(desde|a partir del?)\b", before):
            return start.isoformat(), None
        if re.search(r"\b(hasta|antes del?)\b", before):
            return None, end.isoformat()
        return start.isoformat(), end.isoformat()
    return min(f[1] for f in found).isoformat(), max(f[2] for f in found).isoformat()


# ---------- reconocimiento de nombres ----------

def _phrase_in(phrase: str, t: str) -> bool:
    return re.search(r"(?<!\w)" + re.escape(phrase) + r"s?(?!\w)", t) is not None


def find_entities(t: str, cats: dict) -> dict:
    found: dict = {}
    work = t

    # 1) Nombres completos (el más largo primero)
    candidates = sorted(
        ((col, v, norm(v)) for col in rf.FILTER_COLUMNS for v in cats.get(col, [])),
        key=lambda c: -len(c[2]),
    )
    for col, value, n in candidates:
        if col in found or len(n) < 4:
            continue
        singular = n[:-1] if n.endswith("s") and len(n) > 4 else n
        if _phrase_in(n, work) or (" " not in n and _phrase_in(singular, work)):
            found[col] = value
            work = re.sub(re.escape(singular) + r"s?", " ", work)

    # 2) Nombres parciales de facilities y productores ("tuniche", "persica")
    tokens = set(re.findall(r"[a-z0-9]+", work))
    partial: dict = {}
    for col in ("Facilitie", "Productor"):
        if col in found:
            continue
        for value in cats.get(col, []):
            words = {w for w in re.findall(r"[a-z0-9]+", norm(value)) if len(w) >= 5 and w not in STOP_TOKENS}
            if words & tokens:
                partial.setdefault(col, set()).add(value)
    if "Facilitie" in partial and "Productor" in partial:
        # Mismo nombre en ambos: decide por la palabra que lo acompaña
        if re.search(r"\bproductor", t):
            partial.pop("Facilitie")
        else:
            partial.pop("Productor")
    for col, values in partial.items():
        if len(values) == 1:
            found[col] = values.pop()

    if re.search(r"\b(temporada actual|esta temporada|la temporada)\b", t) and "NombreTemporada" not in found:
        found["NombreTemporada"] = cats.get("temporada_actual")
    return found


def detect_group(t: str, entities: dict) -> str | None:
    hits = []
    for pattern, group, strong in GROUP_KEYWORDS:
        m = re.search(pattern, t)
        if not m:
            continue
        # "productor X" con nombre reconocido es un filtro, no una agrupación
        if not strong and group in entities:
            continue
        hits.append((not strong, m.start(), group))
    return sorted(hits)[0][2] if hits else None


# ---------- respuestas ----------
#
# Cada respuesta lleva `answer`, que el frontend muestra ordenado:
#   title        título corto
#   lead         una frase que responde directo
#   stats        cifras destacadas  [{label, value}]
#   details      ficha de datos     [{label, value}]
#   points       puntos ordenados   [str]
#   filters      filtros aplicados  [str]
#   suggestions  siguientes preguntas, como botones  [{label, question}]
# y `text`, la misma respuesta en texto plano.

def _pct(value) -> str:
    return f"{str(value).replace('.', ',')}%"


def _to_text(a: dict) -> str:
    lines = [a.get("title", "")]
    if a.get("lead"):
        lines.append(a["lead"])
    lines += [f"{s['label']}: {s['value']}" for s in a.get("stats", [])]
    lines += [f"{d['label']}: {d['value']}" for d in a.get("details", [])]
    lines += [f"• {p}" for p in a.get("points", [])]
    if a.get("filters"):
        lines.append("Filtros: " + ", ".join(a["filters"]))
    return "\n".join(line for line in lines if line)


def _reply(a: dict, context: dict, table: dict | None = None) -> dict:
    a = {k: v for k, v in a.items() if v}
    out = {"text": _to_text(a), "answer": a, "context": context}
    if table:
        out["table"] = table
    return out


def _filter_chips(filters: dict) -> list[str]:
    chips = []
    desde, hasta = filters.get("desde"), filters.get("hasta")
    if desde and hasta:
        chips.append(fmt_date(desde) if desde == hasta else f"{fmt_date(desde)} al {fmt_date(hasta)}")
    elif desde:
        chips.append(f"Desde {fmt_date(desde)}")
    elif hasta:
        chips.append(f"Hasta {fmt_date(hasta)}")
    names = {"Facilitie": "Facility", "Productor": "Productor", "Especie": "Especie", "Variedad": "Variedad",
             "NombreTemporada": "Temporada", "Transportista": "Transportista",
             "NombreGrupoProductor": "Grupo", "NomPredio": "Huerto", "CSG": "CSG", "Lote": "Lote", "Semana": "Semana"}
    for col in rf.FILTER_COLUMNS:
        if filters.get(col):
            chips.append(f"{names[col]}: {filters[col]}")
    return chips


def _suggestions(group: str | None, filters: dict) -> list[dict]:
    # No sugiere desglosar por lo que ya está agrupado o filtrado
    options = [g for g in ("Facilitie", "Productor", "Especie", "Variedad", "Fecha")
               if g != group and g not in filters][:3]
    out = [{"label": f"Por {GROUP_NAMES[g][0]}", "question": f"por {GROUP_NAMES[g][0]}"} for g in options]
    if filters:
        out.append({"label": "Quitar filtros", "question": "sin filtros, resumen"})
    return out


def _help(title: str, lead: str, context: dict) -> dict:
    return _reply({
        "title": title,
        "lead": lead,
        "points": [
            "Totales de kilos, bins y planillas, filtrando por fechas, facility, especie, variedad o productor.",
            "Rankings: por facility, productor, especie, variedad, transportista o día.",
            "El detalle de una planilla, por número o la última guardada.",
        ],
        "suggestions": [{"label": e, "question": e} for e in EXAMPLES],
    }, context)


def _planilla_answer(key, lead: str, context: dict, extra: list[str] | None = None) -> dict:
    d = rf.planilla_detalle(*key)
    h = d["head"]
    hora = f" a las {h['HoraRecepcion']}" if h.get("HoraRecepcion") else ""
    points = list(extra or [])
    table = d["table"]
    # Si la tabla solo traería Bin/Envases/Kilos y los bins se repiten en pocas
    # combinaciones, se resumen en líneas en vez de una tabla larga y vacía
    if table["columns"] == ["Bin", "Envases", "Kilos"]:
        groups: dict = {}
        for _, envases, kilos in table["rows"]:
            groups[(envases, kilos)] = groups.get((envases, kilos), 0) + 1
        if len(groups) == 1:
            (envases, kilos), _ = groups.popitem()
            points.append(f"Los {d['bins']} bins son iguales: {fmt_int(envases)} envases y {fmt_int(kilos)} kg cada uno.")
            table = None
        elif len(groups) <= 4:
            for (envases, kilos), n in sorted(groups.items(), key=lambda g: -g[1]):
                points.append(f"{n} {'bins' if n != 1 else 'bin'} de {fmt_int(envases)} envases "
                              f"y {fmt_int(kilos)} kg {'cada uno' if n != 1 else ''}".strip() + ".")
            table = None
    return _reply({
        "title": f"Planilla N° {d['planilla']} · {h.get('Facilitie')}",
        "lead": (f"{lead} " if lead else "") + f"Se recepcionó el {fmt_date(h.get('FechaRecepcion'))}{hora}.",
        "stats": [
            {"label": "Kilos", "value": f"{fmt_int(d['kilos'])} kg"},
            {"label": "Bins", "value": fmt_int(d["bins"])},
            {"label": "Envases", "value": fmt_int(d["envases"])},
        ],
        "details": [
            {"label": "Productor", "value": ", ".join(d["productores"]) or "—"},
            {"label": "Fruta", "value": ", ".join(d["variedades"]) or "—"},
            {"label": "Guía SII", "value": h.get("GuiaSII") or "—"},
            {"label": "Transportista", "value": h.get("Transportista") or "—"},
            {"label": "Patente", "value": h.get("Patente") or "—"},
            {"label": "Temporada", "value": h.get("NombreTemporada") or "—"},
            # Datos iguales en todos los bins (los que ya salen arriba no se repiten)
            *[
                {"label": col, "value": fmt_date(str(v)) if col == "Fecha cosecha" else str(v)}
                for col, v in d["constant"].items()
                if col not in ("Productor", "Especie", "Variedad")
            ],
        ],
        "points": points,
    }, context, table)


def answer(message: str, context: dict | None) -> dict:
    """Entiende la pregunta (con la IA local si está activa; si no, por reglas) y responde con datos."""
    t = norm(message)
    context = {k: v for k, v in (context or {}).items() if v}
    cats = rf.catalogs()
    r = rf.rango()
    data_max = date.fromisoformat(r["max"])

    # Agradecimientos y despedidas: respuesta corta, sin consultar nada
    if CORTESIA_RE.fullmatch(t.strip(" ?¿!¡.,")):
        return {"text": "De nada. Cuando quieras seguimos con la recepción de fruta.",
                "context": context, "motor": "reglas"}

    # Si el chat había hecho una contrapregunta, este mensaje es su respuesta: se junta con la
    # pregunta original para leer de ahí nombres, fechas, lote y semana
    pendiente = context.get("_pendiente") or {}
    es_atajo = ATAJO_RE.fullmatch(t.strip(" ?¿!.")) and not pendiente
    if pendiente.get("pregunta"):
        t = norm(f"{pendiente['pregunta']} {message}")

    # Los botones de la app envían frases fijas que las reglas resuelven al instante
    plan = ia.interpretar(message, context, cats, r) if ia.activo() and not es_atajo else None
    context.pop("_pendiente", None)
    if plan:
        # Tras una contrapregunta no se vuelve a preguntar: se consulta con lo que haya
        if pendiente and plan.get("intencion") == "aclarar":
            plan["intencion"] = "resumen"
        try:
            out = _answer_plan(plan, t, context, cats, data_max, message)
        except Exception:
            log.exception("Falló la consulta interpretada por la IA; se responde por reglas")
            out = None
        if out:
            out["motor"] = "ia"
            return _recordar(out, message, context, plan)

    out = _answer_reglas(t, context, cats, data_max)
    out["motor"] = "reglas"
    return _recordar(out, message, context)


# ---------- memoria del chat y redacción en lenguaje natural ----------
#
# El contexto que viaja con cada chat lleva, además de los filtros, dos claves internas:
#   _compare  los dos lados de la última comparación
#   _ultimo   la última pregunta y sus datos, para conversar sobre ella ("¿cuál fue el segundo?")
#   _tabla    la tabla completa de la última respuesta y cómo se está mostrando (ver más abajo)
#   _turnos   las últimas preguntas con datos y sus filtros ("vuelve a la primera consulta")

MEMORIA = ("_ultimo", "_tabla", "_turnos")
MAX_FILAS_TABLA = 500   # filas de la última tabla que se guardan en el chat
FILAS_A_LA_IA = 12      # filas que se le pasan al modelo para redactar
MAX_TURNOS = 4          # preguntas anteriores que el modelo alcanza a ver

def _datos(out: dict) -> dict:
    """Los datos de una respuesta, compactos: es lo único que la IA puede usar para redactar."""
    a = out.get("answer") or {}
    d = {k: a[k] for k in ("title", "lead", "stats", "details", "points", "filters") if a.get(k)}
    table = out.get("table")
    if table:
        d["tabla"] = _tabla_compacta(table["columns"], table["rows"], table.get("total", len(table["rows"])))
    nota = ((out.get("context") or {}).get("_compare") or {}).get("nota")
    if nota:
        d["nota"] = nota
    return d


def _tabla_compacta(columns: list, rows: list, total: int, indices: list | None = None) -> dict:
    """La tabla como se le entrega al modelo. Sin `indices` van las primeras filas; con `indices`
    van esas filas y una columna N° con la posición de cada una."""
    # Cifras ya formateadas (10.771 y 82,1), para que el modelo las copie tal cual
    def fmt(v):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return v
        return fmt_int(v) if abs(v) >= 1000 or float(v).is_integer() else str(round(v, 1)).replace(".", ",")

    primeras = rows[:FILAS_A_LA_IA]
    if indices is None:
        tabla = {"columnas": columns, "filas": [[fmt(v) for v in row] for row in primeras], "total_filas": total}
    else:
        tabla = {"columnas": ["N°", *columns], "filas": [[i + 1, *[fmt(v) for v in rows[i]]] for i in indices],
                 "total_filas": total}
    # Suma acumulada de kilos, ya calculada: el modelo se equivoca sumando ("¿cuánto suman los dos primeros?")
    if "Kilos" in columns:
        i, suma, acumulado = columns.index("Kilos"), 0, []
        for row in primeras:
            suma += row[i] or 0
            acumulado.append(fmt_int(suma))
        tabla["kilos_acumulados_desde_el_primero"] = acumulado
    return tabla


def _recordar(out: dict, message: str, context: dict, plan: dict | None = None) -> dict:
    a = out.get("answer") or {}
    completa = out.pop("_tabla_completa", None)
    es_ajuste = out.pop("_ajuste", False)
    ctx = out.get("context")
    if not isinstance(ctx, dict):
        return out
    if not (a.get("stats") or out.get("table")):
        # Ayuda, aclaraciones o conversación: se conserva la memoria de la última respuesta con datos
        for clave in MEMORIA:
            if context.get(clave):
                ctx.setdefault(clave, context[clave])
        return out

    if es_ajuste:
        # La tabla ajustada reemplaza a la anterior en lo que la IA ve para conversar; las cifras
        # destacadas de la respuesta original se mantienen
        previo = context.get("_ultimo") or {}
        datos = {**(previo.get("datos") or {}), "tabla": _datos(out)["tabla"]}
        ctx["_ultimo"] = {"pregunta": previo.get("pregunta") or message, "datos": datos}
        if context.get("_turnos"):
            ctx.setdefault("_turnos", context["_turnos"])
        return out

    if out.get("table"):
        base = completa or out["table"]
        tabla = {
            "titulo": a.get("title", ""), "filtros": a.get("filters") or [],
            "columns": base["columns"], "rows": base["rows"][:MAX_FILAS_TABLA],
            "total": base.get("total", len(base["rows"])), "measures": base.get("measures") or [],
            "tiempo": bool(base.get("tiempo")), "mostradas": len(out["table"]["rows"]), "vista": {},
        }
        # "kilos por variedad, solo con kilos y bins" o "los que menos entregaron": la consulta nueva
        # ya trae un ajuste de columnas u orden
        ajuste = _leer_ajuste(norm(message), tabla["columns"], consulta_nueva=True) if completa else {}
        if _hay_ajuste(ajuste):
            tabla["vista"] = _combinar_vista({}, ajuste, tabla)
            out["table"] = _aplicar_vista(tabla)
            a["points"] = [*a.get("points", []), "La tabla quedó " + _describir_vista(tabla) + "."]
            # Ordenada de menor a mayor, la frase de plantilla destaca al último y no al que lidera
            vista, visibles = tabla["vista"], out["table"]["columns"]
            if (vista.get("orden") == "Kilos" and vista.get("sentido") == "asc" and "Kilos" in visibles
                    and " Lidera " in a.get("lead", "") and out["table"]["rows"]):
                menor = out["table"]["rows"][0]
                a["lead"] = (a["lead"].split(" Lidera ")[0]
                             + f" El que menos tiene es {menor[0]}, con {fmt_int(menor[visibles.index('Kilos')])} kg.")
            out["text"] = _to_text(a)
        ctx["_tabla"] = tabla

    datos = _datos(out)
    if plan and ia.redaccion_activa():
        texto = ia.redactar(plan, datos)
        if texto and cifras_ok(texto, datos):
            a["lead"] = texto
            out["text"] = _to_text(a)
        elif texto:
            log.warning("Redacción descartada (cifras que no están en los datos): %s", texto.replace("\n", " "))
    ctx["_ultimo"] = {"pregunta": message, "datos": datos}
    # Los últimos turnos con datos, para poder volver a una consulta anterior del mismo chat
    turno = {"pregunta": message[:200], "titulo": a.get("title", ""),
             "filtros": {CAMPO_DE_COLUMNA.get(k, k): v for k, v in ctx.items() if not k.startswith("_") and v}}
    ctx["_turnos"] = [*(context.get("_turnos") or []), turno][-MAX_TURNOS:]
    return out


# ---------- tabla de la última respuesta: ajustarla y conversar sobre ella ----------
#
# `_tabla` guarda la tabla completa de la última respuesta (hasta MAX_FILAS_TABLA filas) y su
# `vista`: qué columnas se ven, por cuál se ordena y cuántas filas se muestran. Un ajuste solo
# cambia la vista; las cifras siguen siendo las de la consulta original.

ALIAS_COLUMNA = {
    "% kilos": ("porcentaje", "porcentajes", "participacion", "%"),
    "var. %": ("variacion", "variaciones", "porcentaje", "%"),
    "kilos": ("kg", "kilo", "peso"),
    "facilitie": ("facility", "planta"),
    "diferencia": ("dif",),
}
QUITAR_RE = re.compile(r"(?<!\w)(sin|ni|quit\w+|sac\w+|elimin\w+|ocult\w+|borr\w+|escond\w+)(?!\w)")
SOLO_RE = re.compile(r"(?<!\w)(solo|solamente|unicamente|nada mas)(?!\w)")
# "la columna de…" toma el sentido de la palabra clave anterior ("quita la columna…"); sola, es "ver"
COLUMNA_RE = re.compile(r"(?<!\w)(columnas?|campos?)(?!\w)")
RECIENTE_RE = re.compile(r"\b(recientes?|nuev[oa]s?) (primero|a (la |lo |el )?(mas )?antigu)")
ANTIGUO_RE = re.compile(r"\bantigu[oa]s? (primero|a (la |lo |el )?(mas )?(reciente|nuev))")
ORDEN_RE = re.compile(r"(?<!\w)(orden\w*)(?!\w)")
RESET_RE = re.compile(r"\b(todas las columnas|todos los (campos|datos)|tabla (completa|original|entera)"
                      r"|como (estaba|antes)|vista completa)\b")
ASC_RE = re.compile(r"\b(menor a mayor|menos a mas|ascendente|alfabetic\w*|de la a a la z)\b")
DESC_RE = re.compile(r"\b(mayor a menor|mas a menos|descendente)\b")
MENOS_RE = re.compile(r"\b(menos|menores|peores|mas baj[oa]s?)\b")
NO_MENOS_RE = re.compile(r"\b(al menos|por lo menos|mas o menos|ni mas ni menos|a menos que)\b")
TOP_RE = re.compile(r"\btop ?(\d+)\b|\b(\d+) (?:primer\w*|mayor\w*|principal\w*|filas?)\b|\bprimer\w* (\d+)\b")


def _terminos(columns: list) -> dict:
    """Formas de nombrar cada columna → la columna. Una palabra que calza con dos columnas no sirve."""
    terminos: dict = {}
    sueltas: dict = {}
    for c in columns:
        n = norm(str(c))
        terminos.setdefault(n, c)
        for alias in ALIAS_COLUMNA.get(n, ()):
            terminos.setdefault(alias, c)
        for w in re.findall(r"[a-z0-9]+", n):
            if len(w) >= 3 and w != "kg":
                sueltas.setdefault(w, set()).add(c)
    for w, cols in sueltas.items():
        if len(cols) == 1:
            terminos.setdefault(w, next(iter(cols)))
    return terminos


def _columna(nombre, columns: list):
    """La columna de la tabla que corresponde a lo que escribió el modelo, o None."""
    if not isinstance(nombre, str) or not nombre.strip():
        return None
    terminos = _terminos(columns)
    n = norm(nombre).strip(" .")
    for candidato in (n, n.rstrip("s"), n + "s"):
        if candidato in terminos:
            return terminos[candidato]
    for w in re.findall(r"[a-z0-9%]+", n):
        for candidato in (w, w.rstrip("s")):
            if candidato in terminos:
                return terminos[candidato]
    close = difflib.get_close_matches(n, list(terminos), n=1, cutoff=0.8)
    return terminos[close[0]] if close else None


def _leer_ajuste(t: str, columns: list, consulta_nueva: bool = False) -> dict:
    """Lee del texto (ya normalizado) un ajuste de tabla. Cada columna nombrada se asigna según la
    palabra clave que la antecede: "solo…" (ver), "sin…/quita…" (quitar) u "ordena por…" (orden)."""
    ajuste: dict = {}
    if RESET_RE.search(t):
        ajuste["reset"] = True

    claves = [(m.start(), "quitar") for m in QUITAR_RE.finditer(t)]
    claves += [(m.start(), "ver") for m in SOLO_RE.finditer(t)]
    claves += [(m.start(), "orden") for m in ORDEN_RE.finditer(t)]
    for m in COLUMNA_RE.finditer(t):
        previas = [c for c in claves if c[0] < m.start()]
        claves.append((m.start(), max(previas)[1] if previas else "ver"))
    menciones = []
    for termino, col in _terminos(columns).items():
        for m in re.finditer(r"(?<![\w%])" + re.escape(termino) + r"s?(?![\w%])", t):
            menciones.append((m.start(), col))
    ver, quitar = [], []
    for pos, col in sorted(set(menciones), key=lambda x: x[0]):
        previas = [c for c in claves if c[0] < pos]
        if not previas:
            continue
        tipo = max(previas)[1]
        if tipo == "orden":
            ajuste.setdefault("orden", col)
        elif col == columns[0]:
            continue  # la primera columna (el nombre de cada fila) siempre se ve
        elif tipo == "ver" and col not in ver:
            ver.append(col)
        elif tipo == "quitar" and col not in quitar:
            quitar.append(col)
    if ver:
        ajuste["columnas"] = ver
    if quitar:
        ajuste["quitar"] = [c for c in quitar if c not in ver]

    if ASC_RE.search(t):
        ajuste["sentido"] = "asc"
        if re.search(r"\balfabetic", t):
            ajuste["orden"] = columns[0]
    elif DESC_RE.search(t):
        ajuste["sentido"] = "desc"
    elif RECIENTE_RE.search(t):
        ajuste["orden"], ajuste["sentido"] = columns[0], "desc"  # "de la más reciente a la más antigua"
    elif ANTIGUO_RE.search(t):
        ajuste["orden"], ajuste["sentido"] = columns[0], "asc"
    elif consulta_nueva and MENOS_RE.search(t) and not NO_MENOS_RE.search(t):
        ajuste["sentido"] = "asc"  # "los que menos entregaron"
    if consulta_nueva and not (ajuste.get("sentido") or ORDEN_RE.search(t)):
        ajuste.pop("orden", None)

    top = TOP_RE.search(t)
    if top and not consulta_nueva:  # en una consulta nueva el top ya se aplicó al consultar
        ajuste["top"] = int(top[1] or top[2] or top[3])
    return {k: v for k, v in ajuste.items() if v}


def _ajuste_plan(plan: dict, columns: list) -> dict:
    """El ajuste que anotó el modelo, validado contra las columnas reales de la tabla."""
    ajuste: dict = {}

    def cols(valor):
        out = []
        for nombre in valor if isinstance(valor, list) else []:
            if isinstance(nombre, str) and norm(nombre) in ("todas", "todo", "todos", "completa"):
                ajuste["reset"] = True
                continue
            c = _columna(nombre, columns)
            if c and c != columns[0] and c not in out:
                out.append(c)
        return out

    ver, quitar = cols(plan.get("columnas")), cols(plan.get("quitar"))
    if set(ver) == set(columns[1:]):
        ver = []  # el modelo suele copiar todas las columnas cuando no se pidió ninguna: no es un cambio
    if ver:
        ajuste["columnas"] = ver
    if quitar and [c for c in quitar if c not in ver]:
        ajuste["quitar"] = [c for c in quitar if c not in ver]
    orden = _columna(plan.get("ordenar_por"), columns)
    if orden:
        ajuste["orden"] = orden
    if plan.get("sentido") in ("asc", "desc"):
        ajuste["sentido"] = plan["sentido"]
    top = plan.get("top")
    if isinstance(top, int) and not isinstance(top, bool) and 0 < top <= MAX_FILAS_TABLA:
        ajuste["top"] = top
    return ajuste


def _unir_ajustes(escrito: dict, modelo: dict) -> dict:
    """Lo leído del texto manda; el modelo completa lo que las reglas no reconocieron."""
    out = dict(modelo)
    if escrito.get("columnas") or escrito.get("quitar"):
        out.pop("columnas", None)
        out.pop("quitar", None)
    if escrito.get("orden") or escrito.get("sentido"):
        out.pop("orden", None)
        out.pop("sentido", None)
    out.update(escrito)
    return out


def _hay_ajuste(ajuste: dict) -> bool:
    return any(ajuste.get(k) for k in ("reset", "columnas", "quitar", "orden", "sentido", "top"))


def _combinar_vista(vista: dict | None, ajuste: dict, tabla: dict) -> dict:
    """La vista nueva: el ajuste se suma a lo que ya estaba ("solo kilos" y luego "ordénala")."""
    v = {} if ajuste.get("reset") else dict(vista or {})
    columns = tabla["columns"]
    medidas = columns[1:]
    if ajuste.get("columnas"):
        v["columnas"] = [c for c in ajuste["columnas"] if c in medidas]
    if ajuste.get("quitar"):
        quedan = [c for c in (v.get("columnas") or medidas) if c not in ajuste["quitar"]]
        if quedan:
            v["columnas"] = quedan
    if not v.get("columnas") or v["columnas"] == medidas:
        v.pop("columnas", None)
    if ajuste.get("orden") or ajuste.get("sentido"):
        por_defecto = "Kilos" if "Kilos" in columns else next((m for m in tabla.get("measures") or [] if m in columns),
                                                              columns[-1])
        orden = ajuste.get("orden") or v.get("orden") or por_defecto
        v["orden"] = orden
        v["sentido"] = ajuste.get("sentido") or ("asc" if orden == columns[0] else "desc")
    if ajuste.get("top"):
        v["limite"] = min(int(ajuste["top"]), MAX_FILAS_TABLA)
    return v


def _aplicar_vista(tabla: dict, todas: bool = False) -> dict:
    """La tabla tal como la ve el usuario: columnas elegidas, orden y cantidad de filas."""
    v = tabla.get("vista") or {}
    columns, rows = tabla["columns"], tabla["rows"]
    if v.get("orden") in columns:
        i, inverso = columns.index(v["orden"]), v.get("sentido") == "desc"
        if i == 0 and tabla.get("tiempo"):
            rows = rows[::-1] if inverso else rows  # las fechas ya vienen en orden
        elif all(r[i] is None or (isinstance(r[i], (int, float)) and not isinstance(r[i], bool)) for r in rows):
            rows = sorted(rows, key=lambda r: float("-inf") if r[i] is None else r[i], reverse=inverso)
        else:
            rows = sorted(rows, key=lambda r: norm(str(r[i] if r[i] is not None else "")), reverse=inverso)
    idx = [0] + [columns.index(c) for c in v.get("columnas") or columns[1:] if c in columns[1:]]
    limite = None if todas else (v.get("limite") or tabla.get("mostradas") or 50)
    visibles = [columns[j] for j in idx]
    return {"columns": visibles, "rows": [[r[j] for j in idx] for r in rows[:limite]], "total": tabla["total"],
            "measures": [m for m in tabla.get("measures") or [] if m in visibles]}


def _lista(nombres: list) -> str:
    nombres = [str(n) for n in nombres]
    return nombres[0] if len(nombres) == 1 else ", ".join(nombres[:-1]) + " y " + nombres[-1]


def _describir_vista(tabla: dict) -> str:
    v = tabla.get("vista") or {}
    partes = []
    if v.get("columnas"):
        partes.append(("solo con la columna " if len(v["columnas"]) == 1 else "solo con las columnas ")
                      + _lista(v["columnas"]))
    if v.get("orden"):
        if v["orden"] != tabla["columns"][0]:
            partes.append(f"ordenada por {v['orden']} de {'menor a mayor' if v['sentido'] == 'asc' else 'mayor a menor'}")
        elif tabla.get("tiempo"):
            partes.append("ordenada de lo más reciente a lo más antiguo" if v["sentido"] == "desc" else "ordenada por fecha")
        else:
            partes.append("ordenada alfabéticamente" + ("" if v["sentido"] == "asc" else ", de la Z a la A"))
    if v.get("limite"):
        partes.append(f"con las primeras {v['limite']} filas" if v["limite"] != 1 else "con la primera fila")
    return _lista(partes) if partes else "completa, como al principio"


def _ajustar(context: dict, ajuste: dict) -> dict:
    """Responde con la tabla anterior ajustada. No consulta la base ni pasa por el modelo."""
    tabla = dict(context["_tabla"])
    tabla["vista"] = _combinar_vista(tabla.get("vista"), ajuste, tabla)
    table = _aplicar_vista(tabla)
    puntos = []
    if tabla["vista"].get("orden") and tabla["total"] > len(tabla["rows"]):
        puntos.append(f"La tabla tiene {fmt_int(tabla['total'])} filas; el orden considera las primeras "
                      f"{fmt_int(len(tabla['rows']))}.")
    out = _reply({
        "title": tabla.get("titulo") or "Tabla",
        "lead": "Dejé la tabla " + _describir_vista(tabla) + ".",
        "points": puntos,
        "filters": tabla.get("filtros") or [],
        "suggestions": [{"label": "Tabla completa", "question": "tabla completa"}] if tabla["vista"] else [],
    }, {**context, "_tabla": tabla}, table)
    out["_ajuste"] = True
    return out


def _datos_conversar(context: dict, t: str) -> dict:
    """Datos para conversar sobre la última respuesta: las primeras filas de la tabla, tal como la ve
    el usuario, más las que la pregunta nombra por su posición ("el puesto 20") o por su nombre."""
    datos = dict((context.get("_ultimo") or {}).get("datos") or {})
    tabla = context.get("_tabla")
    if not tabla or "tabla" not in datos:
        return datos
    vista = _aplicar_vista(tabla, todas=True)
    rows = vista["rows"]
    n = len(rows)
    elegidas = set(range(min(FILAS_A_LA_IA, n)))
    for m in re.finditer(r"\d+", t):
        if FILAS_A_LA_IA < int(m[0]) <= n:
            elegidas.add(int(m[0]) - 1)
    if re.search(r"\b(ultim[oa]s?|al final|menos|menor(es)?|peor(es)?)\b", t):
        elegidas.update(range(max(0, n - 3), n))
    for i in range(FILAS_A_LA_IA, n):
        if len(elegidas) >= 30:
            break
        if _mencionado(rows[i][0], t):
            elegidas.add(i)
    datos["tabla"] = _tabla_compacta(vista["columns"], rows, tabla["total"], sorted(elegidas))
    return datos


_NUMERO_RE = re.compile(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?")


def _numeros(texto: str) -> list[tuple[float, int]]:
    """Números de un texto en formato chileno (1.234,5) → [(valor, decimales)]."""
    out = []
    for m in _NUMERO_RE.finditer(texto):
        entero, _, dec = m[0].partition(",")
        out.append((float(entero.replace(".", "") + ("." + dec if dec else "")), len(dec)))
    return out


def cifras_ok(texto: str, datos: dict) -> bool:
    """True si cada número del texto está en los datos o sale de una cuenta simple entre ellos.

    Es la barrera contra cifras inventadas: si el modelo escribe un número que no se puede
    explicar con los datos, la redacción se descarta y se usa el texto de plantilla.
    """
    base: set[float] = set()

    def walk(v):
        if isinstance(v, bool):
            return
        if isinstance(v, (int, float)):
            base.add(float(v))
        elif isinstance(v, str):
            base.update(n for n, _ in _numeros(v))
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)

    walk(datos)
    principales = sorted(base, reverse=True)[:40]
    candidatos = set(base)
    candidatos.update(n / 1000 for n in base)       # toneladas, "mil"
    candidatos.update(n / 1_000_000 for n in base)  # millones
    for a in principales:
        for b in principales:
            # Solo sumas y restas: los porcentajes deben venir ya calculados en los datos
            candidatos.add(a + b)
            candidatos.add(a - b)

    for valor, dec in _numeros(texto):
        if dec == 0 and valor <= 31:
            continue  # ordinales, cantidades chicas, días del mes
        tol = 0.5 * 10 ** -dec + 1e-9
        if not any(abs(c - valor) <= tol for c in candidatos):
            return False
    return True


CORTESIA_RE = re.compile(
    r"(ok |ya |listo |perfecto )?(muchas |mil |muchisimas )?gracias( por (todo|la ayuda|la info\w*))?"
    r"|ok(ay)?|vale|perfecto|listo|genial|buenisimo|excelente|chao|adios|hasta luego|nos vemos"
)

ATAJO_RE = re.compile(
    r"(y\s+)?(por|desglos\w*\s+por)\s+\w+|sin filtros, resumen|(la\s+)?comparacion(\s+general)?"
    r"|(planilla|plantilla)\s*\d+|ayuda|dame la ultima planilla guardada|tabla completa"
)


def _answer_reglas(t: str, context: dict, cats: dict, data_max: date) -> dict:
    reset = re.search(r"\b(sin filtros?|limpia\w*|todo el registro|todas las fechas|desde cero|en general)\b", t)
    filters = {} if reset else {k: v for k, v in context.items() if not k.startswith("_")}

    dates = parse_dates(t, data_max)
    entities = find_entities(t, cats)
    # Lote y semana no tienen catálogo: se leen directo del texto ("lote T00137", "semana 46")
    m = re.search(r"\blote\s+([a-z]{0,2}\d{3,})\b", t)
    if m:
        entities["Lote"] = m[1].upper()
    m = re.search(r"\bsemana\s+(\d{1,2})\b", t)
    if m and 1 <= int(m[1]) <= 53:
        entities["Semana"] = int(m[1])
    if dates:
        filters["desde"], filters["hasta"] = dates
    filters.update(entities)
    filters = {k: v for k, v in filters.items() if v}

    # Ajuste de la tabla anterior ("solo kilos y bins", "ordénala de menor a mayor")
    tabla = context.get("_tabla")
    if tabla and not dates and not entities and not detect_group(t, entities):
        ajuste = _leer_ajuste(t, tabla["columns"])
        if _hay_ajuste(ajuste):
            return _ajustar(context, ajuste)

    # Saludo / ayuda
    if re.search(r"^(hola|buenas|buenos dias|buenas tardes|hey)\b|\bayuda\b|\bque puedes\b|\bque sabes\b|\bcomo funciona", t) \
            and not dates and not entities:
        return _help("¡Hola! ¿En qué te ayudo?", "Respondo preguntas sobre la recepción de fruta. Puedo darte:", context)

    # Comparación, o desglose de la comparación anterior ("por variedad")
    # Solo mensajes cortos tipo "por variedad" o "y por día" siguen la comparación
    follow_compare = (context.get("_compare") and not reset and not dates and not entities
                      and re.fullmatch(r"(y\s+)?(por|desglos\w*\s+por)\s+\w+", t.strip(" ?¿!."))
                      and detect_group(t, {}))
    if COMPARE_RE.search(t) or follow_compare:
        return _compare(t, context, reset, cats, data_max)

    # Última planilla
    if re.search(r"\bultim[oa]s? (planilla|plantilla|recepcion)", t) or re.search(r"\b(planilla|plantilla) mas reciente", t):
        return _ultima_planilla(context)

    # Planilla por número
    m = re.search(r"\b(?:planilla|plantilla)\s*(?:n(?:ro|umero)?\.?\s*|#\s*)?(\d+)\b", t)
    if m:
        return _planilla_numero(int(m[1]), filters, context)

    group = detect_group(t, entities)
    wants_summary = re.search(r"\b(kilos?|kg|cuant\w*|total\w*|resumen|bins?|envases?|recib\w*|recepcion\w*)\b", t)

    if not group and not wants_summary and not dates and not entities:
        return _help("No estoy seguro de qué buscas", "Prueba preguntando de otra forma. Esto es lo que puedo responder:", context)

    limit = 50
    top = re.search(r"\btop ?(\d+)\b|\b(\d+) (?:primer\w*|mayor\w*|principal\w*)\b", t)
    if top:
        limit = int(top[1] or top[2])
    return _totales(filters, group, limit)


def _ultima_planilla(context: dict) -> dict:
    key = rf.ultima_planilla_key()
    if not key:
        return _reply({"title": "Sin planillas", "lead": "No hay planillas registradas."}, context)
    return _planilla_answer(key, "Es la última planilla guardada.", context)


def _planilla_numero(numero: int, filters: dict, context: dict) -> dict:
    matches = rf.buscar_planilla(numero, filters)
    if not matches:
        return _reply({"title": f"Planilla N° {numero}", "lead": f"No encontré la planilla N° {numero}."}, context)
    extra = []
    if len(matches) > 1:
        extra.append(f"Este número existe en {len(matches)} facilities; te muestro la más reciente.")
        extra += [f"También en {x[3]} (temporada {x[4]}, {fmt_date(x[5])})." for x in matches[1:]]
    return _planilla_answer(tuple(matches[0][:3]), "", context, extra)


def _totales(filters: dict, group: str | None, limit: int = 50) -> dict:
    """Resumen (sin agrupar) o ranking (agrupado) con los filtros dados."""
    s = rf.resumen(filters)
    chips = _filter_chips(filters)
    if not s["bins"]:
        return _reply({
            "title": "Sin resultados",
            "lead": "No encontré recepciones con estos filtros.",
            "filters": chips,
            "suggestions": [{"label": "Quitar filtros", "question": "sin filtros, resumen"}],
        }, filters)

    periodo = f"{fmt_date(s['desde'])} al {fmt_date(s['hasta'])}"
    stats = [
        {"label": "Kilos", "value": f"{fmt_int(s['kilos'])} kg"},
        {"label": "Bins", "value": fmt_int(s["bins"])},
        {"label": "Planillas", "value": fmt_int(s["planillas"])},
    ]

    if not group:
        return _reply({
            "title": "Resumen de recepción",
            "lead": f"Se recibieron {fmt_int(s['kilos'])} kg de fruta.",
            "stats": [*stats, {"label": "Envases", "value": fmt_int(s["envases"])}],
            "details": [{"label": "Período con datos", "value": periodo}],
            "filters": chips,
            "suggestions": _suggestions(None, filters),
        }, filters)

    # Se trae la tabla completa: se muestran las primeras `limit` filas y el resto queda guardado
    # para ordenar la tabla o conversar sobre ella ("¿quién está en el puesto 20?")
    completa = rf.agrupado(group, filters, MAX_FILAS_TABLA)
    table = {**completa, "rows": completa["rows"][:limit]}
    singular, plural = GROUP_NAMES[group]
    n = table["total"]
    rows = completa["rows"]

    if group in rf.TIME_GROUPS:
        best = max(rows, key=lambda row: row[4] or 0)
        promedio = (s["kilos"] or 0) / n if n else 0
        lead = f"Hubo recepción en {n} {plural if n != 1 else singular}, con {fmt_int(s['kilos'])} kg en total."
        points = [
            f"{singular.capitalize()} con más kilos: {best[0]}, con {fmt_int(best[4])} kg.",
            f"Promedio: {fmt_int(promedio)} kg por {singular} con recepción.",
        ]
        title = f"Kilos por {singular}"
    else:
        # El ranking completo va en la tabla; aquí solo se destaca quién lidera
        first = rows[0]
        lead = (f"{n} {plural if n != 1 else singular} recibieron {fmt_int(s['kilos'])} kg. "
                f"Lidera {first[0]} con {fmt_int(first[4])} kg ({_pct(first[5])}).")
        points = []
        title = f"Kilos por {singular}"

    out = _reply({
        "title": title,
        "lead": lead,
        "stats": [*stats, {"label": plural.capitalize(), "value": fmt_int(n)}],
        "points": points,
        "filters": chips or [f"Todo el registro ({periodo})"],
        "suggestions": _suggestions(group, filters),
    }, filters, table)
    out["_tabla_completa"] = {**completa, "tiempo": group in rf.TIME_GROUPS}
    return out


# ---------- comparaciones ("comparar cerezas y ciruelas", "noviembre vs diciembre") ----------

COMPARE_RE = re.compile(r"\bcompar\w*\b|\bversus\b|\bvs\.?(?!\w)|&")
DATE_TOKEN = r"(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})"
MONTH_NAMES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
               "septiembre", "octubre", "noviembre", "diciembre"]


def _side_filters(text: str, cats: dict, data_max: date) -> dict:
    f: dict = {}
    d = parse_dates(text, data_max)
    if d:
        f["desde"], f["hasta"] = d
    f.update(find_entities(text, cats))
    return {k: v for k, v in f.items() if v}


def _keys(f: dict) -> set:
    # Las dos fechas cuentan como un solo filtro
    return {"fechas" if k in ("desde", "hasta") else k for k in f}


def _key_value(f: dict, k: str):
    return (f.get("desde"), f.get("hasta")) if k == "fechas" else f.get(k)


def _split_sides(t: str, cats: dict, data_max: date):
    body = re.sub(r"^.*?\bcompar\w*\b\s*(?:entre\s+|de\s+|los\s+|las\s+)?", "", t)
    body = re.sub(r"\s+por\s+\w+.*$", "", body)  # "por variedad" se trata aparte
    # "entre 01-11-2025 y 30-11-2025" es un rango, no dos lados
    body = re.sub(rf"\b(entre|del|desde)\s+({DATE_TOKEN})\s+(?:y|al|hasta)\s+({DATE_TOKEN})", r"\1 \2 al \3", body)

    candidates = []
    for sep in (r"\s+(?:vs\.?|versus|contra)\s+", r"\s*&\s*"):
        parts = re.split(sep, body, maxsplit=1)
        if len(parts) == 2:
            candidates.append(parts)
            break
    if not candidates:
        candidates = [(body[:m.start()], body[m.end():]) for m in re.finditer(r"\s+(?:y|con|o)\s+", body)]

    for a, b in candidates:
        fa, fb = _side_filters(a, cats, data_max), _side_filters(b, cats, data_max)
        if fa and fb and fa != fb:
            return fa, fb
    return None


def _side_label(f: dict, keys: set) -> str:
    parts = []
    if "fechas" in keys:
        desde, hasta = f.get("desde"), f.get("hasta")
        full_month = (desde and hasta and desde[8:] == "01" and desde[:7] == hasta[:7]
                      and int(hasta[8:]) == calendar.monthrange(int(hasta[:4]), int(hasta[5:7]))[1])
        if full_month:
            parts.append(f"{MONTH_NAMES[int(desde[5:7]) - 1].capitalize()} {desde[:4]}")
        else:
            parts.append(_filter_chips({"desde": desde, "hasta": hasta})[0])
    for col in rf.FILTER_COLUMNS:
        if col in keys and f.get(col):
            parts.append(str(f[col]))
    return " · ".join(parts) or "Todo"


def _var(a, b):
    """Variación de A respecto de B, en %."""
    return round((a - b) / b * 100, 1) if b else None


def _fmt_var(v) -> str:
    if v is None:
        return "—"
    return ("+" if v > 0 else "") + str(v).replace(".", ",") + "%"


def _compare(t: str, context: dict, reset, cats: dict, data_max: date, split=None, group=None) -> dict:
    stored = context.get("_compare")
    group = group or detect_group(t, {})
    split = split or _split_sides(t, cats, data_max)

    if split:
        fa, fb = split
        base = {} if reset else {k: v for k, v in context.items() if not k.startswith("_")}
        # Lo que solo aparece en un lado se aplica a los dos ("cerezas y ciruelas en diciembre")
        for src, dst in ((fa, fb), (fb, fa)):
            for k in _keys(src) - _keys(dst):
                for col in (("desde", "hasta") if k == "fechas" else (k,)):
                    if src.get(col):
                        dst[col] = src[col]

        def side(f):
            out = dict(base)
            if "fechas" in _keys(f):
                out.pop("desde", None)
                out.pop("hasta", None)
            out.update(f)
            return {k: v for k, v in out.items() if v}

        A, B = side(fa), side(fb)
        diff = {k for k in _keys(A) | _keys(B) if _key_value(A, k) != _key_value(B, k)}
        la, lb = _side_label(A, diff), _side_label(B, diff)
    elif stored and (group or re.fullmatch(r"(la\s+)?compar\w*(\s+general)?", t.strip(" ?¿!."))):
        # Desglose ("por variedad") o vuelta a la vista general de la comparación anterior
        A, B, la, lb = stored["a"], stored["b"], stored["la"], stored["lb"]
    else:
        return _reply({
            "title": "¿Qué comparo?",
            "lead": "Dime las dos cosas a comparar, separadas por «vs» o «y».",
            "suggestions": [
                {"label": "Cerezas vs ciruelas", "question": "Comparar cerezas vs ciruelas"},
                {"label": "Noviembre vs diciembre", "question": "Comparar noviembre vs diciembre"},
                {"label": "Tuniche vs Puquillay por especie", "question": "Comparar tuniche vs puquillay por especie"},
            ],
        }, context)

    shared = {k: v for k, v in A.items() if B.get(k) == v}
    new_context = {**shared, "_compare": {"a": A, "b": B, "la": la, "lb": lb}}
    sa, sb = rf.resumen(A), rf.resumen(B)

    if not sa["bins"] and not sb["bins"]:
        return _reply({"title": f"{la} vs {lb}", "lead": "No encontré recepciones para ninguno de los dos.",
                       "filters": _filter_chips(shared)}, new_context)

    ka, kb = sa["kilos"] or 0, sb["kilos"] or 0
    v = _var(ka, kb)
    # La variación dicha en ambos sentidos, para que la redacción no la invierta
    if ka and kb and ka != kb:
        (mayor, menor), (kmay, kmen) = ((la, lb), (ka, kb)) if ka > kb else ((lb, la), (kb, ka))
        new_context["_compare"]["nota"] = (
            f"{mayor} recibió {_pct(abs(_var(kmay, kmen)))} más kilos que {menor}; "
            f"{menor} recibió {_pct(abs(_var(kmen, kmay)))} menos kilos que {mayor}."
        )
    if ka == kb:
        lead = f"{la} y {lb} recibieron lo mismo: {fmt_int(ka)} kg."
    else:
        mayor, menor = (la, lb) if ka > kb else (lb, la)
        lead = (f"{la} recibió {fmt_int(ka)} kg y {lb} {fmt_int(kb)} kg: "
                f"{mayor} tiene {fmt_int(abs(ka - kb))} kg más que {menor}.")

    stats = [
        {"label": la, "value": f"{fmt_int(ka)} kg"},
        {"label": lb, "value": f"{fmt_int(kb)} kg"},
        {"label": "Diferencia", "value": f"{'+' if ka - kb > 0 else ''}{fmt_int(ka - kb)} kg ({_fmt_var(v)})"},
    ]

    if group:
        ta, tb = rf.agrupado(group, A, 500), rf.agrupado(group, B, 500)
        by_a = {r[0]: r[4] or 0 for r in ta["rows"]}
        by_b = {r[0]: r[4] or 0 for r in tb["rows"]}
        if group == "Fecha":
            keys = sorted(set(by_a) | set(by_b), key=lambda k: k[6:] + k[3:5] + k[:2])
        else:
            keys = sorted(set(by_a) | set(by_b), key=lambda k: -max(by_a.get(k, 0), by_b.get(k, 0)))
        singular = GROUP_NAMES[group][0]
        rows = [[k, by_a.get(k, 0), by_b.get(k, 0), by_a.get(k, 0) - by_b.get(k, 0),
                 _var(by_a.get(k, 0), by_b.get(k, 0))] for k in keys]
        table = {"columns": [singular.capitalize(), f"{la} (kg)", f"{lb} (kg)", "Diferencia", "Var. %"],
                 "rows": rows, "total": len(rows), "tiempo": group == "Fecha",
                 "measures": [f"{la} (kg)", f"{lb} (kg)", "Diferencia", "Var. %"]}
        movers = sorted((r for r in rows if r[3]), key=lambda r: -abs(r[3]))[:3]
        points = [f"{r[0]}: {'+' if r[3] > 0 else ''}{fmt_int(r[3])} kg ({_fmt_var(r[4])})" for r in movers]
        if points:
            points.insert(0, "Mayores diferencias:")
        title = f"{la} vs {lb} por {singular}"
    else:
        def kg_bin(s):
            return (s["kilos"] or 0) / s["bins"] if s["bins"] else 0

        def kg_dia(s):
            return (s["kilos"] or 0) / s["dias"] if s["dias"] else 0

        metrics = [
            ("Kilos", ka, kb),
            ("Bins", sa["bins"], sb["bins"]),
            ("Planillas", sa["planillas"], sb["planillas"]),
            ("Envases", sa["envases"], sb["envases"]),
            ("Kg por bin", round(kg_bin(sa)), round(kg_bin(sb))),
            ("Días con recepción", sa["dias"], sb["dias"]),
            ("Kg por día", round(kg_dia(sa)), round(kg_dia(sb))),
        ]
        rows = [[name, a, b, a - b, _var(a, b)] for name, a, b in metrics]
        table = {"columns": ["Métrica", la, lb, "Diferencia", "Var. %"], "rows": rows, "total": len(rows),
                 "measures": [la, lb, "Diferencia", "Var. %"]}
        points = []
        title = f"{la} vs {lb}"

    options = [g for g in ("Facilitie", "Productor", "Especie", "Variedad", "Fecha")
               if g != group and g not in A and g not in B][:3]
    suggestions = [{"label": f"Por {GROUP_NAMES[g][0]}", "question": f"por {GROUP_NAMES[g][0]}"} for g in options]
    if group:
        suggestions.insert(0, {"label": "Sin desglose", "question": "comparación general"})

    return _reply({
        "title": title,
        "lead": lead,
        "stats": stats,
        "points": points,
        "filters": _filter_chips(shared),
        "suggestions": suggestions,
    }, new_context, table)


# ---------- consulta interpretada por la IA (ver ia.py) ----------
#
# La IA solo propone; aquí se valida todo contra los catálogos y las listas blancas
# antes de consultar. Devolver None hace que responda el motor por reglas.

PLAN_COLUMNS = {
    "facility": "Facilitie", "productor": "Productor", "especie": "Especie", "variedad": "Variedad",
    "transportista": "Transportista", "temporada": "NombreTemporada",
    "grupo_productor": "NombreGrupoProductor", "huerto": "NomPredio", "csg": "CSG",
}
# Columna de la base → nombre del campo en el JSON del modelo
CAMPO_DE_COLUMNA = {**{col: campo for campo, col in PLAN_COLUMNS.items()}, "Lote": "lote", "Semana": "semana"}
PLAN_GROUPS = {
    "facility": "Facilitie", "productor": "Productor", "especie": "Especie", "variedad": "Variedad",
    "transportista": "Transportista", "huerto": "NomPredio", "dia": "Fecha",
    "grupo_productor": "GrupoProductor", "csg": "CSG", "lote": "Lote", "semana": "Semana", "mes": "Mes",
}


def _resolve(value, options) -> str | None:
    """El valor real del catálogo que corresponde a lo que escribió la IA, o None."""
    if not isinstance(value, str) or not value.strip():
        return None
    n = norm(value)
    by_norm = {norm(str(o)): o for o in options or []}
    if n in by_norm:
        return by_norm[n]
    close = difflib.get_close_matches(n, list(by_norm), n=1, cutoff=0.8)
    if close:
        return by_norm[close[0]]
    partial = [o for k, o in by_norm.items() if n in k]
    return partial[0] if len(partial) == 1 else None


def _iso(value) -> str | None:
    try:
        return date.fromisoformat(value.strip()).isoformat() if isinstance(value, str) and value.strip() else None
    except ValueError:
        return None


def _plan_filters(src, cats: dict) -> dict:
    if not isinstance(src, dict):
        return {}
    f: dict = {}
    desde, hasta = _iso(src.get("desde")), _iso(src.get("hasta"))
    if desde and hasta and desde > hasta:
        desde, hasta = hasta, desde
    if desde:
        f["desde"] = desde
    if hasta:
        f["hasta"] = hasta
    for campo, col in PLAN_COLUMNS.items():
        value = _resolve(src.get(campo), cats.get(col))
        if value:
            f[col] = value
    lote = src.get("lote")
    if isinstance(lote, str) and re.fullmatch(r"[A-Za-z]{0,2}\d{3,}", lote.strip()):
        f["Lote"] = lote.strip().upper()
    semana = str(src.get("semana") or "").strip()
    if semana.isdigit() and 1 <= int(semana) <= 53:
        f["Semana"] = int(semana)
    return f


VOLVER_RE = re.compile(r"\b(vuelve|volver|volvamos|repite|repiteme|otra vez|de nuevo|de antes|como antes"
                       r"|(primera|segunda|tercera|anterior) (consulta|pregunta)|(consulta|pregunta) (anterior|inicial|de antes))\b")
pregunta_nueva_re = re.compile(r"\b(sin filtros?|limpia\w*|todo el registro|todas las fechas|desde cero|en general)\b")


def _mencionado(value, t: str) -> bool:
    """¿El texto nombra este valor? Tolera plurales y faltas ("serezas" ≈ CEREZAS)."""
    tokens = re.findall(r"[a-z0-9]+", t)
    words = [w for w in re.findall(r"[a-z0-9]+", norm(str(value))) if len(w) >= 4 and w not in STOP_TOKENS]
    words = words or re.findall(r"[a-z0-9]+", norm(str(value)))
    for w in words:
        if w in tokens or w.rstrip("s") in tokens or difflib.get_close_matches(w, tokens, n=1, cutoff=0.8):
            return True
    return False


def _sin_copias(f: dict, context: dict, t: str) -> None:
    """Quita filtros que el modelo agregó por su cuenta y el usuario no dijo.

    Al ver los filtros anteriores, a veces los repite en una pregunta nueva, o agrega la
    temporada actual sin que se la pidan. Si de verdad continúa la pregunta anterior, esos
    filtros ya vienen en el contexto, así que quitarlos aquí no pierde nada.
    """
    for col in list(f):
        if col in ("desde", "hasta", "Lote", "Semana"):
            continue
        if col == "NombreTemporada":
            if "temporada" not in t and str(f[col]) not in t:
                f.pop(col)
        elif context.get(col) == f[col] and not _mencionado(f[col], t):
            f.pop(col)


def _answer_plan(plan: dict, t: str, context: dict, cats: dict, data_max: date, pregunta: str = "") -> dict | None:
    intent = plan.get("intencion")
    # Pregunta nueva (o "sin filtros"): no arrastra los filtros de la anterior
    reset = plan.get("usa_filtros_anteriores") is False
    own = _plan_filters(plan, cats)
    group = PLAN_GROUPS.get(plan.get("agrupar_por"))
    # Lote y semana escritos con número se leen directo del texto: es más fiable que el modelo
    m = re.search(r"\blote\s+([a-z]{0,2}\d{3,})\b", t)
    if m:
        own["Lote"] = m[1].upper()
    m = re.search(r"\bsemana\s+(\d{1,2})\b", t)
    if m and 1 <= int(m[1]) <= 53:
        own["Semana"] = int(m[1])
        if not parse_dates(t, data_max):
            own.pop("desde", None)
            own.pop("hasta", None)
    # Si el usuario pide volver a una consulta anterior, el modelo repite sus filtros a propósito
    if not VOLVER_RE.search(t):
        _sin_copias(own, context, t)
    # Tres confusiones del modelo que se corrigen con el texto a la vista:
    # - desglosar por grupo productor cuando el usuario no dijo "grupo" ("productores con más kilos")
    if group == "GrupoProductor" and "grupo" not in t:
        group = "Productor"
    # - tomar como comentario un pedido de desglose ("¿y eso por variedad?")
    if intent == "conversar" and re.search(r"\bpor\b", t) and detect_group(t, {}):
        intent, group = "ranking", detect_group(t, {})
    # - buscar una planilla sin número ("muéstrame la planilla"): hay que preguntar cuál
    if intent == "planilla" and not (isinstance(plan.get("planilla"), int) and plan["planilla"] > 0) \
            and not re.search(r"\d", t):
        intent = "aclarar"
    # Redes de seguridad deterministas para dos descuidos ocasionales del modelo:
    # 1) la pregunta trae una fecha clara ("ayer", "en diciembre", "05-12-2025") y no la anotó
    #    o anotó solo un extremo sin que el usuario dijera "desde" o "hasta" ("ayer" → solo hasta),
    #    o la pregunta es simplemente "hoy" / "ayer": en esos casos manda la lectura por reglas
    sin_fechas = "desde" not in own and "hasta" not in own
    un_extremo = ("desde" in own) != ("hasta" in own)
    abierto = re.search(r"\b(desde|hasta|a partir|antes de|despues de|en adelante)\b", t)
    dia_simple = (re.search(r"\b(hoy|ayer)\b", t) and not re.search(r"\d", t)
                  and not re.search(r"\b(" + "|".join(MONTHS) + r"|semana|mes|ano|dias)\b", t))
    if "Semana" not in own and (sin_fechas or (un_extremo and not abierto) or dia_simple):
        dates = parse_dates(t, data_max)
        if dates:
            own.pop("desde", None)
            own.pop("hasta", None)
            own.update({k: v for k, v in zip(("desde", "hasta"), dates) if v})
    # 2) "¿y en enero?", "ahora solo cerezas": por cómo empieza, continúa la pregunta anterior
    if reset and not pregunta_nueva_re.search(t) and re.match(r"(y|ahora|solo|pero|tambien|entonces)\b", t):
        reset = False

    # Ajuste de la tabla anterior: columnas, orden o cantidad de filas, sin volver a consultar.
    # Lo que se lee del texto con reglas manda sobre lo que anotó el modelo
    tabla = context.get("_tabla")
    escrito = _leer_ajuste(t, tabla["columns"]) if tabla else {}
    if intent == "ajustar":
        ajuste = _unir_ajustes(escrito, _ajuste_plan(plan, tabla["columns"])) if tabla else {}
        if _hay_ajuste(ajuste):
            return _ajustar(context, ajuste)
        if own or group:
            intent = "ranking" if group else "resumen"  # nombró un filtro o un desglose: es otra consulta
        elif not tabla:
            return _reply({"title": "No hay una tabla que ajustar",
                           "lead": "Pídeme primero un desglose, por ejemplo «kilos por variedad», y después "
                                   "puedo dejar solo algunas columnas u ordenarla."}, context)
        else:
            return _reply({"title": "¿Qué cambio en la tabla?",
                           "lead": "No reconocí qué cambiar. Las columnas son: " + ", ".join(tabla["columns"]) + ". "
                                   "Puedo dejar solo algunas, quitar otras, ordenarla o dejar las primeras filas."},
                          context)
    elif (_hay_ajuste(escrito) and not own and not detect_group(t, {})
          and intent not in ("comparar", "planilla", "ultima_planilla")):
        return _ajustar(context, escrito)

    # Saludos, "¿qué puedes hacer?" y preguntas fuera de alcance: los redacta la IA a partir de la
    # lista fija de capacidades; si no puede, queda el texto de plantilla
    if intent in ("ayuda", "otro"):
        saluda = bool(re.search(r"^(hola|buenas|buenos dias|hey)\b", t))
        if intent == "otro":
            base = _help("Eso no lo puedo responder", "Solo respondo preguntas sobre la recepción de fruta. Por ejemplo:", context)
        elif saluda:
            base = _help("¡Hola! ¿En qué te ayudo?", "Respondo preguntas sobre la recepción de fruta. Puedo darte:", context)
        else:
            base = _help("Sobre este chat", "Solo tengo datos de la recepción de fruta. Puedo darte:", context)
        if ia.redaccion_activa():
            texto = ia.rechazar(plan) if intent == "otro" else ia.ayudar(plan, saluda)
            if texto and cifras_ok(texto, {"capacidades": ia.CAPACIDADES, "ejemplos": EXAMPLES}):
                a = base["answer"]
                a["lead"] = texto
                a.pop("points", None)  # el texto ya lo explica; quedan los botones de ejemplo
                base["text"] = _to_text(a)
        return base

    # Contrapregunta: a la pregunta le falta algo. Se guarda como pendiente para completarla con la respuesta
    if intent == "aclarar":
        texto = ia.aclarar(plan)
        if not texto or not pregunta:
            return None
        return {"text": texto, "context": {**context, "_pendiente": {"pregunta": pregunta, "aclaracion": texto}}}

    # Comentario o pregunta sobre la respuesta anterior: se contesta en lenguaje natural con esos mismos datos
    if intent == "conversar":
        ultimo = context.get("_ultimo")
        if not ultimo:
            return _help("¡Hola! ¿En qué te ayudo?", "Respondo preguntas sobre la recepción de fruta. Puedo darte:", context)
        datos = _datos_conversar(context, t)
        texto = ia.conversar(plan, datos)
        if not texto:
            return None
        if not cifras_ok(texto, datos):
            log.warning("Conversación descartada (cifras que no están en los datos): %s", texto.replace("\n", " "))
            texto = ("No puedo responder eso con seguridad usando solo los datos de la respuesta anterior. "
                     "Pídemelo como una consulta nueva, por ejemplo con otro desglose, otra fecha u otro filtro.")
        return {"text": texto, "context": context}

    # Comparación, o desglose de la comparación anterior ("¿y eso por variedad?")
    stored = context.get("_compare")
    if intent == "comparar" or (stored and intent == "ranking" and group and not own and not reset):
        a, b = _plan_filters(plan.get("comparar_a"), cats), _plan_filters(plan.get("comparar_b"), cats)
        # Lo dicho fuera de los lados vale para ambos ("cerezas vs ciruelas en diciembre")
        for side in (a, b):
            _sin_copias(side, context, t)
            for k, v in own.items():
                if k in ("desde", "hasta") and ("desde" in side or "hasta" in side):
                    continue
                side.setdefault(k, v)
        split = (a, b) if a and b and a != b else None
        if not split and not (stored and group):
            return None
        # Comparar dos plantas "por planta" no es un desglose: es la misma comparación
        if split and group and (rf.GROUP_COLUMNS[group][0] in a or rf.GROUP_COLUMNS[group][0] in b):
            group = None
            t = re.sub(r"\bpor \w+", " ", t)
        return _compare(t, context, reset, cats, data_max, split=split, group=group)

    filters = {} if reset else {k: v for k, v in context.items() if not k.startswith("_")}
    if "desde" in own or "hasta" in own:
        filters.pop("desde", None)
        filters.pop("hasta", None)
    filters.update(own)

    if intent == "ultima_planilla":
        return _ultima_planilla(context)
    if intent == "planilla":
        numero = plan.get("planilla")
        if not isinstance(numero, int) or numero <= 0:
            return None
        return _planilla_numero(numero, filters, context)

    # "cuánto entregó el productor X" es un total, no un ranking de productores
    if intent != "ranking" or (group and rf.GROUP_COLUMNS[group][0] in own):
        group = None
    top = plan.get("top")
    return _totales(filters, group, top if isinstance(top, int) and 0 < top <= 500 else 50)
