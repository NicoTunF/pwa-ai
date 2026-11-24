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

Cada revisión deja además una fila en `dataset`: el ejemplo listo para evaluar o entrenar al modelo (lo que
recibió, lo que respondió y lo que debió responder). Esa tabla no lleva RUT ni nombre de nadie y la retención
no la borra: es lo que queda del trabajo de revisar cuando el registro de consultas ya se purgó.
"""

import hashlib
import json
import os
import re
import time

from app import admin, historial, ia

VEREDICTOS = ("bien", "mal")

# La muestra al azar: revisar solo las preguntas dudosas dice dónde falla el chat, pero no cuánto acierta, y casi
# no deja ejemplos de preguntas bien entendidas. Por eso una parte de TODAS las preguntas (dudosas o no) se
# elige al azar para revisarla; el porcentaje de «bien entendidas» dentro de esa muestra es la precisión real.


def porcentaje_muestra() -> int:
    """Qué parte de las preguntas entra a la muestra (MUESTRA_REVISION, 10 % por defecto; 0 la apaga)."""
    try:
        return min(max(int(os.getenv("MUESTRA_REVISION", "10")), 0), 100)
    except ValueError:
        return 10


def en_muestra(consulta: int) -> bool:
    """Si esta consulta cae en la muestra. Lo decide su número, no quien revisa ni cómo salió la respuesta:
    así la muestra no se puede sesgar y es la misma cada vez que se abre el panel."""
    return int(hashlib.sha1(f"muestra:{consulta}".encode()).hexdigest()[:8], 16) % 100 < porcentaje_muestra()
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
        # correcto: cómo debió entenderse, con la misma forma del plan del modelo (JSON). La nota es para personas;
        # esto es lo que se puede comparar, sumar al set de evaluación o usar como ejemplo de entrenamiento
        if "correcto" not in {fila[1] for fila in db.execute("PRAGMA table_info(revisiones)")}:
            db.execute("ALTER TABLE revisiones ADD COLUMN correcto TEXT")
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS dataset (
                consulta      INTEGER PRIMARY KEY,
                dia           TEXT NOT NULL,
                revisada      TEXT NOT NULL,
                pregunta      TEXT NOT NULL,
                contexto      TEXT,
                entrada       TEXT,
                instrucciones TEXT,
                salida        TEXT,
                plan          TEXT,
                veredicto     TEXT NOT NULL,
                correcto      TEXT,
                nota          TEXT,
                motor         TEXT,
                modelo        TEXT,
                version       TEXT,
                titulo        TEXT,
                texto         TEXT
            )
            """
        )
        # Con qué datos se redactó y qué escribió el modelo: lo que hace falta para evaluar o entrenar la redacción
        columnas = {fila[1] for fila in db.execute("PRAGMA table_info(dataset)")}
        for columna in ("datos", "redaccion", "base"):
            if columna not in columnas:
                db.execute(f"ALTER TABLE dataset ADD COLUMN {columna} TEXT")
        # muestra: 1 si la consulta fue elegida al azar. Con esos casos se mide la precisión aunque el registro
        # ya se haya purgado; los demás se revisaron por dudosos y no sirven para eso
        if "muestra" not in columnas:
            db.execute("ALTER TABLE dataset ADD COLUMN muestra INTEGER NOT NULL DEFAULT 0")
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
           "contexto, plan, senales, filtros, texto, modelo, version, canal, base, datos, redaccion, filas, dominio, tiempos")


# ---------- cómo debió entenderse, con la forma del plan ----------

_RUT = re.compile(r"\b\d{1,2}\.?\d{3}\.?\d{3}-?[\dkK]\b")


def _sin_rut(texto: str | None) -> str | None:
    """El texto sin los RUT que alguien haya escrito dentro: el dataset no identifica a nadie."""
    return _RUT.sub("[RUT]", texto) if texto else texto


def _valor(tipo: str, v):
    if tipo == "boolean":
        return bool(v)
    if tipo == "integer":
        return int(v or 0)
    if tipo == "array":
        return [str(x).strip()[:120] for x in (v if isinstance(v, list) else [v]) if str(x).strip()][:20]
    return str(v if v is not None else "").strip()[:200]


