import hashlib
import json
import logging
import os
import queue
import threading
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

from app import admin, auth
from app import chat as chat_engine
from app import dominios
from app import historial
from app import ia
from app import inicio
from app import recepcion as rf
from app import revision
from app import solicitudes
from app import telegram_bot
from app.db import get_connection, is_db_configured
from app.export import build_xlsx, build_xlsx_large, build_xlsx_libro
from app.pdf import build_pdf

logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s - %(message)s")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Conecta el bot de Telegram si hay token en backend/.env
    telegram_bot.start()
    threading.Thread(target=_precargar, daemon=True).start()
    yield


def _precargar():
    """Deja leídos los catálogos (nombres de plantas, variedades, calibres…) antes de la primera pregunta
    y los renueva antes de que venzan: leer los de packing toma varios segundos."""
    while True:
        try:
            if is_db_configured():
                rf.catalogs()
                rf.rango()
                for dom in dominios.DOMINIOS.values():
                    dom._cache["at"] = 0.0  # se releen aunque no hayan vencido: así nunca vencen con un usuario esperando
                    dom.catalogs()
                inicio.cifras()  # la portada no espera a la base en la primera visita
        except Exception as err:
            logging.getLogger("precarga").warning("No se pudieron precargar los catálogos: %s", err)
        try:
            # Retención: RETENCION_DIAS > 0 borra el registro más antiguo que eso (0 = no se borra nada)
            dias = int(os.getenv("RETENCION_DIAS", "0") or 0)
            borradas = admin.purgar(dias)
            if any(borradas.values()):
                logging.getLogger("retencion").info("Retención de %s días: se borraron %s", dias, borradas)
        except Exception as err:
            logging.getLogger("retencion").warning("No se pudo aplicar la retención: %s", err)
        time.sleep(45 * 60)


