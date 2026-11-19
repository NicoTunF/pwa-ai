# Despliegue en el servidor 20.0.1.220 (serveria)

La app queda en **https://20.0.1.220:4430**. Tres contenedores (`docker-compose.prod.yml`):

| Servicio | Qué hace | Puerto |
|---|---|---|
| `proxy` | Caddy: HTTPS y única entrada | 4430 (publicado) |
| `frontend` | Nuxt compilado | 3000 (solo interno) |
| `backend` | FastAPI + SQL Server + bot de Telegram | 4000 (solo interno) |

El proxy envía `/api/*` al backend y el resto al frontend. Las rutas `/api/telegram/*` y `/docs` no se publican.

## Antes del primer despliegue

1. Revisar `backend/.env`: hoy apunta a la BD marcada `# TESTING` y debe traer las variables de login.
2. Telegram: un bot en modo polling admite un solo proceso. Detener el backend del PC (`docker compose down`) y confirmar que el token no es el del bot de Hermes. Para desplegar sin bot, dejar `TELEGRAM_BOT_TOKEN=` vacío.

## Desplegar o actualizar

Desde Git Bash en el PC, copiar el proyecto (sin dependencias ni compilados):

```bash
tar -C "/c/Claude/IA productores" --exclude=node_modules --exclude=.nuxt --exclude=.output --exclude=.data -czf - PWA-AI | ssh serveria "mkdir -p ~/pwa-ai && tar -xzf - -C ~/pwa-ai --strip-components=1"
```

Construir y levantar en el servidor:

```bash
ssh serveria "cd ~/pwa-ai && docker compose -f docker-compose.prod.yml up -d --build"
```

## Verificar

```bash
ssh serveria "cd ~/pwa-ai && docker compose -f docker-compose.prod.yml ps && curl -sk https://20.0.1.220:4430/api/health"
```

Debe devolver `{"status":"ok"}` (las demás rutas piden sesión). Si desde otro equipo no abre, falta la regla del firewall (ejecutar en el servidor):

```bash
sudo ufw allow from 20.0.0.0/23 to any port 4430 proto tcp
```

## Certificado (necesario para instalar la PWA y usar el micrófono)

El certificado lo emite la CA interna de Caddy, así que cada equipo o celular debe confiar en ella una vez. Para sacar el certificado raíz:

```bash
ssh serveria "docker exec pwa-ai-proxy-1 cat /data/caddy/pki/authorities/local/root.crt" > caddy-root.crt
```

Instalarlo como autoridad de confianza en cada dispositivo. No borrar el volumen `caddy_data` (nunca usar `down -v`): se generaría una CA nueva.

Si la app se va a abrir con un nombre DNS en vez de la IP, crear `~/pwa-ai/.env` con `SITE_HOST=nombre.dominio` y volver a levantar.

## Operación

```bash
docker compose -f docker-compose.prod.yml logs -f backend
```

```bash
docker compose -f docker-compose.prod.yml down
```

## Login

El ingreso es con RUT y contraseña de sistuniche. El backend los valida contra `API_LOGIN_URL` (con la clave `API_LOGIN_CLIENTES`) y entrega una cookie firmada con `SESION_SECRETO`, que dura `SESION_HORAS` (12 por defecto). Todas las rutas `/api/*` piden esa cookie, salvo `/api/health` y `/api/auth/*`. Tras 5 intentos fallidos con el mismo RUT desde la misma IP, hay que esperar 5 minutos.

Las cuatro variables van en `backend/.env`. Cambiar `SESION_SECRETO` cierra todas las sesiones.

## IA local (Ollama)

Con `IA_MODO=ollama` (valor por defecto en `docker-compose.prod.yml`), el modelo `qwen2.5:14b` de Ollama interpreta cada pregunta y la convierte en una consulta estructurada; las cifras las sigue calculando el backend. Si Ollama no responde, tarda más de `IA_TIMEOUT` segundos o devuelve algo inválido, contesta el motor por reglas. Cada respuesta de `/api/chat` trae `"motor": "ia"` o `"motor": "reglas"`.

El backend llega a Ollama por `host.docker.internal:11434`. El firewall debe permitir la subred del proyecto (una sola vez, en el servidor):

