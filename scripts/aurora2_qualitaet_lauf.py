#!/usr/bin/env python3
"""AURORA II — Qualitaetslauf Kap. 25-38 (Chris 05.12.2026: "alles haben, im Hintergrund, bis ca. 20:00 Luft lassen,
nach 23:00 im 5h-Rhythmus weiter bis alles durch ist").

Phasen (je Kapitel ein `claude -p`-Aufruf, Ergebnis als BLAUE Einschuebe, ablehnen = Original zurueck):
  kont    Kontinuitaet Kap. 38 -> 25   (opus)   Widersprueche zu frueheren Kapiteln/Kanon/Glossar/Zeitregime, Zaehlungen
  versteh Verstaendnis  Kap. 38 -> 28   (opus)   Stellen, an denen ein aufmerksamer Leser haengen bleibt
  straff  Straffung     Kap. 38 -> 30   (sonnet) Nebenschauplaetze kuerzen (max. 4 je Kapitel)
  humor   Humor         Kap. 38 -> 33   (opus)   max. 2 trockene Pointen, nie an emotionalen Gipfeln
Regeln: limit_gate (heavy), Gate-Override bis 20:00 am Lauftag 67/80 %, ab 20:00 Sa-Nacht-Werte 82/95;
        spaeter Policy-Standard. Manifest: jede Aufgabe schreibt scratch/qualitaet_20261205/<phase>_k<n>.json.
Stopp: touch /tmp/aurora_qualitaet_stop. Status: MP Jobs (job_status) + logs/aurora2_qualitaet.log.
"""
import datetime as dt, json, os, re, shutil, sys, time, uuid
W = "/home/bolla/workspace"
sys.path.insert(0, f"{W}/scripts")
import limit_gate  # noqa: E402
import limit_policy  # noqa: E402
try:
    from job_status import report  # noqa: E402
except Exception:  # pragma: no cover
    report = lambda *a, **k: None

BUCH = f"{W}/data/aurora2.json"
OUT = f"{W}/scratch/qualitaet_20261205"
LOG = f"{W}/logs/aurora2_qualitaet.log"
STOP = "/tmp/aurora_qualitaet_stop"
LOCK = "/tmp/aurora_qualitaet.lock"
DAY0 = dt.date(2026, 12, 5)
CLAUDE = f"{os.path.expanduser('~')}/.local/bin/claude"
os.makedirs(f"{OUT}/leer", exist_ok=True)
JOB = ("aurora2-qualitaet", "AURORA II Qualitätslauf Kap. 25–38")

PHASEN = [  # (phase, kapitel, modell, max_funde, zahlencheck, label, aufgabe)
    ("kont", range(38, 24, -1), "opus", 10, False, "Kontinuität", None),
    ("versteh", range(38, 27, -1), "opus", 14, True, "Verständlichkeit", None),
    ("straff", range(38, 29, -1), "sonnet", 4, False, "Straffung", None),
    ("humor", range(38, 32, -1), "opus", 2, True, "Humor", None),
]
SYSTEM = "Du bist ein sorgfaeltiger Lektor fuer deutsche Romane. Du antwortest ausschliesslich mit einem JSON-Objekt."


def log(m):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {m}\n")
    print(m, flush=True)


load = lambda: json.load(open(BUCH, encoding="utf-8"))


def set_gate_env():
    """Chris: bis ca. 20:00 am Lauftag Luft lassen (67/80), danach Sa-Nacht-Werte; ab So gilt die Policy."""
    now = dt.datetime.now()
    for k in ("LIMIT_GATE_5H", "LIMIT_GATE_HARD"):
        os.environ.pop(k, None)
    if now.date() == DAY0 and now.hour >= 20:
        os.environ["LIMIT_GATE_5H"], os.environ["LIMIT_GATE_HARD"] = "82", "95"