def plan_correcto(plan) -> dict | None:
    """El plan corregido por quien revisa, validado contra el esquema que usa el modelo: solo campos conocidos,
    con su tipo, y sin los vacíos. None si no viene nada. Lanza ValueError si no es válido."""
    if not plan:
        return None
    if not isinstance(plan, dict):
        raise ValueError("El plan correcto debe ser un objeto con los campos del plan.")
    campos = ia.ESQUEMA["properties"]
    lado = ia.ESQUEMA_LADOS["properties"]["comparar_a"]["properties"]
    limpio: dict = {}
    for clave, v in plan.items():
        if clave in ("comparar_a", "comparar_b"):
            if not isinstance(v, dict) or set(v) - set(lado):
                raise ValueError(f"«{clave}» debe ser un lado de la comparación (fechas y filtros).")
            v = {k: _valor("string", x) for k, x in v.items() if _valor("string", x)}
        elif clave not in campos:
            raise ValueError(f"El plan no tiene un campo «{clave}».")
        else:
            try:
                v = _valor(campos[clave]["type"], v)
            except (TypeError, ValueError):
                raise ValueError(f"El valor de «{clave}» no es del tipo que corresponde.")
        if v or isinstance(v, bool):
            limpio[clave] = v
    if limpio.get("intencion") not in ia.INTENCIONES:
        raise ValueError("Falta la intención, o no es una de las que conoce el chat.")
    limpio.setdefault("agrupar_por", "ninguno")
    if limpio["agrupar_por"] not in ia.GRUPOS:
        raise ValueError("El desglose no es uno de los que conoce el chat.")
    if limpio.get("sentido", "") not in ("", "asc", "desc"):
        raise ValueError("El sentido del orden debe ser «asc» o «desc».")
    return limpio


def campos_del_plan() -> dict:
    """Lo que la app necesita para armar el formulario del plan correcto."""
    return {"intenciones": ia.INTENCIONES, "grupos": ia.GRUPOS, "filtros": ["desde", "hasta", *ia.CAMPOS_FILTRO]}


def _motivos(f: dict, despues: dict | None, no_sirvieron: tuple) -> list[str]:
    """Por qué conviene mirar esta pregunta. `despues` es la pregunta siguiente del mismo chat.
    `no_sirvieron` trae las valoradas con «no me sirvió»: por su `ref` y, las antiguas que no lo traen, por texto."""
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
    por_ref, por_texto = no_sirvieron
    if (f["ref"] and (f["rut"], f["ref"]) in por_ref) or (f["rut"], f["pregunta"]) in por_texto:
        motivos.append("La valoró con «no me sirvió»")
    senales = _leer(f["senales"]) or {}
    if senales.get("ia_fallo"):
        motivos.append("El modelo falló y respondieron las reglas")
    if senales.get("filtros_descartados"):
        motivos.append("El modelo agregó un filtro que no se pidió")
    if senales.get("redaccion_descartada"):
        motivos.append("Se descartó la redacción del modelo")
    if "sin_datos_en_temporada" in (senales.get("periodo") or []):
        motivos.append("La temporada actual no tenía datos y sí los había en el registro")
    return motivos


