#!/usr/bin/env python3
"""AURORA II – Straffung 2 (Chris 12.12.2026: 641 S. zu viel, 'ohne Qualitaetsverlust, Humor/Spannung/Wendungen bleiben').
Je Kapitel ein Opus-Lauf, Ausgabe NUR in scratch/straffung_20261212/. aurora2.json wird NICHT angefasst.
Automatik-Check je Kapitel: markierte Saetze woertlich drin, Szenentrenner gleich, Wortbilanz. Bei Verlust 1 Retry.
Resume ueber state.json. Notbremse: touch /tmp/aurora_samstag_stop. Deadline Sa 22:55."""
import datetime as dt, json, os, re, shutil, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import limit_gate

W = "/home/bolla/workspace"; OUT = f"{W}/scratch/straffung_20261212"; LOG = f"{W}/logs/straffung2.log"
STATE = f"{OUT}/state.json"; STOP = "/tmp/aurora_samstag_stop"
CL = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
DEADLINE = dt.datetime(2026, 12, 13, 8, 0)
M = "~/.claude/projects/-home-bolla/memory"
D = json.load(open(f"{W}/data/aurora2.json", encoding="utf-8"))
K = D["kapitel"]

def ziel_prozent(n):
    if n <= 8: return 6
    if n in (31, 37, 42): return 8
    if n == 36: return 10
    if n == 39: return 18
    return 15

def geschuetzt(n):
    t = K[n-1]["text"]; titel = K[n-1]["titel"]; s = set()
    for m in D.get("satz_markierungen", []):
        if m.get("kapitel_titel") != titel: continue
        for key in ("neu", "satz"):
            v = (m.get(key) or "").strip()
            if v and v in t: s.add(v)
    return sorted(s)

PROMPT = """AURORA II (Roman, Chris Mandel) - STRAFFUNG von Kapitel {n} ("{titel}"). Selbststaendig arbeiten, keine Rueckfragen, NICHTS in data/aurora2.json aendern.
Hintergrund: Das Buch hat im Probesatz 641 Seiten (147.661 W), Ziel ca. 125.000 W. Chris verlangt ausdruecklich: straffen OHNE Qualitaetsverlust. Humor muss in jedem Fall drin bleiben, ebenso ALLE Spannungsboegen, Wendungen, Hinweise/Raetsel, Cliffhanger, Gefuehls-Hoehepunkte.
Ziel fuer dieses Kapitel: ca. {z} % kuerzen (= ca. {zw} Woerter von {w}). Toleranz: lieber weniger kuerzen als Substanz verlieren; wenn sauber nur {zmin} Woerter gehen, ist das okay (dann im Bericht begruenden).
Vorgehen:
1) Lies {M}/feedback_aurora_ii_humor_standard.md, feedback_aurora_ii_leicht_lesbar.md, feedback_aurora_zahlen_exakt.md, feedback_blaue_markierung_vorschlaege.md, feedback_mp_satzuebernahme_nie_verlust.md, {W}/scratch/aurora2_kuerzung/chris_korrekturprofil.md, und falls vorhanden {W}/scratch/aurora2_kuerzung/inventur_kap{n:02d}.md (Alt-Nummer kann abweichen, nach Titel zuordnen).
2) Kapiteltext: python3 -c "import json;print(json.load(open('{W}/data/aurora2.json'))['kapitel'][{i}]['text'])" . Zusaetzlich die Chris-Markierungen: 'satz_markierungen' und 'lesemarken' fuer dieses Kapitel.
3) Kuerze NUR: Nacherzaehlungen von bereits Bekanntem, Nachdenk-Schleifen, doppelte Erklaerung einer Pointe, Reaktionsbeschreibungen in Serie (Marlie sah, nickte, atmete aus ...), ueberzaehlige Dialog-Tags/Zwischenbeschreibungen, Kulissen- und Ablaufdetails ohne Funktion, Ketten gleichartiger Beats (3 -> 2), Wiederholungen derselben Formel, Fuellsaetze. Auch Satz-Verdichten (gleicher Inhalt, weniger Woerter) ist erlaubt, auf gleichem Sprachniveau (literarisch, nicht verflachen, nichts glatt buegeln).
   TABU: jeden Humor-Moment/Running-Gag-Auftritt (auch kleine Pointen, Lenis/Jonas-Liste, AURORAs trockene Zeilen), jede Wendung, jeden Hinweis der spaeter gebraucht wird, Szenenanfaenge/-enden mit Hook, Zahlen/Daten/Uhrzeiten/Namen, Kapitelkopf-Zeitangaben, den Kapitelschluss. Keine neuen Fakten, keine neuen Figuren, nichts dazudichten. Formatierung (**fett** fuer AURORA-Zeilen, *kursiv*, »« , '---' als Szenentrenner) exakt wie im Original.
   GESCHUETZTE SAETZE (muessen woertlich im neuen Text stehen, an gleicher Position):
{prot}
4) Schreibe den GESAMTEN neuen Kapiteltext nach {OUT}/kap{n:02d}.txt (nur Text, gleiche Struktur wie Original inkl. evtl. Titelzeile) und einen Bericht {OUT}/kap{n:02d}_bericht.md: Woerter alt/neu, die groesseren Kuerzungen als Liste (je 1 Zeile: Stelle -> was entfaellt -> warum ohne Verlust), und eine Zeile 'Humor/Spannung/Wendungen: unberuehrt' mit Begruendung.
5) Antwort: max. 3 Zeilen.{retry}"""

