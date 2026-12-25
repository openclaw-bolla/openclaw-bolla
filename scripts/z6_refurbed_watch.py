#!/usr/bin/env python3
"""Wächter: Antwort von refurbed/Alloccaz auf die Reklamationsmail zum Z Flip6 (Bestellung #21460902, Mail 12.12.2026).
Sucht in ernstmandel@outlook.de (alle Ordner inkl. Spam) nach Mails seit 12.12. 19:00 mit refurbed/Alloccaz/Recommerce/21460902.
Treffer -> MP-Jobs-Meldung (Aktion) und Ende. Ohne Antwort bis Di 15.12. 09:00 -> einmalige Erinnerung (anrufen 0800/700 12 10).
Cron: 5,35 7-21 * * * ; nach Treffer/Erledigung Cron-Zeile '# z6watch' entfernen."""
import json, sys, datetime as dt, urllib.request, urllib.parse
from pathlib import Path
sys.path.insert(0, "/home/bolla/workspace/scripts")
from outlook_oauth2 import refresh_access_token
from job_status import mc_meldung

STATE = Path("/home/bolla/workspace/config/z6_refurbed_watch_state.json")
SINCE = "2026-12-15T08:55:00Z"   # Mail ging 12.12. ~19:30 MEZ raus
KEYS = ("refurbed", "alloccaz", "recommerce", "21460902")
ME = "ernstmandel@outlook.de"
st = json.loads(STATE.read_text()) if STATE.exists() else {"gemeldet": [], "erinnert": False}

def get(url, tok):
    return json.loads(urllib.request.urlopen(urllib.request.Request(url, headers={"Authorization": f"Bearer {tok}"}), timeout=30).read())

tok = refresh_access_token()
q = urllib.parse.quote(f"receivedDateTime ge {SINCE}")
url = f"https://graph.microsoft.com/v1.0/me/messages?$filter={q}&$select=id,subject,from,receivedDateTime,bodyPreview,parentFolderId&$top=100&$orderby=receivedDateTime desc".replace(" ", "%20")
msgs = get(url, tok).get("value", [])
treffer = []
for m in msgs:
    frm = (m.get("from") or {}).get("emailAddress", {}).get("address", "").lower()
    if "anmelden" in (m.get("subject") or "").lower() or (m.get("subject") or "").startswith("Deine Nachricht an refurbed") or frm.startswith("hello@service.refurbed"): continue  # Login-Code + automatische Eingangsbestaetigung
    if "wie zufrieden" in (m.get("subject") or "").lower(): continue  # Umfrage, keine Antwort
    if frm == ME or frm.startswith("postmaster@") or "@n.refurbed.com" in frm: continue  # eigene Mails, Bounces, Newsletter
    blob = " ".join([m.get("subject") or "", frm, m.get("bodyPreview") or ""]).lower()
    if any(k in blob for k in KEYS) and m["id"] not in st["gemeldet"]:
        treffer.append(m)
for m in treffer:
    frm = m["from"]["emailAddress"]["address"]
    mc_meldung("z6-refurbed-antwort", "z6 Scharnier: Antwort von refurbed", f"Neue Mail von {frm}: „{m['subject']}“ ({m['receivedDateTime'][:16]}). Bitte lesen und mit Bolla besprechen (Tausch/Dauer?).")
    st["gemeldet"].append(m["id"])
now = dt.datetime.now()
if not treffer and not st["gemeldet"] and not st["erinnert"] and now >= dt.datetime(2026, 12, 17, 9, 0):
    mc_meldung("z6-refurbed-antwort", "z6 Scharnier: noch keine Antwort", "Seit der refurbed-Anfrage vom 15.12. (Konto > Anfragen) keine Antwort. Im Konto nachsehen, dann anrufen: 0800/700 12 10 (Bestellung 21460902). Rückgabefrist bis ca. 31.12.")
    st["erinnert"] = True
STATE.write_text(json.dumps(st))
print(now.strftime("%d.%m. %H:%M"), "geprüft:", len(msgs), "Mails, Treffer:", len(treffer))