def casos(dias: int = 14, filtro: str = "pendientes", con_admins: bool = False) -> dict:
    """Las preguntas del período para revisar, de la más reciente a la más antigua.

    filtro: "pendientes" (dudosas sin revisar), "muestra" (las elegidas al azar que faltan por revisar), "todas",
    "mal" (marcadas como mal entendidas) o "revisadas"."""
    dias = admin._dias(dias)
    admins = set() if con_admins else admin._lista_env("ADMIN_RUTS")
    with historial._lock:
        db = _db()
        columnas = [c.strip() for c in _CAMPOS.split(",")]
        filas = [dict(zip(columnas, r)) for r in db.execute(
            f"SELECT {_CAMPOS} FROM consultas WHERE fecha >= ? AND tipo = 'chat' AND COALESCE(motor, '') <> 'bloqueo' "
            "ORDER BY n", (admin._desde(dias),))]
        malas = db.execute("SELECT rut, pregunta, ref FROM valoraciones WHERE valor < 0 AND fecha >= ?",
                           (admin._desde(dias),)).fetchall()
        # Con `ref` la valoración apunta a una sola consulta; sin él (las antiguas) solo queda cruzar por el texto
        no_sirvieron = ({(r[0], r[2]) for r in malas if r[2]}, {(r[0], r[1]) for r in malas if not r[2]})
        revisiones = {r[0]: {"veredicto": r[1], "nota": r[2] or "", "fecha": r[3], "por": r[4] or "", "correcto": _leer(r[5])}
                      for r in db.execute("SELECT consulta, veredicto, nota, fecha, nombre, correcto FROM revisiones")}
        # Lo que el usuario hizo después con la respuesta: descargarla (le sirvió) o dejar feedback sobre ella
        descargadas = {(r[0], r[1]) for r in db.execute(
            "SELECT rut, sobre FROM consultas WHERE tipo = 'descarga' AND sobre IS NOT NULL AND fecha >= ?", (admin._desde(dias),))}
        con_feedback = set()
        if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'solicitudes'").fetchone():
            for rut, referencia in db.execute(
                    "SELECT rut, referencia FROM solicitudes WHERE referencia IS NOT NULL AND creada >= ?", (admin._desde(dias),)):
                apunta = (_leer(referencia) or {}).get("ref")
                if apunta:
                    con_feedback.add((rut, apunta))
        nombres = admin._nombres(db)
    filas = [f for f in filas if admin.limpio(f["rut"]) not in admins]

    # El hilo de cada chat, en orden: sirve para ver la conversación y qué vino después de cada pregunta
    hilos: dict = {}
    for f in filas:
        if f["chat"]:
            hilos.setdefault(f["chat"], []).append(f)

    lista = []
    cuenta = {"pendientes": 0, "muestra": 0, "mal": 0, "revisadas": 0, "todas": len(filas)}
    precision = {"muestra": 0, "revisadas": 0, "bien": 0}
    for f in filas:
        hilo = hilos.get(f["chat"] or "", [])
        i = hilo.index(f) if f in hilo else -1
        motivos = _motivos(f, hilo[i + 1] if 0 <= i < len(hilo) - 1 else None, no_sirvieron)
        if f["ref"] and (f["rut"], f["ref"]) in con_feedback:
            motivos.append("Dejó feedback sobre esta respuesta")
        revision = revisiones.get(f["n"])
        pendiente = bool(motivos) and not revision
        sorteada = en_muestra(f["n"])
        precision["muestra"] += sorteada
        precision["revisadas"] += bool(sorteada and revision)
        precision["bien"] += bool(sorteada and revision and revision["veredicto"] == "bien")
        cuenta["muestra"] += bool(sorteada and not revision)
        cuenta["pendientes"] += pendiente
        cuenta["revisadas"] += bool(revision)
        cuenta["mal"] += bool(revision and revision["veredicto"] == "mal")
        if not {"pendientes": pendiente, "muestra": sorteada and not revision, "todas": True,
                "mal": bool(revision and revision["veredicto"] == "mal"), "revisadas": bool(revision)}.get(filtro, pendiente):
            continue
        lista.append({
            "n": f["n"], "fecha": f["fecha"], "rut": f["rut"], "nombre": f["nombre"] or nombres.get(admin.limpio(f["rut"]), ""),
            "pregunta": f["pregunta"], "origen": admin.ORIGENES.get(f["origen"] or "", ""),
            "motor": f["motor"] or "", "titulo": f["titulo"] or "", "ms": f["ms"], "ms_datos": f["ms_datos"],
            "detenida": bool(f["detenida"]),
            "contexto": _leer(f["contexto"]), "plan": _leer(f["plan"]), "senales": _leer(f["senales"]),
            "filtros": _leer(f["filtros"]) or [], "texto": f["texto"] or "",
            "modelo": f["modelo"] or "", "version": f["version"] or "", "canal": f["canal"] or "",
            "dominio": f["dominio"] or "", "tiempos": _leer(f["tiempos"]) or {},
            "descargada": bool(f["ref"] and (f["rut"], f["ref"]) in descargadas),
            "base": _leer(f["base"]) or [], "datos": _leer(f["datos"]), "redaccion": f["redaccion"] or "",
            "filas": int(f["filas"]) if str(f["filas"] or "").isdigit() else None,
            "motivos": motivos, "muestra": sorteada, "revision": revision,
            # El resto de la conversación, para entender una pregunta de seguimiento
            "hilo": [{"n": x["n"], "hora": x["fecha"][11:16], "pregunta": x["pregunta"], "titulo": x["titulo"] or "",
                      "actual": x["n"] == f["n"]} for x in hilo[max(0, i - 6):i + 4]] if len(hilo) > 1 else [],
        })
    lista.reverse()
    # La precisión solo vale si se revisa la muestra completa: por eso va con cuántas se revisaron de cuántas
    precision["pct"] = round(100 * precision["bien"] / precision["revisadas"], 1) if precision["revisadas"] else None
    precision["porcentaje"] = porcentaje_muestra()
    return {"dias": dias, "filtro": filtro if filtro in cuenta else "pendientes", "cuenta": cuenta, "precision": precision,
            "casos": lista[:MAX_CASOS], "hay_mas": len(lista) > MAX_CASOS, "campos": campos_del_plan()}


