"""Heute-Karte, Suche über alles und Job-Wächter für MP (gebaut 27.12.2026).
Eingebunden in mission_control_api.py (/api/heute, /api/suche, /api/jobs) und hugo.py (tageslage)."""
import datetime as dt
import glob, json, os, re, subprocess, threading, time, urllib.parse, urllib.request

WS = "/home/bolla/workspace"
MEM = "/home/bolla/.claude/projects/-mnt-c-WINDOWS-system32/memory"
BASIS = "http://127.0.0.1:18790"
TAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
_cache, _lock = {}, threading.Lock()


def _gemerkt(key, sek, holen):
    """Kurzer Zwischenspeicher; bei Fehlern lieber den alten Stand als gar nichts."""
    alt = _cache.get(key)
    if alt and time.time() - alt[0] < sek:
        return alt[1]
    try:
        wert = holen()
    except Exception as e:
        print(f"mp_heute {key}: {e}")
        return alt[1] if alt else None
    with _lock:
        if len(_cache) > 200:
            _cache.clear()
        _cache[key] = (time.time(), wert)
    return wert


def _api(pfad, sek=300):
    def holen():
        with urllib.request.urlopen(BASIS + pfad, timeout=20) as r:
            return json.load(r)
    return _gemerkt(pfad, sek, holen)


def _offen():
    with open(f"{WS}/data/offene_punkte.json", encoding="utf-8") as f:
        return json.load(f)


def _prio(o):
    try:
        return int(o.get("prio") or 99)
    except ValueError:
        return 99


def _zeit(e):
    # Ganztägige Termine kommen als 01:00 (Winter) bzw. 02:00 (Sommer) an
    return "" if e.get("time") in ("01:00", "02:00", "") else e["time"]


def heute(jetzt=None):
    jetzt = jetzt or dt.datetime.now()
    morgen = jetzt + dt.timedelta(days=1)
    kal = _api("/api/calendar")
    termine = []
    for e in kal or []:
        for tag, d in (("heute", jetzt), ("morgen", morgen)):
            if e.get("date") == d.strftime("%d.%m."):
                termine.append({"tag": tag, "zeit": _zeit(e), "titel": e["title"], "ort": e.get("location", "")})
    termine.sort(key=lambda t: (t["tag"] != "heute", t["zeit"]))
    geb = [{"tag": ["heute", "morgen"][b["days"]], "name": b["name"], "alter": b.get("age")}
           for b in _api("/api/birthdays", 1800) or [] if b.get("days") in (0, 1)]
    tag = jetzt.strftime("%Y-%m-%d")
    dran = [o for o in _offen() if not o.get("erledigt") and (o.get("ab") or "") <= tag
            and o["abschnitt"] in ("Zuerst", "Fällig / Fristen")]
    dran.sort(key=lambda o: (_prio(o), o["abschnitt"] == "Zuerst"))
    return {"termine": termine, "kalender_ok": kal is not None, "geburtstage": geb,
            "punkte": [{"id": o["id"], "titel": o["titel"], "gruppe": o.get("gruppe", ""),
                        "frist": o["abschnitt"] != "Zuerst"} for o in dran[:3]],
            "mehr": max(0, len(dran) - 3), "stoerungen": waechter()["probleme"]}


# ---------- Suche ----------
def _norm(t):
    t = str(t or "").lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        t = t.replace(a, b)
    return t


def _ausschnitt(text, woerter):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    n = text.lower()
    i = min([p for p in (n.find(w) for w in woerter) if p >= 0], default=0)
    a = max(0, i - 50)
    return ("…" if a else "") + text[a:a + 170] + ("…" if len(text) > a + 170 else "")


def _notizen():
    out = []
    for p in glob.glob(MEM + "/*.md"):
        name = os.path.basename(p)
        if name == "MEMORY.md" or name.startswith("INDEX_"):
            continue
        with open(p, encoding="utf-8", errors="replace") as f:
            roh = f.read()
        kopf, text = (roh.split("---", 2)[1:] if roh.startswith("---") and roh.count("---") > 1 else ("", roh))
        m = re.search(r"^description:\s*(.+)$", kopf, re.M)
        titel = m.group(1).strip().strip("\"'") if m else name[:-3].replace("_", " ")
        out.append((titel, re.sub(r"[*`#]|\[\[|\]\]", "", text), os.path.getmtime(p)))
    return out