def week_wait():
    """Woche fast voll (>= 97 %) -> bis zum Wochenreset warten (kein Verbrauchsende mitten im Schritt)."""
    q = limit_gate.quota() or {}
    if (q.get("seven_day_pct") or 0) >= 97:
        s = (q.get("reset_hours") or 0) * 3600 + (q.get("reset_minutes") or 5) * 60 + 180
        log(f"Woche {q.get('seven_day_pct')} % -> warte {s//60} min bis Wochenreset")
        time.sleep(s)


# ---------- Kontext ----------
def kontext(d, i):
    k = d["kriterien"]
    summ = "\n".join(f"{x['titel'][:12]}: {(x.get('zusammenfassung') or '')[:450]}" for x in d["kapitel"][:i])
    gl = "\n".join(f"- {g['name']} ({g.get('kategorie','')}): {(g.get('beschreibung') or '')[:150]}" for g in d.get("glossar", [])[:140])
    kanon = "\n".join("- " + c for c in d.get("kanon", []))
    return f"""KANON (verbindliche Fakten des Buchs):
{kanon}

ZEITREGIME:
{str(k.get('zeitregime'))[:1500]}

FIGUREN-KONTINUITAET:
{str(k.get('figuren_kontinuitaet'))[:1000]}

GLOSSAR (Kurzform):
{gl}

ZUSAMMENFASSUNGEN DER VORKAPITEL:
{summ}"""


FORMAT = """FORMATREGELN DES BUCHS (unbedingt erhalten, in zitat UND ersatz): »…« = gesprochene Rede; **fett** = alles Geschriebene/AURORAs Schirmzeilen/Schriftstuecke; *kursiv* = Zitate aus Dokumenten, Betonung, Gedanken, Szenenkoepfe, Listenzeilen. AURORA spricht nie laut. Listenbloecke (Zeilen mit *1 · Name*) nicht umbauen."""

REGELN = """ALLGEMEINE REGELN:
- Literarisches Niveau halten, nichts glaetten, keine neuen Fakten erfinden, nichts Spaeteres vorwegnehmen, Band I nicht als bekannt voraussetzen.
- 'zitat': woertlich aus dem Kapitel (jedes Zeichen inkl. » « ** *), genau EINMAL im Kapitel vorkommend, so kurz wie moeglich (aber eindeutig). 'ersatz' ersetzt das Zitat komplett. Keine Ueberlappungen zwischen Funden.
- Sauberer Befund vor Quantitaet: weniger ist in Ordnung, leeres Ergebnis ebenfalls."""


