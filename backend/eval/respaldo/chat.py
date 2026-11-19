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

def _datos(out: dict) -> dict:
    """Los datos de una respuesta, compactos: es lo único que la IA puede usar para redactar."""
    a = out.get("answer") or {}
    d = {k: a[k] for k in ("title", "lead", "stats", "details", "points", "filters") if a.get(k)}
    table = out.get("table")
    if table:
        # Cifras ya formateadas (10.771 y 82,1), para que el modelo las copie tal cual
        def fmt(v):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                return v
            return fmt_int(v) if abs(v) >= 1000 or float(v).is_integer() else str(round(v, 1)).replace(".", ",")

        rows = table["rows"][:12]
        d["tabla"] = {"columnas": table["columns"], "filas": [[fmt(v) for v in row] for row in rows],
                      "total_filas": table.get("total", len(table["rows"]))}
        # Suma acumulada de kilos, ya calculada: el modelo se equivoca sumando ("¿cuánto suman los dos primeros?")
        if "Kilos" in table["columns"]:
            i, total, acumulado = table["columns"].index("Kilos"), 0, []
            for row in rows:
                total += row[i] or 0
                acumulado.append(fmt_int(total))
            d["tabla"]["kilos_acumulados_desde_el_primero"] = acumulado
    nota = ((out.get("context") or {}).get("_compare") or {}).get("nota")
    if nota:
        d["nota"] = nota
    return d


def _recordar(out: dict, message: str, context: dict, plan: dict | None = None) -> dict:
    a = out.get("answer") or {}
    con_datos = bool(a.get("stats") or out.get("table"))
    if not con_datos:
        # Ayuda, aclaraciones o conversación: se conserva la última respuesta con datos
        if context.get("_ultimo") and isinstance(out.get("context"), dict):
            out["context"].setdefault("_ultimo", context["_ultimo"])
        return out

    datos = _datos(out)
    if plan and ia.redaccion_activa():
        texto = ia.redactar(plan, datos)
        if texto and cifras_ok(texto, datos):
            a["lead"] = texto
            out["text"] = _to_text(a)
        elif texto:
            log.warning("Redacción descartada (cifras que no están en los datos): %s", texto.replace("\n", " "))
    out["context"] = {**(out.get("context") or {}), "_ultimo": {"pregunta": message, "datos": datos}}
    return out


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
    r"|(planilla|plantilla)\s*\d+|ayuda|dame la ultima planilla guardada"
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

    table = rf.agrupado(group, filters, limit)
    singular, plural = GROUP_NAMES[group]
    n = table["total"]
    rows = table["rows"]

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

    return _reply({
        "title": title,
        "lead": lead,
        "stats": [*stats, {"label": plural.capitalize(), "value": fmt_int(n)}],
        "points": points,
        "filters": chips or [f"Todo el registro ({periodo})"],
        "suggestions": _suggestions(group, filters),
    }, filters, table)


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
                 "rows": rows, "total": len(rows),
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
    _sin_copias(own, context, t)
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
        texto = ia.conversar(plan, ultimo["datos"])
        if not texto:
            return None
        if not cifras_ok(texto, ultimo["datos"]):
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
