"""Backend de prueba para revisar la interfaz en el PC, sin tocar producción.

Levanta la misma app de FastAPI, pero con la base de datos simulada de `evaluar.py`, sin login
(entra un usuario de prueba; ver más abajo cómo entrar como responsable) y con el historial en un archivo temporal. El modelo es el real,
por el túnel a Ollama (`ssh -f -N -L 11435:localhost:11434 serveria`).

    python eval/servidor_local.py        # queda en http://localhost:4000
"""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("HISTORIAL_DB", str(Path(tempfile.gettempdir()) / "pwa-ai-prueba" / "historial.db"))

import evaluar  # noqa: E402,F401  (deja la base simulada y la IA apuntando al túnel)
import uvicorn  # noqa: E402
from fastapi import Request  # noqa: E402

from app import auth, main  # noqa: E402
from app import inicio  # noqa: E402

# La base es simulada: las cifras de la portada se calculan igual, aunque no haya conexión configurada
inicio.is_db_configured = lambda: True

# Dos usuarios de prueba para ver las solicitudes de ida y vuelta: por defecto entra el productor; con la
# cookie `prueba=responsable` (en la consola del navegador: document.cookie = "prueba=responsable") entra
# quien las atiende
# Con `prueba=admin` entra un administrador común, para ver lo que el super administrador puede hacer y él no
os.environ.setdefault("SOLICITUDES_RESPONSABLES", "11111111-1")
os.environ.setdefault("ADMIN_RUTS", "11111111-1,33333333-3")
os.environ.setdefault("SUPER_ADMIN_RUT", "11111111-1")  # la misma persona de prueba es el super administrador
USUARIOS = {"responsable": {"rut": "11111111-1", "name": "Rosa Responsable"},
            "admin": {"rut": "33333333-3", "name": "Otro Administrador"}}


def _usuario_de_prueba(request: Request) -> dict:
    return USUARIOS.get(request.cookies.get("prueba", ""), {"rut": "22222222-2", "name": "Prueba local"})


main.app.dependency_overrides[auth.exigir_sesion] = _usuario_de_prueba

if __name__ == "__main__":
    uvicorn.run(main.app, host="0.0.0.0", port=4000, log_level="info")