def aufgabe(phase, d, i, n, maxf):
    k = d["kapitel"][i]
    kopf = kontext(d, i)
    ende_vor = d["kapitel"][i - 1]["text"][-2500:] if i else ""
    kap = f"ENDE VORKAPITEL: ...{ende_vor}\n\n=== {k['titel']} ===\n{k['text']}\n=== ENDE ==="
    if phase == "kont":
        spez = f"""AUFGABE: Kontinuitaets-Check. Finde in diesem Kapitel WIDERSPRUECHE (a) zu frueheren Kapiteln laut Zusammenfassungen, (b) zum Kanon/Glossar/Zeitregime, (c) im Kapitel selbst, (d) bei Zaehlungen (Zeilen, Listen, Fragen, Wochen, Alter, Stunden, Anzahl Personen), Daten/Wochentagen (Kalender 2026; 10.10. = Samstag), Namen/Schreibweisen, wer was wann weiss. Der Autor hat gerade in Kap. 38 genau so einen Fehler gefunden ("zum ersten Mal geschrieben" gegen vier aeltere Zeilen).
Nur WIRKLICHE Widersprueche; Absichtliches (Luegen, Irrtuemer von Figuren, Raetsel) ist kein Fehler. Fuer jeden sicher loesbaren Fund: minimale Korrektur als zitat/ersatz (Begruendung nennt die Gegenstelle: Kapitelnummer + was dort steht). Wenn unklar ist, welche Seite stimmt: KEINE Rueckfrage, sondern trotzdem ein Fund mit der plausibelsten Variante (Korrektur ausschliesslich in DIESEM Kapitel); die Alternative und noetige Pruefungen in anderen Kapiteln ("Pruefen: Kap. X ...") nennst du in 'begruendung'. Der Autor entscheidet nur per Annehmen/Ablehnen des blauen Vorschlags.
Hoechstens {maxf} Funde."""
    elif phase == "versteh":
        bs = []
        for m in d["satz_markierungen"]:
            if not any(m["kapitel_titel"].startswith(f"Kapitel {x}:") for x in (35, 36, 37, 38)) or m["datum"] < "2026-11-29":
                continue
            f = m.get("frage", "")
            if f.startswith("Nicht witzig"):
                continue
            f = "verstehe ich nicht" if f.startswith("Verstehe ich nicht") else f
            bs.append(f"- Stelle: {m['satz'][:150]!r} -> Frage des Autors: {f[:110]}")
        bs += ["- Kap. 38: 'Das mit den 5 Zeilen verstehe ich nicht ... was ist die 4, warum schaut der Mann mit dem Becher auf die 4, was ist 5' (Zaehlungen/Bezuege nicht ausbuchstabiert)",
               "- Kap. 38: 'zwei Unterschriften', 'dreizehnte Frage' ohne Erinnerung; 'sie' ohne klaren Bezug (Kleine/Grosse)"]
        spez = f"""AUFGABE: Verstaendlichkeits-Check. Der Autor liest das Kapitel als Leser und stolpert oft. Finde VORHER die Stellen, an denen er haengen wird. Seine echten Fragen zeigen das Muster:
{chr(10).join(bs[:40])}
Typisch: unklarer Bezug ('welcher Satz?', 'wer sind sie?'), verknappte Dialogzeilen, raetselhafte Bildsprueche, ploetzlich auftauchende Personen, Wissen aus Band I, Logiksprueng, Zaehlungen/Listen die der Leser mitzaehlen muss, Rueckbezuege ohne Erinnerungsanker. Absichtliche Spannungsraetsel, die spaeter aufgeloest werden, bleiben. Ersatz: ganze klare Saetze, Bezuege benennen, gleiches Sprachniveau; Zahlen/Daten/Namen bleiben erhalten.
Hoechstens {maxf} Funde, wichtigste zuerst."""
    elif phase == "straff":
        spez = f"""AUFGABE: Straffung. Der Autor findet, es gibt zu viele NEBENSCHAUPLAETZE. Finde bis zu {maxf} Passagen (Absatz bis Szenenteil), die den Hauptfaden dieses Kapitels (siehe Zusammenfassung: {k.get('zusammenfassung','')}) nicht tragen: Nebenfiguren-Anekdoten, Rueckblenden ohne Funktion, doppelte Erklaerungen, zusaetzliche Belege/Pointen-Ketten. NICHT streichen: Humor der Hauptfiguren, Einschuebe/Listenbloecke, Passagen mit Fakten, die spaeter noch gebraucht werden (laut Zusammenfassungen), emotionale Gipfel. Insgesamt hoechstens ~8 % des Kapitels.
FORM DER STREICHUNG: 'zitat' = die zu streichende Passage PLUS der unmittelbar folgende Satz (woertlich, zusammenhaengend); 'ersatz' = nur dieser folgende Satz (bei Bedarf minimal angepasst, damit der Uebergang traegt). Pruefe, dass im Rest des Kapitels nichts auf die gestrichene Passage verweist (Personen/Gegenstaende, die nur dort eingefuehrt wurden); nenne in 'begruendung' den Nutzen und moegliche Verweise in anderen Kapiteln ("Verweise pruefen: ...")."""
    else:  # humor
        spez = f"""AUFGABE: Humor. Humor-Standard des Buchs: {str(d['kriterien']['humor'])[:1800]}
Der Autor findet, dass der Humor in den spaeten Kapiteln zu kurz kommt (Kap. 38: ab Abschnitt 8 praktisch trocken). Schlage hoechstens {maxf} trockene, warmherzige Pointen vor, nur an Stellen, an denen sie dem Ernst nicht schaden (NICHT an emotionalen Gipfeln, Verlust, Angst; Kap. 38: Hasen-Erkenntnis, Maria, AURORAs Scham). Humor aus Charakter/Situation, im Ton der Figur, 1-2 Saetze, bestehende Pointen nicht ueberbieten. 'zitat' = Satz/kurzer Absatz, nach dem/in den die Pointe kommt; 'ersatz' = derselbe Text plus Pointe. Ist das Kapitel schon humorvoll genug oder ernst bis zum Schluss gewollt: leere Liste."""
    p = f"""{spez}

{FORMAT}
{REGELN}

{kopf}

{kap}

Antworte NUR als JSON: {{"funde":[{{"zitat":"...","ersatz":"...","begruendung":"1-2 kurze Saetze"}}]}}"""
    return p


