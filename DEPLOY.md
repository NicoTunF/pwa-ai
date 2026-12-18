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

### Mejoras del punto 6

- **Valoración de las respuestas.** Bajo cada respuesta con cifras o tabla hay "¿Te sirvió?" con dos botones. Queda una valoración por usuario y respuesta en la tabla `valoraciones` de `historial.db`, con la pregunta, el título y el texto (`POST /api/valoraciones`; marcar de nuevo lo mismo la quita). Si no sirvió, aparece "Cuéntanos qué falló", que abre el formulario de solicitudes. Para ver las que no sirvieron:

```bash
ssh serveria "docker exec pwa-ai-backend-1 python3 -c \"import sqlite3; [print(*r, sep=' | ') for r in sqlite3.connect('/data/historial.db').execute('SELECT fecha, rut, valor, pregunta, titulo FROM valoraciones ORDER BY fecha DESC LIMIT 30')]\""
```

- **Verificación del texto por dominio.** Cada dominio declara en `dominios.py` cómo se nombran sus cifras (`redaccion`, que viaja al modelo como `como_decirlo`) y qué palabras no le corresponden (`ajenas`: en packing, "procesados" o "recibidos"). Si el texto las usa sin que estén en los datos o en la pregunta, se descarta y queda la frase de plantilla (`_afirma_de_mas`). La tabla que recibe el modelo trae además el porcentaje acumulado ya calculado, para que "los tres primeros suman el 81,6 %" no sea una cuenta suya.
- **Totales con condición.** En "variedades con más de 20 toneladas" las cifras destacadas pasan a ser las de las filas que cumplen (cuántas, cuánto suman y qué parte del total son); el total sin la condición queda como referencia (`_suma_condicion`). Solo cuando la tabla guardada está completa (hasta 500 filas).
- **Excel y PDF con la tabla completa.** Para la última respuesta del chat, la exportación manda la tabla completa que viaja en el contexto (`_tabla`) y el backend la exporta con la vista que dejó el usuario: columnas, orden y condición, pero todas las filas (`_tabla_a_exportar` en `main.py`). En respuestas anteriores se exporta lo que se ve, como antes.
- **Precarga de catálogos.** Al arrancar, y cada 45 minutos, el backend lee los catálogos de todos los dominios en segundo plano (`_precargar` en `main.py`), para que ningún usuario pague los segundos que toma leer los de packing.

### Dominios: recepción, proceso, packing, existencia y envases

El chat responde sobre más de un conjunto de datos. La recepción es el original (`backend/app/recepcion.py`). Los demás se declaran en `backend/app/dominios.py`: cada uno dice su vista, a qué columna corresponde cada filtro del chat, sus desgloses y sus medidas. El motor los responde con funciones comunes (`_totales_dom`, `_panorama_dom` y `_compare_dom` en `chat.py`), así que agregar un dominio no requiere código nuevo de respuestas.

| Dominio | Vista | Qué da | Desgloses propios |
|---|---|---|---|
| proceso | `View_cuadratura_proceso_diarioGrupoTuniche` | Kilos procesados; kilos y porcentaje de exportación, comercial, precalibre, desecho y merma; cajas producidas | Línea, turno, tipo de proceso |
| packing | `View_Packing_mas_frio_GrupoTuniche` | Cajas embaladas, kilos, cajas equivalentes y pallets | Calibre, categoría, formato (también filtros por calibre y categoría) |
| existencia | `View_existencia_consolidado` | Bins, kilos y envases que hay hoy en las plantas | Tipo de fruta, origen (recepción o packing), lote |
| envases | `View_envaseGrupoTuniche` | Envases despachados, devueltos y saldo | Tipo de envase, tipo de movimiento, bodega |

Todos aceptan los mismos filtros, desgloses, comparaciones, panorama, ajustes de tabla, Excel y PDF que la recepción. Los filtros que un dominio no tiene (por ejemplo, transportista en proceso) no se aplican y la respuesta lo avisa.

De qué dominio habla una pregunta lo decide `dominios.detectar` por sus palabras: "procesados", "rendimiento" o "merma" son proceso; "calibre", "categoría", "pallets" o "embaladas" son packing; "existencia", "stock" o "sin procesar" son existencia; un envase junto a un movimiento ("totes despachados", "saldo de envases") son envases; "recibidos", "planilla" o "bins" son recepción. Sin palabras que lo digan, la pregunta sigue el dominio de la anterior, que viaja en el contexto como `_dominio`.

