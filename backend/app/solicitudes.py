"""Solicitudes y observaciones de los usuarios a Tuniche, y sus respuestas: el flujo de vuelta.

El chat responde con datos; esto es lo que no es una consulta: "este dato no me calza", "necesito
el detalle de tal cosa", una sugerencia. El usuario la deja desde la app, queda registrada, la ven
los responsables (RUT listados en SOLICITUDES_RESPONSABLES) y su respuesta vuelve al usuario en
la misma app. Es una conversación: cualquiera de los dos lados puede seguir escribiendo.

Vive en el mismo archivo SQLite del historial (fuera de la base del ERP, que es de solo lectura):

  solicitudes         una por tema: quién, cuándo, tipo, estado y a qué respuesta del chat se refiere
  solicitud_mensajes  los mensajes de cada una, del usuario o de Tuniche
"""

import json
import logging
import os
import re
import time

from app import historial

log = logging.getLogger("solicitudes")

TIPOS = {
    "observacion": "Un dato no me calza",
    "solicitud": "Necesito información",
    "sugerencia": "Sugerencia",
    "otro": "Otro",
}
MAX_TEXTO = 2000
MAX_ABIERTAS = 20        # por usuario: evita que una sola cuenta llene la bandeja
ABIERTA, RESPONDIDA, CERRADA = "abierta", "respondida", "cerrada"

_listo = False


