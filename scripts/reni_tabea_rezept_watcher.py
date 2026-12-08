#!/usr/bin/env python3
"""Wächter: Antwort von Krankenhaus Tabea auf korrigiertes Rezept (Reni, gesendet 08.12.2026).
Prüft renatemandel@wtnet.de (IMAP) auf Mails von tabea-krankenhaus.de / artemed.de seit 08.12.
Treffer -> MP-Job 'aktion'. Keine Antwort bis 11.12. -> Erinnerung: anrufen 040 86692-100.
Cron: 0 8-18/2 * * 1-5 ; nach Erledigung Cron-Zeile (# reni-tabea-rezept) entfernen."""
import imaplib, email, json, sys, datetime as dt
from email.header import decode_header, make_header
from pathlib import Path
sys.path.insert(0, "/home/bolla/workspace/scripts")
from job_status import mc_meldung
from reni_mail import load
STATE = Path("/home/bolla/workspace/config/reni_tabea_rezept_state.json")
JOB, TITLE = "reni-tabea-rezept", "Reni: korrigiertes Rezept Tabea"
st = json.loads(STATE.read_text()) if STATE.exists() else {"seen": [], "reminded": False}
d = load()
hits = []
with imaplib.IMAP4_SSL(d["imap"], d["imap_port"]) as m:
    m.login(d["email"], d["password"]); m.select("INBOX", readonly=True)
    for dom in ("tabea-krankenhaus.de", "artemed.de", "tabea-fachklinik.de"):
        typ, data = m.search(None, "SINCE", "08-Dec-2026", "FROM", dom)
        for num in data[0].split():
            typ, md = m.fetch(num, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)])")
            h = email.message_from_bytes(md[0][1]); mid = h["Message-ID"] or num.decode()
            if mid in st["seen"]: continue
            st["seen"].append(mid)
            hits.append((str(make_header(decode_header(h["Subject"] or ""))), h["From"], h["Date"]))
if hits:
    for s, f, dte in hits:
        mc_meldung(JOB, TITLE, f"Antwort von Tabea in Renis Postfach: „{s}“ von {f} ({dte}). Rezept prüfen, Stolle informieren.", "aktion")
    st["answered"] = True
elif not st.get("answered") and not st["reminded"] and dt.date.today() >= dt.date(2026, 12, 11):
    mc_meldung(JOB, TITLE, "Noch keine Antwort von Tabea auf die Mail vom 08.12. → anrufen: 040 86692-100 (Venen- und Hautambulanz, Mo–Do 8–15:30, Fr 8–13 Uhr).", "aktion")
    st["reminded"] = True
STATE.write_text(json.dumps(st, indent=1)); STATE.chmod(0o600)
print("Treffer:", len(hits))