def anwenden(phase, n, j, maxf, zahlen, label, lauf):
    d = load()
    i = next(x for x, k in enumerate(d["kapitel"]) if k["titel"].startswith(f"Kapitel {n}:"))
    k = d["kapitel"][i]
    text = k["text"]
    offen = [e["text"] for e in d["einschub_vorschlaege"] if e["kapitel_titel"] == k["titel"] and e.get("status") in ("wartet", "korrektur_angefragt")]
    shutil.copy2(BUCH, f"{W}/backups/aurora2_vor_{phase}_kap{n}_{dt.datetime.now():%Y%m%d_%H%M%S}.json")
    ok, weg = 0, []
    for p_ in j.get("funde", [])[:maxf]:
        z, e = (p_.get("zitat") or "").strip(), (p_.get("ersatz") or "").strip()
        if not z or not e or z == e or text.count(z) != 1:
            weg.append(("nicht eindeutig", z[:50])); continue
        a, b = text.index(z), text.index(z) + len(z)
        if any(o and o in text and a < text.index(o) + len(o) and text.index(o) < b for o in offen):
            weg.append(("ueberlappt offenen Vorschlag", z[:50])); continue
        if zahlen and not set(re.findall(r"\d+", z)) <= set(re.findall(r"\d+", e)):
            weg.append(("Zahl faellt weg", z[:50])); continue
        if z.count("**") % 2 or e.count("**") % 2 or z.replace("**", "").count("*") % 2 != e.replace("**", "").count("*") % 2:
            weg.append(("Sternchen unausgewogen", z[:50])); continue
        if phase == "straff" and len(z) - len(e) > 0.1 * len(text):
            weg.append(("zu grosse Streichung", z[:50])); continue
        neu = text.replace(z, e, 1)
        if neu.count(e) != 1:
            weg.append(("Ersatz nicht eindeutig", z[:50])); continue
        text = neu; offen.append(e); ok += 1
        d["einschub_vorschlaege"].append({"id": f"ei-q{phase}-{n}-{uuid.uuid4().hex[:6]}", "label": label, "art_lauf": lauf,
            "kapitel_titel": k["titel"], "text": e, "ersetzt": z, "begruendung": p_.get("begruendung", ""), "status": "wartet",
            "erstellt_am": dt.datetime.now().strftime("%Y-%m-%d %H:%M")})
    if ok:
        k["text"] = text
        d.setdefault("statistik", {})["woerter_gesamt"] = sum(len(x["text"].split()) for x in d["kapitel"])
        tmp = BUCH + ".tmp_qual"
        json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        os.replace(tmp, BUCH)
    for h in j.get("hinweise", []) or []:
        with open(f"{OUT}/BERICHT_hinweise.md", "a", encoding="utf-8") as f:
            f.write(f"- [{phase} Kap. {n}] {h}\n")
    log(f"{phase} Kap {n}: {ok} eingebaut, verworfen {weg}")
    return ok


