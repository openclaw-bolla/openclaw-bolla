#!/bin/bash
# Aufruf: screenshots_aufraeumen.sh [Tage]
t=/mnt/c/Users/Public/bolla_screenshots.ps1
cp "$(dirname "$(readlink -f "$0")")/screenshots_aufraeumen.ps1" "$t" || exit 1
cd /mnt/c && timeout 900 /mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -ExecutionPolicy Bypass -File 'C:\Users\Public\bolla_screenshots.ps1' -Tage "${1:-7}"
r=$?; rm -f "$t"; exit $r
