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
import threading
import unicodedata
from collections import Counter
from datetime import date, timedelta

from app import dominios, ia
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
    (r"\bgrupos? (?:de )?productor(?:es)?\b|\bpor grupos?\b(?! de variedad)", "GrupoProductor", True),
    (r"\bhuertos\b|\bpor huerto\b", "NomPredio", True),
    (r"\bpor csg\b|\bcsgs\b", "CSG", True),
    (r"\blotes\b|\bpor lote\b", "Lote", True),
    # ("¿cuáles envases trae?" pide el tipo, no la cantidad: es un desglose por envase)
    (r"\bpor (?:tipo de )?envases?\b|\btipos? de envases?\b|\b(?:cual(?:es)?|que) envases?\b|\ben que envases?\b",
     "Envase", True),
    (r"\bpor tipo de fruta\b|\btipos? de fruta\b", "TipoFruta", True),
    (r"\bpor cuartel(?:es)?\b|\bcuarteles\b", "Cuartel", True),
    (r"\bpor grupos? de variedad(?:es)?\b|\bgrupos? de variedad(?:es)?\b", "GrupoVariedad", True),
    (r"\bpor tipo de recepcion\b|\btipos? de recepcion\b", "TipoRecepcion", True),
    (r"\bpor lineas?\b|\blineas de (?:proceso|packing)\b", "Linea", True),
    (r"\bpor calibres?\b|\bcalibres\b|\bcurva de calibres?\b", "Calibre", True),
    (r"\bpor categorias?\b|\bcategorias\b", "Categoria", True),
    (r"\bpor (?:formatos?|embalajes?|tipos? de cajas?)\b|\bformatos\b|\bembalajes\b", "Embalaje", True),
    (r"\bpor (?:tipos? de )?movimientos?\b", "Movimiento", True),
    (r"\bpor bodegas?\b|\bbodegas\b", "Bodega", True),
    (r"\bpor origen(?:es)?\b", "Origen", True),
    (r"\bpor (?:turnos?|jornadas?)\b|\bturnos\b", "Turno", True),
    (r"\bpor tipo de proceso\b|\btipos? de proceso\b", "TipoProceso", True),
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
    "Facilitie": ("planta", "plantas"),
    "Productor": ("productor", "productores"),
    "Especie": ("especie", "especies"),
    "Variedad": ("variedad", "variedades"),
    "Transportista": ("transportista", "transportistas"),
    "NomPredio": ("huerto", "huertos"),
    "Fecha": ("día", "días"),
    "GrupoProductor": ("grupo productor", "grupos productores"),
    "CSG": ("CSG", "CSG"),
    "Lote": ("lote", "lotes"),
    "Envase": ("envase", "envases"),
    "TipoFruta": ("tipo de fruta", "tipos de fruta"),
    "Cuartel": ("cuartel", "cuarteles"),
    "GrupoVariedad": ("grupo de variedad", "grupos de variedad"),
    "TipoRecepcion": ("tipo de recepción", "tipos de recepción"),
    "Linea": ("línea", "líneas"),
    "Calibre": ("calibre", "calibres"),
    "Categoria": ("categoría", "categorías"),
    "Embalaje": ("formato", "formatos"),
    "Movimiento": ("tipo de movimiento", "tipos de movimiento"),
    "Bodega": ("bodega", "bodegas"),
    "Origen": ("origen", "orígenes"),
    "Turno": ("turno", "turnos"),
    "TipoProceso": ("tipo de proceso", "tipos de proceso"),
    "Semana": ("semana", "semanas"),
    "Mes": ("mes", "meses"),
}

# Un ejemplo por tema, para que se vea todo lo que el chat responde y no solo la recepción
EXAMPLES = [
    "¿Cuántos kilos de cerezas se recibieron en diciembre?",
    "Productores con más kilos esta temporada",
    "Kilos procesados por variedad",
    "Cajas embaladas por calibre",
    "Existencia en planta por variedad",
    "Saldo de envases por productor",
]
# Los temas del chat, tal como se nombran en los textos de ayuda
TEMAS = "la recepción, el proceso, el packing, la existencia y los envases de la fruta"


# Dominio de la pregunta en curso (None = recepción). Se fija al empezar cada respuesta; va por hilo
# porque las respuestas en vivo corren cada una en el suyo
_estado = threading.local()


def _dom():
    return getattr(_estado, "dom", None)


# ---------- período por defecto: la temporada actual ----------
#
# Una pregunta sin fecha, semana ni temporada se entiende de la temporada actual, no de todo el
# registro. El histórico se entrega solo si se pide ("todas las temporadas", "histórico"…), y esa
# elección sigue en las preguntas siguientes del mismo chat. La temporada puesta aquí viaja marcada
# en el contexto (`_inferida`) para que la pregunta siguiente no la tome por un filtro que escribió
# el usuario: "¿y en enero de 2026?" no debe cruzarse con ella.

PERIODO = ("desde", "hasta", "NombreTemporada", "!NombreTemporada", "Semana")
# La existencia es la foto de hoy y el saldo de envases se arrastra de una temporada a otra: no se acotan
SIN_TEMPORADA = ("existencia", "envases")
HISTORICO_RE = re.compile(
    r"\b(historic[oa]s?|todas las temporadas|todo el registro|todas las fechas|desde siempre|de siempre"
    r"|desde el (inicio|principio|comienzo)|todos los anos|(anos|temporadas) anteriores|(ambas|las dos) temporadas"
    r"|cada temporada|por temporada|entre temporadas)\b")
TEMPORADA_PREVIA_RE = re.compile(r"\b(temporada|campana) (pasada|anterior)\b|\b(pasada|anterior) (temporada|campana)\b")


def _inferida():
    """La temporada que esta respuesta puso por defecto (None si el período lo dio el usuario)."""
    return getattr(_estado, "inferida", None)


def _historico() -> bool:
    return bool(getattr(_estado, "historico", False))


def _temporada_anterior(cats: dict):
    """La temporada que precede a la actual (los nombres son "2025-2026": ordenan solos)."""
    actual = cats.get("temporada_actual")
    previas = sorted(str(x) for x in cats.get("NombreTemporada") or [] if actual and str(x) < str(actual))
    return previas[-1] if previas else None


def _temporada_por_defecto(filters: dict) -> None:
    """Sin fecha, semana ni temporada, la consulta es de la temporada actual."""
    actual = rf.catalogs().get("temporada_actual")
    dom = _dom()
    _estado.consulto = True  # hubo una consulta nueva: sus filtros reemplazan a los de la respuesta anterior
    # (la semana sola no basta: la 50 existe en todas las temporadas y se sumaban)
    if (not actual or _historico() or getattr(_estado, "sin_defecto", False)
            or any(filters.get(k) for k in PERIODO if k != "Semana") or (dom and dom.clave in SIN_TEMPORADA)):
        if actual and _historico() and not any(filters.get(k) for k in PERIODO) and "historico" not in ia.traza().get("periodo", []):
            ia.anotar("periodo", "historico")
        return
    filters["NombreTemporada"] = actual
    if _inferida() != actual:
        ia.anotar("periodo", "temporada_actual")
    _estado.inferida = actual


def _otros_periodos(base: str) -> list[dict]:
    """Con la temporada puesta por defecto, las dos salidas: la temporada anterior y todo el registro.
    `base` es la consulta dicha en corto ("por variedad", "resumen"); los filtros siguen los del chat."""
    if not _inferida():
        return []
    previa = _temporada_anterior(rf.catalogs())
    out = [{"label": f"Temporada {previa}", "question": f"{base}, temporada {previa}"}] if previa else []
    return [*out, {"label": "Todas las temporadas", "question": f"{base}, todas las temporadas"}]


def _chips_periodo(chips: list, filters: dict, periodo: str) -> list:
    """Las etiquetas de filtros, dejando a la vista cuando la respuesta abarca todo el registro."""
    if not chips:
        return [f"Todo el registro ({periodo})"]
    if _historico() and not any(filters.get(k) for k in PERIODO):
        return [*chips, "Todas las temporadas"]
    return chips


def _col_de_grupo(group):
    """El filtro del chat que corresponde a un desglose (None si el desglose no es un filtro)."""
    return rf.GROUP_COLUMNS.get(group, (None,))[0]


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", text).strip()


# ---------- extracción de fechas ----------

MESES_LARGOS = [m for m in MONTHS if len(m) >= 7]


# Un mes nombrado por su nombre ("en noviembre")
MES_RE = re.compile(r"\b(" + "|".join(MONTHS) + r")\b")


def _anio_del_mes(f: dict, t: str, data_max: date) -> None:
    """Si el modelo puso un mes que la pregunta nombra sin año, pero en otro año que el de la tabla de meses
    (con contexto 8192 a veces elige el noviembre anterior), le corrige el año. Sirve para cada lado de una
    comparación ("noviembre versus octubre"), donde el mes no pasa por la corrección general."""
    desde, hasta = f.get("desde"), f.get("hasta")
    if not desde or re.search(r"\b(19|20)\d{2}\b|\d{1,2}\s*[/-]\s*\d", t):
        return
    nombre = next((n for n, num in MONTHS.items() if num == int(desde[5:7]) and re.search(rf"\b{n}\b", t)), None)
    fechas = parse_dates(nombre, data_max) if nombre else None
    if fechas and fechas[0] and fechas[0][:4] != desde[:4] and fechas[0][5:7] == desde[5:7]:
        ia.anotar("fechas_corregidas", {"modelo": desde, "reglas": fechas[0]})
        f["desde"] = fechas[0]
        if hasta and fechas[1] and hasta[5:7] == fechas[1][5:7]:
            f["hasta"] = fechas[1]

# Abreviaturas de mes que no se confunden con otra palabra ("mar" y "may" quedan fuera: mar, mayor)
MESES_CORTOS = {"ene": "enero", "feb": "febrero", "abr": "abril", "jun": "junio", "jul": "julio", "ago": "agosto",
                "sep": "septiembre", "sept": "septiembre", "oct": "octubre", "nov": "noviembre", "dic": "diciembre"}


def _corregir_meses(t: str) -> str:
    """Arregla los meses largos mal escritos ("disiembre" → "diciembre"). Los cortos no se tocan:
    "mayor" se parece demasiado a "mayo"."""
    def arreglar(m):
        w = m[0]
        if w in MESES_CORTOS:
            return MESES_CORTOS[w]  # "kg cerezas nov"
        if len(w) < 7 or w in MONTHS:
            return w
        cerca = difflib.get_close_matches(w, MESES_LARGOS, n=1, cutoff=0.85)
        return cerca[0] if cerca else w
    return re.sub(r"[a-z]+", arreglar, t)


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


ESPECIE_EN_INGLES = [(r"\bcherr(y|ies)\b", "cerezas"), (r"\bplums?\b", "ciruelas"), (r"\bnectarines?\b", "nectarines"),
                     (r"\bpeach(es)?\b", "duraznos"), (r"\bapricots?\b", "damascos")]


def find_entities(t: str, cats: dict) -> dict:
    found: dict = {}
    work = t

    # 1) Nombres completos (el más largo primero)
    candidates = sorted(
        ((col, v, norm(v)) for col in rf.FILTER_COLUMNS if col not in rf.SPECIAL_COLUMNS for v in cats.get(col, [])),
        key=lambda c: -len(c[2]),
    )
    for col, value, n in candidates:
        if col in found or len(n) < 4:
            continue
        singular = n[:-1] if n.endswith("s") and len(n) > 4 else n
        if _phrase_in(n, work) or (" " not in n and _phrase_in(singular, work)):
            found[col] = value
            work = re.sub(re.escape(singular) + r"s?", " ", work)

    # 1b) La especie en inglés ("how many kilos of cherries"): el catálogo está en español
    if "Especie" not in found:
        for patron, especie in ESPECIE_EN_INGLES:
            valor = next((e for e in cats.get("Especie") or [] if norm(e) == especie), None)
            if valor and re.search(patron, work):
                found["Especie"] = valor
                break

    # 1c) La especie mal escrita ("serezas", "cerezaz"): el catálogo de especies es corto y sus nombres
    # se parecen poco entre sí, así que se acepta el parecido. Otra fruta bien escrita ("peras") no cuenta.
    if "Especie" not in found:
        especies = {norm(e): e for e in cats.get("Especie") or []}
        for w in re.findall(r"[a-z]{5,}", work):
            if w.rstrip("s") in FRUTAS or w.rstrip("es") in FRUTAS:
                continue
            cerca = difflib.get_close_matches(w, [e for e in especies if abs(len(e) - len(w)) <= 1], n=1, cutoff=0.8)
            if cerca:
                found["Especie"] = especies[cerca[0]]
                work = re.sub(rf"\b{w}\b", " ", work)
                break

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
        # Mismo nombre en ambos ("persica"): a secas es el productor; la planta solo si «planta», «packing»,
        # «central» o «frigorífico» va pegado al nombre ("planta persica", "la planta de persica" → PACKING
        # PERSICA). "las cerezas de persica por planta" es el productor, desglosado por planta.
        compartidas = {w for v in partial["Facilitie"] for w in re.findall(r"[a-z0-9]+", norm(v))} & \
                      {w for v in partial["Productor"] for w in re.findall(r"[a-z0-9]+", norm(v))} & tokens
        if any(re.search(rf"\b(planta|packing|central|facility|frigorifico)\s+(?:de\s+(?:la\s+)?)?{re.escape(w)}\b", t)
               for w in compartidas):
            partial.pop("Productor")
        else:
            partial.pop("Facilitie")
    for col, values in partial.items():
        if len(values) == 1:
            found[col] = values.pop()

    # "la temporada pasada" es la anterior a la actual; se lee aquí para no depender del modelo
    if TEMPORADA_PREVIA_RE.search(t) and "NombreTemporada" not in found and _temporada_anterior(cats):
        found["NombreTemporada"] = _temporada_anterior(cats)
    if re.search(r"\b(temporada actual|esta temporada|la temporada)\b", t) and "NombreTemporada" not in found:
        found["NombreTemporada"] = cats.get("temporada_actual")
    found.update(_entidades_especiales(t, cats, found))
    return found


# Palabras que no distinguen un envase de otro
ENVASE_GENERICAS = {"plastico", "plastica", "generico", "generica", "envase"}


def _entidades_especiales(t: str, cats: dict, found: dict) -> dict:
    """Campos de la recepción que el modelo no conoce y cuyos valores no se escriben tal cual:
    tipo de envase ("totes"), tipo de fruta ("comercial"), cuartel, grupo de variedad y traslados."""
    out: dict = {}
    tokens = set(re.findall(r"[a-z0-9]+", t))

    # Envase: "TOPL0001 TOTE PLASTICO GENERICO" se nombra como "totes"; vale la palabra propia de cada uno
    envases = cats.get("Envase") or []
    palabras = {v: {w for w in re.findall(r"[a-z]+", norm(v)) if len(w) >= 4 and w not in ENVASE_GENERICAS}
                for v in envases}
    for v, propias in palabras.items():
        unicas = {w for w in propias if not any(w in otras for o, otras in palabras.items() if o != v)}
        if any(w in tokens or w + "s" in tokens for w in unicas):
            out["Envase"] = v
            break

    # Tipo de fruta: "fruta comercial", "de exportación"
    for v in cats.get("TipoFruta") or []:
        n = norm(v)
        if re.search(r"\b(fruta|tipo|kilos|bins|envases)( de)? " + re.escape(n) + r"\b|\b(de|para) " + re.escape(n) + r"\b", t):
            out["TipoFruta"] = v
            break

    # Cuartel: solo después de la palabra "cuartel" (sus nombres repiten los de las variedades)
    m = re.search(r"\bcuartel\s+(.+)", t)
    if m:
        resto = m[1]
        for v in sorted(cats.get("NomCuartel") or [], key=lambda x: -len(norm(x))):
            n = norm(v).strip(" .")
            if resto.startswith(n) and (len(resto) == len(n) or not resto[len(n)].isalnum()):
                out["NomCuartel"] = v
                # El nombre del cuartel trae el de la variedad: ese no es un filtro aparte
                if found.get("Variedad") and norm(found["Variedad"]) in n:
                    found.pop("Variedad")
                break

    # Grupo de variedad: solo los que no se llaman igual que una especie ("duraznos blancos", "cerezas bicolor")
    # (en singular o plural: el grupo "DAMASCO" es la especie "DAMASCOS"; si no, "duraznos y damascos"
    # quedaba filtrado además por el grupo DAMASCO y solo contaba los damascos)
    def singular(s: str) -> str:
        return " ".join(w[:-1] if w.endswith("s") and len(w) > 3 else w for w in s.split())

    especies = {singular(norm(e)) for e in cats.get("Especie") or []}
    for v in sorted(cats.get("NomGrupoVariedad") or [], key=lambda x: -len(norm(x))):
        n = norm(v)
        if singular(n) not in especies and _phrase_in(n, t):
            out["NomGrupoVariedad"] = v
            # "cerezas bicolor" no es además la especie cerezas
            if found.get("Especie") and norm(found["Especie"]) in n:
                found.pop("Especie")
            break

    # Traslados entre plantas
    if re.search(r"\btraslad\w+", t):
        traslado = next((v for v in cats.get("TipoRecepcion") or [] if "traslad" in norm(v)), None)
        if traslado:
            out["TipoRecepcion"] = traslado
    dom = _dom()
    if dom and "Calibre" in dom.columnas:
        m = re.search(r"\bcalibres?\s+([a-z0-9]{1,5})\b", t)
        calibre = next((c for c in cats.get("Calibre") or [] if m and norm(str(c)) == m[1]), None)
        if calibre:
            out["Calibre"] = calibre
        m = re.search(r"\bcat(?:egoria)?\s*([12])\b", t)
        categoria = next((c for c in cats.get("Categoria") or [] if m and norm(str(c)).endswith(m[1])), None)
        if categoria:
            out["Categoria"] = categoria
    # Fuera de la recepción solo valen los campos que el dominio tiene: en proceso, "cajas" son las
    # cajas producidas (no el envase caja plástica) y "de exportación" es una medida (no un tipo de fruta)
    if _dom():
        out = {col: v for col, v in out.items() if col in _dom().columnas}
    return out


KILOS_POR_ENVASE_RE = re.compile(r"\b(kilos?|kg|peso|promedio) por envases?\b")
COLUMNA_PEDIDA_RE = re.compile(r"\b(agreg\w+|anad\w+|inclu[iy]\w*|orden\w*|columnas?|solo|quit\w+|sac\w+|mas|mayor(es)?|menos|menor(es)?)\b")


def detect_group(t: str, entities: dict) -> str | None:
    hits = []
    for pattern, group, strong in GROUP_KEYWORDS:
        m = re.search(pattern, t)
        if not m:
            continue
        # "productor X" con nombre reconocido es un filtro, no una agrupación
        if not strong and group in entities:
            continue
        # "agrega los kilos por envase" o "¿cuál tiene más kilos por envase?" piden la columna calculada
        if group == "Envase" and KILOS_POR_ENVASE_RE.search(t) and COLUMNA_PEDIDA_RE.search(t):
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
    names = {"Facilitie": "Planta", "Productor": "Productor", "Especie": "Especie", "Variedad": "Variedad",
             "NombreTemporada": "Temporada", "Transportista": "Transportista",
             "NombreGrupoProductor": "Grupo", "NomPredio": "Huerto", "CSG": "CSG", "Lote": "Lote", "Semana": "Semana",
             "Envase": "Envase", "TipoFruta": "Tipo de fruta", "NomCuartel": "Cuartel",
             "NomGrupoVariedad": "Grupo de variedad", "TipoRecepcion": "Tipo de recepción"}
    propios = [c for c in dominios.FILTROS_PROPIOS if _dom() and c in _dom().columnas]
    names.update(dominios.FILTROS_PROPIOS)
    for col in [*rf.FILTER_COLUMNS, *propios]:
        if col == "NombreTemporada" and filters.get(col) and filters[col] == _inferida():
            chips.append(f"Temporada actual: {filters[col]}")  # la puso el chat, no el usuario
        elif filters.get(col):
            chips.append(f"{names[col]}: {_lista_es(_varios(filters[col]), 20)}")
        if filters.get("!" + col):
            chips.append(f"{names[col]}: todo menos {' ni '.join(map(str, _varios(filters['!' + col])))}")
    return chips


def _varios(valor) -> list:
    return list(valor) if isinstance(valor, (list, tuple)) else [valor]


def _suggestions(group: str | None, filters: dict) -> list[dict]:
    # No sugiere desglosar por lo que ya está agrupado o filtrado
    inferida = _inferida()
    options = [g for g in ("Facilitie", "Productor", "Especie", "Variedad", "Fecha")
               if g != group and g not in filters][:2 if inferida else 3]
    out = [{"label": f"Por {GROUP_NAMES[g][0]}", "question": f"por {GROUP_NAMES[g][0]}"} for g in options]
    # La temporada que puso el chat no es un filtro que se pueda quitar: para salir de ella van sus dos botones
    if any(k for k in filters if not (k == "NombreTemporada" and inferida)):
        out.append({"label": "Quitar filtros", "question": "sin filtros, resumen"})
    return [*out, *_otros_periodos(f"por {GROUP_NAMES[group][0]}" if group else "resumen")]


def _charla(titulo: str, texto: str, context: dict) -> dict:
    """Conversación (saludo, ayuda, algo fuera de tema): se responde como en cualquier chat, solo con texto.
    Las tarjetas, cifras, tablas y gráficos quedan para cuando se piden datos. El título no se muestra:
    queda en el historial para que Administración distinga un saludo de una pregunta sin respuesta."""
    return {"text": texto, "titulo": titulo, "context": context}


SALUDO = ("¡Hola! ¿En qué te ayudo? Puedo responderte sobre {temas}. Por ejemplo, pregúntame "
          "«kilos de cerezas esta semana» o «productores con más kilos».")
SOBRE_EL_CHAT = ("Tengo datos de {temas}. Por ejemplo, puedo darte:\n"
                 "- Kilos, bins y planillas recibidos, por fechas, planta, especie, variedad o productor.\n"
                 "- Rankings por planta, productor, especie, variedad, transportista o día, y gráficos si los pides.\n"
                 "- El detalle de una planilla o de un lote: guía SII, CSG, patente, hora de llegada.\n"
                 "- Proceso, packing, existencia en planta y saldo de envases.\n\n"
                 "Si no indicas fechas, las cifras son de la temporada actual.")
FUERA_DE_TEMA = ("Eso no lo puedo responder: solo tengo datos de {temas}. Si necesitas otra cosa, puedes "
                 "dejarle un feedback a Tuniche desde el menú.")
