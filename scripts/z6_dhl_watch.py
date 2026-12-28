#!/usr/bin/env python3
"""Verfolgt die z6-Rücksendung bei DHL (Label 28.12.2026, RMAAAD8691) und meldet Änderungen in MP-Jobs.
Cron-Marke '# z6dhl'; entfernt sich selbst, sobald zugestellt + 5 Tage vergangen sind (dann Erinnerung ans Ersatzgerät)."""
import json, sys, subprocess, datetime as dt, urllib.request
from pathlib import Path
sys.path.insert(0, "/home/bolla/workspace/scripts")
from job_status import mc_meldung
W = Path("/home/bolla/workspace"); NR = "00340434812617014871"
STATE = W / "config/z6_dhl_watch_state.json"; PUNKTE = W / "data/offene_punkte.json"
JOB, TITEL = "z6-dhl", "z6-Rücksendung (DHL)"
now = dt.datetime.now()
st = json.loads(STATE.read_text()) if STATE.exists() else {}
def save(): STATE.write_text(json.dumps(st, ensure_ascii=False))
try:
    r = urllib.request.Request(f"https://www.dhl.de/int-verfolgen/data/search?piececode={NR}&language=de", headers={"User-Agent": "Mozilla/5.0"})
    det = json.load(urllib.request.urlopen(r, timeout=30))["sendungen"][0]["sendungsdetails"]
    v = det["sendungsverlauf"]; fort = int(v.get("fortschritt") or 0); text = v["status"].strip()
    zu = bool(det.get("istZugestellt")); st["fehler"] = 0
except Exception as e:
    st["fehler"] = st.get("fehler", 0) + 1
    if st["fehler"] == 6: mc_meldung(JOB, TITEL, f"⚠️ DHL-Abfrage klappt seit 6 Versuchen nicht ({type(e).__name__}). Sendung {NR} von Hand prüfen.")
    save(); print(now, "Fehler", repr(e)); sys.exit(0)
# DHL zählt "Einlieferung in Filiale" noch als Stufe 1
abgegeben = fort > 1 or zu or "einlieferung" in text.lower()
if abgegeben and not st.get("unterwegs"):
    d = json.loads(PUNKTE.read_text())
    for x in d:
        if x.get("id") == "p_z6_scharnier_reklamation": x["erledigt"] = True
    PUNKTE.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    st["unterwegs"] = now.isoformat(timespec="minutes")
if zu and not st.get("zugestellt"):
    st["zugestellt"] = now.isoformat(timespec="minutes")
    mc_meldung(JOB, TITEL, f"✅ Zugestellt. Ersatz-z6 soll laut Alloccaz innerhalb von 2 Werktagen rausgehen. DHL: {text}")
elif text != st.get("text") and fort > 1 and not zu:
    mc_meldung(JOB, TITEL, f"✅ Unterwegs ({fort}/5): {text}")
if not abgegeben and not st.get("unterwegs") and not st.get("erinnert") and now >= dt.datetime(2026, 12, 30, 9, 0):
    mc_meldung(JOB, "z6-Paket heute abgeben", f"DHL hat das Paket noch nicht erfasst. Heute (30.12.) ist der letzte Tag zum Absenden. Schon abgegeben? Dann nur den Beleg aufheben. Sendung {NR}.")
    st["erinnert"] = True
if st.get("zugestellt") and now - dt.datetime.fromisoformat(st["zugestellt"]) > dt.timedelta(days=5):
    mc_meldung(JOB, "Ersatz-z6: schon da?", "Das alte z6 ist seit 5 Tagen zugestellt. Falls noch kein Ersatz oder keine Versandmail da ist: refurbed 0800/700 12 10, RMAAAD8691. Sonst „z6“ sagen, dann richten wir es ein.")
    c = subprocess.run(["crontab", "-l"], capture_output=True, text=True, check=True).stdout
    subprocess.run(["crontab", "-"], input="".join(l for l in c.splitlines(True) if "# z6dhl" not in l), text=True, check=True)
st["text"] = text; save()
print(now.strftime("%d.%m. %H:%M"), f"{fort}/5", "zugestellt" if zu else "", text)
