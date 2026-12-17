"""Login y sesión.

El usuario se valida contra la API de sistuniche (LOGIN_MODO=sistuniche). Si entra,
el backend entrega una cookie firmada con SESION_SECRETO; las rutas de datos exigen
esa cookie. La contraseña nunca se guarda: solo se reenvía a la API de login.
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request

from fastapi import HTTPException, Request, Response

log = logging.getLogger("auth")

COOKIE = "pwa_ai_sesion"
MAX_FALLOS = 5          # intentos fallidos permitidos...
VENTANA_FALLOS = 300    # ...en este lapso (segundos), por IP y RUT

_fallos: dict[str, list[float]] = {}
_lock = threading.Lock()


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def modo() -> str:
    return _env("LOGIN_MODO", "sistuniche").lower()


def _secreto() -> bytes:
    return _env("SESION_SECRETO").encode()


def duracion() -> int:
    """Segundos que dura la sesión (SESION_HORAS, 12 por defecto)."""
    try:
        horas = float(_env("SESION_HORAS", "12"))
    except ValueError:
        horas = 12
    return int(max(horas, 0.25) * 3600)


def configurado() -> bool:
    return modo() == "sistuniche" and all(
        (_env("API_LOGIN_URL"), _env("API_LOGIN_CLIENTES"), len(_secreto()) >= 32)
    )


# ---------- cookie firmada ----------

def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _firma(cuerpo: str) -> str:
    return _b64(hmac.new(_secreto(), cuerpo.encode(), hashlib.sha256).digest())


def crear_token(usuario: dict) -> str:
    cuerpo = _b64(json.dumps({**usuario, "exp": int(time.time()) + duracion()}).encode())
    return f"{cuerpo}.{_firma(cuerpo)}"


def leer_token(token: str | None) -> dict | None:
    if not token or not _secreto() or "." not in token:
        return None
    cuerpo, firma = token.rsplit(".", 1)
    if not hmac.compare_digest(firma, _firma(cuerpo)):
        return None
    try:
        datos = json.loads(_unb64(cuerpo))
    except Exception:
        return None
    if not isinstance(datos, dict) or datos.get("exp", 0) < time.time():
        return None
    return datos


def _es_https(request: Request) -> bool:
    return request.headers.get("x-forwarded-proto", request.url.scheme) == "https"


def poner_cookie(response: Response, request: Request, usuario: dict) -> None:
    response.set_cookie(
        COOKIE,
        crear_token(usuario),
        max_age=duracion(),
        httponly=True,
        samesite="lax",
        secure=_es_https(request),
        path="/",
    )


def quitar_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/")


def sesion(request: Request) -> dict | None:
    datos = leer_token(request.cookies.get(COOKIE))
    return {"rut": datos.get("rut", ""), "name": datos.get("name", "")} if datos else None


def exigir_sesion(request: Request) -> dict:
    """Dependencia de FastAPI: corta con 401 si no hay una sesión vigente."""
    usuario = sesion(request)
    if not usuario:
        raise HTTPException(status_code=401, detail="Sesión no iniciada o vencida")
    from app import admin  # aquí y no arriba: este módulo no depende del resto de la app
    admin.anotar_actividad(usuario)
    return usuario


# ---------- freno a intentos repetidos ----------

def _clave(request: Request, rut: str) -> str:
    ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    ip = ip or (request.client.host if request.client else "")
    return f"{ip}|{rut.lower()}"


def _bloqueado(clave: str) -> bool:
    limite = time.time() - VENTANA_FALLOS
    with _lock:
        recientes = [t for t in _fallos.get(clave, []) if t > limite]
        if recientes:
            _fallos[clave] = recientes
        else:
            _fallos.pop(clave, None)
        return len(recientes) >= MAX_FALLOS


def _anotar_fallo(clave: str) -> None:
    with _lock:
        _fallos.setdefault(clave, []).append(time.time())


# ---------- login contra sistuniche ----------

# La API no documenta la forma de la respuesta correcta: se busca el nombre donde suele venir
_CAMPOS_NOMBRE = ("name", "nombre", "nombre_completo", "nombreCompleto", "razon_social", "razonSocial", "fullname")
_CONTENEDORES = ("user", "usuario", "data", "cliente")


def _nombre(datos: dict, rut: str) -> str:
    fuentes = [datos] + [datos[k] for k in _CONTENEDORES if isinstance(datos.get(k), dict)]
    for fuente in fuentes:
        for campo in _CAMPOS_NOMBRE:
            valor = fuente.get(campo)
            if isinstance(valor, str) and valor.strip():
                return valor.strip()
    return rut


def login(request: Request, rut: str, password: str) -> dict:
    """Valida las credenciales. Devuelve {rut, name} o lanza HTTPException."""
    rut = rut.strip()
    if not rut or not password:
        raise HTTPException(status_code=422, detail="Debe enviar rut y password.")
    if not configurado():
        log.error("Login sin configurar: revisar LOGIN_MODO, API_LOGIN_URL, API_LOGIN_CLIENTES y SESION_SECRETO")
        raise HTTPException(status_code=503, detail="El ingreso no está configurado en el servidor.")

    clave = _clave(request, rut)
    if _bloqueado(clave):
        raise HTTPException(status_code=429, detail="Demasiados intentos. Espera unos minutos y vuelve a probar.")

    peticion = urllib.request.Request(
        _env("API_LOGIN_URL"),
        data=json.dumps({"rut": rut, "password": password}).encode(),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Api-Key": _env("API_LOGIN_CLIENTES"),
            "User-Agent": "pwa-ai-backend",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(peticion, timeout=15) as res:
            estado, texto = res.status, res.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as err:
        estado, texto = err.code, err.read().decode("utf-8", "replace")
    except Exception as err:
        log.error("No se pudo contactar la API de login: %s", err)
        raise HTTPException(status_code=502, detail="No se pudo contactar el servicio de ingreso. Intenta de nuevo.")

    try:
        datos = json.loads(texto)
    except ValueError:
        datos = {}
    if not isinstance(datos, dict):
        datos = {}

    if estado == 200 and datos.get("ok") is True:
        return {"rut": rut, "name": _nombre(datos, rut)}

    if estado == 401 and datos.get("message") == "Cliente no autorizado.":
        # La API rechazó la clave del backend, no al usuario
        log.error("La API de login rechazó API_LOGIN_CLIENTES")
        raise HTTPException(status_code=503, detail="El ingreso no está disponible. Avisa al administrador.")
    if estado in (401, 403, 422):
        _anotar_fallo(clave)
        raise HTTPException(status_code=401, detail=datos.get("message") or "Usuario o contraseña incorrectos.")

    log.error("Respuesta inesperada de la API de login: HTTP %s", estado)
    raise HTTPException(status_code=502, detail="El servicio de ingreso respondió con un error. Intenta de nuevo.")