app = FastAPI(title="PWA AI Backend", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _error_base(err: Exception) -> HTTPException:
    """El error de la base queda en el registro del servidor; al usuario no se le muestra el detalle interno."""
    logging.getLogger("base").error("Error consultando la base: %s", err)
    return HTTPException(status_code=503, detail="No pude consultar los datos en este momento. Intenta de nuevo en unos minutos.")


class ChatRequest(BaseModel):
    message: str
    # Filtros de la respuesta anterior del mismo chat (fechas, facilitie, especie...)
    context: dict | None = None
    # Para el registro: a qué chat pertenece la pregunta, su identificador y cómo llegó
    # ("escrita", "sugerida", "formulario", "edicion" o "regenerar")
    chat: str = ""
    ref: str = ""
    origen: str = ""


ORIGENES = ("escrita", "sugerida", "formulario", "edicion", "regenerar")


def _huella() -> str:
    """Huella del motor del chat: cambia cuando cambian sus reglas, instrucciones o dominios. Sirve para
    comparar en el registro las respuestas de antes y después de un cambio."""
    h = hashlib.sha1()
    for modulo in (chat_engine, ia, dominios, rf):
        try:
            with open(modulo.__file__, "rb") as f:
                h.update(f.read())
        except OSError:
            pass
    return h.hexdigest()[:8]


VERSION = _huella()


# De la traza, lo que tiene su propia columna en el registro
_NO_SON_SENALES = ("planes", "entradas", "crudos", "sistema", "consultas", "datos_redaccion", "redacciones",
                   "tiempos", "tokens")


def _tiempos(traza: dict) -> dict:
    """Dónde se fue el tiempo de la pregunta (entender, consultar la base y redactar) y cuántos tokens usó."""
    t: dict = {}
    for etapa in traza.get("tiempos", []):
        for clave, ms in etapa.items():
            t[f"{clave}_ms"] = t.get(f"{clave}_ms", 0) + ms
    if traza.get("consultas"):
        t["base_ms"] = sum(c.get("ms", 0) for c in traza["consultas"])
    for uso in traza.get("tokens", []):
        t["tokens_entrada"] = t.get("tokens_entrada", 0) + uso.get("entrada", 0)
        t["tokens_salida"] = t.get("tokens_salida", 0) + uso.get("salida", 0)
    return t


def _detalle(body: ChatRequest, respuesta: dict | None) -> dict:
    """Lo que se anota de una pregunta para poder revisarla después (ver historial.DETALLE)."""
    traza = ia.traza()
    planes = [{k: v for k, v in p.items() if not k.startswith("_") and v not in ("", None, [], {})}
              for p in traza.get("planes", [])]
    answer = (respuesta or {}).get("answer") or {}
    entradas, crudos = traza.get("entradas", []), traza.get("crudos", [])
    datos = traza.get("datos_redaccion", [])
    tabla = (respuesta or {}).get("table") or {}
    return {
        "chat": body.chat if historial.ID_RE.fullmatch(body.chat or "") else "",
        "ref": body.ref if historial.ID_RE.fullmatch(body.ref or "") else "",
        "origen": body.origen if body.origen in ORIGENES else "",
        # Solo los filtros: la tabla y los turnos anteriores que viajan en el contexto no hacen falta aquí
        "contexto": {k: v for k, v in (body.context or {}).items() if not k.startswith("_") and v},
        "plan": planes[0] if len(planes) == 1 else planes,
        "senales": {k: v for k, v in traza.items() if k not in _NO_SON_SENALES},
        "filtros": answer.get("filters"),
        "texto": answer.get("lead") or (respuesta or {}).get("text"),
        "modelo": ia.modelo() if (respuesta or {}).get("motor") == "ia" else "",
        "version": VERSION,
        # Lo que vio y dijo el modelo, tal cual (un mensaje con varias preguntas trae una entrada por cada una)
        "entrada": "\n\n---\n\n".join(entradas),
        "salida": crudos[0] if len(crudos) == 1 else crudos,
        "instrucciones": historial.guardar_instrucciones((traza.get("sistema") or [""])[-1]),
        # Con qué datos se respondió: lo consultado a la base, lo que recibió el modelo para redactar y lo que escribió
        "base": traza.get("consultas"),
        "datos": datos[0] if len(datos) == 1 else datos,
        "redaccion": "\n\n---\n\n".join(traza.get("redacciones", [])),
        "filas": tabla.get("total", len(tabla.get("rows") or [])) if tabla else None,
        # Para la reportería: el tema de la respuesta (sin dominio propio y con cifras, es recepción) y los tiempos
        "dominio": ((respuesta or {}).get("context") or {}).get("_dominio") or ("recepcion" if tabla or answer.get("stats") else ""),
        "tiempos": _tiempos(traza),
    }


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/health/detalle")
def health_detalle():
    """Estado de cada pieza, para el monitoreo: la base del ERP, el modelo de IA y el historial.
    Responde 200 si todo está bien y 503 si algo falla. No entrega datos ni configuración."""
    partes = {}
    try:
        with get_connection() as conn:
            conn.cursor().execute("SELECT 1").fetchone()
        partes["base"] = "ok"
    except Exception:
        partes["base"] = "error"
    partes["ia"] = "apagada" if not ia.activo() else ("ok" if ia._disponible() else "error")
    try:
        historial._db().execute("SELECT 1").fetchone()
        partes["historial"] = "ok"
    except Exception:
        partes["historial"] = "error"
    bien = "error" not in partes.values()
    return JSONResponse(status_code=200 if bien else 503, content={"status": "ok" if bien else "error", **partes})


# ---------- Sesión ----------

class LoginRequest(BaseModel):
    rut: str = ""
    password: str = ""


@app.post("/api/auth/login")
def auth_login(body: LoginRequest, request: Request, response: Response):
    """Valida rut y contraseña contra sistuniche y deja la cookie de sesión."""
    try:
        usuario = auth.login(request, body.rut, body.password)
    except HTTPException as err:
        # 401: credenciales malas; 429: demasiados intentos. Lo demás son fallas del servicio, no del usuario
        if err.status_code in (401, 429):
            admin.anotar_acceso(body.rut, "", "fallido" if err.status_code == 401 else "frenado")
        raise
    admin.anotar_acceso(usuario["rut"], usuario.get("name", ""), "ok")
    admin.anotar_actividad(usuario, ingreso=True)
    auth.poner_cookie(response, request, usuario)
    return _roles(usuario)


def _roles(usuario: dict) -> dict:
    # "responsable": atiende las solicitudes; "admin": ve el panel de administración; "superadmin": además asigna y
    # quita administradores, y nadie más le puede cambiar nada
    return {**usuario, "responsable": solicitudes.es_responsable(usuario), "admin": admin.es_admin(usuario),
            "superadmin": admin.es_super_admin(usuario)}


@app.get("/api/auth/me")
def auth_me(usuario: dict = Depends(auth.exigir_sesion)):
    return _roles(usuario)


@app.post("/api/auth/latido", dependencies=[Depends(auth.exigir_sesion)])
def auth_latido():
    """El navegador avisa cada minuto que la app sigue abierta y a la vista. La sesión ya dejó anotada la
    actividad (auth.exigir_sesion): con esto el panel sabe quién está en línea aunque no esté preguntando."""
    return {"ok": True}


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response):
    admin.anotar_salida(auth.sesion(request))
    auth.quitar_cookie(response)
    return {"ok": True}


