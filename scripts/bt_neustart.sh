#!/bin/bash
# Studio: BT-Maus/-Tastatur tot -> Bluetooth neu starten
t=/mnt/c/Users/Public/bolla_bt_neustart.ps1
cp "$(dirname "$(readlink -f "$0")")/bt_neustart.ps1" "$t"
cd /mnt/c && timeout 120 /mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -ExecutionPolicy Bypass -File 'C:\Users\Public\bolla_bt_neustart.ps1'
rm -f "$t"
