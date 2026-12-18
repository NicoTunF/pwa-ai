"""Pruebas del flujo de solicitudes (usuario → Tuniche → usuario). Sin modelo ni base del ERP: usa un
archivo SQLite temporal y las rutas reales de la API.

    python eval/test_solicitudes.py
"""

import os
import sys
import tempfile
import types
from pathlib import Path

carpeta = tempfile.mkdtemp()
os.environ["HISTORIAL_DB"] = str(Path(carpeta) / "prueba.db")
os.environ["IA_MODO"] = "reglas"
os.environ["SESION_SECRETO"] = "x" * 40
os.environ["SOLICITUDES_RESPONSABLES"] = "11.111.111-1, 22222222-2"
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.modules.setdefault("pyodbc", types.ModuleType("pyodbc"))

import evaluar  # noqa: E402,F401  (deja la base simulada)
from fastapi import HTTPException  # noqa: E402

from app import chat, main, solicitudes  # noqa: E402

fallas = 0


def check(nombre, obtenido, esperado):
    global fallas
    ok = obtenido == esperado
    fallas += not ok
    print(f"{'ok   ' if ok else 'FALLA'} {nombre}" + ("" if ok else f"\n        obtuve   {obtenido}\n        esperaba {esperado}"))


class Respuesta:
    def __init__(self, codigo, datos):
        self.status_code, self._datos = codigo, datos

    def json(self):
        return self._datos


class Cliente:
    """Llama a las funciones de las rutas como lo haría la API, con la sesión de un usuario (o sin ella)."""

    def __init__(self, rut=None, nombre=None):
        self.usuario = {"rut": rut, "name": nombre} if rut else None

    def _llamar(self, f, *args):
        if not self.usuario:
            return Respuesta(401, {})  # sin cookie, auth.exigir_sesion corta antes de llegar a la ruta
        try:
            return Respuesta(200, f(*args))
        except HTTPException as err:
            return Respuesta(err.status_code, {"detail": err.detail})

    def get(self, ruta):
        u = self.usuario
        if ruta == "/api/auth/me":
            return self._llamar(main.auth_me, u)
        if ruta == "/api/solicitudes":
            return self._llamar(main.solicitudes_mias, u)
        if ruta == "/api/solicitudes/resumen":
            return self._llamar(main.solicitudes_resumen, u)
        if ruta == "/api/solicitudes/bandeja":
            return self._llamar(lambda: main.solicitudes_bandeja(main._exigir_responsable(u)))
        raise KeyError(ruta)

    def post(self, ruta, json=None):
        u, partes = self.usuario, ruta.strip("/").split("/")
        if ruta == "/api/solicitudes":
            return self._llamar(main.solicitudes_crear, main.SolicitudNueva(**(json or {})), u)
        if partes[-1] == "mensajes":
            return self._llamar(main.solicitudes_escribir, int(partes[2]), main.SolicitudMensaje(**(json or {})), u)
        if partes[-1] == "cerrar":
            return self._llamar(main.solicitudes_cerrar, int(partes[2]), u)
        raise KeyError(ruta)


# Todas las rutas de solicitudes exigen sesión
for ruta in main.app.routes:
    if getattr(ruta, "path", "").startswith("/api/solicitudes"):
        dependencias = {d.call.__name__ for d in ruta.dependant.dependencies}
        check(f"{sorted(ruta.methods)[0]} {ruta.path} exige sesión", bool(dependencias & {"exigir_sesion", "_exigir_responsable"}), True)

ana = Cliente("33.333.333-3", "Ana Productora")
beto = Cliente("44444444-4", "Beto Productor")
resp = Cliente("11111111-1", "Rosa Responsable")
anonimo = Cliente()

# ---------- quién es responsable ----------
check("responsable (RUT con o sin puntos)", resp.get("/api/auth/me").json()["responsable"], True)
check("usuario común no lo es", ana.get("/api/auth/me").json()["responsable"], False)
check("sin sesión no entra", anonimo.get("/api/solicitudes").status_code, 401)
check("sin sesión no crea", anonimo.post("/api/solicitudes", json={"texto": "hola hola"}).status_code, 401)

# ---------- el usuario deja una solicitud ----------
r = ana.post("/api/solicitudes", json={"tipo": "observacion", "texto": "Los kilos de Santina de noviembre no me calzan con mis guías.",
                                       "referencia": {"pregunta": "kilos de santina en noviembre", "titulo": "Resumen de recepción",
                                                      "filtros": ["Variedad: SANTINA"], "resumen": "175.493 kg", "otra": "se descarta"}})
check("crea", (r.status_code, r.json().get("ok")), (200, True))
n = r.json()["n"]
check("texto vacío se rechaza", ana.post("/api/solicitudes", json={"texto": "   "}).status_code, 422)
check("texto muy largo se rechaza", ana.post("/api/solicitudes", json={"texto": "x" * 2001}).status_code, 422)
mias = ana.get("/api/solicitudes").json()
check("la ve en sus solicitudes", [(s["n"], s["estado"], s["tipo"], len(s["mensajes"])) for s in mias["solicitudes"]], [(n, "abierta", "observacion", 1)])
check("guarda de qué respuesta habla", mias["solicitudes"][0]["referencia"],
      {"pregunta": "kilos de santina en noviembre", "titulo": "Resumen de recepción", "filtros": ["Variedad: SANTINA"], "resumen": "175.493 kg"})
check("otro usuario no la ve", beto.get("/api/solicitudes").json()["solicitudes"], [])
check("ni puede escribir en ella", beto.post(f"/api/solicitudes/{n}/mensajes", json={"texto": "me meto en esta"}).status_code, 404)
check("ni cerrarla", beto.post(f"/api/solicitudes/{n}/cerrar").status_code, 404)
check("ni ver la bandeja", beto.get("/api/solicitudes/bandeja").status_code, 403)

