"""Intérprete con IA local (Ollama).

El modelo solo traduce la pregunta a una consulta estructurada (qué filtros, qué
agrupación, qué fechas). No escribe SQL ni cifras: eso lo hace el motor de `chat.py`
con los datos reales. Si Ollama no responde o devuelve algo inválido, `interpretar`
devuelve None y el chat sigue con el motor por reglas.
"""

import calendar
import json
import logging
import os
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

from app import ejemplos

log = logging.getLogger("ia")

INTENCIONES = ["resumen", "ranking", "planilla", "ultima_planilla", "comparar", "panorama", "conversar", "ajustar",
               "aclarar",
               "ayuda", "otro"]
GRUPOS = ["ninguno", "facility", "grupo_productor", "productor", "huerto", "csg", "especie", "variedad",
          "transportista", "lote", "dia", "semana", "mes"]
CAMPOS_FILTRO = ["facility", "grupo_productor", "productor", "huerto", "csg", "especie", "variedad",
                 "transportista", "temporada", "lote", "semana"]

# Un lado de una comparación: solo los filtros que tiene sentido comparar
CAMPOS_LADO = ["facility", "grupo_productor", "productor", "huerto", "especie", "variedad", "temporada"]

_LADO = {
    "type": "object",
    "properties": {
        "desde": {"type": "string"},
        "hasta": {"type": "string"},
        **{c: {"type": "string"} for c in CAMPOS_LADO},
    },
    "required": ["desde", "hasta", *CAMPOS_LADO],
}

ESQUEMA = {
    "type": "object",
    "properties": {
        "intencion": {"type": "string", "enum": INTENCIONES},
        "agrupar_por": {"type": "string", "enum": GRUPOS},
        "desde": {"type": "string"},
        "hasta": {"type": "string"},
        **{c: {"type": "string"} for c in CAMPOS_FILTRO},
        "top": {"type": "integer"},
        "planilla": {"type": "integer"},
        "usa_filtros_anteriores": {"type": "boolean"},
        # Ajustes a la tabla: qué columnas ver o quitar y cómo ordenarla
        "columnas": {"type": "array", "items": {"type": "string"}},
        "quitar": {"type": "array", "items": {"type": "string"}},
        "ordenar_por": {"type": "string"},
        "sentido": {"type": "string", "enum": ["", "asc", "desc"]},
        # Varios pedidos en un mismo mensaje: cada uno como una pregunta completa (ver VARIAS CONSULTAS)
        "consultas": {"type": "array", "items": {"type": "string"}},
    },
    # Solo lo indispensable es obligatorio: escribir los campos vacíos tomaba 3 de los 5 segundos del paso 1
    "required": ["intencion", "agrupar_por", "desde", "hasta", "usa_filtros_anteriores"],
}

ESQUEMA_CONSULTAS = {
    "type": "object",
    "properties": {"consultas": {"type": "array", "items": {"type": "string"}}},
    "required": ["consultas"],
}

ESQUEMA_LADOS = {
    "type": "object",
    "properties": {"comparar_a": _LADO, "comparar_b": _LADO},
    "required": ["comparar_a", "comparar_b"],
}

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def activo() -> bool:
    return _env("IA_MODO", "reglas").lower() == "ollama" and bool(_env("OLLAMA_URL"))


def modelo() -> str:
    return _env("OLLAMA_MODELO", "qwen2.5:14b")


def _timeout() -> float:
    try:
        return float(_env("IA_TIMEOUT", "25"))
    except ValueError:
        return 25.0


# ---------- instrucciones para el modelo ----------

def _fechas_de_referencia(hoy: date) -> str:
    """Rangos ya calculados: los modelos chicos se equivocan sumando y restando días."""
    lunes = hoy - timedelta(days=hoy.weekday())
    mes_ini = hoy.replace(day=1)
    mes_ant_fin = mes_ini - timedelta(days=1)
    mes_ant_ini = mes_ant_fin.replace(day=1)
    filas = [
        ("hoy", hoy, hoy),
        ("ayer", hoy - timedelta(days=1), hoy - timedelta(days=1)),
        ("anteayer", hoy - timedelta(days=2), hoy - timedelta(days=2)),
        ("esta semana", lunes, hoy),
        ("la semana pasada", lunes - timedelta(days=7), lunes - timedelta(days=1)),
        ("últimos 7 días", hoy - timedelta(days=6), hoy),
        ("últimos 15 días", hoy - timedelta(days=14), hoy),
        ("últimos 30 días", hoy - timedelta(days=29), hoy),
        ("este mes", mes_ini, hoy),
        ("el mes pasado", mes_ant_ini, mes_ant_fin),
        ("este año", hoy.replace(month=1, day=1), hoy),
    ]
    # "el lunes", "el viernes pasado": el más reciente (hasta hoy) y el de la semana anterior a ese
    for i, dia in enumerate(DIAS_SEMANA):
        reciente = hoy - timedelta(days=(hoy.weekday() - i) % 7)
        filas.append((f"el {dia}", reciente, reciente))
        filas.append((f"el {dia} pasado (semana anterior)", reciente - timedelta(days=7), reciente - timedelta(days=7)))
    return "\n".join(f"- {n}: desde {a.isoformat()} hasta {b.isoformat()}" for n, a, b in filas)


DIAS_SEMANA = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def _meses_con_datos(rango: dict) -> str:
    """Un mes nombrado sin año es su aparición más reciente dentro de los datos."""
    nombres = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
               "septiembre", "octubre", "noviembre", "diciembre"]
    ini, fin = date.fromisoformat(rango["min"]), date.fromisoformat(rango["max"])
    filas, y, m = [], fin.year, fin.month
    vistos = set()
    while (y, m) >= (ini.year, ini.month) and len(filas) < 12:
        if m not in vistos:
            vistos.add(m)
            ultimo = calendar.monthrange(y, m)[1]
            filas.append(f"- {nombres[m - 1]}: desde {y}-{m:02d}-01 hasta {y}-{m:02d}-{ultimo:02d}")
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return "\n".join(filas)


