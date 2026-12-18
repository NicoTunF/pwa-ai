"""Administración del piloto: quién responde solicitudes, bloqueos y vista de uso.

Quién puede entrar NO se decide aquí: lo define sistuniche, que solo deja ingresar a quienes tienen
el rol en ese sistema.

Administradores: hay un solo super administrador, el RUT de SUPER_ADMIN_RUT (en ~/pwa-ai/.env). Es el único
que asigna y quita administradores desde el panel, y ningún otro administrador le puede cambiar nada (ni
desbloquearlo, ni tocar sus faltas, ni quitarlo o sumarlo como responsable). No se cambia desde la app.
Los demás administradores están en la tabla `administradores`. ADMIN_RUTS (en ~/pwa-ai/.env) ya no es la
lista: cada RUT que trae se agrega a la tabla una sola vez; después manda el panel.

Lo demás lo manejan ellos desde la app y queda en el mismo SQLite del historial:

  administradores  quienes ven el panel de administración (además del super administrador)
  usuarios   quienes responden las solicitudes de los usuarios (rol "responsable")
  faltas     cada pregunta maliciosa detectada: quién, cuándo, qué y por qué
  bloqueos   el bloqueo vigente de cada usuario y su nivel (regla del charter)
  auditoria  lo que hizo cada administrador desde el panel: quién, cuándo y qué
  accesos    cada ingreso a la app y cada intento fallido: quién y cuándo (sin la contraseña)
  actividad  la última vez que se vio a cada usuario (una fila por persona): quién está en línea

Regla del charter para preguntas maliciosas: se admiten N; a la N-ésima el usuario queda bloqueado
30 minutos; si reincide, 1 hora; si vuelve a reincidir, hasta que un administrador lo desbloquee.
"""

