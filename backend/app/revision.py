"""Revisión de casos: mirar cómo entendió el chat cada pregunta y anotar si estuvo bien.

Es el paso que convierte el registro de uso en mejoras: un administrador recorre las preguntas dudosas,
ve qué entendió el modelo (intención, filtros, desglose), qué se respondió y el hilo del chat, y deja su
veredicto ("bien" o "mal entendida") con una nota de cómo debió entenderse. Las marcadas como mal
entendidas son la lista de trabajo para ajustar instrucciones, reglas y sinónimos, y para sumar casos
al set de evaluación.

Una pregunta es dudosa cuando hay una señal de que la respuesta no sirvió, aunque el usuario no lo diga:
la detuvo, después la reformuló o pidió regenerar, la valoró con "no me sirvió", el chat no supo
responderla, hubo un error, o al modelo hubo que corregirle algo.

Todo queda en el SQLite del historial, tabla `revisiones` (una fila por consulta revisada).
"""

import json
import time

from app import admin, historial

VEREDICTOS = ("bien", "mal")
MAX_NOTA = 1500
MAX_CASOS = 150

_listo = False


def _db():
    global _listo
    db = admin._db()
    if not _listo:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS revisiones (
                consulta  INTEGER PRIMARY KEY,
                veredicto TEXT NOT NULL,
                nota      TEXT,
                fecha     TEXT NOT NULL,
                rut       TEXT NOT NULL,
                nombre    TEXT
            )
            """
        )
        _listo = True
    return db


def _leer(texto):
    """Lo guardado como JSON, ya leído; None si no hay nada o quedó cortado."""
    if not texto:
        return None
    try:
        return json.loads(texto)
    except ValueError:
        return None


_CAMPOS = ("n, fecha, rut, nombre, pregunta, motor, titulo, ms, ms_datos, chat, ref, origen, detenida, "
           "contexto, plan, senales, filtros, texto, modelo, version")


def _motivos(f: dict, despues: dict | None, no_sirvieron: set) -> list[str]:
    """Por qué conviene mirar esta pregunta. `despues` es la pregunta siguiente del mismo chat."""
    motivos = []
    if f["motor"] == "error":
        motivos.append("Hubo un error")
    elif (f["titulo"] or "") in admin.SIN_RESPUESTA:
        motivos.append("El chat no supo responder")
    if f["detenida"]:
        motivos.append("El usuario la detuvo")
    if despues and despues["origen"] == "edicion":
        motivos.append("Después reformuló la pregunta")
    if despues and despues["origen"] == "regenerar":
        motivos.append("Después pidió regenerar")
    if (f["rut"], f["pregunta"]) in no_sirvieron:
        motivos.append("La valoró con «no me sirvió»")
    senales = _leer(f["senales"]) or {}
    if senales.get("filtros_descartados"):
        motivos.append("El modelo agregó un filtro que no se pidió")
    if senales.get("redaccion_descartada"):
        motivos.append("Se descartó la redacción del modelo")
    return motivos


def casos(dias: int = 14, filtro: str = "pendientes", con_admins: bool = False) -> dict:
    """Las preguntas del período para revisar, de la más reciente a la más antigua.

    filtro: "pendientes" (dudosas sin revisar), "todas", "mal" (marcadas como mal entendidas) o "revisadas"."""
    dias = min(max(int(dias), 1), 90)
    admins = set() if con_admins else admin._lista_env("ADMIN_RUTS")
    with historial._lock:
        db = _db()
        columnas = [c.strip() for c in _CAMPOS.split(",")]
        filas = [dict(zip(columnas, r)) for r in db.execute(
            f"SELECT {_CAMPOS} FROM consultas WHERE fecha >= ? AND tipo = 'chat' AND COALESCE(motor, '') <> 'bloqueo' "
            "ORDER BY n", (admin._desde(dias),))]
        no_sirvieron = {(r[0], r[1]) for r in db.execute(
            "SELECT rut, pregunta FROM valoraciones WHERE valor < 0 AND fecha >= ?", (admin._desde(dias),))}
        revisiones = {r[0]: {"veredicto": r[1], "nota": r[2] or "", "fecha": r[3], "por": r[4] or ""}
                      for r in db.execute("SELECT consulta, veredicto, nota, fecha, nombre FROM revisiones")}
        nombres = admin._nombres(db)
    filas = [f for f in filas if admin.limpio(f["rut"]) not in admins]

    # El hilo de cada chat, en orden: sirve para ver la conversación y qué vino después de cada pregunta
    hilos: dict = {}
    for f in filas:
        if f["chat"]:
            hilos.setdefault(f["chat"], []).append(f)

    lista = []
    cuenta = {"pendientes": 0, "mal": 0, "revisadas": 0, "todas": len(filas)}
    for f in filas:
        hilo = hilos.get(f["chat"] or "", [])
        i = hilo.index(f) if f in hilo else -1
        motivos = _motivos(f, hilo[i + 1] if 0 <= i < len(hilo) - 1 else None, no_sirvieron)
        revision = revisiones.get(f["n"])
        pendiente = bool(motivos) and not revision
        cuenta["pendientes"] += pendiente
        cuenta["revisadas"] += bool(revision)
        cuenta["mal"] += bool(revision and revision["veredicto"] == "mal")
        if not {"pendientes": pendiente, "todas": True, "mal": bool(revision and revision["veredicto"] == "mal"),
                "revisadas": bool(revision)}.get(filtro, pendiente):
            continue
        lista.append({
            "n": f["n"], "fecha": f["fecha"], "rut": f["rut"], "nombre": f["nombre"] or nombres.get(admin.limpio(f["rut"]), ""),
            "pregunta": f["pregunta"], "origen": admin.ORIGENES.get(f["origen"] or "", ""),
            "motor": f["motor"] or "", "titulo": f["titulo"] or "", "ms": f["ms"], "ms_datos": f["ms_datos"],
            "detenida": bool(f["detenida"]),
            "contexto": _leer(f["contexto"]), "plan": _leer(f["plan"]), "senales": _leer(f["senales"]),
            "filtros": _leer(f["filtros"]) or [], "texto": f["texto"] or "",
            "modelo": f["modelo"] or "", "version": f["version"] or "",
            "motivos": motivos, "revision": revision,
            # El resto de la conversación, para entender una pregunta de seguimiento
            "hilo": [{"n": x["n"], "hora": x["fecha"][11:16], "pregunta": x["pregunta"], "titulo": x["titulo"] or "",
                      "actual": x["n"] == f["n"]} for x in hilo[max(0, i - 6):i + 4]] if len(hilo) > 1 else [],
        })
    lista.reverse()
    return {"dias": dias, "filtro": filtro if filtro in cuenta else "pendientes", "cuenta": cuenta,
            "casos": lista[:MAX_CASOS], "hay_mas": len(lista) > MAX_CASOS}


def revisar(quien: dict, consulta: int, veredicto: str, nota: str = "") -> None:
    """Deja (o quita, con veredicto vacío) la revisión de una consulta. Lanza ValueError o LookupError."""
    veredicto = (veredicto or "").strip().lower()
    if veredicto and veredicto not in VEREDICTOS:
        raise ValueError("El veredicto debe ser «bien» o «mal».")
    with historial._lock:
        db = _db()
        if not db.execute("SELECT 1 FROM consultas WHERE n = ?", (consulta,)).fetchone():
            raise LookupError("No existe esa consulta.")
        if not veredicto:
            db.execute("DELETE FROM revisiones WHERE consulta = ?", (consulta,))
        else:
            db.execute(
                "INSERT INTO revisiones (consulta, veredicto, nota, fecha, rut, nombre) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (consulta) DO UPDATE SET veredicto = excluded.veredicto, nota = excluded.nota, "
                "fecha = excluded.fecha, rut = excluded.rut, nombre = excluded.nombre",
                (consulta, veredicto, str(nota or "").strip()[:MAX_NOTA], time.strftime("%Y-%m-%d %H:%M:%S"),
                 admin.limpio(quien.get("rut")), str(quien.get("name", ""))[:120]))
        db.commit()


def hoja(dias: int, con_admins: bool = False) -> tuple[list, list]:
    """Las consultas revisadas del período, para el Excel de administración: (columnas, filas)."""
    datos = casos(dias, "revisadas", con_admins)["casos"]
    columnas = ["Fecha", "Usuario", "Pregunta", "Respuesta", "Cómo la entendió el modelo", "Veredicto", "Cómo debió entenderse",
                "Revisó", "Fecha de revisión"]
    return columnas, [[c["fecha"], c["nombre"] or c["rut"], c["pregunta"], c["titulo"],
                       json.dumps(c["plan"], ensure_ascii=False) if c["plan"] else "",
                       "Bien entendida" if c["revision"]["veredicto"] == "bien" else "Mal entendida",
                       c["revision"]["nota"], c["revision"]["por"], c["revision"]["fecha"]] for c in datos]


def limpiar() -> int:
    """Borra las revisiones de consultas que ya no existen (las quitó la retención)."""
    with historial._lock:
        db = _db()
        n = db.execute("DELETE FROM revisiones WHERE consulta NOT IN (SELECT n FROM consultas)").rowcount
        db.commit()
    return n