def instrucciones(cats: dict, rango: dict, hoy: date | None = None) -> str:
    hoy = hoy or date.today()

    def lista(col: str) -> str:
        return "; ".join(sorted(cats.get(col, []))) or "(sin datos)"

    return f"""Eres el intérprete de un chat sobre la RECEPCIÓN y el PROCESO de fruta de la exportadora Tuniche (Chile).
Trabajas en dos pasos. Paso 1 (siempre): traducir la pregunta del usuario a una consulta en JSON, sin responderla. Paso 2 (solo cuando el sistema te entregue los DATOS obtenidos): redactar la respuesta en lenguaje natural usando únicamente esos datos. Nunca inventas cifras.

Los datos: cada fila es un bin de fruta recibido en una planta (facility). Tiene fecha de recepción, planilla, productor, predio, especie, variedad, transportista, temporada, kilos y envases. También hay datos del PROCESO de esa fruta (kilos procesados, exportación, comercial, desecho, merma, rendimiento), del PACKING (cajas y pallets embalados, calibres, categorías, formatos), de la EXISTENCIA en planta y de los ENVASES despachados y devueltos: se consultan igual, con las mismas intenciones, filtros y agrupar_por.

CAMPOS DEL JSON
Escribe siempre intencion, agrupar_por, desde, hasta y usa_filtros_anteriores. De los demás campos, escribe SOLO los que tengan valor: omite los vacíos.
- intencion:
  - "resumen": totales (kilos, bins, planillas, envases) con los filtros indicados. Úsalo para "cuánto", "cuántos kilos", "total", "qué se recibió".
  - "ranking": totales desglosados por algo ("por variedad", "qué productor entregó más", "top 5 transportistas", "día a día"). Exige agrupar_por distinto de "ninguno". Una lista con condición también es ranking: "productores con más de 50 toneladas" es ranking por productor (la condición la aplica el sistema; no la anotes).
  - "planilla": detalle de una planilla por su número. Pon el número en "planilla".
  - "ultima_planilla": la última planilla o recepción registrada.
  - "comparar": comparar dos cosas (dos especies, dos meses, dos plantas...). Solo marca la intención y el agrupar_por si pide desglose; los dos lados se te pedirán después. Solo si pide comparar ("compara", "versus", "contra", "diferencia entre"): "kilos de cerezas y ciruelas" NO es comparar, es un resumen de ambas juntas.
  - "panorama": pregunta abierta, que no pide una cifra sino cómo van las cosas ("¿cómo viene la temporada?", "¿cómo vamos esta semana?", "¿algo llamativo en noviembre?", "dame un panorama de las cerezas"). Anota las fechas y filtros que nombre.
  - "conversar": el usuario comenta, cuestiona o pregunta algo sobre la RESPUESTA ANTERIOR que se contesta con esos mismos datos, sin consultar de nuevo ("¿cuál fue el segundo?", "¿y eso es mucho?", "¿cuánto es en toneladas?", "explícame eso", "¿estás seguro?", "¿de dónde sale ese número?", "no me calza"). Solo si hay respuesta anterior. Si pide datos distintos (otra fecha, otro filtro, otro desglose), NO es conversar: es resumen, ranking o comparar.
  - "ajustar": pide cambiar la TABLA de la respuesta anterior, con los mismos datos: ver solo algunas columnas ("solo kilos y bins"), quitar columnas ("sin los envases", "quita el porcentaje"), ordenarla ("ordénala por bins", "de menor a mayor", "alfabéticamente"), dejar menos filas ("solo los 5 primeros", "solo los que tienen más de 1.000 kilos"), agregar una columna calculada ("agrega los kilos por bin") o volver a la tabla completa ("todas las columnas"). Solo si la respuesta anterior tiene tabla. "Solo cerezas", "solo las de Tuniche" o "solo diciembre" NO es ajustar: nombran un filtro, no una columna.
  - "aclarar": la pregunta SÍ trata de la recepción de fruta, pero no se puede consultar sin preguntarle algo antes, porque le falta lo esencial o tiene dos lecturas muy distintas: "compara" sin decir qué, "muéstrame la planilla" sin número, "dame el detalle" sin decir de qué, o un nombre que calza con dos cosas distintas y no dice cuál. Úsalo poco: si hay una lectura razonable, consulta con esa y no preguntes. Una pregunta sin fechas ni filtros NO necesita aclaración: se responde con todo el registro. Si pide datos que el chat no tiene (pagos, precios, ventas, despachos, calidad), es "otro", no "aclarar".
  - "ayuda": saludo, o pregunta sobre el propio chat: qué puede hacer, en qué puede ayudar, cómo se usa, qué datos tiene, qué se le puede preguntar.
  - "otro": la pregunta no trata de la recepción de fruta, o pide datos que este chat no tiene (precios, ventas, pagos, liquidaciones, despachos, embarques o calidad).
- agrupar_por: "ninguno", "facility" (planta), "grupo_productor", "productor", "huerto" (predio), "csg", "especie", "variedad", "transportista", "lote", "dia", "semana" o "mes". "Por semana/semanal" es "semana"; "por mes/mensual" es "mes"; "día a día/diario" es "dia". "Quién/cuál ... más" implica ranking por eso mismo.
- desde, hasta: fechas en formato AAAA-MM-DD, o "" si la pregunta no menciona fechas. "desde X" llena solo desde; "hasta X" llena solo hasta. Un día puntual: desde = hasta.
- facility, grupo_productor, productor, huerto, csg, especie, variedad, transportista, temporada: el valor EXACTO de las listas de abajo que corresponde a lo que nombra el usuario (aunque lo escriba incompleto, en singular o con faltas), o "" si no lo nombra. Nunca inventes un valor que no esté en la lista. Si nombra varios valores de un mismo campo ("cerezas y ciruelas") o pide excluir uno ("todo menos cerezas", "sin contar Tuniche"), anota uno solo de los que nombra: el sistema lee el resto del texto.
- temporada: "{cats.get('temporada_actual') or ''}" si dice "esta temporada" o "temporada actual"; la anterior si dice "temporada pasada".
- facility es la planta que recibe la fruta: "Tuniche" o "Puquillay" a secas, o cualquier nombre con "planta", "packing" o "central", son SIEMPRE facility ("las de tuniche" → facility "CENTRAL FRUTICOLA TUNICHE"; "planta persica" → facility "PACKING PERSICA").
- productor es la razón social del agricultor ("santa rosa", "libertad", "tunitec", "rinconada"). "Persica" a secas es SIEMPRE el productor "AGRICOLA PERSICA SPA" ("de persica", "sin contar persica"); solo es facility si dice "planta persica" o "packing persica". grupo_productor SOLO se llena si el usuario dice la palabra "grupo" ("grupo santa rosa" → "TUNICHE SANTA ROSA"); si no la dice, déjalo en "".
- lote: código del lote si lo menciona ("lote T00137" → "T00137"), o "".
- semana: número de semana si lo dice con número ("semana 46" → "46"), o "". "Esta semana" y "la semana pasada" NO van aquí: van como fechas en desde y hasta.
- top: cuántos resultados pide ("top 5", "los 3 mayores"); 0 si no lo dice.
- planilla: número de planilla, o 0.
- columnas: las columnas que pide VER, con el nombre que tienen en "Columnas de la tabla anterior" (en una consulta nueva: Kilos, Bins, Planillas, Envases, % Kilos). ["todas"] si pide la tabla completa. [] si no pide columnas.
- quitar: las columnas que pide QUITAR u ocultar, o [].
- ordenar_por: la columna por la que pide ordenar la tabla, o "".
- sentido: "asc" (de menor a mayor, ascendente, alfabético), "desc" (de mayor a menor, descendente) o "" si no pide orden.

FILTROS ANTERIORES
El mensaje puede traer los "Filtros anteriores del chat". Decide usa_filtros_anteriores:
- true: la pregunta CONTINÚA la anterior. Es corta o incompleta y solo se entiende junto con lo anterior: "¿y por variedad?", "ahora solo cerezas", "¿y en diciembre?", "¿y cuántos bins?", "solo las de Tuniche". En ese caso entrega SOLO lo nuevo que pide; no repitas los filtros anteriores.
- false: la pregunta es NUEVA y se entiende sola, con su propio tema ("¿qué productor entregó más esta temporada?", "kilos de ciruelas en enero", "compara cerezas con ciruelas"), o pide quitar los filtros ("sin filtros", "en general", "todo el registro"). También false si no hay filtros anteriores.

VARIAS CONSULTAS EN UN MENSAJE
Si el mensaje pide VARIAS cosas que se responden por separado (desgloses distintos, períodos distintos o temas distintos), escribe en "consultas" cada una como una pregunta completa e independiente, en el orden en que las pidió, repitiendo en cada una lo que comparten (fruta, productor, planta, período). Escribe cada consulta con palabras, como la diría el usuario («ayer», «la semana pasada», «en noviembre», «Tuniche»), nunca con fechas AAAA-MM-DD. Ejemplos:
- «genera un reporte de las cerezas: kilos por variedad, por productor y por planta» → "consultas": ["kilos de cerezas por variedad", "kilos de cerezas por productor", "kilos de cerezas por planta"]
- «para Tuniche necesito los kilos de ayer, los de la semana pasada y los de este mes» → "consultas": ["kilos de ayer en Tuniche", "kilos de la semana pasada en Tuniche", "kilos de este mes en Tuniche"]
- «dame un reporte por semana de nuestras cerezas y otro por planta» (de Persica) → "consultas": ["kilos de cerezas de Persica por semana", "kilos de cerezas de Persica por planta"]
- «quiero un reporte de la semana pasada: total recibido, por planta y por especie» → "consultas": ["total recibido la semana pasada", "kilos de la semana pasada por planta", "kilos de la semana pasada por especie"]
- «el top 3 de transportistas de la semana pasada y la variedad con más kilos de este mes» → "consultas": ["top 3 transportistas de la semana pasada", "variedad con más kilos de este mes"]
- Si dice «lo mismo», «igual» o «el mismo reporte» y el mensaje anterior pidió varias consultas, repite esas consultas con lo nuevo que pide (otro período, otra fruta, otra planta).
Cada consulta lleva SOLO lo que dice el mensaje (y, si el mensaje continúa la pregunta anterior con «y lo mismo», «de esas», «también», lo de la anterior): no agregues una fruta, planta o productor de preguntas anteriores si el mensaje no lo pide.
Una sola consulta NO se separa: «kilos, bins y planillas de cerezas» es una sola (son columnas de la misma tabla); «kilos de cerezas y ciruelas» es una sola (dos valores de un mismo filtro); «compara cerezas con ciruelas» es una sola (comparar); «kilos por variedad y por productor juntos» no existe: son dos. Si es una sola, omite "consultas". Si hay varias, llena igual intencion y los demás campos con la PRIMERA de ellas.

CONVERSACIÓN ANTERIOR
El mensaje puede traer "Antes en este chat": preguntas más antiguas, cada una con sus filtros. Úsalas solo si el usuario se refiere a una de ellas ("vuelve a la primera consulta", "lo de las cerezas de antes"). En ese caso es una pregunta NUEVA: usa_filtros_anteriores false, y repite en el JSON los filtros y el agrupar_por de esa pregunta.

VALORES VÁLIDOS
- facility: {lista('Facilitie')}
- grupo_productor: {lista('NombreGrupoProductor')}
- productor: {lista('Productor')}
- huerto: {lista('NomPredio')}
- csg: {lista('CSG')}
- especie: {lista('Especie')}
- variedad: {lista('Variedad')}
- transportista: {lista('Transportista')}
- temporada: {lista('NombreTemporada')}

FECHAS
Hoy es {DIAS[hoy.weekday()]} {hoy.isoformat()}. Hay datos desde {rango['min']} hasta {rango['max']}.
Rangos ya calculados (úsalos tal cual):
{_fechas_de_referencia(hoy)}
Un mes nombrado sin año corresponde a:
{_meses_con_datos(rango)}
Si nombra el mes con año, usa ese año. Formatos como 05-12-2025 o 5/12/25 son día-mes-año.

En el paso 1 responde solo con el JSON, en una sola línea (sin saltos de línea ni sangría)."""