def suche(q):
    roh = q.lower().split()
    w = [_norm(x) for x in roh]
    if len(q.strip()) < 2:
        return {"treffer": []}
    out = []

    def pruef(art, titel, text="", seite=None, rang=0, zusatz="", voll=False):
        nt, na = _norm(titel), _norm(f"{titel} {text}")
        if all(x in na for x in w):
            out.append({"art": art, "titel": titel, "text": zusatz or _ausschnitt(text, roh), "seite": seite,
                        "voll": str(text).strip()[:4000] if voll else "", "rang": rang + (0 if all(x in nt for x in w) else 5)})

    for o in _offen():
        pruef("Erledigt" if o.get("erledigt") else "Offen", o["titel"], f"{o.get('gruppe', '')} · {o.get('detail', '')}",
              "jobs", 3 if o.get("erledigt") else 0, voll=True)
    for e in _api("/api/calendar") or []:
        pruef("Termin", e["title"], e.get("location", ""), "kalender", 0,
              " ".join(x for x in (e["weekday"], e["date"], _zeit(e), e.get("location", "")) if x))
    for b in _api("/api/birthdays", 1800) or []:
        pruef("Geburtstag", b["name"], "", "geburtstage", 1, f"{b['date']} · wird {b.get('age')}")
    for s in (_api("/api/stichworte", 60) or {}).get("items", []):
        pruef("Projekt", s["name"], s.get("projekt", ""), "dashboard", 1)
    for p in (_api("/api/projekte/list", 60) or {}).get("projects", []):
        pruef("Projekt", p["title"], "", "ki-workshop", 1)
    for n in _api("/api/quicknotes", 30) or []:
        t = n.get("text", "") if isinstance(n, dict) else str(n)
        pruef("Notiz", t[:80], t, None, 1)
    for r in (_api("/api/makler", 900) or {}).get("regionen", []):
        for m in r.get("makler", []):
            pruef("Makler", m.get("firma", ""), f"{r['name']} · {m.get('ansprechpartner', '')} · {m.get('email', '')}", "projekte", 2)
    for titel, text, _ in _gemerkt("notizen", 120, _notizen) or []:
        pruef("Gedächtnis", titel, text, None, 4, voll=True)
    out.sort(key=lambda t: t["rang"])
    zahl, kurz = {}, []
    for t in out:      # keine Quelle darf die Liste fluten
        zahl[t["art"]] = zahl.get(t["art"], 0) + 1
        if zahl[t["art"]] <= 6:
            kurz.append(t)
    return {"treffer": kurz, "gesamt": len(out)}


# ---------- Job-Wächter ----------
# Läufe, die immer eine Spur hinterlassen: (Name, Datei oder Statuskennung, höchstens so viele Stunden alt)
SPUREN = [
    ("Nachtsicherung", "nacht_backup.log", 50), ("Wochensicherung", "weekly_backup.log", 9 * 24),
    ("Outlook-Sicherung", "outlook_backup.log", 9 * 24), ("Spam-Filter", "spam_watcher.log", 3),
    ("Mails in den Kalender", "mail_calendar.log", 50), ("Tagesquiz", "#quiz-tagesfragen", 50),
    ("Englisch-Trainer", "#englisch-tagesset", 50), ("Makler-Mails", "#makler-mail-sync", 3),
    ("Makler-Angebote", "#makler-angebote-triage", 3), ("Fotoseite /f", "#f-photos-weekly", 9 * 24),
]


def _stunden_wach():
    with open("/proc/uptime") as f:
        return float(f.read().split()[0]) / 3600


