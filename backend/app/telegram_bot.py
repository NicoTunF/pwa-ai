"""Bot de Telegram: responde con el mismo motor de conversación del chat web.

Dos formas de recibir mensajes (TELEGRAM_MODE):
  polling  el backend consulta a Telegram cada pocos segundos. Funciona en local,
           sin URL pública. Es el modo por defecto.
  webhook  Telegram llama a POST /api/telegram/webhook. Requiere que el backend
           esté publicado con HTTPS (TELEGRAM_WEBHOOK_URL).

Solo responden los chats autorizados en TELEGRAM_ALLOWED_CHAT_IDS. A cualquier otro
le contesta con su ID para que un administrador lo agregue.
"""

import html
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
import uuid

from app import chat as chat_engine
from app import ia
from app import recepcion as rf
from app.export import build_xlsx

log = logging.getLogger("telegram")

API = "https://api.telegram.org"
MAX_TEXT = 4000  # Telegram admite 4096 caracteres por mensaje

# Botones fijos bajo el teclado de Telegram → pregunta que envían
PRESETS = {
    "📦 Última planilla": "Dame la última planilla guardada",
    "🏆 Top productores": "Productores con más kilos esta temporada",
    "🍒 Kilos por especie": "Kilos por especie de la temporada actual",
    "⚖️ Cerezas vs ciruelas": "Comparar cerezas vs ciruelas",
    "❓ Ayuda": "ayuda",
}


# ---------- configuración ----------

def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def token() -> str:
    return _env("TELEGRAM_BOT_TOKEN")


def mode() -> str:
    return _env("TELEGRAM_MODE", "polling").lower()


def allowed_ids() -> set[int]:
    ids = set()
    for part in _env("TELEGRAM_ALLOWED_CHAT_IDS").replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            ids.add(int(part))
    return ids


def webhook_secret() -> str:
    return _env("TELEGRAM_WEBHOOK_SECRET")


# ---------- llamadas a la API de Telegram ----------