Al modelo no se le pasan los catálogos de estos dominios, para no alargar sus instrucciones: los nombres que solo existen ahí (plantas Cerasus y Confrex, plumcots, calibres, productores de otras empresas en la existencia) se reconocen por reglas.

Particularidades de los datos:

- **Packing trae filas repetidas.** En Packing Persica 2025-2026 cada fila viene cientos de veces (cambia solo la columna `Modificacion`): 45 millones de cajas donde el proceso registra 192.238. El dominio consulta sin repeticiones (`SELECT DISTINCT` de las columnas que usa) y así da exactamente 192.238. Sin filtro de temporada esa consulta tarda 2,4 s (con `OPTION (HASH GROUP)`; sin eso, 7 s) y su resultado se guarda 10 minutos.
- **Packing solo lee columnas "Real".** Las de etiquetado (`…Eti`, `NomEtiqueta`, `PLU`) no se consultan.
- **La existencia es una foto.** Es lo que hay según la última carga; incluye productores de otras empresas.
- **Envases.** `TipoMovimiento` 1 se cuenta como despachado y 0 como devuelto, usando `CantidadTotal`. El saldo es la resta. Falta validar con operaciones que esa lectura sea la correcta (Persica aparece con saldo negativo).
- **La recepción de 2025-2026 está incompleta en la base:** 868.784 kg recibidos contra 10,2 millones procesados. El avance solo es confiable para la temporada actual.
- **No hay datos** de despacho (`View_Despacho_GrupoTuniche` está vacía), calidad, cuenta corriente, liquidación ni retorno. `view_full_cargo` es estadística de embarques de todos los exportadores y trae recibidor y nave: no se usa.

### Avance de la fruta (HU-01)

"¿Cuál es el avance de mi fruta?", "¿cuánto falta por procesar?" o "recibido contra procesado" juntan tres dominios en una respuesta (`_avance` en `chat.py`): lo recibido, lo procesado en procesos cerrados, lo que está en procesos abiertos y lo que queda en planta sin procesar (existencia con origen recepción). Se arma por reglas, sin pasar por el modelo. Sin temporada ni fechas usa la temporada actual. Si lo procesado supera a lo recibido, lo dice en vez de calcular un porcentaje.

### Período por defecto: la temporada actual

Una pregunta sin fecha, semana ni temporada se responde con la temporada actual (la de la recepción más reciente), no con todo el registro. Lo pone el código (`_temporada_por_defecto` en `chat.py`), no el modelo, y vale para recepción, proceso, packing, panorama y comparaciones.

- **Se dice en la respuesta.** La etiqueta es "Temporada actual: 2026-2027" (distinta de "Temporada: …", que es la que escribió el usuario) y debajo van dos botones: "Temporada 2025-2026" y "Todas las temporadas".
- **El histórico solo si se pide:** "histórico", "todas las temporadas", "todo el registro", "desde siempre", "años anteriores" (`HISTORICO_RE`). Esa elección sigue en las preguntas siguientes del chat hasta una pregunta nueva, "sin filtros" o un período explícito. "La temporada pasada" o "anterior" es la que precede a la actual.
- **No se acotan** la existencia (es la foto de hoy) ni los envases (el saldo se arrastra entre temporadas). La búsqueda de una planilla por número tampoco: muestra la más reciente.
- **Si la temporada actual no tiene datos** con esos filtros pero el registro sí, no responde "sin resultados": lo avisa y ofrece verlo. Un lote de otra temporada se responde directo, con una nota.
- **En el contexto del chat** la temporada puesta por defecto viaja marcada (`_inferida`), para que la pregunta siguiente no la cruce con sus propias fechas; el histórico viaja como `_historico`.
- **En el registro** queda la señal `periodo` (`temporada_actual`, `historico` o `sin_datos_en_temporada`); la última aparece como motivo de duda en Revisión.
- **Pruebas:** `eval/test_periodo.py` y los casos `per01`–`per14` de `eval/casos.json`. En los casos, los filtros esperados sin período llevan la temporada actual sola; `"historico": true` dice que se pidió todo el registro.