@app.get("/api/db-health", dependencies=[Depends(auth.exigir_sesion)])
def db_health():
    if not is_db_configured():
        return JSONResponse(
            status_code=503,
            content={"status": "error", "error": "Faltan datos de conexión en backend/.env"},
        )
    try:
        with get_connection() as conn:
            row = conn.cursor().execute("SELECT DB_NAME() AS db, @@VERSION AS version").fetchone()
        return {"status": "ok", "db": row.db, "version": row.version}
    except Exception as err:
        return JSONResponse(status_code=503, content={"status": "error", "error": str(err)})


# Lo que se sugiere a quien todavía no tiene historia propia: una pregunta por tema
SUGERENCIAS_BASE = ("Productores con más kilos esta temporada", "Kilos procesados por variedad", "Cajas embaladas por calibre",
                    "Existencia en planta por variedad", "Saldo de envases por productor")


@app.get("/api/sugerencias")
def sugerencias(usuario: dict = Depends(auth.exigir_sesion)):
    """Hasta cinco preguntas sugeridas para este usuario: primero las que él más repite; si no alcanzan,
    se completa con una por tema. Cada usuario ve solo las suyas."""
    try:
        propias = historial.sugerencias(usuario)
    except Exception as err:
        logging.getLogger("sugerencias").warning("No se pudieron leer las sugerencias: %s", err)
        propias = []
    claves = {historial._clave(p) for p in propias}
    base = [b for b in SUGERENCIAS_BASE if historial._clave(b) not in claves]
    lista = [{"question": p, "propia": True} for p in propias] + [{"question": b, "propia": False} for b in base]
    return {"sugerencias": lista[:historial.MAX_SUGERENCIAS]}


@app.get("/api/inicio", dependencies=[Depends(auth.exigir_sesion)])
def inicio_cifras():
    """Las cifras de la portada (recibido hoy, temporada, existencia y avance), con la pregunta que abre
    cada una. Si la base no responde, la portada se muestra sin ellas."""
    try:
        return inicio.cifras()
    except Exception as err:
        logging.getLogger("inicio").warning("No se pudieron entregar las cifras de la portada: %s", err)
        return {"cifras": [], "actualizado": ""}


@app.get("/api/recepcion-fruta")
def recepcion_fruta(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    usuario: dict = Depends(auth.exigir_sesion),
):
    """Filas de [cloudf].[dbo].[View_Recepcion_fruta], de la más reciente a la más antigua."""
    inicio = time.monotonic()
    try:
        data = rf.listado(limit, offset)
    except Exception as err:
        raise _error_base(err)
    if offset == 0:  # «Cargar más» no es una consulta nueva
        historial.registrar(usuario, "Recepción de fruta (consulta rápida)",
                            {"motor": "directo", "answer": {"title": "Recepción de fruta"}},
                            int((time.monotonic() - inicio) * 1000), tipo="rapida")
    total = rf.fmt_int(data["total"])
    return {
        "text": f"Recepción de fruta: {total} registros, del más reciente al más antiguo.",
        "answer": {
            "title": "Recepción de fruta",
            "lead": "Estas son las recepciones más recientes, ordenadas de la más nueva a la más antigua.",
            "stats": [{"label": "Registros", "value": total}],
            "points": ["Cada fila es un bin.", "Usa «Cargar más» al final de la tabla para ver registros anteriores."],
        },
        "table": {**data, "page": {"endpoint": "/api/recepcion-fruta"}},
    }


@app.get("/api/recepcion-fruta/rango", dependencies=[Depends(auth.exigir_sesion)])
def recepcion_fruta_rango():
    """Primera y última fecha de recepción (YYYY-MM-DD)."""
    try:
        return rf.rango()
    except Exception as err:
        raise _error_base(err)


@app.get("/api/recepcion-fruta/catalogos", dependencies=[Depends(auth.exigir_sesion)])
def recepcion_fruta_catalogos():
    """Valores para autocompletar el formulario de comparación."""
    try:
        cats = rf.catalogs()
        return {
            "Especie": sorted(cats["Especie"]),
            "Facilitie": sorted(cats["Facilitie"]),
            "Productor": sorted(cats["Productor"]),
            "Variedad": sorted(cats["Variedad"]),
            "Meses": rf.meses(),
        }
    except Exception as err:
        raise _error_base(err)


