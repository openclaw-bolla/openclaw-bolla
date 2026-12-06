#!/usr/bin/env python3
"""
E-Scooter Preisalarm: ePowerFun ePF-2 PRO 653W + 490W (jeweils Wechselakku)
Liest den Preis von der Herstellerseite, speichert den Verlauf und meldet
per Telegram NUR bei neuem Tiefstpreis (und einmalig, wenn das Auslesen 3x
hintereinander scheitert).
Cron: 0 8 * * 1,3,5 python3 /home/bolla/workspace/scripts/scooter_preisalarm.py >> /home/bolla/workspace/logs/scooter_preisalarm.log 2>&1
"""

import json
import re
import requests
from datetime import datetime
from pathlib import Path

PRODUKTE = {
    "653W": "https://epowerfun.de/ePF-2-PRO-653W-Wechselakku/112005",
    "490W": "https://epowerfun.de/ePF-2-PRO-490W-Wechselakku/112004",
}
HEISE = {
    "653W": "https://preisvergleich.heise.de/epowerfun-epf-2-pro-653-wechselakku-elektro-roller-112005-a3664337.html",
    "490W": "https://preisvergleich.heise.de/epowerfun-epf-2-pro-490-wechselakku-elektro-roller-112004-a3664353.html",
}
STATE = Path("/home/bolla/workspace/data/scooter_preisalarm.json")
cfg = json.loads(Path("/home/bolla/workspace/config/telegram_bot.json").read_text())


def telegram(text):
    import sys; sys.path.insert(0, "/home/bolla/workspace/scripts"); from job_status import mc_meldung  # Chris 03.11.2026: kein Telegram mehr
    return mc_meldung('scooter-preisalarm', 'E-Scooter: Preisalarm', text)
    requests.post(
        f"https://api.telegram.org/bot{cfg['bot_token']}/sendMessage",
        data={"chat_id": cfg["chris_id"], "text": text}, timeout=20)


def hole_preis(url):
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    m = re.search(r'itemprop="price"\s+content="([\d.,]+)"', r.text)
    if not m:
        raise ValueError("Preisfeld nicht gefunden")
    return float(m.group(1).replace(",", "."))


def hole_heise(url):
    """Alle Angebote (Händler, Preis) vom heise-Preisvergleich (idealo/Geizhals blocken Bots)."""
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    t = r.text
    out = []
    for m in re.finditer(r"price: '([\d.]+)',\s*merchant: '([^']+)'", t):
        h = m.group(2).encode().decode("unicode_escape")
        out.append((h, float(m.group(1))))
    if not out:
        raise ValueError("keine heise-Angebote gefunden")
    return sorted(out, key=lambda x: x[1])


alle = json.loads(STATE.read_text()) if STATE.exists() else {}
if "verlauf" in alle:  # altes Format (nur 653W) -> migrieren
    alle = {"653W": alle}
jetzt = datetime.now().strftime("%Y-%m-%d %H:%M")

for name, url in PRODUKTE.items():
    state = alle.setdefault(name, {"verlauf": [], "tiefstpreis": None, "fehler": 0})
    try:
        preis = hole_preis(url)
    except Exception as e:
        state["fehler"] += 1
        print(f"{jetzt} {name} FEHLER ({state['fehler']}x): {e}")
        if state["fehler"] == 3:
            telegram(f"⚠️ Scooter-Preisalarm ({name}): Preis konnte 3x nacheinander nicht gelesen werden (Seite geändert?). Bolla muss nachsehen.")
        continue
    state["fehler"] = 0
    alt = state["tiefstpreis"]
    state["verlauf"].append({"zeit": jetzt, "preis": preis})
    print(f"{jetzt} {name} Preis {preis:.2f} € (bisheriger Tiefstpreis: {alt})")
    if alt is None:
        state["tiefstpreis"] = preis  # Startwert, keine Meldung
    elif preis < alt:
        state["tiefstpreis"] = preis
        telegram(f"🛴 Neuer Tiefstpreis: ePF-2 PRO {name} (Wechselakku) jetzt {preis:.2f} € (vorher {alt:.2f} €)\n{url}")

# Marktvergleich (heise): günstigstes Angebot irgendeines Händlers, eigene Tiefstpreis-Reihe
for name, url in HEISE.items():
    key = name + "-markt"
    state = alle.setdefault(key, {"verlauf": [], "tiefstpreis": None, "fehler": 0})
    try:
        angebote = hole_heise(url)
    except Exception as e:
        state["fehler"] += 1
        print(f"{jetzt} {key} FEHLER ({state['fehler']}x): {e}")
        continue
    state["fehler"] = 0
    haendler, preis = angebote[0]
    alt = state["tiefstpreis"]
    state["verlauf"].append({"zeit": jetzt, "preis": preis, "haendler": haendler})
    print(f"{jetzt} {key} günstigster Händler {haendler} {preis:.2f} € | alle: {angebote} (Tiefstpreis: {alt})")
    if alt is None:
        state["tiefstpreis"] = preis
    elif preis < alt:
        state["tiefstpreis"] = preis
        telegram(f"🛴 Marktvergleich: ePF-2 PRO {name} günstigstes Angebot jetzt {preis:.2f} € bei {haendler} (vorher {alt:.2f} €) — Drittanbieter, Versand/Garantie prüfen\n{url}")

STATE.write_text(json.dumps(alle, ensure_ascii=False, indent=1))
