#!/usr/bin/env python3
"""Musixmatch-Mail-Wächter (Bollawave-Verifizierung, Chris 02.01.2027).
Sucht in Outlook (ernstmandel) nach neuen Mails von musixmatch.com nach dem Anmelde-Zeitpunkt
und meldet sie in den MP-Jobs (mc_meldung, inkl. WhatsApp-Hinweis). Nach der ersten Meldung
einer Verifizierungs-Mail beendet er sich selbst (Cron-Zeile entfernen).
Cron: 17 */2 * * * python3 /home/bolla/workspace/scripts/musixmatch_mail_watcher.py"""
import json, sys, urllib.parse, urllib.request
from pathlib import Path
sys.path.insert(0, "/home/bolla/workspace/scripts")
import kdp_mail_watcher as k
from job_status import mc_meldung
STATE = Path("/home/bolla/workspace/config/musixmatch_mail_watcher_state.json")
START = "2027-01-01T22:19:00Z"      # nach Willkommens-Mail
st = json.loads(STATE.read_text()) if STATE.exists() else {"seen": []}
at = k.token()
qs = urllib.parse.urlencode({'$search': '"musixmatch"', '$top': '20', '$select': 'id,subject,from,receivedDateTime,bodyPreview'})
res = json.loads(urllib.request.urlopen(urllib.request.Request(
    "https://graph.microsoft.com/v1.0/me/messages?" + qs, headers={"Authorization": "Bearer " + at})).read())
neu = [m for m in res.get("value", []) if m["receivedDateTime"] > START and m["id"] not in st["seen"]
       and "musixmatch" in m["from"]["emailAddress"]["address"].lower()]
for m in sorted(neu, key=lambda x: x["receivedDateTime"]):
    txt = f"Musixmatch hat geschrieben: „{m['subject']}“ ({m['receivedDateTime'][:16].replace('T',' ')} UTC). {m['bodyPreview'][:200]}"
    mc_meldung('musixmatch-mail', 'Bollawave: Musixmatch-Mail', txt)
    st["seen"].append(m["id"])
STATE.write_text(json.dumps(st)); STATE.chmod(0o600)
print("neu:", len(neu))
