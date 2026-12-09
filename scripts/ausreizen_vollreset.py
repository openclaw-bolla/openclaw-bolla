#!/usr/bin/env python3
"""Vollreset-Ausreizen AURORA II (Chris 08.12.2026: "zieh alles durch, verbrate so viel wie moeglich Token").
Reihenfolge: DE-Fehlerjagd + R3 38-42 (blaue Vorschlaege) -> EN 23-42 neu -> EN pruefen+direkt korrigieren
(Chris liest EN nicht) -> Rahmentexte EN, Epilog-Entwurf -> EN-Stilpass -> Reserve (2. DE-Runde).
5h: tagsueber Policy, nachts (Fensterende bis 07:30) 97 %. Wochen-60-%-Regel ist fuer diesen Lauf ausgesetzt.
Nach dem Reset-Klick laufen nur noch die Pflichtaufgaben weiter. Mail an Chris: --mail (Cron).
Stopp: touch /tmp/aurora_samstag_stop"""
import datetime as dt
import fcntl
import glob
import json
import os
import re
import shutil
import sys
import time
import urllib.request

sys.path.insert(0, "/home/bolla/workspace/scripts")
import ausreizen_fr27 as f
import ausreizen_en_sa28 as en
import limit_policy
from job_status import report

W = f.W
OUT = f"{W}/scratch/vollreset_20261208"
EN = f"{W}/scratch/aurora2_en"
STATE = f"{OUT}/state.json"
JOB = ("ausreizen_vollreset", "AURORA II Vollreset-Lauf")
DEADLINE = dt.datetime(2026, 12, 12, 22, 40)
RESET_VERFALL = dt.datetime(2026, 12, 10, 23, 0)
for sub in ("fehler", "fehler2", "r3", "en_pruef", "en_stil", "rahmen", "leer"):
    os.makedirs(f"{OUT}/{sub}", exist_ok=True)
f.OUT, f.LOG, f.DEADLINE = OUT, f"{W}/logs/ausreizen_vollreset.log", DEADLINE
log, write, load = f.log, f.write, f.load


def state():
    try:
        return json.load(open(STATE))
    except Exception:
        return {}


def save(**kw):
    s = state()
    s.update(kw)
    write(STATE, json.dumps(s, indent=1))


def full_quota():
    try:
        with urllib.request.urlopen("http://127.0.0.1:18790/api/claudequota", timeout=20) as r:
            return json.load(r)
    except Exception:
        return None


def reset_geklickt(week):
    """Wochenstand faellt deutlich unter den bisherigen Hoechstwert -> Reset ist erfolgt."""
    s = state()
    if s.get("geklickt"):
        return True
    peak = s.get("peak", 0)
    if week < peak - 20 and dt.datetime.now() < RESET_VERFALL + dt.timedelta(hours=1):
        save(geklickt=f"{dt.datetime.now():%d.%m. %H:%M}", peak_vor_klick=peak)
        log(f"Reset erkannt: Woche {peak} -> {week}")
        return True
    if week > peak:
        save(peak=week)
    return False


def hard_now(q):
    now = dt.datetime.now()
    _, hard = limit_policy.limits(now)
    ende = now + dt.timedelta(hours=q.get("five_hour_reset_hours", 5), minutes=q.get("five_hour_reset_minutes", 0))
    morgen = now.replace(hour=7, minute=30, second=0, microsecond=0)
    if now.hour >= 22:
        morgen += dt.timedelta(days=1)
    if (now.hour >= 22 or now.hour < 7) and ende <= morgen:
        return 97.0
    return hard


def wait_budget(est):
    last = None
    while not f.stopped():
        q = full_quota()
        if q:
            five, week = float(q["five_hour_pct"]), float(q["seven_day_pct"])
            reset_geklickt(week)
            hard = hard_now(q)
            f.HARD_5H = en.HARD_5H = hard
            if week < 99 and five + min(est, 12) <= hard:
                return True
            why = f"5h {five} % / Grenze {hard}, Woche {week} %"
            if why != last:
                log("Pause: " + why)
                last = why
        time.sleep(180)
    return False