### Reglas del charter

- **Solo procesos cerrados.** Proceso filtra `Estado = 'CERRADO'` y dice cuántos abiertos quedaron fuera. Packing deja fuera los pallets cuyo proceso está abierto (cruce por planta, temporada y número de proceso). En recepción no se puede aplicar todavía: la columna `Cerrado` vale NO en todos los registros.
- **Nunca cliente, etiqueta, nave, nota de venta ni orden de embarque.** Hay dos barreras. `recepcion.run`, la única puerta a la base, rechaza con `DatoRestringido` cualquier consulta que nombre esas columnas y cualquier resultado que las traiga (un `SELECT *` sobre packing tampoco pasa). Y el chat responde con un texto fijo, sin consultar ni pasar por el modelo, si la pregunta las pide (`RESTRINGIDO_RE`).
- **Respuesta en menos de 5 segundos.** El paso 1 del modelo tardaba unos 5,5 s porque escribía todos los campos del JSON aunque fueran vacíos; leer las instrucciones toma 0,1 s. Ahora solo son obligatorios `intencion`, `agrupar_por`, `desde`, `hasta` y `usa_filtros_anteriores`, y el resto se omite si no tiene valor. Con eso las cifras y la tabla llegan a la pantalla en unos 2 a 3 s; el texto redactado se sigue escribiendo en vivo después y termina más tarde. Los botones, el avance y los datos restringidos responden al instante.

Las instrucciones del modelo deben quedar bajo 11.000 caracteres: sobre eso el contexto sube de 6144 a 8192 tokens y el modelo puede no caber en la tarjeta de video. Hoy miden cerca de 10.800 con el catálogo actual; si crece la lista de productores o variedades, hay que recortar texto.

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

```bash
python eval/test_dominios.py
```

```bash
python eval/test_solicitudes.py
```

```bash
python eval/test_mejoras.py
```

La respuesta en vivo se prueba con el modelo real (necesita el túnel):

```bash
python eval/test_en_vivo.py
```

Para revisar la interfaz en el PC sin tocar producción, `eval/servidor_local.py` levanta el backend en el puerto 4000 con la base simulada, sin login y con el modelo real por el túnel. Por defecto entra un productor; con la cookie `prueba=responsable` entra el super administrador de prueba y con `prueba=admin`, un administrador común. Necesita un Python con `fastapi` y `uvicorn`. El frontend se compila con `docker build ./frontend` y se pone detrás de un Caddy que mande `/api/*` a `host.docker.internal:4000`.

Un cambio no se despliega si aparece una regresión en los casos de la etapa 0. Al agregar una función, sumar sus casos a `casos.json`. `eval/catalogo.json` es una copia del catálogo real (productores, variedades, transportistas); hay que volver a bajarla si cambian.

## Solicitudes: el flujo de vuelta con el usuario

El chat responde con datos. Lo que no es una consulta ("este dato no me calza", "necesito tal detalle", una sugerencia) se deja como solicitud: queda registrada, la ve quien la atiende y la respuesta vuelve al usuario dentro de la app. Es una conversación: cualquiera de los dos puede seguir escribiendo hasta cerrarla.

El usuario la deja de tres formas:

- Por el chat: "quiero dejar una solicitud", "tengo una observación: …", "avísenle a Tuniche que…", "necesito hablar con alguien". El chat abre el formulario con lo que ya escribió (`SOLICITUD_RE` en `chat.py`; no pasa por el modelo).
- Con el botón "Enviar observación" bajo la última respuesta: el formulario parte con la pregunta, el título y los filtros de esa respuesta.
- Desde "Solicitudes" en la barra lateral, que además muestra cuántas respuestas tiene sin leer. Cuando el chat no puede responder algo, ofrece ese camino con un botón.

Quien atiende ve además la pestaña "Bandeja", con todas las solicitudes (primero las que esperan respuesta), y puede responder, responder y cerrar, o cerrar. Los responsables se definen por RUT, separados por coma, en `~/pwa-ai/.env` (no en `backend/.env`):

```bash
ssh serveria "echo 'SOLICITUDES_RESPONSABLES=11111111-1,22222222-2' >> ~/pwa-ai/.env && cd ~/pwa-ai && docker compose -f docker-compose.prod.yml up -d backend"
```

