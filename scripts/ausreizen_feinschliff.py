#!/usr/bin/env python3
"""Letzter Feinschliff AURORA II vor Veroeffentlichung (Chris 11.12.2026: "super letzter Feinschliff, Humor und
emotionale Stellen schaerfen", bis Sa 12.12. 23:00, im 5h-Fenster Luft lassen).

Ablauf: Humor/Gefuehl/Verstaendnis je Kapitel (Kandidaten) -> strenge Jury -> nur die besten blau (je Haelfte)
-> Tippfehler-Durchgang (eindeutige Kleinigkeiten direkt, Rest blau) -> KDP-Angaben -> EN nachziehen.
5h: Start eines Schritts tagsueber nur bis 55 %, 20-22 Uhr bis 70 %, nachts / Sa ab 22 Uhr bis 95 %.
Woche: bis Sa 17:00 hoechstens 90 %, danach 98 %. Resume: Ausgabedatei da = fertig. Stopp: touch /tmp/aurora_samstag_stop"""
import datetime as dt
import difflib
import fcntl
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
from job_status import report

W = f.W
OUT = f"{W}/scratch/feinschliff_20261211"
EN = f"{W}/scratch/aurora2_en"
DEADLINE = dt.datetime(2026, 12, 12, 22, 40)
EN_AB = dt.datetime(2026, 12, 12, 17, 0)
JOB = ("ausreizen_feinschliff", "AURORA II Feinschliff")
for sub in ("ideen", "jury", "tipp", "en", "leer"):
    os.makedirs(f"{OUT}/{sub}", exist_ok=True)
f.OUT, f.LOG, f.DEADLINE = OUT, f"{W}/logs/ausreizen_feinschliff.log", DEADLINE
log, write, load = f.log, f.write, f.load
en.log, en.quota, en.OUT = log, f.quota, f"{EN}/kapitel"
os.makedirs(f"{en.OUT}/leer", exist_ok=True)


def full_quota():
    try:
        with urllib.request.urlopen("http://127.0.0.1:18790/api/claudequota", timeout=20) as r:
            return json.load(r)
    except Exception:
        return None


def caps(q):
    """(Startgrenze, Abbruchgrenze) im 5h-Fenster."""
    now = dt.datetime.now()
    ende = now + dt.timedelta(hours=q.get("five_hour_reset_hours", 5), minutes=q.get("five_hour_reset_minutes", 0))
    morgen = now.replace(hour=8, minute=0, second=0, microsecond=0)
    if now.hour >= 22:
        morgen += dt.timedelta(days=1)
    if now.weekday() == 5 and now.hour >= 22:
        return 95.0, 97.0
    if (now.hour >= 22 or now.hour < 7) and ende <= morgen:
        return 95.0, 97.0
    if 20 <= now.hour < 22:
        return 70.0, 85.0
    return 55.0, 75.0


def wait_budget(est):
    last = None
    while not f.stopped():
        q = full_quota()
        if q:
            five, week = float(q["five_hour_pct"]), float(q["seven_day_pct"])
            start, kill = caps(q)
            f.HARD_5H = en.HARD_5H = kill
            wmax = 90 if dt.datetime.now() < EN_AB else 98
            if week < wmax and five + 8 <= start:
                return True
            why = f"5h {five} % / Startgrenze {start}, Woche {week} % / {wmax}"
            if why != last:
                log("Pause: " + why)
                last = why
        time.sleep(180)
    return False


f.wait_budget = wait_budget


def ask(prompt, name):
    """JSON-Antwort von Opus. False = Ende, None = Fehlschlag."""
    t = f.claude(prompt, "opus", 8, name)
    if t is False:
        return False
    return f.as_json(t) if t else None


