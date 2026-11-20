#!/bin/sh
# Deja programado el respaldo nocturno del historial y, si se indica, la retención del registro.
# Se corre UNA vez en el servidor, con el usuario que maneja la app (no necesita root):
#
#   sh ~/pwa-ai/deploy/programar-respaldo.sh                     # solo programa el respaldo (02:30, todas las noches)
#   sh ~/pwa-ai/deploy/programar-respaldo.sh 180                 # además: el registro se conserva 180 días
#   sh ~/pwa-ai/deploy/programar-respaldo.sh 180 /mnt/respaldos  # y las copias quedan en esa carpeta
#
# Qué hace, en orden:
#   1. Saca un respaldo ahora mismo, para comprobar que funciona antes de programarlo.
#   2. Agrega la línea al crontab del usuario (si ya estaba, la reemplaza: se puede correr de nuevo).
#   3. Con el primer argumento, deja RETENCION_DIAS en ~/pwa-ai/.env y reinicia solo el backend
#      (unos segundos sin chat). Sin argumento, la retención no se toca.
#
# La retención borra consultas, valoraciones, faltas y solicitudes cerradas más antiguas que esos días.
# No borra los chats de cada usuario ni el registro de acciones de los administradores.
# Las copias tienen datos personales: si la carpeta de destino está en otro equipo, que tenga el mismo cuidado.
set -eu

APP="${APP:-$HOME/pwa-ai}"
DIAS="${1:-}"
DESTINO="${2:-$HOME/pwa-ai-respaldo/datos}"
BITACORA="$HOME/pwa-ai-respaldo/respaldo.log"
HORA="${HORA:-30 2}"   # minuto y hora de cron

if [ -n "$DIAS" ] && ! echo "$DIAS" | grep -Eq '^[0-9]+$'; then
    echo "La retención debe ser un número de días (por ejemplo 180), no «$DIAS»." >&2
    exit 1
fi
[ -f "$APP/deploy/respaldo.sh" ] || { echo "No encuentro $APP/deploy/respaldo.sh" >&2; exit 1; }
mkdir -p "$HOME/pwa-ai-respaldo" "$DESTINO"

echo "1. Probando el respaldo…"
sh "$APP/deploy/respaldo.sh" "$DESTINO"

echo "2. Programando el respaldo nocturno…"
LINEA="$HORA * * * sh $APP/deploy/respaldo.sh $DESTINO >> $BITACORA 2>&1"
# Se arma primero en un archivo: las demás tareas del crontab se conservan tal como están
CRON="$(mktemp)"
crontab -l 2>/dev/null | grep -v 'pwa-ai/deploy/respaldo.sh' > "$CRON" || true
echo "$LINEA" >> "$CRON"
crontab "$CRON"
rm -f "$CRON"
crontab -l | grep 'respaldo.sh'

if [ -n "$DIAS" ]; then
    echo "3. Retención: $DIAS días…"
    ENV="$APP/.env"
    touch "$ENV"
    TMP="$(mktemp)"
    grep -v '^RETENCION_DIAS=' "$ENV" > "$TMP" || true
    echo "RETENCION_DIAS=$DIAS" >> "$TMP"
    cat "$TMP" > "$ENV"   # se reescribe el contenido: el archivo conserva sus permisos
    rm -f "$TMP"
    ( cd "$APP" && docker compose -f docker-compose.prod.yml up -d backend )
    echo "   Aplicada. La primera limpieza corre al iniciar el backend y después cada 45 minutos."
else
    echo "3. Retención: sin cambios (no se indicó un número de días)."
fi

echo
echo "Listo. Las copias quedan en $DESTINO y la bitácora en $BITACORA."