def _db():
    global _listo
    db = historial._db()
    if not _listo:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS solicitudes (
                n             INTEGER PRIMARY KEY AUTOINCREMENT,
                creada        TEXT NOT NULL,
                actualizada   TEXT NOT NULL,
                rut           TEXT NOT NULL,
                nombre        TEXT,
                tipo          TEXT NOT NULL,
                estado        TEXT NOT NULL DEFAULT 'abierta',
                referencia    TEXT,
                vista_usuario INTEGER NOT NULL DEFAULT 1,
                vista_tuniche INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS solicitudes_rut ON solicitudes (rut);
            CREATE TABLE IF NOT EXISTS solicitud_mensajes (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                solicitud INTEGER NOT NULL,
                fecha     TEXT NOT NULL,
                lado      TEXT NOT NULL,
                nombre    TEXT,
                texto     TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS solicitud_mensajes_n ON solicitud_mensajes (solicitud);
            """
        )
        _listo = True
    return db


def _ahora() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _limpio(texto) -> str:
    texto = re.sub(r"[ \t]+", " ", str(texto or "")).strip()
    if not texto:
        raise ValueError("Escribe el mensaje antes de enviarlo.")
    if len(texto) > MAX_TEXTO:
        raise ValueError(f"El mensaje es muy largo (máximo {MAX_TEXTO} caracteres).")
    return texto


# ---------- quién responde ----------

def _rut_limpio(rut) -> str:
    return re.sub(r"[^0-9K]", "", str(rut or "").upper())


def es_responsable(usuario: dict | None) -> bool:
    """¿Este usuario atiende las solicitudes? Sus RUT van en SOLICITUDES_RESPONSABLES, separados por coma."""
    propio = _rut_limpio((usuario or {}).get("rut"))
    lista = {_rut_limpio(r) for r in os.getenv("SOLICITUDES_RESPONSABLES", "").split(",")}
    return bool(propio) and propio in lista - {""}


def hay_responsables() -> bool:
    return any(_rut_limpio(r) for r in os.getenv("SOLICITUDES_RESPONSABLES", "").split(","))


# ---------- escribir ----------

def crear(usuario: dict, tipo: str, texto: str, referencia: dict | None = None) -> int:
    """Registra una solicitud nueva. Lanza ValueError si no es válida."""
    texto = _limpio(texto)
    tipo = tipo if tipo in TIPOS else "otro"
    rut = historial._rut(usuario)
    ref = None
    if isinstance(referencia, dict):
        # Solo lo que sirve para entender de qué habla: la pregunta, el título de la respuesta y sus filtros
        ref = json.dumps({k: str(referencia[k])[:300] if not isinstance(referencia[k], list)
                          else [str(x)[:120] for x in referencia[k][:12]]
                          for k in ("pregunta", "titulo", "filtros", "resumen") if referencia.get(k)},
                         ensure_ascii=False)
    with historial._lock:
        db = _db()
        abiertas = db.execute("SELECT COUNT(*) FROM solicitudes WHERE rut = ? AND estado <> ?", (rut, CERRADA)).fetchone()[0]
        if abiertas >= MAX_ABIERTAS:
            raise ValueError("Tienes muchas solicitudes sin cerrar. Espera la respuesta de las anteriores.")
        ahora = _ahora()
        cur = db.execute(
            "INSERT INTO solicitudes (creada, actualizada, rut, nombre, tipo, referencia) VALUES (?, ?, ?, ?, ?, ?)",
            (ahora, ahora, rut, str(usuario.get("name", ""))[:120], tipo, ref))
        n = cur.lastrowid
        db.execute("INSERT INTO solicitud_mensajes (solicitud, fecha, lado, nombre, texto) VALUES (?, ?, 'usuario', ?, ?)",
                   (n, ahora, str(usuario.get("name", ""))[:120], texto))
        db.commit()
    _avisar(n, usuario, tipo, texto)
    return n


def escribir(usuario: dict, n: int, texto: str, cerrar: bool = False) -> None:
    """Agrega un mensaje a una solicitud. El dueño escribe como usuario; un responsable, como Tuniche.
    Lanza LookupError si la solicitud no existe o no es suya."""
    texto = _limpio(texto)
    rut = historial._rut(usuario)
    responsable = es_responsable(usuario)
    with historial._lock:
        db = _db()
        fila = db.execute("SELECT rut FROM solicitudes WHERE n = ?", (n,)).fetchone()
        if not fila or (fila[0] != rut and not responsable):
            raise LookupError("No existe esa solicitud.")
        # En su propia solicitud, un responsable escribe como usuario: nadie se responde a sí mismo como Tuniche
        lado = "usuario" if fila[0] == rut else "tuniche"
        ahora = _ahora()
        db.execute("INSERT INTO solicitud_mensajes (solicitud, fecha, lado, nombre, texto) VALUES (?, ?, ?, ?, ?)",
                   (n, ahora, lado, str(usuario.get("name", ""))[:120], texto))
        if lado == "tuniche":
            db.execute("UPDATE solicitudes SET estado = ?, actualizada = ?, vista_usuario = 0, vista_tuniche = 1 WHERE n = ?",
                       (CERRADA if cerrar else RESPONDIDA, ahora, n))
        else:
            db.execute("UPDATE solicitudes SET estado = ?, actualizada = ?, vista_usuario = 1, vista_tuniche = 0 WHERE n = ?",
                       (ABIERTA, ahora, n))
        db.commit()


def cerrar(usuario: dict, n: int) -> None:
    """Da por terminada una solicitud (su dueño o un responsable)."""
    rut = historial._rut(usuario)
    with historial._lock:
        db = _db()
        fila = db.execute("SELECT rut FROM solicitudes WHERE n = ?", (n,)).fetchone()
        if not fila or (fila[0] != rut and not es_responsable(usuario)):
            raise LookupError("No existe esa solicitud.")
        db.execute("UPDATE solicitudes SET estado = ?, actualizada = ?, vista_tuniche = 1 WHERE n = ?", (CERRADA, _ahora(), n))
        db.commit()


def marcar_vistas(usuario: dict, bandeja: bool = False) -> None:
    """El usuario abrió sus solicitudes (o el responsable, la bandeja): ya vio lo nuevo."""
    with historial._lock:
        db = _db()
        if bandeja and es_responsable(usuario):
            db.execute("UPDATE solicitudes SET vista_tuniche = 1 WHERE vista_tuniche = 0")
        else:
            db.execute("UPDATE solicitudes SET vista_usuario = 1 WHERE rut = ? AND vista_usuario = 0", (historial._rut(usuario),))
        db.commit()


# ---------- leer ----------

def _armar(db, filas: list) -> list[dict]:
    if not filas:
        return []
    ids = [f[0] for f in filas]
    marcas = ",".join("?" * len(ids))
    mensajes: dict = {}
    for sol, fecha, lado, nombre, texto in db.execute(
            f"SELECT solicitud, fecha, lado, nombre, texto FROM solicitud_mensajes WHERE solicitud IN ({marcas}) ORDER BY id", ids):
        mensajes.setdefault(sol, []).append({"fecha": fecha, "lado": lado, "nombre": nombre, "texto": texto})
    out = []
    for n, creada, actualizada, rut, nombre, tipo, estado, referencia, vista_usuario, vista_tuniche in filas:
        try:
            ref = json.loads(referencia) if referencia else None
        except ValueError:
            ref = None
        out.append({"n": n, "creada": creada, "actualizada": actualizada, "rut": rut, "nombre": nombre, "tipo": tipo,
                    "tipo_texto": TIPOS.get(tipo, tipo), "estado": estado, "referencia": ref,
                    "nueva_para_usuario": not vista_usuario, "nueva_para_tuniche": not vista_tuniche,
                    "mensajes": mensajes.get(n, [])})
    return out


_CAMPOS = "n, creada, actualizada, rut, nombre, tipo, estado, referencia, vista_usuario, vista_tuniche"


def del_usuario(usuario: dict) -> list[dict]:
    with historial._lock:
        db = _db()
        filas = db.execute(f"SELECT {_CAMPOS} FROM solicitudes WHERE rut = ? ORDER BY actualizada DESC LIMIT 200",
                           (historial._rut(usuario),)).fetchall()
        return _armar(db, filas)


def bandeja() -> list[dict]:
    """Todas las solicitudes, para los responsables: primero las que esperan respuesta."""
    with historial._lock:
        db = _db()
        filas = db.execute(
            f"SELECT {_CAMPOS} FROM solicitudes ORDER BY CASE estado WHEN 'abierta' THEN 0 WHEN 'respondida' THEN 1 ELSE 2 END, "
            "actualizada DESC LIMIT 500").fetchall()
        return _armar(db, filas)


def resumen(usuario: dict) -> dict:
    """Los contadores que muestra la app: respuestas sin leer y, para un responsable, solicitudes por atender."""
    with historial._lock:
        db = _db()
        sin_leer = db.execute("SELECT COUNT(*) FROM solicitudes WHERE rut = ? AND vista_usuario = 0",
                              (historial._rut(usuario),)).fetchone()[0]
        por_atender = 0
        if es_responsable(usuario):
            por_atender = db.execute("SELECT COUNT(*) FROM solicitudes WHERE estado = ?", (ABIERTA,)).fetchone()[0]
    return {"sin_leer": sin_leer, "por_atender": por_atender, "responsable": es_responsable(usuario),
            "hay_responsables": hay_responsables()}


# ---------- aviso al responsable ----------

def _avisar(n: int, usuario: dict, tipo: str, texto: str) -> None:
    """Si el bot de Telegram está conectado y hay un chat definido (SOLICITUDES_TELEGRAM_CHAT), avisa
    que entró una solicitud. Solo dice que hay una y de quién: el texto se lee en la app. Nunca interrumpe."""
    try:
        chat = os.getenv("SOLICITUDES_TELEGRAM_CHAT", "").strip()
        if not chat:
            return
        from app import telegram_bot
        if not telegram_bot.token() or int(chat) not in telegram_bot.allowed_ids():
            return
        nombre = telegram_bot.html.escape(str(usuario.get("name") or usuario.get("rut") or ""))
        telegram_bot.send_text(int(chat), f"Nueva solicitud N° {n} ({TIPOS.get(tipo, tipo)}) de {nombre}. "
                                          "Revísala en la bandeja de la app.")
    except Exception as err:
        log.warning("No se pudo avisar la solicitud %s por Telegram: %s", n, err)