```bash
sudo ufw allow from 172.30.44.0/24 to any port 11434 proto tcp
```

Con la IA activa, cada respuesta con datos pasa además por un segundo paso: el modelo la redacta en lenguaje natural a partir de las cifras ya calculadas. El backend revisa que cada número del texto esté en esos datos o salga de una cuenta simple entre ellos; si no, descarta la redacción y muestra el texto de plantilla. También se puede conversar sobre la última respuesta ("¿cuál fue el segundo?", "¿cuánto es en toneladas?"). `IA_REDACCION=no` apaga la redacción y deja solo la interpretación (más rápido).

El modelo también redacta la ayuda ("¿qué puedes hacer?", "¿de dónde salen los datos?") y los rechazos a partir de una lista fija de capacidades (`CAPACIDADES` en `backend/app/ia.py`; hay que actualizarla al agregar funciones), y hace una contrapregunta cuando a la consulta le falta algo ("compara" → "¿Qué quieres comparar?"); la respuesta del usuario se une a la pregunta original.

La tabla de una respuesta se puede ajustar sin volver a consultar: "solo kilos y bins", "quita los envases", "ordénala por bins", "de menor a mayor", "solo los 5 primeros", "tabla completa". El chat guarda la tabla completa de la última respuesta (hasta 500 filas) y cambia solo cómo se muestra; las cifras son las de la consulta original. También recuerda las últimas 4 preguntas con datos, para poder volver a una anterior ("vuelve a la primera consulta").

Varias cosas se leen del texto con reglas, sin pasar por el modelo, para no cargarlo con más campos:

- Condiciones sobre las filas: "productores con más de 50 toneladas", "solo los que tienen menos de 5 planillas". Unidades: toneladas, kilos, bins, planillas, envases y %.
- Varios valores de un campo ("kilos de cerezas y ciruelas") y exclusiones ("todo menos cerezas", "sin contar Tuniche").
- Columnas calculadas: cada tabla guarda Kg por bin, Kg por planilla y Kg por envase sin mostrarlas; aparecen al pedirlas ("agrega los kilos por bin") o al ordenar por ellas. Los resúmenes traen además los promedios por bin, por planilla y por día con recepción.

- Campos de la recepción que el modelo no conoce (`SPECIAL_COLUMNS` en `recepcion.py`): tipo de envase ("totes", "cajas plásticas", "smart pick"), tipo de fruta ("comercial", "de exportación"), cuartel (solo después de la palabra "cuartel"), grupo de variedad ("cerezas bicolor") y traslados entre plantas. Sirven de filtro y de desglose ("kilos por envase", "por cuartel", "por tipo de recepción"). No se agregaron a las instrucciones del modelo porque ya no caben.

Además de las cifras, el backend descarta la redacción del modelo si usa palabras como "promedio", "mitad" o "temporada" sin que estén en los datos o en la pregunta (`_afirma_de_mas` en `chat.py`).

La respuesta llega por partes (`POST /api/chat/stream`, eventos SSE): primero en qué va ("Entendiendo la pregunta…"), después las cifras y la tabla, y el texto a medida que el modelo lo escribe. Al terminar llega la respuesta definitiva, que reemplaza lo mostrado: si la redacción no pasa la verificación, el texto que se vio escribir se cambia por el de plantilla. Si la respuesta en vivo no parte (un proxy que no la deja pasar), el frontend pide la respuesta completa a `/api/chat`, como antes. El texto admite negritas y listas con guion; se muestran con `RichText.vue`, que arma nodos y nunca inserta HTML del modelo.

Bajo la última respuesta hay dos botones: "Editar pregunta" (al enviar, la corrección reemplaza a la pregunta anterior y a su respuesta) y "Regenerar". Funcionan solo sobre el último intercambio: el chat guarda los filtros que había antes de esa pregunta (`lastTurn`).

Un mensaje puede traer varias consultas ("kilos de cerezas en diciembre y además el top 5 de transportistas", "kilos por especie; kilos por productor"). `_partir` en `chat.py` lo separa solo con separadores fuertes ("y además", "también", punto y coma, dos preguntas seguidas) y solo si cada trozo se entiende como consulta; hasta 3. Cada una se responde en orden, con su propio paso por el modelo, así que el tiempo se multiplica. La respuesta de `/api/chat` es la última, con las anteriores en `antes`; en vivo, cada una cierra con un evento `parte`.

