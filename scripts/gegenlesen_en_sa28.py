#!/usr/bin/env python3
"""Sa 28.11.2026 (Chris "Ja"): EN-Entwuerfe AURORA II gegen das Deutsche pruefen. NUR Fundliste in scratch, nichts aendern.
Start erst nach der Uebersetzung. Ende spaetestens 22:50, Woche bis 98 %, 5h bis 80 %. Stopp: touch /tmp/aurora_samstag_stop"""
import datetime as dt
import fcntl
import json
import os
import sys
import time

sys.path.insert(0, "/home/bolla/workspace/scripts")
import ausreizen_en_sa28 as a

BASE = f"{a.W}/scratch/aurora2_en/gegenlesen"
a.LOG = f"{a.W}/logs/gegenlesen_en_sa28.log"
LETZTER, ENDE, CAP = a.at(22, 40), a.at(22, 50), 98.0


def uebersetzung_laeuft():
    with open("/tmp/ausreizen_en_sa28.lock", "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
    return False


def main():
    os.makedirs(BASE, exist_ok=True)
    d = json.loads(a.read(f"{a.W}/data/aurora2.json"))
    n_all = len(d["kapitel"])
    a.log(f"warte auf Uebersetzung ({n_all} Kapitel), Quota {a.quota()}")
    while dt.datetime.now() < LETZTER and not os.path.exists(a.STOP):
        da = all(os.path.exists(f"{a.OUT}/kap{n:02d}.txt") for n in range(1, n_all + 1))
        if not uebersetzung_laeuft() and (da or dt.datetime.now() >= a.at(21, 30)):
            break
        time.sleep(60)
    names = a.read(f"{a.W}/scratch/aurora2_en/namensliste_entwurf.md")
    gl = f"{a.OUT}/glossar_zusatz.txt"
    glossar = a.read(gl) if os.path.exists(gl) else ""
    fertig = 0
    for n, k in enumerate(d["kapitel"], 1):
        en, ziel = f"{a.OUT}/kap{n:02d}.txt", f"{BASE}/kap{n:02d}.md"
        if not os.path.exists(en):
            continue
        if os.path.exists(ziel):
            fertig += 1
            continue
        if not a.wait(LETZTER, CAP):
            break
        prompt = f"""Proofread the American English translation of one chapter of the German novel AURORA II against the German original.
Report ONLY real problems: omissions or additions, mistranslations / changed meaning, wrong facts, numbers or dates, names or terms deviating from the name list or glossary, clearly unidiomatic English. Intended localization from the name list is not an error. No style preferences.
Write the report in German, one line per finding: [schwer|mittel|leicht] | German quote | English quote | problem | proposed English.
If there is nothing, write exactly: keine Funde
=== NAMES ===
{names}
=== GLOSSARY ===
{glossar}
=== GERMAN ===
{k['titel']}

{k['text']}
=== ENGLISH ===
{a.read(en)}"""
        r = a.call(prompt, ENDE, f"Gegenlesen Kap {n}")
        if r:
            a.write(ziel, r.strip() + "\n")
            fertig += 1
    text = f"{fertig} von {n_all} Kapiteln gegengelesen, Fundlisten in scratch/aurora2_en/gegenlesen; Quota 5h/Woche {a.quota()}."
    a.log("FERTIG " + text)
    from job_status import report
    report("gegenlesen_en_sa28", "AURORA II Englisch gegengelesen (28.11.)", "ok", text)


if __name__ == "__main__":
    main()