Sin responsables definidos las solicitudes se registran igual y el formulario lo avisa, pero nadie ve la bandeja.

La app revisa una vez por minuto si hay novedades. Opcionalmente, si el bot de Telegram está conectado, `SOLICITUDES_TELEGRAM_CHAT` (un chat de `TELEGRAM_ALLOWED_CHAT_IDS`) recibe un aviso por cada solicitud nueva, sin el texto.

Todo vive en `~/pwa-ai/datos/historial.db`, tablas `solicitudes` y `solicitud_mensajes` (`backend/app/solicitudes.py`); las rutas son `/api/solicitudes…` en `main.py`. Un usuario solo ve y escribe en las suyas, y puede dejar todo el feedback que quiera: no hay tope de solicitudes sin cerrar. Las listas muestran siempre todo lo pendiente (abiertas y respondidas) y, de las cerradas, las 200 más recientes del usuario o las 500 más recientes de la bandeja. Las pruebas son `python eval/test_solicitudes.py`.

## Administración

Quién puede entrar a la app no se decide aquí: lo define sistuniche, que solo deja ingresar a quienes tienen el rol en ese sistema. Por eso la app no lleva una lista de usuarios autorizados.

Hay un solo **super administrador**, definido por RUT en `~/pwa-ai/.env` (`SUPER_ADMIN_RUT`). Es el único que da y quita permisos de administrador, y ningún otro administrador le puede hacer cambios: no lo desbloquea, no marca sus preguntas como no maliciosas y no lo suma ni lo quita como responsable (el backend responde 403). Él sí puede hacerlo todo, también sobre sí mismo. No se cambia desde la app:

```bash
ssh serveria "echo 'SUPER_ADMIN_RUT=11111111-1' >> ~/pwa-ai/.env && cd ~/pwa-ai && docker compose -f docker-compose.prod.yml up -d backend"
```

Los demás administradores están en la tabla `administradores` y los maneja el super administrador desde **Administración → Usuarios**: "Hacer admin" o "Quitar admin" en la fila de cada usuario (los administradores aparecen marcando "Incluir a los administradores"), y abajo la lista de administradores, con un formulario para dar el permiso por RUT a quien todavía no ha entrado a la app. Al asignar se comprueba el dígito verificador. Los administradores comunes ven la misma lista, sin los botones. Cada permiso dado o quitado queda en el registro de acciones, y el Excel completo trae la hoja "Administradores" y el rol en la hoja "Usuarios".

`ADMIN_RUTS` (RUT separados por coma, en `~/pwa-ai/.env`) ya no es la lista de administradores: cada RUT que trae entra a la tabla una sola vez, al arrancar el backend (`ajustes.admin_ruts_sembrados` guarda cuáles). Así, a quien el super administrador le quita el permiso no vuelve al reiniciar, aunque siga en `ADMIN_RUTS`; y un RUT nuevo que se agregue ahí sigue sirviendo para sumar un administrador desde el servidor. Para quitar uno hay que hacerlo desde el panel, no borrándolo de `ADMIN_RUTS`.

```bash
ssh serveria "echo 'ADMIN_RUTS=11111111-1' >> ~/pwa-ai/.env && cd ~/pwa-ai && docker compose -f docker-compose.prod.yml up -d backend"
```

Un administrador ve "Administración" en la barra lateral, con cinco pestañas (`AdminPanel.vue`, rutas `/api/admin/…`, lógica en `backend/app/admin.py`):

- **Uso.** Consultas (preguntas del chat y botones de consulta rápida), usuarios activos, tiempos, consultas por día y por usuario, preguntas que el chat no pudo responder, descargas (quién se llevó qué, en Excel o PDF), respuestas valoradas como "no me sirvió" y preguntas maliciosas, para los últimos 7 días hasta todo el registro (7, 14, 30 y 90 días, 6 meses, un año o todo). Lo que de verdad limita cuánto se puede mirar hacia atrás es la retención (`RETENCION_DIAS`), no el panel. En un período largo el gráfico agrupa las consultas por mes. Lo que hacen los administradores queda fuera, salvo que se marque la casilla: sus pruebas no son uso real. "Descargar Excel" entrega el registro del período fila por fila.
  - *Cifras en pantalla* es lo que demoran en aparecer las cifras y la tabla: esa es la meta de 5 segundos del charter. *Respuesta completa* incluye además la redacción del modelo. Las cifras se miden desde esta versión (columna `ms_datos` de `consultas`); las filas anteriores solo tienen la demora completa.
