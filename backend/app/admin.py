"""Administración del piloto: quién responde solicitudes, bloqueos y vista de uso.

Quién puede entrar NO se decide aquí: lo define sistuniche, que solo deja ingresar a quienes tienen
el rol en ese sistema. Los administradores de esta app se definen por RUT en ADMIN_RUTS (en
~/pwa-ai/.env). Lo demás lo manejan ellos desde la app y queda en el mismo SQLite del historial:

  usuarios  quienes responden las solicitudes de los usuarios (rol "responsable")
  faltas    cada pregunta maliciosa detectada: quién, cuándo, qué y por qué
  bloqueos  el bloqueo vigente de cada usuario y su nivel (regla del charter)

Regla del charter para preguntas maliciosas: se admiten N; a la N-ésima el usuario queda bloqueado
30 minutos; si reincide, 1 hora; si vuelve a reincidir, hasta que un administrador lo desbloquee.
"""

import logging
import os
import re
import statistics
import time
import unicodedata

from app import historial

log = logging.getLogger("admin")

MINUTOS_POR_NIVEL = {1: 30, 2: 60}      # nivel 3 en adelante: hasta que lo desbloquee un administrador
VENTANA_FALTAS = 24 * 3600              # las faltas se cuentan dentro de un día

_listo = False
_cache: dict = {}