def _xlsx_response(content: bytes, filename: str) -> Response:
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


class ExportRequest(BaseModel):
    title: str = "Datos"
    info: list[str] = []
    columns: list[str]
    rows: list[list]
    measures: list[str] = []
    # La tabla completa que el chat guarda de su última respuesta (con la vista que el usuario dejó):
    # si viene, se exporta entera y no solo las filas que se ven en pantalla
    tabla: dict | None = None
    # El identificador de la pregunta cuya respuesta se descarga: descargarla es señal de que sirvió
    ref: str = ""


def _tabla_a_exportar(body: ExportRequest) -> tuple[list, list, list]:
    """Columnas, filas y medidas a exportar: las de la tabla completa si vino y es válida; si no, las mostradas."""
    t = body.tabla
    try:
        if t and isinstance(t.get("columns"), list) and isinstance(t.get("rows"), list) and len(t["rows"]) <= 5000:
            completa = chat_engine._aplicar_vista({**t, "total": t.get("total", len(t["rows"]))}, todas=True)
            if completa["columns"] == body.columns and len(completa["rows"]) >= len(body.rows):
                return completa["columns"], completa["rows"], completa["measures"]
    except Exception:
        logging.getLogger("export").warning("La tabla completa no se pudo usar: se exportan las filas mostradas")
    return body.columns, body.rows, body.measures


def _anotar_descarga(usuario: dict, formato: str, titulo: str, filas: int, inicio: float, ref: str = "") -> None:
    """Deja constancia de quién se llevó qué: las descargas sacan datos de la app. `ref` la une con su pregunta."""
    historial.registrar(usuario, f"Descarga {formato}: {titulo}",
                        {"motor": "descarga", "answer": {"title": f"{filas:,} {'fila' if filas == 1 else 'filas'}".replace(",", ".")}},
                        int((time.monotonic() - inicio) * 1000), tipo="descarga",
                        detalle={"sobre": ref if historial.ID_RE.fullmatch(ref or "") else ""})


@app.post("/api/export/xlsx")
def export_xlsx(body: ExportRequest, usuario: dict = Depends(auth.exigir_sesion)):
    """Convierte una tabla del chat en un archivo Excel."""
    inicio = time.monotonic()
    columns, rows, measures = _tabla_a_exportar(body)
    content = build_xlsx(body.title, columns, rows, measures, body.info)
    _anotar_descarga(usuario, "Excel", body.title, len(rows), inicio, body.ref)
    return _xlsx_response(content, "export.xlsx")


class PdfRequest(ExportRequest):
    # Lo que acompaña a la tabla en la respuesta del chat
    lead: str = ""
    stats: list[dict] = []
    details: list[dict] = []
    points: list[str] = []