Las preguntas abiertas ("¿cómo viene la temporada?", "¿algo llamativo esta semana?") usan la intención `panorama`: `_panorama` arma un paquete fijo de consultas (totales, últimos 7 días contra los 7 anteriores, principales especies y productores, día de mayor recepción) y el modelo lo comenta. Las variaciones las calcula el código.

Junto a cada tabla hay dos descargas: Excel (la tabla) y PDF (`POST /api/export/pdf`, armado en `backend/app/pdf.py` con fpdf2): un informe con el logo, el título, los filtros, el texto de la respuesta, las cifras y la tabla, hasta 2.000 filas. El PDF usa las fuentes incluidas en el formato, que solo cubren Latin-1; los caracteres fuera de eso se reemplazan. El logo está en `backend/app/assets/logo.png`.

Las instrucciones del modelo deben quedar bajo 11.000 caracteres: sobre eso el contexto sube de 6144 a 8192 tokens y el modelo puede no caber en la tarjeta de video. Hoy miden cerca de 10.400 con el catálogo actual; si crece la lista de productores o variedades, hay que recortar texto.

Para apagar la IA o cambiar de modelo, crear `~/pwa-ai/.env` con `IA_MODO=reglas` u `OLLAMA_MODELO=otro-modelo` y volver a levantar. En los logs del backend queda cada consulta interpretada y cuánto demoró.

## Pruebas antes de desplegar cambios a la IA

`backend/eval` tiene un set de preguntas con la consulta que cada una debe producir (`casos.json`). El evaluador las corre por el motor real, con el modelo de Ollama pero con la base simulada, y dice cuántas acierta. Sirve para saber si un cambio en las instrucciones o en el esquema rompe preguntas que antes funcionaban.

Abrir un túnel a Ollama (queda en segundo plano):

```bash
ssh -f -N -L 11435:localhost:11434 serveria
```

Correr el set completo y compararlo con la última medición guardada (desde `backend/`):

```bash
python eval/evaluar.py --base etapa1 --guardar nuevo
```

Las pruebas del ajuste de tablas, la memoria, las condiciones y los filtros no usan el modelo:

```bash
python eval/test_ajuste.py
```

```bash
python eval/test_etapa2.py
```

```bash
python eval/test_etapa4.py
```

La respuesta en vivo se prueba con el modelo real (necesita el túnel):

```bash
python eval/test_en_vivo.py
```

Para revisar la interfaz en el PC sin tocar producción, `eval/servidor_local.py` levanta el backend en el puerto 4000 con la base simulada, sin login y con el modelo real por el túnel. Necesita un Python con `fastapi` y `uvicorn`. El frontend se compila con `docker build ./frontend` y se pone detrás de un Caddy que mande `/api/*` a `host.docker.internal:4000`.

Un cambio no se despliega si aparece una regresión en los casos de la etapa 0. Al agregar una función, sumar sus casos a `casos.json`. `eval/catalogo.json` es una copia del catálogo real (productores, variedades, transportistas); hay que volver a bajarla si cambian.

## Historial de conversaciones

Los chats se guardan en el servidor por usuario (RUT), en `~/pwa-ai/datos/historial.db` (SQLite), y se ven igual desde cualquier equipo. El navegador conserva una copia por usuario para abrir la app sin conexión; los adjuntos y los borradores quedan solo en esa copia local.

El mismo archivo tiene la tabla `consultas`: una fila por pregunta con fecha, RUT, texto, motor que respondió (`ia`, `reglas` o `error`), título de la respuesta y demora. Para ver las últimas:

```bash
ssh serveria "docker exec pwa-ai-backend-1 python3 -c \"import sqlite3; [print(*r, sep=' | ') for r in sqlite3.connect('/data/historial.db').execute('SELECT fecha, rut, motor, ms, pregunta, titulo FROM consultas ORDER BY n DESC LIMIT 30')]\""
```

`~/pwa-ai/datos` debe estar en los respaldos del servidor y no se copia desde el PC al desplegar. Contiene datos personales (RUT y lo que cada persona pregunta).