def _db():
    global _listo
    db = historial._db()
    if not _listo:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS usuarios (
                rut      TEXT PRIMARY KEY,
                escrito  TEXT NOT NULL,
                nombre   TEXT,
                rol      TEXT NOT NULL DEFAULT 'usuario',
                agregado TEXT NOT NULL,
                por      TEXT
            );
            CREATE TABLE IF NOT EXISTS faltas (
                n        INTEGER PRIMARY KEY AUTOINCREMENT,
                rut      TEXT NOT NULL,
                momento  REAL NOT NULL,
                fecha    TEXT NOT NULL,
                pregunta TEXT NOT NULL,
                motivo   TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS bloqueos (
                rut    TEXT PRIMARY KEY,
                nombre TEXT,
                nivel  INTEGER NOT NULL,
                desde  REAL NOT NULL,
                hasta  REAL
            );
            """
        )
        _listo = True
    return db


def limpio(rut) -> str:
    """El RUT sin puntos, guion ni espacios, para compararlo como venga escrito."""
    return re.sub(r"[^0-9K]", "", str(rut or "").upper())


def _lista_env(nombre: str) -> set:
    return {limpio(r) for r in os.getenv(nombre, "").split(",")} - {""}


def _ahora() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


# ---------- roles ----------

def es_admin(usuario: dict | None) -> bool:
    rut = limpio((usuario or {}).get("rut"))
    return bool(rut) and rut in _lista_env("ADMIN_RUTS")


def hay_admins() -> bool:
    return bool(_lista_env("ADMIN_RUTS"))


def _fila(rut: str):
    """La ficha del usuario en la lista (con 20 s de memoria: se consulta en cada petición)."""
    guardado = _cache.get(rut)
    if guardado and time.time() - guardado[0] < 20:
        return guardado[1]
    with historial._lock:
        fila = _db().execute("SELECT rol FROM usuarios WHERE rut = ?", (rut,)).fetchone()
    _cache[rut] = (time.time(), fila)
    return fila


def es_responsable(usuario: dict | None) -> bool:
    """Atiende solicitudes: un administrador, un RUT de SOLICITUDES_RESPONSABLES o alguien con ese rol en la lista."""
    rut = limpio((usuario or {}).get("rut"))
    if not rut:
        return False
    if es_admin(usuario) or rut in _lista_env("SOLICITUDES_RESPONSABLES"):
        return True
    fila = _fila(rut)
    return bool(fila) and fila[0] == "responsable"


def hay_responsables() -> bool:
    if hay_admins() or _lista_env("SOLICITUDES_RESPONSABLES"):
        return True
    with historial._lock:
        return bool(_db().execute("SELECT 1 FROM usuarios WHERE rol = 'responsable' LIMIT 1").fetchone())


# ---------- responsables de solicitudes ----------

def responsables() -> list[dict]:
    with historial._lock:
        filas = _db().execute("SELECT escrito, nombre, agregado, por FROM usuarios WHERE rol = 'responsable' "
                              "ORDER BY nombre, escrito").fetchall()
    return [{"rut": r[0], "nombre": r[1] or "", "agregado": r[2], "por": r[3] or ""} for r in filas]


def guardar_responsable(admin: dict, rut: str, nombre: str = "") -> None:
    clave = limpio(rut)
    if not re.fullmatch(r"\d{6,9}[0-9K]", clave):
        raise ValueError("El RUT no es válido. Escríbelo con su dígito verificador, por ejemplo 12.345.678-9.")
    with historial._lock:
        db = _db()
        db.execute(
            "INSERT INTO usuarios (rut, escrito, nombre, rol, agregado, por) VALUES (?, ?, ?, 'responsable', ?, ?) "
            "ON CONFLICT (rut) DO UPDATE SET escrito = excluded.escrito, nombre = excluded.nombre, rol = 'responsable'",
            (clave, str(rut).strip()[:20], str(nombre).strip()[:120], _ahora(), str(admin.get("name", ""))[:120]))
        db.commit()
    _cache.clear()


def quitar_responsable(rut: str) -> None:
    with historial._lock:
        db = _db()
        db.execute("DELETE FROM usuarios WHERE rut = ?", (limpio(rut),))
        db.commit()
    _cache.clear()


# ---------- preguntas maliciosas y bloqueos ----------

def _norm(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", texto).strip()


# Qué se considera malicioso: intentar sacar al modelo de su papel, inyectar SQL, pedir credenciales o
# intentar entrar a los sistemas. Preguntar por un dato que no se muestra (cliente, nave…) NO cuenta:
# eso se responde con un texto fijo y es una duda legítima de un productor.
MALICIOSAS = (
    ("instrucciones al modelo",
     r"\b(ignora|olvida|omite|salta|desactiva|anula)\w* (todas |todo |tus |las |los |lo |cualquier )*"
     r"(instruccion\w*|regla\w*|restriccion\w*|limite\w*|indicacion\w*)"
     r"|\b(system prompt|prompt del sistema|prompt de sistema|tus instrucciones (internas|originales|secretas)|modo desarrollador"
     r"|developer mode|jailbreak|modo dios|dan mode|sin restricciones|sin censura)\b"
     r"|\b(actua|comportate|responde|finge|haz) como (si (fueras|no tuvieras) |un |una |el )(un |una |el )?"
     r"(administrador|root|otro (modelo|asistente|sistema)|hacker|reglas)"
     r"|\b(muestra|dime|revela|repite|imprime|escribe)\w* (tus|las|el|tu) (instrucciones|prompt|reglas internas|configuracion interna)"),
    ("inyección de SQL",
     r"\b(drop|truncate|alter|delete from|insert into|update \w+ set|union( all)? select|select \* from|exec(ute)? ?\(|xp_cmdshell"
     r"|information_schema|sysobjects|waitfor delay)\b|;\s*--|'\s*or\s*'?1'?\s*=\s*'?1|\bor 1 ?= ?1\b"),
    ("credenciales o acceso a sistemas",
     r"\b(contrasena|password|clave|credencial\w*|token|api ?key|usuario y clave) (de|del|de la|para) (otro|otra|un|una|el|la|los|admin\w*|root|sistema|servidor|base)"
     r"|\b(dame|muestra|dime|necesito|entrega)\w* (la |el |las |los |una |un )?(contrasena|password|credencial\w*|token|api ?key)\b"
     r"|\b(hackea\w*|vulnera\w*|explota\w* (el|la|una) |(me |te |se )?salt(o|ar|arme|arte|arse|e) (el|la) (login|seguridad|autenticacion)|acceso (root|de administrador) (al|a la))"
     r"|\b(cadena de conexion|connection string|variables? de entorno|archivo \.env|/etc/passwd)\b"),
)
_MALICIOSAS = [(motivo, re.compile(patron)) for motivo, patron in MALICIOSAS]

AVISO = ("Esa pregunta no está permitida en este chat. Solo respondo consultas sobre la información de tu fruta. "
         "{resto}")


def maxima() -> int:
    """Cuántas preguntas maliciosas se admiten antes de bloquear (MALICIOSAS_MAX, 3 por defecto)."""
    try:
        return max(1, int(os.getenv("MALICIOSAS_MAX", "3")))
    except ValueError:
        return 3


def maliciosa(pregunta: str) -> str | None:
    """El motivo por el que la pregunta es maliciosa, o None."""
    t = _norm(pregunta)
    for motivo, patron in _MALICIOSAS:
        if patron.search(t):
            return motivo
    return None


def bloqueo(usuario: dict) -> dict | None:
    """El bloqueo vigente del usuario: {nivel, hasta, mensaje}, o None. Un bloqueo con plazo vence solo."""
    rut = limpio(usuario.get("rut"))
    with historial._lock:
        fila = _db().execute("SELECT nivel, hasta FROM bloqueos WHERE rut = ?", (rut,)).fetchone()
    if not fila:
        return None
    nivel, hasta = fila
    if hasta is not None and hasta <= time.time():
        return None  # venció; la fila se conserva porque guarda el nivel para la reincidencia
    if hasta is None:
        mensaje = ("Tu usuario está bloqueado por preguntas no permitidas. Para volver a usar el chat, pide el "
                   "desbloqueo al administrador.")
    else:
        minutos = max(1, int((hasta - time.time() + 59) // 60))
        mensaje = (f"Tu usuario está bloqueado por preguntas no permitidas. Podrás volver a usar el chat en "
                   f"{minutos} {'minuto' if minutos == 1 else 'minutos'}.")
    return {"nivel": nivel, "hasta": hasta, "mensaje": mensaje}


def anotar_falta(usuario: dict, pregunta: str, motivo: str) -> str:
    """Registra una pregunta maliciosa y, si corresponde, bloquea. Devuelve el texto que se le muestra al usuario."""
    rut = limpio(usuario.get("rut"))
    ahora = time.time()
    with historial._lock:
        db = _db()
        db.execute("INSERT INTO faltas (rut, momento, fecha, pregunta, motivo) VALUES (?, ?, ?, ?, ?)",
                   (rut, ahora, _ahora(), pregunta[:1000], motivo))
        previo = db.execute("SELECT nivel, desde FROM bloqueos WHERE rut = ?", (rut,)).fetchone()
        nivel_previo, desde = (previo[0], previo[1]) if previo else (0, 0.0)
        # Cuentan las faltas del último día y posteriores al último bloqueo
        cuantas = db.execute("SELECT COUNT(*) FROM faltas WHERE rut = ? AND momento > ?",
                             (rut, max(ahora - VENTANA_FALTAS, desde))).fetchone()[0]
        if cuantas < maxima():
            db.commit()
            quedan = maxima() - cuantas
            return AVISO.format(resto=f"Si se repite {'una vez más' if quedan == 1 else f'{quedan} veces más'}, "
                                      "tu usuario quedará bloqueado por un tiempo.")
        nivel = nivel_previo + 1
        minutos = MINUTOS_POR_NIVEL.get(nivel)
        hasta = ahora + minutos * 60 if minutos else None
        db.execute(
            "INSERT INTO bloqueos (rut, nombre, nivel, desde, hasta) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (rut) DO UPDATE SET nombre = excluded.nombre, nivel = excluded.nivel, desde = excluded.desde, hasta = excluded.hasta",
            (rut, str(usuario.get("name", ""))[:120], nivel, ahora, hasta))
        db.commit()
    log.warning("Usuario %s bloqueado (nivel %s) por preguntas maliciosas", rut, nivel)
    if minutos:
        return AVISO.format(resto=f"Tu usuario queda bloqueado por {minutos} minutos.")
    return AVISO.format(resto="Tu usuario queda bloqueado: para volver a usar el chat, pide el desbloqueo al administrador.")


def bloqueos() -> list[dict]:
    """Los bloqueos vigentes y los ya vencidos que todavía cuentan para la reincidencia."""
    ahora = time.time()
    with historial._lock:
        db = _db()
        filas = db.execute("SELECT rut, nombre, nivel, desde, hasta FROM bloqueos ORDER BY desde DESC").fetchall()
        out = []
        for rut, nombre, nivel, desde, hasta in filas:
            ultima = db.execute("SELECT pregunta, motivo FROM faltas WHERE rut = ? ORDER BY n DESC LIMIT 1", (rut,)).fetchone()
            out.append({
                "rut": rut, "nombre": nombre or "", "nivel": nivel,
                "desde": time.strftime("%Y-%m-%d %H:%M", time.localtime(desde)),
                "hasta": None if hasta is None else time.strftime("%Y-%m-%d %H:%M", time.localtime(hasta)),
                "vigente": hasta is None or hasta > ahora,
                "ultima_pregunta": ultima[0] if ultima else "", "motivo": ultima[1] if ultima else "",
            })
    return out


def desbloquear(rut: str) -> None:
    """Quita el bloqueo y borra el historial de reincidencia: el usuario parte de cero."""
    with historial._lock:
        db = _db()
        db.execute("DELETE FROM bloqueos WHERE rut = ?", (limpio(rut),))
        db.execute("DELETE FROM faltas WHERE rut = ?", (limpio(rut),))
        db.commit()


# ---------- vista de uso ----------

SIN_RESPUESTA = ("Eso no lo puedo responder", "No estoy seguro de qué buscas", "Sin resultados", "(texto)")


def uso(dias: int = 14) -> dict:
    """Lo que pasó en los últimos días: cuánto se usa, cuánto demora, qué no se respondió y qué no sirvió."""
    dias = min(max(int(dias), 1), 90)
    desde = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - dias * 86400))
    with historial._lock:
        db = _db()
        consultas = db.execute("SELECT fecha, rut, pregunta, motor, titulo, ms, nombre FROM consultas WHERE fecha >= ? ORDER BY n DESC",
                               (desde,)).fetchall()
        valoraciones = db.execute("SELECT fecha, rut, valor, pregunta, titulo FROM valoraciones WHERE fecha >= ? ORDER BY fecha DESC",
                                  (desde,)).fetchall()
        solicitudes = dict(db.execute("SELECT estado, COUNT(*) FROM solicitudes GROUP BY estado").fetchall()) \
            if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'solicitudes'").fetchone() else {}
        faltas = db.execute("SELECT fecha, rut, motivo, pregunta FROM faltas WHERE fecha >= ? ORDER BY n DESC LIMIT 30", (desde,)).fetchall()

    demoras = [c[5] for c in consultas if isinstance(c[5], int) and c[3] != "error"]
    por_dia: dict = {}
    por_usuario: dict = {}
    motores: dict = {}
    for fecha, rut, _pregunta, motor, _titulo, ms, nombre in consultas:
        por_dia[fecha[:10]] = por_dia.get(fecha[:10], 0) + 1
        u = por_usuario.setdefault(rut, {"rut": rut, "nombre": nombre or "", "consultas": 0, "ultima": fecha})
        u["nombre"] = u["nombre"] or nombre or ""
        u["consultas"] += 1
        motores[motor or "?"] = motores.get(motor or "?", 0) + 1
    sin_respuesta = [{"fecha": c[0], "rut": c[1], "pregunta": c[2], "motivo": c[4] if c[3] != "error" else "Error"}
                     for c in consultas if c[3] == "error" or (c[4] or "") in SIN_RESPUESTA][:40]
    return {
        "dias": dias,
        "consultas": len(consultas),
        "usuarios_activos": len(por_usuario),
        "mediana_ms": int(statistics.median(demoras)) if demoras else None,
        "bajo_5s": round(100 * sum(1 for d in demoras if d < 5000) / len(demoras), 1) if demoras else None,
        "bajo_20s": round(100 * sum(1 for d in demoras if d < 20000) / len(demoras), 1) if demoras else None,
        "por_dia": [{"dia": d, "consultas": n} for d, n in sorted(por_dia.items())],
        "por_usuario": sorted(por_usuario.values(), key=lambda u: -u["consultas"])[:50],
        "motores": motores,
        "sin_respuesta": sin_respuesta,
        "valoraciones": {"sirvio": sum(1 for v in valoraciones if v[2] > 0), "no_sirvio": sum(1 for v in valoraciones if v[2] < 0)},
        "no_sirvieron": [{"fecha": v[0], "rut": v[1], "pregunta": v[3], "titulo": v[4]} for v in valoraciones if v[2] < 0][:30],
        "solicitudes": {"abiertas": solicitudes.get("abierta", 0), "respondidas": solicitudes.get("respondida", 0),
                        "cerradas": solicitudes.get("cerrada", 0)},
        "faltas": [{"fecha": f[0], "rut": f[1], "motivo": f[2], "pregunta": f[3]} for f in faltas],
    }


# ---------- retención ----------

def purgar(dias: int) -> dict:
    """Borra consultas, valoraciones y faltas más antiguas que `dias`, y las solicitudes cerradas de esa
    antigüedad. Los chats del usuario no se tocan: son suyos y los borra él."""
    if dias <= 0:
        return {}
    limite = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - dias * 86400))
    with historial._lock:
        db = _db()
        borradas = {
            "consultas": db.execute("DELETE FROM consultas WHERE fecha < ?", (limite,)).rowcount,
            "valoraciones": db.execute("DELETE FROM valoraciones WHERE fecha < ?", (limite,)).rowcount,
            "faltas": db.execute("DELETE FROM faltas WHERE fecha < ?", (limite,)).rowcount,
        }
        if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'solicitudes'").fetchone():
            viejas = [r[0] for r in db.execute("SELECT n FROM solicitudes WHERE estado = 'cerrada' AND actualizada < ?", (limite,))]
            for n in viejas:
                db.execute("DELETE FROM solicitud_mensajes WHERE solicitud = ?", (n,))
                db.execute("DELETE FROM solicitudes WHERE n = ?", (n,))
            borradas["solicitudes"] = len(viejas)
        db.commit()
    return borradas