NO_ENTENDI = ("No te entendí bien. ¿Me lo dices de otra forma? Por ejemplo: «kilos de cerezas esta semana» o "
              "«detalle de la planilla 716».")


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


def answer(message: str, context: dict | None, origen: str = "") -> dict:
    """Responde un mensaje. Si trae varias consultas ("kilos de cerezas y además el top 5 de
    productores"), responde cada una en orden: la última es la respuesta y las anteriores van en `antes`."""
    partes = _partir(message, context or {})
    if len(partes) <= 1:
        return _con_grafico(message, _answer_una(message, context, origen))
    antes: list = []
    ctx = context
    out: dict = {}
    for i, parte in enumerate(partes):
        out = _answer_una(parte, ctx, origen)
        ctx = out.get("context") or {}
        if i == len(partes) - 1 or ctx.get("_pendiente"):
            break  # una contrapregunta corta la cadena: lo que sigue depende de su respuesta
        previa = {k: v for k, v in out.items() if k != "context"}
        antes.append(previa)
        ia.emitir("parte", respuesta=previa)
    out["antes"] = antes
    return _con_grafico(parte, out)


# ---------- gráficos ----------

# "hazme un gráfico…", "en barras", "visualízalo". ("líneas de proceso" es un desglose, no un gráfico de líneas)
GRAFICO_RE = re.compile(r"\bgrafic\w*|\bvisualiz\w*|\bdiagrama\w*|\bchart\b|\bplot\b|\btortas?\b"
                        r"|\b(en|de|con|como) (un |una )?(barras?|torta|pie|dona|columnas|curva)\b"
                        r"|\b(en|de|con|como) (un |una )?(grafico de )?lineas?\b(?! de (proceso|packing))")
TORTA_RE = re.compile(r"\b(torta|pie|dona|circular|pastel|queso)\b")
COLUMNAS_TIEMPO = {"Fecha", "Día", "Dia", "Semana", "Mes"}


def _con_grafico(message: str, out: dict) -> dict:
    """Si se pidió un gráfico, marca la tabla para que la app la dibuje (table.chart); si no hay un desglose que
    dibujar, lo dice. El gráfico sale de la misma tabla: no hay consulta nueva ni cifras distintas."""
    t = norm(message)
    a = out.get("answer")
    if not GRAFICO_RE.search(t) or not isinstance(a, dict):
        return out
    tabla = out.get("table") or {}
    cols, filas, medidas = tabla.get("columns") or [], tabla.get("rows") or [], tabla.get("measures") or []
    aviso = None
    if cols and cols[0] == "Métrica" and len(cols) >= 3:
        # Comparación: la medida pedida para los dos lados
        medida = next((m for m in ("Bins", "Planillas", "Envases", "Cajas") if m.lower() in t
                       and any(f and f[0] == m for f in filas)), "Kilos")
        tabla["chart"] = {"tipo": "torta" if TORTA_RE.search(t) else "comparar", "medida": medida}
    elif len(cols) >= 4 and cols[3] == "Diferencia" and filas:
        # Comparación desglosada ("cerezas vs ciruelas por productor"): dos barras por fila, una por lado
        tabla["chart"] = {"tipo": "pares", "medida": cols[1]}
    elif len(filas) < 2 or not medidas:
        aviso = ("No hay un desglose que graficar: es un solo valor. Pide uno, por ejemplo "
                 "«gráfico de kilos por especie» o «gráfico de kilos por día».")
    else:
        medida = next((m for m in medidas if m.lower() in t and m != "% Kilos"), None) \
            or ("Kilos" if "Kilos" in medidas else medidas[0])
        if tabla.get("anidada"):
            tipo = "multiples"
        elif cols[0] in COLUMNAS_TIEMPO and not re.search(r"\bbarras?\b", t):
            tipo = "linea"
        else:
            tipo = "barras"
        # Torta, si la pidió: una por grupo en el ranking anidado. Hasta 8 porciones (los 8 colores que se
        # distinguen entre sí, también con daltonismo); si hay más, las 7 mayores y el resto junto en "Otros"
        if TORTA_RE.search(t):
            tipo = "tortas" if tipo == "multiples" else "torta"
            por_torta = max(Counter(str(f[0]) for f in filas).values()) if tipo == "tortas" else len(filas)
            if por_torta > 8:
                aviso = (f"En la torta van las 7 porciones mayores y el resto junto en «Otros»: con más de 8 colores "
                         f"las porciones no se distinguen. La tabla tiene el detalle completo.")
        tabla["chart"] = {"tipo": tipo, "medida": medida}
    if aviso:
        a["points"] = [aviso, *(a.get("points") or [])]
        out["text"] = _to_text(a)
    return out


# ---------- varias consultas en un mensaje ----------

# Solo separadores fuertes: un "y" suelto no separa ("cerezas y ciruelas" es una sola consulta)
PARTIR_RE = re.compile(
    r"\s*;\s*|\?+\s*¿?\s*(?=\S)"
    r"|,?\s+y\s+(?:adem[aá]s|tambi[eé]n|despu[eé]s|luego|aparte)\s*,?\s+(?:de\s+eso\s*,?\s+)?"
    r"|[,.]?\s+(?:adem[aá]s|aparte\s+de\s+eso|por\s+otro\s+lado)\s*,?\s+", re.IGNORECASE)
CONSULTA_RE = re.compile(r"\b(kilos?|kg|cuant\w*|total\w*|resumen|bins?|envases?|recib\w*|recepcion\w*|planillas?"
                         r"|proces\w+|rendimiento|cajas|mermas?|desechos?|existencias?|stock|pallets?|calibres?|saldos?"
                         r"|plantillas?|top|ranking|compar\w*|versus|vs)\b")
MAX_PARTES = 3


def _parece_consulta(t: str, cats: dict, data_max: date) -> bool:
    return bool(CONSULTA_RE.search(t) or PANORAMA_RE.search(t) or detect_group(t, {})
                or find_entities(t, cats) or parse_dates(t, data_max))


def _partir(message: str, context: dict) -> list[str]:
    """Las consultas que trae el mensaje. Se separa solo si cada trozo se entiende como consulta;
    ante la duda, el mensaje va entero."""
    if context.get("_pendiente") or not PARTIR_RE.search(message):
        return [message]
    trozos = [p.strip(" ¿?¡!.,") for p in PARTIR_RE.split(message)]
    trozos = [p for p in trozos if p]
    if not 2 <= len(trozos) <= MAX_PARTES:
        return [message]
    cats = rf.catalogs()
    data_max = date.fromisoformat(rf.rango()["max"])
    t = _corregir_meses(norm(message))
    # Un ajuste de la tabla anterior con varias instrucciones es un solo pedido
    tabla = context.get("_tabla")
    if tabla and _hay_ajuste(_leer_ajuste(t, tabla)) and not find_entities(t, cats) and not detect_group(t, {}):
        return [message]
    if not all(_parece_consulta(_corregir_meses(norm(p)), cats, data_max) for p in trozos):
        return [message]
    return trozos


MAX_CONSULTAS = 5


def _consultas_del_plan(plan: dict, mensaje: str) -> list[str]:
    """Las consultas que la IA separó de un pedido múltiple, validadas: sin vacías ni repetidas, máximo 5."""
    crudas = plan.get("consultas")
    if not isinstance(crudas, list):
        return []
    vistas, out = set(), []
    for c in crudas:
        c = str(c or "").strip()
        clave = norm(c)
        if not clave or len(c) > 200 or clave in vistas or clave == norm(mensaje):
            continue
        vistas.add(clave)
        out.append(c)
    if len(out) > MAX_CONSULTAS:
        log.info("Pedido múltiple con %s consultas: se responden las primeras %s", len(out), MAX_CONSULTAS)
        ia.anotar("consultas_ia_recortadas", out[MAX_CONSULTAS:])
        out = out[:MAX_CONSULTAS]
    if len(out) < 2:
        return []   # una sola consulta no es un pedido múltiple
    ia.anotar("consultas_ia", out)
    return out


# Señales de que un mensaje pide varias cosas: ahí, si la IA no lo separó en su plan, se le pide una segunda
# mirada enfocada (la decisión sigue siendo suya)
VARIAS_RE = re.compile(r"\by (otro|otra|otros|otras)\b|\b(reporte|informe)\b|\btotal\b[^.]*\bpor\b")


GRUPO_NOMBRADO_RE = re.compile(r"\b(productor|variedad|planta|especie|transportista|huerto|predio|lote|calibre|cuartel)"
                               r"(?:es|s)?\b")


def _parece_varias(t: str, context: dict) -> bool:
    if VARIAS_RE.search(t) or len(re.findall(r"\bpor\s+(?!ciento|favor|ultimo|ultima|ejemplo|eso|lo menos|fin)\w+", t)) >= 2:
        return True
    # Nombra dos o más tipos de desglose («el top 3 de transportistas… y la variedad con más kilos»)
    if len({m.group(1) for m in GRUPO_NOMBRADO_RE.finditer(t)}) >= 2:
        return True
    return bool((context.get("_pedido") or {}).get("consultas")) and bool(re.search(r"\b(igual|tambien|mismo)\b", t))


# Cómo nombró el período el usuario: si una consulta separada lo perdió, se le agrega tal cual
PERIODO_DICHO_RE = re.compile(
    r"\b(la semana pasada|esta semana|anteayer|ayer|hoy|este mes|el mes pasado|esta temporada|la temporada pasada"
    r"|(?:en|de) (?:" + "|".join(MONTHS) + r")(?: de 20\d{2})?"
    r"|del \d{1,2} al \d{1,2}(?: de (?:" + "|".join(MONTHS) + r"))?"
    r"|desde [^,.;:]{3,40}? hasta [^,.;:]{3,40})\b")


def _con_periodo(consulta: str, t: str) -> str:
    """«kilos por planta» de un «reporte de la semana pasada» → «kilos por planta la semana pasada»."""
    dicho = PERIODO_DICHO_RE.search(t)
    if not dicho or _habla_de_fechas(norm(consulta)) or re.search(r"\btemporada\b", norm(consulta)):
        return consulta
    ia.anotar("consulta_con_periodo", {"consulta": consulta, "periodo": dicho.group(0)})
    return f"{consulta.rstrip(' .?')} {dicho.group(0)}"


def _varias_consultas(consultas: list[str], contexto: dict, origen: str, mensaje: str,
                      permitidos: dict | None = None) -> dict:
    """Responde cada consulta de un pedido múltiple como una respuesta aparte (la última es la respuesta y
    las anteriores van en `antes`, igual que cuando el mensaje trae «y además»). Cada una parte del contexto
    del chat, no de la anterior: así un filtro de una no se cuela en la otra."""
    antes, out = [], {}
    _estado.dividiendo = True
    _estado.permitidos = permitidos
    try:
        for i, consulta in enumerate(consultas):
            out = _con_grafico(consulta, _answer_una(consulta, dict(contexto), origen))
            if i < len(consultas) - 1:
                previa = {k: v for k, v in out.items() if k != "context"}
                antes.append(previa)
                ia.emitir("parte", respuesta=previa)
    finally:
        _estado.dividiendo = False
        _estado.permitidos = None
    out["antes"] = antes
    ctx = out.get("context")
    if isinstance(ctx, dict):
        ctx["_pedido"] = {"mensaje": mensaje, "consultas": consultas}   # para «lo mismo de esta semana»
    return out


def _answer_una(message: str, context: dict | None, origen: str = "") -> dict:
    """Entiende la pregunta (con la IA local si está activa; si no, por reglas) y responde con datos."""
    contexto_original = dict(context or {})   # cada consulta de un pedido múltiple parte de aquí
    t = _corregir_meses(norm(message))
    context = {k: v for k, v in (context or {}).items() if v}
    cats_modelo = rf.catalogs()
    r = rf.rango()
    data_max = date.fromisoformat(r["max"])

    # Agradecimientos y despedidas: respuesta corta, sin consultar nada
    # Charla corta ("gracias", "chao", "¿cómo estás?"): la escribe la IA (más abajo, con su plan); la frase
    # de reglas es el respaldo cuando la IA no está disponible o escribe algo que no sirve
    charla = _charla_corta(t)
    if charla and not ia.activo():
        return {**_charla("Conversación", charla, context), "motor": "reglas"}

    # La temporada que el chat puso por defecto en la respuesta anterior no es un filtro del usuario:
    # se saca antes de leer la pregunta y, si esta tampoco trae período, se vuelve a poner al consultar
    _estado.inferida = None
    _estado.sin_defecto = _estado.consulto = False
    _estado.previa = context.pop("NombreTemporada", None) if context.pop("_inferida", None) else None

    # Si el chat había hecho una contrapregunta, este mensaje es su respuesta: se junta con la
    # pregunta original para leer de ahí nombres, fechas, lote y semana
    pendiente = context.get("_pendiente") or {}
    # Solo un clic en un botón de sugerencia va directo por reglas; lo que la persona escribe lo interpreta la IA
    # aunque diga lo mismo que un botón («¿y por productor?» escrito a mano)
    es_atajo = ATAJO_RE.fullmatch(t.strip(" ?¿!.")) and not pendiente and origen == "sugerida"
    if pendiente.get("pregunta"):
        t = norm(f"{pendiente['pregunta']} {message}")
    # Todo el registro solo si se pide. Sigue en las preguntas que continúan la anterior ("¿y por variedad?");
    # una que se entiende sola ("kilos de ciruelas por productor") vuelve a la temporada actual
    _estado.historico = bool(HISTORICO_RE.search(t) or (context.get("_historico") and not CONSULTA_RE.search(t)))

    # De qué datos habla la pregunta: recepción, o uno de los otros dominios (proceso…)
    dom = dominios.detectar(t, context)
    propio = dominios.GRUPOS_PROPIOS.get(detect_group(t, {}))
    if propio:
        dom = dominios.DOMINIOS[propio]  # "por línea" solo existe en proceso
    _estado.dom = dom
    # Los nombres del dominio se suman para reconocerlos; el modelo sigue viendo los de recepción
    cats = dominios.catalogos(dom)

    # Dejar feedback a Tuniche (una solicitud, una observación) no es una consulta: la app abre el formulario
    pedido = SOLICITUD_RE.search(t)
    if pedido and not pendiente:
        resto = message[pedido.end():].strip(" :,.;-") if len(norm(message)) == len(message) else ""
        return _marcar({"text": SOLICITUD, "context": context, "motor": "reglas",
                        "solicitud": {"texto": resto if len(resto) >= 8 else "",
                                      "tipo": ("observacion" if re.search(r"observ|reclam", t) else
                                               "sugerencia" if "sugerencia" in t else "solicitud")}})
    # Clientes, etiquetas, naves, notas de venta y órdenes de embarque no se muestran por este canal
    if RESTRINGIDO_RE.search(t):
        return _marcar({"text": RESTRINGIDO, "context": {k: v for k, v in context.items() if k != "_pendiente"},
                        "motor": "reglas"})
    # Algo que no está en los datos (manzanas, mañana, un productor o una planta que no existen, otra
    # temporada): se dice, en vez de dejarlo fuera y responder el total de todo lo demás
    no_hay = _no_existe(t, cats, data_max)
    if no_hay:
        return _marcar({**_reply(no_hay, {k: v for k, v in context.items() if k != "_pendiente"}), "motor": "reglas"})
    # Un dato puntual ("¿cuál es la guía SII del lote 3947?"): se responde solo ese dato, en una frase. Antes
    # el modelo no tenía cómo y pedía aclaración en bucle, o daba un resumen de kilos y decía que no estaba.
    # "¿y el último?" sin IA disponible: se responde desde la tabla (con IA, la responde ella; ver _answer_plan)
    posicion = None if pendiente or ia.activo() else _posicion_en_tabla(t, context)
    if posicion:
        return _marcar({"text": posicion["texto"], "context": context, "motor": "reglas"})
    if not dom:
        puntual = _metrica_puntual(t, context, cats, data_max)
        context.pop("_medida", None)  # el "¿y por bin?" vale solo justo después de una medida
        puntual = puntual or _dato_puntual(t, context, cats, data_max) or _ranking_anidado(t, cats, data_max)
        if puntual:
            return _marcar({**puntual, "motor": "reglas"})
    # Avance de la fruta (recibido, procesado y lo que queda): junta tres dominios, se arma por reglas
    if AVANCE_RE.search(t) and not (dom and dom.clave == "envases"):
        _estado.dom = None
        cats = rf.catalogs()
        ia.emitir("estado", paso="consultando")
        out = _avance(t, context, cats, data_max)
        out["motor"] = "reglas"
        return _marcar(_recordar(out, message, context))

    # Los botones de la app envían frases fijas que las reglas resuelven al instante
    plan = ia.interpretar(message, context, cats_modelo, r) if ia.activo() and not es_atajo else None
    context.pop("_pendiente", None)
    ia.emitir("estado", paso="consultando")
    if plan and charla:
        texto = ia.charlar(plan) if ia.redaccion_activa() else None
        if texto and (OTRO_ALFABETO_RE.search(texto) or re.search(r"\d", texto) or len(texto) > 300):
            log.warning("Charla descartada: %s", texto.replace("\n", " ")[:200])
            ia.anotar("redaccion_descartada", texto[:400])
            texto = None
        if not texto:
            ia.anotar("respaldo_reglas", "charla")
        return _marcar({**_charla("Conversación", texto or charla, context), "motor": "ia"})
    if charla:  # la IA no respondió: frase de reglas
        return _marcar({**_charla("Conversación", charla, context), "motor": "reglas"})
    # Pedido múltiple («reporte de cerezas por variedad, por productor y por planta»): la IA lo separó en
    # consultas completas; cada una se responde aparte, con su propia interpretación
    consultas = _consultas_del_plan(plan, message) if plan and not getattr(_estado, "dividiendo", False) else []
    pedido_nuevo = bool(plan) and plan.get("usa_filtros_anteriores") is False
    if plan and not consultas and not getattr(_estado, "dividiendo", False) and _parece_varias(t, context) \
            and plan.get("intencion") not in ("comparar", "ayuda", "otro", "aclarar", "planilla", "ultima_planilla"):
        consultas = _consultas_del_plan({"consultas": ia.separar(plan)}, message)
    if len(consultas) > 1:
        consultas = [_con_periodo(c, t) for c in consultas]
        base = {k: v for k, v in contexto_original.items() if k.startswith("_")} if pedido_nuevo else contexto_original
        permitidos = None
        if pedido_nuevo:
            permitidos = {**find_entities(t, cats), **_plan_filters(plan, cats)}
        return _varias_consultas(consultas, base, origen, message, permitidos)
    if plan:
        # Tras una contrapregunta no se vuelve a preguntar: se consulta con lo que haya
        if pendiente and plan.get("intencion") == "aclarar":
            plan["intencion"] = "resumen"
        try:
            out = _answer_plan(plan, t, context, cats, data_max, message)
        except Exception as err:
            log.exception("Falló la consulta interpretada por la IA; se responde por reglas")
            ia.anotar("ia_fallo", f"consulta: {type(err).__name__}: {err}"[:300])
            out = None
        if out:
            out["motor"] = "ia"
            if ACCESO_RE.search(t) and out.get("answer"):
                a = out["answer"]
                a["points"] = [ACCESO_NOTA, *(a.get("points") or [])]
                out["text"] = _to_text(a)
            # "kilos y guía del lote 3947": además de las cifras, el dato que también pidió
            _sumar_dato(t, out)
            return _marcar(_recordar(out, message, context, plan))

    out = _answer_reglas(t, context, cats, data_max)
    out["motor"] = "reglas"
    return _marcar(_recordar(out, message, context))


def _marcar(out: dict) -> dict:
    """Deja anotado en el chat de qué dominio fue la respuesta, para que la pregunta siguiente lo siga."""
    ctx, dom = out.get("context"), _dom()
    if isinstance(ctx, dict):
        if dom:
            ctx["_dominio"] = dom.clave
        else:
            ctx.pop("_dominio", None)
        # El período: si la temporada la puso el chat, va marcada; si no hubo consulta nueva (ayuda,
        # comentario, ajuste de la tabla), los filtros siguen como los dejó la respuesta anterior
        previa = getattr(_estado, "previa", None)
        con_periodo = any(ctx.get(k) for k in PERIODO)
        if _inferida() and ctx.get("NombreTemporada") == _inferida():
            ctx["_inferida"] = True
        else:
            ctx.pop("_inferida", None)
            if previa and not con_periodo and not getattr(_estado, "consulto", False):
                ctx["NombreTemporada"] = previa
                ctx["_inferida"] = con_periodo = True
        if _historico() and not con_periodo:
            ctx["_historico"] = True
        else:
            ctx.pop("_historico", None)
    return out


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
    # Cada dominio dice cómo nombrar sus cifras: sin esto el modelo habla de "kilos procesados" en packing
    if _dom() and _dom().textos.get("redaccion"):
        d["como_decirlo"] = _dom().textos["redaccion"]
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
    # Lo mismo para la participación ("los tres primeros suman el 81,6 %"): el modelo no debe calcularla
    porcentaje = next((c for c in columns if str(c).startswith("% ") and str(c)[2:] in columns), None)
    if porcentaje and indices is None:
        i, suma, acumulado = columns.index(porcentaje), 0.0, []
        for row in primeras:
            suma += row[i] or 0
            acumulado.append(str(round(suma, 1)).replace(".", ",") + "%")
        tabla["porcentaje_acumulado_desde_el_primero"] = acumulado
        principal = porcentaje[2:]
        if principal != "Kilos":
            i, suma, acumulado = columns.index(principal), 0, []
            for row in primeras:
                suma += row[i] or 0
                acumulado.append(fmt_int(suma))
            tabla[f"{norm(principal).replace(' ', '_')}_acumulados_desde_el_primero"] = acumulado
    return tabla


