#!/usr/bin/env python3
"""AURORA II — Verstaendlichkeits-Check Kap. 36-40 VOR Chris' Lesen (Chris 30.11.2026).
Geeicht auf Chris' eigene Fragen aus Kap. 35. Ergebnis als BLAUE Vorschlaege (einschub_vorschlaege, ablehnen = Original zurueck)."""
import datetime as dt, json, os, re, shutil, sys, uuid
W = "/home/bolla/workspace"
sys.path.insert(0, f"{W}/scripts")
import limit_gate  # noqa: E402
BUCH, OUT, LAUF = f"{W}/data/aurora2.json", f"{W}/scratch/versteh_20261130", "versteh_20261130"
os.makedirs(f"{OUT}/leer", exist_ok=True)
load = lambda: json.load(open(BUCH, encoding="utf-8"))

def beispiele(d):
    z = []
    for m in d["satz_markierungen"]:
        f = m.get("frage", "")
        if not m["kapitel_titel"].startswith("Kapitel 35") or m["datum"] < "2026-11-29" or f.startswith("Nicht witzig"):
            continue
        f = "verstehe ich nicht" if f.startswith("Verstehe ich nicht") else f
        z.append(f"- Stelle: {m['satz'][:160]!r} -> Frage des Autors: {f[:120]}")
    return "\n".join(z)

def prompt(d, i):
    k = d["kapitel"][i]
    summ = "\n".join(f"{x['titel'][:11]}: {(x.get('zusammenfassung') or '')[:450]}" for x in d["kapitel"][:i])
    maxp = min(18, max(5, len(k["text"].split()) // 280))
    return maxp, f"""Der Autor liest gleich dieses Kapitel seines Romans AURORA II und stolpert oft ueber Verstaendlichkeit. Finde VORHER die Stellen, an denen er haengen wird.
Seine echten Fragen aus dem Kapitel davor zeigen, wo er stolpert (unklarer Bezug wie 'welcher Satz?', 'wer sind sie?', 'was?'; verknappte Dialogzeilen; raetselhafte Bildsprueche; ploetzlich auftauchende Personen; Wissen aus Band I; Logikspruenge):
{beispiele(d)}

REGELN:
- Literarisches Niveau halten, nichts glaetten. Aendere nur, was auch nach aufmerksamem Lesen nicht aufgeht. Absichtliche Spannungsraetsel, die spaeter aufgeloest werden, bleiben.
- Ganze, klare Saetze. Bezuege benennen. Keine neuen Fakten erfinden, nichts Spaeteres vorwegnehmen. Band I NICHT als bekannt voraussetzen.
- Hoechstens {maxp} Funde, die wichtigsten zuerst. Weniger ist in Ordnung.
- 'zitat': woertlich (jedes Zeichen inkl. » « ** *), genau einmal im Kapitel, so kurz wie moeglich. 'ersatz': ersetzt das Zitat komplett; Zahlen, Daten, Namen bleiben erhalten. Keine Ueberlappungen.

WAS BISHER GESCHAH (Zusammenfassungen):
{summ}

ENDE VORKAPITEL: ...{d['kapitel'][i-1]['text'][-2500:]}

=== {k['titel']} ===
{k['text']}
=== ENDE ===

Antworte NUR als JSON: {{"funde":[{{"zitat":"...","ersatz":"...","begruendung":"1 kurzer Satz: was unklar war"}}]}}"""

for n in range(36, 41):
    d = load()
    i = next(x for x, k in enumerate(d["kapitel"]) if k["titel"].startswith(f"Kapitel {n}:"))
    if any(e.get("art_lauf") == LAUF and e["kapitel_titel"] == d["kapitel"][i]["titel"] for e in d["einschub_vorschlaege"]):
        continue
    maxp, p = prompt(d, i)
    f = f"{OUT}/kap{n}.json"
    if os.path.exists(f):
        j = json.load(open(f))
    else:
        r = limit_gate.run([f"{os.path.expanduser('~')}/.local/bin/claude", "-p", "--model", "opus", "--output-format", "json", "--tools", "",
                            "--strict-mcp-config", "--setting-sources", "", "--system-prompt",
                            "Du bist ein sorgfaeltiger Lektor fuer deutsche Romane. Du antwortest ausschliesslich mit einem JSON-Objekt."],
                           input=p, timeout=1500, cwd=f"{OUT}/leer")
        try:
            res = json.loads(r.stdout)
            assert not res.get("is_error"), res.get("result")
            t = res["result"]
            j = json.loads(t[t.index("{"):t.rindex("}") + 1])
        except Exception as ex:
            sys.exit(f"Kap {n}: FEHLER rc={r.returncode} {str(ex)[:200]} {r.stderr[:200]}")
        json.dump(j, open(f, "w"), ensure_ascii=False, indent=1)
    d = load()  # frisch direkt vor dem Schreiben
    k = d["kapitel"][i]
    text = k["text"]
    offen = [e["text"] for e in d["einschub_vorschlaege"] if e["kapitel_titel"] == k["titel"] and e.get("status") not in ("uebernommen", "abgelehnt")]
    shutil.copy2(BUCH, f"{W}/backups/aurora2_vor_versteh_kap{n}_{dt.datetime.now():%Y%m%d_%H%M%S}.json")
    ok, weg = 0, []
    for p_ in j.get("funde", [])[:maxp]:
        z, e = (p_.get("zitat") or "").strip(), (p_.get("ersatz") or "").strip()
        if not z or not e or z == e or text.count(z) != 1:
            weg.append(("nicht eindeutig", z[:60])); continue
        a, b = text.index(z), text.index(z) + len(z)
        if any(o in text and a < text.index(o) + len(o) and text.index(o) < b for o in offen):
            weg.append(("ueberlappt offenen blauen Vorschlag", z[:60])); continue
        if not set(re.findall(r"\d+", z)) <= set(re.findall(r"\d+", e)):
            weg.append(("Zahl faellt weg", z[:60])); continue
        neu = text.replace(z, e, 1)
        if neu.count(e) != 1:
            weg.append(("Ersatz nicht eindeutig", z[:60])); continue
        text = neu; offen.append(e); ok += 1
        d["einschub_vorschlaege"].append({"id": f"ei-versteh-{n}-{uuid.uuid4().hex[:6]}", "label": "Verständlichkeit", "art_lauf": LAUF,
            "kapitel_titel": k["titel"], "text": e, "ersetzt": z, "begruendung": p_.get("begruendung", ""), "status": "wartet",
            "erstellt_am": dt.datetime.now().strftime("%Y-%m-%d %H:%M")})
    if ok:
        k["text"] = text
        d.setdefault("statistik", {})["woerter_gesamt"] = sum(len(x["text"].split()) for x in d["kapitel"])
        tmp = BUCH + ".tmp_versteh"
        json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        os.replace(tmp, BUCH)
    print(f"Kap {n}: {ok} eingebaut, verworfen {weg}", flush=True)
print("FERTIG", flush=True)
