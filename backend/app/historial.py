"""Historial de conversaciones por usuario y registro de consultas.

Todo queda en un archivo SQLite (HISTORIAL_DB, por defecto /data/historial.db), fuera de la
base de recepción, que es de solo lectura para esta app.

  chats      los chats de cada usuario, tal como los arma el frontend (JSON), por RUT
  consultas  una fila por pregunta: quién, cuándo, qué preguntó, qué motor respondió y cuánto demoró.
             Sirve para ver qué se pregunta y qué no se logra responder.
"""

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
            """
        )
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

def valorar(usuario: dict, mensaje: str, valor: int, pregunta: str = "", titulo: str = "", texto: str = "") -> None:
    """Anota si una respuesta sirvió (1) o no (-1); 0 quita la valoración. Una por usuario y respuesta."""
    if not ID_RE.fullmatch(mensaje) or valor not in (-1, 0, 1):
        raise ValueError("valoración inválida")
    with _lock:
        db = _db()
        if valor == 0:
            db.execute("DELETE FROM valoraciones WHERE rut = ? AND mensaje = ?", (_rut(usuario), mensaje))
        else:
            db.execute(
                "INSERT INTO valoraciones (rut, mensaje, fecha, valor, pregunta, titulo, texto) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (rut, mensaje) DO UPDATE SET valor = excluded.valor, fecha = excluded.fecha",
                (_rut(usuario), mensaje, time.strftime("%Y-%m-%d %H:%M:%S"), valor, pregunta[:1000], titulo[:200], texto[:600]))
        db.commit()


# ---------- registro de consultas ----------

def registrar(usuario: dict, pregunta: str, respuesta: dict, ms: int, ms_datos: int | None = None,
              tipo: str = "chat") -> None:
    """Anota una pregunta del chat, una consulta rápida o una descarga. Nunca interrumpe la respuesta si falla.

    ms_datos es lo que demoraron en aparecer las cifras; si no se indica, es la demora completa."""
    try:
        titulo = (respuesta.get("answer") or {}).get("title") or "(texto)"
        with _lock:
            db = _db()
            db.execute(
                "INSERT INTO consultas (fecha, rut, pregunta, motor, titulo, ms, nombre, tipo, ms_datos) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (time.strftime("%Y-%m-%d %H:%M:%S"), _rut(usuario), pregunta[:1000],
                 respuesta.get("motor"), str(titulo)[:200], ms, str(usuario.get("name", ""))[:120],
                 tipo, ms if ms_datos is None else ms_datos),
            )
            db.commit()
    except Exception as err:
        log.warning("No se pudo registrar la consulta: %s", err)