def _recordar(out: dict, message: str, context: dict, plan: dict | None = None) -> dict:
    a = out.get("answer") or {}
    completa = out.pop("_tabla_completa", None)
    es_ajuste = out.pop("_ajuste", False)
    es_panorama = out.pop("_panorama", False)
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
            "ocultas": base.get("ocultas") or [],
        }
        # "kilos por variedad, solo con kilos y bins" o "los que menos entregaron": la consulta nueva
        # ya trae un ajuste de columnas u orden
        # ("menos" no pide orden si en esta consulta se usó para excluir: "todo menos cerezas")
        ajuste = _leer_ajuste(norm(message), tabla, consulta_nueva=True,
                              menos_excluye=any(k.startswith("!") for k in ctx)) if completa and not es_panorama else {}
        if ajuste.get("filtro") and not _filtrar(tabla["rows"], tabla["columns"], ajuste["filtro"]):
            a["points"] = [*a.get("points", []), f"Ninguna fila tiene {_condicion(ajuste['filtro'])}: "
                                                 "la tabla va completa."]
            out["text"] = _to_text(a)
            ajuste.pop("filtro")
        if _hay_ajuste(ajuste):
            tabla["vista"] = _combinar_vista({}, ajuste, tabla)
            out["table"] = _aplicar_vista(tabla)
            a["points"] = [*a.get("points", []), "La tabla quedó " + _describir_vista(tabla) + "."]
            # "transportistas con más bins": el que lidera es el de más bins, no el de más kilos de la frase
            orden = tabla["vista"].get("orden")
            cols, filas = out["table"].get("columns") or [], out["table"].get("rows") or []
            if orden and orden != "Kilos" and orden in cols and filas and " Lidera " in (a.get("lead") or "") \
                    and isinstance(filas[0][cols.index(orden)], (int, float)):
                menor = tabla["vista"].get("sentido") == "asc"
                a["lead"] = (a["lead"].split(" Lidera ")[0] + f" {'Tiene menos' if menor else 'Lidera en'} "
                             f"{orden.lower()} {filas[0][0]}, con {fmt_int(filas[0][cols.index(orden)])}.")
            if tabla["vista"].get("filtro"):
                # Con una condición, la frase de plantilla cuenta cuántas filas la cumplen
                cumplen = out["table"]["total"]
                a["lead"] = (f"{fmt_int(cumplen)} de {fmt_int(tabla['total'])} "
                             f"{'tiene' if cumplen == 1 else 'tienen'} {_condicion(tabla['vista']['filtro'])}.")
                # Las cifras destacadas pasan a ser las de esas filas; el total queda como referencia
                parte = _suma_condicion(tabla)
                if parte:
                    a["lead"] += f" Suman {parte['texto']} ({parte['pct']} del total)."
                    original = (a.get("stats") or [{}])[0]
                    a["stats"] = [
                        {"label": "Cumplen la condición", "value": f"{fmt_int(cumplen)} de {fmt_int(tabla['total'])}"},
                        {"label": f"{parte['columna']} de esas filas", "value": parte["texto"]},
                        {"label": "Parte del total", "value": parte["pct"]},
                    ]
                    if original.get("value"):
                        a["details"] = [{"label": f"{original.get('label', 'Total')} sin la condición", "value": original["value"]},
                                        *[d for d in a.get("details", []) if not str(d.get("label", "")).startswith("Promedio")]]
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
    # Con una condición sobre las filas, las cifras destacadas siguen siendo las del total y el modelo
    # las atribuye a las filas filtradas: ahí se deja la frase de plantilla ("8 de 31 tienen más de…")
    con_condicion = bool(((ctx.get("_tabla") or {}).get("vista") or {}).get("filtro")) and bool(out.get("table"))
    # En envases el modelo confunde saldo con despachados al redactar: ahí va la frase de plantilla
    solo_plantilla = bool(_dom() and _dom().textos.get("plantilla"))
    if plan and ia.redaccion_activa() and not con_condicion and not solo_plantilla:
        # En vivo: las cifras, la tabla y la frase de plantilla se entregan ya (la tarjeta queda completa y se puede
        # leer); el texto del modelo la reemplaza después, a medida que se escribe
        ia.emitir("datos", respuesta={"answer": dict(a), "table": out.get("table"), "lead_provisional": True})
        texto = ia.comentar(plan, datos) if es_panorama else ia.redactar(plan, datos)
        if texto and cifras_ok(texto, datos) and not _afirma_de_mas(texto, datos, norm(message)):
            a["lead"] = texto
            out["text"] = _to_text(a)
        elif texto:
            log.warning("Redacción descartada (cifras o afirmaciones que no están en los datos): %s",
                        texto.replace("\n", " "))
            ia.anotar("redaccion_descartada", texto[:400])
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
    "planta": ("facility", "facilities", "facilitie"),
    "facilitie": ("facility", "planta"),   # tablas guardadas en chats anteriores
    "diferencia": ("dif",),
    "kg por bin": ("kilos por bin", "kilo por bin", "peso por bin", "promedio por bin", "kg/bin", "kilos x bin"),
    "kg por planilla": ("kilos por planilla", "kilo por planilla", "peso por planilla", "promedio por planilla",
                        "kg/planilla", "kilos x planilla"),
    "kg por envase": ("kilos por envase", "kilo por envase", "peso por envase", "promedio por envase",
                      "kg/envase", "kilos x envase"),
    # proceso
    "kg exportacion": ("kilos de exportacion", "kilos exportacion", "kg de exportacion", "exportacion", "exportable"),
    "% exportacion": ("porcentaje de exportacion", "porcentaje exportacion", "% de exportacion", "rendimiento",
                      "porcentaje exportable"),
    "kg comercial": ("kilos de comercial", "kilos comercial", "kilos comerciales", "comercial"),
    "% comercial": ("porcentaje de comercial", "porcentaje comercial", "% de comercial"),
    "kg desecho": ("kilos de desecho", "kilos desecho", "desecho", "desechos", "descarte", "descartes"),
    "% desecho": ("porcentaje de desecho", "porcentaje desecho", "% de desecho", "porcentaje de descarte"),
    "kg merma": ("kilos de merma", "kilos merma", "merma", "mermas"),
    "% merma": ("porcentaje de merma", "porcentaje merma", "% de merma"),
    "kg precalibre": ("kilos de precalibre", "precalibre", "pre calibre", "sobrecalibre", "sobre calibre"),
    "% precalibre": ("porcentaje de precalibre", "porcentaje precalibre", "% de precalibre"),
    "cajas equivalentes": ("cajas eq", "cajas equivalente"),
    # envases
    "despachados": ("despachos", "despacho", "entregados"),
    "devueltos": ("devoluciones", "devolucion", "devuelto"),
    "saldo": ("saldos", "pendientes", "pendiente"),
}
# Columnas que el código calcula y deja guardadas con la tabla, sin mostrarlas hasta que se pidan
CALCULADAS = (("Kg por bin", "Bins", 0), ("Kg por planilla", "Planillas", 0), ("Kg por envase", "Envases", 1))

QUITAR_RE = re.compile(r"(?<!\w)(sin|ni|quit\w+|sac\w+|elimin\w+|ocult\w+|borr\w+|escond\w+)(?!\w)")
SOLO_RE = re.compile(r"(?<!\w)(solo|solamente|unicamente|nada mas)(?!\w)")
AGREGAR_RE = re.compile(r"(?<!\w)(agreg\w+|anad\w+|inclu[iy]\w*|tambien|ademas|suma(le|me)?|pon(le|me)?)(?!\w)")
# "la columna de…" toma el sentido de la palabra clave anterior ("quita la columna…"); sola, es "ver"
COLUMNA_RE = re.compile(r"(?<!\w)(columnas?|campos?)(?!\w)")
RECIENTE_RE = re.compile(r"\b(recientes?|nuev[oa]s?) (primero|a (la |lo |el )?(mas )?antigu)")
ANTIGUO_RE = re.compile(r"\bantigu[oa]s? (primero|a (la |lo |el )?(mas )?(reciente|nuev))")
ORDEN_RE = re.compile(r"(?<!\w)(orden\w*)(?!\w)")
RESET_RE = re.compile(r"\b(todas las (columnas|filas)|todos los (campos|datos)|tabla (completa|original|entera)"
                      r"|como (estaba|antes)|vista completa)\b")
ASC_RE = re.compile(r"\b(menor a mayor|menos a mas|ascendente|alfabetic\w*|de la a a la z)\b")
DESC_RE = re.compile(r"\b(mayor a menor|mas a menos|descendente)\b")
MENOS_RE = re.compile(r"\b(menos|menores|peores|mas baj[oa]s?)\b")
NO_MENOS_RE = re.compile(r"\b(al menos|por lo menos|mas o menos|ni mas ni menos|a menos que|todo menos|todos menos"
                         r"|todas menos)\b")
TOP_RE = re.compile(r"\btop ?(\d+)\b|\b(\d+) (?:primer\w*|mayor\w*|principal\w*|filas?)\b|\bprimer\w* (\d+)\b")

# Condición sobre las filas: "más de 50 toneladas", "menos de 5 planillas", "al menos 1.000 kilos"
UMBRAL_RE = re.compile(
    r"\b(?P<op>mas de|sobre|por sobre|superior(?:es)? a|mayor(?:es)? (?:a|que)|por encima de"
    r"|al menos|como minimo|por lo menos|minimo|desde"
    r"|menos de|bajo|inferior(?:es)? a|menor(?:es)? (?:a|que)|por debajo de"
    r"|a lo mas|como maximo|maximo|hasta)\s+(?:los\s+|las\s+|el\s+|un\s+|una\s+)?"
    r"(?P<n>\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)\s*(?P<mult>mil|millon(?:es)?)?\s*(?:de\s+)?"
    r"(?P<u>toneladas?|tons?|kilos?|kgs?|bins?|planillas?|envases?|cajas?|procesos?|pallets?|%|por ciento)(?![\w%])")
OPERADORES = (
    (">=", ("al menos", "como minimo", "por lo menos", "minimo", "desde")),
    ("<=", ("a lo mas", "como maximo", "maximo", "hasta")),
    ("<", ("menos de", "bajo", "inferior", "menor", "por debajo de")),
    (">", ("mas de", "sobre", "por sobre", "superior", "mayor", "por encima de")),
)
TEXTO_OPERADOR = {">": "más de", ">=": "al menos", "<": "menos de", "<=": "como máximo"}


def _columnas(tabla) -> list:
    return tabla["columns"] if isinstance(tabla, dict) else list(tabla)


def _por_defecto(tabla: dict) -> list:
    """Las columnas que se ven si nadie pide otra cosa (todas menos las calculadas)."""
    ocultas = tabla.get("ocultas") or []
    return [c for c in tabla["columns"][1:] if c not in ocultas]


def _con_calculadas(tabla: dict) -> dict:
    """Agrega a la tabla guardada las columnas calculadas (kg por bin, por planilla, por envase)."""
    columns = tabla["columns"]
    if "Kilos" not in columns:
        return tabla
    k = columns.index("Kilos")
    nuevas = [(nombre, columns.index(base), dec) for nombre, base, dec in CALCULADAS if base in columns]
    rows = []
    for r in tabla["rows"]:
        extra = [(round((r[k] or 0) / r[i], dec) if dec else int(round((r[k] or 0) / r[i]))) if r[i] else None
                 for _, i, dec in nuevas]
        rows.append([*r, *extra])
    nombres = [n for n, _, _ in nuevas]
    return {**tabla, "columns": [*columns, *nombres], "rows": rows,
            "measures": [*(tabla.get("measures") or []), *nombres], "ocultas": nombres}


def _terminos(columns: list) -> dict:
    """Formas de nombrar cada columna → la columna. Una palabra que calza con dos columnas no sirve."""
    terminos: dict = {}
    sueltas: dict = {}
    for c in columns:
        n = norm(str(c))
        terminos.setdefault(n, c)
        for alias in ALIAS_COLUMNA.get(n, ()):
            terminos.setdefault(alias, c)
        if " por " in n:
            continue  # "kg por bin": sus palabras sueltas ("bin") nombran otras columnas
        for w in re.findall(r"[a-z0-9]+", n):
            if len(w) >= 3 and w != "kg":
                sueltas.setdefault(w, set()).add(c)
    for w, cols in sueltas.items():
        if len(cols) == 1:
            terminos.setdefault(w, next(iter(cols)))
    return terminos


def _menciones(t: str, columns: list) -> list:
    """Columnas nombradas en el texto: [(inicio, fin, columna)]. Si dos formas se pisan, gana la más
    larga ("kilos por bin" es una columna, no "kilos")."""
    todas = []
    for termino, col in _terminos(columns).items():
        for m in re.finditer(r"(?<![\w%])" + re.escape(termino) + r"s?(?![\w%])", t):
            todas.append((m.start(), m.end(), col))
    elegidas: list = []
    for ini, fin, col in sorted(todas, key=lambda x: (-(x[1] - x[0]), x[0])):
        if all(fin <= a or ini >= b for a, b, _ in elegidas):
            elegidas.append((ini, fin, col))
    return sorted(elegidas)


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


def _numero(texto: str) -> float:
    """"1.000" → 1000; "1,5" → 1.5; "2.5" → 2.5 (un punto solo, sin grupos de tres, es decimal)."""
    if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", texto):
        texto = texto.replace(".", "")
    return float(texto.replace(",", "."))


def _leer_umbral(t: str, columns: list):
    """La condición sobre las filas que trae el texto y dónde está: (filtro, (inicio, fin)), o (None, None)."""
    for m in UMBRAL_RE.finditer(t):
        unidad = m["u"]
        if unidad.startswith(("ton", "kilo", "kg")):
            col = "Kilos"
        elif unidad.startswith("bin"):
            col = "Bins"
        elif unidad.startswith("planilla"):
            col = "Planillas"
        elif unidad.startswith("envase"):
            col = "Envases"
        elif unidad.startswith("caja"):
            col = "Cajas"
        elif unidad.startswith("proceso"):
            col = "Procesos"
        elif unidad.startswith("pallet"):
            col = "Pallets"
        else:
            col = next((c for c in ("% Kilos", "Var. %") if c in columns), None)
        if col not in columns:
            continue
        valor = _numero(m["n"]) * (1 if not m["mult"] else 1_000 if m["mult"] == "mil" else 1_000_000)
        op = next(o for o, formas in OPERADORES if m["op"].startswith(formas))
        etiqueta = {"ton": "toneladas", "kil": "kg", "kg": "kg", "bin": "bins", "pla": "planillas",
                    "env": "envases", "caj": "cajas", "pro": "procesos", "pal": "pallets"}.get(unidad[:3], "%")
        if unidad.startswith("ton"):
            dicho, valor = valor, valor * 1000
        else:
            dicho = valor
        return {"col": col, "op": op, "valor": valor, "dicho": dicho, "unidad": etiqueta}, m.span()
    return None, None


def _condicion(filtro: dict) -> str:
    n = filtro.get("dicho", filtro["valor"])
    numero = fmt_int(n) if float(n).is_integer() else str(n).replace(".", ",")
    unidad = filtro.get("unidad") or filtro["col"]
    return f"{TEXTO_OPERADOR[filtro['op']]} {numero}{'' if unidad == '%' else ' '}{unidad}"


def _filtrar(rows: list, columns: list, filtro: dict) -> list:
    if filtro.get("col") not in columns:
        return rows
    i, v = columns.index(filtro["col"]), filtro["valor"]
    cumple = {">": lambda x: x > v, ">=": lambda x: x >= v, "<": lambda x: x < v, "<=": lambda x: x <= v}[filtro["op"]]
    return [r for r in rows if isinstance(r[i], (int, float)) and not isinstance(r[i], bool) and cumple(r[i])]


def _leer_ajuste(t: str, tabla, consulta_nueva: bool = False, menos_excluye: bool = False) -> dict:
    """Lee del texto (ya normalizado) un ajuste de tabla. Cada columna nombrada se asigna según la
    palabra clave que la antecede: "solo…" (ver), "agrega…" (agregar), "sin…/quita…" (quitar) u
    "ordena por…" (orden). También lee una condición sobre las filas ("más de 50 toneladas")."""
    columns = _columnas(tabla)
    ocultas = (tabla.get("ocultas") or []) if isinstance(tabla, dict) else []
    visibles = ((tabla.get("vista") or {}).get("columnas") or _por_defecto(tabla)) if isinstance(tabla, dict) \
        else columns[1:]
    ajuste: dict = {}
    if RESET_RE.search(t):
        ajuste["reset"] = True

    filtro, donde = _leer_umbral(t, columns)
    if filtro:
        ajuste["filtro"] = filtro
        t = t[:donde[0]] + " " * (donde[1] - donde[0]) + t[donde[1]:]  # su unidad no es una columna pedida

    # "elimina persica y muéstrame los kilos": si lo que sigue es un nombre del catálogo, es una exclusión
    # (la lee _varios_y_excluidos), no quitar una columna; si no, se llevaba la columna Kilos
    cats = rf.catalogs()
    claves = [(m.start(), "quitar") for m in QUITAR_RE.finditer(t)
              if not _empieza_con_nombre(SEPARADOR_RE.split(t[m.end():].strip())[0], cats)]
    claves += [(m.start(), "ver") for m in SOLO_RE.finditer(t)]
    claves += [(m.start(), "agregar") for m in AGREGAR_RE.finditer(t)]
    claves += [(m.start(), "orden") for m in ORDEN_RE.finditer(t)]
    for m in COLUMNA_RE.finditer(t):
        previas = [c for c in claves if c[0] < m.start()]
        claves.append((m.start(), max(previas)[1] if previas else "ver"))
    ver, quitar, agregar = [], [], []
    for pos, _, col in _menciones(t, columns):
        previas = [c for c in claves if c[0] < pos]
        if not previas:
            continue
        tipo = max(previas)[1]
        if tipo == "orden":
            ajuste.setdefault("orden", col)
        elif col == columns[0]:
            continue  # la primera columna (el nombre de cada fila) siempre se ve
        elif tipo == "ver" and col in ocultas and not SOLO_RE.search(t):
            if col not in visibles and col not in agregar:
                agregar.append(col)  # "muestra la columna kilos por bin": se suma a las que ya se ven
        elif tipo == "ver" and col not in ver:
            ver.append(col)
        elif tipo == "agregar" and col not in visibles and col not in agregar:
            agregar.append(col)  # agregar una que ya se ve no cambia nada: no cuenta como ajuste
        elif tipo == "quitar" and col not in quitar:
            quitar.append(col)
    if ver:
        ajuste["columnas"] = ver
    if agregar:
        ajuste["agregar"] = [c for c in agregar if c not in ver]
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
    elif consulta_nueva and MENOS_RE.search(t) and not NO_MENOS_RE.search(t) and not menos_excluye:
        ajuste["sentido"] = "asc"  # "los que menos entregaron"
    if consulta_nueva and not (ajuste.get("sentido") or ORDEN_RE.search(t)):
        ajuste.pop("orden", None)
    # "¿cuál tiene más kilos por bin?": preguntar por el mayor o el menor de una columna calculada
    # es pedir la tabla ordenada por ella
    if consulta_nueva and "orden" not in ajuste:
        calculada = next((col for _, _, col in _menciones(t, columns) if col in ocultas), None)
        if calculada and re.search(r"\b(mas|mayor(es)?|mejor(es)?|menos|menor(es)?|peor(es)?)\b", t):
            ajuste["orden"] = calculada
            ajuste.setdefault("sentido", "desc" if re.search(r"\b(mas|mayor(es)?|mejor(es)?)\b", t) else "asc")
    # "transportistas con más bins", "top 5 productores por planillas": el ranking va por esa medida, no por kilos
    if consulta_nueva and "orden" not in ajuste:
        for pos, _, col in _menciones(t, columns):
            if col in columns[1:] and col not in ("Kilos", "% Kilos") and \
                    re.search(r"\b(mas|mayor|menos|menor|por)( cantidad de)?\s+$", t[:pos]):
                ajuste["orden"] = col
                ajuste.setdefault("sentido", "asc" if re.search(r"\b(menos|menor)\s+$", t[:pos]) else "desc")
                break

    top = TOP_RE.search(t)
    if top and not consulta_nueva:  # en una consulta nueva el top ya se aplicó al consultar
        ajuste["top"] = int(top[1] or top[2] or top[3])
    return {k: v for k, v in ajuste.items() if v}


def _ajuste_plan(plan: dict, tabla) -> dict:
    """El ajuste que anotó el modelo, validado contra las columnas reales de la tabla."""
    columns = _columnas(tabla)
    defecto = _por_defecto(tabla) if isinstance(tabla, dict) else columns[1:]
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
    if set(ver) in (set(columns[1:]), set(defecto)):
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
    if escrito.get("columnas") or escrito.get("quitar") or escrito.get("agregar"):
        out.pop("columnas", None)
        out.pop("quitar", None)
    if escrito.get("orden") or escrito.get("sentido"):
        out.pop("orden", None)
        out.pop("sentido", None)
    if escrito.get("filtro"):
        out.pop("top", None)  # el número de la condición no es una cantidad de filas
    out.update(escrito)
    return out


def _hay_ajuste(ajuste: dict) -> bool:
    return any(ajuste.get(k) for k in ("reset", "columnas", "quitar", "agregar", "orden", "sentido", "top", "filtro"))


def _combinar_vista(vista: dict | None, ajuste: dict, tabla: dict) -> dict:
    """La vista nueva: el ajuste se suma a lo que ya estaba ("solo kilos" y luego "ordénala")."""
    v = {} if ajuste.get("reset") else dict(vista or {})
    columns = tabla["columns"]
    medidas, defecto = columns[1:], _por_defecto(tabla)
    if ajuste.get("columnas"):
        v["columnas"] = [c for c in ajuste["columnas"] if c in medidas]
    if ajuste.get("agregar"):
        actuales = v.get("columnas") or defecto
        v["columnas"] = [*actuales, *[c for c in ajuste["agregar"] if c in medidas and c not in actuales]]
    if ajuste.get("quitar"):
        quedan = [c for c in (v.get("columnas") or defecto) if c not in ajuste["quitar"]]
        if quedan:
            v["columnas"] = quedan
    if ajuste.get("orden") or ajuste.get("sentido"):
        por_defecto = "Kilos" if "Kilos" in columns else next((m for m in tabla.get("measures") or [] if m in columns),
                                                              columns[-1])
        orden = ajuste.get("orden") or v.get("orden") or por_defecto
        v["orden"] = orden
        v["sentido"] = ajuste.get("sentido") or ("asc" if orden == columns[0] else "desc")
        # Ordenar por una columna que no se ve la deja a la vista
        actuales = v.get("columnas") or defecto
        if orden != columns[0] and orden not in actuales:
            v["columnas"] = [*actuales, orden]
    if not v.get("columnas") or v["columnas"] == defecto:
        v.pop("columnas", None)
    if ajuste.get("filtro"):
        v["filtro"] = ajuste["filtro"]
    if ajuste.get("top"):
        v["limite"] = min(int(ajuste["top"]), MAX_FILAS_TABLA)
    return v


