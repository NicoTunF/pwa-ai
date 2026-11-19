"""Backend de prueba para revisar la interfaz en el PC, sin tocar producción.

Levanta la misma app de FastAPI, pero con la base de datos simulada de `evaluar.py`, sin login
(entra un usuario de prueba) y con el historial en un archivo temporal. El modelo es el real,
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

from app import auth, main  # noqa: E402

main.app.dependency_overrides[auth.exigir_sesion] = lambda: {"rut": "PRUEBA-LOCAL", "name": "Prueba local"}

if __name__ == "__main__":
    uvicorn.run(main.app, host="0.0.0.0", port=4000, log_level="info")