def hinweis_phase():
    """Alte/uebrige Hinweise aus BERICHT_hinweise.md in blaue Vorschlaege umwandeln (Chris 05.12.: Entscheidungen immer blau, nie im Chat)."""
    rep, donef = f"{OUT}/BERICHT_hinweise.md", f"{OUT}/hinw_done.json"
    if not os.path.exists(rep):
        return
    done = set(json.load(open(donef))) if os.path.exists(donef) else set()
    gruppen = {}
    for ln in open(rep, encoding="utf-8"):
        m = re.match(r"- \[(\w+) Kap\. (\d+)\] (.+)", ln.strip())
        if m and ln.strip() not in done:
            gruppen.setdefault(int(m.group(2)), []).append(ln.strip())
    for n, zeilen in sorted(gruppen.items(), reverse=True):
        if os.path.exists(STOP):
            return
        d = load()
        i = next(x for x, k in enumerate(d["kapitel"]) if k["titel"].startswith(f"Kapitel {n}:"))
        spez = ("AUFGABE: Der Autor will KEINE Rueckfragen. Zu jedem der folgenden Hinweise (unsichere Befunde eines Kontinuitaets-Checks) liefere eine konkrete Bestloesung als blauen Vorschlag: "
                "waehle die plausibelste Variante und korrigiere ausschliesslich in DIESEM Kapitel (nur den betroffenen Satz, minimal). Alternative und noetige Pruefungen in anderen Kapiteln nennst du in 'begruendung' (\"Alternative: ...; Pruefen: Kap. X\"). "
                "Ist der Hinweis bei genauem Hinsehen kein Fehler oder nicht in diesem Kapitel loesbar, lass ihn weg. Hinweise:\n" + "\n".join(zeilen))
        p = f"{spez}\n\n{FORMAT}\n{REGELN}\n\n{kontext(d, i)}\n\nENDE VORKAPITEL: ...{d['kapitel'][i-1]['text'][-2500:]}\n\n=== {d['kapitel'][i]['titel']} ===\n{d['kapitel'][i]['text']}\n=== ENDE ===\n\nAntworte NUR als JSON: {{\"funde\":[{{\"zitat\":\"...\",\"ersatz\":\"...\",\"begruendung\":\"...\"}}]}}"
        f = f"{OUT}/hinw_k{n}_{len(done)}.json"
        for versuch in (1, 2, 3):
            week_wait(); set_gate_env()
            try:
                r = limit_gate.run([CLAUDE, "-p", "--model", "opus", "--output-format", "json", "--tools", "", "--strict-mcp-config",
                                    "--setting-sources", "", "--system-prompt", SYSTEM], input=p, timeout=1800, cwd=f"{OUT}/leer", heavy=True)
            except Exception as ex:
                log(f"hinw Kap {n}: Ausnahme {str(ex)[:120]}"); time.sleep(120); continue
            if r.returncode == limit_gate.RC_LIMIT:
                log(f"hinw Kap {n}: Gate -> 30 min"); time.sleep(1800); continue
            try:
                res = json.loads(r.stdout); assert not res.get("is_error"), res.get("result")
                t = res["result"]; j = json.loads(t[t.index("{"):t.rindex("}") + 1])
                json.dump(j, open(f, "w"), ensure_ascii=False, indent=1)
                anwenden("hinw", n, j, 10, False, "Kontinuität (Entscheidung)", "q_hinw_20261205")
                done |= set(zeilen); json.dump(sorted(done), open(donef, "w"), ensure_ascii=False)
                break
            except Exception as ex:
                log(f"hinw Kap {n}: Versuch {versuch} Fehler {str(ex)[:120]}"); time.sleep(90)