def _al_dataset(db, consulta: int, veredicto: str, nota: str, correcto: str | None, fecha: str) -> None:
    """Deja el ejemplo de esta consulta en el dataset, sin RUT ni nombre de quien preguntó ni de quien revisó."""
    f = db.execute("SELECT fecha, pregunta, contexto, entrada, instrucciones, salida, plan, motor, modelo, version, "
                   "titulo, texto, datos, redaccion, base FROM consultas WHERE n = ?", (consulta,)).fetchone()
    db.execute(
        "INSERT OR REPLACE INTO dataset (consulta, dia, revisada, pregunta, contexto, entrada, instrucciones, salida, plan, "
        "veredicto, correcto, nota, motor, modelo, version, titulo, texto, datos, redaccion, base, muestra) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (consulta, f[0][:10], fecha[:10], _sin_rut(f[1]), _sin_rut(f[2]), _sin_rut(f[3]), f[4], f[5], f[6],
         veredicto, correcto, _sin_rut(nota), f[7], f[8], f[9], f[10], _sin_rut(f[11]), f[12], _sin_rut(f[13]), f[14],
         int(en_muestra(consulta))))


def revisar(quien: dict, consulta: int, veredicto: str, nota: str = "", correcto: dict | None = None) -> None:
    """Deja (o quita, con veredicto vacío) la revisión de una consulta. `correcto` es cómo debió entenderse, con
    la forma del plan del modelo (solo en las mal entendidas). Lanza ValueError o LookupError."""
    veredicto = (veredicto or "").strip().lower()
    if veredicto and veredicto not in VEREDICTOS:
        raise ValueError("El veredicto debe ser «bien» o «mal».")
    plan = plan_correcto(correcto) if veredicto == "mal" else None
    plan = json.dumps(plan, ensure_ascii=False, separators=(",", ":")) if plan else None
    nota = str(nota or "").strip()[:MAX_NOTA]
    with historial._lock:
        db = _db()
        if not db.execute("SELECT 1 FROM consultas WHERE n = ?", (consulta,)).fetchone():
            raise LookupError("No existe esa consulta.")
        if not veredicto:
            db.execute("DELETE FROM revisiones WHERE consulta = ?", (consulta,))
            db.execute("DELETE FROM dataset WHERE consulta = ?", (consulta,))
        else:
            fecha = time.strftime("%Y-%m-%d %H:%M:%S")
            db.execute(
                "INSERT INTO revisiones (consulta, veredicto, nota, fecha, rut, nombre, correcto) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (consulta) DO UPDATE SET veredicto = excluded.veredicto, nota = excluded.nota, "
                "fecha = excluded.fecha, rut = excluded.rut, nombre = excluded.nombre, correcto = excluded.correcto",
                (consulta, veredicto, nota, fecha, admin.limpio(quien.get("rut")), str(quien.get("name", ""))[:120], plan))
            _al_dataset(db, consulta, veredicto, nota, plan, fecha)
        db.commit()


