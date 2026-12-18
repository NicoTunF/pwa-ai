"""Historial de conversaciones por usuario y registro de consultas.

Todo queda en un archivo SQLite (HISTORIAL_DB, por defecto /data/historial.db), fuera de la
base de recepción, que es de solo lectura para esta app.

  chats      los chats de cada usuario, tal como los arma el frontend (JSON), por RUT
  consultas  una fila por pregunta: quién, cuándo, qué preguntó, qué motor respondió y cuánto demoró.
             Sirve para ver qué se pregunta y qué no se logra responder.
"""

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time

log = logging.getLogger("historial")

MAX_CHAT_BYTES = 3_000_000   # un chat con varias tablas largas pesa cientos de KB
MAX_CHATS = 300              # por usuario; al pasarse se borran los más antiguos
ID_RE = re.compile(r"[A-Za-z0-9-]{8,64}")

# Lo que se anota de cada pregunta, además de lo básico, para poder revisarla después:
#   chat      el chat al que pertenece (une las preguntas de una misma conversación)
#   ref       identificador de la pregunta que pone la app (con él se marca si el usuario la detuvo)
#   origen    cómo llegó: "escrita", "sugerida" (un botón), "formulario", "edicion" o "regenerar".
#             Las dos últimas dicen que la respuesta anterior no convenció
#   contexto  los filtros que el chat traía de antes (JSON): sin ellos una pregunta de seguimiento no se entiende
#   plan      cómo entendió el modelo la pregunta (JSON): intención, filtros y desglose
#   senales   lo que hubo que corregirle al modelo (JSON): filtros que agregó solo, redacción descartada
#   filtros   los filtros con que finalmente se respondió (JSON, tal como los ve el usuario)
#   texto     el texto de la respuesta
#   modelo    el modelo que respondió
#   version   huella del motor del chat: cambia cuando cambian sus reglas o instrucciones
# Y lo que vio y dijo el modelo, tal cual, para reproducir la pregunta y armar ejemplos de entrenamiento:
#   entrada        el mensaje que recibió el modelo: la pregunta con lo que el chat traía de antes
#   salida         lo que respondió el modelo (JSON), antes de corregirle nada; `plan` es lo ya corregido
#   instrucciones  huella de las instrucciones que recibió; el texto está una sola vez en la tabla `instrucciones`
#   canal          por dónde llegó la pregunta: vacío es la app; "telegram", el bot
# Y con qué datos se respondió, para reproducir la respuesta y medir si la redacción fue fiel:
#   base       las consultas que se le hicieron a la base (JSON): el SQL, sus parámetros, filas y demora
#   datos      lo que recibió el modelo para redactar (JSON): título, cifras y las primeras filas de la tabla
#   redaccion  el texto que escribió el modelo, tal cual; `texto` es lo que se mostró (pudo descartarse)
#   filas      cuántas filas tiene la tabla de la respuesta
# Y para la reportería:
#   dominio  de qué tema fue la respuesta (recepcion, proceso, packing…)
#   tiempos  dónde se fue el tiempo (JSON): entender_ms, base_ms y redactar_ms, y los tokens leídos y escritos
#   sobre    en una descarga, el `ref` de la pregunta cuya respuesta se descargó
DETALLE = ("chat", "ref", "origen", "contexto", "plan", "senales", "filtros", "texto", "modelo", "version",
           "entrada", "salida", "instrucciones", "canal", "base", "datos", "redaccion", "filas",
           "dominio", "tiempos", "sobre")
_EN_JSON = ("contexto", "plan", "senales", "filtros", "salida", "base", "datos", "tiempos")
_LARGO = {"entrada": 12000, "redaccion": 4000}   # lo demás, 2.000 caracteres
MAX_JSON = 12000

# Preguntas que el usuario detuvo antes de que el servidor terminara de responderlas: (rut, ref) → cuándo
_detenidas: dict = {}

# Reentrante: solicitudes y admin lo toman y, dentro, consultan quién es responsable (que también lo toma)
_lock = threading.RLock()
_conn: sqlite3.Connection | None = None


def _path() -> str:
    return os.getenv("HISTORIAL_DB", "/data/historial.db").strip()


