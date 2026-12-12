#!/bin/bash
# MC-Server Watchdog — killt + restart wenn er amok läuft
# Trigger:
#   - RSS > 1.5 GB (normal ohne Whisper: < 500 MB)
#   - Log wächst > 500 KB pro Minute (Error-Spam-Loop)
# Läuft alle 2 Min via Cron

LOG=/home/bolla/workspace/logs/mission_control_api.log
WATCHDOG_LOG=/home/bolla/workspace/logs/mc_watchdog.log
STATE_SIZE=/tmp/mc_watchdog.lastsize
STATE_TIME=/tmp/mc_watchdog.lasttime

log_w() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >> "$WATCHDOG_LOG"; }

# --- Prozess-Inventur + Doppelstart-Guard (2026-06-16) ---
# Seit SO_REUSEPORT aus dem Server raus ist, kann nur EIN Prozess Port 18790
# binden. Falls durch einen Reboot-Race (@reboot vs. Watchdog) dennoch mehrere
# mission_control_api.py-Prozesse existieren, behalten wir den echten Port-Inhaber
# und killen die überzähligen — verhindert Kernel-Round-Robin → "Failed to fetch".
mapfile -t PIDS < <(pgrep -f "^python3 /home/bolla/workspace/scripts/mission_control_api.py")
LISTENER=$(ss -tlnp 2>/dev/null | grep ':18790 ' | grep -oP 'pid=\K[0-9]+' | head -1)

# Fall A: gar kein Prozess → neu starten
if [ "${#PIDS[@]}" -eq 0 ]; then
    log_w "MC-Server läuft nicht — starte neu"
    nohup /home/bolla/workspace/scripts/start_mc_server.sh >> "$LOG" 2>&1 &
    exit 0
fi

# Fall B: Prozess(e) da, aber keiner lauscht auf 18790 (alle hängend) → kill+restart
if [ -z "$LISTENER" ]; then
    log_w "MC-Prozesse vorhanden (${PIDS[*]}) aber kein Listener auf 18790 — kill+restart"
    kill -9 "${PIDS[@]}" 2>/dev/null
    sleep 2
    nohup /home/bolla/workspace/scripts/start_mc_server.sh >> "$LOG" 2>&1 &
    exit 0
fi

# Fall C: Doppelstart — Listener behalten, überzählige killen
if [ "${#PIDS[@]}" -gt 1 ]; then
    log_w "Doppelstart erkannt: ${#PIDS[@]} Prozesse (${PIDS[*]}), behalte Listener $LISTENER"
    for p in "${PIDS[@]}"; do
        if [ "$p" != "$LISTENER" ]; then
            kill -9 "$p" 2>/dev/null
            log_w "  ueberzaehligen Prozess $p gekillt"
        fi
    done
fi

# Ab hier genau ein gesunder Listener — den fuer die Amok-Checks verwenden.
PID="$LISTENER"

# RSS-Check (KB)
RSS=$(ps -p "$PID" -o rss= 2>/dev/null | awk '{print $1}')
RSS_MB=$((RSS / 1024))

# Log-Wachstum (Bytes)
CUR_SIZE=$(stat -c %s "$LOG" 2>/dev/null || echo 0)
CUR_TIME=$(date +%s)
PREV_SIZE=$(cat "$STATE_SIZE" 2>/dev/null || echo 0)
PREV_TIME=$(cat "$STATE_TIME" 2>/dev/null || echo $CUR_TIME)
echo "$CUR_SIZE" > "$STATE_SIZE"
echo "$CUR_TIME" > "$STATE_TIME"

GROWTH=$((CUR_SIZE - PREV_SIZE))
ELAPSED=$((CUR_TIME - PREV_TIME))
[ "$ELAPSED" -lt 1 ] && ELAPSED=1
GROWTH_PER_MIN=$((GROWTH * 60 / ELAPSED))

AMOK=0
REASON=""
# Normal-Footprint ohne Whisper: < 500 MB. Ab 1.5 GB als Amok werten.
if [ "$RSS_MB" -gt 1500 ]; then
    AMOK=1; REASON="RSS=${RSS_MB}MB > 1.5GB"
fi
# Log-Wachstum ist der bessere Amok-Indikator (Endlos-Retry-Loops spammen Log)
if [ "$GROWTH_PER_MIN" -gt 524288 ]; then  # 512 KB/Min
    AMOK=1; REASON="${REASON} Log-Wachstum=${GROWTH_PER_MIN}B/min > 512KB/min"
fi

if [ "$AMOK" = "1" ]; then
    log_w "AMOK erkannt (PID $PID, $REASON) — kill+restart"
    kill -9 "$PID" 2>/dev/null
    sleep 2
    # Falls Log > 5 MB ist, archivieren
    if [ -f "$LOG" ] && [ $(stat -c %s "$LOG") -gt 5242880 ]; then
        mv "$LOG" "${LOG}.amok-$(date +%Y%m%d-%H%M)"
        touch "$LOG"
        log_w "Log archiviert (war > 5 MB)"
    fi
    nohup /home/bolla/workspace/scripts/start_mc_server.sh >> "$LOG" 2>&1 &
    log_w "MC neu gestartet"
fi