def einbauen(n, patches, art, label):
    """Blaue Vorschlaege (wie fr27, aber alle Kapitel und mit Sperre gegen den Korrektur-Cron)."""
    with open("/tmp/aurora_korrektur.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        d = load()
        k = d["kapitel"][n - 1]
        text = k["text"]
        belegt = [e["text"] for e in d["einschub_vorschlaege"]
                  if e.get("kapitel_titel") == k["titel"] and e.get("status") == "wartet"]
        count = 0
        for p in patches:
            z, e = (p.get("zitat") or "").strip(), (p.get("ersatz") or "").strip()
            if not z or not e or z == e or text.count(z) != 1 or e in text or any(z in b or b in z for b in belegt):
                continue
            text = text.replace(z, e, 1)
            belegt.append(e)
            d["einschub_vorschlaege"].append({
                "id": f"ei-vr-{n}-{os.urandom(3).hex()}", "label": label, "art_lauf": "vollreset_20261208",
                "kapitel_titel": k["titel"], "text": e, "ersetzt": z, "begruendung": p.get("begruendung", ""),
                "status": "wartet", "erstellt_am": f"{dt.datetime.now():%Y-%m-%d %H:%M}"})
            count += 1
        if count:
            shutil.copy2(f.BUCH, f"{W}/backups/aurora2_vor_vollreset_kap{n}_{dt.datetime.now():%Y%m%d_%H%M%S}.json")
            k["text"] = text
            write(f.BUCH, json.dumps(d, ensure_ascii=False, indent=2))
        return count


_claude = f.claude
f.claude = lambda prompt, model, est, name: _claude(prompt, "opus", est, name)  # Budget ist da: alles mit Opus
f.wait_budget, f.einbauen = wait_budget, einbauen
en.quota = f.quota
en.log = log
en.OUT = f"{EN}/kapitel"


def ask_en(prompt, name):
    """Opus-Aufruf auf Englisch-Seite. False = Ende, None = Fehlschlag."""
    if not wait_budget(12):
        return False
    return en.call(prompt, DEADLINE, name)


def r3(n):
    ziel = f"{OUT}/r3/kap{n:02d}.json"
    if os.path.exists(ziel):
        return True
    d = load()
    k = d["kapitel"][n - 1]
    davor = "\n\n".join(f"=== {x['titel']} ===\n{x['text']}" for x in d["kapitel"][max(0, n - 7):n - 1])
    t = f.claude(f"""KONTINUITAET nach Ueberarbeitung und Kapitelteilung, {k['titel']} (Roman AURORA II). Suche NUR echte Restfehler:
Zahlen, Daten, Uhrzeiten, Namen, wer-weiss-was, Zeitformen, Bezuege an Naht- und Einfuegestellen, Wortwiederholungen.
Die Zeitlinie der frueheren Kapitel gilt (Sprung auf neun Jahre in der Nacht auf den 17.12.). Kleinstmoegliche Eingriffe.

{f.kontext(d)}

=== VORHERIGE KAPITEL ===
{davor}

=== ZU PRUEFEN: {k['titel']} ===
{k['text']}

{f.FORMAT}""", "opus", 20, f"r3 {n}")
    if t is False:
        return False
    j = f.as_json(t) if t else None
    if j is None:
        return True
    j["eingebaut"] = einbauen(n, [p for p in j.get("funde", []) if p.get("sicherheit") == "hoch"], "r3", "R3 Kontinuität")
    write(ziel, json.dumps(j, ensure_ascii=False, indent=1))
    return True


def uebersetzen(n):
    marke = f"{OUT}/en_neu_{n:02d}"
    if os.path.exists(marke):
        return True
    d = load()
    k = d["kapitel"][n - 1]
    r = ask_en(en.prompt_for(d, k), f"EN Kap {n}")
    if r is False:
        return False
    if not r:
        return True
    text, _, notes = r.partition("###NOTES###")
    if en.paras(text) < 0.9 * en.paras(k["text"]) or len(text) < 0.8 * len(k["text"]):
        log(f"EN Kap {n}: zu kurz, spaeter neu")
        return True
    write(f"{en.OUT}/kap{n:02d}.txt", text.strip() + "\n")
    write(f"{en.OUT}/kap{n:02d}.quelle", en.hashlib.sha1(k["text"].encode()).hexdigest() + "\n")
    if notes.strip():
        with open(f"{en.OUT}/glossar_zusatz.txt", "a", encoding="utf-8") as g:
            g.write(notes.strip() + "\n")
    write(marke, "ok")
    return True


def en_patch(n, ordner, auftrag):
    """Pruefung der EN-Fassung; Korrekturen werden direkt uebernommen (Chris liest EN nicht)."""
    ziel, pfad = f"{OUT}/{ordner}/kap{n:02d}.json", f"{en.OUT}/kap{n:02d}.txt"
    if os.path.exists(ziel) or not os.path.exists(pfad):
        return True
    if n >= 23 and not os.path.exists(f"{OUT}/en_neu_{n:02d}"):
        return True   # alte Fassung passt nicht mehr zum Deutschen
    d = load()
    k = d["kapitel"][n - 1]
    text = en.read(pfad)
    r = ask_en(f"""{auftrag}
Return ONLY JSON: {{"patches":[{{"old":"exact passage from the ENGLISH text, occurring exactly once","new":"replacement","why":"short"}}]}}
An empty list is a good result.
=== NAMES ===
{en.read(f'{EN}/namensliste_entwurf.md')}
=== GLOSSARY ===
{en.read(f'{en.OUT}/glossar_zusatz.txt')}
=== GERMAN ===
{k['titel']}

{k['text']}
=== ENGLISH ===
{text}""", f"{ordner} {n}")
    if r is False:
        return False
    j = f.as_json(r) if r else None
    if j is None:
        return True
    count = 0
    for p in j.get("patches", []):
        old, new = p.get("old") or "", p.get("new") or ""
        if old and new and old != new and text.count(old) == 1:
            text = text.replace(old, new, 1)
            count += 1
    if count:
        write(pfad, text)
    j["uebernommen"] = count
    write(ziel, json.dumps(j, ensure_ascii=False, indent=1))
    log(f"{ordner} {n}: {count} Korrekturen")
    return True


PRUEF = ("Proofread this American English translation of one chapter of the German novel AURORA II against the German original. "
         "Fix omissions, additions, mistranslations, wrong facts/numbers/dates, deviations from names or glossary, and clearly "
         "unidiomatic English. Intended localization is not an error. No mere style preferences.")
STIL_EN = ("You are an American fiction line editor reading this chapter as a US reader. Fix only passages that still sound "
           "translated from German, flat jokes that can work better in English, and dialogue no American would say. "
           "Keep meaning, facts and literary register (check against the German).")


def rahmen(feld):
    ziel = f"{OUT}/rahmen/{feld}_en.txt"
    if os.path.exists(ziel):
        return True
    d = load()
    quelle = en.read(f"{W}/data/klappentext_ii_de.txt") if feld == "klappentext" else d.get(feld)
    if not quelle:
        return True
    r = ask_en(f"""Translate and localize this front/back matter ("{feld}") of the novel AURORA II into American English.
Same warmth and humor; output only the text. Use the fixed names.
=== NAMES ===
{en.read(f'{EN}/namensliste_entwurf.md')}
=== TEXT ===
{quelle if isinstance(quelle, str) else json.dumps(quelle, ensure_ascii=False)}""", f"Rahmen {feld}")
    if r is False:
        return False
    if r:
        write(ziel, r.strip() + "\n")
    return True


def epilog():
    ziel = f"{OUT}/rahmen/epilog_entwurf_de.txt"
    if os.path.exists(ziel):
        return True
    d = load()
    ideen = glob.glob("/home/bolla/.claude/projects/*/memory/project_aurora_iii_ideensammlung.md")
    ende = "\n\n".join(f"=== {k['titel']} ===\n{k['text']}" for k in d["kapitel"][-5:])
    t = f.claude(f"""Schreibe einen Epilog zum Roman AURORA II: hoechstens eine Buchseite (ca. 250 Woerter), kurzer Ausblick auf
Band III mit einer offenen Frage statt neuer Handlung, nichts von Band III verraten, nichts widersprechen, einfache ganze Saetze
auf literarischem Niveau. Nur den Epilogtext ausgeben.\n\n{f.kontext(d)}\n\n{ende}\n\n=== IDEEN BAND III (nur Richtung) ===
{en.read(ideen[0]) if ideen else ''}""", "opus", 15, "epilog")
    if t is False:
        return False
    if t:
        write(ziel, t.strip() + "\n")
    return True


def fehler2(linse, a, b):
    f.OUT = f"{OUT}/zweite"
    os.makedirs(f"{f.OUT}/fehler", exist_ok=True)
    os.makedirs(f"{f.OUT}/leer", exist_ok=True)
    try:
        return f.fehler(linse, a, b)
    finally:
        f.OUT = OUT


def tasks():
    """(Pflicht?, Funktion)"""
    n_all = len(load()["kapitel"])
    for linse in f.LINSEN:
        for a in range(1, n_all + 1, 6):
            yield True, lambda x=linse, a=a: f.fehler(x, a, min(a + 5, n_all))
    for n in range(38, n_all + 1):
        yield True, lambda n=n: r3(n)
    for n in range(23, n_all + 1):
        yield True, lambda n=n: uebersetzen(n)
    for n in range(1, n_all + 1):
        yield True, lambda n=n: en_patch(n, "en_pruef", PRUEF)
    for feld in ("vorwort", "danksagung", "ueber_autor", "rezensions_bitte", "impressum", "klappentext"):
        yield True, lambda x=feld: rahmen(x)
    yield True, epilog
    for n in range(1, n_all + 1):
        yield False, lambda n=n: en_patch(n, "en_stil", STIL_EN)
    for linse in f.LINSEN:
        for a in range(4, n_all + 1, 6):
            yield False, lambda x=linse, a=a: fehler2(x, a, min(a + 5, n_all))


def mail():
    """Cron: Chris per Mail sagen, wann er den Reset klicken soll."""
    q = full_quota()
    if not q or dt.datetime.now() >= RESET_VERFALL:
        return
    week = float(q["seven_day_pct"])
    if reset_geklickt(week):
        return
    s, now = state(), dt.datetime.now()
    if not s.get("mail1") and (week >= 95 or now >= dt.datetime(2026, 12, 10, 18, 0)):
        key, betreff = "mail1", "JETZT den Limit-Reset klicken (Claude)"
    elif s.get("mail1") and not s.get("mail2") and now >= dt.datetime(2026, 12, 10, 21, 0):
        key, betreff = "mail2", "Erinnerung: Limit-Reset verfällt heute 23:00"
    else:
        return
    from outlook_oauth2 import refresh_access_token
    from send_text_mail import send_text
    send_text(refresh_access_token(), "ernstmandel@outlook.de", betreff,
              f"Hallo Chris,\n\nbitte jetzt klicken: Claude > Einstellungen > Nutzung > \"Vollständige Zurücksetzung\".\n"
              f"Der Knopf verfällt am Donnerstag, 10.12., um 23:00 Uhr.\n\nWochenstand gerade: {week:.0f} %.\n\n"
              "Danach läuft der Rest von allein weiter.\n\nBolla")
    save(**{key: f"{now:%d.%m. %H:%M}"})


def main():
    lock = open("/tmp/ausreizen_vollreset.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return
    if os.path.exists(f"{OUT}/fertig") or f.stopped():
        return
    log("Start")
    report(*JOB, "ok", "gestartet")
    for i, (pflicht, task) in enumerate(tasks()):
        # Chris 09.12.2026: Reset ist geklickt, Optionales (EN-Stil, 2. DE-Runde) laeuft trotzdem bis Sa 12.12. 22:40
        try:
            if task() is False:
                break
        except Exception as e:
            log(f"Aufgabe {i}: {type(e).__name__}: {e}")
        n_neu = len(glob.glob(f"{OUT}/en_neu_*"))
        report(*JOB, "ok", f"Schritt {i + 1}; Fehlerjagd {len(glob.glob(f'{OUT}/fehler/*[0-9].json'))}/35, "
                           f"EN neu {n_neu}/20, EN geprüft {len(glob.glob(f'{OUT}/en_pruef/*.json'))}/42")
    else:
        write(f"{OUT}/fertig", f"{dt.datetime.now()}")
    log(f"Ende, Quota {f.quota()}")


if __name__ == "__main__":
    mail() if "--mail" in sys.argv else main()