def log(msg):
    line = f"[{dt.datetime.now().strftime('%d.%m. %H:%M:%S')}] {msg}"; print(line, flush=True)
    open(LOG, "a", encoding="utf-8").write(line + "\n")

def stop_reason():
    if os.path.exists(STOP): return "Notbremse"
    if dt.datetime.now() >= DEADLINE: return "Deadline"
    q = limit_gate.quota() or {}
    if float(q.get("seven_day_pct") or 0) >= 97: return f"Woche {q.get('seven_day_pct')}"
    return None

def pruefe(n):
    p = f"{OUT}/kap{n:02d}.txt"
    if not os.path.exists(p): return None, ["Datei fehlt"]
    neu = open(p, encoding="utf-8").read(); alt = K[n-1]["text"]; probs = []
    miss = [s for s in geschuetzt(n) if s not in neu]
    if miss: probs.append("markierte Saetze fehlen: " + " || ".join(m[:80] for m in miss))
    if neu.count("\n---") != alt.count("\n---"): probs.append("Szenentrenner-Zahl geaendert")
    wa, wn = len(alt.split()), len(neu.split())
    if wn > wa * 0.97: probs.append(f"kaum gekuerzt ({wa}->{wn})")
    if wn < wa * 0.70: probs.append(f"zu stark gekuerzt ({wa}->{wn})")
    for zahl in re.findall(r"\b\d{1,2}:\d{2}\b", alt):
        if zahl not in neu: probs.append(f"Uhrzeit {zahl} fehlt")
    return (wa, wn), probs

def main():
    os.makedirs(OUT, exist_ok=True)
    st = json.load(open(STATE)) if os.path.exists(STATE) else {"done": [], "problem": {}}
    order = sorted(range(1, len(K)+1), key=lambda n: -len(K[n-1]["text"].split()) * ziel_prozent(n))
    q0 = limit_gate.quota() or {}
    log(f"START 5h {q0.get('five_hour_pct')} %, Woche {q0.get('seven_day_pct')} %")
    for n in order:
        if n in st["done"]: continue
        why = stop_reason()
        if why: log(f"STOPP vor Kap. {n}: {why}"); break
        w = len(K[n-1]["text"].split()); z = ziel_prozent(n)
        retry = ""
        for versuch in (1, 2):
            prot = "\n".join(f"   - {s}" for s in geschuetzt(n)) or "   (keine)"
            prompt = PROMPT.format(n=n, i=n-1, titel=K[n-1]["titel"], z=z, zw=int(w*z/100), zmin=int(w*0.05), w=w, M=M, W=W, OUT=OUT, prot=prot, retry=retry)
            log(f"-> Kap. {n} (Versuch {versuch}, {w} W, Ziel {z} %)")
            try:
                r = limit_gate.run([CL, "-p", "--model", "opus", "--allowedTools", "Read,Write,Edit,Bash,Glob,Grep"], input=prompt, capture_output=True, text=True, timeout=3600)
                log(f"   rc={r.returncode} {(r.stdout or '')[-200:].strip()!r}")
            except Exception as e:
                log(f"   Fehler {e!r}"); continue
            wn, probs = pruefe(n)
            if not probs:
                log(f"   OK {wn[0]} -> {wn[1]} ({wn[1]-wn[0]:+d})"); st["done"].append(n); st["problem"].pop(str(n), None); break
            log(f"   Pruefung: {probs}")
            retry = "\n\nKORREKTUR (erster Versuch scheiterte am Check): " + "; ".join(probs) + ". Schreibe kapNN.txt neu und behebe das."
            st["problem"][str(n)] = probs
        json.dump(st, open(STATE, "w"))
    alt = sum(len(k["text"].split()) for k in K); neu = 0
    for n in range(1, len(K)+1):
        p = f"{OUT}/kap{n:02d}.txt"
        neu += len(open(p, encoding="utf-8").read().split()) if n in st["done"] and os.path.exists(p) else len(K[n-1]["text"].split())
    log(f"ENDE fertig {len(st['done'])}/{len(K)}; Text {alt} -> {neu} W ({neu-alt:+d}), ca. {neu/230:.0f} Seiten; Probleme {st['problem']}")

if __name__ == "__main__":
    main()