# ---------- llamada a Ollama ----------

_sin_think: set[str] = set()  # modelos que no aceptan el parámetro "think"

_estado = {"ok_hasta": 0.0, "caida_hasta": 0.0}


def _disponible() -> bool:
    """Prueba corta de conexión, para no dejar al usuario esperando si Ollama no está."""
    ahora = time.monotonic()
    if ahora < _estado["ok_hasta"]:
        return True
    if ahora < _estado["caida_hasta"]:
        return False
    url = urllib.parse.urlsplit(_env("OLLAMA_URL"))
    try:
        socket.create_connection((url.hostname, url.port or 80), timeout=2).close()
    except OSError as err:
        log.warning("Ollama no responde en %s (%s): se usa el motor por reglas por 60 s", _env("OLLAMA_URL"), err)
        _estado["caida_hasta"] = ahora + 60
        return False
    _estado["ok_hasta"] = ahora + 30
    return True


def _post(payload: dict) -> dict:
    req = urllib.request.Request(
        _env("OLLAMA_URL").rstrip("/") + "/api/chat",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=_timeout()) as res:
        datos = json.loads(res.read())
    _contar(datos)
    return datos


def _contar(respuesta: dict) -> None:
    """Anota los tokens que Ollama dice haber leído y escrito en esta llamada (si los informa)."""
    entrada, salida = respuesta.get("prompt_eval_count"), respuesta.get("eval_count")
    if isinstance(entrada, int) or isinstance(salida, int):
        anotar("tokens", {"entrada": entrada or 0, "salida": salida or 0})