@app.post("/api/export/pdf")
def export_pdf(body: PdfRequest, usuario: dict = Depends(auth.exigir_sesion)):
    """Convierte una respuesta del chat (texto, cifras y tabla) en un informe PDF."""
    inicio = time.monotonic()
    columns, rows, measures = _tabla_a_exportar(body)
    content = build_pdf(body.title, columns, rows, measures, body.info,
                        lead=body.lead, stats=body.stats, details=body.details, points=body.points)
    _anotar_descarga(usuario, "PDF", body.title, len(rows), inicio, body.ref)
    return Response(content=content, media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="informe.pdf"'})


@app.get("/api/recepcion-fruta/export")
def recepcion_fruta_export(usuario: dict = Depends(auth.exigir_sesion)):
    """La vista completa en Excel (todas las filas, no solo las cargadas en el chat)."""
    inicio = time.monotonic()
    try:
        data = rf.listado(limit=1_000_000, offset=0)
    except Exception as err:
        raise _error_base(err)
    content = build_xlsx_large("Recepción de fruta", data["columns"], data["rows"])
    _anotar_descarga(usuario, "Excel", "Recepción de fruta (vista completa)", len(data["rows"]), inicio)
    return _xlsx_response(content, "recepcion-fruta.xlsx")


def _guardia(usuario: dict, body: ChatRequest) -> dict | None:
    """Lo que se responde sin consultar nada: si el usuario está bloqueado o si la pregunta es maliciosa
    (regla del charter). None si la pregunta puede seguir su curso."""
    vigente = admin.bloqueo(usuario)
    if vigente:
        texto = vigente["mensaje"]
    else:
        motivo = admin.maliciosa(body.message)
        if not motivo:
            return None
        texto = admin.anotar_falta(usuario, body.message, motivo)
    respuesta = {"text": texto, "context": body.context or {}, "motor": "bloqueo"}
    historial.registrar(usuario, body.message, {"motor": "bloqueo", "answer": {"title": "Pregunta no permitida"}}, 0,
                        detalle={"chat": body.chat if historial.ID_RE.fullmatch(body.chat or "") else "", "version": VERSION})
    return respuesta


@app.post("/api/chat")
def chat(body: ChatRequest, usuario: dict = Depends(auth.exigir_sesion)):
    if not body.message.strip():
        raise HTTPException(status_code=400, detail="message es requerido")
    frenada = _guardia(usuario, body)
    if frenada:
        return frenada
    inicio = time.monotonic()
    ia.trazar()
    try:
        respuesta = chat_engine.answer(body.message, body.context, body.origen if body.origen in ORIGENES else "")
    except Exception as err:
        historial.registrar(usuario, body.message, {"motor": "error", "answer": {"title": str(err)}},
                            int((time.monotonic() - inicio) * 1000), detalle=_detalle(body, None))
        raise _error_base(err)
    historial.registrar(usuario, body.message, respuesta, int((time.monotonic() - inicio) * 1000),
                        detalle=_detalle(body, respuesta))
    return respuesta


class Detenida(BaseModel):
    ref: str = ""


@app.post("/api/chat/detenida")
def chat_detenida(body: Detenida, usuario: dict = Depends(auth.exigir_sesion)):
    """El usuario detuvo una pregunta en curso. Solo se anota: es una señal de que la respuesta no iba bien
    o demoraba demasiado."""
    historial.marcar_detenida(usuario, body.ref)
    return {"ok": True}


@app.post("/api/chat/stream")
def chat_stream(body: ChatRequest, usuario: dict = Depends(auth.exigir_sesion)):
    """La misma respuesta de /api/chat, pero entregada por partes (eventos SSE):

    estado  en qué va: "entendiendo", "consultando" o "redactando"
    datos   título, cifras y tabla, apenas se consultó la base
    texto   un trozo de la redacción, a medida que el modelo la escribe
    fin     la respuesta definitiva (reemplaza lo anterior: la redacción pudo descartarse al verificarla)
    error   no se pudo responder
    """
    if not body.message.strip():
        raise HTTPException(status_code=400, detail="message es requerido")
    frenada = _guardia(usuario, body)
    if frenada:
        linea = "data: " + json.dumps({"tipo": "fin", "respuesta": frenada}, ensure_ascii=False) + "\n\n"
        return StreamingResponse(iter([linea]), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
    eventos: queue.Queue = queue.Queue()

    def trabajar():
        inicio = time.monotonic()
        cifras: list[int] = []  # cuándo salieron las cifras hacia la pantalla (antes de la redacción)

        def emitir(evento):
            if evento.get("tipo") == "datos" and not cifras:
                cifras.append(int((time.monotonic() - inicio) * 1000))
            eventos.put(evento)

        ia.escuchar(emitir)
        ia.trazar()
        try:
            respuesta = chat_engine.answer(body.message, body.context, body.origen if body.origen in ORIGENES else "")
            historial.registrar(usuario, body.message, respuesta, int((time.monotonic() - inicio) * 1000),
                                ms_datos=cifras[0] if cifras else None, detalle=_detalle(body, respuesta))
            eventos.put({"tipo": "fin", "respuesta": respuesta})
        except Exception as err:
            logging.getLogger("chat").exception("Falló la respuesta en vivo")
            historial.registrar(usuario, body.message, {"motor": "error", "answer": {"title": str(err)}},
                                int((time.monotonic() - inicio) * 1000), detalle=_detalle(body, None))
            eventos.put({"tipo": "error", "detalle": "Error consultando la BD"})
        finally:
            ia.escuchar(None)
            eventos.put(None)

    threading.Thread(target=trabajar, daemon=True).start()

    def enviar():
        while (evento := eventos.get()) is not None:
            yield "data: " + json.dumps(evento, ensure_ascii=False, default=str) + "\n\n"

    # text/event-stream hace que el proxy (Caddy) entregue cada evento sin esperar a juntar más
    return StreamingResponse(enviar(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------- Historial de conversaciones (por usuario) ----------

@app.get("/api/chats")
def chats_listar(usuario: dict = Depends(auth.exigir_sesion)):
    """Los chats guardados del usuario que inició sesión, del más reciente al más antiguo."""
    return {"chats": historial.listar(usuario)}


@app.put("/api/chats/{chat_id}")
def chats_guardar(chat_id: str, chat: dict, usuario: dict = Depends(auth.exigir_sesion)):
    try:
        historial.guardar(usuario, chat_id, chat)
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err))
    return {"ok": True}


@app.delete("/api/chats/{chat_id}")
def chats_borrar(chat_id: str, usuario: dict = Depends(auth.exigir_sesion)):
    historial.borrar(usuario, chat_id)
    return {"ok": True}


# ---------- Administración ----------

def _exigir_admin(usuario: dict = Depends(auth.exigir_sesion)) -> dict:
    if not admin.es_admin(usuario):
        raise HTTPException(status_code=403, detail="Solo los administradores pueden entrar aquí.")
    return usuario


class Responsable(BaseModel):
    rut: str
    nombre: str = ""


@app.get("/api/admin/uso")
def admin_uso(dias: int = Query(14, ge=1, le=admin.MAX_DIAS), admins: bool = Query(False), _admin: dict = Depends(_exigir_admin)):
    """Cuánto se usa el chat, cuánto demora, qué no se respondió y qué no sirvió.
    Sin `admins`, deja fuera lo que preguntaron los administradores (sus pruebas)."""
    return admin.uso(dias, con_admins=admins)


@app.get("/api/admin/usuarios")
def admin_usuarios(admins: bool = Query(False), _admin: dict = Depends(_exigir_admin)):
    """Quién está usando la app ahora, quién la usó hoy y cuándo se vio por última vez a cada usuario."""
    return admin.usuarios_activos(con_admins=admins, sesion_s=auth.duracion())


@app.get("/api/admin/uso/export")
def admin_uso_export(dias: int = Query(14, ge=1, le=admin.MAX_DIAS), admins: bool = Query(False),
                     usuario: dict = Depends(_exigir_admin)):
    """El registro de consultas y descargas del período, en Excel."""
    columnas, filas = admin.registro(dias, con_admins=admins)
    admin.auditar(usuario, "Descargó el registro de uso", f"{admin.periodo(dias).lower()}, {len(filas)} filas")
    content = build_xlsx(f"Registro de uso, {admin.periodo(dias).lower()}", columnas, filas, [],
                         [f"Exportado el {time.strftime('%d-%m-%Y %H:%M')}"])
    return _xlsx_response(content, "registro-uso.xlsx")


@app.get("/api/admin/export")
def admin_export(dias: int = Query(30, ge=1, le=admin.MAX_DIAS), admins: bool = Query(False), usuario: dict = Depends(_exigir_admin)):
    """Todos los datos de administración del período en un solo Excel, una hoja por tema."""
    hojas = admin.libro(dias, con_admins=admins)
    admin.auditar(usuario, "Descargó todos los datos de administración", f"{admin.periodo(dias).lower()}, {len(hojas)} hojas")
    return _xlsx_response(build_xlsx_libro(hojas), "administracion-chat-fruta.xlsx")


class Revision(BaseModel):
    veredicto: str = ""
    nota: str = ""
    # Cómo debió entenderse, con la forma del plan del modelo (solo en las mal entendidas)
    correcto: dict | None = None


@app.get("/api/admin/casos")
def admin_casos(dias: int = Query(14, ge=1, le=admin.MAX_DIAS), filtro: str = Query("pendientes"), admins: bool = Query(False),
                _admin: dict = Depends(_exigir_admin)):
    """Las preguntas para revisar: cómo las entendió el modelo, qué se respondió y por qué son dudosas."""
    return revision.casos(dias, filtro, con_admins=admins)


@app.post("/api/admin/casos/{n}/revision")
def admin_revisar(n: int, body: Revision, usuario: dict = Depends(_exigir_admin)):
    """Deja el veredicto de una pregunta («bien» o «mal» entendida) y la nota; vacío la quita."""
    try:
        revision.revisar(usuario, n, body.veredicto, body.nota, body.correcto)
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err))
    except LookupError as err:
        raise HTTPException(status_code=404, detail=str(err))
    veredicto = body.veredicto.strip().lower()
    admin.auditar(usuario, "Revisó un caso" if veredicto else "Quitó la revisión de un caso",
                  f"consulta {n}" + ({"bien": ": bien entendida", "mal": ": mal entendida"}.get(veredicto, "")))
    return {"ok": True}