def anwenden(n, patch, label, blau=True):
    """Einen Vorschlag frisch geladen einbauen (Sperre gegen Korrektur-Cron). True = eingebaut."""
    z, e = (patch.get("zitat") or "").strip(), (patch.get("ersatz") or "").strip()
    with open("/tmp/aurora_korrektur.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        d = load()
        k = d["kapitel"][n - 1]
        text = k["text"]
        belegt = [x["text"] for x in d["einschub_vorschlaege"]
                  if x.get("kapitel_titel") == k["titel"] and x.get("status") == "wartet"]
        if not z or not e or z == e or text.count(z) != 1 or e in text or any(z in b or b in z for b in belegt):
            return False
        sicherung = f"{W}/backups/aurora2_vor_feinschliff_{dt.datetime.now():%Y%m%d_%H}.json"   # eine je Stunde
        if not os.path.exists(sicherung):
            shutil.copy2(f.BUCH, sicherung)
        k["text"] = text.replace(z, e, 1)
        if blau:
            d["einschub_vorschlaege"].append({
                "id": f"ei-fs-{n}-{os.urandom(3).hex()}", "label": label, "art_lauf": "feinschliff_20261211",
                "kapitel_titel": k["titel"], "text": e, "ersetzt": z, "begruendung": patch.get("begruendung", ""),
                "status": "wartet", "erstellt_am": f"{dt.datetime.now():%Y-%m-%d %H:%M}"})
        write(f.BUCH, json.dumps(d, ensure_ascii=False, indent=2))
    return True


REGELN = (f.STIL + " Keine neuen Fakten, keine Zahlen, Daten oder Namen aendern, nichts erfinden, was nicht im Text belegt ist. "
          "Schreibweise beibehalten: »…« = gesprochene Rede, **fett** = Geschriebenes/Schirmzeilen, *kursiv* = Zitat/Gedanke.")


def ideen(n):
    ziel = f"{OUT}/ideen/kap{n:02d}.json"
    if os.path.exists(ziel):
        return True
    d = load()
    k = d["kapitel"][n - 1]
    j = ask(f"""LETZTER FEINSCHLIFF vor der Veroeffentlichung, {k['titel']} (Roman AURORA II). Das Buch ist mehrfach lektoriert und gut.
Suche nur Stellen, an denen eine kleine Aenderung einen DEUTLICHEN Gewinn bringt:
- humor: eine Pointe, die knapp verschenkt wird (falsches Wort am Ende, zu lang, nacherklaert). Trocken, aus der Figur heraus.
- gefuehl: ein bewegender Moment, der durch Erklaeren, Benennen von Gefuehlen oder einen Satz zu viel an Kraft verliert.
- unklar: NUR ein ganz krasser Fall, der auch bei langsamem Lesen nicht aufgeht.
Hoechstens 3 Vorschlaege insgesamt; keine ist ein gutes Ergebnis. Die letzten zwei Absaetze des Kapitels bleiben unberuehrt.
{REGELN}

Zum Massstab fuer den Humor (Auszug Kap. 10):
{d['kapitel'][9]['text'][:5000]}

{f.kontext(d)}

=== {k['titel']} ===
{k['text']}

Antworte NUR als JSON: {{"funde":[{{"art":"humor|gefuehl|unklar","zitat":"woertlich, genau einmal im Kapitel","ersatz":"neue Fassung","begruendung":"1 Satz fuer den Autor, ohne Fachjargon","gewinn":1-10}}]}}""",
            f"ideen {n}")
    if j is False:
        return False
    if j is None:
        return True
    text = k["text"]
    tabu = len(text) - len("\n\n".join(text.rstrip().split("\n\n")[-2:]))
    j["funde"] = [p for p in j.get("funde", []) if p.get("zitat") and text.count(p["zitat"]) == 1
                  and text.index(p["zitat"]) + len(p["zitat"]) <= tabu]
    write(ziel, json.dumps(j, ensure_ascii=False, indent=1))
    return True


def jury(name, a, b, maximal):
    ziel = f"{OUT}/jury/{name}.json"
    if os.path.exists(ziel):
        return True
    d = load()
    kand = []
    for n in range(a, b + 1):
        p = f"{OUT}/ideen/kap{n:02d}.json"
        if not os.path.exists(p):
            continue
        text = d["kapitel"][n - 1]["text"]
        for x in json.load(open(p, encoding="utf-8"))["funde"]:
            i = text.find(x.get("zitat", "\0"))
            if i >= 0:
                kand.append({**x, "nr": len(kand), "kapitel": n,
                             "umgebung": text[max(0, i - 700):i + len(x["zitat"]) + 500]})
    j = {"auswahl": []}
    if kand:
        j = ask(f"""Du bist eine STRENGE Jury. Ein Lektor schlaegt Aenderungen an einem fertigen Roman vor. Der Autor mag seinen Text
und hat wenig Zeit. Waehle hoechstens {maximal} Vorschlaege aus, bei denen die neue Fassung ZWEIFELSFREI besser ist als das Original
(Humor zuendet staerker, Gefuehl trifft tiefer, Unverstaendliches wird klar). Verwirf Geschmacksfragen, Glaettungen, alles was
die Stimme der Figur schwaecht oder der Umgebung widerspricht. {REGELN}

{json.dumps(kand, ensure_ascii=False)}

Antworte NUR als JSON: {{"auswahl":[{{"nr":Nummer,"note":1-10}}]}} - nur Noten ab 8 nennen.""", f"jury {name}")
        if j is False:
            return False
        if j is None:
            return True
    gut = sorted((x for x in j.get("auswahl", []) if x.get("note", 0) >= 8), key=lambda x: -x["note"])[:maximal]
    labels = {"humor": "Feinschliff: Humor", "gefuehl": "Feinschliff: Gefühl", "unklar": "Feinschliff: Verständlichkeit"}
    count = 0
    for x in gut:
        if isinstance(x.get("nr"), int) and 0 <= x["nr"] < len(kand):
            c = kand[x["nr"]]
            count += anwenden(c["kapitel"], c, labels.get(c.get("art"), "Feinschliff"))
    j["kandidaten"], j["blau"] = len(kand), count
    write(ziel, json.dumps(j, ensure_ascii=False, indent=1))
    log(f"jury {name}: {len(kand)} Kandidaten, {count} blau")
    return True


def kleinigkeit(z, e):
    """Eindeutige Tipp-/Zeichenfehler: hoechstens 3 Zeichen anders, keine Ziffern geaendert."""
    ops = difflib.SequenceMatcher(None, z, e, autojunk=False).get_opcodes()
    diff = sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in ops if tag != "equal")
    return diff <= 3 and re.findall(r"\d+", z) == re.findall(r"\d+", e)