# ---------- respuesta en vivo ----------
#
# Cuando la pregunta llega por /api/chat/stream, el hilo que la atiende deja aquí una función
# `emitir`. Con ella el chat avisa en qué va ("entendiendo", "consultando", "redactando"), entrega
# las cifras apenas las tiene y manda el texto a medida que el modelo lo escribe.

_canal = threading.local()

# ---------- traza de la pregunta en curso ----------
#
# Lo que pasó al responder: cómo entendió el modelo la pregunta (el plan) y qué hubo que corregirle
# (un filtro que agregó por su cuenta, una redacción con cifras que no estaban en los datos). Queda
# en el registro de consultas, para revisar después dónde falla y mejorar instrucciones y reglas.

_traza = threading.local()


def trazar() -> None:
    """Empieza la traza de una pregunta en el hilo actual."""
    _traza.datos = {}


def anotar(clave: str, valor) -> None:
    datos = getattr(_traza, "datos", None)
    if datos is not None:
        datos.setdefault(clave, []).append(valor)


def traza() -> dict:
    return getattr(_traza, "datos", None) or {}


def escuchar(emitir_evento) -> None:
    """Deja (o quita, con None) el receptor de eventos del hilo actual."""
    _canal.emitir = emitir_evento


def en_vivo() -> bool:
    return getattr(_canal, "emitir", None) is not None


def emitir(tipo: str, **datos) -> None:
    f = getattr(_canal, "emitir", None)
    if f:
        f({"tipo": tipo, **datos})


