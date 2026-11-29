#!/usr/bin/env python3
"""So 29.11.2026 (Chris "ja mach"): EN Kap 39+40 nachholen, dann Kap 1-5 gegen das Deutsche pruefen.
Nur scratch. 5h-Schwellen aus limit_policy. Stopp: touch /tmp/aurora_samstag_stop"""
import datetime as dt
import hashlib
import json
import os
import sys

sys.path.insert(0, "/home/bolla/workspace/scripts")
import ausreizen_en_sa28 as a
import limit_policy
from job_status import report

a.LOG = f"{a.W}/logs/gegenlesen_en_rest_so29.log"
a.HARD_5H = limit_policy.limits()[1]
a.EST = a.HARD_5H - limit_policy.limits()[0]
ENDE = dt.datetime.now() + dt.timedelta(hours=5)
BASE = f"{a.W}/scratch/aurora2_en/gegenlesen"


def schritt(prompt, name):
    if not a.wait(ENDE, 40.0):
        return None
    return a.call(prompt, ENDE, name)


def main():
    os.makedirs(BASE, exist_ok=True)
    d = json.loads(a.read(f"{a.W}/data/aurora2.json"))
    for n in ():
        k, ziel = d["kapitel"][n - 1], f"{a.OUT}/kap{n:02d}.txt"
        if os.path.exists(ziel):
            continue
        r = schritt(a.prompt_for(d, k), f"EN Kap {n}")
        if not r:
            continue
        text, _, notes = r.partition("###NOTES###")
        text = text.strip()
        v = len(text.split()) / max(1, len(k["text"].split()))
        pv = a.paras(text) / max(1, a.paras(k["text"]) + 1)
        gut = 0.9 <= v <= 1.35 and 0.9 <= pv <= 1.1
        a.write(ziel if gut else ziel + ".verworfen", text + "\n")
        if gut:
            a.write(f"{a.OUT}/kap{n:02d}.quelle", hashlib.sha1(k["text"].encode()).hexdigest() + "\n")
            if notes.strip():
                with open(f"{a.OUT}/glossar_zusatz.txt", "a", encoding="utf-8") as f:
                    f.write(notes.strip() + "\n")
        a.log(f"EN Kap {n}: {'fertig' if gut else 'unplausibel'} (Woerter x{v:.2f}, Absaetze x{pv:.2f})")
    names = a.read(f"{a.W}/scratch/aurora2_en/namensliste_entwurf.md")
    glossar = a.read(f"{a.OUT}/glossar_zusatz.txt")
    for n in range(1, 41):
        k, ziel = d["kapitel"][n - 1], f"{BASE}/kap{n:02d}.md"
        if os.path.exists(ziel):
            continue
        r = schritt(f"""Proofread the American English translation of one chapter of the German novel AURORA II against the German original.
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
{a.read(f'{a.OUT}/kap{n:02d}.txt')}""", f"Gegenlesen Kap {n}")
        if r:
            a.write(ziel, r.strip() + "\n")
    en = sum(os.path.exists(f"{a.OUT}/kap{n:02d}.txt") for n in range(1, 41))
    gl = sum(os.path.exists(f"{BASE}/kap{n:02d}.md") for n in range(1, 41))
    text = f"EN {en}/40 Kapitel, Gegenlesen {gl}/40; Quota 5h/Woche {a.quota()}."
    a.log("FERTIG " + text)
    report("gegenlesen_en_rest_so29", "AURORA II Englisch gegenlesen (Rest)", "ok" if en == 40 and gl == 40 else "fehler", text)


if __name__ == "__main__":
    main()