def _aplicar_vista(tabla: dict, todas: bool = False) -> dict:
    """La tabla tal como la ve el usuario: filas que cumplen la condición, columnas elegidas, orden
    y cantidad de filas."""
    v = tabla.get("vista") or {}
    columns, rows = tabla["columns"], tabla["rows"]
    total = tabla["total"]
    if v.get("filtro"):
        rows = _filtrar(rows, columns, v["filtro"])
        total = len(rows)
    if v.get("orden") in columns:
        i, inverso = columns.index(v["orden"]), v.get("sentido") == "desc"
        if i == 0 and tabla.get("tiempo"):
            rows = rows[::-1] if inverso else rows  # las fechas ya vienen en orden
        elif all(r[i] is None or (isinstance(r[i], (int, float)) and not isinstance(r[i], bool)) for r in rows):
            rows = sorted(rows, key=lambda r: float("-inf") if r[i] is None else r[i], reverse=inverso)
        else:
            rows = sorted(rows, key=lambda r: norm(str(r[i] if r[i] is not None else "")), reverse=inverso)
    idx = [0] + [columns.index(c) for c in v.get("columnas") or _por_defecto(tabla) if c in columns[1:]]
    limite = None if todas else (v.get("limite") or tabla.get("mostradas") or 50)
    visibles = [columns[j] for j in idx]
    return {"columns": visibles, "rows": [[r[j] for j in idx] for r in rows[:limite]], "total": total,
            "measures": [m for m in tabla.get("measures") or [] if m in visibles]}


def _lista(nombres: list) -> str:
    nombres = [str(n) for n in nombres]
    return nombres[0] if len(nombres) == 1 else ", ".join(nombres[:-1]) + " y " + nombres[-1]


def _describir_vista(tabla: dict) -> str:
    v = tabla.get("vista") or {}
    partes = []
    if v.get("columnas"):
        defecto = _por_defecto(tabla)
        extra = [c for c in v["columnas"] if c not in defecto]
        if extra and [c for c in v["columnas"] if c in defecto] == defecto:
            partes.append(("con la columna " if len(extra) == 1 else "con las columnas ") + _lista(extra) + " agregada"
                          + ("" if len(extra) == 1 else "s"))
        else:
            partes.append(("solo con la columna " if len(v["columnas"]) == 1 else "solo con las columnas ")
                          + _lista(v["columnas"]))
    if v.get("orden"):
        if v["orden"] != tabla["columns"][0]:
            partes.append(f"ordenada por {v['orden']} de {'menor a mayor' if v['sentido'] == 'asc' else 'mayor a menor'}")
        elif tabla.get("tiempo"):
            partes.append("ordenada de lo más reciente a lo más antiguo" if v["sentido"] == "desc" else "ordenada por fecha")
        else:
            partes.append("ordenada alfabéticamente" + ("" if v["sentido"] == "asc" else ", de la Z a la A"))
    if v.get("filtro"):
        partes.append(f"solo con las filas que tienen {_condicion(v['filtro'])}")
    if v.get("limite"):
        partes.append(f"con las primeras {v['limite']} filas" if v["limite"] != 1 else "con la primera fila")
    return _lista(partes) if partes else "completa, como al principio"


def _suma_condicion(tabla: dict) -> dict | None:
    """Cuánto suman, en la medida principal, las filas que cumplen la condición de la vista, y qué parte
    del total son. None si no hay condición, si la tabla guardada no está completa o si no hay qué sumar."""
    filtro = (tabla.get("vista") or {}).get("filtro")
    columns, rows = tabla["columns"], tabla["rows"]
    if not filtro or tabla.get("total", 0) > len(rows):
        return None
    porcentaje = next((c for c in columns if str(c).startswith("% ") and str(c)[2:] in columns), None)
    if not porcentaje:
        return None
    columna = porcentaje[2:]
    i = columns.index(columna)
    total = sum(r[i] or 0 for r in rows if isinstance(r[i], (int, float)))
    suma = sum(r[i] or 0 for r in _filtrar(rows, columns, filtro) if isinstance(r[i], (int, float)))
    if not total:
        return None
    unidad = "kg" if columna == "Kilos" else columna.lower()
    return {"columna": columna, "texto": f"{fmt_int(suma)} {unidad}", "pct": _pct(round(100 * suma / total, 1))}


def _ajustar(context: dict, ajuste: dict) -> dict:
    """Responde con la tabla anterior ajustada. No consulta la base ni pasa por el modelo."""
    tabla = dict(context["_tabla"])
    puntos = []
    if ajuste.get("filtro") and not _filtrar(tabla["rows"], tabla["columns"], ajuste["filtro"]):
        puntos.append(f"Ninguna fila tiene {_condicion(ajuste['filtro'])}: no apliqué esa condición.")
        ajuste = {k: v for k, v in ajuste.items() if k != "filtro"}
    tabla["vista"] = _combinar_vista(tabla.get("vista"), ajuste, tabla)
    table = _aplicar_vista(tabla)
    parte = _suma_condicion(tabla)
    if parte:
        puntos.append(f"Las {fmt_int(table['total'])} filas que cumplen suman {parte['texto']}: {parte['pct']} del total.")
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


ACLARACION_FIJA = ("¿Me das un poco más de detalle de lo que necesitas? Por ejemplo: «kilos de cerezas esta "
                   "semana», «detalle de la planilla 716» o «compara Tuniche con Puquillay».")

ORDINALES = {"primero": 1, "primera": 1, "primer": 1, "segundo": 2, "segunda": 2, "tercero": 3, "tercera": 3,
             "tercer": 3, "cuarto": 4, "cuarta": 4, "quinto": 5, "quinta": 5, "sexto": 6, "sexta": 6,
             "septimo": 7, "septima": 7, "octavo": 8, "octava": 8, "noveno": 9, "novena": 9, "decimo": 10, "decima": 10}
ORDINAL_TXT = {1: "primero", 2: "segundo", 3: "tercero", 4: "cuarto", 5: "quinto", 6: "sexto", 7: "séptimo",
               8: "octavo", 9: "noveno", 10: "décimo"}
# "¿y el último?", "¿y el segundo cuánto tiene?", "¿quién es el tercero?", "el puesto 4", "y el penúltimo productor"
POSICION_RE = re.compile(
    r"(?:y |e )?(?:cual|quien|que)?\s*(?:es|son|fue|seria|esta)?\s*(?:el|la)\s+"
    r"(?:(?P<ord>" + "|".join(sorted(ORDINALES, key=len, reverse=True)) + r"|ultim[oa]|penultim[oa])"
    r"|(?:puesto|lugar|numero|posicion)\s*(?:n(?:ro|umero)?\.?\s*)?(?P<num>\d{1,3}))"
    r"(?:\s+(?P<grupo>[a-z]+))??"
    r"(?:\s+(?:lugar|puesto|de la (?:tabla|lista)|del (?:ranking|top)))?"
    r"(?:\s*,?\s*(?:y\s+)?(?:cuant\w+|con cuant\w+)(?:\s+(?:tiene|trae|entrego|lleva|recibio|suma|son|es|kilos|kg))*)?"
)


def _posicion_en_tabla(t: str, context: dict) -> dict | None:
    """La fila de la tabla anterior que la pregunta pide por su posición ("¿y el último?", "el puesto 4"),
    contada sobre lo que el usuario ve: con "top 5", "el último" es el quinto. La IA la responde con esa fila
    marcada en sus datos; las reglas revisan que la haya nombrado (y su frase es el respaldo)."""
    tabla = context.get("_tabla")
    if not tabla or tabla.get("tiempo") or context.get("_pendiente"):
        return None
    m = POSICION_RE.fullmatch(t.strip(" ?¿!.,;"))
    if not m:
        return None
    vista = _aplicar_vista(tabla)
    columnas, filas = vista["columns"], vista["rows"]
    if m["grupo"] and not norm(columnas[0]).startswith(m["grupo"][:5]):
        return None  # "el segundo mes" sobre una tabla de productores: no es esta tabla
    if m["ord"] and m["ord"].startswith(("ultim", "penultim")):
        k = len(filas) - (1 if m["ord"].startswith("penultim") else 0)
        ultimo = True
    else:
        k = ORDINALES[m["ord"]] if m["ord"] else int(m["num"])
        ultimo = False
        if k > len(filas):  # pide una posición que no se está mostrando: se busca en la tabla completa
            vista = _aplicar_vista(tabla, todas=True)
            columnas, filas = vista["columns"], vista["rows"]
    if not 1 <= k <= len(filas):
        return None
    fila = filas[k - 1]
    medidas = vista.get("measures") or []
    orden = (tabla.get("vista") or {}).get("orden")
    col = orden if orden in medidas else ("Kilos" if "Kilos" in medidas else (medidas[0] if medidas else None))
    cifra = ""
    if col and col in columnas and fila[columnas.index(col)] is not None:
        valor = fila[columnas.index(col)]
        cifra = f", con {fmt_int(valor)} kg" if col == "Kilos" else f", con {fmt_int(valor)} {col.lower()}"
    lugar = f"{ORDINAL_TXT.get(k, f'puesto {k}')}" if not ultimo else (
        f"{'penúltimo' if m['ord'].startswith('penultim') else 'último'} de la tabla ({k}.º lugar)")
    # A la IA, las cifras como las ve el usuario: redondeadas (con 321.271,8 escribía «321.271» y se descartaba)
    redondeada = {c: (round(v) if isinstance(v, float) and abs(v) >= 100 else round(v, 1) if isinstance(v, float) else v)
                  for c, v in zip(columnas, fila)}
    return {"posicion": k, "lugar": lugar, "nombre": fila[0], "fila": redondeada,
            "texto": f"El {lugar} es {fila[0]}{cifra}."}


def _datos_conversar(context: dict, t: str) -> dict:
    """Datos para conversar sobre la última respuesta: las primeras filas de la tabla, tal como la ve
    el usuario, más las que la pregunta nombra por su posición ("el puesto 20") o por su nombre."""
    datos = dict((context.get("_ultimo") or {}).get("datos") or {})
    tabla = context.get("_tabla")
    if not tabla or "tabla" not in datos:
        return datos
    # Si la pregunta nombra una columna calculada que no se está mostrando, se le agrega a los datos
    pedidas = [c for c in tabla.get("ocultas") or [] if any(col == c for _, _, col in _menciones(t, tabla["columns"]))]
    if pedidas:
        actuales = (tabla.get("vista") or {}).get("columnas") or _por_defecto(tabla)
        tabla = {**tabla, "vista": {**(tabla.get("vista") or {}),
                                    "columnas": [*actuales, *[c for c in pedidas if c not in actuales]]}}
    vista = _aplicar_vista(tabla, todas=True)
    rows = vista["rows"]
    n = len(rows)
    limite = (tabla.get("vista") or {}).get("limite")
    visibles = min(n, limite) if limite else n
    # La IA ve lo que ve el usuario: con "top 5" son esas 5 filas, no 12 del ranking completo
    elegidas = set(range(min(FILAS_A_LA_IA, visibles)))
    for m in re.finditer(r"\d+", t):
        if FILAS_A_LA_IA < int(m[0]) <= n:
            elegidas.add(int(m[0]) - 1)
    # "el último" es el último de lo que el usuario ve: con "top 5" es el quinto, no el último de todo el
    # ranking (la IA nombraba a ese y la respuesta se descartaba); "los de menos" pueden ser de toda la tabla
    if re.search(r"\b(ultim[oa]s?|penultim[oa]s?|al final)\b", t):
        elegidas.update(range(max(0, visibles - 3), visibles))
    if re.search(r"\b(menos|menor(es)?|peor(es)?)\b", t):
        elegidas.update(range(max(0, visibles - 3), visibles))
        elegidas.update(range(max(0, n - 3), n))
    for i in range(FILAS_A_LA_IA, n):
        if len(elegidas) >= 30:
            break
        if _mencionado(rows[i][0], t):
            elegidas.add(i)
    datos["tabla"] = _tabla_compacta(vista["columns"], rows, vista["total"], sorted(elegidas))
    return datos


# Palabras que afirman algo que solo vale si los datos lo traen ya calculado
VIGILADAS_RE = re.compile(r"\b(promedio|mitad|mayoria|doble|triple|tercio|temporada)\b")
# Cualquier letra fuera del alfabeto latino (chino, japonés, coreano, cirílico, árabe...)
OTRO_ALFABETO_RE = re.compile(r"[Ѐ-ۿ฀-๿ᄀ-ᇿ　-鿿가-힯豈-﫿＀-￯]")
UNO_SOLO_RE = re.compile(r"\b(?:un solo|una sola|un unico|una unica|solo un|solo una|unicamente un|unicamente una)\s+"
                         r"(?P<u>bin|planilla|envase|dia|productor|variedad|especie|transportista|huerto|planta|lote)\b")


def _cifra_de(datos: dict, unidad: str) -> float | None:
    """La cifra de los datos para una unidad ("bin" → la de "Bins"); para "dia", 1 si el período es de un solo día."""
    if unidad == "dia":
        periodo = next((d["value"] for d in datos.get("details") or [] if norm(d.get("label", "")).startswith("periodo")), "")
        fechas = re.findall(r"\d{2}-\d{2}-\d{4}", str(periodo))
        return None if not fechas else (1 if len(set(fechas)) == 1 else 2)
    for s in [*(datos.get("stats") or []), *(datos.get("details") or [])]:
        if norm(s.get("label", "")).startswith(unidad) and _numeros(str(s.get("value", ""))):
            return _numeros(str(s["value"]))[0][0]
    return None


def _afirma_de_mas(texto: str, datos: dict, t: str = "") -> bool:
    """True si la redacción usa una palabra vigilada ("promedio", "esta temporada"…) que no está ni
    en los datos ni en la pregunta. `cifras_ok` solo revisa números; esto cubre lo que afirma sin cifra."""
    # (la guía de redacción no cuenta como respaldo: nombra justo las palabras que no hay que usar)
    # El modelo (qwen) a veces se pasa al chino a mitad de la respuesta; sus números calzan, así que
    # las demás revisiones no lo atajan
    if OTRO_ALFABETO_RE.search(texto):
        return True
    respaldo = norm(_texto_de({k: v for k, v in datos.items() if k != "como_decirlo"})) + " " + t
    dicho = norm(texto)
    if any(m[1] not in respaldo for m in VIGILADAS_RE.finditer(dicho)):
        return True
    # "en un solo bin" con 30 bins en los datos: lo que afirma sin cifra también debe calzar
    for m in UNO_SOLO_RE.finditer(dicho):
        cifra = _cifra_de(datos, m["u"])
        if cifra is not None and cifra != 1:
            return True
    # "se recibió hoy" de un lote del 10-11: "hoy" y "ayer" solo si la pregunta lo dijo o los datos son de ese día
    for palabra, dia in (("hoy", date.today()), ("ayer", date.today() - timedelta(days=1))):
        if re.search(rf"\b{palabra}\b", dicho) and not re.search(rf"\b{palabra}\b", t) \
                and dia.strftime("%d-%m-%Y") not in respaldo:
            return True
    # Palabras de otro dominio: en packing no hay kilos "procesados" ni "recibidos"
    ajenas = _dom().textos.get("ajenas") if _dom() else None
    return bool(ajenas) and any(m[0] not in respaldo for m in re.finditer(ajenas, dicho))