def tipp(n):
    ziel = f"{OUT}/tipp/kap{n:02d}.json"
    if os.path.exists(ziel):
        return True
    d = load()
    k = d["kapitel"][n - 1]
    j = ask(f"""SCHLUSSKORREKTUR vor dem Druck, {k['titel']} (Roman AURORA II). Lies Wort fuer Wort. Melde NUR objektive Fehler:
Rechtschreibung, Zeichensetzung, Grammatik, fehlende oder doppelte Woerter, falsche Anfuehrungszeichen, kaputte *-Markierungen.
Keine Stilfragen. Absichtliche Fehler in Zitaten, Chats oder Figurenrede bleiben. Zitat so kurz wie moeglich, aber eindeutig.

=== {k['titel']} ===
{k['text']}

{f.FORMAT}""", f"tipp {n}")
    if j is False:
        return False
    if j is None:
        return True
    direkt = blau = 0
    for p in j.get("funde", []):
        if p.get("sicherheit") != "hoch":
            continue
        z, e = (p.get("zitat") or "").strip(), (p.get("ersatz") or "").strip()
        if kleinigkeit(z, e):
            p["direkt"] = anwenden(n, p, "", blau=False)
            direkt += p["direkt"]
        else:
            blau += anwenden(n, p, "Schlusskorrektur")
    write(ziel, json.dumps(j, ensure_ascii=False, indent=1))
    log(f"tipp {n}: {direkt} direkt, {blau} blau")
    return True


def kdp():
    ziel = f"{OUT}/kdp.txt"
    if os.path.exists(ziel):
        return True
    d = load()
    t = f.claude(f"""Bereite die Amazon-KDP-Angaben fuer den Roman AURORA II vor, erst Deutsch, dann American English: Buchbeschreibung
(auf Basis des fertigen Klappentexts, Humor darf vorkommen, Genre eher 'Spannungsroman' als 'Thriller', Zielgruppe zuerst Frauen),
7 Suchbegriffe, 3 passende Kategorien. STRENGES Spoilerverbot: nie erwaehnen oder andeuten, dass AURORA ein rekonstruiertes Kind
bzw. eine Tochter ist. Reiner Text ohne Markdown.

UNTERTITEL: {d['untertitel']}
KLAPPENTEXT:
{en.read(f'{W}/data/klappentext_ii_de.txt')}""", "opus", 8, "kdp")
    if t is False:
        return False
    if t:
        write(ziel, t.strip() + "\n")
        try:
            import docx
            doc = docx.Document()
            doc.styles["Normal"].font.size = docx.shared.Pt(14)
            doc.add_heading("AURORA II – Angaben für KDP", 0)
            for absatz in t.strip().split("\n"):
                doc.add_paragraph(absatz)
            doc.save("/mnt/d/OneDrive/Desktop/temp/AURORA_II_KDP_Angaben.docx")
        except Exception as e:
            log(f"kdp docx: {e}")
    return True


