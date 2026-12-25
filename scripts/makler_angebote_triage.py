#!/usr/bin/env python3
"""Angebots-Triage (Chris 15.10.2026). Makler-Mails mit Exposé/Angebot -> Haiku extrahiert Eckdaten (JSON)
-> Score wie im Excel (K.O.: Etagenwohnung / Aufzug=N / Terrasse=N) -> Fach A (K.O.) / B (Score<60) / C (Score>=60), nur zur Einordnung.
KEINE Antwort-Entwürfe (Chris 26.11.2026). MP-Meldung nur bei nachweislichem Treffer: Penthouse/Dachgeschoss UND große Terrasse UND Aufzug.
Seit 25.12.2026 (Chris): Neubau PH/DG mit Fertigstellung ab 2027 wird IMMER sofort gemeldet (MP + WhatsApp), auch wenn etwas nicht passt;
Web-Exposé der Sparkasse (immo.fio.de) wird mitgelesen; auch schon archivierte Mails (Ordner Immos 2027-28) werden bewertet.
Aufruf: ohne Arg = Postfach seit letztem Lauf; --dry = nur anzeigen."""
import json, re, sys, os, shutil, html, subprocess, datetime, hashlib, urllib.parse, requests
sys.path.insert(0, "/home/bolla/workspace/scripts")
from outlook_oauth2 import refresh_access_token
from job_status import report

DATA = "/home/bolla/workspace/data/makler_status.json"
OUT = "/home/bolla/workspace/data/makler_angebote.json"
G = "https://graph.microsoft.com/v1.0"
SCHWELLE = 60
CLAUDE = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")  # Cron hat keinen PATH
SINCE = "2026-10-14T00:00:00Z"
KEYS = re.compile(r"exposé|expose|angebot|objekt|kaufpreis|wohnfläche|penthouse|zimmer", re.I)
today = lambda: datetime.date.today().strftime("%d.%m.%Y")
W = {"suedterrasse": 3, "lage": 3, "gesundheit": 2, "neubau": 2, "fbh": 1, "tiefgarage": 1, "keller": 1, "ruhig": 1}
PROMPT = """Extrahiere aus dieser Makler-Mail die Eckdaten EINES Wohnungsangebots. Antworte NUR mit JSON, Werte "J"/"N"/"?" wo nicht anders genannt:
{"ist_angebot":true|false,"objekt":"Kurzbeschreibung+Ort","typ":"Penthouse|Dachgeschoss|Etagenwohnung|Erdgeschoss|Gartenwohnung|Haus|?","terrasse":"J|N|?",
"preis":Zahl|null,"qm":Zahl|null,"zimmer":Zahl|null,"aufzug":"J|N|?","suedterrasse":"J|N|?","lage":"J|N|?","gesundheit":"J|N|?",
"neubau":"J|N|?","fbh":"J|N|?","tiefgarage":"J|N|?","keller":"J|N|?","ruhig":"J|N|?","provision_pct":Zahl|null,"fertig_jahr":Jahreszahl der Fertigstellung|null,"fehlt":["Liste fehlender Angaben"]}
"provision_pct": Käuferprovision in Prozent inkl. MwSt. (0 = provisionsfrei, null = nicht genannt).\n"terrasse": J NUR bei echter großer Terrasse (Platz für Esstisch mit 6 Personen, Grill, 2 Sonnenliegen; ab ca. 20 m²). Balkon, überdachter Balkon, Loggia, kleine Terrasse = N. Keine Angabe/Größe unbekannt = ?.\n"lage": J wenn südlich A8 zwischen Lech und Bad Tölz/Garmisch bzw. westl. München. Mittenwald = immer N (zu weit weg von München). MAIL:
"""

