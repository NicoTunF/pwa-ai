# Backend (FastAPI) en Docker

## Resumen

| Elemento | Valor |
|---|---|
| Framework | FastAPI + Uvicorn |
| Imagen base | `ubuntu:24.04` |
| Python | 3.12 (paquete de Ubuntu, en un entorno virtual `/opt/venv`) |
| Driver SQL Server | Microsoft ODBC Driver 18 + `pyodbc` |
| Imagen generada | `pwa-ai-backend:latest` (~276 MB) |
| Contenedor | `pwa-ai-backend` |
| Puerto | `4000` (host) → `4000` (contenedor) |
| Usuario dentro del contenedor | `ubuntu` (no root) |
| Variables de entorno | `backend/.env` (vía `env_file` en `docker-compose.yml`) |
| Reinicio | `unless-stopped` (se levanta solo al iniciar Docker, salvo que lo detengas) |

## Archivos involucrados

- `backend/app/main.py`: aplicación FastAPI y rutas.
- `backend/app/db.py`: conexión a SQL Server.
- `backend/requirements.txt`: dependencias de Python (`fastapi`, `uvicorn`, `pyodbc`).
- `backend/Dockerfile`: receta de la imagen.
- `backend/.dockerignore`: lo que no se copia a la imagen (`.env`, cachés de Python).
- `docker-compose.yml` (raíz): define el servicio `backend`, el puerto y el `.env`.

## Cómo se construye la imagen (paso a paso del Dockerfile)

1. **`FROM ubuntu:24.04`**: parte de Ubuntu 24.04 LTS.
2. **Variables de entorno**: `DEBIAN_FRONTEND=noninteractive` (que `apt` no haga preguntas), `PYTHONUNBUFFERED=1` (logs inmediatos) y `PYTHONDONTWRITEBYTECODE=1` (sin archivos `.pyc`).
3. **Paquetes del sistema**:
   - `python3`, `python3-venv`: Python 3.12.
   - `unixodbc`, `libgssapi-krb5-2`: lo que necesita el driver ODBC para funcionar.
   - Agrega el repositorio de Microsoft e instala `msodbcsql18` (ODBC Driver 18 for SQL Server). `ACCEPT_EULA=Y` acepta la licencia de Microsoft para ese driver.
   - Desinstala `curl` y `gnupg` y borra la caché de `apt` para que la imagen pese menos.
4. **`python3 -m venv /opt/venv`**: entorno virtual (Ubuntu 24.04 no permite instalar con `pip` de forma global).
5. **`COPY requirements.txt` + `pip install`**: instala las dependencias. Se copia antes que el código para que Docker reutilice esta capa en caché si solo cambia el código.
6. **`COPY app ./app`**: copia el código del backend.
7. **`EXPOSE 4000`** y **`USER ubuntu`**: puerto del servidor y usuario sin privilegios.
8. **`CMD uvicorn app.main:app --host 0.0.0.0 --port 4000`**: comando de arranque.

> El `.env` **no** se copia dentro de la imagen. Docker Compose lo lee al arrancar el contenedor y pasa sus valores como variables de entorno.

## Rutas

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/api/health` | `{"status":"ok"}` si el servidor está vivo |
| GET | `/api/db-health` | Consulta la BD y devuelve su nombre y versión |
| GET | `/api/recepcion-fruta?limit=50&offset=0` | Filas de `[cloudf].[dbo].[View_Recepcion_fruta]`, más recientes primero (máx. 500 por página) |
| GET | `/api/recepcion-fruta/export` | La vista completa en Excel (todas las filas) |
| GET | `/api/recepcion-fruta/catalogos` | Especies, facilities, productores, variedades y meses (para autocompletar) |
| POST | `/api/export/xlsx` | Convierte una tabla del chat (`{title, info, columns, rows, measures}`) en Excel |
| GET | `/api/recepcion-fruta/rango` | Primera y última fecha de recepción (para el selector de fechas) |
| POST | `/api/chat` | Recibe `{message, context}` y responde `{text, answer, table, context}` con datos de la vista (motor por reglas en `app/chat.py`) |
| GET | `/api/telegram/status` | Estado del bot de Telegram (configurado, modo, nombre del bot, último error) |
| POST | `/api/telegram/webhook` | Entrada de mensajes de Telegram en modo webhook (exige el header `X-Telegram-Bot-Api-Secret-Token`) |
| POST | `/api/telegram/send` | Envía `{chat_id, text}` a un chat autorizado (para avisos desde el backend) |
| GET | `/docs` | Documentación interactiva (Swagger) generada por FastAPI |

## Comandos

Todos se ejecutan desde la raíz del proyecto (`PWA-AI/`).

Construir la imagen y levantar el contenedor (usar también después de cambiar código o el `.env`):

```bash
docker compose up -d --build
```

Forzar que se recree el contenedor (si un cambio en `.env` no se aplica):

```bash
docker compose up -d --build --force-recreate
```

Ver logs en vivo:

```bash
docker compose logs -f backend
```

Ver estado:

```bash
docker compose ps
```

Detener y eliminar el contenedor:

```bash
docker compose down
```

Entrar al contenedor:

```bash
docker exec -it pwa-ai-backend bash
```

Construir solo la imagen, sin Compose:

```bash
docker build -t pwa-ai-backend ./backend
```

## Verificación

- `http://localhost:4000/api/health` → `{"status":"ok"}`
- `http://localhost:4000/api/db-health` → `{"status":"ok","db":"cloudf",...}` si la conexión a SQL Server funciona.
- `http://localhost:4000/docs` → documentación interactiva.

## Notas

- El contenedor **no** recarga en caliente: cada cambio en `backend/app` requiere `docker compose up -d --build`.
- CORS solo permite el frontend en `http://localhost:3000`. Si cambia el dominio del frontend, hay que actualizar `allow_origins` en `app/main.py`.
- Si la BD estuviera en tu propio PC, en el `.env` el host debe ser `host.docker.internal`, no `localhost`.
