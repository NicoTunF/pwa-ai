"""Cifras de la portada: lo que el usuario ve al abrir la app, antes de preguntar nada.

Son cuatro, cada una con la pregunta que abre su detalle en el chat:

  recibido hoy (o la última recepción, si hoy no hubo) · total de la temporada actual ·
  fruta en planta sin procesar · cuánto de lo recibido ya está procesado

Se calculan con las mismas funciones que usa el chat, así que calzan con sus respuestas. Se guardan
unos minutos en memoria: la portada no espera a la base y, si una cifra falla, simplemente no aparece.
"""

import logging
import threading
import time
from datetime import date

from app import dominios
from app import recepcion as rf
from app.db import is_db_configured

log = logging.getLogger("inicio")

DURACION = 5 * 60            # segundos que valen las cifras antes de volver a calcularlas
_guardado: dict = {"en": 0.0, "datos": None}
_calculando = threading.Lock()


def _peso(kilos) -> str:
    """Kilos para una ficha chica: en toneladas cuando el número ya no se lee de un vistazo."""
    kilos = kilos or 0
    if kilos >= 100_000:
        return f"{rf.fmt_int(kilos / 1000)} t"
    return f"{rf.fmt_int(kilos)} kg"


def _calcular() -> dict:
    cifras = []

    def agregar(nombre: str, armar) -> None:
        try:
            cifra = armar()
            if cifra:
                cifras.append(cifra)
        except Exception as err:
            log.warning("No se pudo calcular «%s» para la portada: %s", nombre, err)

    temporada = None
    recibido_temporada = 0

    def hoy():
        dia = date.today().isoformat()
        kilos = rf.resumen({"desde": dia, "hasta": dia})["kilos"]
        if kilos:
            return {"label": "Recibido hoy", "value": _peso(kilos), "question": "¿Qué se recibió hoy?"}
        ultimo = rf.rango()["max"]
        if not ultimo:
            return None
        kilos = rf.resumen({"desde": ultimo, "hasta": ultimo})["kilos"]
        return {"label": f"Última recepción · {rf.fmt_date(ultimo)[:5]}", "value": _peso(kilos),
                "question": f"Recepción del {rf.fmt_date(ultimo)}"}

    def de_temporada():
        nonlocal temporada, recibido_temporada
        temporada = rf.catalogs().get("temporada_actual")
        if not temporada:
            return None
        recibido_temporada = rf.resumen({"NombreTemporada": temporada})["kilos"]
        return {"label": f"Temporada {temporada}", "value": _peso(recibido_temporada),
                "question": "Resumen de esta temporada"}

    def existencia():
        # Solo la fruta recibida que sigue en planta sin procesar (origen "Recepcion"), no la ya embalada:
        # es la misma cifra que da la respuesta de avance. El detalle la muestra junto a los otros orígenes
        kilos = dominios.EXISTENCIA.resumen({"Origen": "Recepcion"})["valores"]["Kilos"]
        return {"label": "Sin procesar en planta", "value": _peso(kilos), "question": "Existencia por origen"}

    def avance():
        if not temporada or not recibido_temporada:
            return None
        filtros = dominios.PROCESO.separar({"NombreTemporada": temporada})[0]
        procesado = dominios.PROCESO.resumen(filtros)["valores"]["Kilos"] or 0
        if procesado > recibido_temporada:
            return None  # la recepción no está completa en la base: el porcentaje no diría nada
        return {"label": "Procesado de lo recibido", "value": f"{round(100 * procesado / recibido_temporada)} %",
                "question": "¿Cuál es el avance de la fruta?"}

    agregar("recibido hoy", hoy)
    agregar("temporada", de_temporada)
    agregar("existencia", existencia)
    agregar("avance", avance)
    return {"cifras": cifras, "actualizado": time.strftime("%d-%m-%Y %H:%M")}


def _renovar() -> None:
    if not _calculando.acquire(blocking=False):
        return  # ya hay otro hilo en eso
    try:
        datos = _calcular()
        if datos["cifras"] or not _guardado["datos"]:
            _guardado.update(en=time.time(), datos=datos)
    finally:
        _calculando.release()


def cifras() -> dict:
    """Las cifras de la portada. Si las guardadas ya vencieron, se entregan igual y se renuevan aparte:
    solo la primera vez (sin nada guardado) se espera a la base."""
    if not is_db_configured():
        return {"cifras": [], "actualizado": ""}
    if _guardado["datos"] is None:
        _renovar()
    elif time.time() - _guardado["en"] > DURACION:
        threading.Thread(target=_renovar, daemon=True).start()
    return _guardado["datos"] or {"cifras": [], "actualizado": ""}