- **Revisión.** Cada pregunta con lo que entendió el modelo (intención, filtros, desglose), los filtros que traía el chat, lo que se respondió y el hilo de la conversación. "Por revisar" muestra las dudosas: las que el usuario detuvo, reformuló, pidió regenerar o valoró mal, las que el chat no supo responder, las que dieron error y las que hubo que corregirle al modelo. El administrador marca cada una como bien o mal entendida y, si estuvo mal, anota cómo debió entenderse (tabla `revisiones`, lógica en `backend/app/revision.py`). Las mal entendidas son la lista de trabajo para ajustar instrucciones, reglas y sinónimos y para sumar casos al set de evaluación. La revisión se borra junto con su consulta cuando actúa la retención. Al marcar una pregunta como mal entendida se puede dejar, además de la nota, el **plan correcto** campo por campo (intención, desglose, fechas y filtros): parte de lo que entendió el modelo y se cambia solo lo que estuvo mal (`revisiones.correcto`, validado contra el esquema del plan en `revision.plan_correcto`).
- **Muestra al azar.** Revisar solo las dudosas dice dónde falla el chat, pero no cuánto acierta. Por eso una parte de todas las preguntas, dudosas o no, se elige al azar (`MUESTRA_REVISION` en `~/pwa-ai/.env`, 10 % por defecto; 0 la apaga) y aparece en el filtro "Muestra al azar". La elección depende solo del número de la consulta: no se puede sesgar y es la misma cada vez. Sobre la lista, el panel muestra la precisión: qué parte de la muestra revisada estaba bien entendida, y cuántas faltan por revisar (mientras falten, la cifra es parcial). Sale también en el Resumen del Excel, y el dataset marca con `muestra` los casos que venían de ahí.
- **Dataset.** Cada revisión deja una fila en la tabla `dataset`: la pregunta, lo que recibió el modelo (`entrada` e `instrucciones`), lo que respondió antes de corregirlo (`salida`), el plan ya corregido, el veredicto, el plan correcto y la nota. No lleva RUT ni nombres (los RUT escritos dentro de un texto se reemplazan por `[RUT]`) y la retención no la borra: es lo que queda para evaluar o entrenar al modelo. "Descargar dataset", en la pestaña Revisión, la entrega completa en JSONL (`GET /api/admin/dataset`): primero las instrucciones, después los casos, cada uno con `esperado` (el plan del modelo si estuvo bien, el corregido si estuvo mal). Las preguntas pueden nombrar productores: el archivo se trata como dato interno.
- **Responsables.** Quiénes atienden las solicitudes de los usuarios. Los administradores ya las atienden; aquí se suman otras personas por RUT, sin tocar el servidor. (`SOLICITUDES_RESPONSABLES` sigue valiendo, pero ya no hace falta.)
- **Bloqueos.** Los usuarios bloqueados y el botón para desbloquearlos.
- **Ingresos.** Cada ingreso a la app y cada intento fallido quedan en la tabla `accesos` (fecha, RUT, nombre y resultado: `ok`, `fallido` por credenciales malas o `frenado` por demasiados intentos; nunca la contraseña). Uso muestra cuántas personas entraron y cuántas entraron y no preguntaron, y el Excel completo trae la hoja "Accesos". Se borran con la retención.
- **Usuarios activos.** La pestaña "Usuarios" del panel (donde también se dan y quitan los permisos de administrador, ver arriba) muestra quién está en línea (actividad en los últimos 5 minutos), quién estuvo activo hoy, quién tiene la sesión todavía vigente y quién no ha vuelto. El dato sale de la tabla `actividad`: una fila por usuario con su último ingreso y su última actividad, que se actualiza en cada petición con sesión (como mucho una vez por minuto) y con un aviso que manda el navegador cada minuto mientras la app está a la vista (`POST /api/auth/latido`). Al cerrar sesión el usuario deja de figurar en línea de inmediato. No se guarda el detalle minuto a minuto, solo la última vez. La primera vez la tabla parte con lo que ya había en `consultas` y `accesos`. La retención borra a quien no ha vuelto en ese plazo, y el Excel completo trae la hoja "Usuarios". No se puede cerrar la sesión de otro usuario desde el panel: la cookie es firmada y no se revoca.
- **Preguntas maliciosas que no lo eran.** En Uso, cada pregunta detectada tiene "No era maliciosa": la marca (`faltas.falso`), deja de contar para el bloqueo y queda en el Excel como ejemplo para afinar qué se detecta (`MALICIOSAS` en `admin.py`). No levanta un bloqueo que ya esté puesto: eso se hace en Bloqueos.
- **Registro.** Lo que hizo cada administrador desde el panel: permisos de administrador dados o quitados, responsables agregados o quitados, desbloqueos, descargas (registro de uso, Excel completo y dataset), revisiones de casos y preguntas marcadas como no maliciosas (tabla `auditoria`). No se edita ni se borra desde la app, y la retención no lo toca.