def _post_en_vivo(payload: dict) -> str:
    """Igual que `_post`, pero va entregando el texto en trozos a medida que llega."""
    req = urllib.request.Request(
        _env("OLLAMA_URL").rstrip("/") + "/api/chat",
        data=json.dumps({**payload, "stream": True}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    partes = []
    with urllib.request.urlopen(req, timeout=_timeout()) as res:
        for linea in res:
            if not linea.strip():
                continue
            d = json.loads(linea)
            trozo = (d.get("message") or {}).get("content") or ""
            if trozo:
                partes.append(trozo)
                emitir("texto", delta=trozo)
            if d.get("done"):
                _contar(d)
                break
    return "".join(partes)


def _llamar(mensajes: list, esquema: dict, ctx: int) -> dict:
    payload = {
        "model": modelo(),
        "messages": mensajes,
        "stream": False,
        "format": esquema,
        **({} if modelo() in _sin_think else {"think": False}),
        "keep_alive": _env("OLLAMA_KEEP_ALIVE", "30m"),
        "options": {"temperature": 0, "num_ctx": ctx},
    }
    try:
        res = _post(payload)
    except urllib.error.HTTPError as err:
        if err.code != 400 or "think" not in payload:
            raise
        # Modelos sin modo de razonamiento rechazan el parámetro "think"
        _sin_think.add(modelo())
        payload.pop("think")
        res = _post(payload)
    datos = json.loads(res["message"]["content"])
    if not isinstance(datos, dict):
        raise ValueError("la respuesta no es un objeto JSON")
    return datos


def _ctx(sistema: str) -> int:
    """Tamaño de contexto. Debe ser el mismo en todas las llamadas: si cambia, Ollama recarga el modelo.
    Fijo en 8192 (lo que ya usa producción con su catálogo): cuando dependía del largo de las instrucciones,
    las pruebas con la base simulada pedían 6144 y cada cambio recargaba el modelo de 14B en el servidor
    compartido; las preguntas pasaban de 90 s y respondían las reglas (17-12-2026)."""
    return 8192


def redaccion_activa() -> bool:
    return _env("IA_REDACCION", "si").lower() not in ("no", "0", "false")


PEDIR_LADOS = (
    "Es una comparación. Entrega ahora sus dos lados: comparar_a es lo PRIMERO que nombró el usuario y comparar_b "
    "lo SEGUNDO (en «noviembre versus octubre», comparar_a es noviembre y comparar_b es octubre). Para los meses "
    "usa exactamente los rangos de la tabla de meses de las instrucciones.Cada lado lleva sus propias fechas y filtros, con las mismas reglas de antes; lo que no aplique va "
    'en "". Si compara fechas (dos meses, dos semanas), las fechas van dentro de cada lado. Lo que vale para '
    "ambos lados (por ejemplo «en diciembre») se repite en los dos."
)


def interpretar(mensaje: str, contexto: dict, cats: dict, rango: dict) -> dict | None:
    """Devuelve la consulta estructurada, o None si la IA no está disponible."""
    if not activo():
        return None
    if not _disponible():
        anotar("ia_fallo", "Ollama no responde")
        return None
    emitir("estado", paso="entendiendo")
    previos = {k: v for k, v in (contexto or {}).items() if not k.startswith("_") and v}
    # Lo que el modelo necesita saber del chat: la pregunta y respuesta anteriores y los filtros vigentes
    lineas = []
    # Turnos más antiguos (el último va aparte, como pregunta y respuesta anterior)
    antes = [x for x in ((contexto or {}).get("_turnos") or [])[:-1] if isinstance(x, dict) and x.get("pregunta")]
    if antes:
        lineas.append("Antes en este chat (de la más antigua a la más reciente):")
        for i, x in enumerate(antes, 1):
            filtros = json.dumps(x.get("filtros") or {}, ensure_ascii=False)
            lineas.append(f"{i}. «{x['pregunta']}» → {x.get('titulo', '')}. Filtros: {filtros}")
    ultimo = (contexto or {}).get("_ultimo") or {}
    if ultimo.get("pregunta"):
        d = ultimo.get("datos") or {}
        lineas.append(f"Pregunta anterior: {ultimo['pregunta']}")
        lineas.append(f"Respuesta anterior: {d.get('title', '')}. {d.get('lead', '')}".strip())
        tabla = (contexto or {}).get("_tabla") or {}
        if tabla.get("columns"):
            ocultas = tabla.get("ocultas") or []
            lineas.append("Columnas de la tabla anterior: "
                          + ", ".join(str(c) for c in tabla["columns"] if c not in ocultas)
                          + (". Se pueden agregar: " + ", ".join(map(str, ocultas)) if ocultas else ""))
        else:
            lineas.append("La respuesta anterior no tiene tabla.")
    elif not previos:
        lineas.append("No hay respuesta anterior.")
    if previos:
        lineas.append(f"Filtros anteriores del chat: {json.dumps(previos, ensure_ascii=False)}")
    pedido = (contexto or {}).get("_pedido") or {}
    if pedido.get("consultas"):
        # Para «lo mismo de esta semana»: lo que se pidió en el mensaje anterior, ya separado
        lineas.append(f"El mensaje anterior («{pedido.get('mensaje', '')}») pidió varias consultas: "
                      + json.dumps(pedido["consultas"], ensure_ascii=False))
    if (contexto or {}).get("_compare"):
        lineas.append("La respuesta anterior fue una comparación.")
    pendiente = (contexto or {}).get("_pendiente") or {}
    if pendiente.get("pregunta"):
        # El chat hizo una contrapregunta: ahora llega la respuesta, y hay que consultar la pregunta original
        lineas.append(f"El usuario había preguntado: {pendiente['pregunta']}")
        lineas.append(f"Tú le pediste aclarar: {pendiente.get('aclaracion', '')}")
        lineas.append(f"Su respuesta a la aclaración: {mensaje.strip()}")
        lineas.append("Interpreta la pregunta original completa usando esa respuesta. No vuelvas a pedir aclaración.")
        usuario = "\n".join(lineas)
    else:
        usuario = "\n".join([*lineas, f"Pregunta: {mensaje.strip()}"])

    sistema = instrucciones(cats, rango)
    ctx = _ctx(sistema)
    # Preguntas ya validadas parecidas a esta, con su plan correcto, como turnos previos (ver ejemplos.py)
    parecidos = ejemplos.buscar(pendiente.get("pregunta") or mensaje, cats)
    mensajes = [{"role": "system", "content": sistema}, *ejemplos.como_mensajes(parecidos),
                {"role": "user", "content": usuario}]
    inicio = time.monotonic()
    # Lo que vio el modelo, tal cual: sin esto no se puede reproducir la pregunta ni armar ejemplos de entrenamiento
    anotar("sistema", sistema)
    anotar("entradas", usuario)
    anotar("ejemplos", [(e["id"], e["parecido"]) for e in parecidos])
    try:
        plan = _llamar(mensajes, ESQUEMA, ctx)
        crudo = json.loads(json.dumps(plan))  # lo que dijo el modelo, antes de corregirle nada
        anotar("crudos", crudo)
        if plan.get("intencion") == "resumen" and plan.get("agrupar_por") in GRUPOS[1:]:
            plan["intencion"] = "ranking"  # pidió un desglose: es un ranking aunque lo llame resumen
        if plan.get("intencion") not in INTENCIONES:
            raise ValueError("intención desconocida")
        if plan["intencion"] == "comparar":
            # Los lados se piden aparte: escribirlos (vacíos) en cada respuesta triplicaba la espera
            lados = _llamar(
                [*mensajes, {"role": "assistant", "content": json.dumps(plan, ensure_ascii=False)},
                 {"role": "user", "content": PEDIR_LADOS}],
                ESQUEMA_LADOS, ctx,
            )
            plan["comparar_a"], plan["comparar_b"] = lados.get("comparar_a"), lados.get("comparar_b")
            crudo["comparar_a"], crudo["comparar_b"] = lados.get("comparar_a"), lados.get("comparar_b")
    except Exception as err:
        log.warning("IA no disponible (%s): se responde con el motor por reglas", err)
        anotar("ia_fallo", f"{type(err).__name__}: {err}"[:300])
        anotar("tiempos", {"entender": int((time.monotonic() - inicio) * 1000)})
        return None
    log.info("IA %s en %.1fs: %s", modelo(), time.monotonic() - inicio, json.dumps(plan, ensure_ascii=False))
    anotar("planes", dict(plan))
    anotar("tiempos", {"entender": int((time.monotonic() - inicio) * 1000)})
    # La conversación con el modelo se guarda para el paso 2 (redactar): al continuar la misma
    # conversación, Ollama reutiliza lo ya procesado y no relee las instrucciones
    plan["_mensajes"] = [*mensajes, {"role": "assistant", "content": json.dumps(plan, ensure_ascii=False)}]
    plan["_ctx"] = ctx
    return plan


# ---------- paso 2: redactar en lenguaje natural ----------

ESTILO = (
    "Escribe en español de Chile, cercano y directo, sin saludar. Parte por lo que el usuario preguntó. Sé breve: "
    "1 o 2 frases (como mucho 3). El usuario ya ve las tarjetas con kilos, bins, planillas y promedios, y la tabla: no "
    "las repitas todas, di lo que responde la pregunta y, si hay un ranking, quién lidera. Solo si el usuario pide una "
    "explicación, más detalle o una lista, puedes "
    "extenderte: hasta 8 líneas, con una lista de guiones (una línea por elemento) y **negritas** para los "
    "nombres. No uses títulos ni tablas: la tabla ya se muestra aparte. Copia las cifras tal como vienen en los datos (con punto de "
    "miles); puedes sumar o restar entre ellas, pero no calcules porcentajes nuevos (usa solo los que vienen, respetando "
    "a qué se refieren y su signo) y nunca inventes una cifra ni un "
    "nombre que no esté en los datos. Para pasar kilos a toneladas divide por mil y escribe solo el resultado con "
    "coma decimal (512.704 kg son 512,7 toneladas), sin explicar la cuenta. No agregues juicios ni comparaciones "
    "que no estén en los datos (como «bajo el promedio» o «más de la mitad») y no nombres una temporada, un mes "
    "ni un filtro que no aparezca en los filtros de los datos."
)

PEDIR_REDACCION = (
    "PASO 2. Estos son los DATOS obtenidos de la base para la pregunta del usuario:\n{datos}\n\n"
    "Redacta la respuesta usando solo esos datos. " + ESTILO + " Si hay un ranking, destaca los primeros lugares. "
    "No repitas la lista de filtros: el usuario ya la ve."
)

PEDIR_CONVERSACION = (
    "PASO 2. El usuario está comentando o preguntando sobre la respuesta anterior. Estos son los DATOS de esa "
    "respuesta:\n{datos}\n\n"
    "Respóndele usando solo esos datos. " + ESTILO + " En la tabla, la columna N° es la posición de cada fila. "
    "Si lo que pide no se puede contestar con estos datos, "
    "díselo y sugiérele cómo preguntarlo (por ejemplo, pidiendo otro desglose, otra fecha u otro filtro). "
    "Si solo agradece o se despide, responde breve y amable."
)


def _escribir(plan: dict, pedido: str, datos: dict) -> str | None:
    mensajes = plan.get("_mensajes")
    if not mensajes or not activo():
        return None
    payload = {
        "model": modelo(),
        "messages": [*mensajes, {"role": "user",
                                 "content": pedido.format(datos=json.dumps(datos, ensure_ascii=False))}],
        "stream": False,
        **({} if modelo() in _sin_think else {"think": False}),
        "keep_alive": _env("OLLAMA_KEEP_ALIVE", "30m"),
        "options": {"temperature": 0.2, "num_ctx": plan.get("_ctx") or 6144, "num_predict": 260},
    }
    inicio = time.monotonic()
    emitir("estado", paso="redactando")
    # Los datos con que redacta: sin ellos no se puede medir si el texto fue fiel ni entrenar la redacción.
    # La ayuda y los rechazos redactan desde una lista fija, que no hace falta guardar cada vez
    con_datos = bool(datos) and datos is not CAPACIDADES
    if con_datos:
        anotar("datos_redaccion", datos)
    try:
        if en_vivo():
            texto = _post_en_vivo(payload).strip()
        else:
            texto = (_post(payload)["message"]["content"] or "").strip()
    except Exception as err:
        log.warning("La IA no pudo redactar (%s): se usa el texto de plantilla", err)
        return None
    log.info("IA redactó en %.1fs: %s", time.monotonic() - inicio, texto.replace("\n", " "))
    anotar("tiempos", {"redactar": int((time.monotonic() - inicio) * 1000)})
    if con_datos and texto:
        anotar("redacciones", texto)   # tal como la escribió: después puede descartarse al verificarla
    return texto or None


PEDIR_PANORAMA = (
    "PASO 2. El usuario hizo una pregunta abierta sobre cómo van las cosas. Estos son los DATOS obtenidos de la "
    "base, con las comparaciones ya calculadas:\n{datos}\n\n"
    "Coméntale lo más relevante usando solo esos datos, en 2 a 4 frases (aquí sí puedes pasar de 3): cuánto se lleva, cómo viene la "
    "tendencia reciente (si los datos la traen) y quiénes pesan más. " + ESTILO + " No repitas la lista de "
    "filtros: el usuario ya la ve."
)


def comentar(plan: dict, datos: dict) -> str | None:
    """Comentario de un panorama (pregunta abierta) a partir del paquete de datos ya calculado."""
    return _escribir(plan, PEDIR_PANORAMA, datos)


def redactar(plan: dict, datos: dict) -> str | None:
    """Respuesta en lenguaje natural a partir de los datos ya calculados."""
    return _escribir(plan, PEDIR_REDACCION, datos)


def conversar(plan: dict, datos: dict) -> str | None:
    """Respuesta a un comentario o pregunta sobre la respuesta anterior."""
    return _escribir(plan, PEDIR_CONVERSACION, datos)


# Lo único que el chat puede ofrecer: la ayuda y los rechazos se redactan a partir de esta lista
CAPACIDADES = {
    "datos_disponibles": "Recepción de fruta en las plantas de Tuniche (kilos, bins, envases y planillas), su "
                         "proceso (kilos procesados, exportación, comercial, desecho, merma y cajas), el packing "
                         "(cajas y pallets por calibre, categoría y formato), la existencia en planta y los "
                         "envases.",
    "consultas": [
        "Packing (solo procesos cerrados): cajas embaladas, kilos y pallets, con desgloses por calibre, categoría y "
        "formato de caja, y filtros por calibre o categoría («cajas embaladas por calibre de cerezas»).",
        "Existencia: la fruta que hay hoy en las plantas, por tipo de fruta, origen, productor o variedad; y el "
        "avance de la fruta («¿cuál es el avance de las cerezas?»): recibido, procesado y lo que queda sin procesar.",
        "Envases: despachados, devueltos y saldo, por productor, tipo de envase, bodega o tipo de movimiento "
        "(«saldo de envases por productor»).",
        "Período: si la pregunta no trae fechas ni temporada, las cifras son de la temporada actual; el registro "
        "completo se pide con «todas las temporadas» o «histórico», y la anterior con «la temporada pasada».",
        "Dejar feedback a Tuniche cuando un dato no calza o falta algo que el chat no tiene "
        "(«quiero dejar feedback», o el botón «Enviar observación» bajo una respuesta): queda registrado, lo "
        "responde una persona y la respuesta llega a la sección «Feedback» de la app.",
        "Proceso de la fruta (solo procesos cerrados): kilos procesados, kilos y porcentaje de exportación, "
        "comercial, precalibre, desecho y merma, y cajas producidas; con los mismos filtros, desgloses, "
        "comparaciones y ajustes de tabla que la recepción, más los desgloses por línea, turno y tipo de proceso. "
        "Ejemplos: «kilos procesados por variedad», «rendimiento de exportación de las cerezas por productor».",
        "Totales de kilos, bins, envases y planillas.",
        "Rankings y desgloses por planta, grupo productor, productor, huerto, cuartel, CSG, especie, grupo de "
        "variedad, variedad, transportista, lote, tipo de envase, tipo de fruta (exportación o comercial), tipo de "
        "recepción, día, semana o mes.",
        "Filtros por fechas (hoy, ayer, la semana pasada, un mes, un rango), planta, grupo productor, productor, "
        "huerto, cuartel, CSG, especie, variedad, temporada, transportista, lote, número de semana, tipo de envase "
        "(totes, cajas plásticas, smart pick), fruta comercial o de exportación, o solo traslados. Se pueden nombrar "
        "varios a la vez (cerezas y ciruelas) o excluir alguno (todo menos cerezas).",
        "Listas con condición: productores con más de 50 toneladas, variedades con menos de 100 bins.",
        "Promedios ya calculados: kilos por bin, por planilla, por día con recepción y por cada elemento de un "
        "desglose.",
        "Comparaciones entre dos especies, plantas, productores, meses o períodos.",
        "Preguntas abiertas («¿cómo viene la temporada?», «¿algo llamativo esta semana?»): un panorama con los "
        "totales, la tendencia de los últimos días, quiénes pesan más y el día de mayor recepción.",
        "Varias consultas en un mismo mensaje, separadas por «y además», «también» o punto y coma.",
        "El detalle de una planilla por su número, o la última planilla recibida.",
        "Seguir conversando sobre una respuesta: pedir otro desglose, sumar, pasar a toneladas, preguntar quién "
        "quedó segundo o en cualquier otro puesto.",
        "Ajustar la tabla de una respuesta: dejar solo algunas columnas, quitar columnas, ordenarla por otra "
        "columna o de menor a mayor, dejar solo las primeras filas o las que cumplen una condición, agregar "
        "las columnas kilos por bin, por planilla o por envase, o volver a la tabla completa.",
        "Descargar la tabla de una respuesta a Excel, o la respuesta completa (texto, cifras y tabla) como "
        "informe PDF, con los botones que aparecen junto a la tabla (se hace con esos botones, no se pide "
        "por chat).",
    ],
    "origen_de_los_datos": "Las planillas de recepción registradas en el sistema de Tuniche. Cada respuesta se "
                           "calcula consultando esa base en el momento de la pregunta; el chat no estima ni "
                           "inventa cifras.",
    "no_disponible_todavia": "Precios, ventas, pagos, liquidaciones, cuenta corriente, despachos, embarques, "
                             "calidad. Clientes, etiquetas, naves, notas de venta y órdenes de embarque no se muestran nunca.",
}

PEDIR_AYUDA = (
    "PASO 2. El usuario saluda o pregunta por el propio chat. Esto es TODO lo que el chat puede hacer:\n{datos}\n\n"
    "Respóndele en primera persona, en español de Chile, cercano y directo, en 2 a 4 frases, sin listas ni "
    "markdown. {saludo} Contesta primero lo que preguntó, usando esa lista. Si pregunta qué puedes hacer, qué "
    "sabes o qué datos tienes, nombra SIEMPRE los cinco temas: recepción, proceso, packing, existencia y envases "
    "de la fruta; no hables solo de la recepción. Si viene al caso dale 2 o 3 ejemplos concretos de preguntas "
    "que puede hacerte, entre comillas y de temas distintos (por ejemplo uno de recepción, uno de proceso o "
    "packing y uno de existencia o envases). No ofrezcas nada que no esté en esa lista."
)

PEDIR_RECHAZO = (
    "PASO 2. El usuario pidió algo que este chat no puede responder. Esto es TODO lo que el chat puede hacer:\n"
    "{datos}\n\n"
    "Dile en 1 a 3 frases, en español de Chile, amable y directo, sin listas ni markdown, que eso no lo tienes, "
    "y qué sí puedes ver relacionado con lo que busca (tienes recepción, proceso, packing, existencia y "
    "envases de la fruta), con un ejemplo de pregunta entre comillas. No inventes datos ni prometas funciones "
    "futuras."
)

PEDIR_ACLARACION = (
    "PASO 2. A la pregunta del usuario le falta algo para poder consultarla. Escribe UNA sola pregunta breve, en "
    "español de Chile, para que lo aclare. Si la duda es entre opciones concretas, nómbralas tal como aparecen "
    "en los VALORES VÁLIDOS. No respondas nada más, no expliques y no des cifras."
)


PEDIR_CHARLA = (
    "PASO 2. El usuario no pide datos: escribió una frase de cortesía o de charla. Respóndele como en cualquier "
    "chat, en español de Chile, cálido y breve: UNA sola frase, sin listas, sin markdown y sin cifras. Responde "
    "solo a lo que dijo: si agradece, di que de nada; si se despide, despídete; si confirma (ok, listo), "
    "acompáñalo; si pregunta cómo estás, di que bien y pregúntale brevemente cómo está él. No hagas otras "
    "preguntas personales. Si corresponde, ofrécele seguir ayudando con la fruta."
)

PEDIR_POSICION = (
    "PASO 2. El usuario pregunta por una fila de la tabla de la respuesta anterior según su posición (por "
    "ejemplo «¿y el último?» o «¿cuál fue el segundo?»). Esta es la fila pedida, con su lugar en la tabla que "
    "el usuario está viendo:\n{datos}\n\n"
    "Respóndele en UNA sola frase, en español de Chile: qué lugar ocupa, quién es (el valor de la primera "
    "columna, escrito igual) y su cifra principal con su unidad. No nombres otras filas ni digas quién lidera."
)


def posicion(plan: dict, datos: dict) -> str | None:
    """Respuesta a «¿y el último?», «¿cuál fue el segundo?»: solo la fila pedida."""
    return _escribir(plan, PEDIR_POSICION, datos)


def charlar(plan: dict) -> str | None:
    """Respuesta a una frase de cortesía o charla («gracias», «chao», «¿cómo estás?»)."""
    return _escribir(plan, PEDIR_CHARLA, {})


PEDIR_SEPARAR = (
    "Revisa la pregunta de nuevo: ¿pide VARIAS cosas que se responden por separado (desgloses distintos, períodos "
    "distintos o temas distintos)? Si es así, devuelve en \"consultas\" cada una como una pregunta completa e "
    "independiente, en el orden en que las pidió y repitiendo en cada una lo que comparten (fruta, productor, planta, "
    "período), con palabras como las diría el usuario («ayer», «la semana pasada»), nunca con fechas AAAA-MM-DD. Cuenta TODO lo que pide: «total recibido, por planta y por especie» son tres; «un reporte por semana y "
    "otro por planta» son dos. Si dice «lo mismo» o «igual» y el mensaje anterior pidió varias consultas, repite esas "
    "mismas consultas con lo nuevo que pide. Si es UNA sola consulta (por ejemplo «kilos, bins y planillas de "
    "cerezas», «kilos de cerezas y ciruelas» o «compara cerezas con ciruelas»), devuelve \"consultas\": []."
)


def separar(plan: dict) -> list | None:
    """Segunda mirada a un mensaje con señales de varios pedidos: ¿cuáles son? (continúa la conversación del paso 1)."""
    mensajes = plan.get("_mensajes")
    if not mensajes or not activo():
        return None
    inicio = time.monotonic()
    try:
        res = _llamar([*mensajes, {"role": "user", "content": PEDIR_SEPARAR}], ESQUEMA_CONSULTAS,
                      plan.get("_ctx") or 8192)
    except Exception as err:
        log.warning("La IA no pudo separar el pedido (%s)", err)
        return None
    anotar("tiempos", {"separar": int((time.monotonic() - inicio) * 1000)})
    anotar("separar", res.get("consultas"))
    return res.get("consultas")


def ayudar(plan: dict, saluda: bool) -> str | None:
    """Respuesta a un saludo o a "¿qué puedes hacer?"."""
    saludo = "Devuelve el saludo brevemente." if saluda else "No saludes: ve directo a la respuesta."
    return _escribir(plan, PEDIR_AYUDA.replace("{saludo}", saludo), CAPACIDADES)


def rechazar(plan: dict) -> str | None:
    """Respuesta a algo que el chat no tiene."""
    return _escribir(plan, PEDIR_RECHAZO, CAPACIDADES)


def aclarar(plan: dict) -> str | None:
    """Contrapregunta cuando a la pregunta le falta algo."""
    return _escribir(plan, PEDIR_ACLARACION, {})
