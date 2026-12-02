#!/usr/bin/env python3
"""Tagesquiz chrismandel.de: erzeugt jeden Morgen 4 neue Fragen (Geografie, Geschichte, Biologie, Literatur), DE+EN.

Aufruf:  quiz_generate.py             -> heutige Fragen erzeugen, falls noch nicht da (+ Deploy)
         quiz_generate.py --force     -> heute neu erzeugen (ersetzt die heutigen Fragen in der Historie)
         quiz_generate.py --no-deploy -> nur erzeugen
Cron 08:00 (+ Nachholer 08:30/09:30/11:00, falls das 5h-Limit knapp war).

Gedaechtnis: data/quiz/history.json (alle je gestellten Fragen). Der Prompt bekommt die bisherigen Fragen,
zusaetzlich prueft das Skript selbst auf Dubletten (Wortueberlappung / gleiche richtige Antwort) und fragt neu.
Ausgabe: chrismandel-site/quiz/daily.json  (die Seiten /quiz/ und /en/quiz/ laden diese Datei).
Ein `claude -p --model sonnet` pro Versuch ueber limit_gate (wait=False -> bei knappem Limit ueberspringen).
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys

WS = os.path.expanduser("~/workspace")
sys.path.insert(0, os.path.join(WS, "scripts"))
import limit_gate  # noqa: E402
from job_status import report  # noqa: E402

CLAUDE = os.path.expanduser("~/.local/bin/claude")
HIST = os.path.join(WS, "data/quiz/history.json")
OUT = os.path.join(WS, "chrismandel-site/quiz/daily.json")
DEPLOY = os.path.join(WS, "scripts/deploy_chrismandel.sh")
JOB, TITEL = "quiz-tagesfragen", "Tagesquiz: neue Fragen"

THEMEN = {
    "geo": ("Geografie", "Länder, Hauptstädte, Flüsse, Berge, Meere, Städte, Landschaften, Klima — weltweit, mit leichtem Schwerpunkt Europa/Deutschland"),
    "his": ("Geschichte", "Ereignisse, Personen, Epochen, Erfindungen — Antike bis Gegenwart, auch deutsche und europäische Geschichte"),
    "bio": ("Biologie", "Tiere, Pflanzen, Mensch/Körper, Zellen, Ökologie, Evolution"),
    "lit": ("Literatur", "Autorinnen und Autoren, Romane, Dramen, Gedichte, Figuren, Epochen, Weltliteratur und deutschsprachige Literatur, auch Kinder- und Jugendbuchklassiker"),
}


def laden():
    try:
        return json.load(open(HIST, encoding="utf-8"))
    except Exception:
        return []


def sichern(h):
    os.makedirs(os.path.dirname(HIST), exist_ok=True)
    tmp = HIST + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(h, f, ensure_ascii=False, indent=1)
    os.replace(tmp, HIST)


STOP = set("der die das den dem des ein eine einer eines einem einen und oder von im in am an auf zu zum zur mit für wie was wer welche welcher welches welchen wo wann wird ist sind war wurde hat haben wieviele viele ob the a an of is are was were in on at to for with how what who which where when does do did and or by".split())


def toks(t):
    return {w for w in re.findall(r"[a-zäöüß0-9]+", t.lower()) if w not in STOP and len(w) > 1}


def jacc(a, b):
    return len(a & b) / max(1, len(a | b))


def ist_dublette(thema, frage_de, richtig_de, hist):
    ta = toks(frage_de)
    ra = toks(richtig_de)
    for h in hist:
        if h["thema"] != thema:
            continue
        j = jacc(ta, toks(h["de"]["frage"]))
        if j >= 0.6:
            return h["de"]["frage"]
        if ra and ra == toks(h["de"]["richtig"]) and j >= 0.25:
            return h["de"]["frage"]
    return None


def baue_prompt(datum, hist, fehler=""):
    bloecke = []
    for tid, (name, beschr) in THEMEN.items():
        alt = [h["de"]["frage"] for h in hist if h["thema"] == tid][-250:]
        bloecke.append(f"### {tid} = {name}  ({beschr})\nBereits gestellt ({len(alt)}):\n" + ("\n".join("- " + a for a in alt) or "- (noch keine)"))
    return f"""Du erstellst das Tagesquiz für die private Website chrismandel.de (Datum {datum}).
Erzeuge GENAU 4 neue Quizfragen — je eine zu: geo (Geografie), his (Geschichte), bio (Biologie), lit (Literatur).

Regeln:
- Allgemeinbildung, mittlere Schwierigkeit (Erwachsene und Schüler ab Klasse 7 sollen es mit Nachdenken schaffen).
- NUR Fakten, die eindeutig und unstrittig belegt sind. Keine Superlative, die sich je nach Messung ändern
  (z. B. „größter See“, „höchstes Gebäude“) und keine Zahlen, bei denen Quellen abweichen. Im Zweifel andere Frage wählen.
- Genau EINE richtige Antwort; die drei falschen müssen plausibel, aber eindeutig falsch sein.
- Frage kurz (max. ca. 110 Zeichen), Antworten kurz (max. ca. 40 Zeichen), Erklärung 1 bis 2 Sätze, sachlich, ein interessantes Detail.
- Abwechslungsreich: Variiere Unterthemen, Länder, Epochen; keine Frage, die einer bereits gestellten inhaltlich ähnelt
  (auch nicht mit anderer Formulierung oder gleicher richtiger Antwort).
- Jede Frage und Antwort ZWEISPRACHIG: Deutsch (de) und Englisch (en). Eigennamen/Werktitel in der jeweils üblichen Form.
- In der Antwortliste steht die RICHTIGE Antwort immer an Position 0 (das Skript mischt später).