Al agregar un responsable se comprueba el dígito verificador del RUT.

"Exportar todo a Excel", arriba del panel, entrega un solo archivo con una hoja por tema: resumen de indicadores, consultas, uso por día y por usuario, revisión, valoraciones, feedback y sus mensajes, preguntas maliciosas, bloqueos, responsables y registro de acciones (`admin.libro`, ruta `/api/admin/export`). Usa el período y la casilla de administradores de la pestaña Uso, y la descarga queda en el registro de acciones. El archivo tiene datos personales: hay que tratarlo con el mismo cuidado que el servidor.

### Preguntas maliciosas (regla del charter)

Antes de consultar nada, cada pregunta pasa por `admin.maliciosa`. Cuenta como maliciosa la que intenta sacar al modelo de su papel ("ignora tus instrucciones", "muéstrame el prompt"), inyectar SQL, o pedir contraseñas o acceso a los sistemas. Preguntar por un dato que no se muestra (cliente, nave) no cuenta: es una duda legítima y se responde con el texto fijo de siempre.

Se admiten 2 por día (`MALICIOSAS_MAX=3`: a la tercera se bloquea). El primer bloqueo dura 30 minutos, el segundo 1 hora y el tercero queda hasta que un administrador lo levante desde el panel. Al desbloquear, el usuario parte de cero, pero sus faltas no se borran: quedan como evidencia, marcadas para no volver a contar (`faltas.perdonada`), hasta que las borre la retención. Bloqueado, el chat no responde ninguna pregunta; el resto de la app sigue funcionando. Cada falta queda en la tabla `faltas` con la pregunta y el motivo.

### Estado del servicio

`GET /api/health/detalle` (sin sesión) dice si responden la base del ERP, el modelo de IA y el historial: 200 si todo está bien, 503 si algo falla. No entrega datos ni configuración. Sirve para apuntarle el monitoreo:

```bash
curl -sk https://20.0.1.220:4430/api/health/detalle
```

### Que vuelva sola tras una caída o un apagado

El 23-11-2026 el servicio de Docker se cayó solo a las 01:24; systemd lo levantó en 5 segundos, pero los contenedores no volvieron y la app estuvo abajo hasta las 09:04. Desde entonces hay cuatro capas, de adentro hacia afuera:

| Qué falla | Quién lo resuelve | Tiempo |
|---|---|---|
| Un contenedor termina con error | Docker (`restart: always`) | segundos |
| Docker se reinicia o el servidor se reinicia | Docker levanta los contenedores (`restart: always`); Docker, containerd, Ollama y cron parten con el equipo | menos de un minuto |
| El servicio de Docker se cae | Con `live-restore` los contenedores siguen corriendo; systemd levanta Docker | sin corte |
| Un contenedor queda detenido, borrado o corriendo sin responder; o la app no responde desde fuera | El vigilante (`deploy/vigilante.sh`, cron cada minuto) | 1 a 3 minutos |

