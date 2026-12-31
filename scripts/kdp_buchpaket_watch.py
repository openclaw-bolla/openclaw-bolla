#!/usr/bin/env python3
"""Wächter: KDP-Antwort auf die Beschwerde zum aufgerissenen Buchpaket (AURORA II, Bestellung 306-0626712-0930715, gesendet 31.12.2026 ~11:50).
Meldet per mc_meldung (MP-Jobs + WhatsApp): Antwort von KDP/Amazon; Erinnerung Mo 04.01. und Fr 22.01.2027, falls nichts kam.
Nach Abschluss Cron-Zeile '# kdp-buchpaket' entfernen. --trocken = nur anzeigen, nichts melden/speichern."""
import json, re, sys, datetime as dt, urllib.request, urllib.parse
from pathlib import Path
sys.path.insert(0, "/home/bolla/workspace/scripts")
from outlook_oauth2 import refresh_access_token
from job_status import mc_meldung
STATE = Path("/home/bolla/workspace/config/kdp_buchpaket_state.json")
SINCE = "2026-12-31T10:45:00Z"
ORDER = "306-0626712-0930715"
AMAZON = re.compile(r"@([a-z0-9-]+\.)*amazon\.(com|de|co\.uk)$")
SHOP = ("bestellbestaetigung@", "versandbestaetigung@", "store-news@", "marketplace-messages@")
EINGANG = ("automatic reply", "automatische antwort", "this is an automated", "message has been received")

def treffer(frm, subj, body):
    frm, blob = frm.lower(), (subj + " " + body).lower()
    if not AMAZON.search(frm) or frm.startswith(SHOP): return False
    if "veröffentlicht" in subj.lower() or any(e in blob for e in EINGANG): return False
    return "kdp" in frm or ORDER in blob or any(k in blob for k in ("kdp", "kindle direct", "autorenexemplar", "author cop"))

def main():
    trocken = "--trocken" in sys.argv
    st = json.loads(STATE.read_text()) if STATE.exists() else {"gemeldet": [], "erinnert": []}
    kopf = {"Authorization": f"Bearer {refresh_access_token()}"}
    url = "https://graph.microsoft.com/v1.0/me/messages?" + urllib.parse.urlencode({
        "$filter": f"receivedDateTime ge {SINCE}", "$orderby": "receivedDateTime desc", "$top": "100",
        "$select": "id,subject,from,receivedDateTime,bodyPreview"}, quote_via=urllib.parse.quote)
    msgs = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=kopf), timeout=30).read()).get("value", [])
    neu = 0
    for m in msgs:
        frm = (m.get("from") or {}).get("emailAddress", {}).get("address", "")
        subj = m.get("subject") or ""
        if m["id"] in st["gemeldet"] or not treffer(frm, subj, m.get("bodyPreview") or ""): continue
        neu += 1
        if trocken: print("Treffer:", frm, subj); continue
        mc_meldung("kdp-buchpaket", "KDP hat zum Buchpaket geantwortet", f"Neue Mail von {frm}: „{subj[:90]}“ (Outlook). Bitte lesen und mit Bolla besprechen.", status="aktion")
        st["gemeldet"].append(m["id"])
    now = dt.datetime.now()
    for tag, txt in ((dt.datetime(2027, 1, 22, 9), "Noch keine KDP-Antwort in Outlook. Buchschäden müssen bis 30.01. gemeldet sein: Karton öffnen und bei KDP nachhaken."),
                     (dt.datetime(2027, 1, 4, 9), "Seit 31.12. keine KDP-Antwort in Outlook. Bitte ins KDP-Nachrichten-Center schauen, sonst mit Bolla nachhaken.")):
        k = tag.strftime("%Y-%m-%d")
        if now >= tag and not st["gemeldet"] and k not in st["erinnert"]:
            if not trocken:
                mc_meldung("kdp-buchpaket", "KDP: noch keine Antwort zum Buchpaket", txt, status="aktion")
                st["erinnert"] = sorted(set(st["erinnert"] + [k, "2027-01-04"]))
            break
    if not trocken: STATE.write_text(json.dumps(st))
    print(now.strftime("%d.%m. %H:%M"), "geprüft:", len(msgs), "Treffer:", neu)

if __name__ == "__main__":
    main()
