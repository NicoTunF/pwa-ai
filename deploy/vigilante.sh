#!/bin/sh
# Vigilante de la app: revisa cada minuto que esté arriba y levanta lo que se haya caído.
# Lo corre cron con el usuario que maneja la app (no necesita root); se instala una vez con
# deploy/programar-vigilante.sh.
#
# Qué cubre, además de lo que ya hacen Docker y systemd por su cuenta:
#   - un contenedor detenido o borrado (por ejemplo, tras una caída de Docker): lo vuelve a levantar;
#   - un contenedor que sigue corriendo pero no responde (chequeo de salud en "unhealthy"): lo reinicia;
#   - la app no responde desde fuera aunque los contenedores se vean bien: reinicia el proxy.
# Qué NO hace: reconstruir imágenes, tocar Ollama ni Docker (eso es de systemd, requiere root) ni avisar a nadie.
#
# Bitácora: ~/pwa-ai-respaldo/vigilante.log (solo escribe cuando actúa o cuando algo cambia de estado).
set -u

APP="${APP:-$HOME/pwa-ai}"
DIR="$HOME/pwa-ai-respaldo"
BITACORA="$DIR/vigilante.log"
ACCIONES="$DIR/vigilante.acciones"   # hora (epoch) de cada acción, para frenar un ciclo de reinicios
FALLAS="$DIR/vigilante.fallas"       # veces seguidas que la app no respondió desde fuera
AVISOS="$DIR/vigilante.avisos"       # problemas ya anotados, para no repetirlos cada minuto
MAX_POR_HORA="${MAX_POR_HORA:-6}"
SERVICIOS="backend frontend proxy"
PATH="/usr/local/bin:/usr/bin:/bin:$PATH"

mkdir -p "$DIR"
# Una sola copia a la vez
exec 9>"$DIR/vigilante.lock"
flock -n 9 || exit 0

anotar() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$BITACORA"; }

# Un problema que no se puede arreglar desde aquí se anota una vez, y otra cuando se resuelve
avisar() {  # avisar <clave> <mensaje>
    grep -qx "$1" "$AVISOS" 2>/dev/null && return 0
    echo "$1" >> "$AVISOS"
    anotar "$2"
}
resuelto() {  # resuelto <clave> <mensaje>
    grep -qx "$1" "$AVISOS" 2>/dev/null || return 0
    grep -vx "$1" "$AVISOS" > "$AVISOS.tmp" 2>/dev/null; mv "$AVISOS.tmp" "$AVISOS"
    anotar "$2"
}

# Freno: si ya se actuó muchas veces en la última hora, algo más serio pasa y reiniciar no lo arregla
puede_actuar() {
    ahora=$(date +%s)
    touch "$ACCIONES"
    awk -v d="$((ahora - 3600))" '$1 > d' "$ACCIONES" > "$ACCIONES.tmp" && mv "$ACCIONES.tmp" "$ACCIONES"
    if [ "$(wc -l < "$ACCIONES")" -ge "$MAX_POR_HORA" ]; then
        avisar freno "FRENO: $MAX_POR_HORA acciones en la última hora y la app sigue con problemas. No se reintenta más hasta que pase la hora: hay que revisarla a mano."
        return 1
    fi
    echo "$ahora" >> "$ACCIONES"
    return 0
}

# 1. Docker. Si no responde no hay nada que hacer desde aquí: lo levanta systemd (Restart=always)
if ! timeout 20 docker info > /dev/null 2>&1; then
    avisar docker "Docker no responde. Lo reinicia systemd; el vigilante espera."
    exit 0
fi
resuelto docker "Docker volvió a responder."

# 2. Un despliegue en curso recrea los contenedores a propósito: no se interviene
if pgrep -f 'docker[ -]compose.* (up|build)( |$)' > /dev/null 2>&1; then
    exit 0
fi

compose() { docker compose -f "$APP/docker-compose.prod.yml" --project-directory "$APP" "$@"; }

# 3. Contenedores: que existan, estén corriendo y su chequeo de salud no esté en rojo
faltan=""
enfermos=""
for s in $SERVICIOS; do
    id="$(compose ps -aq "$s" 2>/dev/null | head -n 1)"
    if [ -z "$id" ]; then
        faltan="$faltan $s"
        continue
    fi
    estado="$(docker inspect -f '{{.State.Status}}' "$id" 2>/dev/null)"
    salud="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$id" 2>/dev/null)"
    case "$estado" in
        running) [ "$salud" = "unhealthy" ] && enfermos="$enfermos $s" ;;
        restarting) ;;  # Docker ya lo está reintentando
        *) faltan="$faltan $s" ;;
    esac
done

if [ -n "$faltan" ]; then
    puede_actuar || exit 0
    anotar "Detenidos o sin crear:$faltan. Se levantan."
    if compose up -d --no-build >> "$BITACORA" 2>&1; then
        anotar "Levantados."
    else
        anotar "No se pudieron levantar (ver las líneas anteriores)."
    fi
    exit 0
fi

if [ -n "$enfermos" ]; then
    puede_actuar || exit 0
    anotar "Corriendo pero sin responder:$enfermos. Se reinician."
    # shellcheck disable=SC2086
    compose restart $enfermos >> "$BITACORA" 2>&1 || anotar "No se pudieron reiniciar."
    exit 0
fi

# 4. De punta a punta: la app responde por la misma puerta que usan los usuarios.
#    Se entra por la IP (sin nombre), igual que ellos: así el proxy entrega su certificado por defecto
SITIO="$(grep -s '^SITE_HOST=' "$APP/.env" | tail -n 1 | cut -d= -f2-)"
URL="${URL:-https://${SITIO:-20.0.1.220}:4430/api/health}"
codigo="$(curl -sk --max-time 10 -o /dev/null -w '%{http_code}' "$URL" 2>/dev/null)"
if [ "$codigo" = "200" ]; then
    rm -f "$FALLAS"
    resuelto puerta "La app volvió a responder en $URL."
    resuelto freno "Fin del freno: la app responde."
else
    n=$(( $(cat "$FALLAS" 2>/dev/null || echo 0) + 1 ))
    echo "$n" > "$FALLAS"
    # Tres minutos seguidos: un reinicio del backend o un despliegue no alcanzan a durar tanto
    if [ "$n" -ge 3 ]; then
        puede_actuar || exit 0
        avisar puerta "La app no responde en $URL (código ${codigo:-sin respuesta}) y los contenedores se ven bien."
        anotar "Se reinicia el proxy."
        compose restart proxy >> "$BITACORA" 2>&1 || anotar "No se pudo reiniciar el proxy."
        rm -f "$FALLAS"
    fi
fi

# 5. El modelo de IA (Ollama corre fuera de Docker, como servicio del sistema): solo se deja constancia.
#    Sin modelo la app sigue respondiendo por reglas.
if curl -s --max-time 8 -o /dev/null http://localhost:11434/api/version 2>/dev/null; then
    resuelto ollama "Ollama volvió a responder."
else
    avisar ollama "Ollama no responde. Lo reinicia systemd si se cayó; si quedó pegado: sudo systemctl restart ollama."
fi

# La bitácora no crece sin límite
if [ -f "$BITACORA" ] && [ "$(wc -l < "$BITACORA")" -gt 5000 ]; then
    tail -n 2000 "$BITACORA" > "$BITACORA.tmp" && mv "$BITACORA.tmp" "$BITACORA"
fi
exit 0