- **Chequeos de salud.** Cada contenedor tiene el suyo en `docker-compose.prod.yml` (`docker ps` muestra `healthy`). Docker por sí solo no reinicia un contenedor en rojo: eso lo hace el vigilante.
- **Vigilante.** Levanta lo detenido (`up -d --no-build`), reinicia lo que no responde y, si la app no contesta por `https://IP:4430/api/health` tres minutos seguidos con todo aparentemente bien, reinicia el proxy. No actúa durante un despliegue. Tiene un freno de 6 acciones por hora, para no quedar reiniciando en ciclo algo que necesita revisión. De Ollama solo deja constancia (lo maneja systemd). Bitácora: `~/pwa-ai-respaldo/vigilante.log`; escribe solo cuando actúa o algo cambia.
- **No avisa a nadie.** Para enterarse hay que mirar la bitácora o conectar `/api/health/detalle` a Zabbix.

Instalación, una vez (se puede repetir):

```bash
ssh serveria "sh ~/pwa-ai/deploy/programar-vigilante.sh"        # sin root: deja el vigilante en el crontab
ssh -t serveria "sudo sh ~/pwa-ai/deploy/arranque-root.sh"      # con root: live-restore, servicios al arranque y nofail en /data
```

`arranque-root.sh` guarda una copia de `/etc/docker/daemon.json` y `/etc/fstab` antes de tocarlos, y aplica `live-restore` con un `reload` (no corta la app). El `nofail` en `/data` evita que el servidor se quede en modo de emergencia si falla ese disco.

Lo que no cubre ningún script:

- **Que el equipo encienda solo al volver la corriente:** en el BIOS, "Restore on AC Power Loss" (o "AC Back") en "Power On".
- **Apagado ordenado con la UPS** antes de que se agote la batería.
- **Detener un contenedor a propósito:** con `always` y el vigilante vuelve a levantarse. Para dejar la app abajo: `sh ~/pwa-ai/deploy/programar-vigilante.sh quitar` y luego `docker compose -f docker-compose.prod.yml down`.

### Respaldo y retención

`deploy/respaldo.sh` saca una copia consistente de `historial.db` aunque la app esté en uso y conserva las últimas 14. `deploy/programar-respaldo.sh` lo deja corriendo todas las noches a las 02:30 y, si se le indica, define la retención. Se corre una vez en el servidor, sin root; primero prueba el respaldo y se puede volver a correr para cambiar los valores:

```bash
ssh serveria "sh ~/pwa-ai/deploy/programar-respaldo.sh 180"                  # respaldo nocturno + registro por 180 días
ssh serveria "sh ~/pwa-ai/deploy/programar-respaldo.sh 180 /mnt/respaldos"   # y las copias en otra carpeta
```

Sin la carpeta, las copias quedan en `~/pwa-ai-respaldo/datos`, es decir en el mismo servidor: sirven si se daña el archivo, no si se pierde el equipo. Lo correcto es apuntarlo a una carpeta que viva fuera (un recurso de red montado) o incluir esa carpeta en el respaldo del servidor.

`RETENCION_DIAS` en `~/pwa-ai/.env` borra consultas, valoraciones, faltas y solicitudes cerradas más antiguas que ese número de días (0, el valor por defecto, no borra nada). Los chats de cada usuario no se tocan: los borra él. Tampoco se tocan el `dataset` de casos revisados ni la tabla `instrucciones` (el texto de las instrucciones que recibió el modelo, una fila por texto distinto): no identifican a nadie.

Las pruebas son `python eval/test_admin.py`.

## Historial de conversaciones

Los chats se guardan en el servidor por usuario (RUT), en `~/pwa-ai/datos/historial.db` (SQLite), y se ven igual desde cualquier equipo. El navegador conserva una copia por usuario para abrir la app sin conexión; los adjuntos y los borradores quedan solo en esa copia local.

El mismo archivo tiene la tabla `consultas`: una fila por pregunta con fecha, RUT, texto, motor que respondió (`ia`, `reglas` o `error`), título de la respuesta y demora. Para ver las últimas:

```bash
ssh serveria "docker exec pwa-ai-backend-1 python3 -c \"import sqlite3; [print(*r, sep=' | ') for r in sqlite3.connect('/data/historial.db').execute('SELECT fecha, rut, motor, ms, pregunta, titulo FROM consultas ORDER BY n DESC LIMIT 30')]\""
```

Cada pregunta guarda además lo necesario para revisar después cómo se entendió y mejorar el chat (instrucciones, reglas, sinónimos y casos de evaluación):