def _db() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        os.makedirs(os.path.dirname(_path()) or ".", exist_ok=True)
        _conn = sqlite3.connect(_path(), check_same_thread=False, timeout=10)
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS chats (
                rut         TEXT NOT NULL,
                id          TEXT NOT NULL,
                titulo      TEXT,
                actualizado REAL NOT NULL,
                datos       TEXT NOT NULL,
                PRIMARY KEY (rut, id)
            );
            CREATE TABLE IF NOT EXISTS consultas (
                n        INTEGER PRIMARY KEY AUTOINCREMENT,
                fecha    TEXT NOT NULL,
                rut      TEXT NOT NULL,
                pregunta TEXT NOT NULL,
                motor    TEXT,
                titulo   TEXT,
                ms       INTEGER
            );
            CREATE INDEX IF NOT EXISTS consultas_fecha ON consultas (fecha);
            CREATE TABLE IF NOT EXISTS valoraciones (
                rut      TEXT NOT NULL,
                mensaje  TEXT NOT NULL,
                fecha    TEXT NOT NULL,
                valor    INTEGER NOT NULL,
                pregunta TEXT,
                titulo   TEXT,
                texto    TEXT,
                PRIMARY KEY (rut, mensaje)
            );
            CREATE TABLE IF NOT EXISTS instrucciones (
                huella TEXT PRIMARY KEY,
                fecha  TEXT NOT NULL,
                texto  TEXT NOT NULL
            );
            """
        )
        # La valoración apunta a su consulta por `ref`; antes solo se podía cruzar por el texto de la pregunta
        if "ref" not in {fila[1] for fila in _conn.execute("PRAGMA table_info(valoraciones)")}:
            _conn.execute("ALTER TABLE valoraciones ADD COLUMN ref TEXT")
        # El nombre de quien pregunta se guarda desde el punto 7 (para la vista de uso)
        columnas = {fila[1] for fila in _conn.execute("PRAGMA table_info(consultas)")}
        if "nombre" not in columnas:
            _conn.execute("ALTER TABLE consultas ADD COLUMN nombre TEXT")
        # tipo: "chat" (una pregunta), "rapida" (un botón de consulta) o "descarga" (Excel o PDF).
        # ms_datos: lo que demoraron en aparecer las cifras; `ms` es la respuesta completa, con la redacción
        if "tipo" not in columnas:
            _conn.execute("ALTER TABLE consultas ADD COLUMN tipo TEXT NOT NULL DEFAULT 'chat'")
        if "ms_datos" not in columnas:
            _conn.execute("ALTER TABLE consultas ADD COLUMN ms_datos INTEGER")
        # Para revisar cómo se entendió cada pregunta y mejorar el chat (ver DETALLE más abajo)
        for columna in DETALLE:
            if columna not in columnas:
                _conn.execute(f"ALTER TABLE consultas ADD COLUMN {columna} TEXT")
        if "detenida" not in columnas:
            _conn.execute("ALTER TABLE consultas ADD COLUMN detenida INTEGER NOT NULL DEFAULT 0")
        _conn.execute("CREATE INDEX IF NOT EXISTS consultas_ref ON consultas (ref)")
    return _conn


def _rut(usuario: dict) -> str:
    return str(usuario.get("rut", "")).strip().upper()


# ---------- chats ----------

def listar(usuario: dict) -> list[dict]:
    with _lock:
        rows = _db().execute(
            "SELECT datos FROM chats WHERE rut = ? ORDER BY actualizado DESC LIMIT ?", (_rut(usuario), MAX_CHATS)
        ).fetchall()
    out = []
    for (datos,) in rows:
        try:
            out.append(json.loads(datos))
        except ValueError:
            continue
    return out


def guardar(usuario: dict, chat_id: str, chat: dict) -> None:
    """Crea o reemplaza un chat del usuario. Lanza ValueError si no es válido."""
    if not ID_RE.fullmatch(chat_id) or not isinstance(chat, dict) or chat.get("id") != chat_id:
        raise ValueError("chat inválido")
    datos = json.dumps(chat, ensure_ascii=False, separators=(",", ":"))
    if len(datos.encode()) > MAX_CHAT_BYTES:
        raise ValueError("el chat es demasiado grande para guardarlo")
    try:
        actualizado = float(chat.get("updatedAt") or 0) or time.time() * 1000
    except (TypeError, ValueError):
        actualizado = time.time() * 1000
    rut = _rut(usuario)
    with _lock:
        db = _db()
        db.execute(
            "INSERT INTO chats (rut, id, titulo, actualizado, datos) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (rut, id) DO UPDATE SET titulo = excluded.titulo, "
            "actualizado = excluded.actualizado, datos = excluded.datos",
            (rut, chat_id, str(chat.get("title", ""))[:120], actualizado, datos),
        )
        db.execute(
            "DELETE FROM chats WHERE rut = ? AND id NOT IN "
            "(SELECT id FROM chats WHERE rut = ? ORDER BY actualizado DESC LIMIT ?)",
            (rut, rut, MAX_CHATS),
        )
        db.commit()


def borrar(usuario: dict, chat_id: str) -> None:
    with _lock:
        db = _db()
        db.execute("DELETE FROM chats WHERE rut = ? AND id = ?", (_rut(usuario), chat_id))
        db.commit()


# ---------- valoración de las respuestas ----------

def valorar(usuario: dict, mensaje: str, valor: int, pregunta: str = "", titulo: str = "", texto: str = "",
            ref: str = "") -> None:
    """Anota si una respuesta sirvió (1) o no (-1); 0 quita la valoración. Una por usuario y respuesta.
    `ref` es el identificador de la pregunta que se valora: la une con su fila del registro de consultas."""
    if not ID_RE.fullmatch(mensaje) or valor not in (-1, 0, 1):
        raise ValueError("valoración inválida")
    ref = ref if ID_RE.fullmatch(ref or "") else None
    with _lock:
        db = _db()
        if valor == 0:
            db.execute("DELETE FROM valoraciones WHERE rut = ? AND mensaje = ?", (_rut(usuario), mensaje))
        else:
            db.execute(
                "INSERT INTO valoraciones (rut, mensaje, fecha, valor, pregunta, titulo, texto, ref) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (rut, mensaje) DO UPDATE SET valor = excluded.valor, fecha = excluded.fecha, "
                "ref = COALESCE(excluded.ref, ref)",
                (_rut(usuario), mensaje, time.strftime("%Y-%m-%d %H:%M:%S"), valor, pregunta[:1000], titulo[:200], texto[:600], ref))
        db.commit()


# ---------- registro de consultas ----------

def _compacto(valor) -> str:
    return json.dumps(valor, ensure_ascii=False, separators=(",", ":"), default=str)


def _acotar(valor, limite: int):
    """El mismo valor, recortado para que su JSON quepa en `limite` caracteres y siga siendo JSON válido.
    Lo recortado queda marcado: un texto termina en «…», una lista o un objeto llevan `_cortado`."""
    if isinstance(valor, str):
        return valor[:max(limite - 12, 1)] + "…"
    if isinstance(valor, list):
        de_objetos = any(isinstance(x, dict) for x in valor)
        resto, usado = [], 40   # los corchetes y la marca del final
        for i, x in enumerate(valor):
            largo = len(_compacto(x)) + 1
            if usado + largo > limite:
                if not resto and isinstance(x, (str, list, dict)) and limite - usado > 60:
                    resto.append(_acotar(x, limite - usado))   # un solo elemento enorme: se guarda su comienzo
                faltan = len(valor) - len(resto)
                resto.append({"_cortado": faltan} if de_objetos else f"… ({faltan} más)")
                return resto
            resto.append(x)
            usado += largo
        return resto
    if isinstance(valor, dict):
        d = dict(valor)
        for _ in range(60):
            exceso = len(_compacto(d)) - (limite - 20)
            if exceso <= 0:
                break
            clave = max(d, key=lambda k: len(_compacto(d[k])))   # se recorta lo más largo, no lo último
            largo = len(_compacto(d[clave]))
            nuevo = _acotar(d[clave], max(largo - exceso - 20, 60)) if isinstance(d[clave], (str, list, dict)) else "…"
            d[clave] = nuevo if len(_compacto(nuevo)) < largo else "…"
        d["_cortado"] = True
        return d
    return valor


def _json(valor) -> str | None:
    """El valor como JSON compacto para guardarlo, o None si no hay nada. Lo muy largo se recorta por dentro
    (ver `_acotar`): cortar el texto a secas lo dejaba inválido y después no se podía leer."""
    if not valor:
        return None
    texto = _compacto(valor)
    if len(texto) <= MAX_JSON:
        return texto
    texto = _compacto(_acotar(json.loads(texto), MAX_JSON))
    # Último recurso (por ejemplo, miles de campos cortos): al menos queda algo que se puede leer
    return texto if len(texto) <= MAX_JSON else _compacto({"_cortado": True, "inicio": texto[:MAX_JSON - 200]})


def registrar(usuario: dict, pregunta: str, respuesta: dict, ms: int, ms_datos: int | None = None,
              tipo: str = "chat", detalle: dict | None = None) -> None:
    """Anota una pregunta del chat, una consulta rápida o una descarga. Nunca interrumpe la respuesta si falla.

    ms_datos es lo que demoraron en aparecer las cifras; si no se indica, es la demora completa.
    detalle trae lo que permite revisar la pregunta después (ver DETALLE)."""
    try:
        # Las respuestas de conversación son solo texto, pero traen su título para Administración
        titulo = (respuesta.get("answer") or {}).get("title") or respuesta.get("titulo") or "(texto)"
        detalle = detalle or {}
        rut = _rut(usuario)
        ref = str(detalle.get("ref") or "")
        extra = [(_json(detalle.get(c)) if c in _EN_JSON else
                  (str(detalle.get(c))[:_LARGO.get(c, 2000)] if detalle.get(c) not in (None, "") else None)) for c in DETALLE]
        with _lock:
            db = _db()
            # El aviso de que el usuario la detuvo pudo llegar antes de que terminara de responderse
            detenida = 1 if ref and _detenidas.pop((rut, ref), None) else 0
            db.execute(
                "INSERT INTO consultas (fecha, rut, pregunta, motor, titulo, ms, nombre, tipo, ms_datos, detenida, "
                + ", ".join(DETALLE) + ") VALUES (" + ", ".join("?" * (10 + len(DETALLE))) + ")",
                (time.strftime("%Y-%m-%d %H:%M:%S"), rut, pregunta[:1000],
                 respuesta.get("motor"), str(titulo)[:200], ms, str(usuario.get("name", ""))[:120],
                 tipo, ms if ms_datos is None else ms_datos, detenida, *extra),
            )
            db.commit()
    except Exception as err:
        log.warning("No se pudo registrar la consulta: %s", err)


def guardar_instrucciones(texto: str) -> str:
    """Guarda las instrucciones que recibió el modelo (una sola vez por texto distinto) y devuelve su huella.
    Cambian con el código, con los catálogos y con la fecha: la huella del motor no alcanza para recuperarlas."""
    if not texto:
        return ""
    huella = hashlib.sha1(texto.encode()).hexdigest()[:12]
    try:
        with _lock:
            db = _db()
            db.execute("INSERT OR IGNORE INTO instrucciones (huella, fecha, texto) VALUES (?, ?, ?)",
                       (huella, time.strftime("%Y-%m-%d %H:%M:%S"), texto))
            db.commit()
    except Exception as err:
        log.warning("No se pudieron guardar las instrucciones del modelo: %s", err)
        return ""
    return huella


def marcar_detenida(usuario: dict, ref: str) -> None:
    """El usuario detuvo esta pregunta. Si todavía se está respondiendo, queda anotado para cuando se registre."""
    if not ID_RE.fullmatch(ref or ""):
        return
    rut = _rut(usuario)
    with _lock:
        db = _db()
        marcadas = db.execute("UPDATE consultas SET detenida = 1 WHERE ref = ? AND rut = ?", (ref, rut)).rowcount
        db.commit()
        if not marcadas:
            ahora = time.time()
            for clave in [k for k, cuando in _detenidas.items() if ahora - cuando > 600]:
                _detenidas.pop(clave, None)   # avisos que nunca tuvieron su pregunta
            if len(_detenidas) < 500:
                _detenidas[(rut, ref)] = ahora


# ---------- sugerencias: lo que este usuario suele preguntar ----------

MAX_SUGERENCIAS = 5
# Respuestas que indican que la pregunta no sirvió: no se vuelve a sugerir
_NO_SUGERIR = ("Eso no lo puedo responder", "No estoy seguro de qué buscas", "Sin resultados", "(texto)",
               "Pregunta no permitida", "Sobre este chat", "¡Hola! ¿En qué te ayudo?", "Conversación")
# Preguntas que solo se entienden dentro de su conversación ("¿y por variedad?", "ordénala por kilos")
_DE_SEGUIMIENTO = re.compile(r"^\W*(y|e|pero|ahora|tambien|también|solo|sólo|ordena\w*|quita\w*|agrega\w*|"
                             r"deja\w*|vuelve\w*|sin filtros|tabla completa|por \w+)\b", re.IGNORECASE)


def _clave(texto: str) -> str:
    """La pregunta sin mayúsculas, signos ni espacios de más, para reconocer la misma escrita distinto."""
    return re.sub(r"[^a-z0-9áéíóúñü]+", " ", texto.lower()).strip()


def sugerencias(usuario: dict, limite: int = MAX_SUGERENCIAS) -> list[str]:
    """Las preguntas que este usuario más repite (y, entre las igual de frecuentes, las más recientes).

    Solo cuentan las que se respondieron con datos y se entienden por sí solas: quedan fuera las de
    seguimiento, las que el chat no supo responder, las detenidas y las muy cortas."""
    with _lock:
        filas = _db().execute(
            "SELECT n, pregunta, titulo, contexto FROM consultas WHERE rut = ? AND tipo = 'chat' "
            "AND COALESCE(motor, '') IN ('ia', 'reglas') AND detenida = 0 ORDER BY n DESC LIMIT 300", (_rut(usuario),)).fetchall()
    vistas: dict = {}
    for n, pregunta, titulo, contexto in filas:
        pregunta = (pregunta or "").strip()
        if (titulo or "") in _NO_SUGERIR or contexto or not 12 <= len(pregunta) <= 110 or _DE_SEGUIMIENTO.match(pregunta):
            continue
        clave = _clave(pregunta)
        if clave not in vistas:
            vistas[clave] = {"texto": pregunta, "veces": 0, "ultima": n}   # el texto de la vez más reciente
        vistas[clave]["veces"] += 1
    orden = sorted(vistas.values(), key=lambda v: (-v["veces"], -v["ultima"]))
    return [v["texto"] for v in orden[:max(0, limite)]]
