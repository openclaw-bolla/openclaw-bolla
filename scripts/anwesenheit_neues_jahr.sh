#!/bin/bash
# Renis Anwesenheitszeiten fuers neue Jahr: anwesenheit_neues_jahr.sh <Vorjahr.xlsx> <Jahr> [Ziel.xlsx]
# Ueberschreibt nichts. PDF zur Sichtkontrolle: <Arbeitsordner>/a.pdf
set -euo pipefail
src=$1; jahr=$2; ziel=${3:-"$(dirname "$1")/Anwesenheitszeiten $2.xlsx"}
[ -e "$ziel" ] && { echo "Ziel existiert schon: $ziel"; exit 1; }
PS=/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe
W=$(wslpath -u "$($PS -NoProfile -c '$env:TEMP' | tr -d '\r')")/anwesenheit_$jahr
mkdir -p "$W"; cp "$src" "$W/a.xlsx"
printf '\xef\xbb\xbf' | cat - "$(dirname "$(readlink -f "$0")")/anwesenheit_neues_jahr.ps1" > "$W/h.ps1"
$PS -NoProfile -ExecutionPolicy Bypass -File "$(wslpath -w "$W/h.ps1")" -Jahr "$jahr"
cp "$W/a.xlsx" "$ziel"
echo "FERTIG: $ziel"; echo "PDF: $W/a.pdf"