# ---------- el responsable la ve y responde ----------
check("al responsable le aparece por atender", resp.get("/api/solicitudes/resumen").json()["por_atender"], 1)
b = resp.get("/api/solicitudes/bandeja").json()["solicitudes"]
check("bandeja", [(s["n"], s["nombre"], s["nueva_para_tuniche"]) for s in b], [(n, "Ana Productora", True)])
check("responde", resp.post(f"/api/solicitudes/{n}/mensajes", json={"texto": "Revisamos: faltaba cargar la planilla 2731. Ya está."}).status_code, 200)
check("ya no queda por atender", resp.get("/api/solicitudes/resumen").json()["por_atender"], 0)

# ---------- la respuesta vuelve al usuario ----------
check("al usuario le avisa que hay respuesta", ana.get("/api/solicitudes/resumen").json()["sin_leer"], 1)
mias = ana.get("/api/solicitudes").json()["solicitudes"][0]
check("ve la respuesta", [(m["lado"], m["nombre"]) for m in mias["mensajes"]], [("usuario", "Ana Productora"), ("tuniche", "Rosa Responsable")])
check("estado respondida", (mias["estado"], mias["nueva_para_usuario"]), ("respondida", True))
check("al abrirlas quedan vistas", ana.get("/api/solicitudes/resumen").json()["sin_leer"], 0)

# ---------- y la conversación sigue ----------
check("el usuario contesta", ana.post(f"/api/solicitudes/{n}/mensajes", json={"texto": "Gracias, ahora sí calza."}).status_code, 200)
check("vuelve a quedar por atender", resp.get("/api/solicitudes/resumen").json()["por_atender"], 1)
check("el responsable cierra con un mensaje", resp.post(f"/api/solicitudes/{n}/mensajes", json={"texto": "Perfecto, la cerramos.", "cerrar": True}).status_code, 200)
mias = ana.get("/api/solicitudes").json()["solicitudes"][0]
check("queda cerrada con 4 mensajes", (mias["estado"], len(mias["mensajes"])), ("cerrada", 4))

# un responsable también puede dejar la suya, y escribe en ella como usuario
n2 = resp.post("/api/solicitudes", json={"tipo": "sugerencia", "texto": "Sería bueno ver la calidad por lote."}).json()["n"]
resp.post(f"/api/solicitudes/{n2}/mensajes", json={"texto": "Agrego un detalle a mi sugerencia."})
propia = [s for s in resp.get("/api/solicitudes").json()["solicitudes"] if s["n"] == n2][0]
check("en la propia escribe como usuario", [m["lado"] for m in propia["mensajes"]], ["usuario", "usuario"])
check("el dueño puede cerrar la suya", resp.post(f"/api/solicitudes/{n2}/cerrar").status_code, 200)

# ---------- sin tope de feedback por usuario ----------
for i in range(30):
    beto.post("/api/solicitudes", json={"texto": f"solicitud número {i}"})
check("sin tope: después de 30 sin cerrar, acepta una más", beto.post("/api/solicitudes", json={"texto": "una más de la cuenta"}).status_code, 200)
check("y las ve todas", len(beto.get("/api/solicitudes").json()["solicitudes"]), 31)

# lo pendiente nunca queda fuera de las listas, aunque haya muchas cerradas
guardado = solicitudes.CERRADAS_USUARIO, solicitudes.CERRADAS_BANDEJA
solicitudes.CERRADAS_USUARIO = solicitudes.CERRADAS_BANDEJA = 5
for s in beto.get("/api/solicitudes").json()["solicitudes"][:20]:
    beto.post(f"/api/solicitudes/{s['n']}/cerrar")
lista = beto.get("/api/solicitudes").json()["solicitudes"]
check("usuario: todas sus pendientes y sus 5 cerradas más recientes",
      (sum(s["estado"] != "cerrada" for s in lista), sum(s["estado"] == "cerrada" for s in lista)), (11, 5))
b = resp.get("/api/solicitudes/bandeja").json()["solicitudes"]
check("bandeja: todas las pendientes primero y las 5 cerradas más recientes",
      ([s["estado"] for s in b[:11]].count("abierta"), sum(s["estado"] == "cerrada" for s in b), len(b)), (11, 5, 16))
solicitudes.CERRADAS_USUARIO, solicitudes.CERRADAS_BANDEJA = guardado

# ---------- el chat ofrece el formulario ----------
for frase, texto, tipo in (("Quiero dejar una solicitud", "", "solicitud"),
                           ("Quiero dejar feedback", "", "solicitud"),
                           ("quiero dar feedback: falta la planilla de ayer", "falta la planilla de ayer", "solicitud"),
                           ("quiero dejar una observacion: los kilos de ayer no me calzan", "los kilos de ayer no me calzan", "observacion"),
                           ("necesito hablar con alguien", "", "solicitud"),
                           ("tengo una sugerencia", "", "sugerencia"),
                           ("avísenle a tuniche que falta una planilla", "que falta una planilla", "solicitud")):
    evaluar.llamadas.clear()
    out = chat.answer(frase, {})
    check(f"chat: «{frase}» abre el formulario", (out.get("solicitud"), bool(evaluar.llamadas)), ({"texto": texto, "tipo": tipo}, False))
for frase in ("kilos de cerezas en diciembre", "¿cuántos envases se recibieron?", "kilos por variedad", "dame los kilos por productor"):
    check(f"chat: «{frase}» sigue siendo una consulta", "solicitud" in chat.answer(frase, {}), False)

print()
print("Todo bien." if not fallas else f"{fallas} fallas.")
sys.exit(1 if fallas else 0)