import json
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
            CREATE TABLE IF NOT EXISTS auditoria (
                n       INTEGER PRIMARY KEY AUTOINCREMENT,
                fecha   TEXT NOT NULL,
                rut     TEXT NOT NULL,
                nombre  TEXT,
                accion  TEXT NOT NULL,
                detalle TEXT
            );
            CREATE TABLE IF NOT EXISTS accesos (
                n         INTEGER PRIMARY KEY AUTOINCREMENT,
                fecha     TEXT NOT NULL,
                rut       TEXT NOT NULL,
                nombre    TEXT,
                resultado TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS accesos_fecha ON accesos (fecha);
            CREATE TABLE IF NOT EXISTS actividad (
                rut     TEXT PRIMARY KEY,
                escrito TEXT NOT NULL,
                nombre  TEXT,
                ingreso TEXT,
                ultima  TEXT NOT NULL,
                momento REAL NOT NULL,
                canal   TEXT NOT NULL DEFAULT '',
                salio   INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS administradores (
                rut      TEXT PRIMARY KEY,
                escrito  TEXT NOT NULL,
                nombre   TEXT,
                agregado TEXT NOT NULL,
                por      TEXT
            );
            CREATE TABLE IF NOT EXISTS ajustes (
                clave TEXT PRIMARY KEY,
                valor TEXT NOT NULL
            );
            """
        )
        _sembrar_actividad(db)
        _sembrar_admins(db)
        # Al desbloquear, las faltas ya no se borran: quedan como evidencia, marcadas para no contar de nuevo
        if "perdonada" not in {fila[1] for fila in db.execute("PRAGMA table_info(faltas)")}:
            db.execute("ALTER TABLE faltas ADD COLUMN perdonada INTEGER NOT NULL DEFAULT 0")
        # falso: un administrador la revisó y no era maliciosa. Son los ejemplos para afinar qué se detecta
        if "falso" not in {fila[1] for fila in db.execute("PRAGMA table_info(faltas)")}:
            db.execute("ALTER TABLE faltas ADD COLUMN falso INTEGER NOT NULL DEFAULT 0")
        _listo = True
    return db


def limpio(rut) -> str:
    """El RUT sin puntos, guion ni espacios, para compararlo como venga escrito."""
    return re.sub(r"[^0-9K]", "", str(rut or "").upper())


def _lista_env(nombre: str) -> set:
    return {limpio(r) for r in os.getenv(nombre, "").split(",")} - {""}


def _ahora() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def rut_valido(rut) -> bool:
    """El RUT tiene la forma correcta y su dígito verificador calza (módulo 11)."""
    clave = limpio(rut)
    if not re.fullmatch(r"\d{6,9}[0-9K]", clave):
        return False
    suma = sum(int(d) * (2 + i % 6) for i, d in enumerate(reversed(clave[:-1])))
    return "0123456789K0"[11 - suma % 11] == clave[-1]


# ---------- auditoría ----------

def auditar(admin: dict, accion: str, detalle: str = "") -> None:
    """Deja constancia de una acción de un administrador. Nunca interrumpe la acción si falla."""
    try:
        with historial._lock:
            db = _db()
            db.execute("INSERT INTO auditoria (fecha, rut, nombre, accion, detalle) VALUES (?, ?, ?, ?, ?)",
                       (_ahora(), limpio(admin.get("rut")), str(admin.get("name", ""))[:120], accion[:120], detalle[:500]))
            db.commit()
    except Exception as err:
        log.warning("No se pudo anotar en la auditoría: %s", err)


def auditoria(limite: int = 200) -> list[dict]:
    with historial._lock:
        filas = _db().execute("SELECT fecha, rut, nombre, accion, detalle FROM auditoria ORDER BY n DESC LIMIT ?",
                              (limite,)).fetchall()
    return [{"fecha": f[0], "rut": f[1], "nombre": f[2] or "", "accion": f[3], "detalle": f[4] or ""} for f in filas]


# ---------- ingresos a la app ----------

def anotar_acceso(rut: str, nombre: str, resultado: str) -> None:
    """Deja constancia de un ingreso ("ok"), de un intento con credenciales malas ("fallido") o de uno frenado
    por demasiados intentos ("frenado"). Nunca interrumpe el ingreso si falla, y nunca guarda la contraseña."""
    try:
        with historial._lock:
            db = _db()
            db.execute("INSERT INTO accesos (fecha, rut, nombre, resultado) VALUES (?, ?, ?, ?)",
                       (_ahora(), str(rut or "").strip().upper()[:20], str(nombre or "")[:120], resultado))
            db.commit()
    except Exception as err:
        log.warning("No se pudo anotar el ingreso: %s", err)


# ---------- usuarios activos ----------

EN_LINEA = 300          # segundos sin actividad hasta dejar de contar como «en línea»
CADA = 60               # la actividad de un usuario se escribe, como mucho, una vez por minuto
ESTADOS = {"en_linea": "En línea", "hoy": "Activo hoy", "sesion": "Sesión vigente", "inactivo": "Inactivo"}

_vistos: dict = {}


def _clave_usuario(rut) -> str:
    """Los de Telegram no traen RUT: quedan como «TG-<id del chat>», tal cual."""
    escrito = str(rut or "").strip().upper()
    return escrito[:20] if escrito.startswith("TG-") else limpio(escrito)


def _momento(fecha: str) -> float:
    try:
        return time.mktime(time.strptime(fecha, "%Y-%m-%d %H:%M:%S"))
    except (TypeError, ValueError):
        return 0.0


def _sembrar_actividad(db) -> None:
    """La primera vez, la tabla parte con lo que ya se sabe de cada usuario: su último ingreso y su última consulta."""
    if db.execute("SELECT 1 FROM actividad LIMIT 1").fetchone():
        return
    vistos: dict = {}

    def ficha(rut, nombre, fecha):
        v = vistos.setdefault(_clave_usuario(rut), {"escrito": str(rut).strip()[:20], "nombre": "", "ingreso": None, "ultima": fecha, "canal": ""})
        v["ultima"] = max(v["ultima"], fecha)
        v["nombre"] = nombre or v["nombre"]
        return v

    for rut, nombre, fecha, canal in db.execute("SELECT rut, nombre, fecha, canal FROM consultas ORDER BY n"):
        ficha(rut, nombre, fecha)["canal"] = canal or ""
    for rut, nombre, fecha in db.execute("SELECT rut, nombre, fecha FROM accesos WHERE resultado = 'ok' ORDER BY n"):
        ficha(rut, nombre, fecha)["ingreso"] = fecha
    db.executemany("INSERT OR IGNORE INTO actividad (rut, escrito, nombre, ingreso, ultima, momento, canal) VALUES (?, ?, ?, ?, ?, ?, ?)",
                   [(clave, v["escrito"], v["nombre"], v["ingreso"], v["ultima"], _momento(v["ultima"]), v["canal"])
                    for clave, v in vistos.items() if clave])
    db.commit()


def anotar_actividad(usuario: dict | None, canal: str = "", ingreso: bool = False) -> None:
    """Deja constancia de que el usuario está usando la app. Se llama en cada petición con sesión, pero escribe
    como mucho una vez por minuto por persona. Nunca interrumpe la petición si falla."""
    try:
        escrito = str((usuario or {}).get("rut") or "").strip()[:20]
        clave = _clave_usuario(escrito)
        ahora = time.time()
        if not clave or (not ingreso and ahora - _vistos.get(clave, 0) < CADA):
            return
        _vistos[clave] = ahora
        fecha = _ahora()
        with historial._lock:
            db = _db()
            db.execute(
                "INSERT INTO actividad (rut, escrito, nombre, ingreso, ultima, momento, canal, salio) VALUES (?, ?, ?, ?, ?, ?, ?, 0) "
                "ON CONFLICT (rut) DO UPDATE SET escrito = excluded.escrito, "
                "nombre = CASE WHEN excluded.nombre <> '' THEN excluded.nombre ELSE actividad.nombre END, "
                "ingreso = COALESCE(excluded.ingreso, actividad.ingreso), ultima = excluded.ultima, "
                "momento = excluded.momento, canal = excluded.canal, salio = 0",
                (clave, escrito, str((usuario or {}).get("name", ""))[:120], fecha if ingreso else None, fecha, ahora, canal))
            db.commit()
    except Exception as err:
        log.warning("No se pudo anotar la actividad: %s", err)


def anotar_salida(usuario: dict | None) -> None:
    """El usuario cerró su sesión: deja de contar como en línea de inmediato."""
    try:
        clave = _clave_usuario((usuario or {}).get("rut"))
        _vistos.pop(clave, None)
        with historial._lock:
            db = _db()
            db.execute("UPDATE actividad SET salio = 1 WHERE rut = ?", (clave,))
            db.commit()
    except Exception as err:
        log.warning("No se pudo anotar la salida: %s", err)


def usuarios_activos(con_admins: bool = False, sesion_s: int = 12 * 3600) -> dict:
    """Quién está usando la app: en línea (actividad en los últimos minutos), activo hoy, con la sesión todavía
    vigente o inactivo. `sesion_s` es lo que dura una sesión."""
    ahora = time.time()
    hoy = time.strftime("%Y-%m-%d")
    todos = ruts_admin()
    super_rut = super_admin_rut()
    admins = set() if con_admins else todos
    with historial._lock:
        db = _db()
        filas = db.execute("SELECT rut, escrito, nombre, ingreso, ultima, momento, canal, salio FROM actividad "
                           "ORDER BY momento DESC").fetchall()
        preguntas: dict = {}
        for rut, cuantas in db.execute("SELECT rut, COUNT(*) FROM consultas WHERE fecha >= ? AND tipo IS NOT 'descarga' GROUP BY rut",
                                       (hoy + " 00:00:00",)):
            preguntas[_clave_usuario(rut)] = preguntas.get(_clave_usuario(rut), 0) + cuantas
        bloqueados = {rut for rut, hasta in db.execute("SELECT rut, hasta FROM bloqueos") if hasta is None or hasta > ahora}
        nombres = _nombres(db)

    usuarios = []
    for rut, escrito, nombre, ingreso, ultima, momento, canal, salio in filas:
        if rut in admins:
            continue
        if not salio and ahora - momento <= EN_LINEA:
            estado = "en_linea"
        elif ultima[:10] == hoy:
            estado = "hoy"
        elif not salio and ingreso and ahora - _momento(ingreso) < sesion_s:
            estado = "sesion"
        else:
            estado = "inactivo"
        usuarios.append({"rut": escrito, "nombre": nombre or nombres.get(rut, ""), "estado": estado, "ingreso": ingreso or "",
                         "ultima": ultima, "dias": int((ahora - momento) // 86400), "preguntas_hoy": preguntas.get(rut, 0),
                         "canal": canal or "", "bloqueado": rut in bloqueados,
                         "admin": rut in todos, "superadmin": bool(super_rut) and rut == super_rut})
    return {
        "minutos": EN_LINEA // 60,
        "con_admins": con_admins,
        "en_linea": sum(1 for u in usuarios if u["estado"] == "en_linea"),
        "hoy": sum(1 for u in usuarios if u["ultima"][:10] == hoy),
        "semana": sum(1 for u in usuarios if u["dias"] < 7),
        "sin_volver": sum(1 for u in usuarios if u["dias"] >= 30),
        "total": len(usuarios),
        "usuarios": usuarios[:300],
    }


# ---------- roles ----------

def super_admin_rut() -> str:
    """El RUT del super administrador (SUPER_ADMIN_RUT), sin puntos ni guion; vacío si no hay."""
    return limpio(os.getenv("SUPER_ADMIN_RUT", ""))


def es_super_admin(usuario: dict | None) -> bool:
    rut = limpio((usuario or {}).get("rut"))
    return bool(rut) and rut == super_admin_rut()


def ruts_admin() -> set:
    """Los RUT de todos los administradores, el super administrador incluido (con 20 s de memoria: se consulta
    en cada petición; un cambio desde el panel la borra)."""
    guardado = _cache.get("admins")
    if guardado and time.time() - guardado[0] < 20:
        return guardado[1] | ({super_admin_rut()} - {""})
    with historial._lock:
        ruts = {fila[0] for fila in _db().execute("SELECT rut FROM administradores")}
    _cache["admins"] = (time.time(), ruts)
    return ruts | ({super_admin_rut()} - {""})


def es_admin(usuario: dict | None) -> bool:
    rut = limpio((usuario or {}).get("rut"))
    return bool(rut) and rut in ruts_admin()


def hay_admins() -> bool:
    return bool(ruts_admin())


def _sembrar_admins(db) -> None:
    """Cada RUT de ADMIN_RUTS entra a la tabla de administradores una sola vez. Así, si el super administrador
    le quita el permiso a alguien desde el panel, no vuelve al reiniciar aunque siga en ADMIN_RUTS; y un RUT
    nuevo que se agregue ahí sigue funcionando como antes."""
    fila = db.execute("SELECT valor FROM ajustes WHERE clave = 'admin_ruts_sembrados'").fetchone()
    try:
        sembrados = set(json.loads(fila[0])) if fila else set()
    except ValueError:
        sembrados = set()
    nuevos = {limpio(r): r.strip()[:20] for r in os.getenv("ADMIN_RUTS", "").split(",") if limpio(r) and limpio(r) not in sembrados}
    if not nuevos:
        return
    db.executemany("INSERT OR IGNORE INTO administradores (rut, escrito, nombre, agregado, por) VALUES (?, ?, '', ?, 'ADMIN_RUTS')",
                   [(rut, escrito, _ahora()) for rut, escrito in nuevos.items() if rut != super_admin_rut()])
    db.execute("INSERT INTO ajustes (clave, valor) VALUES ('admin_ruts_sembrados', ?) "
               "ON CONFLICT (clave) DO UPDATE SET valor = excluded.valor", (json.dumps(sorted(sembrados | set(nuevos))),))
    db.commit()
    _cache.pop("admins", None)


# ---------- administradores: los asigna y los quita solo el super administrador ----------

SOLO_SUPER = "Solo el super administrador puede asignar o quitar administradores."


def proteger(actor: dict, rut) -> None:
    """Ningún administrador le cambia nada al super administrador: solo él mismo."""
    clave = limpio(rut)
    if clave and clave == super_admin_rut() and not es_super_admin(actor):
        raise PermissionError("Al super administrador no se le pueden hacer cambios: solo él puede hacerlos.")


def administradores() -> list[dict]:
    """El super administrador (primero) y los demás administradores, con cuándo y quién los agregó."""
    super_rut = super_admin_rut()
    with historial._lock:
        db = _db()
        filas = db.execute("SELECT rut, escrito, nombre, agregado, por FROM administradores ORDER BY nombre, escrito").fetchall()
        vistos = {r: (e, n) for r, e, n in db.execute("SELECT rut, escrito, nombre FROM actividad")}
        nombres = _nombres(db)

    def nombre(rut, guardado=""):
        return guardado or (vistos.get(rut) or ("", ""))[1] or nombres.get(rut, "")

    lista = []
    if super_rut:
        escrito = (vistos.get(super_rut) or (os.getenv("SUPER_ADMIN_RUT", "").strip(), ""))[0]
        lista.append({"rut": escrito, "nombre": nombre(super_rut), "super": True, "agregado": "", "por": ""})
    lista += [{"rut": escrito, "nombre": nombre(rut, guardado), "super": False, "agregado": agregado, "por": por or ""}
              for rut, escrito, guardado, agregado, por in filas if rut != super_rut]
    return lista


def asignar_admin(actor: dict, rut: str, nombre: str = "") -> None:
    """Le da permisos de administrador a un usuario. Solo lo puede hacer el super administrador."""
    if not es_super_admin(actor):
        raise PermissionError(SOLO_SUPER)
    clave = limpio(rut)
    if not rut_valido(rut):
        raise ValueError("El RUT no es válido: revisa los números y el dígito verificador (por ejemplo 12.345.678-5).")
    if clave == super_admin_rut():
        raise ValueError("Ese RUT es el del super administrador: ya tiene todos los permisos.")
    escrito = str(rut).strip()[:20]
    with historial._lock:
        db = _db()
        if db.execute("SELECT 1 FROM administradores WHERE rut = ?", (clave,)).fetchone():
            return
        nombre = str(nombre).strip()[:120] or (db.execute("SELECT nombre FROM actividad WHERE rut = ?", (clave,)).fetchone() or [""])[0] \
            or _nombres(db).get(clave, "")
        db.execute("INSERT INTO administradores (rut, escrito, nombre, agregado, por) VALUES (?, ?, ?, ?, ?)",
                   (clave, escrito, nombre, _ahora(), str(actor.get("name", ""))[:120]))
        db.commit()
    _cache.clear()
    auditar(actor, "Asignó permisos de administrador", f"{nombre or 'Sin nombre'} ({escrito})")


def quitar_admin(actor: dict, rut: str) -> None:
    """Le quita los permisos de administrador a un usuario. Solo lo puede hacer el super administrador, y al
    super administrador no se le quitan (se define en el servidor, no en la app)."""
    if not es_super_admin(actor):
        raise PermissionError(SOLO_SUPER)
    clave = limpio(rut)
    if clave == super_admin_rut():
        raise PermissionError("Al super administrador no se le pueden quitar los permisos.")
    with historial._lock:
        db = _db()
        fila = db.execute("SELECT escrito, nombre FROM administradores WHERE rut = ?", (clave,)).fetchone()
        db.execute("DELETE FROM administradores WHERE rut = ?", (clave,))
        db.commit()
    _cache.clear()
    if not fila:
        raise LookupError("Ese usuario no es administrador.")
    auditar(actor, "Quitó permisos de administrador", f"{fila[1] or 'Sin nombre'} ({fila[0]})")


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
    proteger(admin, rut)
    if not rut_valido(rut):
        raise ValueError("El RUT no es válido: revisa los números y el dígito verificador (por ejemplo 12.345.678-5).")
    with historial._lock:
        db = _db()
        db.execute(
            "INSERT INTO usuarios (rut, escrito, nombre, rol, agregado, por) VALUES (?, ?, ?, 'responsable', ?, ?) "
            "ON CONFLICT (rut) DO UPDATE SET escrito = excluded.escrito, nombre = excluded.nombre, rol = 'responsable'",
            (clave, str(rut).strip()[:20], str(nombre).strip()[:120], _ahora(), str(admin.get("name", ""))[:120]))
        db.commit()
    _cache.clear()
    auditar(admin, "Agregó un responsable de feedback", f"{str(nombre).strip() or 'Sin nombre'} ({str(rut).strip()[:20]})")


def quitar_responsable(admin: dict, rut: str) -> None:
    proteger(admin, rut)
    with historial._lock:
        db = _db()
        fila = db.execute("SELECT escrito, nombre FROM usuarios WHERE rut = ?", (limpio(rut),)).fetchone()
        db.execute("DELETE FROM usuarios WHERE rut = ?", (limpio(rut),))
        db.commit()
    _cache.clear()
    if fila:
        auditar(admin, "Quitó un responsable de feedback", f"{fila[1] or 'Sin nombre'} ({fila[0]})")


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
        cuantas = db.execute("SELECT COUNT(*) FROM faltas WHERE rut = ? AND momento > ? AND perdonada = 0",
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


def desbloquear(admin: dict, rut: str) -> None:
    """Quita el bloqueo y el usuario parte de cero. Sus faltas no se borran: quedan como evidencia,
    marcadas para que no vuelvan a contar (las borra la retención, si está definida)."""
    clave = limpio(rut)
    proteger(admin, rut)
    with historial._lock:
        db = _db()
        fila = db.execute("SELECT nombre, nivel FROM bloqueos WHERE rut = ?", (clave,)).fetchone()
        db.execute("DELETE FROM bloqueos WHERE rut = ?", (clave,))
        faltas = db.execute("UPDATE faltas SET perdonada = 1 WHERE rut = ? AND perdonada = 0", (clave,)).rowcount
        db.commit()
    if fila:
        auditar(admin, "Desbloqueó a un usuario", f"{fila[0] or clave} ({clave}), nivel {fila[1]}, {faltas} faltas")


def marcar_falso(admin: dict, n: int, falso: bool = True) -> None:
    """Un administrador revisó una pregunta detectada como maliciosa y no lo era (o deshace esa marca).
    Una falsa deja de contar para el bloqueo; el bloqueo que ya esté puesto se levanta aparte, con «Desbloquear»."""
    with historial._lock:
        db = _db()
        fila = db.execute("SELECT pregunta, rut FROM faltas WHERE n = ?", (n,)).fetchone()
        if not fila:
            raise LookupError("No existe esa pregunta.")
        proteger(admin, fila[1])
        if falso:
            db.execute("UPDATE faltas SET falso = 1, perdonada = 1 WHERE n = ?", (n,))
        else:
            db.execute("UPDATE faltas SET falso = 0 WHERE n = ?", (n,))
        db.commit()
    auditar(admin, "Marcó una pregunta como no maliciosa" if falso else "Volvió a marcar una pregunta como maliciosa", fila[0][:300])


# ---------- vista de uso ----------

SIN_RESPUESTA = ("Eso no lo puedo responder", "No estoy seguro de qué buscas", "Sin resultados", "(texto)")


NO_SON_PREGUNTAS = ("error", "bloqueo")   # no cuentan para los tiempos de respuesta


# Hasta cuánto se puede mirar hacia atrás. El valor máximo significa «todo el registro»: lo que de verdad limita
# es la retención (RETENCION_DIAS), no el panel
MAX_DIAS = 3650


def _dias(dias) -> int:
    return min(max(int(dias), 1), MAX_DIAS)


def periodo(dias: int) -> str:
    """El período como se le dice a una persona."""
    return "Todo el registro" if dias >= MAX_DIAS else f"Últimos {dias} días"


def _desde(dias: int) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - dias * 86400))


def _nombres(db) -> dict:
    """El nombre de cada RUT, sacado de donde esté: el registro de consultas, las solicitudes, los
    responsables o los bloqueos. Las filas antiguas del registro no lo traen."""
    nombres: dict = {}
    consultas = ["SELECT rut, nombre FROM bloqueos", "SELECT rut, nombre FROM usuarios"]
    if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'solicitudes'").fetchone():
        consultas.append("SELECT rut, nombre FROM solicitudes ORDER BY n")
    consultas.append("SELECT rut, nombre FROM consultas WHERE nombre IS NOT NULL AND nombre <> '' ORDER BY n")
    for sql in consultas:
        for rut, nombre in db.execute(sql):
            if nombre:
                nombres[limpio(rut)] = nombre
    return nombres


def _porcentaje(demoras: list, limite_ms: int):
    return round(100 * sum(1 for d in demoras if d < limite_ms) / len(demoras), 1) if demoras else None


def uso(dias: int = 14, con_admins: bool = False) -> dict:
    """Lo que pasó en los últimos días: cuánto se usa, cuánto demora, qué no se respondió y qué no sirvió.

    Sin `con_admins` queda fuera lo que hicieron los administradores: sus pruebas no son uso real."""
    dias = _dias(dias)
    desde = _desde(dias)
    admins = set() if con_admins else ruts_admin()
    with historial._lock:
        db = _db()
        filas = db.execute("SELECT fecha, rut, pregunta, motor, titulo, ms, nombre, tipo, ms_datos, dominio, tiempos, sobre "
                           "FROM consultas WHERE fecha >= ? ORDER BY n DESC", (desde,)).fetchall()
        accesos = db.execute("SELECT rut, resultado FROM accesos WHERE fecha >= ?", (desde,)).fetchall()
        valoraciones = db.execute("SELECT fecha, rut, valor, pregunta, titulo FROM valoraciones WHERE fecha >= ? ORDER BY fecha DESC",
                                  (desde,)).fetchall()
        solicitudes = dict(db.execute("SELECT estado, COUNT(*) FROM solicitudes GROUP BY estado").fetchall()) \
            if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'solicitudes'").fetchone() else {}
        faltas = db.execute("SELECT fecha, rut, motivo, pregunta, n, falso FROM faltas WHERE fecha >= ? ORDER BY n DESC LIMIT 30",
                            (desde,)).fetchall()
        nombres = _nombres(db)

    def quien(rut) -> str:
        return nombres.get(limpio(rut), "")

    filas = [f for f in filas if limpio(f[1]) not in admins]
    valoraciones = [v for v in valoraciones if limpio(v[1]) not in admins]
    consultas = [f for f in filas if f[7] != "descarga"]      # preguntas del chat y consultas rápidas
    descargas = [f for f in filas if f[7] == "descarga"]
    preguntas = [f for f in consultas if f[7] == "chat" and f[3] not in NO_SON_PREGUNTAS]
    demoras = [f[5] for f in preguntas if isinstance(f[5], int)]
    # Las cifras en pantalla: lo que exige el charter (menos de 5 s). Solo las filas que lo traen medido
    cifras = [f[8] for f in preguntas if isinstance(f[8], int)]

    por_dia: dict = {}
    por_usuario: dict = {}
    motores: dict = {}
    for fecha, rut, _pregunta, motor, _titulo, _ms, nombre, tipo, _ms_datos, *_resto in filas:
        u = por_usuario.setdefault(rut, {"rut": rut, "nombre": nombre or quien(rut), "consultas": 0, "descargas": 0, "ultima": fecha})
        if tipo == "descarga":
            u["descargas"] += 1
            continue
        u["consultas"] += 1
        por_dia[fecha[:10]] = por_dia.get(fecha[:10], 0) + 1
        motores[motor or "?"] = motores.get(motor or "?", 0) + 1
    # De qué temas se pregunta y dónde se va el tiempo de una respuesta
    dominios: dict = {}
    etapas: dict = {"entender_ms": [], "base_ms": [], "redactar_ms": []}
    for f in preguntas:
        if f[9]:
            dominios[f[9]] = dominios.get(f[9], 0) + 1
        try:
            tiempos = json.loads(f[10]) if f[10] else {}
        except ValueError:
            tiempos = {}
        for etapa, valores in etapas.items():
            if isinstance(tiempos.get(etapa), int):
                valores.append(tiempos[etapa])
    # Quiénes entraron: un usuario que entra y no pregunta es adopción que el registro de consultas no ve
    accesos = [a for a in accesos if limpio(a[0]) not in admins]
    entraron = {limpio(a[0]) for a in accesos if a[1] == "ok"}
    sin_respuesta = [{"fecha": c[0], "rut": c[1], "nombre": quien(c[1]), "pregunta": c[2], "motivo": c[4] if c[3] != "error" else "Error"}
                     for c in consultas if c[3] == "error" or (c[4] or "") in SIN_RESPUESTA][:40]
    return {
        "dias": dias,
        "con_admins": con_admins,
        "consultas": len(consultas),
        "rapidas": sum(1 for c in consultas if c[7] == "rapida"),
        "usuarios_activos": len(por_usuario),
        "mediana_ms": int(statistics.median(demoras)) if demoras else None,
        "bajo_5s": _porcentaje(demoras, 5000),
        "bajo_20s": _porcentaje(demoras, 20000),
        "cifras_medidas": len(cifras),
        "cifras_mediana_ms": int(statistics.median(cifras)) if cifras else None,
        "cifras_bajo_5s": _porcentaje(cifras, 5000),
        "por_dia": [{"dia": d, "consultas": n} for d, n in sorted(por_dia.items())],
        "por_usuario": sorted(por_usuario.values(), key=lambda u: -u["consultas"])[:50],
        "motores": motores,
        "sin_respuesta": sin_respuesta,
        "descargas": [{"fecha": d[0], "rut": d[1], "nombre": d[6] or quien(d[1]), "que": d[2], "filas": d[4]} for d in descargas][:40],
        "descargas_total": len(descargas),
        "valoraciones": {"sirvio": sum(1 for v in valoraciones if v[2] > 0), "no_sirvio": sum(1 for v in valoraciones if v[2] < 0)},
        "no_sirvieron": [{"fecha": v[0], "rut": v[1], "nombre": quien(v[1]), "pregunta": v[3], "titulo": v[4]}
                         for v in valoraciones if v[2] < 0][:30],
        "solicitudes": {"abiertas": solicitudes.get("abierta", 0), "respondidas": solicitudes.get("respondida", 0),
                        "cerradas": solicitudes.get("cerrada", 0)},
        "faltas": [{"fecha": f[0], "rut": f[1], "nombre": quien(f[1]), "motivo": f[2], "pregunta": f[3], "n": f[4], "falso": bool(f[5])}
                   for f in faltas],
        "dominios": dominios,
        "etapas": {etapa: int(statistics.median(valores)) if valores else None for etapa, valores in etapas.items()},
        # Respuestas que alguien se llevó en Excel o PDF: señal de que sirvieron
        "descargadas": len({d[11] for d in descargas if d[11]}),
        "accesos": {"ok": sum(1 for a in accesos if a[1] == "ok"), "fallidos": sum(1 for a in accesos if a[1] != "ok"),
                    "usuarios": len(entraron), "sin_preguntar": len(entraron - {limpio(r) for r in por_usuario})},
    }


TIPOS = {"chat": "Pregunta", "rapida": "Consulta rápida", "descarga": "Descarga"}
ORIGENES = {"escrita": "Escrita", "sugerida": "Botón o sugerencia", "formulario": "Formulario",
            "edicion": "Editó la pregunta", "regenerar": "Pidió regenerar"}


CANALES = {"": "App", "telegram": "Telegram"}
ACCESOS = {"ok": "Ingresó", "fallido": "Credenciales incorrectas", "frenado": "Frenado por demasiados intentos"}


def registro(dias: int = 14, con_admins: bool = False) -> tuple[list, list]:
    """El registro del período, fila por fila, para llevárselo a Excel: (columnas, filas)."""
    dias = _dias(dias)
    admins = set() if con_admins else ruts_admin()
    with historial._lock:
        db = _db()
        filas = db.execute("SELECT fecha, rut, nombre, tipo, pregunta, titulo, motor, ms_datos, ms, "
                           "chat, origen, detenida, contexto, plan, senales, filtros, texto, modelo, version, canal, filas, base, dominio, tiempos, sobre, ref FROM consultas "
                           "WHERE fecha >= ? ORDER BY n DESC", (_desde(dias),)).fetchall()
        nombres = _nombres(db)
    columnas = ["Fecha", "RUT", "Usuario", "Tipo", "Pregunta o descarga", "Resultado", "Motor", "Cifras (s)", "Respuesta completa (s)",
                # Para revisar cómo se entendió cada pregunta
                "Chat", "Cómo llegó", "Detenida", "Filtros que traía el chat", "Cómo la entendió el modelo",
                "Correcciones al modelo", "Filtros de la respuesta", "Texto de la respuesta", "Modelo", "Versión del motor", "Canal",
                "Filas de la respuesta", "Consultas a la base",
                # Para la reportería: el tema, dónde se fue el tiempo, los tokens y, en una descarga, de qué pregunta era
                "Tema", "Entender (s)", "Base (s)", "Redactar (s)", "Tokens de entrada", "Tokens de salida", "Descarga de la pregunta"]

    def seg(ms):
        return round(ms / 1000, 1) if isinstance(ms, int) else None

    por_ref = {f[25]: f[4] for f in filas if f[25]}

    def extra(f):
        try:
            t = json.loads(f[23]) if f[23] else {}
        except ValueError:
            t = {}
        return [f[22] or "", seg(t.get("entender_ms")), seg(t.get("base_ms")), seg(t.get("redactar_ms")),
                t.get("tokens_entrada"), t.get("tokens_salida"), por_ref.get(f[24], "") if f[24] else ""]

    return columnas, [[f[0], f[1], f[2] or nombres.get(limpio(f[1]), ""), TIPOS.get(f[3], f[3]), f[4], f[5], f[6], seg(f[7]), seg(f[8]),
                       (f[9] or "")[:8], ORIGENES.get(f[10] or "", f[10] or ""), "Sí" if f[11] else "", *f[12:19], CANALES.get(f[19] or "", f[19]),
                       int(f[20]) if str(f[20] or "").isdigit() else None, f[21], *extra(f)]
                      for f in filas if limpio(f[1]) not in admins]


# ---------- todo a Excel ----------

def libro(dias: int = 30, con_admins: bool = False) -> list[dict]:
    """Todos los datos de administración del período, hoja por hoja, para un solo archivo Excel."""
    from app import revision  # aquí y no arriba: revision usa este módulo

    dias = _dias(dias)
    desde = _desde(dias)
    u = uso(dias, con_admins)
    revisados = revision.casos(dias, "pendientes", con_admins)
    cuenta, precision = revisados["cuenta"], revisados["precision"]
    admins = set() if con_admins else ruts_admin()

    def seg(ms):
        return round(ms / 1000, 1) if isinstance(ms, int) else None

    with historial._lock:
        db = _db()
        nombres = _nombres(db)
        valoraciones = db.execute("SELECT fecha, rut, valor, pregunta, titulo, texto FROM valoraciones WHERE fecha >= ? "
                                  "ORDER BY fecha DESC", (desde,)).fetchall()
        faltas = db.execute("SELECT fecha, rut, motivo, pregunta, perdonada, falso FROM faltas WHERE fecha >= ? ORDER BY n DESC",
                            (desde,)).fetchall()
        ingresos = db.execute("SELECT fecha, rut, nombre, resultado FROM accesos WHERE fecha >= ? ORDER BY n DESC", (desde,)).fetchall()
        feedback, mensajes = [], []
        if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'solicitudes'").fetchone():
            feedback = db.execute("SELECT n, creada, actualizada, rut, nombre, tipo, estado, referencia FROM solicitudes "
                                  "WHERE creada >= ? OR estado <> 'cerrada' ORDER BY n DESC", (desde,)).fetchall()
            numeros = {f[0] for f in feedback}
            mensajes = [m for m in db.execute("SELECT solicitud, fecha, lado, nombre, texto FROM solicitud_mensajes ORDER BY id")
                        if m[0] in numeros]
        acciones = db.execute("SELECT fecha, rut, nombre, accion, detalle FROM auditoria WHERE fecha >= ? ORDER BY n DESC",
                              (desde,)).fetchall()

    def quien(rut):
        return nombres.get(limpio(rut), "")

    def fuera(rut):
        return limpio(rut) in admins

    try:
        from app import solicitudes as _solicitudes
        tipos_feedback = _solicitudes.TIPOS
    except Exception:
        tipos_feedback = {}

    def referencia(texto):
        try:
            ref = json.loads(texto) if texto else {}
        except ValueError:
            return ""
        return " · ".join(str(ref[k]) for k in ("pregunta", "titulo") if ref.get(k))

    resumen = [
        ["Período", periodo(dias)],
        ["Incluye a los administradores", "Sí" if con_admins else "No"],
        ["Consultas", u["consultas"]],
        ["  de ellas, con botones de consulta rápida", u["rapidas"]],
        ["Usuarios activos", u["usuarios_activos"]],
        ["Cifras en pantalla, mediana (s)", seg(u["cifras_mediana_ms"])],
        ["Cifras en pantalla bajo 5 s (%)", u["cifras_bajo_5s"]],
        ["  preguntas con ese tiempo medido", u["cifras_medidas"]],
        ["Respuesta completa, mediana (s)", seg(u["mediana_ms"])],
        ["Respuesta completa bajo 5 s (%)", u["bajo_5s"]],
        ["Respuesta completa bajo 20 s (%)", u["bajo_20s"]],
        ["Respuestas valoradas «me sirvió»", u["valoraciones"]["sirvio"]],
        ["Respuestas valoradas «no me sirvió»", u["valoraciones"]["no_sirvio"]],
        ["Preguntas sin respuesta", len(u["sin_respuesta"])],
        ["Descargas", u["descargas_total"]],
        ["  respuestas del chat que se descargaron", u["descargadas"]],
        ["Ingresos a la app", u["accesos"]["ok"]],
        ["  personas que entraron", u["accesos"]["usuarios"]],
        ["  de ellas, entraron y no preguntaron", u["accesos"]["sin_preguntar"]],
        ["Intentos de ingreso fallidos", u["accesos"]["fallidos"]],
        ["Feedback por atender", u["solicitudes"]["abiertas"]],
        ["Feedback respondido", u["solicitudes"]["respondidas"]],
        ["Feedback cerrado", u["solicitudes"]["cerradas"]],
        ["Casos por revisar", cuenta["pendientes"]],
        ["Casos revisados", cuenta["revisadas"]],
        ["  de ellos, mal entendidos", cuenta["mal"]],
        [f"Muestra al azar ({precision['porcentaje']} % de las preguntas)", precision["muestra"]],
        ["  de ella, revisadas", precision["revisadas"]],
        ["  precisión: bien entendidas en la muestra (%)", precision["pct"]],
        *[[f"Respondió el motor «{m}»", n] for m, n in sorted(u["motores"].items())],
        *[[f"Preguntas sobre «{d}»", n] for d, n in sorted(u["dominios"].items())],
        ["Entender la pregunta, mediana (s)", seg(u["etapas"]["entender_ms"])],
        ["Consultar la base, mediana (s)", seg(u["etapas"]["base_ms"])],
        ["Redactar, mediana (s)", seg(u["etapas"]["redactar_ms"])],
    ]
    columnas_registro, filas_registro = registro(dias, con_admins)
    columnas_revision, filas_revision = revision.hoja(dias, con_admins)
    emitido = f"Emitido el {time.strftime('%d-%m-%Y %H:%M')} · {periodo(dias).lower()}"
    hojas = [
        {"nombre": "Resumen", "titulo": "Administración del chat de fruta", "columnas": ["Indicador", "Valor"], "filas": resumen},
        {"nombre": "Consultas", "titulo": "Registro de consultas y descargas", "columnas": columnas_registro, "filas": filas_registro},
        {"nombre": "Por día", "titulo": "Consultas por día", "columnas": ["Día", "Consultas"],
         "filas": [[d["dia"], d["consultas"]] for d in u["por_dia"]]},
        {"nombre": "Por usuario", "titulo": "Uso por usuario", "columnas": ["RUT", "Usuario", "Consultas", "Descargas", "Última"],
         "filas": [[x["rut"], x["nombre"], x["consultas"], x["descargas"], x["ultima"]] for x in u["por_usuario"]]},
        {"nombre": "Usuarios", "titulo": "Usuarios y su última actividad (al momento de emitir)",
         "columnas": ["RUT", "Usuario", "Estado", "Último ingreso", "Última actividad", "Preguntas hoy", "Canal", "Bloqueado", "Rol"],
         "filas": [[x["rut"], x["nombre"], ESTADOS[x["estado"]], x["ingreso"], x["ultima"], x["preguntas_hoy"],
                    CANALES.get(x["canal"], x["canal"]), "Sí" if x["bloqueado"] else "",
                    "Super administrador" if x["superadmin"] else "Administrador" if x["admin"] else ""]
                   for x in usuarios_activos(con_admins)["usuarios"]]},
        {"nombre": "Revisión", "titulo": "Casos revisados", "columnas": columnas_revision, "filas": filas_revision},
        {"nombre": "Valoraciones", "titulo": "Valoración de las respuestas",
         "columnas": ["Fecha", "RUT", "Usuario", "Valoración", "Pregunta", "Respuesta", "Texto"],
         "filas": [[v[0], v[1], quien(v[1]), "Me sirvió" if v[2] > 0 else "No me sirvió", v[3], v[4], v[5]]
                   for v in valoraciones if not fuera(v[1])]},
        {"nombre": "Feedback", "titulo": "Feedback de los usuarios (del período, y todo lo que sigue sin cerrar)",
         "columnas": ["N°", "Creado", "Actualizado", "RUT", "Usuario", "Tipo", "Estado", "Sobre"],
         "filas": [[f[0], f[1], f[2], f[3], f[4] or quien(f[3]), tipos_feedback.get(f[5], f[5]), f[6], referencia(f[7])]
                   for f in feedback]},
        {"nombre": "Feedback mensajes", "titulo": "Mensajes de cada feedback",
         "columnas": ["N° feedback", "Fecha", "Escribió", "Nombre", "Texto"],
         "filas": [[m[0], m[1], "Tuniche" if m[2] == "tuniche" else "Usuario", m[3] or "", m[4]] for m in mensajes]},
        {"nombre": "Preguntas maliciosas", "titulo": "Preguntas no permitidas",
         "columnas": ["Fecha", "RUT", "Usuario", "Motivo", "Pregunta", "Sigue contando", "No era maliciosa"],
         "filas": [[f[0], f[1], quien(f[1]), f[2], f[3], "No" if f[4] else "Sí", "Sí" if f[5] else ""] for f in faltas]},
        {"nombre": "Bloqueos", "titulo": "Usuarios bloqueados",
         "columnas": ["RUT", "Usuario", "Nivel", "Desde", "Hasta", "Vigente", "Motivo", "Última pregunta"],
         "filas": [[b["rut"], b["nombre"], b["nivel"], b["desde"], b["hasta"] or "Hasta desbloqueo", "Sí" if b["vigente"] else "No",
                    b["motivo"], b["ultima_pregunta"]] for b in bloqueos()]},
        {"nombre": "Accesos", "titulo": "Ingresos a la app e intentos fallidos",
         "columnas": ["Fecha", "RUT", "Usuario", "Resultado"],
         "filas": [[a[0], a[1], a[2] or quien(a[1]), ACCESOS.get(a[3], a[3])] for a in ingresos if not fuera(a[1])]},
        {"nombre": "Responsables", "titulo": "Responsables de feedback", "columnas": ["RUT", "Nombre", "Agregado", "Por"],
         "filas": [[r["rut"], r["nombre"], r["agregado"], r["por"]] for r in responsables()]},
        {"nombre": "Administradores", "titulo": "Administradores del panel", "columnas": ["RUT", "Nombre", "Rol", "Agregado", "Por"],
         "filas": [[a["rut"], a["nombre"], "Super administrador" if a["super"] else "Administrador", a["agregado"], a["por"]]
                   for a in administradores()]},
        {"nombre": "Registro de acciones", "titulo": "Acciones de los administradores",
         "columnas": ["Fecha", "RUT", "Administrador", "Acción", "Detalle"], "filas": [list(a) for a in acciones]},
    ]
    for h in hojas:
        h["info"] = [emitido]
    return hojas


# ---------- retención ----------

def purgar(dias: int) -> dict:
    """Borra consultas, valoraciones, faltas e ingresos más antiguos que `dias`, a quienes no han vuelto en ese
    tiempo de la lista de usuarios activos, y las solicitudes cerradas de esa antigüedad. Los chats del usuario no se tocan: son suyos y los borra él. La auditoría tampoco: es el
    registro de control de lo que hicieron los administradores."""
    if dias <= 0:
        return {}
    limite = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - dias * 86400))
    with historial._lock:
        db = _db()
        borradas = {
            "consultas": db.execute("DELETE FROM consultas WHERE fecha < ?", (limite,)).rowcount,
            "valoraciones": db.execute("DELETE FROM valoraciones WHERE fecha < ?", (limite,)).rowcount,
            "faltas": db.execute("DELETE FROM faltas WHERE fecha < ?", (limite,)).rowcount,
            "accesos": db.execute("DELETE FROM accesos WHERE fecha < ?", (limite,)).rowcount,
            "actividad": db.execute("DELETE FROM actividad WHERE ultima < ?", (limite,)).rowcount,
        }
        if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'solicitudes'").fetchone():
            viejas = [r[0] for r in db.execute("SELECT n FROM solicitudes WHERE estado = 'cerrada' AND actualizada < ?", (limite,))]
            for n in viejas:
                db.execute("DELETE FROM solicitud_mensajes WHERE solicitud = ?", (n,))
                db.execute("DELETE FROM solicitudes WHERE n = ?", (n,))
            borradas["solicitudes"] = len(viejas)
        db.commit()
    # La revisión de una consulta se va con ella
    from app import revision
    borradas["revisiones"] = revision.limpiar()
    return borradas