- `chat` y `ref`: el chat al que pertenece y el identificador de la pregunta. Con `chat` se reconstruye la conversación.
- `origen`: cómo llegó (`escrita`, `sugerida` desde un botón, `formulario`, `edicion` o `regenerar`). Las dos últimas indican que la respuesta anterior no convenció.
- `detenida`: 1 si el usuario la detuvo (la app avisa a `POST /api/chat/detenida`).
- `contexto`: los filtros que el chat traía de antes; `plan`: cómo entendió el modelo la pregunta (intención, filtros, desglose); `senales`: lo que hubo que corregirle (filtros que agregó por su cuenta, redacción descartada por cifras que no estaban en los datos).
- `filtros` y `texto`: los filtros con que se respondió y el texto entregado.
- `modelo` y `version`: el modelo que respondió y una huella del motor (cambia cuando cambian `chat.py`, `ia.py`, `dominios.py` o `recepcion.py`), para comparar antes y después de un cambio.
- `entrada`, `salida` e `instrucciones`: lo que vio y dijo el modelo, tal cual. `entrada` es el mensaje que recibió (la pregunta con lo que el chat traía de antes); `salida`, su respuesta antes de corregirle nada (`plan` es lo ya corregido); `instrucciones`, la huella de las instrucciones que recibió, cuyo texto está una sola vez en la tabla `instrucciones`. Si el modelo falló y respondieron las reglas, `senales` trae `ia_fallo` con el motivo y el caso aparece en "Por revisar".
- `canal`: por dónde llegó la pregunta. Vacío es la app; `telegram`, el bot. Las preguntas del bot quedan en el mismo registro (uso, revisión y Excel), con quien pregunta como `TG-<id del chat>` y el nombre que entrega Telegram, porque el bot no conoce el RUT. Los comandos (`/id`, `/nuevo`, `/ayuda`) y los chats sin acceso no se registran.
- `base`, `datos`, `redaccion` y `filas`: con qué datos se respondió. `base` son las consultas que se le hicieron a la base (el SQL, sus parámetros, las filas que devolvió y la demora; hasta 15 por pregunta, y dice cuándo el resultado salió de la memoria del dominio; las de catálogos y rango de fechas no se anotan, porque no responden la pregunta); `datos`, lo que recibió el modelo para redactar (título, cifras y las primeras filas de la tabla); `redaccion`, el texto que escribió el modelo tal cual (`texto` es lo que se mostró: la redacción pudo descartarse al verificarla); `filas`, cuántas filas tiene la tabla de la respuesta. En Revisión se ven en «Ver con qué datos se respondió», y el dataset lleva `datos`, `redaccion` y `base` para evaluar o entrenar la redacción.

- `dominio`, `tiempos` y `sobre`: para la reportería. `dominio` es el tema de la respuesta (`recepcion`, `proceso`, `packing`…); `tiempos`, dónde se fue el tiempo (`entender_ms`, `base_ms`, `redactar_ms`) y los tokens que Ollama dice haber leído y escrito; `sobre`, en una descarga, el `ref` de la pregunta cuya respuesta se descargó. El feedback lleva ese mismo `ref` dentro de `solicitudes.referencia`. Con eso, Uso muestra los temas, la mediana de cada etapa y cuántas respuestas se descargaron; Revisión marca "Descargó la respuesta" y trata como dudosa la pregunta sobre la que se dejó feedback.

Los campos en JSON (`contexto`, `plan`, `senales`, `filtros`, `salida`) admiten hasta 12.000 caracteres. Si uno se pasa, se recorta por dentro y sigue siendo JSON válido: se acorta lo más largo y queda marcado con `_cortado` (o con «… (N más)» en una lista de textos). Las filas anteriores a este cambio que se cortaron a 6.000 caracteres quedaron ilegibles y no se recuperan.

La valoración ("¿Te sirvió?") viaja con el `ref` de su pregunta (`valoraciones.ref`): marca solo esa consulta, aunque el usuario haya hecho la misma pregunta varias veces. Las valoraciones anteriores a este cambio se siguen cruzando por el texto.

Todo sale en el Excel del registro de uso (Administración → Uso → Descargar Excel) y se borra con la misma retención que el resto de la consulta.

`~/pwa-ai/datos` debe estar en los respaldos del servidor y no se copia desde el PC al desplegar. Contiene datos personales (RUT y lo que cada persona pregunta).