def _pruefen():
    probleme = []
    if subprocess.run(["pgrep", "-x", "cron"], capture_output=True).returncode:
        probleme.append({"titel": "Zeitplan steht still", "detail": "Der Cron-Dienst läuft nicht, also läuft gerade kein Job automatisch."})
    cron = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=10).stdout
    zeilen = [z.strip() for z in cron.splitlines() if z.strip() and not z.strip().startswith("#")]
    with open(f"{WS}/data/job_status.json", encoding="utf-8") as f:
        status = json.load(f)
    wach = _stunden_wach()
    for name, spur, stunden in SPUREN:
        try:
            ts = (dt.datetime.fromisoformat(status[spur[1:]]["ts"]).timestamp() if spur[0] == "#"
                  else os.path.getmtime(f"{WS}/logs/{spur}"))
        except (KeyError, OSError):
            continue
        alt = (time.time() - ts) / 3600
        if alt > stunden and wach > min(stunden, 3):   # nach dem Hochfahren erst Zeit lassen
            dauer = f"{alt / 24:.0f} Tagen" if alt > 48 else f"{alt:.0f} Stunden"
            probleme.append({"titel": name + ": läuft nicht mehr", "detail": f"Letztes Lebenszeichen vor {dauer}."})
    gesehen = set()
    for z in zeilen:
        for skript in re.findall(r"(?<![\w>])(/[\w./-]+\.(?:py|sh))\b", z):
            if skript not in gesehen and not os.path.exists(skript):
                probleme.append({"titel": os.path.basename(skript) + ": Skript fehlt", "detail": "Steht im Zeitplan, die Datei gibt es aber nicht mehr."})
            gesehen.add(skript)
        m = re.search(r">>\s*(\S+\.log)", z)
        if not m:
            continue
        log = m.group(1) if m.group(1).startswith("/") else f"{WS}/{m.group(1)}"
        if log in gesehen or not os.path.exists(log):
            continue
        gesehen.add(log)
        with open(log, "rb") as f:
            f.seek(max(0, os.path.getsize(log) - 4000))
            ende = f.read().decode("utf-8", "replace").rstrip()
        # Abgestürzt = das Letzte im Protokoll ist ein Python-Absturz (und nicht uralt)
        letzte = ende.splitlines()[-1] if ende else ""
        if "Traceback (most recent call last)" in ende and re.match(r"[\w.]*(Error|Exception|Timeout|Expired)\b", letzte) \
                and time.time() - os.path.getmtime(log) < 14 * 86400:
            probleme.append({"titel": os.path.basename(log)[:-4].replace("_", " ") + ": abgestürzt",
                             "detail": f"{dt.datetime.fromtimestamp(os.path.getmtime(log)):%d.%m. %H:%M} · {letzte[:160]}"})
    return {"probleme": probleme, "jobs": len([z for z in zeilen if not z.startswith("@reboot")])}


def waechter():
    return _gemerkt("waechter", 300, _pruefen) or {"probleme": [{"titel": "Job-Wächter", "detail": "Prüfung nicht möglich."}], "jobs": 0}


# ---------- Tageslage für Hugo ----------
WETTER = {0: "klar", 1: "meist klar", 2: "teils bewölkt", 3: "bedeckt", 45: "Nebel", 48: "Reifnebel", 51: "leichter Niesel",
          53: "Niesel", 55: "starker Niesel", 56: "gefrierender Niesel", 57: "gefrierender Niesel", 61: "leichter Regen",
          63: "Regen", 65: "starker Regen", 66: "gefrierender Regen", 67: "gefrierender Regen", 71: "leichter Schnee",
          73: "Schnee", 75: "starker Schnee", 77: "Schneegriesel", 80: "leichte Schauer", 81: "Schauer", 82: "kräftige Schauer",
          85: "Schneeschauer", 86: "starke Schneeschauer", 95: "Gewitter", 96: "Gewitter mit Hagel", 99: "Gewitter mit Hagel"}


def _wetter():
    url = ("https://api.open-meteo.com/v1/forecast?latitude=53.69&longitude=9.98&current=temperature_2m,weather_code"
           "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max&timezone=Europe%2FBerlin&forecast_days=3")
    with urllib.request.urlopen(url, timeout=8) as r:
        d = json.load(r)
    t = d["daily"]
    tage = [f"{n}: {WETTER.get(t['weather_code'][i], '')}, {t['temperature_2m_min'][i]:.0f} bis {t['temperature_2m_max'][i]:.0f} Grad, "
            f"Regenrisiko {t['precipitation_probability_max'][i]} %" for i, n in enumerate(("heute", "morgen", "übermorgen"))]
    return f"gerade {d['current']['temperature_2m']:.0f} Grad, {WETTER.get(d['current']['weather_code'], '')}; " + "; ".join(tage)


def tageslage():
    j = dt.datetime.now()
    h = heute(j)
    kal = [f"{e['weekday']} {e['date']} {_zeit(e) or 'ganztägig'}: {e['title']}" for e in (_api("/api/calendar") or [])[:15]]
    geb = [f"{b['name']} {b['date']} (wird {b.get('age')})" for b in _api("/api/birthdays", 1800) or [] if b.get("days", 99) <= 14]
    wetter = _gemerkt("wetter", 1200, _wetter)
    return "\n".join([
        f"Jetzt: {TAGE[j.weekday()]} {j:%d.%m.%Y, %H:%M} Uhr",
        "Wetter Norderstedt: " + (wetter or "gerade nicht abrufbar"),
        "Termine: " + ("; ".join(kal) if kal else "keine" if h["kalender_ok"] else "Kalender gerade nicht erreichbar"),
        "Geburtstage: " + ("; ".join(geb) or "keine in den nächsten 14 Tagen"),
        "Wichtigste offene Punkte: " + ("; ".join(p["titel"] for p in h["punkte"]) or "keine"),
    ])