def hoja(dias: int, con_admins: bool = False) -> tuple[list, list]:
    """Las consultas revisadas del período, para el Excel de administración: (columnas, filas)."""
    datos = casos(dias, "revisadas", con_admins)["casos"]
    columnas = ["Fecha", "Usuario", "Pregunta", "Respuesta", "Cómo la entendió el modelo", "Veredicto", "Cómo debió entenderse",
                "Revisó", "Fecha de revisión", "Plan correcto"]
    return columnas, [[c["fecha"], c["nombre"] or c["rut"], c["pregunta"], c["titulo"],
                       json.dumps(c["plan"], ensure_ascii=False) if c["plan"] else "",
                       "Bien entendida" if c["revision"]["veredicto"] == "bien" else "Mal entendida",
                       c["revision"]["nota"], c["revision"]["por"], c["revision"]["fecha"],
                       json.dumps(c["revision"]["correcto"], ensure_ascii=False) if c["revision"].get("correcto") else ""]
                      for c in datos]


# ---------- dataset: lo que queda para evaluar y entrenar ----------

_DATASET = ("consulta, dia, revisada, pregunta, contexto, entrada, instrucciones, salida, plan, veredicto, correcto, "
            "nota, motor, modelo, version, titulo, texto, datos, redaccion, base, muestra")
_DATASET_JSON = ("contexto", "salida", "plan", "correcto", "datos", "base")


def dataset() -> dict:
    """Todos los ejemplos revisados, sin límite de fecha, y las instrucciones a las que apuntan.

    `esperado` es la respuesta correcta del modelo para esa entrada: su propio plan si se marcó «bien entendida»,
    el plan corregido si se marcó «mal»; None si quedó mal entendida solo con nota."""
    columnas = [c.strip() for c in _DATASET.split(",")]
    with historial._lock:
        db = _db()
        casos = [dict(zip(columnas, r)) for r in db.execute(f"SELECT {_DATASET} FROM dataset ORDER BY consulta")]
        usadas = {c["instrucciones"] for c in casos if c["instrucciones"]}
        instrucciones = [{"huella": r[0], "fecha": r[1], "texto": r[2]}
                         for r in db.execute("SELECT huella, fecha, texto FROM instrucciones ORDER BY fecha") if r[0] in usadas]
    for c in casos:
        for clave in _DATASET_JSON:
            c[clave] = _leer(c[clave])
        c["muestra"] = bool(c["muestra"])
        c["esperado"] = (c["salida"] or c["plan"]) if c["veredicto"] == "bien" else c["correcto"]
    return {"casos": casos, "instrucciones": instrucciones}


def dataset_jsonl() -> tuple[str, int]:
    """El dataset en JSONL (una línea por registro) y cuántos casos trae: primero las instrucciones, después los casos."""
    datos = dataset()
    lineas = [json.dumps({"tipo": "instrucciones", **i}, ensure_ascii=False) for i in datos["instrucciones"]]
    lineas += [json.dumps({"tipo": "caso", **c}, ensure_ascii=False) for c in datos["casos"]]
    return "\n".join(lineas) + ("\n" if lineas else ""), len(datos["casos"])


def limpiar() -> int:
    """Borra las revisiones de consultas que ya no existen (las quitó la retención). El dataset no se toca:
    es justamente lo que debe sobrevivir a la retención, y no identifica a nadie."""
    with historial._lock:
        db = _db()
        n = db.execute("DELETE FROM revisiones WHERE consulta NOT IN (SELECT n FROM consultas)").rowcount
        db.commit()
    return n