def _texto_de(v) -> str:
    if isinstance(v, dict):
        return " ".join(f"{k} {_texto_de(x)}" for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return " ".join(_texto_de(x) for x in v)
    return str(v)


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

# "¿cómo estás?", "hola, ¿qué tal?": charla, no una consulta
ESTADO_RE = re.compile(r"((hola|buenas|buenos dias|buenas tardes|buenas noches)\s*,?\s*)?"
                       r"(como estas|como esta|que tal|como te va|como andas|todo bien)(\s+tu)?")
DESPEDIDA_RE = re.compile(r"\b(chao|adios|hasta luego|hasta pronto|hasta manana|nos vemos)\b")


# Frases hechas solo con estas palabras son cortesía ("ok, chao", "listo, muchas gracias", "dale, perfecto")
CORTESIA_PALABRAS = {"ok", "okay", "oka", "vale", "dale", "perfecto", "listo", "genial", "buenisimo", "excelente",
                     "super", "bueno", "ya", "muchas", "mil", "muchisimas", "gracias", "por", "todo", "la", "ayuda",
                     "info", "chao", "adios", "hasta", "luego", "pronto", "manana", "nos", "vemos"}


def _charla_corta(t: str) -> str | None:
    """Respuesta de cortesía para frases que no piden datos, como en cualquier chat."""
    frase = re.sub(r"\s+", " ", re.sub(r"[,;:!¡?¿.]", " ", t)).strip()
    if ESTADO_RE.fullmatch(frase):
        return "¡Bien, gracias! ¿En qué te ayudo con la fruta?"
    if not (CORTESIA_RE.fullmatch(frase) or (frase and set(frase.split()) <= CORTESIA_PALABRAS)):
        return None
    if DESPEDIDA_RE.search(frase):
        return "¡Hasta luego! Cuando quieras seguimos."
    if "gracias" in frase:
        return "De nada. Cuando quieras seguimos."
    return "¡Perfecto! Si necesitas algo más, aquí estoy."


ATAJO_RE = re.compile(
    r"(y\s+)?(por|desglos\w*\s+por)\s+\w+|sin filtros, resumen|(la\s+)?comparacion(\s+general)?"
    r"|(por [\w ]+|resumen|panorama), (temporada \d{4}-\d{4}|todas las temporadas)"
    r"|(planilla|plantilla)\s*\d+|ayuda|dame la ultima planilla guardada|tabla completa"
)


def _answer_reglas(t: str, context: dict, cats: dict, data_max: date) -> dict:
    reset = re.search(r"\b(sin filtros?|limpia\w*|todo el registro|todas las fechas|desde cero|en general)\b", t)
    filters = {} if reset else {k: v for k, v in context.items() if not k.startswith("_")}
    if reset and not HISTORICO_RE.search(t):
        _estado.historico = False  # "sin filtros" quita los filtros, no abre el histórico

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
    if not COMPARE_RE.search(t):
        _varios_y_excluidos(entities, t, cats)  # "cerezas y ciruelas", "todo menos cerezas"
    _fusionar(filters, entities)
    filters = {k: v for k, v in filters.items() if v}

    # Ajuste de la tabla anterior ("solo kilos y bins", "ordénala de menor a mayor")
    tabla = context.get("_tabla")
    if tabla and not dates and not entities and not detect_group(t, entities) and not HISTORICO_RE.search(t):
        ajuste = _leer_ajuste(t, tabla)
        if _hay_ajuste(ajuste):
            return _ajustar(context, ajuste)

    # Pregunta abierta ("¿cómo viene la temporada?"): el panorama con los filtros que haya
    if PANORAMA_RE.search(t) and not detect_group(t, entities) and not COMPARE_RE.search(t):
        return _panorama(filters)

    # Saludo / ayuda
    if re.search(r"^(hola|buenas|buenos dias|buenas tardes|hey)\b|\bayuda\b|\bque puedes\b|\bque sabes\b|\bcomo funciona", t) \
            and not dates and not entities:
        return _charla("¡Hola! ¿En qué te ayudo?", SALUDO.format(temas=TEMAS), context)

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
    wants_summary = re.search(r"\b(kilos?|kg|cuant\w*|total\w*|resumen|bins?|envases?|recib\w*|recepcion\w*"
                              r"|proces\w+|rendimiento|cajas|mermas?|desechos?|exportacion|existencias?|stock"
                              r"|inventario|pallets?|calibres?|categorias?|saldos?|embalad\w+)\b", t)

    if not group and not wants_summary and not dates and not entities:
        return _charla("No estoy seguro de qué buscas", NO_ENTENDI, context)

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
        extra.append(f"Este número existe en {len(matches)} plantas; te muestro la más reciente.")
        extra += [f"También en {x[3]} (temporada {x[4]}, {fmt_date(x[5])})." for x in matches[1:]]
    return _planilla_answer(tuple(matches[0][:3]), "", context, extra)


def _totales(filters: dict, group: str | None, limit: int = 50) -> dict:
    """Resumen (sin agrupar) o ranking (agrupado) con los filtros dados."""
    _temporada_por_defecto(filters)
    if _dom():
        return _totales_dom(_dom(), filters, group, limit)
    s = rf.resumen(filters)
    chips = _filter_chips(filters)
    if not s["bins"]:
        fuera = _fuera_de_temporada(filters, group, limit)
        if fuera:
            return fuera
        al_reves = _fecha_al_reves(filters, group, limit)
        if al_reves:
            return al_reves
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

    # Promedios ya calculados: el modelo los puede citar, pero no calcularlos
    promedios = [{"label": etiqueta, "value": f"{fmt_int((s['kilos'] or 0) / s[clave])} kg"}
                 for etiqueta, clave in (("Promedio por bin", "bins"), ("Promedio por planilla", "planillas"),
                                         ("Promedio por día con recepción", "dias")) if s.get(clave)]

    if not group:
        return _reply({
            "title": "Resumen de recepción",
            "lead": f"Se recibieron {fmt_int(s['kilos'])} kg de fruta.",
            "stats": [*stats, {"label": "Envases", "value": fmt_int(s["envases"])}],
            "details": [{"label": "Período con datos", "value": periodo}, *promedios],
            "filters": _chips_periodo(chips, filters, periodo),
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
        if n == 1:
            # "1 envase recibieron 6.562 kg. Lidera TOTE… (100,0%)" no se entendía: con una sola fila, se nombra
            lead = (f"Todo corresponde a un solo {'tipo de envase' if group == 'Envase' else singular}, "
                    f"{first[0]}: {fmt_int(s['kilos'])} kg.")
        else:
            lead = (f"{n} {plural} recibieron {fmt_int(s['kilos'])} kg. "
                    f"Lidera {first[0]} con {fmt_int(first[4])} kg ({_pct(first[5])}).")
        points = []
        title = f"Kilos por {singular}"

    detalles = promedios[:2]
    # Con una sola fila el promedio es el total; y por envase es por TIPO de envase ("Promedio por envase:
    # 6.562 kg" se leía como kilos por envase, que son 9,1)
    if group not in rf.TIME_GROUPS and n > 1:
        por = "tipo de envase" if group == "Envase" else singular
        detalles.insert(0, {"label": f"Promedio por {por}", "value": f"{fmt_int((s['kilos'] or 0) / n)} kg"})
    # Por envase, "Envases: 1" (tipos) se confundía con la cantidad de envases que ya está en las cifras
    cuantos = "Tipos de envase" if group == "Envase" else plural.capitalize()
    out = _reply({
        "title": title,
        "lead": lead,
        "stats": [*stats, {"label": cuantos, "value": fmt_int(n)}],
        "details": detalles,
        "points": points,
        "filters": _chips_periodo(chips, filters, periodo),
        "suggestions": _suggestions(group, filters),
    }, filters, table)
    out["_tabla_completa"] = _con_calculadas({**completa, "tiempo": group in rf.TIME_GROUPS})
    return out


def _fecha_al_reves(filters: dict, group: str | None, limit: int = 50) -> dict | None:
    """Un día sin datos que sí los tiene con el día y el mes al revés: "11-10-26" leído de la fecha
    2026-11-10 que muestra sistuniche (año-mes-día) es el 10 de noviembre, no el 11 de octubre. Se
    responde con esa fecha y se avisa, para que el cambio quede a la vista."""
    desde, hasta = filters.get("desde"), filters.get("hasta")
    if not desde or desde != hasta:
        return None
    try:
        dia = date.fromisoformat(desde)
        otra = date(dia.year, dia.day, dia.month)
    except ValueError:
        return None  # día mayor que 12: no hay otra lectura
    if otra == dia:
        return None
    nuevos = {**filters, "desde": otra.isoformat(), "hasta": otra.isoformat()}
    if not rf.resumen(nuevos)["bins"]:
        return None
    out = _totales(nuevos, group, limit)
    a = out.get("answer") or {}
    a["points"] = [f"El {fmt_date(desde)} no hay recepciones con estos filtros; te muestro el {fmt_date(otra.isoformat())}, "
                   "con el día y el mes al revés (sistuniche muestra las fechas como año-mes-día).",
                   *(a.get("points") or [])]
    out["text"] = _to_text(a)
    return out


def _fuera_de_temporada(filters: dict, group: str | None, limit: int = 50) -> dict | None:
    """La temporada actual, puesta por defecto, no tiene datos con estos filtros: antes de decir que no
    hay nada se mira el registro completo. Un lote es un dato puntual, así que se responde con él aunque
    sea de otra temporada. En lo demás se avisa y se ofrece verlo: no se mezclan temporadas por cuenta propia."""
    actual = _inferida()
    if not actual or filters.get("NombreTemporada") != actual:
        return None
    resto = {k: v for k, v in filters.items() if k != "NombreTemporada"}
    dom = _dom()
    if dom:
        s = dom.resumen(dom.separar(resto)[0])
        hay, total, u = s["n"], s["valores"].get(dom.medidas[0][0]) or 0, dom.textos.get("unidad", "kg")
    else:
        s = rf.resumen(resto)
        hay, total, u = s["bins"], s["kilos"] or 0, "kg"
    if not hay:
        return None
    ia.anotar("periodo", "sin_datos_en_temporada")
    if resto.get("Lote"):
        _estado.inferida, _estado.sin_defecto = None, True
        filters.pop("NombreTemporada")
        out = _totales(filters, group, limit)
        a = out["answer"]
        a["points"] = [f"Este lote no es de la temporada actual ({actual}): te muestro lo que hay en el registro.",
                       *a.get("points", [])]
        out["text"] = _to_text(a)
        return out
    return _reply({
        "title": "Sin datos esta temporada",
        "lead": (f"En la temporada actual ({actual}) no hay datos con estos filtros. En el registro completo sí: "
                 f"{fmt_int(total)} {u}, del {fmt_date(s['desde'])} al {fmt_date(s['hasta'])}."),
        "filters": _filter_chips(filters),
        "suggestions": _otros_periodos(f"por {GROUP_NAMES[group][0]}" if group else "resumen"),
    }, filters)


# ---------- panorama: preguntas abiertas ("¿cómo viene la temporada?") ----------

PANORAMA_RE = re.compile(
    r"\b(panorama|resumen general|vision general|balance general|como (viene|vienen|va|van|vamos|anda|andamos|estamos)"
    r"|que tal (va|viene|vamos|estuvo|anduvo|van)|algo (raro|llamativo|destacable|especial|relevante|importante)"
    r"|novedades|lo mas (importante|relevante|destacado))\b")


def _panorama(filters: dict) -> dict:
    """Una pregunta abierta no pide una cifra: pide lo relevante. Aquí se arma un paquete fijo de
    consultas (totales, tendencia reciente, principales y día más alto) y el modelo lo comenta.
    Todas las cifras y variaciones salen calculadas de aquí."""
    _temporada_por_defecto(filters)
    if _dom():
        return _panorama_dom(_dom(), filters)
    s = rf.resumen(filters)
    chips = _filter_chips(filters)
    if not s["bins"]:
        return _fuera_de_temporada(filters, None) or _reply(
            {"title": "Sin resultados", "lead": "No encontré recepciones con estos filtros.", "filters": chips,
             "suggestions": [{"label": "Quitar filtros", "question": "sin filtros, resumen"}]}, filters)

    kilos, dias = s["kilos"] or 0, s["dias"] or 0
    periodo = f"{fmt_date(s['desde'])} al {fmt_date(s['hasta'])}"
    stats = [
        {"label": "Kilos", "value": f"{fmt_int(kilos)} kg"},
        {"label": "Bins", "value": fmt_int(s["bins"])},
        {"label": "Planillas", "value": fmt_int(s["planillas"])},
        {"label": "Días con recepción", "value": fmt_int(dias)},
    ]
    details = [{"label": "Período con datos", "value": periodo}]
    if dias:
        details.append({"label": "Promedio por día con recepción", "value": f"{fmt_int(kilos / dias)} kg"})
    points = []

    # Tendencia: los últimos 7 días del período contra los 7 anteriores; en períodos cortos,
    # el período completo contra el anterior del mismo largo
    desde, hasta = date.fromisoformat(s["desde"][:10]), date.fromisoformat(s["hasta"][:10])
    largo = (hasta - desde).days + 1

    def tramo(a: date, b: date) -> float:
        return rf.resumen({**filters, "desde": a.isoformat(), "hasta": b.isoformat()})["kilos"] or 0

    sin_fechas = {k: v for k, v in filters.items() if k not in ("desde", "hasta")}
    if largo >= 14:
        actual = tramo(hasta - timedelta(days=6), hasta)
        previo = tramo(hasta - timedelta(days=13), hasta - timedelta(days=7))
        nombre_a, nombre_b = "los últimos 7 días", "los 7 días anteriores"
        etiqueta = f"Últimos 7 días ({fmt_date((hasta - timedelta(days=6)).isoformat())} al {fmt_date(hasta.isoformat())})"
    elif filters.get("desde") and filters.get("hasta"):
        actual = kilos
        b = desde - timedelta(days=1)
        a = b - timedelta(days=largo - 1)
        previo = rf.resumen({**sin_fechas, "desde": a.isoformat(), "hasta": b.isoformat()})["kilos"] or 0
        nombre_a, nombre_b = "este período", f"el período anterior ({fmt_date(a.isoformat())} al {fmt_date(b.isoformat())})"
        etiqueta = "Este período"
    else:
        actual = previo = None
    if actual is not None:
        details.append({"label": etiqueta, "value": f"{fmt_int(actual)} kg"})
        details.append({"label": nombre_b[0].upper() + nombre_b[1:], "value": f"{fmt_int(previo)} kg"})
        v = _var(actual, previo)
        if v is None:
            points.append(f"En {nombre_b} no hubo recepción.")
        elif v == 0:
            points.append(f"En {nombre_a} se recibió lo mismo que en {nombre_b}.")
        else:
            points.append(f"En {nombre_a} se recibieron {fmt_int(actual)} kg: {_pct(abs(v))} "
                          f"{'más' if v > 0 else 'menos'} que en {nombre_b} ({fmt_int(previo)} kg).")

    # Quiénes pesan más: los dos primeros desgloses que no estén ya fijados por un filtro
    completa = None
    grupos = [g for g in ("Especie", "Productor", "Variedad", "Facilitie")
              if not isinstance(filters.get(_col_de_grupo(g)), str)][:2]
    for g in grupos:
        tabla = rf.agrupado(g, filters, MAX_FILAS_TABLA)
        if not tabla["rows"]:
            continue
        if completa is None:
            completa = (g, tabla)
        singular, plural = GROUP_NAMES[g]
        primeros = [f"{r[0]} con {fmt_int(r[4])} kg ({_pct(r[5])})" for r in tabla["rows"][:3]]
        points.append(f"{'Principales ' + plural if len(primeros) > 1 else singular.capitalize()}: "
                      + _lista(primeros) + ".")

    por_dia = rf.agrupado("Fecha", filters, MAX_FILAS_TABLA)
    if len(por_dia["rows"]) > 1:
        mayor = max(por_dia["rows"], key=lambda r: r[4] or 0)
        points.append(f"Día de mayor recepción: {mayor[0]}, con {fmt_int(mayor[4])} kg.")

    opciones = [g for g in ("Productor", "Especie", "Variedad", "Fecha") if not completa or g != completa[0]][:3]
    out = _reply({
        "title": "Panorama de la recepción",
        "lead": f"Se recibieron {fmt_int(kilos)} kg en {fmt_int(dias)} {'días' if dias != 1 else 'día'} con recepción.",
        "stats": stats,
        "details": details,
        "points": points,
        "filters": _chips_periodo(chips, filters, periodo),
        "suggestions": [*[{"label": f"Por {GROUP_NAMES[g][0]}", "question": f"por {GROUP_NAMES[g][0]}"} for g in opciones],
                        *_otros_periodos("panorama")],
    }, filters, {**completa[1], "rows": completa[1]["rows"][:50]} if completa else None)
    if completa:
        out["_tabla_completa"] = _con_calculadas({**completa[1], "tiempo": False})
    out["_panorama"] = True
    return out


# ---------- avance de la fruta: recibido, procesado y lo que queda (HU-01) ----------

AVANCE_RE = re.compile(
    r"\b(avance|cuanto (me |nos )?(falta|queda)\w*|falta\w* (por )?proces\w+|saldo (pendiente|por procesar|de fruta)"
    r"|recibid\w+ (y|e|vs|versus|contra|menos) (lo )?procesad\w+|procesad\w+ (y|vs|versus|contra) (lo )?recibid\w+"
    r"|pendientes? de (procesar|embalar))\b")
SOLICITUD_RE = re.compile(
    r"\b(dej\w+|envi\w+|mand\w+|hacer|hago|ingres\w+|pon\w+|quiero|quisiera|necesito|tengo|dar|darles?|doy) (una |un |mi |les |le )*"
    r"(feedback|solicitud|observacion|reclamo|comentario|mensaje|aviso|sugerencia)\b"
    r"|\b(avis\w+|inform\w+|reclam\w+|escrib\w+|contact\w+)(le|les)? (a |al |con )(tuniche|la empresa|el area|el equipo"
    r"|soporte|el encargado|la encargada|alguien)\b|\bhablar con (alguien|una persona|un ejecutivo|el encargado)\b")
SOLICITUD = ("Claro. Te abrí el formulario para que escribas tu feedback: queda registrado, lo revisa "
             "el equipo de Tuniche y la respuesta te llega aquí mismo, en «Feedback».")
RESTRINGIDO_RE = re.compile(
    r"\b(clientes?|recibidor(es)?|consignatari\w+|etiquetas?|naves?|notas? de venta|orden(es)? de embarque"
    r"|embarc\w+|contenedor(es)?)\b")

# ---------- un dato puntual de un lote o planilla ----------

# (columna, cómo se pide, singular, plural, artículo, si necesita un lote/planilla a la vista).
# Los datos que describen al lote (CSG, productor, variedad...) solo se responden así cuando hay un lote o planilla
# de por medio: "¿qué productor entregó más?" es un ranking, no el productor de un lote.
DATO_PEDIDO = [
    ("GuiaSII", re.compile(r"\bguias? (de despacho|del? sii|sii)\b|\bnumeros? de (la )?guias?\b"
                           r"|\bguias?\b(?=.*\b(lote|planilla)\b)"), "guía SII", "guías SII", "la", False),
    ("Patente", re.compile(r"\bpatentes?\b"), "patente", "patentes", "la", False),
    ("HoraRecepcion", re.compile(r"\ba que hora\b|\bhoras? de (recepcion|llegada)\b"), "hora de recepción",
     "horas de recepción", "la", False),
    ("FechaRecepcion", re.compile(r"\b(que|cual|en que) fecha\b|\bfechas? de (recepcion|llegada)\b"
                                  r"|\bcuando (llego|llegaron|se recibio|se recibieron|entro|entraron)\b"),
     "fecha de recepción", "fechas de recepción", "la", False),
    ("Planilla", re.compile(r"\b(en )?(que|cual|cuales) planillas?\b|\bnumeros? de (la )?planillas?\b"),
     "planilla", "planillas", "la", False),
    ("CSG", re.compile(r"\bcsgs?\b"), "CSG", "CSG", "el", True),
    ("Productor", re.compile(r"\b(que|cual|de que|quien es el) productor\b|\bproductor (del|de ese|de este|de la)\b"
                             r"|\bde quien es\b"), "productor", "productores", "el", True),
    ("NomPredio", re.compile(r"\b(que|cual|de que) (huerto|predio|fundo)\b|\b(huerto|predio|fundo) (del|de ese|de este|de la)\b"),
     "huerto", "huertos", "el", True),
    ("NomCuartel", re.compile(r"\bcuartel(es)?\b"), "cuartel", "cuarteles", "el", True),
    ("Variedad", re.compile(r"\b(que|cual|de que) variedad\b|\bvariedad (del|de ese|de este|de la)\b"),
     "variedad", "variedades", "la", True),
    ("Especie", re.compile(r"\b(que|cual|de que) (especie|fruta)\b|\bespecie (del|de ese|de este|de la)\b"),
     "especie", "especies", "la", True),
    ("Transportista", re.compile(r"\b(que|cual|quien es el) transportista\b|\bquien (lo |la )?(trajo|transporto)\b"
                                 r"|\btransportista (del|de ese|de este|de la)\b|\bchofer\b"),
     "transportista", "transportistas", "el", True),
    ("Facilitie", re.compile(r"\b(en )?(que|cual) planta\b|\bdonde (se recibio|llego|entro|lo recibieron)\b"),
     "planta", "plantas", "la", True),
]
# Un ranking no es un dato de un lote ("¿qué productor entregó más?", "los cuarteles con más kilos")
RANKING_RE = re.compile(r"\b(mas|menos|mayor|menor|top|ranking|lista|cuales son|todos|todas|principal\w*|lidera\w*)\b")
# Si además pide cifras ("kilos y guía del lote…"), es una consulta normal
PIDE_CIFRAS_RE = re.compile(r"\b(kilos?|kg|toneladas?|bins?|envases|cuant\w*|total\w*|promedio\w*"
                            r"|por (productor|variedad|especie|planta|dia|mes|semana|transportista))\b")
LOTE_PEDIDO_RE = re.compile(r"\blote\s+([a-z]{0,2}\d{3,})\b")
PLANILLA_PEDIDA_RE = re.compile(r"\bplanilla\s*(?:n|nro|numero)?\.?\s*(\d+)\b")


def _dato_puntual(t: str, context: dict, cats: dict, data_max: date) -> dict | None:
    """La respuesta a "¿cuál es la guía SII / patente / fecha / hora / planilla de …?", o None si no lo pide.
    El sujeto es el que nombra la pregunta (lote, planilla, fecha, productor) o, si no nombra ninguno, el
    de la conversación ("¿y la patente?")."""
    pedido = next(((col, uno, varios, art, sujeto_req) for col, patron, uno, varios, art, sujeto_req in DATO_PEDIDO
                   if patron.search(t)), None)
    if not pedido or PIDE_CIFRAS_RE.search(t):
        return None
    col, uno, varios, art, sujeto_req = pedido
    m_lote = LOTE_PEDIDO_RE.search(t)
    m_planilla = PLANILLA_PEDIDA_RE.search(t) if col != "Planilla" else None
    fechas = parse_dates(t, data_max)
    # (el nombre de lo que se pide no es un filtro: "¿qué variedad…?" no filtra por una variedad)
    nombres = {k: v for k, v in find_entities(t, cats).items() if k in rf.FILTER_COLUMNS and k != col}
    if sujeto_req:
        # CSG, productor, variedad…: solo de un lote o planilla dicho o a la vista ("¿y el CSG?", "el del lote
        # solicitado"); sin eso, o si pide un ranking ("¿qué productor entregó más?"), sigue como consulta normal
        a_la_vista = context.get("Lote") and (re.search(r"\blote\b", t) or (len(t.split()) <= 8 and not RANKING_RE.search(t)))
        if not (m_lote or m_planilla or a_la_vista) or RANKING_RE.search(t) and not (m_lote or m_planilla):
            return None
    if m_lote or m_planilla or nombres or fechas:
        filters = dict(nombres)
    else:
        filters = {k: v for k, v in context.items() if k in rf.FILTER_COLUMNS or k in ("desde", "hasta")}
    if m_lote:
        filters["Lote"] = m_lote[1].upper()
    if fechas:
        filters.update({k: v for k, v in zip(("desde", "hasta"), fechas) if v})
    planilla = int(m_planilla[1]) if m_planilla else None
    ctx = {k: v for k, v in context.items() if k.startswith("_") and k != "_pendiente"}

    # Sin un lote, una planilla o un día no hay "un" dato que dar: se pregunta de qué, en una línea
    if not (filters.get("Lote") or planilla is not None or (filters.get("desde") and filters.get("desde") == filters.get("hasta"))):
        return _reply({"title": uno[0].upper() + uno[1:],
                       "lead": f"¿De qué lote o planilla quieres {art} {uno}? Por ejemplo: «{uno} del lote P00039»."},
                      {**ctx, **filters})
    # Un número de planilla se repite entre temporadas: sin otro período, es de la temporada actual
    if planilla is not None and not any(filters.get(k) for k in ("NombreTemporada", "desde", "Lote")):
        filters["NombreTemporada"] = cats.get("temporada_actual")

    total, filas = rf.datos_puntuales(col, filters, planilla)
    sujeto = (f"del lote {filters['Lote']}" if filters.get("Lote") else
              f"de la planilla {planilla}" if planilla is not None else "con esos filtros")
    chips = _filter_chips(filters) + ([f"Planilla: {planilla}"] if planilla is not None else [])

    def valor(v):
        return fmt_date(str(v)) if col == "FechaRecepcion" else fmt_int(v) if col == "Planilla" else str(v)

    def detalle(f):
        partes = [f"planilla {fmt_int(f[1])}" if col != "Planilla" else "", str(f[2]) if col != "Facilitie" else "",
                  fmt_date(str(f[3])) if col != "FechaRecepcion" else ""]
        return ", ".join(p for p in partes if p)

    if not total:
        a = {"title": "Sin resultados", "lead": f"No encontré recepciones {sujeto}.", "filters": chips}
    elif total == 1:
        a = {"title": uno[0].upper() + uno[1:],
             "lead": f"{art.capitalize()} {uno} {sujeto} es **{valor(filas[0][0])}** ({detalle(filas[0])}).",
             "filters": chips}
    else:
        resto = (f" Muestro {'las' if art == 'la' else 'los'} {len(filas)} más recientes; dime la planilla para ver una."
                 if total > len(filas) else "")
        a = {"title": varios[0].upper() + varios[1:], "lead": f"{sujeto[0].upper() + sujeto[1:]} hay {fmt_int(total)} {varios}.{resto}",
             "points": [f"**{valor(f[0])}** ({detalle(f)})" for f in filas], "filters": chips}
    return _reply(a, {**ctx, **filters})


# Kilos por envase / bin / planilla pedidos como una medida ("¿qué kilo/envase tiene este lote?"). "kilos por
# envase" a secas es el desglose por tipo de envase: como medida solo con "/", "x", "cada", "promedio" o un lote.
UNIDAD_MEDIDA = r"(?P<u>envases?|ensaves?|envaces?|bins?|planillas?)"
MEDIDA_CLARA_RE = re.compile(r"\b(kilos?|kg)\s*(/|x\b|cada\b)\s*(un\s+|una\s+)?" + UNIDAD_MEDIDA + r"\b"
                             r"|\bpromedio (de )?(kilos? |kg )?por (cada )?" + UNIDAD_MEDIDA.replace("?P<u>", "?P<u2>") + r"\b")
MEDIDA_SIMPLE_RE = re.compile(r"\b(kilos?|kg) por " + UNIDAD_MEDIDA.replace("?P<u>", "?P<u3>") + r"\b")
SIGUE_MEDIDA_RE = re.compile(r"(y )?(por|x|cada|/) (un |una )?" + UNIDAD_MEDIDA.replace("?P<u>", "?P<u>") + r"|(y )?(kilos?|kg) por "
                             + UNIDAD_MEDIDA.replace("?P<u>", "?P<u2>"))
ESTE_LOTE_RE = re.compile(r"\b(este|ese|el|del|al) lote\b|\blote (solicitado|anterior|consultado)\b")


def _metrica_puntual(t: str, context: dict, cats: dict, data_max: date) -> dict | None:
    """La respuesta a "¿cuántos kilos por envase/bin/planilla tiene…?": una frase con ese número y de dónde sale."""
    clara, simple = MEDIDA_CLARA_RE.search(t), MEDIDA_SIMPLE_RE.search(t)
    # "¿y por bin?" justo después de una de estas respuestas: la misma medida con otra unidad
    sigue = context.get("_medida") and SIGUE_MEDIDA_RE.fullmatch(t.strip(" ?¿!."))
    m_lote, m_planilla = LOTE_PEDIDO_RE.search(t), PLANILLA_PEDIDA_RE.search(t)
    habla_de_lote = bool(m_lote or m_planilla or (context.get("Lote") and ESTE_LOTE_RE.search(t)))
    if sigue:
        clara = sigue
    elif not (clara or (simple and habla_de_lote)) or RANKING_RE.search(t) or detect_group(re.sub(MEDIDA_SIMPLE_RE, " ", t), {}):
        return None
    m = clara or simple
    unidad = next(v for v in (m.groupdict().get("u"), m.groupdict().get("u2"), m.groupdict().get("u3")) if v)
    unidad = "envase" if unidad.startswith("en") else "bin" if unidad.startswith("bin") else "planilla"

    fechas = parse_dates(t, data_max)
    nombres = {k: v for k, v in find_entities(t, cats).items() if k in rf.FILTER_COLUMNS}
    if m_lote or m_planilla or nombres or fechas:
        filters = dict(nombres)
    else:
        filters = {k: v for k, v in context.items() if k in rf.FILTER_COLUMNS or k in ("desde", "hasta")}
    if m_lote:
        filters["Lote"] = m_lote[1].upper()
    if fechas:
        filters.update({k: v for k, v in zip(("desde", "hasta"), fechas) if v})
    if m_planilla:
        return None  # el detalle de una planilla ya trae sus kilos, bins y envases
    if not filters.get("Lote") and not any(filters.get(k) for k in PERIODO):
        filters["NombreTemporada"] = cats.get("temporada_actual")

    s = rf.resumen(filters)
    ctx = {k: v for k, v in context.items() if k.startswith("_") and k != "_pendiente"}
    ctx["_medida"] = unidad
    chips = _filter_chips(filters)
    sujeto = f"El lote {filters['Lote']}" if filters.get("Lote") else "En promedio, la fruta recibida"
    cuantos = {"envase": s.get("envases"), "bin": s.get("bins"), "planilla": s.get("planillas")}[unidad] or 0
    if not s.get("bins") or not cuantos:
        return _reply({"title": "Sin resultados", "lead": "No encontré recepciones con esos filtros.", "filters": chips},
                      {**ctx, **filters})
    por = (s.get("kilos") or 0) / cuantos
    plural = {"envase": "envases", "bin": "bins", "planilla": "planillas"}[unidad]
    lead = (f"{sujeto} trae **{str(round(por, 1)).replace('.', ',')} kg por {unidad}** "
            f"({fmt_int(s.get('kilos') or 0)} kg en {fmt_int(cuantos)} {plural}).")
    return _reply({"title": f"Kilos por {unidad}", "lead": lead, "filters": chips}, {**ctx, **filters})


# "los 10 mayores lotes de cada productor", "top 3 variedades por cada planta": un ranking dentro de cada grupo
NUMEROS = {"uno": 1, "un": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8,
           "nueve": 9, "diez": 10, "quince": 15, "veinte": 20}
GRUPO_PLURAL = {"lotes": "Lote", "variedades": "Variedad", "productores": "Productor", "transportistas": "Transportista",
                "huertos": "NomPredio", "predios": "NomPredio", "cuarteles": "Cuartel", "especies": "Especie",
                "plantas": "Facilitie", "csg": "CSG"}
GRUPO_SINGULAR = {"lote": "Lote", "variedad": "Variedad", "productor": "Productor", "transportista": "Transportista",
                  "huerto": "NomPredio", "predio": "NomPredio", "cuartel": "Cuartel", "especie": "Especie",
                  "planta": "Facilitie", "grupo": "GrupoProductor"}
ANIDADO_RE = re.compile(
    r"\b(?:top\s+)?(?P<n>\d{1,2}|" + "|".join(NUMEROS) + r")\s+(?:(?:mayores|principales|primer[oa]s|mas grandes)\s+)?"
    r"(?P<int>" + "|".join(GRUPO_PLURAL) + r")\b(?:\s+(?:mas grandes|con mas kilos|mayores|principales))?"
    r"\s+(?:de|por|para|en|que tiene)\s+(?:cada|todos los|todas las)\s+(?P<ext>" + "|".join(GRUPO_SINGULAR) + r")s?\b")


def _ranking_anidado(t: str, cats: dict, data_max: date) -> dict | None:
    m = ANIDADO_RE.search(t)
    if not m:
        return None
    n = int(m["n"]) if m["n"].isdigit() else NUMEROS[m["n"]]
    interno, externo = GRUPO_PLURAL[m["int"]], GRUPO_SINGULAR[m["ext"]]
    if interno == externo or not 1 <= n <= 50:
        return None
    filters = {k: v for k, v in find_entities(t, cats).items() if k in rf.FILTER_COLUMNS}
    fechas = parse_dates(t, data_max)
    if fechas:
        filters.update({k: v for k, v in zip(("desde", "hasta"), fechas) if v})
    _temporada_por_defecto(filters)
    tabla = rf.agrupado_anidado(externo, interno, filters, n)
    chips = _filter_chips(filters)
    if not tabla["rows"]:
        return _reply({"title": "Sin resultados", "lead": "No encontré recepciones con esos filtros.", "filters": chips},
                      filters)
    plural_i, plural_e = m["int"], {"Lote": "lotes"}.get(externo) or GROUP_NAMES[externo][1]
    externos = len({r[0] for r in tabla["rows"]})
    art = "Las" if plural_i in ("variedades", "especies", "plantas") else "Los"
    a = {"title": f"{art} {n} {plural_i} con más kilos de cada {GROUP_NAMES[externo][0]}",
         "lead": f"{art} {n} {plural_i} con más kilos de cada uno de los {externos} {plural_e}. "
                 f"El porcentaje es sobre el total de cada {GROUP_NAMES[externo][0]}.",
         "filters": chips}
    return _reply(a, filters, tabla)


def _sumar_dato(t: str, out: dict) -> None:
    """Si la consulta con cifras también pide un dato puntual de un solo lote ("kilos y guía del lote…"),
    lo agrega como un punto de la respuesta."""
    pedido = next(((col, uno) for col, patron, uno, *_ in DATO_PEDIDO if patron.search(t)), None)
    filtros = out.get("context") or {}
    a = out.get("answer")
    if not pedido or not a or _dom() or not filtros.get("Lote"):
        return
    col, uno = pedido
    try:
        total, filas = rf.datos_puntuales(col, {k: v for k, v in filtros.items() if k in rf.FILTER_COLUMNS
                                                or k in ("desde", "hasta")})
    except Exception:
        return
    if total == 1:
        v = filas[0][0]
        v = fmt_date(str(v)) if col == "FechaRecepcion" else fmt_int(v) if col == "Planilla" else str(v)
        a["points"] = [f"{uno[0].upper() + uno[1:]}: {v}.", *(a.get("points") or [])]
        out["text"] = _to_text(a)


# ---------- lo que no está en los datos ----------

# Frutas que alguien podría preguntar; las que no son especies del catálogo no se reciben en Tuniche
FRUTAS = ("manzana", "pera", "kiwi", "uva", "arandano", "frambuesa", "frutilla", "mora", "palta", "naranja", "limon",
          "mandarina", "platano", "mango", "granada", "caqui", "membrillo", "nuez", "almendra", "avellana", "castana",
          "pomelo", "sandia", "melon", "pina", "higo", "oliva", "aceituna", "guinda", "cereza", "ciruela", "durazno",
          "nectarin", "damasco", "pluot", "lucuma", "chirimoya", "maracuya", "tomate")
# "esta mañana" o "en la mañana" es hoy temprano, no el día siguiente
FUTURO_RE = re.compile(r"(?<!la )(?<!esta )(?<!una )(?<!por )\b(pasado manana|manana)\b"
                       r"|\b(la )?(proxima|siguiente) semana\b|\bsemana que viene\b|\b(el )?(proximo|siguiente) mes\b"
                       r"|\bmes que viene\b")
# (una fecha completa, «2026-12-17», no es la temporada «2026-12»)
TEMPORADA_ESCRITA_RE = re.compile(r"\b(20\d{2})\s*[-/]\s*(20\d{2}|\d{2})\b(?!\s*[-/]\s*\d)")
# "productor juan pérez", "planta de rancagua": la palabra que dice qué es, y el nombre que le sigue
NOMBRADO_RE = re.compile(r"\b(productor|planta|huerto|predio|fundo|transportista|variedad)\s+(?!es\b|s\b)(.+)")
NO_ES_NOMBRE = {"en", "de", "del", "y", "o", "u", "por", "para", "esta", "este", "estos", "estas", "que", "con", "mas",
                "menos", "hoy", "ayer", "anteayer", "desde", "hasta", "entre", "temporada", "semana", "mes", "dia", "dias",
                "kilos", "kg", "bins", "planillas", "envases", "cuanto", "cuantos", "cuantas", "durante", "sin", "a", "al",
                "se", "fue", "ha", "han", "tiene", "tienen", "trajo", "entrego", "entregaron", "recibio", "lidera",
                "principal", "mayor", "menor", "numero", "cada", "todos", "todas", "total", "anterior", "pasada",
                "actual", "mismo", "misma", "es", "son", "segun", "x", "solo", "sus", "mis", "tus", "su", "mi",
                "primer", "primero", "primeros", "primeras", "ultimo", "ultimos", "ultima", "ultimas", "ordenado",
                "ordenada", "ordena", "ordenala", "top", "como", "cual", "cuales", "quien", "quienes", "donde", "cuando",
                "hay", "hubo", "va", "van", "lleva", "llevan", "recibido", "recibida", "entregado", "entregada",
                "otro", "otra", "otros", "otras", "ese", "esa", "eso", "aqui", "tambien", "ademas", "ahora", "luego",
                "antes", "despues", "general", "completo", "completa", "diario", "diaria", "semanal", "mensual",
                "porcentaje", "promedio", "mejor", "peor", "grande", "nuevo", "nueva", "lider", "junto", "juntos",
                "ambos", "ambas", "dos", "tres", "cinco", "diez", "y", "e", "no", "si", "pero", "cada", "uno", "una",
                "trae", "traen", "trajo", "tiene", "tienen", "viene", "vienen", "llego", "llegaron", "lote", "lotes",
                "planilla", "planillas", "fue", "era", "hay",
                *MONTHS, *MESES_CORTOS}
CUAL = {"productor": ("Productor", "el productor", "Los productores"), "planta": ("Facilitie", "la planta", "Las plantas"),
        "huerto": ("NomPredio", "el huerto", "Los huertos"), "predio": ("NomPredio", "el predio", "Los huertos"),
        "fundo": ("NomPredio", "el fundo", "Los huertos"),
        "transportista": ("Transportista", "el transportista", "Los transportistas"),
        "variedad": ("Variedad", "la variedad", "Las variedades")}


# También son apellidos o lugares ("RODRIGO MORA", Granada): solo cuentan como fruta en plural
FRUTAS_SOLO_PLURAL = {"mora", "granada", "oliva", "pera", "naranja", "limon", "melon", "mango"}
# Cómo se escriben al mostrarlas (el texto de la pregunta viene sin tildes)
PLURAL_FRUTA = {"arandano": "arándanos", "limon": "limones", "platano": "plátanos", "melon": "melones",
                "sandia": "sandías", "pina": "piñas", "castana": "castañas", "lucuma": "lúcumas", "maracuya": "maracuyás",
                "nuez": "nueces", "nectarin": "nectarines"}
DICHO_FUTURO = {"manana": "mañana", "proxima": "próxima", "proximo": "próximo"}


def _singular_fruta(palabra: str) -> str | None:
    for forma in (palabra, palabra[:-1] if palabra.endswith("s") else "", palabra[:-2] if palabra.endswith("es") else "",
                  palabra[:-3] + "z" if palabra.endswith("ces") else ""):  # nueces → nuez
        if forma in FRUTAS and not (forma == palabra and forma in FRUTAS_SOLO_PLURAL):
            return forma
    return None


def _lista_es(valores: list[str], maximo: int = 8) -> str:
    v = [str(x) for x in valores]
    if len(v) > maximo:
        return ", ".join(v[:maximo]) + f" y {len(v) - maximo} más"
    return ", ".join(v[:-1]) + (" y " if len(v) > 1 else "") + v[-1] if v else ""


def _no_existe(t: str, cats: dict, data_max: date) -> dict | None:
    """Si la pregunta nombra algo que no está en los datos, la respuesta que lo dice; si no, None."""
    frases, sugerencias = [], []
    especies = sorted(cats.get("Especie") or [])
    propias = {_singular_fruta(norm(e)) or norm(e) for e in especies}
    # Palabras que son parte de un nombre del catálogo ("RODRIGO MORA" es un transportista, no la fruta)
    en_nombres = {w for col, vals in cats.items() if isinstance(vals, list) for v in vals
                  for w in re.findall(r"[a-z0-9]+", norm(str(v)))}

    ajenas = []
    for palabra in re.findall(r"[a-z]+", t):
        fruta = _singular_fruta(palabra)
        if fruta and fruta not in propias and palabra not in en_nombres and fruta not in ajenas:
            ajenas.append(fruta)
    if ajenas:
        plurales = [PLURAL_FRUTA.get(f) or f + ("es" if f.endswith(("n", "l")) else "s") for f in ajenas]
        frases.append(f"En Tuniche no recibimos {_lista_es(plurales)}. "
                      f"Las especies que recibimos son {_lista_es([e.lower() for e in especies])}.")
        sugerencias += [{"label": f"Kilos de {e.lower()}", "question": f"kilos de {e.lower()}"} for e in especies[:3]]

    # (solo si pregunta por datos: "¿qué clima hará mañana?" es otro tema y lo contesta el modelo como tal)
    m = FUTURO_RE.search(t)
    if m and (ajenas or CONSULTA_RE.search(t) or find_entities(t, cats)):
        dicho = " ".join(DICHO_FUTURO.get(w, w) for w in m[0].split())
        frases.append(f"{'Tampoco hay' if frases else 'No hay'} recepciones de {dicho}: los datos llegan hasta el "
                      f"{fmt_date(data_max.isoformat())}.")
        sugerencias.append({"label": "Lo de hoy", "question": "kilos de hoy"})

    temporadas = [str(x) for x in cats.get("NombreTemporada") or []]
    for a, b in TEMPORADA_ESCRITA_RE.findall(t):
        escrita = f"{a}-{b if len(b) == 4 else a[:2] + b}"
        if temporadas and escrita not in temporadas:
            frases.append(f"No tenemos datos de la temporada {escrita}: hay de {_lista_es(sorted(temporadas))}.")
            sugerencias += [{"label": f"Temporada {x}", "question": f"kilos de la temporada {x}"} for x in sorted(temporadas)]
            break

    for m in NOMBRADO_RE.finditer(t):
        col, el, los = CUAL[m[1]]
        resto = m[2].split()
        while resto and resto[0] in ("de", "del"):
            resto.pop(0)
        nombre = []
        for w in resto:
            if w in NO_ES_NOMBRE and w not in ("la", "el", "los", "las"):
                break
            nombre.append(w)
        nombre = " ".join(nombre)
        sin_articulos = [w for w in nombre.split() if w not in ("la", "el", "los", "las")]
        # Sin nombre ("kilos por planta"), un número (planilla, lote) o algo que el catálogo sí reconoce
        if not sin_articulos or any(w.isdigit() for w in sin_articulos) or _singular_fruta(sin_articulos[0]) \
                or find_entities(nombre, cats) or find_entities(" ".join(resto), cats) or detect_group(nombre, {}) \
                or parse_dates(nombre, data_max):
            continue
        valores = sorted(str(v) for v in cats.get(col) or [])
        frases.append(f"No encontré {el} «{' '.join(sin_articulos)}» en los datos. "
                      f"{los} con recepción son {_lista_es(valores)}.")
        sugerencias.append({"label": f"Kilos por {m[1]}", "question": f"kilos por {m[1]}"})
        break

    if not frases:
        return None
    return {"title": "No hay datos de eso", "lead": " ".join(frases), "suggestions": sugerencias[:4]}
RESTRINGIDO = ("Esa información no se entrega por este chat: no muestro clientes, etiquetas, naves, notas de venta ni "
               "órdenes de embarque. Sí puedo darte kilos, cajas, calibres, categorías, existencia y envases de tu fruta.")


def _avance(t: str, context: dict, cats: dict, data_max: date) -> dict:
    """Cuánto se recibió, cuánto se procesó y cuánto queda en la planta sin procesar, con los mismos
    filtros. Sin temporada ni fechas se usa la temporada actual: la recepción de las anteriores no está completa."""
    reset = pregunta_nueva_re.search(t)
    filters = {} if reset else {k: v for k, v in context.items() if not k.startswith("_")}
    dates = parse_dates(t, data_max)
    if dates:
        filters["desde"], filters["hasta"] = dates
    _fusionar(filters, find_entities(t, cats))
    filters = {k: v for k, v in filters.items() if v}
    # Aquí la temporada actual va siempre que falte el período, aunque el chat venga en histórico:
    # la recepción de las temporadas anteriores no está completa y el avance no se podría calcular
    if not any(k in filters for k in ("desde", "hasta", "NombreTemporada", "Semana")) and cats.get("temporada_actual"):
        filters["NombreTemporada"] = _estado.inferida = cats["temporada_actual"]

    proceso, existencia = dominios.PROCESO, dominios.EXISTENCIA
    recibido = rf.resumen(filters)["kilos"] or 0
    fp = proceso.separar(filters)[0]
    procesado = proceso.resumen(fp)["valores"]["Kilos"] or 0
    abierto = (proceso.sin_base(fp) or {}).get("principal") or 0
    en_planta = existencia.resumen({**existencia.separar(filters)[0], "Origen": "Recepcion"})["valores"]["Kilos"] or 0
    _estado.dom = None
    chips = _filter_chips(filters)
    if not recibido and not procesado:
        return _reply({"title": "Sin resultados", "lead": "No encontré fruta recibida ni procesada con estos filtros.",
                       "filters": chips, "suggestions": [{"label": "Quitar filtros", "question": "sin filtros, resumen"}]},
                      filters)
    points = []
    if procesado > recibido:
        points.append("Lo procesado supera a lo recibido: la recepción de este período no está completa en la base, "
                      "así que aquí el avance no se puede calcular.")
    else:
        points.append(f"De lo recibido, {_pct(round(100 * procesado / recibido, 1))} ya está procesado "
                      "en procesos cerrados.")
    points.append("Lo recibido incluye los traslados entre plantas; lo que queda en planta es la existencia de hoy.")
    return _reply({
        "title": "Avance de la fruta",
        "lead": (f"Se recibieron {fmt_int(recibido)} kg y se procesaron {fmt_int(procesado)} kg en procesos cerrados. "
                 f"Quedan {fmt_int(en_planta)} kg en planta sin procesar."),
        "stats": [
            {"label": "Recibido", "value": f"{fmt_int(recibido)} kg"},
            {"label": "Procesado (cerrado)", "value": f"{fmt_int(procesado)} kg"},
            {"label": "En procesos abiertos", "value": f"{fmt_int(abierto)} kg"},
            {"label": "En planta sin procesar", "value": f"{fmt_int(en_planta)} kg"},
        ],
        "points": points,
        "filters": chips,
        "suggestions": [{"label": "Proceso por variedad", "question": "kilos procesados por variedad"},
                        {"label": "Existencia por variedad", "question": "existencia por variedad"}],
    }, filters)


# ---------- otros dominios (proceso…): las mismas respuestas, con las medidas de cada uno ----------
#
# La recepción conserva sus funciones propias (arriba). Los demás dominios se declaran en
# `dominios.py` y se responden aquí, sin código por dominio: totales, desgloses, panorama y comparación.

def _cifra(valores: dict, medida: str, unidad: str = "", razon: str | None = None) -> str:
    texto = fmt_int(valores.get(medida) or 0) + (f" {unidad}" if unidad else "")
    if razon and valores.get(razon) is not None:
        texto += f" ({_pct(valores[razon])})"
    return texto


def _filtros_dom(dom, filters: dict) -> tuple[dict, list, list]:
    """Los filtros que el dominio aplica, sus etiquetas y el aviso de los que no tiene."""
    propios, ajenos = dom.separar(filters)
    avisos = []
    chips = [c for col in dict.fromkeys(ajenos)
             for c in _filter_chips({k: v for k, v in filters.items() if k in (col, "!" + col)})]
    if chips:
        avisos.append(f"Los datos de {dom.nombre} no tienen {'este filtro' if len(chips) == 1 else 'estos filtros'}, "
                      f"así que no se {'aplicó' if len(chips) == 1 else 'aplicaron'}: {_lista(chips)}.")
    return propios, _filter_chips(propios), avisos


def _totales_dom(dom, filters: dict, group: str | None, limit: int = 50) -> dict:
    """Resumen (sin agrupar) o ranking (agrupado) de un dominio distinto de la recepción."""
    tx = dom.textos
    u = tx.get("unidad", "kg")
    propios, chips, avisos = _filtros_dom(dom, filters)
    if group and group not in dom.grupos:
        nombre = GROUP_NAMES[group][0]
        return _reply({
            "title": f"Sin desglose por {nombre}",
            "lead": f"Los datos de {dom.nombre} no se pueden desglosar por {nombre}. "
                    f"Sí por {_lista([GROUP_NAMES[g][0] for g in dom.grupos])}.",
            "filters": chips,
        }, filters)

    s = dom.resumen(propios)
    if not s["n"]:
        fuera = _fuera_de_temporada(filters, group, limit)
        if fuera:
            return fuera
        return _reply({
            "title": "Sin resultados",
            "lead": tx["sin_datos"],
            "points": avisos,
            "filters": chips,
            "suggestions": [{"label": "Quitar filtros", "question": "sin filtros, resumen"}],
        }, filters)

    v = s["valores"]
    principal = dom.medidas[0][0]
    total = v[principal]
    periodo = f"{fmt_date(s['desde'])} al {fmt_date(s['hasta'])}"
    stats = [{"label": etiqueta, "value": _cifra(v, medida, unidad, razon)}
             for etiqueta, medida, unidad, razon in dom.destacadas]
    stats.append({"label": dom.conteo[0], "value": fmt_int(s["n"])})
    nota = []
    if dom.nota_base and not dom.base:
        nota = [{"label": dom.nota_base, "value": tx.get("nota", "")}]
    elif dom.nota_base:
        fuera = dom.sin_base(propios) or {}
        nota = [{"label": dom.nota_base,
                 "value": (f"{fmt_int(fuera['n'])} {tx['fuera']} ({fmt_int(fuera['principal'])} {u})" if fuera.get("n")
                           else "no queda ninguno fuera con estos filtros")}]

    if not group:
        destacada = dom.destacadas[1] if len(dom.destacadas) > 1 else None
        lead = f"{tx['hecho']} {fmt_int(total)} {u} en {fmt_int(s['n'])} {dom.conteo[0].lower()}."
        if destacada and destacada[3] and v.get(destacada[3]) is not None:
            lead += (f" De ellos, {fmt_int(v[destacada[1]])} {u} ({_pct(v[destacada[3]])}) "
                     f"fueron de {destacada[0].lower()}.")
        return _reply({
            "title": tx["resumen"],
            "lead": lead,
            "stats": stats,
            "details": [{"label": "Período con datos", "value": periodo},
                        *[{"label": etiqueta, "value": _cifra(v, medida, unidad, razon)}
                          for etiqueta, medida, unidad, razon in dom.detalles],
                        *nota],
            "points": avisos,
            "filters": _chips_periodo(chips, filters, periodo) if dom.clave not in SIN_TEMPORADA else chips,
            "suggestions": _suggestions(None, filters),
        }, filters)

    # Igual que en recepción: se trae la tabla completa y se muestran las primeras `limit` filas
    completa = {**dom.agrupado(group, propios, MAX_FILAS_TABLA), "tiempo": group in dominios.TIEMPO}
    table = _aplicar_vista({**completa, "vista": {}, "mostradas": limit})
    singular, plural = GROUP_NAMES[group]
    n, rows = completa["total"], completa["rows"]
    k = completa["columns"].index(principal)
    points = list(avisos)
    if group in dominios.TIEMPO:
        best = max(rows, key=lambda row: row[k] or 0)
        lead = (f"Hubo {tx['evento']} en {n} {plural if n != 1 else singular}, "
                f"con {fmt_int(total)} {u} {tx['participio']} en total.")
        points += [
            f"{singular.capitalize()} con más {u}: {best[0]}, con {fmt_int(best[k])} {u}.",
            f"Promedio: {fmt_int(total / n if n else 0)} {u} por {singular} con {tx['evento']}.",
        ]
    else:
        first = rows[0]
        lead = (f"{n} {plural if n != 1 else singular} suman {fmt_int(total)} {u} {tx['participio']}. "
                f"Lidera {first[0]} con {fmt_int(first[k])} {u} ({_pct(first[-1])}).")
    detalles = list(nota)
    if group not in dominios.TIEMPO and n:
        detalles.insert(0, {"label": f"Promedio por {singular}", "value": f"{fmt_int(total / n)} {u}"})
    out = _reply({
        "title": f"{tx['medida'].capitalize()} por {singular}",
        "lead": lead,
        "stats": [*stats, {"label": plural.capitalize(), "value": fmt_int(n)}],
        "details": detalles,
        "points": points,
        "filters": (_chips_periodo(chips, filters, periodo) if dom.clave not in SIN_TEMPORADA
                    else chips or [f"Todo el registro ({periodo})"]),
        "suggestions": _suggestions(group, filters),
    }, filters, table)
    out["_tabla_completa"] = completa
    return out


def _panorama_dom(dom, filters: dict) -> dict:
    """Pregunta abierta sobre un dominio: sus totales, quiénes pesan más y el día más alto."""
    tx = dom.textos
    u = tx.get("unidad", "kg")
    out = _totales_dom(dom, filters, None)
    a = out["answer"]
    if not a.get("stats"):
        return out
    propios, _ = dom.separar(filters)
    principal = dom.medidas[0][0]
    points = list(a.get("points") or [])
    completa = None
    grupos = [g for g in ("Especie", "Productor", "Variedad", "Facilitie")
              if not isinstance(propios.get(_col_de_grupo(g)), str)][:2]
    for g in grupos:
        tabla = dom.agrupado(g, propios, MAX_FILAS_TABLA)
        if not tabla["rows"]:
            continue
        if completa is None:
            completa = (g, tabla)
        k = tabla["columns"].index(principal)
        singular, plural = GROUP_NAMES[g]
        primeros = [f"{r[0]} con {fmt_int(r[k])} {u} ({_pct(r[-1])})" for r in tabla["rows"][:3]]
        points.append(f"{'Principales ' + plural if len(primeros) > 1 else singular.capitalize()}: "
                      + _lista(primeros) + ".")
    por_dia = dom.agrupado("Fecha", propios, MAX_FILAS_TABLA)
    if len(por_dia["rows"]) > 1:
        k = por_dia["columns"].index(principal)
        mayor = max(por_dia["rows"], key=lambda r: r[k] or 0)
        points.append(f"Día de mayor {tx['evento']}: {mayor[0]}, con {fmt_int(mayor[k])} {u}.")

    opciones = [g for g in ("Productor", "Especie", "Variedad", "Fecha") if not completa or g != completa[0]][:3]
    a = {**a, "title": tx["panorama"], "points": points,
         "filters": a.get("filters") or [f"Todo el registro ({a['details'][0]['value']})"],
         "suggestions": [*[{"label": f"Por {GROUP_NAMES[g][0]}", "question": f"por {GROUP_NAMES[g][0]}"} for g in opciones],
                         *_otros_periodos("panorama")]}
    table = None
    if completa:
        llena = {**completa[1], "tiempo": False}
        table = _aplicar_vista({**llena, "vista": {}, "mostradas": 50})
    out = _reply(a, filters, table)
    if completa:
        out["_tabla_completa"] = llena
    out["_panorama"] = True
    return out


def _compare_dom(dom, A: dict, B: dict, la: str, lb: str, group, shared: dict, new_context: dict) -> dict:
    """La comparación de dos lados con las medidas de un dominio distinto de la recepción."""
    tx = dom.textos
    u = tx.get("unidad", "kg")
    pa, pb = dom.separar(A)[0], dom.separar(B)[0]
    sa, sb = dom.resumen(pa), dom.resumen(pb)
    chips = _filtros_dom(dom, shared)[1]
    if not sa["n"] and not sb["n"]:
        return _reply({"title": f"{la} vs {lb}", "lead": tx["sin_datos"], "filters": chips}, new_context)

    principal = dom.medidas[0][0]
    ka, kb = sa["valores"][principal] or 0, sb["valores"][principal] or 0
    v = _var(ka, kb)
    if ka and kb and ka != kb:
        (mayor, menor), (kmay, kmen) = ((la, lb), (ka, kb)) if ka > kb else ((lb, la), (kb, ka))
        new_context["_compare"]["nota"] = (
            f"{mayor} {tx['accion']} {_pct(abs(_var(kmay, kmen)))} más que {menor}; "
            f"{menor} {tx['accion']} {_pct(abs(_var(kmen, kmay)))} menos que {mayor}."
        )
    if ka == kb:
        lead = f"{la} y {lb} tienen lo mismo: {fmt_int(ka)} {u} {tx['participio']}."
    else:
        mayor, menor = (la, lb) if ka > kb else (lb, la)
        lead = (f"{la} {tx['accion']} {fmt_int(ka)} {u} y {lb} {fmt_int(kb)} {u}: "
                f"{mayor} tiene {fmt_int(abs(ka - kb))} {u} más que {menor}.")
    stats = [
        {"label": la, "value": f"{fmt_int(ka)} {u}"},
        {"label": lb, "value": f"{fmt_int(kb)} {u}"},
        {"label": "Diferencia", "value": f"{'+' if ka - kb > 0 else ''}{fmt_int(ka - kb)} {u} ({_fmt_var(v)})"},
    ]

    if group and group in dom.grupos:
        ta, tb = dom.agrupado(group, pa, 500), dom.agrupado(group, pb, 500)
        k = ta["columns"].index(principal)
        by_a = {r[0]: r[k] or 0 for r in ta["rows"]}
        by_b = {r[0]: r[k] or 0 for r in tb["rows"]}
        if group == "Fecha":
            keys = sorted(set(by_a) | set(by_b), key=lambda x: x[6:] + x[3:5] + x[:2])
        else:
            keys = sorted(set(by_a) | set(by_b), key=lambda x: -max(by_a.get(x, 0), by_b.get(x, 0)))
        singular = GROUP_NAMES[group][0]
        rows = [[x, by_a.get(x, 0), by_b.get(x, 0), by_a.get(x, 0) - by_b.get(x, 0),
                 _var(by_a.get(x, 0), by_b.get(x, 0))] for x in keys]
        table = {"columns": [singular.capitalize(), f"{la} ({u})", f"{lb} ({u})", "Diferencia", "Var. %"],
                 "rows": rows, "total": len(rows), "tiempo": group == "Fecha",
                 "measures": [f"{la} ({u})", f"{lb} ({u})", "Diferencia", "Var. %"]}
        movers = sorted((r for r in rows if r[3]), key=lambda r: -abs(r[3]))[:3]
        points = [f"{r[0]}: {'+' if r[3] > 0 else ''}{fmt_int(r[3])} {u} ({_fmt_var(r[4])})" for r in movers]
        if points:
            points.insert(0, "Mayores diferencias:")
        title = f"{la} vs {lb} por {singular}"
    else:
        group = None
        va, vb = sa["valores"], sb["valores"]
        rows = []
        for nombre in (dom.conteo[0], *[m[0] for m in dom.medidas]):
            a, b = int(round(va.get(nombre) or 0)), int(round(vb.get(nombre) or 0))
            rows.append([nombre, a, b, a - b, _var(a, b)])
        for nombre, _, _ in dom.razones:
            # Entre porcentajes la diferencia va en puntos; la variación relativa no dice nada
            a, b = va.get(nombre), vb.get(nombre)
            rows.append([nombre, a, b, round(a - b, 1) if a is not None and b is not None else None, None])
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
        "title": f"{tx['resumen'].split()[-1].capitalize()} · {title}",
        "lead": lead,
        "stats": stats,
        "points": points,
        "filters": chips,
        "suggestions": suggestions,
    }, new_context, table)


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
        # Igual que en una consulta simple: el lado que no trae período es de la temporada actual
        for lado in (A, B):
            _temporada_por_defecto(lado)
        diff ={k for k in _keys(A) | _keys(B) if _key_value(A, k) != _key_value(B, k)}
        la, lb = _side_label(A, diff), _side_label(B, diff)
    elif stored and (group or re.fullmatch(r"(la\s+)?compar\w*(\s+general)?", t.strip(" ?¿!."))):
        # Desglose ("por variedad") o vuelta a la vista general de la comparación anterior
        A, B, la, lb = stored["a"], stored["b"], stored["la"], stored["lb"]
        _estado.inferida = stored.get("inferida")  # la temporada de esa comparación la había puesto el chat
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
    if _inferida():
        new_context["_compare"]["inferida"] = _inferida()
    if _dom():
        return _compare_dom(_dom(), A, B, la, lb, group, shared, new_context)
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
GRUPOS_ESPECIALES = ("Envase", "TipoFruta", "Cuartel", "GrupoVariedad", "TipoRecepcion", "Linea", "Turno", "TipoProceso",
                     "Calibre", "Categoria", "Embalaje", "Movimiento", "Bodega", "Origen")
# Palabras con las que una pregunta de otro dominio pide cifras
MEDIDA_DOM_RE = re.compile(r"\b(kilos?|kg|cuant\w*|total\w*|resumen|cajas|rendimiento\w*|porcentajes?|mermas?|desechos?"
                           r"|pallets?|existencias?|stock|inventario|saldos?|envases?|totes?|bins?|calibres?|categorias?"
                           r"|que hay|queda\w*|curva"
                           r"|descartes?|exportacion|exportable|comercial|proces(ad\w+|aron|o|amos))\b|%")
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
        crudo = src.get(campo)
        value = _resolve(crudo, cats.get(col))
        if value:
            f[col] = value
        elif isinstance(crudo, str) and re.search(r"[;,]", crudo):
            # El modelo a veces anota varios valores juntos ("CEREZAS; CIRUELAS")
            varios = [v for v in (_resolve(parte, cats.get(col)) for parte in re.split(r"[;,]", crudo)) if v]
            varios = list(dict.fromkeys(varios))
            if varios:
                f[col] = varios[0] if len(varios) == 1 else varios
    lote = src.get("lote")
    if isinstance(lote, str) and re.fullmatch(r"[A-Za-z]{0,2}\d{3,}", lote.strip()):
        f["Lote"] = lote.strip().upper()
    semana = str(src.get("semana") or "").strip()
    if semana.isdigit() and 1 <= int(semana) <= 53:
        f["Semana"] = int(semana)
    return f


DUDA_RE = re.compile(r"\b(de donde (sale|sacas|salio|viene)|(ese|esa|eso|esos|esas|este|esta|esto) "
                     r"(numero|cifra|dato|total|resultado|valor)|estas segur\w+|no me (calza|cuadra)|como lo calcul\w+)\b")
# Palabras con las que una pregunta nombra una fecha o un período
FECHA_RE = re.compile(r"\d{1,2}[-/.]\d{1,2}|\b20\d{2}\b|\b(hoy|ayer|anteayer|semanas?|mes|meses|ano|anos|dias?|quincena|fechas?|trimestre|semestre"
                      r"|ultim\w+|pasad\w+|recient\w+|actual|lunes|martes|miercoles|jueves|viernes|sabado|domingo|finde|"
                      + "|".join(MONTHS) + r")\b")
# Cada fecha que nombra el texto: "el 01-10-2026", "el 15", "noviembre", "el lunes", "ayer"...
_FECHA_SUELTA_RE = re.compile(r"(?:\b(?:el|al|del)\s+)?\d{1,2}[-/.]\d{1,2}(?:[-/.]\d{2,4})?"
                              r"|\b(?:el|al|del)\s+\d{1,2}\b(?![-/.]\d)"
                              r"|\b(?:" + "|".join(MONTHS) + r"|lunes|martes|miercoles|jueves|viernes|sabado|domingo"
                              r"|hoy|ayer|anteayer)\b")


def _una_sola_fecha(t: str) -> bool:
    """¿El texto nombra una sola fecha? («desde el 01-10-2026» sí; «desde el 1 hasta el 15 de noviembre» no)."""
    return len(_FECHA_SUELTA_RE.findall(t)) <= 1
VOLVER_A_RE = re.compile(r"\b(vuelve a|volver a|volvamos a|repite|repiteme)\b.*\b(consulta|pregunta|lo de|la de|el de)\b"
                         r"|\b(primera|segunda|tercera) (consulta|pregunta)\b")
VOLVER_RE = re.compile(r"\b(vuelve|volver|volvamos|repite|repiteme|otra vez|de nuevo|de antes|como antes"
                       r"|(primera|segunda|tercera|anterior) (consulta|pregunta)|(consulta|pregunta) (anterior|inicial|de antes))\b")
pregunta_nueva_re = re.compile(r"\b(sin filtros?|limpia\w*|todo el registro|todas las fechas|desde cero|en general)\b")


GRUPOS_TIEMPO = {"Fecha", "Semana", "Mes"}
# Palabras de temporada que no son fechas ("esta temporada con la pasada")
_SOLO_TEMPORADA_RE = re.compile(r"\b(esta|la|de la|esa)?\s*(temporada|campana)\s*(actual|pasada|anterior)?\b"
                                r"|\b(la|el) (pasad[ao]|anterior)\b")


def _habla_de_fechas(t: str) -> bool:
    """¿La pregunta nombra un período (mes, día, semana, fecha)? La temporada sola no cuenta."""
    resto = _SOLO_TEMPORADA_RE.sub(" ", t)
    return bool(FECHA_RE.search(resto) or re.search(r"\b(" + "|".join(MESES_CORTOS) + r")\b", resto))


def _mencionado(value, t: str) -> bool:
    """¿El texto nombra este valor? Tolera plurales y faltas ("serezas" ≈ CEREZAS)."""
    tokens = re.findall(r"[a-z0-9]+", t)
    words = [w for w in re.findall(r"[a-z0-9]+", norm(str(value))) if len(w) >= 4 and w not in STOP_TOKENS]
    words = words or re.findall(r"[a-z0-9]+", norm(str(value)))
    for w in words:
        # Una falta cambia una letra, no el largo de la palabra: "santa" no es "santina"
        parecidas = [x for x in tokens if abs(len(x) - len(w)) <= 1]
        if w in tokens or w.rstrip("s") in tokens or difflib.get_close_matches(w, parecidas, n=1, cutoff=0.8):
            return True
    return False


SEPARADOR_RE = re.compile(r"\s*,\s*|\s+(?:y|e|o|u|ni)\s+")
# (solo cuenta si lo que sigue es un nombre del catálogo: "quita los envases" sigue siendo un ajuste de columnas)
EXCLUIR_RE = re.compile(r"\b(menos|excepto|salvo|sin contar|sin considerar|sin incluir|excluyendo|excluye|excluir"
                        r"|que no sean?|aparte de|quitando|descontando|elimina\w*|saca\w*|quita|deja fuera a?|fuera"
                        r"|sin)\b")
UN_VALOR = ("NombreTemporada",)   # campos donde no tiene sentido nombrar varios
# Pide la lista de algo: "cuáles son los productores", "qué especies reciben", "lista de plantas", "a qué
# productores tengo acceso"
LISTA_RE = re.compile(r"\b(cuales son|cuales|que|lista(do)?( de)?|dime|nombra\w*|muestrame|ver|conocer)\s+(los |las |sus )?"
                      r"(productores|plantas|centrales|packings|especies|variedades|huertos|predios|transportistas|lotes)\b"
                      r"|\b(tengo|tenemos|tiene) acceso\b|\bpuedo ver\b")
# El chat no limita los datos por usuario: quien entra ve toda la vista (ver main.py, auth)
ACCESO_RE = re.compile(r"\b(tengo|tenemos|tiene) acceso\b|\bpuedo (ver|consultar)\b|\bmis (productores|datos|plantas)\b")
ACCESO_NOTA = ("El chat no limita los datos por usuario: todos los que ingresan ven la misma información, "
               "que es la de todo el grupo.")
AMBOS_RE = re.compile(r"\b(ambos|ambas|los dos|las dos|juntos|juntas|sumados|sumadas|en conjunto)\b")
COLUMNA_DE_CAMPO = {campo: col for col, campo in CAMPO_DE_COLUMNA.items()}


def _ambos(t: str, context: dict, own: dict) -> dict | None:
    """"¿y de ambos?" tras dos preguntas que solo difieren en un campo: ese campo con los dos valores.
    Devuelve {"filtros": {...}, "grupo": clave de desglose o None}, o None si no aplica."""
    if not AMBOS_RE.search(t):
        return None
    turnos = [x for x in (context.get("_turnos") or []) if isinstance(x, dict) and isinstance(x.get("filtros"), dict)]
    if len(turnos) < 2:
        return None
    a, b = turnos[-2]["filtros"], turnos[-1]["filtros"]
    distintos = [k for k in set(a) | set(b) if a.get(k) != b.get(k)]
    if not distintos:
        return None
    if set(distintos) <= {"desde", "hasta"}:
        # Dos períodos ("noviembre" y "diciembre"): de la primera fecha a la última
        desdes = [x for x in (a.get("desde"), b.get("desde")) if x]
        hastas = [x for x in (a.get("hasta"), b.get("hasta")) if x]
        if len(desdes) == 2 and len(hastas) == 2:
            # Desglose por mes si son dos meses distintos: el total de ambos y cada mes en la tabla
            meses = {x[:7] for x in desdes + hastas}
            return {"filtros": {"desde": min(desdes), "hasta": max(hastas)}, "grupo": "Mes" if len(meses) > 1 else None}
        return None
    if len(distintos) != 1:
        return None  # cambió más de una cosa: no está claro qué juntar
    col = COLUMNA_DE_CAMPO.get(distintos[0])
    va, vb = a.get(distintos[0]), b.get(distintos[0])
    if not col or not va or not vb or (own.get(col) and own[col] not in (va, vb)):
        return None  # uno de los dos no tenía ese filtro, o la pregunta nombra otra cosa
    valores = [v for x in (va, vb) for v in (x if isinstance(x, list) else [x])]
    grupos = _dom().grupos if _dom() else rf.GROUP_COLUMNS
    grupo = next((k for k, (expr, _) in grupos.items() if expr == col), None)
    return {"filtros": {col: list(dict.fromkeys(valores))}, "grupo": grupo}


# Seguimiento que solo agrega un filtro ("¿y en tuniche?", "solo de puquillay", "ahora las ciruelas")
SIGUE_FILTRO_RE = re.compile(r"(y|e|ahora|solo|pero|y solo|y ahora)\b.*")
PIDE_TOTAL_RE = re.compile(r"\b(total\w*|cuant\w*|resumen|suma\w*|en general|sin desglose)\b")


def _varios_y_excluidos(f: dict, t: str, cats: dict) -> None:
    """Completa `f` con lo que el texto dice y un solo valor por campo no alcanza a expresar:
    varios valores ("cerezas y ciruelas" → lista) y exclusiones ("todo menos cerezas" → clave "!Especie")."""
    corte = None
    for m in EXCLUIR_RE.finditer(t):
        # La palabra de exclusión vale solo si lo que sigue es un nombre del catálogo ("sin filtros" no lo es)
        if _empieza_con_nombre(SEPARADOR_RE.split(t[m.end():].strip())[0], cats):
            corte = m
            break
    cabeza, cola = (t[:corte.start()], t[corte.end():]) if corte else (t, "")

    def nombrados(texto: str) -> dict:
        out: dict = {}
        for parte in SEPARADOR_RE.split(texto):
            for col, valor in find_entities(parte, cats).items():
                if col not in UN_VALOR and valor not in out.setdefault(col, []):
                    out[col].append(valor)
        return out

    for col, valores in nombrados(cabeza).items():
        if len(valores) > 1:
            f[col] = valores
    fuera = nombrados(cola)
    primeras = set(find_entities(SEPARADOR_RE.split(cola.strip())[0], cats)) if cola else set()
    for col, valores in fuera.items():
        if col in primeras:
            f["!" + col] = valores
            # Lo excluido no puede quedar además como filtro (el modelo suele anotarlo así)
            if f.get(col) in valores or (isinstance(f.get(col), list) and set(f[col]) <= set(valores)):
                f.pop(col)
    # Lo nombrado solo en la parte excluida tampoco puede quedar como filtro de otro campo: en «kilos por
    # especie sin contar tuniche» se excluye la planta, y el modelo a veces anotaba además el predio
    # TUNICHE FRUIT (la consulta quedaba en un solo predio en vez de todo menos Tuniche)
    if cola and any(k.startswith("!") for k in f):
        for col in [k for k in list(f) if k in rf.CATALOG_COLUMNS and k not in UN_VALOR]:
            valores = f[col] if isinstance(f[col], list) else [f[col]]
            if all(_mencionado(v, cola) and not _mencionado(v, cabeza) for v in valores):
                log.info("Filtro quitado por estar en lo excluido: %s = %s", col, f[col])
                ia.anotar("filtro_excluido_quitado", {col: f[col]})
                f.pop(col)


ANTES_DEL_NOMBRE = {"el", "la", "los", "las", "lo", "de", "del", "a", "al", "un", "una", "planta", "packing", "central",
                    "facility", "productor", "productores", "especie", "variedad", "huerto", "predio", "transportista",
                    "grupo", "fruta", "csg"}


def _empieza_con_nombre(texto: str, cats: dict) -> bool:
    """¿El texto parte nombrando algo del catálogo? ("cerezas en diciembre" sí; "entregaron cerezas" no)."""
    palabras = texto.split()
    while palabras and palabras[0] in ANTES_DEL_NOMBRE:
        palabras.pop(0)
    for k in range(1, min(4, len(palabras)) + 1):
        hallado = {c: v for c, v in find_entities(" ".join(palabras[:k]), cats).items() if c not in UN_VALOR}
        if hallado:
            # La primera palabra tiene que ser parte del nombre
            sin_primera = find_entities(" ".join(palabras[1:k]), cats) if k > 1 else {}
            return any(sin_primera.get(c) != v for c, v in hallado.items())
    return False


def _fusionar(filters: dict, propios: dict) -> None:
    """Suma los filtros de esta pregunta a los que venían del chat. Incluir un campo anula su
    exclusión anterior, y al revés ("solo cerezas" y luego "todo menos cerezas")."""
    for k in propios:
        filters.pop(k[1:] if k.startswith("!") else "!" + k, None)
    filters.update(propios)


def _sin_copias(f: dict, context: dict, t: str) -> None:
    """Quita filtros que el modelo agregó por su cuenta y el usuario no dijo.

    Al ver los filtros anteriores, a veces los repite en una pregunta nueva, o agrega la
    temporada actual sin que se la pidan. Si de verdad continúa la pregunta anterior, esos
    filtros ya vienen en el contexto, así que quitarlos aquí no pierde nada.
    """
    for col in list(f):
        if col in ("desde", "hasta", "Lote", "Semana") or isinstance(f[col], list):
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
    # «Soy de Persica»: la IA a veces anota la planta PACKING PERSICA. Si el texto no dice «planta»/«packing»
    # pegado al nombre, es el productor (la misma lectura que hacen las reglas con los nombres compartidos)
    if own.get("Facilitie") and not own.get("Productor"):
        leido = find_entities(t, cats)
        if leido.get("Productor") and not leido.get("Facilitie") and \
                set(re.findall(r"[a-z0-9]{5,}", norm(str(own["Facilitie"])))) & set(re.findall(r"[a-z0-9]{5,}", norm(leido["Productor"]))):
            ia.anotar("filtro_corregido", {"modelo": {"Facilitie": own["Facilitie"]}, "reglas": {"Productor": leido["Productor"]}})
            own.pop("Facilitie")
            own["Productor"] = leido["Productor"]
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
        # Tampoco vale un filtro que la pregunta no nombra con ninguna de sus palabras: el modelo a veces
        # agrega una planta o un productor por su cuenta
        for col in [c for c in own if c in rf.CATALOG_COLUMNS and c != "NombreTemporada" and isinstance(own[c], str)]:
            if not _mencionado(own[col], t):
                log.info("Filtro descartado (la pregunta no lo nombra): %s = %s", col, own[col])
                ia.anotar("filtros_descartados", {col: own[col]})
                own.pop(col)
    # Campos y desgloses que el modelo no conoce (envase, tipo de fruta, cuartel, grupo de variedad,
    # tipo de recepción): se leen del texto
    for col, valor in find_entities(t, cats).items():
        # Nombres que la pregunta trae y el modelo no anotó: los que solo existen en otro dominio (no los
        # conoce) y, desde que puede omitir campos, alguno que se le pasa ("…recibió tuniche en diciembre")
        par = {"Facilitie": "Productor", "Productor": "Facilitie"}.get(col)
        # ("grupo santa rosa" es el grupo productor, no además el productor del mismo nombre)
        if col not in rf.SPECIAL_COLUMNS and not (par and par in own) \
                and not (col == "Productor" and "NombreGrupoProductor" in own) \
                and (_dom() or (intent in ("resumen", "ranking", "panorama") and not COMPARE_RE.search(t))) \
                and not (col == "NombreTemporada" and re.search(r"\b(pasada|anterior)\b", t)):
            own.setdefault(col, valor)
        # "la temporada pasada" se lee del texto: el modelo a veces anota la actual
        if col == "NombreTemporada" and TEMPORADA_PREVIA_RE.search(t) and intent != "comparar":
            own[col] = valor
        if col in rf.SPECIAL_COLUMNS:
            own[col] = valor
            # si el nombre del cuartel o del grupo trae el de una variedad o especie, ese no es otro filtro
            for otra in ("Variedad", "Especie"):
                if isinstance(own.get(otra), str) and norm(own[otra]) in norm(str(valor)) and col != "Envase":
                    own.pop(otra)
    escrito_grupo = detect_group(t, {})
    # Al modelo se le enseñó la recepción: una consulta de otro dominio a veces la toma por ajena al chat
    if _dom() and intent in ("otro", "ayuda", "aclarar", "planilla", "ultima_planilla") and MEDIDA_DOM_RE.search(t) \
            and (dominios.nombrado(t) or escrito_grupo or own):
        group = group or (escrito_grupo if escrito_grupo in _dom().grupos else None)
        intent = "ranking" if group else "resumen"
    if escrito_grupo in GRUPOS_ESPECIALES and intent in ("resumen", "ranking", "conversar", "panorama", "aclarar", "otro"):
        intent, group = "ranking", escrito_grupo
    # "¿cuáles son las plantas?", "¿a qué productores tengo acceso?": piden la lista, que es el desglose
    # (el modelo lo tomaba como un total, o como una pregunta sobre el chat y mostraba la ayuda)
    if escrito_grupo and not group and intent in ("resumen", "ayuda", "otro", "aclarar") and LISTA_RE.search(t):
        intent, group = "ranking", escrito_grupo
    # "kilos por variedad de cerezas" → "¿y en tuniche?": la pregunta solo cambia un filtro, el desglose
    # sigue (el modelo a veces lo suelta y respondía el total sin tabla). No si pide un total.
    previa = (context.get("_tabla") or {}).get("columns") or []
    if (intent == "resumen" and not group and not escrito_grupo and not reset and own and previa
            and not context.get("_compare") and SIGUE_FILTRO_RE.fullmatch(t.strip(" ?¿!."))
            and len(t.split()) <= 6 and not PIDE_TOTAL_RE.search(t)):
        grupos = _dom().grupos if _dom() else rf.GROUP_COLUMNS
        anterior = next((k for k, (_, titulo) in grupos.items() if titulo == previa[0]), None)
        if anterior:
            intent, group = "ranking", anterior
    # Varios valores de un campo ("cerezas y ciruelas") y exclusiones ("todo menos cerezas") se leen
    # del texto: el modelo anota uno solo
    if intent != "comparar" and not COMPARE_RE.search(t):
        _varios_y_excluidos(own, t, cats)
    for col in [k for k, v in own.items() if isinstance(v, list) and not k.startswith("!")]:
        nombrados = [v for v in own[col] if _mencionado(v, t)]
        if len(nombrados) != len(own[col]):
            own.pop(col)
            if nombrados and not own.get("!" + col):
                own[col] = nombrados[0] if len(nombrados) == 1 else nombrados
    # "lote P00039" → "¿y el P00043?" → "¿y de ambos?": junta los valores que cambiaron entre las dos preguntas
    # anteriores. Los filtros del chat guardan uno solo por campo, así que sin esto quedaba solo el último.
    # (el modelo a veces lo toma como comparación; solo lo es si el usuario dice "compara", "versus"...)
    juntos = _ambos(t, context, own) if not COMPARE_RE.search(t) else None
    if juntos:
        own.update(juntos["filtros"])
        reset = False
        if intent == "comparar":
            intent = "resumen"
        if juntos.get("grupo") and not group:
            # El total de los dos arriba y cada uno en la tabla: sirve tanto si quería sumarlos como verlos
            intent, group = "ranking", juntos["grupo"]
    # "productores con más de 50 toneladas" es un desglose con condición, aunque el modelo lo lea como total
    if intent == "resumen" and not group and UMBRAL_RE.search(t) and detect_group(t, {}):
        intent, group = "ranking", detect_group(t, {})
    # Tres confusiones del modelo que se corrigen con el texto a la vista:
    # - desglosar por grupo productor cuando el usuario no dijo "grupo" ("productores con más kilos")
    if group == "GrupoProductor" and "grupo" not in t:
        group = "Productor"
    # - tomar como comentario un pedido de desglose ("¿y eso por variedad?")
    #   (salvo "¿cuál es el promedio por variedad?", que se contesta con los datos que ya hay)
    if intent == "conversar" and re.search(r"\bpor\b", t) and detect_group(t, {}) and "promedio" not in t:
        intent, group = "ranking", detect_group(t, {})
    # - y al revés: "¿cuál es el promedio por variedad?" sobre una tabla que ya está por variedad no es
    #   otra consulta; el promedio ya viene calculado en la respuesta anterior
    tabla_previa = context.get("_tabla") or {}
    if (intent == "ranking" and group and not own and context.get("_ultimo") and re.search(r"\bpromedio por\b", t)
            and tabla_previa.get("columns")
            and tabla_previa["columns"][0] == (_dom().grupos if _dom() else rf.GROUP_COLUMNS).get(group, (None, None))[1]):
        intent = "conversar"
    if (intent == "ranking" and not own and tabla_previa.get("columns") and context.get("_ultimo")
            and re.search(r"\b(puesto|lugar|posicion|numero) \d+\b|\ben el \d+\b", t) and not detect_group(t, {})):
        intent = "conversar"
    # - pedir una aclaración cuando el usuario cuestiona la respuesta anterior ("¿de dónde sale ese número?")
    if intent == "aclarar" and context.get("_ultimo") and DUDA_RE.search(t):
        intent = "conversar"
    # - inventar fechas que la pregunta no trae ("esta temporada" no es "este mes")
    if not FECHA_RE.search(t) and not VOLVER_RE.search(t):
        own.pop("desde", None)
        own.pop("hasta", None)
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
    #    o nombró un mes sin año ("en noviembre") y el modelo lo puso en otro año que el de la tabla de meses
    #    (con contexto 8192 a veces elige el noviembre anterior aunque la tabla diga el último)
    elif own.get("desde") and MES_RE.search(t) and not re.search(r"\b(19|20)\d{2}\b|\d{1,2}\s*[/-]\s*\d", t):
        dates = parse_dates(t, data_max)
        if dates and dates[0] and own["desde"][5:7] == dates[0][5:7] and own["desde"][:4] != dates[0][:4]:
            log.info("Año del mes corregido: %s → %s", own["desde"], dates[0])
            ia.anotar("fechas_corregidas", {"modelo": own["desde"], "reglas": dates[0]})
            own["desde"] = dates[0]
            if dates[1] and own.get("hasta", "")[5:7] == dates[1][5:7]:
                own["hasta"] = dates[1]
    # 3) el usuario dejó el rango abierto ("desde el 01-10-2026", "a partir de noviembre", "hasta el 15-11")
    #    y el modelo lo cerró por su cuenta (agregaba el fin de mes): manda la lectura por reglas
    #    (solo si el texto nombra UNA fecha: con dos o más, el rango lo armó la IA a partir de lo dicho)
    if "Semana" not in own and own.get("desde") and own.get("hasta") and abierto and _una_sola_fecha(t):
        dates = parse_dates(t, data_max)
        if dates and (dates[0] is None) != (dates[1] is None):
            log.info("Rango abierto respetado: %s..%s → %s..%s", own["desde"], own["hasta"], dates[0], dates[1])
            ia.anotar("fechas_corregidas", {"modelo": [own["desde"], own["hasta"]], "reglas": list(dates)})
            own.pop("desde")
            own.pop("hasta")
            own.update({k: v for k, v in zip(("desde", "hasta"), dates) if v})
    # Volver a una consulta anterior es siempre una pregunta nueva: no arrastra los filtros de la última
    if VOLVER_A_RE.search(t):
        reset = True
    # 2) "¿y en enero?", "ahora solo cerezas": por cómo empieza, continúa la pregunta anterior
    if reset and not pregunta_nueva_re.search(t) and re.match(r"(y|ahora|solo|pero|tambien|entonces)\b", t):
        reset = False
    # Una pregunta nueva deja atrás el histórico que venía del chat, salvo que lo vuelva a pedir
    if reset and not HISTORICO_RE.search(t):
        _estado.historico = False

    # Ajuste de la tabla anterior: columnas, orden o cantidad de filas, sin volver a consultar.
    # Lo que se lee del texto con reglas manda sobre lo que anotó el modelo
    tabla = context.get("_tabla")
    escrito = _leer_ajuste(t, tabla) if tabla else {}
    # «hazme un gráfico de torta» sobre la tabla anterior, sin otro filtro ni desglose: es la misma tabla en
    # gráfico (la IA a veces lo tomaba por un resumen nuevo y respondía sin tabla ni gráfico)
    nuevos = {k: v for k, v in own.items() if k != "NombreTemporada"}
    if (tabla and GRAFICO_RE.search(t) and not group and not nuevos and not _hay_ajuste(escrito)
            and intent in ("resumen", "conversar", "ajustar", "aclarar")):
        ia.anotar("intencion_corregida", {"modelo": intent, "reglas": "gráfico de la tabla anterior"})
        return _ajustar(context, {})
    if intent == "ajustar":
        ajuste = _unir_ajustes(escrito, _ajuste_plan(plan, tabla)) if tabla else {}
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
                                   "Puedo dejar solo algunas, quitar o agregar otras, ordenarla, dejar las primeras "
                                   "filas o las que cumplan una condición."},
                          context)
    elif (_hay_ajuste(escrito) and not own and not detect_group(t, {})
          and intent not in ("comparar", "planilla", "ultima_planilla")):
        return _ajustar(context, escrito)

    # Pregunta abierta ("¿cómo viene la temporada?", "¿algo llamativo esta semana?"): no pide una cifra
    # sino lo relevante. Lo marca el modelo o la forma de la pregunta
    # (si además anotó un desglose y la pregunta no tiene forma de abierta, es un desglose: "kilos mes a mes")
    if intent == "panorama" and group and not PANORAMA_RE.search(t):
        intent = "ranking"
    if intent == "panorama" or (PANORAMA_RE.search(t) and not group and not detect_group(t, {})
                                and intent in ("resumen", "ayuda", "otro", "aclarar", "conversar")):
        filters = {} if reset else {k: v for k, v in context.items() if not k.startswith("_")}
        if "desde" in own or "hasta" in own:
            filters.pop("desde", None)
            filters.pop("hasta", None)
        _fusionar(filters, own)
        return _panorama(filters)

    # Saludos, "¿qué puedes hacer?" y preguntas fuera de alcance: los redacta la IA a partir de la
    # lista fija de capacidades; si no puede, queda el texto de plantilla
    # "¿y el último?", "¿cuál fue el segundo?": es conversar sobre la tabla anterior (la IA a veces lo tomaba
    # por otra consulta o por una aclaración)
    fila_pedida = _posicion_en_tabla(t, context)
    if fila_pedida and intent != "conversar":
        ia.anotar("intencion_corregida", {"modelo": intent, "reglas": "conversar"})
        intent = "conversar"

    if intent in ("ayuda", "otro"):
        saluda = bool(re.search(r"^(hola|buenas|buenos dias|hey)\b", t))
        if intent == "otro":
            base = _charla("Eso no lo puedo responder", FUERA_DE_TEMA.format(temas=TEMAS), context)
        elif saluda:
            base = _charla("¡Hola! ¿En qué te ayudo?", SALUDO.format(temas=TEMAS), context)
        else:
            base = _charla("Sobre este chat", SOBRE_EL_CHAT.format(temas=TEMAS), context)
        if ia.redaccion_activa():
            texto = ia.rechazar(plan) if intent == "otro" else ia.ayudar(plan, saluda)
            if texto and cifras_ok(texto, {"capacidades": ia.CAPACIDADES, "ejemplos": EXAMPLES}) \
                    and not OTRO_ALFABETO_RE.search(texto):
                base["text"] = texto
        return base

    # Contrapregunta: a la pregunta le falta algo. Se guarda como pendiente para completarla con la respuesta
    if intent == "aclarar":
        texto = ia.aclarar(plan)
        # El modelo a veces cambia de idioma a mitad de frase y agrega notas suyas ("dame el detalle" salió
        # con una frase en chino): esa pregunta no se muestra, se pide el detalle con una frase fija
        if texto and OTRO_ALFABETO_RE.search(texto):
            log.warning("Aclaración descartada (otro alfabeto); se le pide de nuevo: %s", texto.replace("\n", " ")[:200])
            ia.anotar("redaccion_descartada", texto[:400])
            texto = ia.aclarar(plan)
            if texto and OTRO_ALFABETO_RE.search(texto):
                ia.anotar("redaccion_descartada", texto[:400])
                texto = None
            if not texto:
                ia.anotar("respaldo_reglas", "aclaracion")
                texto = ACLARACION_FIJA
        if not texto or not pregunta:
            return None
        return {"text": texto, "context": {**context, "_pendiente": {"pregunta": pregunta, "aclaracion": texto}}}

    # Comentario o pregunta sobre la respuesta anterior: se contesta en lenguaje natural con esos mismos datos
    if intent == "conversar":
        ultimo = context.get("_ultimo")
        if not ultimo:
            # Sin respuesta anterior es un saludo: lo escribe la IA, con la frase fija de respaldo
            saluda = bool(re.search(r"^(hola|buenas|buenos dias|hey)\b", t))
            texto = ia.ayudar(plan, saluda) if ia.redaccion_activa() else None
            if not (texto and cifras_ok(texto, {"capacidades": ia.CAPACIDADES, "ejemplos": EXAMPLES})
                    and not OTRO_ALFABETO_RE.search(texto)):
                texto = SALUDO.format(temas=TEMAS)
            return _charla("¡Hola! ¿En qué te ayudo?", texto, context)
        datos = _datos_conversar(context, t)
        if fila_pedida:
            datos = {"fila_pedida": {"lugar": fila_pedida["lugar"], "fila": fila_pedida["fila"]}}
            texto = ia.posicion(plan, datos)
        else:
            texto = ia.conversar(plan, datos)
        if not texto and not fila_pedida:
            return None
        if texto and (not cifras_ok(texto, datos) or _afirma_de_mas(texto, datos, t)):
            log.warning("Conversación descartada (cifras o afirmaciones que no están en los datos): %s",
                        texto.replace("\n", " "))
            ia.anotar("redaccion_descartada", texto[:400])
            texto = None if fila_pedida else (
                "No puedo responder eso con seguridad usando solo los datos de la respuesta anterior. "
                "Pídemelo como una consulta nueva, por ejemplo con otro desglose, otra fecha u otro filtro.")
        # Por posición: la IA tiene que nombrar la fila pedida; si no, se corrige con la frase de la tabla
        otras = [str(f[0]) for f in ((context.get("_tabla") or {}).get("rows") or [])
                 if fila_pedida and str(f[0]) != str(fila_pedida["nombre"])]
        if fila_pedida and (not texto or norm(str(fila_pedida["nombre"])) not in norm(texto)
                            or any(re.search(rf"\b{re.escape(norm(o))}\b", norm(texto)) for o in otras)):
            ia.anotar("ia_corregida", {"modelo": (texto or "")[:300], "reglas": fila_pedida["texto"]})
            texto = fila_pedida["texto"]
        return {"text": texto, "context": context}

    # Comparación, o desglose de la comparación anterior ("¿y eso por variedad?")
    stored = context.get("_compare")
    if intent == "comparar" or (stored and intent == "ranking" and group and not own and not reset):
        a, b = _plan_filters(plan.get("comparar_a"), cats), _plan_filters(plan.get("comparar_b"), cats)
        # Fechas que nadie dijo ("puquillay vs tuniche" salía con noviembre): si la pregunta no habla de
        # fechas y el chat no venía con un período, los lados comparan sin rango (vale la temporada)
        if not _habla_de_fechas(t) and not context.get("desde") and not context.get("hasta"):
            for side in (a, b):
                side.pop("desde", None)
                side.pop("hasta", None)
        # Lo dicho fuera de los lados vale para ambos ("cerezas vs ciruelas en diciembre")
        for side in (a, b):
            _anio_del_mes(side, t, data_max)  # "noviembre versus octubre": el año lo pone la tabla de meses
            _sin_copias(side, context, t)
            for k, v in own.items():
                if k in ("desde", "hasta") and ("desde" in side or "hasta" in side):
                    continue
                side.setdefault(k, v)
        split = (a, b) if a and b and a != b else None
        if not split and not (stored and group):
            return None
        # Comparar dos meses "por mes" (o dos semanas, dos días) tampoco: cada fila quedaba con un lado vacío
        if (split and group in GRUPOS_TIEMPO and a.get("desde") != b.get("desde")
                and not re.search(r"\bpor (dia|semana|mes|fecha)", t)):
            group = None
        # Comparar dos plantas "por planta" no es un desglose: es la misma comparación
        if split and group and (_col_de_grupo(group) in a or _col_de_grupo(group) in b):
            group = None
            t = re.sub(r"\bpor \w+", " ", t)
        return _compare(t, context, reset, cats, data_max, split=split, group=group)

    # Consulta separada de un pedido nuevo: solo filtra por lo que nombró el mensaje («kilos de ciruelas por planta»
    # en un «reporte de la semana pasada» traía la fruta de la pregunta anterior)
    permitidos = getattr(_estado, "permitidos", None)
    if permitidos is not None:
        for col in [c for c in own if c in rf.CATALOG_COLUMNS and c != "NombreTemporada"]:
            valores = own[col] if isinstance(own[col], list) else [own[col]]
            dados = permitidos.get(col)
            dados = dados if isinstance(dados, list) else [dados] if dados else []
            if any(v not in dados for v in valores):
                ia.anotar("filtro_no_pedido", {col: own[col]})
                own.pop(col)
    filters = {} if reset else {k: v for k, v in context.items() if not k.startswith("_")}
    if "desde" in own or "hasta" in own:
        filters.pop("desde", None)
        filters.pop("hasta", None)
    _fusionar(filters, own)

    if intent == "ultima_planilla":
        return _ultima_planilla(context)
    if intent == "planilla":
        numero = plan.get("planilla")
        if not isinstance(numero, int) or numero <= 0:
            return None
        return _planilla_numero(numero, filters, context)

    # "cuánto entregó el productor X" es un total, no un ranking de productores
    # (con varios productores nombrados sí se desglosa: "santa rosa y libertad por productor")
    if intent != "ranking" or (group and isinstance(own.get(_col_de_grupo(group)), str)):
        group = None
    top = plan.get("top")
    escrito_top = TOP_RE.search(t)
    if escrito_top:
        top = int(next(g for g in escrito_top.groups() if g))
    elif UMBRAL_RE.search(t):
        top = None
    return _totales(filters, group, top if isinstance(top, int) and 0 < top <= 500 else 50)