class Falso(BaseModel):
    falso: bool = True


@app.post("/api/admin/faltas/{n}/falso")
def admin_falta_falsa(n: int, body: Falso, usuario: dict = Depends(_exigir_admin)):
    """Marca (o desmarca) una pregunta detectada como maliciosa que en realidad no lo era."""
    try:
        admin.marcar_falso(usuario, n, body.falso)
    except LookupError as err:
        raise HTTPException(status_code=404, detail=str(err))
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err))
    return {"ok": True}


@app.get("/api/admin/dataset")
def admin_dataset(usuario: dict = Depends(_exigir_admin)):
    """Los casos revisados, listos para evaluar o entrenar al modelo (JSONL): lo que recibió, lo que respondió
    y lo que debió responder. Sin RUT ni nombres, y sin límite de fecha: la retención no los borra."""
    contenido, casos = revision.dataset_jsonl()
    admin.auditar(usuario, "Descargó el dataset de entrenamiento", f"{casos} casos")
    return Response(content=contenido.encode(), media_type="application/x-ndjson",
                    headers={"Content-Disposition": 'attachment; filename="dataset-chat-fruta.jsonl"'})


@app.get("/api/admin/auditoria")
def admin_auditoria(_admin: dict = Depends(_exigir_admin)):
    """Lo que hicieron los administradores desde el panel."""
    return {"acciones": admin.auditoria()}