def main():
    if os.path.exists(LOCK):
        try:
            os.kill(int(open(LOCK).read().strip()), 0); sys.exit("laeuft schon")
        except (ValueError, ProcessLookupError, PermissionError, OSError):
            pass
    open(LOCK, "w").write(str(os.getpid()))
    aufg = [(ph, n, mod, mx, zc, lab) for ph, rng, mod, mx, zc, lab, _ in PHASEN for n in rng]
    total = len(aufg)
    log(f"START {total} Aufgaben")
    report(*JOB, "laeuft", f"0/{total} gestartet")
    hinweis_phase()
    done = fehl = 0
    for idx, (ph, n, mod, mx, zc, lab) in enumerate(aufg, 1):
        if os.path.exists(STOP):
            log("STOP-Datei -> Ende"); report(*JOB, "ok", f"gestoppt bei {idx-1}/{total}"); return
        f = f"{OUT}/{ph}_k{n}.json"
        lauf = f"q_{ph}_20261205"
        d = load()
        if any(e.get("art_lauf") == lauf and e["kapitel_titel"].startswith(f"Kapitel {n}:") for e in d["einschub_vorschlaege"]) and os.path.exists(f):
            done += 1; continue
        if os.path.exists(f):
            j = json.load(open(f))
        else:
            j = None
            for versuch in (1, 2, 3):
                week_wait(); set_gate_env()
                i = next(x for x, k in enumerate(d["kapitel"]) if k["titel"].startswith(f"Kapitel {n}:"))
                try:
                    r = limit_gate.run([CLAUDE, "-p", "--model", mod, "--output-format", "json", "--tools", "", "--strict-mcp-config",
                                        "--setting-sources", "", "--system-prompt", SYSTEM], input=aufgabe(ph, d, i, n, mx),
                                       timeout=1800, cwd=f"{OUT}/leer", heavy=True)
                except Exception as ex:
                    log(f"{ph} Kap {n}: Ausnahme {str(ex)[:150]}"); time.sleep(120); continue
                if r.returncode == limit_gate.RC_LIMIT:
                    log(f"{ph} Kap {n}: Gate/Woche -> 30 min Pause ({r.stderr[:100]})"); time.sleep(1800); continue
                try:
                    res = json.loads(r.stdout)
                    assert not res.get("is_error"), res.get("result")
                    t = res["result"]
                    j = json.loads(t[t.index("{"):t.rindex("}") + 1])
                    break
                except Exception as ex:
                    log(f"{ph} Kap {n}: Versuch {versuch} Fehler {str(ex)[:150]} rc={r.returncode} {r.stderr[:120]}")
                    time.sleep(90)
            if j is None:
                fehl += 1; log(f"{ph} Kap {n}: AUFGEGEBEN"); continue
            json.dump(j, open(f, "w"), ensure_ascii=False, indent=1)
        anwenden(ph, n, j, mx, zc, lab, lauf)
        done += 1
        report(*JOB, "laeuft", f"{done}/{total} fertig (zuletzt {lab} Kap. {n}); Fehler {fehl}")
    hinweis_phase()
    log(f"FERTIG {done}/{total}, Fehler {fehl}")
    report(*JOB, "ok" if not fehl else "fehler", f"{done}/{total} fertig, {fehl} aufgegeben. Blaue Vorschläge in MP; Hinweise: scratch/qualitaet_20261205/BERICHT_hinweise.md")
    try: os.remove(LOCK)
    except OSError: pass


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--prompt":     # Trockenlauf: Prompt ausgeben (0 Tokens)
        ph, n = sys.argv[2], int(sys.argv[3]); d = load()
        i = next(x for x, k in enumerate(d["kapitel"]) if k["titel"].startswith(f"Kapitel {n}:"))
        p = aufgabe(ph, d, i, n, 5); print(len(p), "Zeichen"); print(p[:2500]); sys.exit()
    main()
