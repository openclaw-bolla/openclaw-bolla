#!/usr/bin/env python3
"""Wächter: Antwort von KAI Europe auf die Echtheitsanfrage (Santoku 18 cm TDM-1702, gesendet 15.12.2026 ~11:10).
Meldet per mc_meldung (-> MP-Jobs + WhatsApp): (a) Antwort von kai-europe / kai-group / kai-germany, (b) Bounce (Mail nicht zugestellt),
(c) einmalig Mo 21.12. 09:00 'noch keine Antwort' (Tel. +49 212 232380). Cron-Zeile '# kaiwatch' nach Antwort entfernen."""
import json, sys, datetime as dt, urllib.request, urllib.parse
from pathlib import Path
sys.path.insert(0, "/home/bolla/workspace/scripts")
from outlook_oauth2 import refresh_access_token
from job_status import mc_meldung
STATE = Path("/home/bolla/workspace/config/kai_watch_state.json")
SINCE = "2026-12-15T10:00:00Z"
st = json.loads(STATE.read_text()) if STATE.exists() else {"gemeldet": [], "erinnert": False}
def get(u, tok): return json.loads(urllib.request.urlopen(urllib.request.Request(u, headers={"Authorization": f"Bearer {tok}"}), timeout=30).read())
tok = refresh_access_token()
q = urllib.parse.quote(f"receivedDateTime ge {SINCE}")
url = f"https://graph.microsoft.com/v1.0/me/messages?$filter={q}&$select=id,subject,from,receivedDateTime,bodyPreview&$top=100&$orderby=receivedDateTime desc".replace(" ", "%20")
msgs = get(url, tok).get("value", [])
neu = 0
for m in msgs:
    if m["id"] in st["gemeldet"]: continue
    frm = (m.get("from") or {}).get("emailAddress", {}).get("address", "").lower()
    subj = m.get("subject") or ""
    blob = (frm + " " + subj + " " + (m.get("bodyPreview") or "")).lower()
    if frm.startswith("postmaster@") and "tdm-1702" in blob:
        mc_meldung("kai-antwort", "⚠️ Kai-Mail nicht zugestellt", f"Die Echtheitsanfrage an Kai Europe ist nicht angekommen ({subj[:80]}). Bitte mit Bolla besprechen."); 
    elif any(k in frm for k in ("kai-europe", "kai-group", "kai-germany", "kaiusa")) or ("tdm-1702" in blob and "ernstmandel" not in frm and not frm.startswith("postmaster@")):
        mc_meldung("kai-antwort", "Kai hat geantwortet", f"Neue Mail von {frm}: „{subj[:90]}“ – Echtheitsanfrage Santoku. Bitte lesen und mit Bolla besprechen.")
    else: continue
    st["gemeldet"].append(m["id"]); neu += 1
now = dt.datetime.now()
if not st["gemeldet"] and not st["erinnert"] and now >= dt.datetime(2026, 12, 21, 9, 0):
    mc_meldung("kai-antwort", "Kai: noch keine Antwort", "Seit 15.12. keine Antwort von Kai Europe zur Echtheitsanfrage. Optional anrufen: +49 212 232380 (Mo–Do 8–16:30).")
    st["erinnert"] = True
STATE.write_text(json.dumps(st))
print(now.strftime("%d.%m. %H:%M"), "geprüft:", len(msgs), "neu:", neu)