@app.get("/api/admin/responsables")
def admin_responsables(_admin: dict = Depends(_exigir_admin)):
    """Quiénes responden las solicitudes de los usuarios (además de los administradores)."""
    return {"responsables": admin.responsables()}


@app.post("/api/admin/responsables")
def admin_responsable_guardar(body: Responsable, usuario: dict = Depends(_exigir_admin)):
    try:
        admin.guardar_responsable(usuario, body.rut, body.nombre)
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err))
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err))
    return {"ok": True}


@app.delete("/api/admin/responsables/{rut}")
def admin_responsable_quitar(rut: str, usuario: dict = Depends(_exigir_admin)):
    try:
        admin.quitar_responsable(usuario, rut)
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err))
    return {"ok": True}


@app.get("/api/admin/bloqueos")
def admin_bloqueos(_admin: dict = Depends(_exigir_admin)):
    return {"bloqueos": admin.bloqueos(), "maximo": admin.maxima()}


@app.post("/api/admin/bloqueos/{rut}/desbloquear")
def admin_desbloquear(rut: str, usuario: dict = Depends(_exigir_admin)):
    try:
        admin.desbloquear(usuario, rut)
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err))
    return {"ok": True}


class Administrador(BaseModel):
    rut: str
    nombre: str = ""


@app.get("/api/admin/administradores")
def admin_administradores(usuario: dict = Depends(_exigir_admin)):
    """Quiénes son administradores. `puedo_cambiar`: si quien mira es el super administrador, el único que
    asigna y quita."""
    return {"administradores": admin.administradores(), "puedo_cambiar": admin.es_super_admin(usuario),
            "hay_super": bool(admin.super_admin_rut())}


@app.post("/api/admin/administradores")
def admin_admin_asignar(body: Administrador, usuario: dict = Depends(_exigir_admin)):
    """Le da permisos de administrador a un usuario (solo el super administrador)."""
    try:
        admin.asignar_admin(usuario, body.rut, body.nombre)
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err))
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err))
    return {"ok": True}


@app.delete("/api/admin/administradores/{rut}")
def admin_admin_quitar(rut: str, usuario: dict = Depends(_exigir_admin)):
    """Le quita los permisos de administrador a un usuario (solo el super administrador; a él no se le quitan)."""
    try:
        admin.quitar_admin(usuario, rut)
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err))
    except LookupError as err:
        raise HTTPException(status_code=404, detail=str(err))
    return {"ok": True}


# ---------- Valoración de las respuestas ----------

class Valoracion(BaseModel):
    mensaje: str
    valor: int
    pregunta: str = ""
    titulo: str = ""
    texto: str = ""
    # El identificador de la pregunta que se valora (el mismo `ref` que viajó con ella)
    ref: str = ""


@app.post("/api/valoraciones")
def valorar(body: Valoracion, usuario: dict = Depends(auth.exigir_sesion)):
    """«Me sirvió» (1), «no me sirvió» (-1) o quitar la valoración (0) de una respuesta del chat."""
    try:
        historial.valorar(usuario, body.mensaje, body.valor, body.pregunta, body.titulo, body.texto, body.ref)
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err))
    return {"ok": True}


# ---------- Solicitudes a Tuniche y sus respuestas (flujo bidireccional) ----------

