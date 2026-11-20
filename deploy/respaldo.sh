#!/bin/sh
# Respaldo del historial de la app (chats, consultas, valoraciones, solicitudes y bloqueos).
#
# Saca una copia consistente del SQLite aunque la app esté en uso y la deja con fecha en la carpeta
# de destino, conservando las últimas 14. Se corre en el servidor:
#
#   sh ~/pwa-ai/deploy/respaldo.sh                 # deja la copia en ~/pwa-ai-respaldo/datos
#   sh ~/pwa-ai/deploy/respaldo.sh /mnt/respaldos  # o en otra carpeta (idealmente, fuera de este servidor)
#
# Para que corra todas las noches a las 02:30:  crontab -e  y agregar la línea
#   30 2 * * * sh $HOME/pwa-ai/deploy/respaldo.sh >> $HOME/pwa-ai-respaldo/respaldo.log 2>&1
#
# El archivo tiene datos personales (RUT, preguntas y solicitudes): la carpeta de destino debe tener
# el mismo cuidado que el servidor.
set -eu

DESTINO="${1:-$HOME/pwa-ai-respaldo/datos}"
CONTENEDOR="${CONTENEDOR:-pwa-ai-backend-1}"
CONSERVAR="${CONSERVAR:-14}"
ARCHIVO="historial-$(date +%Y%m%d-%H%M).db"

mkdir -p "$DESTINO"
docker exec "$CONTENEDOR" python3 -c "
import sqlite3
origen = sqlite3.connect('/data/historial.db')
copia = sqlite3.connect('/tmp/respaldo.db')
origen.backup(copia)
copia.close()
"
docker cp "$CONTENEDOR:/tmp/respaldo.db" "$DESTINO/$ARCHIVO"
docker exec "$CONTENEDOR" rm -f /tmp/respaldo.db
chmod 600 "$DESTINO/$ARCHIVO"

# Se conservan las más recientes
ls -1t "$DESTINO"/historial-*.db | tail -n +"$((CONSERVAR + 1))" | while read -r viejo; do rm -f -- "$viejo"; done

echo "$(date '+%Y-%m-%d %H:%M') respaldo listo: $DESTINO/$ARCHIVO ($(du -h "$DESTINO/$ARCHIVO" | cut -f1))"