def call(method: str, payload: dict | None = None, timeout: int = 40) -> dict:
    req = urllib.request.Request(
        f"{API}/bot{token()}/{method}",
        data=json.dumps(payload or {}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return json.loads(res.read())
    except urllib.error.HTTPError as err:
        body = json.loads(err.read() or b"{}")
        raise RuntimeError(body.get("description") or f"HTTP {err.code}") from None


def send_document(chat_id: int, filename: str, content: bytes, caption: str = "") -> None:
    """sendDocument necesita multipart/form-data (no JSON)."""
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in (("chat_id", str(chat_id)), ("caption", caption), ("parse_mode", "HTML")):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{filename}"\r\n'
        "Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n".encode()
        + content + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(
        f"{API}/bot{token()}/sendDocument",
        data=b"".join(parts),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(req, timeout=60) as res:
        res.read()


# ---------- formato de las respuestas ----------

def _e(value) -> str:
    return html.escape(str(value))


def _cell(value, col: str, measures: set) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, float) and not value.is_integer():
        return f"{value:.1f}".replace(".", ",")
    if isinstance(value, (int, float)) and col in measures:
        return rf.fmt_int(value)
    return str(value)


def compact_table(table: dict, max_width: int = 40) -> str | None:
    """Tabla para la pantalla del celular: si no cabe entera, deja el nombre y las columnas clave."""
    full = table_as_text(table, max_width=max_width)
    if full:
        return full
    cols = table["columns"]
    preferred = [c for c in ("Kilos", "% Kilos") if c in cols]
    # Sin columna Kilos (p. ej. comparaciones): las dos primeras columnas de datos
    keep = [0] + ([cols.index(c) for c in preferred] or [1, 2][: len(cols) - 1])
    reduced = {
        "columns": [cols[j] for j in keep],
        "rows": [[r[j] for j in keep] for r in table["rows"]],
        "measures": table.get("measures"),
    }
    return table_as_text(reduced, max_width=max_width)


def table_as_text(table: dict, max_rows: int = 15, max_width: int = 40) -> str | None:
    """Tabla en texto monoespaciado. None si es demasiado ancha para un celular."""
    cols, rows = table["columns"], table["rows"][:max_rows]
    measures = set(table.get("measures") or [])
    cells = [[_cell(v, cols[j], measures) for j, v in enumerate(r)] for r in rows]
    # La primera columna (nombres) se recorta para que quepa
    for r in cells:
        r[0] = r[0] if len(r[0]) <= 18 else r[0][:17] + "…"
    head = [c if len(c) <= 12 else c[:11] + "…" for c in cols]
    widths = [max(len(head[j]), *(len(r[j]) for r in cells)) for j in range(len(cols))]
    if sum(widths) + 2 * (len(cols) - 1) > max_width:
        return None
    lines = ["  ".join(h.ljust(widths[j]) if j == 0 else h.rjust(widths[j]) for j, h in enumerate(head))]
    for r in cells:
        lines.append("  ".join(v.ljust(widths[j]) if j == 0 else v.rjust(widths[j]) for j, v in enumerate(r)))
    return "\n".join(lines)


def format_reply(res: dict) -> tuple[str, dict | None, dict | None]:
    """Devuelve (texto HTML, botones, tabla para mandar en Excel o None)."""
    a = res.get("answer")
    table = res.get("table")
    if not a:
        return _e(res.get("text", "")), None, None

    out = [f"<b>{_e(a['title'])}</b>"]
    if a.get("filters"):
        out.append(f"<i>{_e(' · '.join(a['filters']))}</i>")
    if a.get("lead"):
        out.append(_e(a["lead"]))
    if a.get("stats"):
        out.append("\n".join(f"• {_e(s['label'])}: <b>{_e(s['value'])}</b>" for s in a["stats"]))
    if a.get("details"):
        out.append("\n".join(f"{_e(d['label'])}: {_e(d['value'])}" for d in a["details"]))
    if a.get("points"):
        out.append("\n".join(f"• {_e(p)}" for p in a["points"]))

    excel = None
    if table and table.get("rows"):
        text = compact_table(table)
        if text:
            out.append(f"<pre>{_e(text)}</pre>")
        # El Excel solo se manda cuando el mensaje no alcanza a mostrar todas las filas
        if not text or len(table["rows"]) > 15:
            excel = table
            out.append(f"<i>Te envío las {len(table['rows'])} filas completas en Excel.</i>")

    message = "\n\n".join(out)
    if len(message) > MAX_TEXT:
        message = message[:MAX_TEXT - 1] + "…"

    # Sugerencias como botones bajo el mensaje (Telegram limita su dato a 64 bytes)
    buttons = [{"text": s["label"], "callback_data": s["question"]}
               for s in a.get("suggestions", []) if len(s["question"].encode()) <= 64]
    keyboard = {"inline_keyboard": [buttons[i:i + 2] for i in range(0, len(buttons), 2)]} if buttons else None
    return message, keyboard, excel


# ---------- manejo de mensajes ----------

# Filtros de la conversación de cada chat de Telegram (se pierden al reiniciar el backend)
_contexts: dict[int, dict] = {}
# Cuándo empezó la conversación en curso de cada chat: identifica el hilo en el registro de consultas
_hilos: dict[int, int] = {}
_lock = threading.Lock()

WELCOME = (
    "<b>Hola, soy el asistente de recepción de fruta de Tuniche.</b>\n\n"
    "Pregúntame por kilos, bins, planillas, facilities, productores, especies o variedades. Por ejemplo:\n"
    "• Kilos de cerezas en diciembre\n"
    "• Facilities entre 01-11-2025 y 30-11-2025\n"
    "• Comparar noviembre vs diciembre\n"
    "• Planilla 156\n\n"
    "Comandos: /nuevo para empezar de cero, /id para ver tu ID."
)


def _reply_keyboard() -> dict:
    labels = list(PRESETS)
    return {"keyboard": [[{"text": t} for t in labels[i:i + 2]] for i in range(0, len(labels), 2)],
            "resize_keyboard": True, "is_persistent": True}


def send_text(chat_id: int, text: str, markup: dict | None = None) -> None:
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    if markup:
        payload["reply_markup"] = markup
    call("sendMessage", payload)


def _registrar(chat_id: int, nombre: str, question: str, context: dict, fresh: bool, res: dict | None,
               inicio: float, error: Exception | None = None) -> None:
    """Deja la pregunta en el registro de consultas, igual que las de la app, con canal "telegram".
    Telegram no entrega un RUT: quien pregunta queda como «TG-<id del chat>». Nunca interrumpe la respuesta."""
    try:
        from app import historial, ia
        from app import main  # aquí y no arriba: main importa este módulo

        with _lock:
            if fresh or chat_id not in _hilos:
                _hilos[chat_id] = time.time_ns() // 1_000_000   # cada conversación (/nuevo, un botón fijo) es un hilo aparte
            hilo = _hilos[chat_id]
        cuerpo = main.ChatRequest(message=question, context=context, chat=f"telegram-{abs(chat_id)}-{hilo}",
                                  origen="sugerida" if fresh else "escrita")
        detalle = {**main._detalle(cuerpo, res), "canal": "telegram"}
        ia.trazar()   # la traza es del hilo que atiende a Telegram: no debe quedar para la pregunta siguiente
        respuesta = res if error is None else {"motor": "error", "answer": {"title": str(error)}}
        historial.registrar({"rut": f"TG-{chat_id}", "name": nombre or f"Telegram {chat_id}"}, question, respuesta or {},
                            int((time.monotonic() - inicio) * 1000), detalle=detalle)
        from app import admin
        admin.anotar_actividad({"rut": f"TG-{chat_id}", "name": nombre or f"Telegram {chat_id}"}, canal="telegram")
    except Exception as err:
        log.warning("No se pudo registrar la pregunta de Telegram: %s", err)


def _nombre(quien: dict | None) -> str:
    """El nombre de quien escribe, como lo entrega Telegram."""
    quien = quien or {}
    nombre = " ".join(x for x in (quien.get("first_name"), quien.get("last_name")) if x) or quien.get("username") or ""
    return str(nombre)[:100]


def handle_text(chat_id: int, text: str, nombre: str = "") -> None:
    text = text.strip()
    if not text:
        return
    command = text.split()[0].split("@")[0].lower()

    if command == "/id":
        return send_text(chat_id, f"Tu ID de chat es <code>{chat_id}</code>.")

    if chat_id not in allowed_ids():
        log.info("Chat no autorizado: %s", chat_id)
        return send_text(
            chat_id,
            f"No tienes acceso a este bot todavía.\nTu ID es <code>{chat_id}</code>: "
            "pásaselo al administrador para que te habilite.",
        )

    if command in ("/start", "/ayuda", "/help"):
        return send_text(chat_id, WELCOME, _reply_keyboard())
    if command in ("/nuevo", "/reset"):
        with _lock:
            _contexts.pop(chat_id, None)
            _hilos.pop(chat_id, None)
        return send_text(chat_id, "Listo, empezamos de cero. ¿Qué quieres saber?")

    question = PRESETS.get(text, text)
    fresh = text in PRESETS  # los botones fijos parten sin filtros, como los tags de la web
    call("sendChatAction", {"chat_id": chat_id, "action": "typing"}, timeout=10)
    with _lock:
        context = {} if fresh else _contexts.get(chat_id, {})
    inicio = time.monotonic()
    ia.trazar()
    try:
        res = chat_engine.answer(question, context)
    except Exception as err:
        log.exception("Error respondiendo a Telegram")
        _registrar(chat_id, nombre, question, context, fresh, None, inicio, err)
        return send_text(chat_id, "No pude consultar la base de datos. Intenta de nuevo en un momento.")
    _registrar(chat_id, nombre, question, context, fresh, res, inicio)
    with _lock:
        _contexts[chat_id] = res.get("context") or {}

    message, keyboard, excel = format_reply(res)
    send_text(chat_id, message, keyboard)
    if excel:
        title = (res.get("answer") or {}).get("title", "Datos")
        content = build_xlsx(title, excel["columns"], excel["rows"], excel.get("measures"),
                             (res.get("answer") or {}).get("filters"))
        send_document(chat_id, "tabla.xlsx", content, f"<b>{_e(title)}</b>")


def handle_update(update: dict) -> None:
    """Procesa un update de Telegram (mensaje de texto o botón pulsado)."""
    try:
        if "callback_query" in update:
            q = update["callback_query"]
            call("answerCallbackQuery", {"callback_query_id": q["id"]}, timeout=10)
            chat_id = q.get("message", {}).get("chat", {}).get("id")
            if chat_id and q.get("data"):
                handle_text(chat_id, q["data"], _nombre(q.get("from")))
            return
        msg = update.get("message") or update.get("edited_message")
        if msg and msg.get("text"):
            handle_text(msg["chat"]["id"], msg["text"], _nombre(msg.get("from")))
    except Exception:
        log.exception("Error procesando update de Telegram")


# ---------- arranque ----------

_poller: threading.Thread | None = None
_status = {"running": False, "last_error": None, "bot": None}


def _poll_loop() -> None:
    offset = None
    _status["running"] = True
    while True:
        try:
            res = call("getUpdates", {"timeout": 30, "offset": offset, "allowed_updates": ["message", "callback_query"]})
            _status["last_error"] = None
            for update in res.get("result", []):
                offset = update["update_id"] + 1
                handle_update(update)
        except Exception as err:
            _status["last_error"] = str(err)
            log.warning("Telegram polling: %s", err)
            time.sleep(5)


def start() -> None:
    """Se llama al iniciar el backend. No hace nada si no hay token."""
    global _poller
    if not token():
        log.info("Telegram desactivado: falta TELEGRAM_BOT_TOKEN")
        return
    try:
        _status["bot"] = call("getMe", timeout=15)["result"]
        commands = [{"command": "start", "description": "Bienvenida y botones"},
                    {"command": "nuevo", "description": "Empezar de cero"},
                    {"command": "id", "description": "Ver mi ID de chat"}]
        call("setMyCommands", {"commands": commands}, timeout=15)
        if mode() == "webhook":
            url = _env("TELEGRAM_WEBHOOK_URL")
            call("setWebhook", {"url": url, "secret_token": webhook_secret(),
                                "allowed_updates": ["message", "callback_query"]}, timeout=15)
            log.info("Telegram en modo webhook: %s", url)
        else:
            call("deleteWebhook", timeout=15)
            _poller = threading.Thread(target=_poll_loop, name="telegram-polling", daemon=True)
            _poller.start()
            log.info("Telegram en modo polling como @%s", _status["bot"].get("username"))
    except Exception as err:
        _status["last_error"] = str(err)
        log.error("No se pudo iniciar Telegram: %s", err)


def status() -> dict:
    bot = _status["bot"] or {}
    return {
        "configured": bool(token()),
        "mode": mode(),
        "bot": f"@{bot['username']}" if bot.get("username") else None,
        "polling": _status["running"],
        "allowed_chats": len(allowed_ids()),
        "last_error": _status["last_error"],
    }
