#!/bin/sh
# Ajustes del sistema para que el servidor y la app vuelvan solos tras una caída o un apagado.
# Requiere root. Se corre UNA vez en el servidor (se puede repetir: no duplica nada):
#
#   sudo sh ~/pwa-ai/deploy/arranque-root.sh
#
# Qué hace:
#   1. Deja Docker, containerd, Ollama y cron habilitados para partir con el equipo.
#   2. Activa "live-restore" en Docker: si el servicio de Docker se cae o se reinicia, los contenedores
#      siguen corriendo en vez de detenerse (es lo que pasó el 23-11-2026). Se aplica con un "reload":
#      no reinicia Docker ni corta la app.
#   3. Marca el disco /data como "nofail" en /etc/fstab: si ese disco falla, el servidor parte igual
#      (sin eso se queda esperando en modo de emergencia y no levanta nada).
# Antes de cada cambio guarda una copia del archivo, con la fecha.
#
# Qué NO puede hacer un script: que el equipo encienda solo cuando vuelve la corriente. Eso es del BIOS
# ("Restore on AC Power Loss" → "Power On"), ver DEPLOY.md.
set -eu

[ "$(id -u)" = "0" ] || { echo "Hay que correrlo con sudo." >&2; exit 1; }
FECHA="$(date +%Y%m%d-%H%M%S)"

echo "1. Servicios habilitados al arranque…"
for u in containerd docker ollama cron; do
    if systemctl list-unit-files "$u.service" > /dev/null 2>&1 && systemctl cat "$u" > /dev/null 2>&1; then
        systemctl enable "$u" > /dev/null 2>&1 || true
        echo "   $u: $(systemctl is-enabled "$u" 2>/dev/null), $(systemctl is-active "$u" 2>/dev/null)"
    fi
done

echo "2. Docker: live-restore…"
DAEMON=/etc/docker/daemon.json
[ -f "$DAEMON" ] || echo '{}' > "$DAEMON"
if python3 - "$DAEMON" <<'EOF'
import json, sys
ruta = sys.argv[1]
datos = json.load(open(ruta))
sys.exit(0 if datos.get("live-restore") is True else 1)
EOF
then
    echo "   Ya estaba activo."
else
    cp -p "$DAEMON" "$DAEMON.$FECHA.bak"
    python3 - "$DAEMON" <<'EOF'
import json, sys
ruta = sys.argv[1]
datos = json.load(open(ruta))
datos["live-restore"] = True
open(ruta, "w").write(json.dumps(datos, indent=4) + "\n")
EOF
    systemctl reload docker
    echo "   Activado (copia anterior: $DAEMON.$FECHA.bak)."
fi
echo "   Docker dice: live-restore=$(docker info --format '{{.LiveRestoreEnabled}}')"

echo "3. Disco /data: nofail…"
if ! grep -Eq '^[^#]+[[:space:]]/data[[:space:]]' /etc/fstab; then
    echo "   /data no está en /etc/fstab: nada que hacer."
elif grep -E '^[^#]+[[:space:]]/data[[:space:]]' /etc/fstab | grep -q nofail; then
    echo "   Ya estaba."
else
    cp -p /etc/fstab "/etc/fstab.$FECHA.bak"
    # Solo la línea de /data: se agrega nofail (y un plazo corto) a sus opciones, el cuarto campo
    awk '$1 !~ /^#/ && $2 == "/data" { $4 = $4 ",nofail,x-systemd.device-timeout=30s" } { print }' \
        "/etc/fstab.$FECHA.bak" > /etc/fstab.nuevo
    if findmnt --verify --tab-file /etc/fstab.nuevo > /dev/null 2>&1; then
        cat /etc/fstab.nuevo > /etc/fstab
        rm -f /etc/fstab.nuevo
        systemctl daemon-reload
        echo "   Agregado (copia anterior: /etc/fstab.$FECHA.bak)."
    else
        rm -f /etc/fstab.nuevo
        echo "   No se cambió: el archivo resultante no pasó la verificación. /etc/fstab quedó como estaba." >&2
    fi
fi
grep -E '^[^#]+[[:space:]]/data[[:space:]]' /etc/fstab | sed 's/^/   /' || true

echo
echo "Listo. Falta lo que solo se hace en el equipo: en el BIOS, que encienda solo al volver la corriente."
