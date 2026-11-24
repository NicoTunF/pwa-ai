#!/bin/sh
# Deja programado el vigilante de la app (deploy/vigilante.sh): corre cada minuto y levanta lo caído.
# Se corre UNA vez en el servidor, con el usuario que maneja la app (no necesita root):
#
#   sh ~/pwa-ai/deploy/programar-vigilante.sh           # lo programa
#   sh ~/pwa-ai/deploy/programar-vigilante.sh quitar    # lo saca del crontab
#
# Se puede correr de nuevo: reemplaza su línea y conserva las demás tareas del crontab.
set -eu

APP="${APP:-$HOME/pwa-ai}"
[ -f "$APP/deploy/vigilante.sh" ] || { echo "No encuentro $APP/deploy/vigilante.sh" >&2; exit 1; }
mkdir -p "$HOME/pwa-ai-respaldo"

CRON="$(mktemp)"
crontab -l 2>/dev/null | grep -v 'pwa-ai/deploy/vigilante.sh' > "$CRON" || true
if [ "${1:-}" = "quitar" ]; then
    crontab "$CRON"
    rm -f "$CRON"
    echo "Vigilante quitado del crontab."
    exit 0
fi

echo "1. Probando el vigilante una vez…"
sh "$APP/deploy/vigilante.sh"
echo "   Sin errores. Bitácora: $HOME/pwa-ai-respaldo/vigilante.log"

echo "2. Programándolo cada minuto…"
echo "* * * * * sh $APP/deploy/vigilante.sh > /dev/null 2>&1" >> "$CRON"
crontab "$CRON"
rm -f "$CRON"
crontab -l | grep 'vigilante.sh'
echo
echo "Listo."