def warte_auf_en():
    """EN erst nachziehen, wenn Chris die blauen Vorschlaege entschieden hat - spaetestens Sa 17:00."""
    while not f.stopped() and dt.datetime.now() < EN_AB:
        if not any(x.get("status") == "wartet" for x in load()["einschub_vorschlaege"]):
            return True
        time.sleep(600)
    return not f.stopped()


def en_nach(n):
    ziel, pfad = f"{OUT}/en/kap{n:02d}.json", f"{en.OUT}/kap{n:02d}.txt"
    if os.path.exists(ziel) or not os.path.exists(pfad):
        return True
    if not wait_budget(8):
        return False
    k = load()["kapitel"][n - 1]
    text = en.read(pfad)
    r = en.call(f"""The German chapter below was revised after it had been translated. Bring the American English version fully in line
with the CURRENT German: changed, added or removed sentences, scenes and facts. Also fix remaining errors. Keep register and humor.
Return ONLY JSON: {{"patches":[{{"old":"exact passage from the ENGLISH text, occurring exactly once","new":"replacement","why":"short"}}]}}
=== NAMES ===
{en.read(f'{EN}/namensliste_entwurf.md')}
=== GLOSSARY ===
{en.read(f'{en.OUT}/glossar_zusatz.txt')}
=== CURRENT GERMAN ===
{k['titel']}

{k['text']}
=== ENGLISH ===
{text}""", DEADLINE, f"EN nach {n}")
    j = f.as_json(r) if r else None
    if j is None:
        return True
    shutil.copy2(pfad, f"{OUT}/en/kap{n:02d}.vorher.txt")
    count = 0
    for p in j.get("patches", []):
        old, new = p.get("old") or "", p.get("new") or ""
        if old and old != new and text.count(old) == 1:
            text = text.replace(old, new, 1)
            count += 1
    write(pfad, text)
    j["uebernommen"] = count
    write(ziel, json.dumps(j, ensure_ascii=False, indent=1))
    log(f"EN nach {n}: {count} Korrekturen")
    return True


def en_epilog():
    ziel = f"{OUT}/en/epilog_en.txt"
    if os.path.exists(ziel):
        return True
    if not wait_budget(8):
        return False
    d = load()
    r = en.call(f"""Translate and localize the epilogue of the novel AURORA II into American English. Output the title as first line,
then the text.\n=== NAMES ===\n{en.read(f'{EN}/namensliste_entwurf.md')}\n=== TEXT ===\n{d['epilog_titel']}\n\n{d['epilog']}""",
                DEADLINE, "EN Epilog")
    if r:
        write(ziel, r.strip() + "\n")
    return True


def tasks():
    n_all = len(load()["kapitel"])
    halb = n_all // 2
    for n in range(1, halb + 1):
        yield lambda n=n: ideen(n)
    yield lambda: jury("teil1", 1, halb, 18)
    for n in range(halb + 1, n_all + 1):
        yield lambda n=n: ideen(n)
    yield lambda: jury("teil2", halb + 1, n_all, 18)
    yield kdp
    for n in range(1, n_all + 1):
        yield lambda n=n: tipp(n)
    yield warte_auf_en
    yield en_epilog
    for n in range(n_all, 0, -1):
        yield lambda n=n: en_nach(n)


def stand():
    z = lambda sub: len([x for x in os.listdir(f"{OUT}/{sub}") if x.endswith(".json")])
    blau = sum(1 for x in load()["einschub_vorschlaege"]
               if x.get("art_lauf") == "feinschliff_20261211" and x.get("status") == "wartet")
    return f"Humor/Gefühl {z('ideen')}/42, Schlusskorrektur {z('tipp')}/42, Englisch {z('en')}/42, {blau} blau offen"


def main():
    lock = open("/tmp/ausreizen_feinschliff.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return
    if os.path.exists(f"{OUT}/fertig") or f.stopped():
        return
    log(f"START, Quota {f.quota()}")
    report(*JOB, "laeuft", "gestartet")
    for i, task in enumerate(tasks()):
        try:
            if task() is False:
                break
        except Exception as e:
            log(f"Aufgabe {i}: {type(e).__name__}: {e}")
        report(*JOB, "laeuft", stand())
    else:
        # nur fertig, wenn nichts fehlgeschlagen ist - sonst holt der Cron Luecken nach
        if all(os.path.exists(f"{OUT}/{s}/kap{n:02d}.json") for s in ("ideen", "tipp", "en") for n in range(1, 43)):
            write(f"{OUT}/fertig", str(dt.datetime.now()))
    log(f"ENDE, Quota {f.quota()}, {stand()}")
    report(*JOB, "ok", stand())


if __name__ == "__main__":
    main()
