#!/usr/bin/env python3
"""AURORA II — Kommentare zu blauen Einschuebe bearbeiten (Chris 05.12.2026).

Chris tippt im Reader bei einem blauen Vorschlag auf "✏️ Kommentar" -> Server setzt status='korrektur_angefragt' + korrektur_wunsch.
Dieses Skript (Cron, alle 10 Min; ruft claude nur auf, wenn etwas ansteht) ueberarbeitet den Vorschlag:
  - setzt die neue Fassung im Kapiteltext ein (Einschub bleibt BLAU: status='wartet'),
  - haengt Bolla's Antwort an die Begruendung (💬), behaelt 'ersetzt' (= Original, damit Ablehnen weiter das Original wiederherstellt),
  - protokolliert den Verlauf in e['verlauf'].
Haelt das 5h-Gate ein (limit_gate, wait=False -> naechster Cron-Lauf versucht es erneut).
"""
import datetime as dt, json, os, re, shutil, sys, fcntl
W = "/home/bolla/workspace"
sys.path.insert(0, f"{W}/scripts")
import limit_gate  # noqa: E402

BUCH, LOG = f"{W}/data/aurora2.json", f"{W}/logs/aurora2_korrektur.log"
OUT = f"{W}/scratch/korrektur_einschuebe"
CLAUDE = f"{os.path.expanduser('~')}/.local/bin/claude"
os.makedirs(f"{OUT}/leer", exist_ok=True)
SYSTEM = "Du bist ein sorgfaeltiger Lektor fuer deutsche Romane. Du antwortest ausschliesslich mit einem JSON-Objekt."


def log(m):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {m}\n")


def pending():
    d = json.load(open(BUCH, encoding="utf-8"))
    return [e["id"] for e in d.get("einschub_vorschlaege", []) if e.get("status") == "korrektur_angefragt" and e.get("korrektur_wunsch")]


def prompt(d, e, kap):
    t = kap["text"]
    i = t.find(e["text"])
    umfeld = t[max(0, i - 3500): i + len(e["text"]) + 2500] if i >= 0 else t[:6000]
    return f"""Der Autor des Romans AURORA II hat zu deinem blauen Aenderungsvorschlag einen Kommentar geschrieben. Ueberarbeite den Vorschlag entsprechend.

URSPRUENGLICHER TEXT (Original vor dem Vorschlag):
{e.get('ersetzt','')}

AKTUELLER VORSCHLAG (steht gerade im Kapitel):
{e['text']}

DEINE BEGRUENDUNG BISHER: {e.get('begruendung','')}

KOMMENTAR / WUNSCH DES AUTORS:
{e['korrektur_wunsch']}

UMFELD IM KAPITEL ({kap['titel']}):
...{umfeld}...

REGELN:
- Setze den Wunsch um, so gut es geht. Ist der Kommentar eine Frage oder Kritik ohne konkreten Wunsch: beantworte sie in 'antwort' und passe den Text nur an, wenn es sinnvoll ist (sonst 'neu' = aktueller Vorschlag).
- Literarisches Niveau halten, keine neuen Fakten erfinden, nichts Spaeteres vorwegnehmen. Formatregeln: »…« = gesprochene Rede; **fett** = Geschriebenes/AURORA-Schirmzeilen/Schriftstuecke; *kursiv* = Zitate, Betonung, Gedanken, Szenenkoepfe, Listenzeilen. Listenbloecke (*1 · Name*) nur wie gewuenscht aendern.
- 'neu' ersetzt den AKTUELLEN VORSCHLAG komplett (gleiche Umfang-Logik: derselbe Textabschnitt, nicht mehr).
- 'antwort': 1-3 kurze Saetze, was du geaendert hast bzw. warum nicht (Du-Form, an Chris gerichtet, locker).
Antworte NUR als JSON: {{"neu":"...","antwort":"..."}}"""


def main():
    ids = pending()
    if not ids:
        return
    lockf = open("/tmp/aurora_korrektur.lock", "w")
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return
    for eid in ids:
        d = json.load(open(BUCH, encoding="utf-8"))
        e = next(x for x in d["einschub_vorschlaege"] if x["id"] == eid)
        kap = next((k for k in d["kapitel"] if k["titel"] == e["kapitel_titel"]), None)
        if not kap or kap["text"].count(e["text"]) != 1:
            log(f"{eid}: Text im Kapitel nicht eindeutig -> uebersprungen"); continue
        r = limit_gate.run([CLAUDE, "-p", "--model", "opus", "--output-format", "json", "--tools", "", "--strict-mcp-config",
                            "--setting-sources", "", "--system-prompt", SYSTEM], input=prompt(d, e, kap), timeout=900,
                           cwd=f"{OUT}/leer", wait=False)
        if r.returncode == limit_gate.RC_LIMIT:
            log(f"{eid}: Gate -> spaeter ({r.stderr[:80]})"); return
        try:
            res = json.loads(r.stdout); assert not res.get("is_error"), res.get("result")
            t = res["result"]; j = json.loads(t[t.index("{"):t.rindex("}") + 1])
            neu, antwort = (j.get("neu") or "").strip(), (j.get("antwort") or "").strip()
            assert neu and antwort
            assert neu.count("**") % 2 == 0
        except Exception as ex:
            log(f"{eid}: Fehler {str(ex)[:150]} rc={r.returncode}"); continue
        d = json.load(open(BUCH, encoding="utf-8"))          # frisch direkt vor dem Schreiben
        e = next(x for x in d["einschub_vorschlaege"] if x["id"] == eid)
        kap = next(k for k in d["kapitel"] if k["titel"] == e["kapitel_titel"])
        if e.get("status") != "korrektur_angefragt" or kap["text"].count(e["text"]) != 1:
            log(f"{eid}: waehrenddessen geaendert -> uebersprungen"); continue
        shutil.copy2(BUCH, f"{W}/backups/aurora2_vor_korrektur_{eid}_{dt.datetime.now():%Y%m%d_%H%M%S}.json")
        wunsch = e["korrektur_wunsch"]
        kap["text"] = kap["text"].replace(e["text"], neu, 1)
        e.setdefault("verlauf", []).append({"wunsch": wunsch, "antwort": antwort, "alt": e["text"], "zeit": dt.datetime.now().strftime("%Y-%m-%d %H:%M")})
        e["begruendung"] = (e.get("begruendung", "").split(" | 💬")[0] + f" | 💬 Auf deinen Kommentar »{wunsch[:120]}«: {antwort}").strip()
        e["text"] = neu
        e["status"] = "wartet"; e.pop("korrektur_wunsch", None); e.pop("erledigt_am", None)
        d.setdefault("statistik", {})["woerter_gesamt"] = sum(len(x["text"].split()) for x in d["kapitel"])
        tmp = BUCH + ".tmp_korr"
        json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        os.replace(tmp, BUCH)
        log(f"{eid}: ueberarbeitet ({antwort[:80]})")


if __name__ == "__main__":
    main()