def strip(m):
    b = re.sub(r"<(style|script).*?</\1>", "", m.get("body", {}).get("content", ""), flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", b))).strip()

def expose_text(m):
    """Text des Web-Exposés (nur immo.fio.de, Sparkassen): die Mail selbst nennt nur Preis und Adresse."""
    for u in re.findall(r'href="(http[^"]+)"', m.get("body", {}).get("content", "")):
        u = html.unescape(u)
        if "safelinks.protection.outlook.com" in u:
            u = urllib.parse.parse_qs(urllib.parse.urlparse(u).query).get("url", [""])[0]
        p = urllib.parse.urlparse(u)
        if p.scheme == "https" and p.hostname == "immo.fio.de" and "webexposee" in p.path:
            try:
                r = requests.get(u, headers={"User-Agent": "Mozilla/5.0"}, timeout=30); r.raise_for_status()
                return strip({"body": {"content": r.text}})[:7000], u
            except Exception as e:
                print("Exposé nicht lesbar:", type(e).__name__); return "", u
    return "", None

def immo_ordner(H, url=None):
    for f in requests.get(url or f"{G}/me/mailFolders?$top=100", headers=H).json().get("value", []):
        if f["displayName"] == "Immos 2027-28": return f["id"]
        if f.get("childFolderCount"):
            x = immo_ordner(H, f"{G}/me/mailFolders/{f['id']}/childFolders?$top=100")
            if x: return x

def score(a):
    # No-Go: nur Penthouse/Dachgeschoss (Chris 15.10.2026: Erdgeschoss auch nicht); Terrasse Pflicht
    if a.get("typ") not in ("Penthouse", "Dachgeschoss", "?", None) or a.get("aufzug") == "N" or a.get("terrasse") == "N": return 0
    v = lambda k: 1 if a.get(k) == "J" else 0 if a.get(k) == "N" else 0.5
    pr = "?" if not a.get("preis") else ("J" if a["preis"] <= 1250000 else "N")
    gr = "?" if not a.get("qm") else ("J" if 90 <= a["qm"] <= 115 else "N")
    parts = sum(W[k] * v(k) for k in W) + 2 * v2(pr) + 3 * v2(gr)
    return round(100 * parts / (sum(W.values()) + 5))
def v2(x): return 1 if x == "J" else 0 if x == "N" else 0.5

def treffer(a):
    return "mittenwald" not in (a.get("objekt") or "").lower() and a.get("typ") in ("Penthouse", "Dachgeschoss") and a.get("terrasse") == "J" and a.get("aufzug") == "J"

def neubau_spaeter(a):
    try: j = int(a.get("fertig_jahr") or 0)
    except (TypeError, ValueError): j = 0
    return j >= 2027 and a.get("typ") in ("Penthouse", "Dachgeschoss") and a.get("lage") != "N" and "mittenwald" not in (a.get("objekt") or "").lower()

def melden(a, link):
    jn = lambda k: {"J": "ja", "N": "NEIN"}.get(a.get(k), "unklar")
    text = (f"{a.get('objekt','')[:110]} · Fertigstellung {a.get('fertig_jahr') or '?'} · {a.get('preis') or '?'} € · {a.get('qm') or '?'} m² · "
            f"große Terrasse: {jn('terrasse')} · Aufzug: {jn('aufzug')} · {a['makler']}")
    titel = "🏠 Immo-Treffer" if treffer(a) else "🏠 Neubau-Angebot"
    report("makler-angebot-" + hashlib.md5(a["mail_id"].encode()).hexdigest()[:8], titel, "aktion", text, link=link)
    try: subprocess.run([sys.executable, "/home/bolla/workspace/scripts/wa_notify.py", f"{titel}: {text}" + (f" {link}" if link else "")], timeout=90)
    except Exception as e: print("WhatsApp:", e)  # Text liegt in der Warteschlange, Cron versucht es erneut

def main():
    dry = "--dry" in sys.argv
    H = {"Authorization": "Bearer " + refresh_access_token()}
    st = json.load(open(OUT)) if __import__("os").path.exists(OUT) else {"done": [], "angebote": []}
    d = json.load(open(DATA)); mk = {}
    for r in d["regionen"]:
        for m in r["makler"]:
            if m.get("email"): mk[m["email"].lower()] = m
    fid = immo_ordner(H)
    msgs = []
    for ordner in ["inbox"] + ([fid] if fid else []):
        u = (f"{G}/me/mailFolders/{ordner}/messages?$top=50&$orderby=receivedDateTime desc"
             f"&$select=id,internetMessageId,subject,from,receivedDateTime,body&$filter=receivedDateTime ge {SINCE}")
        resp = requests.get(u, headers=H); resp.raise_for_status()
        msgs += resp.json().get("value", [])
    n = 0
    if "--seed" in sys.argv:  # Bestand als erledigt merken
        st["done"] += [m["internetMessageId"] for m in msgs]; json.dump(st, open(OUT, "w"), ensure_ascii=False, indent=2); print("gemerkt:", len(msgs)); return
    for m in msgs:
        mid = m.get("internetMessageId") or m["id"]  # bleibt beim Verschieben gleich, id nicht
        if mid in st["done"] or m["id"] in st["done"]: continue
        frm = m["from"]["emailAddress"]["address"].lower()
        mkl = mk.get(frm) or next((v for k, v in mk.items() if k.split("@")[-1] == frm.split("@")[-1]), None)
        txt = strip(m)
        if not mkl or not KEYS.search(m.get("subject", "") + " " + txt): continue
        if dry: print("KANDIDAT:", mkl["firma"], "|", m["subject"][:70]); continue
        ex, link = expose_text(m)
        r = subprocess.run([CLAUDE, "-p", PROMPT + txt[:6000] + ("\nWEB-EXPOSÉ: " + ex if ex else ""), "--model", "haiku"], capture_output=True, text=True, timeout=180)
        j = re.search(r"\{.*\}", r.stdout, re.S)
        st["done"].append(mid)
        if not j: continue
        try: a = json.loads(j.group(0))
        except Exception: continue
        if not a.get("ist_angebot"): continue
        s = score(a); ko = s == 0
        fach = "A" if ko else ("C" if s >= SCHWELLE else "B")
        a.update({"makler": mkl["firma"], "datum": today(), "score": s, "fach": fach, "mail_id": m["id"], "von": frm})
        st["angebote"].append(a); n += 1
        if treffer(a) or neubau_spaeter(a): melden(a, link)
    if not dry:
        st["done"] = st["done"][-1500:]; json.dump(st, open(OUT, "w"), ensure_ascii=False, indent=2)
        xl = ""
        if n:  # Excel automatisch nachziehen (Chris 21.10.2026: nichts von Hand eintragen)
            r = subprocess.run([sys.executable, "/home/bolla/workspace/scripts/makler_excel_bauen_v2.py"], capture_output=True, text=True, timeout=300)
            xl = ", Excel aktualisiert" if r.returncode == 0 else ", EXCEL-FEHLER: " + r.stderr[-150:]
        report("makler-angebote-triage", "Angebots-Triage", "fehler" if "FEHLER" in xl else "ok", f"{n} neue Angebote bewertet{xl}")
    print("neue Angebote:", n)

if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # Absturz darf nie still bleiben (Cron 19.-21.10.2026: 'claude' nicht im PATH)
        report("makler-angebote-triage", "Angebots-Triage", "fehler", f"{type(e).__name__}: {e}"[:300])
        raise