Bereits gestellte Fragen (nicht wiederholen):
{chr(10).join(bloecke)}
{fehler}
Antworte NUR mit JSON, ohne Text davor/danach, genau in dieser Form:
{{"geo": {{"de": {{"frage": "...", "antworten": ["richtig", "falsch1", "falsch2", "falsch3"], "wissen": "..."}},
          "en": {{"frage": "...", "antworten": ["correct", "wrong1", "wrong2", "wrong3"], "wissen": "..."}}}},
 "his": {{...}}, "bio": {{...}}, "lit": {{...}}}}"""


def parse_json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    a, b = text.find("{"), text.rfind("}")
    return json.loads(text[a:b + 1])


def pruefe(j, hist):
    """Gibt (ok, Fehlertext) zurueck; Fehlertext geht in den naechsten Prompt."""
    probleme = []
    for tid in THEMEN:
        if tid not in j:
            probleme.append(f"{tid}: fehlt")
            continue
        for sp in ("de", "en"):
            e = j[tid].get(sp) or {}
            a = e.get("antworten")
            if not (isinstance(e.get("frage"), str) and e["frage"].strip() and isinstance(e.get("wissen"), str) and e["wissen"].strip()):
                probleme.append(f"{tid}/{sp}: Frage oder Erklärung fehlt")
            if not (isinstance(a, list) and len(a) == 4 and all(isinstance(x, str) and x.strip() for x in a)
                    and len({x.strip().lower() for x in a}) == 4):
                probleme.append(f"{tid}/{sp}: es müssen genau 4 verschiedene Antworten sein")
            elif len(e["frage"]) > 160 or any(len(x) > 60 for x in a):
                probleme.append(f"{tid}/{sp}: zu lang (Frage max. 110, Antwort max. 40 Zeichen)")
        if not probleme or not any(p.startswith(tid) for p in probleme):
            d = ist_dublette(tid, j[tid]["de"]["frage"], j[tid]["de"]["antworten"][0], hist)
            if d:
                probleme.append(f"{tid}: ähnelt bereits gestellter Frage „{d}“ — völlig anderes Thema wählen")
    if probleme:
        return False, "\nPROBLEME im letzten Entwurf (bitte korrigieren, neue Fragen liefern):\n- " + "\n- ".join(probleme) + "\n"
    return True, ""


def erzeuge(datum, force):
    hist = laden()
    if not force and any(h["datum"] == datum for h in hist) and os.path.exists(OUT) \
            and json.load(open(OUT, encoding="utf-8")).get("datum") == datum:
        return "vorhanden", None
    if force:
        hist = [h for h in hist if h["datum"] != datum]
    fehler, letzter = "", ""
    for versuch in (1, 2, 3):
        r = limit_gate.run([CLAUDE, "-p", "--model", "sonnet", baue_prompt(datum, hist, fehler)],
                           capture_output=True, text=True, timeout=600, wait=False, cwd=WS)
        if r.returncode == 75:
            return "limit", None
        try:
            j = parse_json(r.stdout)
            ok, fehler = pruefe(j, hist)
            if not ok:
                letzter = f"Versuch {versuch}: " + fehler.strip().replace("\n", " ")[:200]
                print(letzter, flush=True)
                continue
        except Exception as e:
            letzter = f"Versuch {versuch}: {e} {(r.stderr or '')[:120]}"
            print(letzter, flush=True)
            fehler = "\nDer letzte Entwurf war kein gültiges JSON — bitte exakt im geforderten Format antworten.\n"
            continue
        for tid in THEMEN:
            hist.append({"datum": datum, "thema": tid,
                         "de": {"frage": j[tid]["de"]["frage"], "richtig": j[tid]["de"]["antworten"][0]},
                         "en": {"frage": j[tid]["en"]["frage"], "richtig": j[tid]["en"]["antworten"][0]}})
        sichern(hist)
        daily = {"datum": datum, "erzeugt": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                 "fragen": {tid: {sp: j[tid][sp] for sp in ("de", "en")} for tid in THEMEN}}
        tmp = OUT + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(daily, f, ensure_ascii=False, indent=1)
        os.replace(tmp, OUT)
        return "ok", daily
    return "fehler: " + letzter, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-deploy", action="store_true")
    ap.add_argument("--datum", default=dt.date.today().isoformat())
    a = ap.parse_args()
    res, daily = erzeuge(a.datum, a.force)
    print(a.datum, res, flush=True)
    if res == "vorhanden":
        return 0
    if res == "limit":
        report(JOB, TITEL, "ok", "5h-Limit knapp, Nachholer versucht es später erneut")
        return 0
    if not res == "ok":
        report(JOB, TITEL, "fehler", res[:300])
        return 1
    # Beleg: Datei parsebar und heutig?
    d = json.load(open(OUT, encoding="utf-8"))
    assert d["datum"] == a.datum and len(d["fragen"]) == 4
    if a.no_deploy:
        report(JOB, TITEL, "ok", "Fragen erzeugt (ohne Deploy)")
        return 0
    r = subprocess.run(["bash", DEPLOY], capture_output=True, text=True, timeout=600)
    if r.returncode != 0 or "Deployment complete" not in r.stdout:
        report(JOB, TITEL, "fehler", "Deploy fehlgeschlagen: " + (r.stdout + r.stderr)[-250:])
        return 1
    report(JOB, TITEL, "ok", "4 neue Fragen erzeugt + deployt (" + a.datum + ")")
    return 0


if __name__ == "__main__":
    sys.exit(main())