class SolicitudNueva(BaseModel):
    tipo: str = "otro"
    texto: str = ""
    # La respuesta del chat a la que se refiere: pregunta, título, filtros y resumen
    referencia: dict | None = None


class SolicitudMensaje(BaseModel):
    texto: str = ""
    cerrar: bool = False


def _exigir_responsable(usuario: dict = Depends(auth.exigir_sesion)) -> dict:
    if not solicitudes.es_responsable(usuario):
        raise HTTPException(status_code=403, detail="Solo los responsables de feedback pueden ver la bandeja.")
    return usuario


@app.get("/api/solicitudes")
def solicitudes_mias(usuario: dict = Depends(auth.exigir_sesion)):
    """Las solicitudes del usuario, con sus mensajes. Abrirlas las da por vistas."""
    datos = solicitudes.del_usuario(usuario)
    solicitudes.marcar_vistas(usuario)
    return {"solicitudes": datos, "tipos": solicitudes.TIPOS, **solicitudes.resumen(usuario)}


@app.get("/api/solicitudes/resumen")
def solicitudes_resumen(usuario: dict = Depends(auth.exigir_sesion)):
    """Contadores para el aviso de la app: respuestas sin leer y solicitudes por atender."""
    return solicitudes.resumen(usuario)


@app.post("/api/solicitudes")
def solicitudes_crear(body: SolicitudNueva, usuario: dict = Depends(auth.exigir_sesion)):
    try:
        n = solicitudes.crear(usuario, body.tipo, body.texto, body.referencia)
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err))
    return {"ok": True, "n": n}


@app.get("/api/solicitudes/bandeja")
def solicitudes_bandeja(usuario: dict = Depends(_exigir_responsable)):
    """Todas las solicitudes, para quien las atiende."""
    datos = solicitudes.bandeja()
    solicitudes.marcar_vistas(usuario, bandeja=True)
    return {"solicitudes": datos, **solicitudes.resumen(usuario)}


@app.post("/api/solicitudes/{n}/mensajes")
def solicitudes_escribir(n: int, body: SolicitudMensaje, usuario: dict = Depends(auth.exigir_sesion)):
    """Sigue la conversación: el dueño de la solicitud o un responsable."""
    try:
        solicitudes.escribir(usuario, n, body.texto, body.cerrar)
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err))
    except LookupError as err:
        raise HTTPException(status_code=404, detail=str(err))
    return {"ok": True}


@app.post("/api/solicitudes/{n}/cerrar")
def solicitudes_cerrar(n: int, usuario: dict = Depends(auth.exigir_sesion)):
    try:
        solicitudes.cerrar(usuario, n)
    except LookupError as err:
        raise HTTPException(status_code=404, detail=str(err))
    return {"ok": True}


# ---------- Telegram ----------

@app.get("/api/telegram/status", dependencies=[Depends(auth.exigir_sesion)])
def telegram_status():
    """Estado de la conexión con Telegram (sin exponer el token)."""
    return telegram_bot.status()


@app.post("/api/telegram/webhook")
def telegram_webhook(update: dict, x_telegram_bot_api_secret_token: str | None = Header(default=None)):
    """Telegram llama aquí en modo webhook. Rechaza llamadas sin el secreto acordado."""
    if telegram_bot.mode() != "webhook":
        raise HTTPException(status_code=404, detail="Telegram no está en modo webhook")
    if not telegram_bot.webhook_secret() or x_telegram_bot_api_secret_token != telegram_bot.webhook_secret():
        raise HTTPException(status_code=401, detail="Secreto inválido")
    telegram_bot.handle_update(update)
    return {"ok": True}


class TelegramMessage(BaseModel):
    chat_id: int
    text: str


@app.post("/api/telegram/send", dependencies=[Depends(auth.exigir_sesion)])
def telegram_send(body: TelegramMessage):
    """Envía un mensaje desde el backend a un chat autorizado (por ejemplo, avisos)."""
    if not telegram_bot.token():
        raise HTTPException(status_code=503, detail="Falta TELEGRAM_BOT_TOKEN en backend/.env")
    if body.chat_id not in telegram_bot.allowed_ids():
        raise HTTPException(status_code=403, detail="Ese chat no está en TELEGRAM_ALLOWED_CHAT_IDS")
    try:
        telegram_bot.send_text(body.chat_id, telegram_bot.html.escape(body.text))
    except Exception as err:
        raise HTTPException(status_code=502, detail=f"Telegram rechazó el mensaje: {err}")
    return {"ok": True}
