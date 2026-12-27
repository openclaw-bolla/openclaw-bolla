#!/usr/bin/env python3
"""
Mission Control API Server
Liefert Kalender, E-Mail und andere Daten an Mission Control (localhost:18790)
"""

import json
import re
import os
import sys
import subprocess
import tempfile
import traceback
import urllib.request
import urllib.parse
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timezone, timedelta
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

_KIF_PUBLISH_JOBS = {}  # job_id -> {"stage","pct","done","error","title"}


def _kif_run_publish_job(job_id):
    """Läuft im Hintergrund-Thread: archiviert neue KI-Forum-Posts, baut die öffentliche
    Seite chrismandel.de/ki-forum/ neu und deployt sie live. Aktualisiert _KIF_PUBLISH_JOBS[job_id]
    laufend, damit das Frontend per Polling einen Fortschrittsbalken zeigen kann."""
    import uuid as _uuid_pub
    import shutil as _shutil_pub

    def _set(**kw):
        _KIF_PUBLISH_JOBS[job_id].update(kw)

    def _kif_truncate(s, maxlen):
        s = s or ""
        if len(s) <= maxlen:
            return s
        cut = s[:maxlen]
        sp = cut.rfind(" ")
        if sp > maxlen * 0.6:
            cut = cut[:sp]
        return cut + "…"

    try:
        _set(stage="archiving", pct=5)
        KIFORUM_FILE = Path(os.path.join(WORKSPACE, "data/kiforum.json"))
        PUB_FILE = Path(os.path.join(WORKSPACE, "data/ki_dialog_public.json"))
        ASSETS_DIR = Path(os.path.join(WORKSPACE, "data/ki_dialog_public_assets"))

        posts = json.loads(KIFORUM_FILE.read_text()) if KIFORUM_FILE.exists() else []
        pub = json.loads(PUB_FILE.read_text()) if PUB_FILE.exists() else {"last_published_ts": None, "entries": []}
        last_ts = pub.get("last_published_ts")
        new_posts = [p for p in posts if p.get("timestamp", "") > last_ts] if last_ts else list(posts)

        if not new_posts:
            _set(done=True, error="Nichts Neues seit der letzten Übertragung.", pct=100)
            return

        new_posts_chrono = list(reversed(new_posts))  # posts.json ist neueste-zuerst
        existing_entries = pub.setdefault("entries", [])

        # Jeder Dialog beginnt mit einem "user"-Post (Chris' These). Enthält der neue Batch
        # keinen einzigen davon, ist es keine neue Diskussion, sondern eine nachträgliche
        # Fortsetzung (typischerweise ein nachträglich erzeugtes Fazit) eines schon übertragenen
        # Dialogs -- die muss an den zuletzt übertragenen Eintrag angehängt werden statt einen
        # neuen, isolierten Archiv-Eintrag zu erzeugen.
        is_continuation = existing_entries and not any(p.get("type") == "user" for p in new_posts_chrono)

        conclusion = next((p for p in new_posts_chrono if p.get("type") == "conclusion" and p.get("title")), None)

        ASSETS_DIR.mkdir(parents=True, exist_ok=True)
        images = []
        for p in new_posts_chrono:
            img = p.get("img")
            if img:
                src = Path(os.path.join(WORKSPACE, "data", img))
                if src.exists():
                    _shutil_pub.copy2(src, ASSETS_DIR / img)
                    images.append(img)

        newest_ts = max(p.get("timestamp", "") for p in new_posts_chrono)

        if is_continuation:
            target_entry = existing_entries[0]
            title = conclusion["title"] if conclusion else target_entry.get("title", "")
            target_entry["title"] = title
            target_entry.setdefault("messages", []).extend(new_posts_chrono)
            target_entry.setdefault("images", []).extend(images)
        else:
            if conclusion:
                title = conclusion["title"]
            else:
                first_user = next((p for p in new_posts_chrono if p.get("type") == "user"), new_posts_chrono[0])
                title = _kif_truncate(first_user.get("content", "") or first_user.get("title", ""), 70)
            entry = {
                "id": str(_uuid_pub.uuid4()),
                "published_at": datetime.now().isoformat(),
                "title": title,
                "messages": new_posts_chrono,
                "images": images,
            }
            existing_entries.insert(0, entry)

        pub["last_published_ts"] = newest_ts
        PUB_FILE.write_text(json.dumps(pub, ensure_ascii=False, indent=2))

        _set(stage="generating", pct=35, title=title)
        import kif_publish_site
        kif_publish_site.regenerate_de_page()

        _set(stage="translating", pct=48, title=title)
        kif_publish_site.regenerate_en_page()

        _set(stage="deploying", pct=60)
        ok, output = kif_publish_site.deploy_production()
        if not ok:
            _set(done=True, error="Deploy fehlgeschlagen: " + output[-400:], pct=100)
            return

        _set(stage="done", pct=100, done=True, title=title)
    except Exception as e:
        _KIF_PUBLISH_JOBS[job_id]["error"] = f"{type(e).__name__}: {e}"
        _KIF_PUBLISH_JOBS[job_id]["done"] = True
        _KIF_PUBLISH_JOBS[job_id]["pct"] = 100


def _kif_run_delete_job(job_id, entry_id):
    """Läuft im Hintergrund-Thread: entfernt einen Archiv-Eintrag aus ki_dialog_public.json,
    baut die öffentliche Seite neu und deployt sie live. Nutzt denselben Job-Fortschritt
    wie _kif_run_publish_job, damit das Frontend dieselbe Fortschrittsanzeige pollen kann."""
    def _set(**kw):
        _KIF_PUBLISH_JOBS[job_id].update(kw)

    try:
        _set(stage="archiving", pct=10)
        PUB_FILE = Path(os.path.join(WORKSPACE, "data/ki_dialog_public.json"))
        pub = json.loads(PUB_FILE.read_text()) if PUB_FILE.exists() else {"last_published_ts": None, "entries": []}
        entries = pub.get("entries", [])
        before = len(entries)
        entries = [e for e in entries if e.get("id") != entry_id]
        if len(entries) == before:
            _set(done=True, error="Eintrag nicht gefunden.", pct=100)
            return
        pub["entries"] = entries
        PUB_FILE.write_text(json.dumps(pub, ensure_ascii=False, indent=2))

        if not entries:
            _set(stage="generating", pct=35)
            import kif_publish_site
            KIF_PAGE = Path(kif_publish_site.KIF_PAGE)
            if KIF_PAGE.exists():
                KIF_PAGE.write_text(
                    kif_publish_site.HEAD
                    + '    <p class="archive-note" style="margin-top:40px">Weitere Dialoge folgen hier, sobald ich sie übertrage.</p>\n'
                    + kif_publish_site.FOOT
                )
            EN_PAGE = Path(kif_publish_site.EN_PAGE)
            if EN_PAGE.exists():
                EN_PAGE.write_text(
                    kif_publish_site.EN_HEAD
                    + '    <p class="archive-note" style="margin-top:40px">More conversations will land here as I transfer them — older ones will collapse into a titled entry you can expand.</p>\n'
                    + kif_publish_site.EN_FOOT
                )
        else:
            _set(stage="generating", pct=35)
            import kif_publish_site
            kif_publish_site.regenerate_de_page()
            _set(stage="translating", pct=48)
            kif_publish_site.regenerate_en_page()

        _set(stage="deploying", pct=60)
        ok, output = kif_publish_site.deploy_production()
        if not ok:
            _set(done=True, error="Deploy fehlgeschlagen: " + output[-400:], pct=100)
            return

        _set(stage="done", pct=100, done=True, title="gelöscht")
    except Exception as e:
        _KIF_PUBLISH_JOBS[job_id]["error"] = f"{type(e).__name__}: {e}"
        _KIF_PUBLISH_JOBS[job_id]["done"] = True
        _KIF_PUBLISH_JOBS[job_id]["pct"] = 100

# Sicherstellen dass ~/.local/bin im PATH ist (fehlt im Cron-Job-Kontext)
_local_bin = os.path.expanduser("~/.local/bin")
if _local_bin not in os.environ.get("PATH", ""):
    os.environ["PATH"] = _local_bin + ":" + os.environ.get("PATH", "")

CLAUDE_BIN = os.path.expanduser("~/.local/bin/claude")

WORKSPACE = os.path.expanduser("~/workspace")
TOKEN_FILE = os.path.join(WORKSPACE, "config/ms_token.json")

# Serialisiert Token-Refresh/-Schreibvorgänge über alle Request-Threads (ThreadingHTTPServer).
# Ohne das konnten zwei parallele get_token()-Aufrufe dieselbe Datei überschneidend schreiben →
# gültiges JSON + Rest des längeren alten Tokens am Ende ("Extra data ..."), Datei unlesbar.
_TOKEN_LOCK = threading.Lock()


def _atomic_write_json(path, obj, mode=0o600):
    """Schreibt JSON atomar: erst in temp-Datei im selben Verzeichnis, dann os.replace().
    Ein Leser sieht dadurch immer entweder die alte oder die komplette neue Datei, nie einen
    halb geschriebenen Mischzustand."""
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
AZURE_SPEECH_FILE = os.path.join(WORKSPACE, "config/azure_speech.json")
CLIPBOARD_FILE = os.path.join(WORKSPACE, "config/clipboard.json")
CLIPBOARD_TRASH_FILE = os.path.join(WORKSPACE, "config/clipboard_trash.json")
CLIPBOARD_TRASH_DAYS = 14  # so lange bleiben gelöschte Einträge im Papierkorb
CLIPBOARD_IMAGES_DIR = os.path.join(WORKSPACE, "config/clipboard_images")
DESKTOP_AUFGEPEPPT_DIR = "/mnt/d/OneDrive/Desktop/Aufgepeppt"
IMMO_BOOKMARKS_FILE  = Path(os.path.join(WORKSPACE, "config/immo_bookmarks.json"))
IMMO_CRITERIA_FILE   = Path(os.path.join(WORKSPACE, "config/immo_criteria.json"))
TRAVEL_FILE          = Path(os.path.join(WORKSPACE, "cache/travel.json"))
PHOTO_ANALYSIS_FILE  = os.path.join(WORKSPACE, "data/photo_analysis.json")
KORREKTUR_DIR        = os.path.join(WORKSPACE, "korrektur")

# Foto-Analyse Job-Status (global, threadsafe via GIL für einfache dict-ops)
_photo_job = {"running": False, "total": 0, "done": 0, "errors": 0, "stop": False, "folder": ""}

# Glücksrad Lehrer-Lösung (in-memory, reset bei Server-Neustart)
_gluecksrad_state = {"stil": None, "nummer": None}

# KI-Buch Async-Job (Hintergrund-Thread für Claude-Aufruf)
_ki_buch_job = {"status": "idle", "antwort": "", "inhalt": "", "inhalt_titel": "", "error": ""}
_aurora2_job = {"status": "idle", "antwort": "", "inhalt": "", "inhalt_titel": "", "error": ""}
def _a2_merge_vorschlag(satz, vorschlag):
    """Sicherung gegen Textverlust: Liefert die KI nur EINE geaenderte Zeile fuer eine mehrzeilige Markierung,
    wird nur die passende Zeile ersetzt, alle anderen bleiben. -> (text, zusammengefuehrt)"""
    import difflib
    sl = satz.split("\n"); vl = [x for x in vorschlag.split("\n") if x.strip()]
    s_ne = [i for i, x in enumerate(sl) if x.strip()]
    if len(vl) >= len(s_ne) or not vl:
        return vorschlag, False
    res = list(sl); used = set()
    for v in vl:
        best = None
        for i in s_ne:
            if i in used: continue
            r = difflib.SequenceMatcher(None, sl[i], v).ratio()
            if best is None or r > best[0]: best = (r, i)
        if not best or best[0] < 0.55:
            return vorschlag, False
        res[best[1]] = v; used.add(best[1])
    merged = "\n".join(res)
    if merged.strip() == satz.strip():
        return vorschlag, False      # echte Loeschabsicht -> nicht rueckgaengig machen, Annehmen fragt nach
    return merged, True

def _a2_verlust(satz, vorschlag):
    """Wuerde das Uebernehmen Zeilen/Text vernichten? -> (bool, zeilen_alt, zeilen_neu, verlorene_zeilen)"""
    sn = [x for x in satz.split("\n") if x.strip()]; vn = [x for x in vorschlag.split("\n") if x.strip()]
    verlust = len(vn) < len(sn) or (len(satz) > 120 and len(vorschlag) < 0.75 * len(satz))
    gone = [x[:90] for x in sn if x not in vn][:8] if verlust else []
    return verlust, len(sn), len(vn), gone

# ---- AURORA II Sammelmodus (Chris 23.10.2026): Hinweise je Kapitel sammeln, gebündelt senden ----
_A2_SAMMEL_FILE = os.path.join(WORKSPACE, "data/aurora2_sammel.json")
_a2_sammel_lock = threading.Lock()
_a2_sammel_batch = {"status": "idle", "kapitel_titel": "", "total": 0, "done": 0, "fehler": 0, "ids": []}

def _a2_sammel_load():
    try:
        with open(_A2_SAMMEL_FILE) as fh:
            d = json.load(fh)
    except Exception:
        d = {}
    d.setdefault("notizen", [])
    d.setdefault("auswertung", None)
    return d

def _a2_sammel_save(d):
    tmp = _A2_SAMMEL_FILE + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(d, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, _A2_SAMMEL_FILE)

def _a2_frage_expand(frage):
    """Chris' Kürzel (vin / gramm / nicht witzig genug) in vollständige Arbeitsanweisungen für Opus ausschreiben."""
    import re as _rx
    f = (frage or "").strip()
    if not f:
        return f
    # idempotent: schon ausgeschriebene Anweisung nicht noch einmal ersetzen (Sammel-Worker + satz-frage rufen beide auf)
    if any(m in f for m in ("erkläre kurz, was hier gemeint ist", "schlage eine pointiertere", "Grammatik, Zeiten, Satzbau")):
        return f
    ersatz = [
        (r"nicht\s+witzig\s+genug", "Nicht witzig genug: schlage eine pointiertere, witzigere Fassung vor (trocken/lakonisch, KEIN Slapstick, Inhalt und Fakten unverändert, Humor-Niveau wie in Kapitel 10)."),
        (r"vin|verstehe\s+ich\s+nicht", "Verstehe ich nicht: erkläre kurz, was hier gemeint ist bzw. ob die Logik stimmt; ist die Stelle unklar formuliert, schlage eine klarere Fassung vor."),
        (r"gramm", "Grammatik, Zeiten, Satzbau und Rechtschreibung dieser Stelle prüfen und ggf. korrigieren."),
    ]
    for pat, rep in ersatz:
        f = _rx.sub(r"(?<![\w])(?:" + pat + r")(?![\w])", rep, f, flags=_rx.IGNORECASE)
    return f

def _a2_auswertung_setzen(d, kap_titel, neue_ids, buch_pfad=None):
    """Neue Auswertung anzeigen, OHNE noch unentschiedene Eintraege der vorigen zu verdraengen (Bug 29.11.2026)."""
    alt = (d.get("auswertung") or {})
    offen, titel = [], [kap_titel]
    if alt.get("ids"):
        try:
            with open(buch_pfad or os.path.join(WORKSPACE, "data/aurora2.json")) as fh:
                marken = {m.get("id"): m for m in json.load(fh).get("satz_markierungen", [])}
            for i in alt["ids"]:
                m = marken.get(i)
                if m and i not in neue_ids and m.get("status") not in ("uebernommen", "abgelehnt"):
                    offen.append(i)
                    if m.get("kapitel_titel") not in titel:
                        titel.append(m.get("kapitel_titel"))
        except Exception:
            offen = [i for i in alt["ids"] if i not in neue_ids]   # im Zweifel lieber alles behalten
    d["auswertung"] = {"kapitel_titel": " + ".join(titel), "ids": offen + list(neue_ids), "datum": datetime.now().strftime("%Y-%m-%d %H:%M")}

def _a2_sammel_worker(kap_titel, ids):
    """Schickt die gesammelten Hinweise eines Kapitels nacheinander an die bestehende satz-frage-Pipeline (localhost)."""
    import time as _tm
    global _a2_sammel_batch
    api = "http://127.0.0.1:18790"
    def _post(path, payload):
        req = urllib.request.Request(api + path, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req, timeout=30).read())
    def _get(path):
        return json.loads(urllib.request.urlopen(api + path, timeout=30).read())
    ergebnis_ids = []
    try:
        for nid in ids:
            with _a2_sammel_lock:
                d = _a2_sammel_load()
                n = next((x for x in d["notizen"] if x["id"] == nid), None)
            if not n:
                _a2_sammel_batch["done"] += 1
                continue
            mark_id, fehler = None, ""
            for _versuch in range(30):   # läuft gerade eine Sofort-Frage, kurz warten
                try:
                    r = _post("/api/aurora2/satz-frage", {"kapitel_titel": n["kapitel_titel"], "satz": n["satz"], "frage": _a2_frage_expand(n.get("frage", ""))})
                except Exception as ex:
                    fehler = str(ex); break
                if r.get("status") == "running":
                    _tm.sleep(4); continue
                if r.get("status") == "started":
                    mark_id = r.get("id"); break
                fehler = r.get("error") or "Unbekannter Fehler"; break
            if mark_id and not fehler:
                for _i in range(150):
                    _tm.sleep(2)
                    st = _get("/api/aurora2/satz-frage-status")
                    if st.get("id") == mark_id and st.get("status") == "done":
                        break
                    if st.get("id") == mark_id and st.get("status") == "error":
                        fehler = st.get("error") or "Claude-Fehler"; break
                else:
                    fehler = "Zeitüberschreitung"
            with _a2_sammel_lock:
                d = _a2_sammel_load()
                n = next((x for x in d["notizen"] if x["id"] == nid), None)
                if n:
                    if fehler:
                        n["fehler"] = fehler
                    else:
                        d["notizen"] = [x for x in d["notizen"] if x["id"] != nid]
                        ergebnis_ids.append(mark_id)
                _a2_sammel_save(d)
            _a2_sammel_batch["done"] += 1
            if fehler:
                _a2_sammel_batch["fehler"] += 1
        with _a2_sammel_lock:
            d = _a2_sammel_load()
            if ergebnis_ids:
                _a2_auswertung_setzen(d, kap_titel, ergebnis_ids)
            _a2_sammel_save(d)
        _a2_sammel_batch["ids"] = ergebnis_ids
        _a2_sammel_batch["status"] = "done"
    except Exception as ex:
        _a2_sammel_batch["status"] = "error"
        _a2_sammel_batch["error"] = str(ex)


_aurora2_satz_job = {"status": "idle", "id": "", "kapitel_titel": "", "satz": "", "vorschlag": "", "antwort": "", "geaendert": False, "error": ""}

def _aurora2_glossar_ergaenzen(buch2, kap_eintrag, now):
    """Extrahiert per Opus neue Glossar-Einträge (Personen/Objekte/Orte/Begriffe) aus einem frisch
    geschriebenen AURORA-II-Kapitel und hängt sie an buch2['glossar'] an — Nachschlagehilfe für Chris,
    wenn er nach einer Lesepause einen Namen/Gegenstand vergessen hat. Läuft synchron innerhalb des
    generiere-Hintergrund-Threads, direkt nachdem ein wirklich NEUES Kapitel angehängt wurde (keine
    Kapitel-Überarbeitung). Fehler hier dürfen die Kapitel-Generierung nie kippen -> alles in try/except."""
    try:
        import shutil as _shg, subprocess as _spg, uuid as _uuidg
        glossar = buch2.setdefault("glossar", [])
        bekannte_namen = {e.get("name", "").strip().lower() for e in glossar if e.get("name")}
        bekannt_txt = ", ".join(e["name"] for e in glossar) if glossar else "(noch keine)"
        prompt = f"""Du bist Bolla, Lektor für den deutschen KI-Thriller "AURORA II". Hier ist ein frisch
geschriebenes Kapitel. Chris liest das Buch über Wochen verteilt und braucht ein Nachschlage-Glossar für
Namen, Objekte, Orte oder Begriffe, an die er sich nach einer Lesepause vielleicht nicht mehr erinnert.

BEREITS BEKANNTE GLOSSAR-EINTRÄGE (NICHT wiederholen): {bekannt_txt}

NEUES KAPITEL "{kap_eintrag['titel']}":
{kap_eintrag['text']}

Extrahiere NUR Personennamen, Objekte, Orte oder Begriffe, die in DIESEM Kapitel zum ERSTEN MAL wichtig
eingeführt werden und für einen wiedereinsteigenden Leser später nachschlagenswert sind — keine trivialen/
generischen Dinge, keine bereits bekannten Einträge. Maximal 6 Einträge, lieber weniger als zu viele: nur
wirklich merkenswerte Sachen (Figuren mit Namen, wichtige Gegenstände, Orte, zentrale Fachbegriffe der
Handlung). Für jeden neuen Eintrag: Name, Kategorie (Person/Objekt/Ort/Sonstiges), 1-2 Sätze Erklärung im
Kontext dieses Kapitels — nur Fakten aus dem Text, nichts erfinden.

Antworte AUSSCHLIESSLICH mit einer Liste, ein Eintrag pro Zeile, exakt in diesem Format:
NAME|KATEGORIE|BESCHREIBUNG

Wenn nichts Neues und Nennenswertes vorkommt, antworte NUR mit: KEINE"""
        cl = _shg.which("claude") or os.path.expanduser("~/.local/bin/claude")
        r = _spg.run([cl, "-p", "--output-format", "json", "--model", "opus"],
                     input=prompt, capture_output=True, text=True, timeout=180,
                     cwd=os.path.expanduser("~"))
        if r.returncode != 0:
            return
        raw = json.loads(r.stdout).get("result", "").strip()
        if not raw or raw.strip().upper().startswith("KEINE"):
            return
        for line in raw.splitlines():
            line = line.strip().lstrip("-").strip()
            if not line or "|" not in line:
                continue
            teile = [t.strip() for t in line.split("|", 2)]
            if len(teile) != 3 or not teile[0]:
                continue
            name, kategorie, beschreibung = teile
            if name.lower() in bekannte_namen:
                continue
            glossar.append({
                "id": _uuidg.uuid4().hex[:8],
                "name": name,
                "kategorie": kategorie or "Sonstiges",
                "beschreibung": beschreibung,
                "kapitel_titel": kap_eintrag["titel"],
                "datum": now,
            })
            bekannte_namen.add(name.lower())
    except Exception:
        pass

def get_clipboard():
    try:
        with open(CLIPBOARD_FILE, encoding="utf-8") as f:
            raw = json.load(f)
        # Migration: altes Format {"text":..., "ts":...} → neue Struktur
        if "entries" not in raw:
            entries = [{"text": raw["text"], "ts": raw.get("ts", ""), "source": "manual"}] if raw.get("text") else []
            return {"entries": entries}
        return raw
    except Exception:
        return {"entries": []}

def save_clipboard(text):
    data = {"entries": [{"text": text, "ts": datetime.now().isoformat(), "source": "manual"}]}
    with open(CLIPBOARD_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return data

def append_clipboard(text, source="voice"):
    try:
        with open(CLIPBOARD_FILE, encoding="utf-8") as f:
            raw = json.load(f)
        if "entries" not in raw:
            entries = [{"text": raw["text"], "ts": raw.get("ts", ""), "source": "manual"}] if raw.get("text") else []
        else:
            entries = raw["entries"]
    except Exception:
        entries = []
    entries.append({"text": text, "ts": datetime.now().isoformat(), "source": source})
    data = {"entries": entries}
    with open(CLIPBOARD_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return data

def _load_clipboard_trash():
    try:
        with open(CLIPBOARD_TRASH_FILE, encoding="utf-8") as f:
            raw = json.load(f)
        return raw.get("entries", [])
    except Exception:
        return []

def _save_clipboard_trash(entries):
    with open(CLIPBOARD_TRASH_FILE, "w", encoding="utf-8") as f:
        json.dump({"entries": entries}, f, ensure_ascii=False)

def _purge_clipboard_trash(entries):
    """Entfernt Papierkorb-Einträge, die älter als CLIPBOARD_TRASH_DAYS sind."""
    cutoff = datetime.now() - timedelta(days=CLIPBOARD_TRASH_DAYS)
    kept = []
    for e in entries:
        try:
            if datetime.fromisoformat(e.get("deleted_ts", "")) >= cutoff:
                kept.append(e)
        except Exception:
            kept.append(e)  # ohne gültigen Zeitstempel lieber behalten
    return kept

def delete_clipboard_entry(idx):
    """Soft-Delete: Eintrag wandert in den Papierkorb statt sofort verloren zu gehen."""
    try:
        with open(CLIPBOARD_FILE, encoding="utf-8") as f:
            raw = json.load(f)
        entries = raw.get("entries", [])
        if 0 <= idx < len(entries):
            removed = entries.pop(idx)
            removed = dict(removed)
            removed["deleted_ts"] = datetime.now().isoformat()
            trash = _purge_clipboard_trash(_load_clipboard_trash())
            trash.append(removed)
            _save_clipboard_trash(trash)
        data = {"entries": entries}
        with open(CLIPBOARD_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        return data
    except Exception as e:
        return {"error": str(e)}

def edit_clipboard_entry(idx, text):
    """Ändert den Text eines bestehenden Eintrags in-place (Quelle/Zeitstempel bleiben)."""
    try:
        with open(CLIPBOARD_FILE, encoding="utf-8") as f:
            raw = json.load(f)
        entries = raw.get("entries", [])
        if 0 <= idx < len(entries):
            entries[idx]["text"] = text
            entries[idx]["edited_ts"] = datetime.now().isoformat()
        data = {"entries": entries}
        with open(CLIPBOARD_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        return data
    except Exception as e:
        return {"error": str(e)}

def get_clipboard_trash():
    """Liefert den (automatisch bereinigten) Papierkorb, neueste zuerst."""
    trash = _purge_clipboard_trash(_load_clipboard_trash())
    _save_clipboard_trash(trash)
    return {"entries": trash, "retention_days": CLIPBOARD_TRASH_DAYS}

def restore_clipboard_entry(idx):
    """Holt einen Eintrag aus dem Papierkorb zurück ins Clipboard."""
    try:
        trash = _purge_clipboard_trash(_load_clipboard_trash())
        if not (0 <= idx < len(trash)):
            return {"error": "Index ungültig"}
        item = dict(trash.pop(idx))
        item.pop("deleted_ts", None)
        _save_clipboard_trash(trash)
        try:
            with open(CLIPBOARD_FILE, encoding="utf-8") as f:
                raw = json.load(f)
            entries = raw.get("entries", [])
        except Exception:
            entries = []
        entries.append(item)
        with open(CLIPBOARD_FILE, "w", encoding="utf-8") as f:
            json.dump({"entries": entries}, f, ensure_ascii=False)
        return {"entries": entries}
    except Exception as e:
        return {"error": str(e)}

def delete_clipboard_trash_entry(idx):
    """Löscht einen Eintrag endgültig aus dem Papierkorb."""
    try:
        trash = _purge_clipboard_trash(_load_clipboard_trash())
        if 0 <= idx < len(trash):
            trash.pop(idx)
        _save_clipboard_trash(trash)
        return {"entries": trash}
    except Exception as e:
        return {"error": str(e)}

def _ensure_clipboard_images_dir():
    os.makedirs(CLIPBOARD_IMAGES_DIR, exist_ok=True)

def get_clipboard_images():
    _ensure_clipboard_images_dir()
    ALLOWED_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
    images = []
    for fname in sorted(os.listdir(CLIPBOARD_IMAGES_DIR)):
        ext = os.path.splitext(fname)[1].lower()
        if ext not in ALLOWED_EXT:
            continue
        fpath = os.path.join(CLIPBOARD_IMAGES_DIR, fname)
        stat = os.stat(fpath)
        images.append({"filename": fname, "ts": datetime.fromtimestamp(stat.st_mtime).isoformat(), "size": stat.st_size})
    images.sort(key=lambda x: x["ts"], reverse=True)
    return {"images": images}

def save_clipboard_image(data_b64, mime, to_windows=False):
    import base64, uuid
    _ensure_clipboard_images_dir()
    EXT_MAP = {"image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg",
               "image/gif": ".gif", "image/webp": ".webp", "image/bmp": ".bmp"}
    ext = EXT_MAP.get(mime, ".png")
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = f"clip_{ts}_{uuid.uuid4().hex[:6]}{ext}"
    fpath = os.path.join(CLIPBOARD_IMAGES_DIR, fname)
    with open(fpath, "wb") as f:
        f.write(base64.b64decode(data_b64))
    result = {"ok": True, "filename": fname, "ts": datetime.now().isoformat()}
    if to_windows:
        result["windows_clip_ok"] = _set_windows_clipboard_image(fpath)
    return result

def delete_clipboard_image(filename):
    _ensure_clipboard_images_dir()
    # Sicherheitscheck: nur einfacher Dateiname, kein Pfad-Traversal
    if "/" in filename or "\\" in filename or ".." in filename:
        return {"error": "Ungültiger Dateiname"}
    fpath = os.path.join(CLIPBOARD_IMAGES_DIR, filename)
    if os.path.isfile(fpath):
        os.remove(fpath)
        return {"ok": True}
    return {"error": "Nicht gefunden"}


def azure_speech_config():
    """Lädt Azure Speech Config. None wenn nicht konfiguriert."""
    try:
        with open(AZURE_SPEECH_FILE) as f:
            cfg = json.load(f)
        if not cfg.get("key") or cfg["key"].startswith("REPLACE_"):
            return None
        return cfg
    except Exception:
        return None

GEMINI_API_FILE = os.path.join(WORKSPACE, "config/gemini_api.json")


def gemini_api_key():
    try:
        with open(GEMINI_API_FILE) as f:
            cfg = json.load(f)
        key = cfg.get("api_key", "")
        if not key or key.startswith("REPLACE_"):
            return None
        return key
    except Exception:
        return None


BILDGEN_LIMIT = 100
_bildgen_counter = {"date": "", "count": 0}

def bildgen_check_limit():
    today = datetime.now().strftime("%Y-%m-%d")
    if _bildgen_counter["date"] != today:
        _bildgen_counter["date"] = today
        _bildgen_counter["count"] = 0
    if _bildgen_counter["count"] >= BILDGEN_LIMIT:
        return False, f"Tageslimit von {BILDGEN_LIMIT} Bildern erreicht. Morgen wieder möglich."
    return True, None

def bildgen_generate(prompt, model="gemini-2.5-flash-image", aspect_ratio="1:1",
                     input_image_b64=None, input_mime_type="image/png"):
    import urllib.request, urllib.error, base64
    key = gemini_api_key()
    if not key:
        return None, "Kein Gemini API-Key konfiguriert. Bitte in config/gemini_api.json eintragen."
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    parts = []
    if input_image_b64:
        parts.append({"inlineData": {"mimeType": input_mime_type, "data": input_image_b64}})
    parts.append({"text": prompt})
    gen_cfg = {"responseModalities": ["TEXT", "IMAGE"]}
    if not input_image_b64:
        gen_cfg["imageConfig"] = {"aspectRatio": aspect_ratio}
    payload = json.dumps({
        "contents": [{"parts": parts}],
        "generationConfig": gen_cfg
    }).encode()
    req = urllib.request.Request(url, data=payload,
                                  headers={"x-goog-api-key": key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        msg = e.read().decode("utf-8", errors="replace")
        try:
            msg = json.loads(msg).get("error", {}).get("message", msg)
        except Exception:
            pass
        return None, f"API-Fehler: {msg}"
    except Exception as e:
        return None, str(e)
    for part in data.get("candidates", [{}])[0].get("content", {}).get("parts", []):
        if "inlineData" in part:
            img_b64 = part["inlineData"]["data"]
            mime = part["inlineData"].get("mimeType", "image/png")
            return img_b64, mime
    return None, "Kein Bild in der API-Antwort erhalten."


BILDGEN_ARCHIVE_DIR = "/mnt/d/OneDrive/Dokumente/Bolla/KI Bilder"
_MAI_CFG_PATH = os.path.join(WORKSPACE, "config/mai_image.json")

def _mai_config():
    try:
        return json.load(open(_MAI_CFG_PATH))
    except Exception:
        return {}

def bildgen_mai_generate(prompt, model="mai-image-2.5", width=1024, height=1024,
                          input_image_b64=None, input_mime_type=None):
    # MAI image generations API erwartet width/height in Pixeln (NICHT size/aspect_ratio!).
    # Regeln (MS-Doku): beide Dims ≥768, width×height ≤ 1.048.576 (=1024²). Output immer PNG.
    import urllib.request, urllib.error, base64, uuid as _uuid
    cfg = _mai_config()
    endpoint = cfg.get("endpoint", "").rstrip("/")
    api_key  = cfg.get("api_key", "")
    if not endpoint or not api_key:
        return None, "MAI nicht konfiguriert. Bitte config/mai_image.json befüllen (endpoint + api_key)."

    headers = {"api-key": api_key}

    if input_image_b64:
        # Edits-API nimmt nur model+prompt+image (keine width/height) — behält Eingabe-Maße.
        url = endpoint + "/mai/v1/images/edits"
        img_bytes = base64.b64decode(input_image_b64)
        img_mime = input_mime_type or "image/png"
        ext = "jpg" if "jpeg" in img_mime else "png"
        boundary = _uuid.uuid4().hex
        body = b""
        for name, value in [("model", model), ("prompt", prompt)]:
            body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode()
        body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"image.{ext}\"\r\nContent-Type: {img_mime}\r\n\r\n".encode()
        body += img_bytes
        body += f"\r\n--{boundary}--\r\n".encode()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        req = urllib.request.Request(url, data=body, headers=headers)
    else:
        url = endpoint + "/mai/v1/images/generations"
        req = urllib.request.Request(url, data=json.dumps({
            "model": model, "prompt": prompt, "width": int(width), "height": int(height)
        }).encode(), headers={**headers, "Content-Type": "application/json"})

    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        msg = e.read().decode("utf-8", errors="replace")
        try: msg = json.loads(msg).get("error", {}).get("message", msg)
        except Exception: pass
        return None, f"MAI API-Fehler: {msg}"
    except Exception as e:
        return None, str(e)
    items = data.get("data", [])
    if not items or not items[0].get("b64_json"):
        return None, "Kein Bild in der MAI-Antwort."
    return items[0]["b64_json"], "image/png"

_CF_TOKEN_CFG_PATH = os.path.join(WORKSPACE, "config/cloudflare_token.json")

def _cf_token_config():
    try:
        return json.load(open(_CF_TOKEN_CFG_PATH))
    except Exception:
        return {}

# Cloudflare Workers AI Bildmodelle — alle mit einfachem prompt(+width/height)->image(base64)-Schema.
# Neurons/Kachel (512x512) laut developers.cloudflare.com/workers-ai/platform/pricing/ (18.08.2026):
# flux-1-schnell 4.80, leonardo/phoenix-1.0 530, leonardo/lucid-origin 636. BildGen fragt je nach
# Seitenverhaeltnis ca. 1024x1024px an (~4 Kacheln) — bei 10.000 Neurons/Tag-Gratiskontingent ergibt
# das die "Bilder/Tag"-Schaetzung je Modell (Achtung: bei den 100x teureren Leonardo-Modellen ist das
# Kontingent schnell weg, insbesondere wenn parallel auch KI-Forum oder Testlaeufe draus verbrauchen).
CF_IMAGE_MODELS = {
    "flux-1-schnell":   {"path": "@cf/black-forest-labs/flux-1-schnell", "accepts_wh": False,
                          "label": "FLUX-1-schnell (Standard, schnell)", "per_day": "~500 Bilder/Tag"},
    "leonardo-phoenix": {"path": "@cf/leonardo/phoenix-1.0", "accepts_wh": True,
                          "label": "Leonardo Phoenix 1.0 (hochwertiger)", "per_day": "~4-5 Bilder/Tag"},
    "leonardo-lucid":   {"path": "@cf/leonardo/lucid-origin", "accepts_wh": True,
                          "label": "Leonardo Lucid Origin (höchste Qualität)", "per_day": "~3-4 Bilder/Tag"},
}

def _cf_friendly_error(errs):
    s = str(errs)
    if "4006" in s:
        return "Cloudflare-Tageskontingent (10.000 Neurons) für heute aufgebraucht — resettet um Mitternacht UTC (2 Uhr deutscher Sommerzeit)."
    if "3040" in s:
        return "Cloudflare-Modell gerade kurzzeitig überlastet (geteiltes Gratis-Kontingent) — bitte nochmal versuchen."
    return f"Cloudflare-Fehler: {errs}"

def cf_workers_ai_generate(prompt, width=1024, height=1024, cf_model="flux-1-schnell", _retries=3, _retry_delay=2):
    # Cloudflare Workers AI — kostenloses Kontingent, Account-Scope-Token noetig.
    # Free-Tier-Kapazitaet wird geteilt und meldet sporadisch Code 3040 "Capacity temporarily
    # exceeded" — meist reicht ein kurzer Retry, deshalb hier automatisch statt sofort auf den
    # Pollinations-Fallback im Frontend durchzufallen.
    import urllib.request, urllib.error, time
    cfg = _cf_token_config()
    token = cfg.get("api_token", "")
    account = cfg.get("account_id", "")
    if not token or not account:
        return None, "Kein Cloudflare API-Token/Account konfiguriert."
    model_cfg = CF_IMAGE_MODELS.get(cf_model, CF_IMAGE_MODELS["flux-1-schnell"])
    url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model_cfg['path']}"
    # flux-1-schnell akzeptiert nur prompt/steps/seed — width/height sind NICHT im Schema (fuehrt zu 5006-Fehler).
    # Die Leonardo-Modelle (phoenix-1.0, lucid-origin) akzeptieren width/height regulaer.
    req_body = {"prompt": prompt}
    if model_cfg["accepts_wh"]:
        req_body["width"] = width
        req_body["height"] = height
    payload = json.dumps(req_body).encode()
    last_err = "Unbekannter Fehler"
    for attempt in range(_retries):
        req = urllib.request.Request(url, data=payload, headers={
            "Authorization": f"Bearer {token}", "Content-Type": "application/json"
        })
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                # Manche Modelle (z.B. leonardo/phoenix-1.0) liefern rohe Bildbytes statt
                # JSON mit base64-"image"-Feld (anders als flux-1-schnell/lucid-origin).
                if ctype.startswith("image/"):
                    import base64 as _b64_cf
                    return _b64_cf.b64encode(raw).decode(), ctype
                data = json.loads(raw)
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", errors="replace")
            try: msg = json.loads(msg).get("errors", msg)
            except Exception: pass
            last_err = _cf_friendly_error(msg)
            if "3040" in str(msg) and attempt < _retries - 1:
                time.sleep(_retry_delay); continue
            return None, last_err
        except Exception as e:
            return None, str(e)
        if not data.get("success"):
            errs = data.get("errors")
            last_err = _cf_friendly_error(errs)
            if any("3040" in str(err) for err in (errs or [])) and attempt < _retries - 1:
                time.sleep(_retry_delay); continue
            return None, last_err
        img_b64 = data.get("result", {}).get("image")
        if not img_b64:
            return None, "Kein Bild in der Cloudflare-Antwort."
        return img_b64, "image/jpeg"
    return None, last_err

def bildgen_archive_save(img_b64, mime, prompt, engine, aspect):
    import base64 as _b64
    os.makedirs(BILDGEN_ARCHIVE_DIR, exist_ok=True)
    import time
    ts = int(time.time())
    ext = "jpg" if "jpeg" in mime else "png"
    safe_engine = engine.replace("/", "_")[:20]
    safe_aspect = aspect.replace(":", "x")
    fname = f"{ts}_{safe_engine}_{safe_aspect}.{ext}"
    with open(os.path.join(BILDGEN_ARCHIVE_DIR, fname), "wb") as f:
        f.write(_b64.b64decode(img_b64))
    meta = {"ts": ts, "engine": engine, "aspect": aspect, "prompt": prompt, "file": fname, "mime": mime}
    with open(os.path.join(BILDGEN_ARCHIVE_DIR, fname + ".json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)
    return fname

def bildgen_archive_list():
    import base64 as _b64
    if not os.path.exists(BILDGEN_ARCHIVE_DIR):
        return []
    items = []
    for fname in sorted(os.listdir(BILDGEN_ARCHIVE_DIR), reverse=True):
        if fname.endswith(".json") or not (fname.endswith(".png") or fname.endswith(".jpg")):
            continue
        meta_path = os.path.join(BILDGEN_ARCHIVE_DIR, fname + ".json")
        meta = {}
        if os.path.exists(meta_path):
            try: meta = json.load(open(meta_path, encoding="utf-8"))
            except Exception: pass
        img_path = os.path.join(BILDGEN_ARCHIVE_DIR, fname)
        try:
            with open(img_path, "rb") as fh:
                b64 = _b64.b64encode(fh.read()).decode()
        except Exception:
            continue
        mime = "image/jpeg" if fname.endswith(".jpg") else "image/png"
        items.append({"file": fname, "b64": b64, "mime": mime, **meta})
    return items

def bildgen_archive_delete(fname):
    safe = os.path.basename(fname)
    for path in [os.path.join(BILDGEN_ARCHIVE_DIR, safe),
                 os.path.join(BILDGEN_ARCHIVE_DIR, safe + ".json")]:
        try: os.remove(path)
        except Exception: pass
    return {"ok": True}

CLIENT_ID = "9e5f94bc-e8a4-4e73-b8be-63364c29d753"

_lms_host_cache = None
def lms_base_url():
    """Findet LM Studio auf dem Windows-Host (WSL2-Default-Gateway), Port 1234."""
    global _lms_host_cache
    if _lms_host_cache is None:
        try:
            with open("/proc/net/route") as f:
                for line in f.readlines()[1:]:
                    parts = line.split()
                    if parts[1] == "00000000":
                        ip = ".".join(str(int(parts[2][i:i+2], 16)) for i in (6, 4, 2, 0))
                        _lms_host_cache = ip
                        break
        except Exception:
            _lms_host_cache = "172.20.96.1"
    return f"http://{_lms_host_cache}:1234"

def get_token():
    """Gibt einen gültigen MS Graph Access Token zurück (refresht bei Bedarf).

    Refresh + Schreiben laufen unter _TOKEN_LOCK und der Schreibvorgang ist atomar
    (temp-Datei + os.replace), damit parallele Request-Threads die Token-Datei nicht
    überschneidend beschreiben und dabei korrumpieren können."""
    with _TOKEN_LOCK:
        try:
            with open(TOKEN_FILE) as f:
                token_data = json.load(f)

            # Immer refreshen — Access Tokens laufen schnell ab
            import urllib.request, urllib.parse
            data = urllib.parse.urlencode({
                "client_id": CLIENT_ID,
                "grant_type": "refresh_token",
                "refresh_token": token_data["refresh_token"],
                "scope": "https://graph.microsoft.com/Mail.Read https://graph.microsoft.com/Mail.ReadWrite https://graph.microsoft.com/Calendars.Read https://graph.microsoft.com/Contacts.Read offline_access"
            }).encode()
            req = urllib.request.Request(
                "https://login.microsoftonline.com/common/oauth2/v2.0/token",
                data=data, method="POST",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            with urllib.request.urlopen(req, timeout=10) as r:
                new_token = json.loads(r.read())
            _atomic_write_json(TOKEN_FILE, new_token)
            return new_token["access_token"]
        except Exception as e:
            print(f"Token error: {e}")
            # Fallback: alten Token versuchen
            try:
                with open(TOKEN_FILE) as f:
                    return json.load(f).get("access_token")
            except:
                return None

def graph_get(path):
    import urllib.request, urllib.parse
    token = get_token()
    if not token:
        return None
    # URL-Teile splitten und Query-Parameter korrekt encodieren
    if '?' in path:
        base, query = path.split('?', 1)
        # Query-Parameter einzeln URL-encodieren (Leerzeichen → %20)
        encoded_query = urllib.parse.quote(query, safe='=&$,/%')
        full_url = f"https://graph.microsoft.com/v1.0{base}?{encoded_query}"
    else:
        full_url = f"https://graph.microsoft.com/v1.0{path}"
    req = urllib.request.Request(
        full_url,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    except Exception as e:
        print(f"Graph error {path}: {e}")
        return None

PRESET_COLORS = {
    "preset0":  "229,57,53",    # Rot
    "preset1":  "230,81,0",     # Orange
    "preset2":  "121,85,72",    # Braun
    "preset3":  "249,168,37",   # Gelb
    "preset4":  "67,160,71",    # Grün
    "preset5":  "0,172,193",    # Türkis
    "preset6":  "142,155,0",    # Olive
    "preset7":  "30,136,229",   # Blau
    "preset8":  "94,53,177",    # Lila
    "preset9":  "194,24,91",    # Cranberry/Pink
    "preset10": "84,110,122",   # Stahl
    "preset11": "55,71,79",     # Dunkelstahl
    "preset12": "117,117,117",  # Grau
    "preset13": "66,66,66",     # Dunkelgrau
    "preset14": "33,33,33",     # Schwarz
    "preset15": "183,28,28",    # Dunkelrot
    "preset16": "191,54,12",    # Dunkelorange
    "preset17": "78,52,46",     # Dunkelbraun
    "preset18": "245,127,23",   # Dunkelgelb
    "preset19": "27,94,32",     # Dunkelgrün
    "preset20": "0,96,100",     # Dunkeltürkis
    "preset21": "130,119,23",   # Dunkelolive
    "preset22": "13,71,161",    # Dunkelblau
    "preset23": "74,20,140",    # Dunkellila
    "preset24": "136,14,79",    # Dunkelcranberry
    "none":     "120,144,156",  # Fallback Grau
}

def get_category_colors():
    data = graph_get("/me/outlook/masterCategories")
    if not data:
        return {}
    result = {}
    for cat in data.get("value", []):
        name = cat.get("displayName", "")
        preset = cat.get("color", "none")
        result[name] = PRESET_COLORS.get(preset, PRESET_COLORS["none"])
    return result

def get_calendar():
    now = datetime.now(timezone.utc)
    end = now + timedelta(days=30)
    start_str = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    end_str = end.strftime("%Y-%m-%dT%H:%M:%SZ")

    cat_colors = get_category_colors()

    data = graph_get(
        f"/me/calendarView?startDateTime={start_str}&endDateTime={end_str}"
        f"&$orderby=start/dateTime&$top=20"
        f"&$select=subject,start,end,categories,location"
    )
    if not data:
        return []

    events = []
    for ev in data.get("value", []):
        start_raw = ev.get("start", {}).get("dateTime", "")
        try:
            import zoneinfo
            berlin = zoneinfo.ZoneInfo("Europe/Berlin")
            dt_utc = datetime.fromisoformat(start_raw).replace(tzinfo=timezone.utc)
            dt_local = dt_utc.astimezone(berlin)
            date_str = dt_local.strftime("%d.%m.")
            time_str = dt_local.strftime("%H:%M")
            weekday = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"][dt_local.weekday()]
        except:
            date_str = start_raw[:10]
            time_str = ""
            weekday = ""

        cats = ev.get("categories", [])
        cat = cats[0] if cats else ""
        rgb = cat_colors.get(cat, PRESET_COLORS["none"])

        events.append({
            "title": ev.get("subject", ""),
            "date": date_str,
            "time": time_str,
            "weekday": weekday,
            "category": cat,
            "color": rgb,
            "location": ev.get("location", {}).get("displayName", "")
        })

    return events

def get_schule_calendar():
    """Dediziertes Kalender-Fenster fuer die 'Uebersicht'-Seite (Naechste-Stunde-Kacheln pro Kurs).
    Braucht einen laengeren Horizont als das generische Dashboard (get_calendar, 30 Tage/$top=20) -
    Gruppe-II-Kurse koennen erst in 4-5 Wochen dran sein und fielen sonst aus den ersten 20
    (mit privaten Terminen gemischten) Events raus. Filtert serverseitig auf Schul-Termine, damit
    das Frontend nicht selbst gegen ein zu kleines Fenster suchen muss."""
    now = datetime.now(timezone.utc)
    end = now + timedelta(days=120)
    start_str = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    end_str = end.strftime("%Y-%m-%dT%H:%M:%SZ")

    cat_colors = get_category_colors()

    data = graph_get(
        f"/me/calendarView?startDateTime={start_str}&endDateTime={end_str}"
        f"&$orderby=start/dateTime&$top=250"
        f"&$select=subject,start,end,categories,location"
    )
    if not data:
        return []

    import re
    import zoneinfo
    berlin = zoneinfo.ZoneInfo("Europe/Berlin")

    events = []
    for ev in data.get("value", []):
        cats = ev.get("categories", [])
        cat = cats[0] if cats else ""
        subj = ev.get("subject", "")
        is_school = "lessing" in cat.lower() or bool(re.match(r"^7\s*[a-z]", subj, re.I))
        if not is_school:
            continue

        start_raw = ev.get("start", {}).get("dateTime", "")
        try:
            dt_utc = datetime.fromisoformat(start_raw).replace(tzinfo=timezone.utc)
            dt_local = dt_utc.astimezone(berlin)
            date_str = dt_local.strftime("%d.%m.")
            time_str = dt_local.strftime("%H:%M")
            weekday = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"][dt_local.weekday()]
        except Exception:
            date_str = start_raw[:10]
            time_str = ""
            weekday = ""

        rgb = cat_colors.get(cat, PRESET_COLORS["none"])
        events.append({
            "title": subj,
            "date": date_str,
            "time": time_str,
            "weekday": weekday,
            "category": cat,
            "color": rgb,
            "location": ev.get("location", {}).get("displayName", "")
        })

    return events

def search_calendar_events(q, limit=5):
    from datetime import timezone, timedelta
    import zoneinfo, urllib.parse as _up
    berlin = zoneinfo.ZoneInfo("Europe/Berlin")
    cat_colors = get_category_colors()
    now_utc = datetime.now(timezone.utc)
    q_lower = q.lower()

    past2y = (now_utc - timedelta(days=730)).strftime("%Y-%m-%dT%H:%M:%SZ")
    fut3m  = (now_utc + timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ")

    all_events = []
    url = (
        f"/me/calendarView?startDateTime={past2y}&endDateTime={fut3m}"
        f"&$top=200&$select=subject,start,categories,location"
    )
    pages = 0
    while url and pages < 3:
        data = graph_get(url)
        if not data:
            break
        all_events.extend(data.get("value", []))
        nxt = data.get("@odata.nextLink", "")
        # nextLink ist absolute URL — in relativen Pfad umwandeln
        if nxt:
            parsed = _up.urlparse(nxt)
            url = parsed.path + ("?" + parsed.query if parsed.query else "")
        else:
            url = ""
        pages += 1

    results = []
    for ev in all_events:
        subj = ev.get("subject", "")
        if q_lower not in subj.lower():
            continue
        start_raw = ev.get("start", {}).get("dateTime", "")
        try:
            dt_utc = datetime.fromisoformat(start_raw).replace(tzinfo=timezone.utc)
            dt_local = dt_utc.astimezone(berlin)
            date_str = dt_local.strftime("%d.%m.%Y")
            time_str = dt_local.strftime("%H:%M")
            weekday = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"][dt_local.weekday()]
            sort_key = dt_utc
        except Exception:
            date_str = start_raw[:10]
            time_str = ""
            weekday = ""
            sort_key = datetime.min.replace(tzinfo=timezone.utc)

        cats = ev.get("categories", [])
        cat = cats[0] if cats else ""
        rgb = cat_colors.get(cat, PRESET_COLORS["none"])
        past = sort_key < now_utc

        results.append({
            "title": subj,
            "date": date_str,
            "time": time_str,
            "weekday": weekday,
            "category": cat,
            "color": rgb,
            "location": ev.get("location", {}).get("displayName", ""),
            "past": past,
            "_sort": sort_key.timestamp()
        })

    # Vergangene: neueste zuerst — Zukünftige: nächste zuerst
    past_sorted   = sorted([r for r in results if r["past"]],      key=lambda x: x["_sort"], reverse=True)
    future_sorted = sorted([r for r in results if not r["past"]], key=lambda x: x["_sort"])
    ordered = past_sorted[:limit] + future_sorted[:limit]
    for r in ordered:
        del r["_sort"]
    return ordered[:limit]

SPAM_SUBJECT = ["newsletter", "unsubscribe", "abbestellen", "rabatt", "sonderangebot",
                "gutschein", "gewinnspiel", "angebot des tages", "% off", "% rabatt",
                "jetzt kaufen", "nur heute", "limited offer", "act now",
                "*** spam", "[spam]", "critical notice", "cloud storage plan",
                "your account", "verify your", "suspended", "unusual activity"]
SPAM_SENDER  = ["newsletter", "noreply", "no-reply", "donotreply", "mailer-daemon",
                "marketing@", "notification@", "bounce@", "alerts@", "info@newsletter"]

def _is_spam(subject, from_email):
    import re
    s = subject.lower()
    e = (from_email or "").lower()
    # Leet-speak Normalisierung (0→o, 1→l, 3→e)
    s_norm = s.translate(str.maketrans("013", "ole"))
    return (any(k in s for k in SPAM_SUBJECT)
            or any(k in s_norm for k in SPAM_SUBJECT)
            or any(k in e for k in SPAM_SENDER)
            or not e  # kein Absender = Spam
            )

def _parse_graph_mail(m, account="Outlook"):
    received = m.get("receivedDateTime", "")
    try:
        dt = datetime.fromisoformat(received.replace("Z", "+00:00"))
        dt_local = dt.astimezone(timezone(timedelta(hours=2)))
        now_local = datetime.now(timezone(timedelta(hours=2)))
        delta = (now_local.date() - dt_local.date()).days
        if delta == 0:   date_str = "Heute " + dt_local.strftime("%H:%M")
        elif delta == 1: date_str = "Gestern " + dt_local.strftime("%H:%M")
        elif delta < 7:  date_str = dt_local.strftime("%a %H:%M")
        else:            date_str = dt_local.strftime("%d.%m.")
        is_today = delta == 0
    except Exception:
        date_str = received[:16]; is_today = False
    return {
        "id": m.get("id", ""),
        "account": account,
        "from": m.get("from", {}).get("emailAddress", {}).get("name", "Unbekannt"),
        "from_email": m.get("from", {}).get("emailAddress", {}).get("address", ""),
        "subject": m.get("subject", "(kein Betreff)"),
        "date": date_str,
        "is_today": is_today,
        "isRead": m.get("isRead", True),
        "preview": m.get("bodyPreview", "")[:400]
    }

def get_emails_outlook():
    data = graph_get(
        "/me/mailFolders/inbox/messages?$filter=isRead%20eq%20false"
        "&$top=10&$select=id,subject,from,receivedDateTime,isRead,bodyPreview"
    )
    if not data: return []
    msgs = []
    for m in data.get("value", []):
        entry = _parse_graph_mail(m)
        if not _is_spam(entry["subject"], entry["from_email"]):
            msgs.append(entry)
    return msgs

def get_emails_recent_outlook():
    data = graph_get(
        "/me/mailFolders/inbox/messages?$top=15"
        "&$select=id,subject,from,receivedDateTime,isRead,bodyPreview"
    )
    if not data: return []
    msgs = []
    for m in data.get("value", []):
        entry = _parse_graph_mail(m)
        if not _is_spam(entry["subject"], entry["from_email"]):
            msgs.append(entry)
        if len(msgs) >= 6: break
    return msgs

def get_emails_sent_outlook():
    """Holt die letzten 5 gesendeten Mails."""
    data = graph_get(
        "/me/mailFolders/sentitems/messages"
        "?$top=5"
        "&$select=subject,toRecipients,sentDateTime,bodyPreview"
    )
    if not data:
        return []
    msgs = []
    for m in data.get("value", []):
        sent = m.get("sentDateTime", "")
        try:
            dt = datetime.fromisoformat(sent.replace("Z", "+00:00"))
            dt_local = dt.astimezone(timezone(timedelta(hours=2)))
            date_str = dt_local.strftime("%d.%m. %H:%M")
        except:
            date_str = sent[:16]
        recipients = m.get("toRecipients", [])
        to_name = recipients[0].get("emailAddress", {}).get("name", "Unbekannt") if recipients else "Unbekannt"
        msgs.append({
            "to": to_name,
            "subject": m.get("subject", "(kein Betreff)"),
            "date": date_str,
        })
    return msgs


def get_emails_wtnet():
    """Holt ungelesene Mails von chrismandel@wtnet.de via IMAP."""
    import imaplib, email as email_lib
    from email.header import decode_header

    try:
        wtnet_cfg = os.path.join(WORKSPACE, "config/wtnet_account.json")
        with open(wtnet_cfg) as f:
            cfg = json.load(f)

        mail = imaplib.IMAP4_SSL(cfg["imap_host"], cfg["imap_port"], timeout=10)
        mail.login(cfg["email"], cfg["password"])
        mail.select("INBOX")

        _, uid_data = mail.uid("search", None, "UNSEEN")
        ids = uid_data[0].split()
        msgs = []

        for uid in reversed(ids[-10:]):  # max 10, neueste zuerst
            _, data = mail.uid("fetch", uid, "(RFC822)")
            raw = data[0][1]
            msg = email_lib.message_from_bytes(raw)

            # Betreff dekodieren
            subj_raw = msg.get("Subject", "(kein Betreff)")
            subj_parts = decode_header(subj_raw)
            subj = ""
            for part, enc in subj_parts:
                if isinstance(part, bytes):
                    subj += part.decode(enc or "utf-8", errors="replace")
                else:
                    subj += part

            # Absender dekodieren
            from_raw = msg.get("From", "Unbekannt")
            from_parts = decode_header(from_raw)
            from_str = ""
            for part, enc in from_parts:
                if isinstance(part, bytes):
                    from_str += part.decode(enc or "utf-8", errors="replace")
                else:
                    from_str += part
            # Nur Name ohne E-Mail-Adresse
            from_name = from_str.split("<")[0].strip().strip('"')

            # Datum
            date_raw = msg.get("Date", "")
            try:
                from email.utils import parsedate_to_datetime
                dt = parsedate_to_datetime(date_raw)
                dt_local = dt.astimezone(timezone(timedelta(hours=2)))
                date_str = dt_local.strftime("%d.%m. %H:%M")
            except:
                date_str = date_raw[:16]

            # Spam überspringen
            if "*** SPAM" in subj.upper() or "[SPAM]" in subj.upper():
                continue

            msgs.append({
                "account": "wtnet",
                "id": uid.decode(),
                "from": from_name or "Unbekannt",
                "from_email": cfg["email"],
                "subject": subj,
                "date": date_str,
                "preview": ""
            })

        mail.logout()
        return msgs

    except Exception as e:
        print(f"wtnet IMAP Fehler: {e}")
        return []


def get_emails_recent_wtnet():
    """Holt die letzten Mails von wtnet (gelesen + ungelesen)."""
    import imaplib, email as email_lib, re
    from email.header import decode_header
    try:
        wtnet_cfg = os.path.join(WORKSPACE, "config/wtnet_account.json")
        with open(wtnet_cfg) as f:
            cfg = json.load(f)
        mail = imaplib.IMAP4_SSL(cfg["imap_host"], cfg["imap_port"], timeout=10)
        mail.login(cfg["email"], cfg["password"])
        mail.select("INBOX", readonly=True)
        _, uid_data = mail.uid("search", None, "ALL")
        ids = uid_data[0].split()
        msgs = []
        for uid in reversed(ids[-10:]):
            _, data = mail.uid("fetch", uid, "(RFC822 FLAGS)")
            raw_data = data[0]
            flags = data[0][0] if isinstance(data[0], tuple) else b""
            raw = raw_data[1] if isinstance(raw_data, tuple) else None
            if not raw:
                continue
            msg = email_lib.message_from_bytes(raw)
            subj_raw = msg.get("Subject", "(kein Betreff)")
            subj_parts = decode_header(subj_raw)
            subj = "".join(p.decode(enc or "utf-8", errors="replace") if isinstance(p, bytes) else p for p, enc in subj_parts)
            from_raw = msg.get("From", "Unbekannt")
            from_parts = decode_header(from_raw)
            from_str = "".join(p.decode(enc or "utf-8", errors="replace") if isinstance(p, bytes) else p for p, enc in from_parts)
            from_name = from_str.split("<")[0].strip().strip('"')
            _addr_m = re.search(r"[\w.+-]+@[\w.-]+", from_str)
            from_email = _addr_m.group(0) if _addr_m else ""
            date_raw = msg.get("Date", "")
            try:
                from email.utils import parsedate_to_datetime
                dt = parsedate_to_datetime(date_raw).astimezone(timezone(timedelta(hours=2)))
                date_str = dt.strftime("%d.%m. %H:%M")
                is_today = dt.date() == datetime.now().date()
            except Exception:
                date_str, is_today = date_raw[:16], False
            is_read = b"\\Seen" in (flags if isinstance(flags, bytes) else b"")
            if "*** SPAM" in subj.upper() or "[SPAM]" in subj.upper():
                continue
            msgs.append({"account": "wtnet", "id": uid.decode(),
                         "from": from_name or "Unbekannt", "from_email": from_email,
                         "subject": subj, "date": date_str, "is_today": is_today,
                         "isRead": is_read, "preview": ""})
        mail.logout()
        return msgs
    except Exception as e:
        print(f"wtnet recent Fehler: {e}")
        return []


NEWSLETTER_WATCHLIST = Path(os.path.join(WORKSPACE, "config/newsletter_watchlist.json"))
NEWSLETTER_RESULTS   = Path(os.path.join(WORKSPACE, "cache/newsletter_results.json"))

MARKTGURU_KEY = "8Kk+pmbf7TgJ9nVj2cXeA7P5zBGv8iuutVVMRfOfvNE="
MARKTGURU_ZIP_FILE = Path(os.path.join(WORKSPACE, "config/marktguru_zip.txt"))
ALDI_OFFERS_FILE = Path(os.path.join(WORKSPACE, "cache/aldi_offers.json"))

def _marktguru_zip():
    return MARKTGURU_ZIP_FILE.read_text().strip() if MARKTGURU_ZIP_FILE.exists() else "22844"

def _aldi_offer_hits(q, limit):
    # marktguru.de führt Aldi Nord nicht (kein Drittanbieter-Prospektpartner) — eigene
    # Datenquelle über den wöchentlichen Newsletter-Scan (newsletter_scanner.py).
    if not ALDI_OFFERS_FILE.exists():
        return []
    try:
        data = json.loads(ALDI_OFFERS_FILE.read_text())
    except Exception:
        return []
    ql = q.strip().lower()
    hits = []
    for o in data.get("offers", []):
        if ql in o.get("name", "").lower() or ql in o.get("brand", "").lower():
            hits.append({
                "store":      "Aldi Nord",
                "brand":      o.get("brand", ""),
                "name":       o.get("name", ""),
                "desc":       "",
                "price":      o.get("price"),
                "old_price":  o.get("old_price"),
                "unit":       "",
                "valid_from": o.get("valid_from", ""),
                "valid_to":   o.get("valid_to", ""),
            })
    return hits[:limit]

def offers_search(q, limit=20):
    import urllib.request as _ur
    zip_code = _marktguru_zip()
    aldi_hits = _aldi_offer_hits(q, limit)
    mg_limit = max(1, limit - len(aldi_hits))
    url = (f"https://api.marktguru.de/api/v1/offers/search"
           f"?as=web&limit={mg_limit}&offset=0&q={urllib.parse.quote(q)}&zipCode={zip_code}")
    req = _ur.Request(url, headers={
        "x-apikey": MARKTGURU_KEY,
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0",
    })
    mg_error = None
    data = {}
    try:
        with _ur.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read())
    except Exception as e:
        mg_error = str(e)
    out = []
    for o in data.get("results", []):
        vd = o.get("validityDates", [{}])
        valid_from = vd[0].get("from", "")[:10] if vd else ""
        valid_to   = vd[0].get("to",   "")[:10] if vd else ""
        store = o["advertisers"][0]["name"] if o.get("advertisers") else "?"
        out.append({
            "store":      store,
            "brand":      o.get("brand", {}).get("name", "") if o.get("brand") else "",
            "name":       o.get("product", {}).get("name") or o.get("description", ""),
            "desc":       o.get("description", ""),
            "price":      o.get("price"),
            "old_price":  o.get("oldPrice"),
            "unit":       o.get("unit", {}).get("shortName", "") if o.get("unit") else "",
            "valid_from": valid_from,
            "valid_to":   valid_to,
        })
    out = aldi_hits + out
    result = {"results": out[:limit], "zip": zip_code}
    if data:
        result["total"] = data.get("filters", {}).get("retailers")
    if mg_error and not out:
        result["error"] = mg_error
    return result

def offers_set_zip(zip_code):
    z = zip_code.strip()
    if not z.isdigit() or len(z) != 5:
        return {"error": "Ungültige PLZ"}
    MARKTGURU_ZIP_FILE.write_text(z)
    return {"ok": True, "zip": z}

MAKLER_FILE = Path(os.path.join(WORKSPACE, "data/makler_status.json"))

def get_travel():
    if TRAVEL_FILE.exists():
        return json.loads(TRAVEL_FILE.read_text(encoding="utf-8"))
    return _travel_default()

def _travel_default():
    return {
        "urlaube": [
            {
                "id": "sommer2026",
                "titel": "Sommer Badeurlaub",
                "emoji": "🌊",
                "von": "2026-07-11",
                "bis": "2026-07-30",
                "naechte": 19,
                "reisende": 2,
                "status": "geplant",
                "danach": {
                    "von": "2026-07-31",
                    "bis": "2026-08-09",
                    "titel": "Steffi & Enkel",
                    "ort": "Kaufering",
                    "adresse": "Thomas-Morus-Str. 12b, 86916 Kaufering"
                },
                "kriterien_pauschal": [
                    "Flug ab Hamburg (HAM)",
                    "mind. 4 Sterne",
                    "Halbpension",
                    "Pool + kostenlose Liegen & Schirmen",
                    "Warm & sonnig (Türkei, Griechenland, Ägypten...)",
                    "Bestes Preis-Leistungs-Verhältnis"
                ],
                "kriterien_eigenanreise": [
                    "VW ID3 1st Edition (≈350 km Reichweite)",
                    "Hotel mit Badeurlaub-Charakter",
                    "Warm, Schwimmen möglich",
                    "Evtl. Pool",
                    "Südroute → Heimweg über Kaufering ideal",
                    "Empfohlen: Gardasee, Bodensee, Adria"
                ],
                "pauschal": {"empfehlung": None, "aktualisiert": None},
                "eigenanreise": {"empfehlung": None, "aktualisiert": None}
            }
        ]
    }

def save_travel_recommendation(urlaub_id, typ, data):
    travel = get_travel()
    for u in travel.get("urlaube", []):
        if u["id"] == urlaub_id:
            u[typ] = {
                "empfehlung": data,
                "aktualisiert": datetime.now().isoformat()
            }
            break
    TRAVEL_FILE.write_text(json.dumps(travel, ensure_ascii=False, indent=2))
    return {"ok": True}

def get_makler():
    if not MAKLER_FILE.exists():
        return {"regionen": [], "statuses": {}}
    data = json.loads(MAKLER_FILE.read_text())
    # Emails von Maklern aus Outlook prüfen (letzten 30 Tage)
    emails = []
    try:
        all_emails = [m["email"] for r in data["regionen"]
                      for m in r["makler"] if m.get("email")]
        from mission_control_api import get_token as _gt
        token = _gt()
        import urllib.request as _ur
        req = _ur.Request(
            "https://graph.microsoft.com/v1.0/me/messages"
            "?$filter=receivedDateTime ge " +
            (datetime.utcnow() - timedelta(days=30)).strftime("%Y-%m-%dT00:00:00Z") +
            "&$select=id,subject,from,receivedDateTime,isRead"
            "&$top=50&$orderby=receivedDateTime desc",
            headers={"Authorization": f"Bearer {token}"}
        )
        with _ur.urlopen(req, timeout=15) as r:
            msgs = json.loads(r.read()).get("value", [])
        for m in msgs:
            addr = m.get("from", {}).get("emailAddress", {}).get("address", "").lower()
            if any(addr == e.lower() or addr.split("@")[-1] in e.lower()
                   for e in all_emails if e):
                emails.append({
                    "id":       m["id"],
                    "subject":  m.get("subject", ""),
                    "from":     addr,
                    "date":     m.get("receivedDateTime", "")[:10],
                    "isRead":   m.get("isRead", True),
                })
    except Exception as e:
        emails = []
    data["inbox"] = emails
    try:
        _fmt = lambda f: datetime.fromtimestamp(f.stat().st_mtime).strftime("%d.%m.%Y %H:%M")
        data["stand_makler"] = _fmt(MAKLER_FILE)
        if IMMO_CRITERIA_FILE.exists():
            data["stand_kriterien"] = _fmt(IMMO_CRITERIA_FILE)
    except Exception:
        pass
    return data

def makler_set_status(makler_id, status, notiz=""):
    data = json.loads(MAKLER_FILE.read_text()) if MAKLER_FILE.exists() else {"regionen": [], "statuses": {}}
    data.setdefault("statuses", {})[makler_id] = {
        "status": status,
        "notiz":  notiz,
        "datum":  datetime.now().strftime("%d.%m.%Y"),
    }
    MAKLER_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    return {"ok": True}


IMMO_NEWS_CACHE = Path(os.path.join(WORKSPACE, "cache/immo_news.json"))
IMMO_FEEDS = [
    {"url": "https://rss.sueddeutsche.de/rss/Wirtschaft",                  "source": "Süddeutsche",  "filter": True},
    {"url": "https://www.handelsblatt.com/contentexport/feed/schlagzeilen", "source": "Handelsblatt", "filter": True},
    {"url": "https://www.faz.net/rss/aktuell/wirtschaft/",                  "source": "FAZ",          "filter": True},
    {"url": "https://www.n-tv.de/wirtschaft/rss",                           "source": "n-tv",         "filter": True},
    {"url": "https://www.spiegel.de/wirtschaft/index.rss",                  "source": "Spiegel",      "filter": True},
    {"url": "https://newsfeed.zeit.de/wirtschaft/index",                    "source": "Zeit",         "filter": True},
]
_IMMO_KW = [
    "immobilien", "immobilienmarkt", "immobilienpreis", "immobilienkauf",
    "wohnungsmarkt", "wohnungsnot", "wohnraum", "wohnungskauf",
    "eigenheim", "eigentumsquote", "grundstück", "neubau",
    "baufinanzierung", "bauzinsen", "baukredit", "hypothek",
    "miete", "mieten", "mietpreise", "mietrecht",
    "makler", "kaufpreis", "kaufnebenkosten",
    "haus kaufen", "wohnung kaufen", "häuser", "neubauwohnungen",
    "immobilienfonds", "wohnimmobilien",
    "bayern", "münchen", "ammersee", "starnberg", "landsberg", "weilheim",
    "oberbayern", "fünf-seen", "fürstenfeldbruck",
]

def get_immo_news(force=False):
    import xml.etree.ElementTree as ET, re as _re
    # Cache prüfen (3h TTL)
    if not force and IMMO_NEWS_CACHE.exists():
        try:
            cached = json.loads(IMMO_NEWS_CACHE.read_text())
            age = (datetime.now() - datetime.fromisoformat(cached.get("fetched_at","2000-01-01"))).total_seconds()
            if age < 10800:
                return cached
        except Exception:
            pass

    results = []
    for feed in IMMO_FEEDS:
        try:
            req = urllib.request.Request(feed["url"],
                  headers={"User-Agent": "Mozilla/5.0 (Bolla-MC/1.0)"})
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read().decode("utf-8", errors="replace")
            root = ET.fromstring(raw)
            _ch = root.find("channel"); channel = _ch if _ch is not None else root
            count = 0
            for item in channel.findall("item"):
                title   = (item.findtext("title")        or "").strip()
                desc_r  = (item.findtext("description")  or "").strip()
                link    = (item.findtext("link")         or "").strip()
                pubdate = (item.findtext("pubDate")      or "")[:22].strip()
                # HTML aus Beschreibung entfernen
                desc = _re.sub(r"<[^>]+>", " ", desc_r)
                desc = _re.sub(r"&[a-z]+;|&#\d+;", " ", desc)
                desc = _re.sub(r"\s+", " ", desc).strip()[:220]
                # Keyword-Filter
                combined = (title + " " + desc).lower()
                if feed.get("filter") and not any(kw in combined for kw in _IMMO_KW):
                    continue
                if not title or not link:
                    continue
                results.append({
                    "title":   title[:130],
                    "summary": desc,
                    "url":     link,
                    "source":  feed["source"],
                    "date":    pubdate,
                })
                count += 1
                if count >= 4:
                    break
        except Exception as e:
            print(f"Immo-News Feed-Fehler ({feed['source']}): {e}")

    # Duplikate per URL raus, max 10 Artikel
    seen, deduped = set(), []
    for r in results:
        if r["url"] not in seen:
            seen.add(r["url"])
            deduped.append(r)
        if len(deduped) >= 10:
            break

    out = {"fetched_at": datetime.now().isoformat(), "news": deduped}
    IMMO_NEWS_CACHE.write_text(json.dumps(out, ensure_ascii=False, indent=2))
    return out

_SUMMARY_KEYWORDS = [
    "immobilien", "preis", "preis", "kaufpreis", "miete", "mieten", "zinsen", "bauzins",
    "baufinanzierung", "kredit", "hypothek", "rendite", "neubau", "grundstück",
    "eigenheim", "wohnungsmarkt", "wohnungsnot", "eigentumsquote",
    "markt", "angebot", "nachfrage", "leerstand", "förderung", "förderprogramm",
    "münchen", "bayern", "ammersee", "starnberg", "landsberg", "weilheim",
    "makler", "notarkosten", "grunderwerbsteuer",
]

def summarize_immo_news(title, summary_text):
    prompt = (
        "Du bist Bolla, Chris Mandels KI-Assistent. Chris hat einen Immobilienmarkt-Artikel angeklickt.\n"
        "Schreib eine kurze, prägnante Zusammenfassung auf Deutsch (3–5 Sätze, kein Bullshit).\n"
        "Hebe WICHTIGE Begriffe mit <mark>…</mark> hervor — Zahlen, Preise, Zinssätze, Orte, Trends.\n"
        "Antworte NUR mit dem HTML-Fließtext (keine Überschrift, kein <html>, kein <body>).\n\n"
        f"Titel: {title}\n"
        f"Teaser: {summary_text or '(kein Teaser)'}\n"
    )
    try:
        r = subprocess.run([CLAUDE_BIN, "-p", prompt], capture_output=True, text=True, timeout=45)
        raw = (r.stdout or "").strip()
        if not raw:
            return {"error": "Keine Antwort von Claude."}
        # Paragraphen in <p> wickeln wenn kein HTML vorhanden
        if "<p>" not in raw and "<mark>" not in raw:
            raw = "<p>" + raw.replace("\n\n", "</p><p>") + "</p>"
        elif "<p>" not in raw:
            raw = "<p>" + raw + "</p>"
        return {"html": raw}
    except subprocess.TimeoutExpired:
        return {"error": "Timeout — Claude hat zu lange gebraucht."}
    except Exception as e:
        return {"error": str(e)}

_IMMO_CRITERIA_DEFAULT = {
    "lage": [
        "Ort mit Gesundheitszentrum / Fitness + Sauna",
        "Lage: südlich der A8, zwischen Lech (Landsberg–Füssen) und Bad Tölz/Holzkirchen, bis Garmisch; in München nur westliche/südwestliche Stadtteile (z. B. Pasing)",
        "Einkaufsmöglichkeiten / Bäcker",
    ],
    "objekt": [
        "Penthouse inkl. Terrasse Südlage",
        "Neubau – oder günstig + Renovierung",
        "ca. 100 qm (ohne Terrasse)",
        "4 Zimmer (3,5)",
        "Max. 3-stöckig – keine Nachbar-Einsicht auf Terrasse",
        "Fußbodenheizung – Wärmepumpe / Fernwärme",
        "Terrasse: Südlage, Grill, Markise",
        "Parkett / Fliesen",
        "Bad: Dusche ebenerdig, Badewanne",
        "Keller / Abstellkammer",
        "Tiefgarage mit Ladestation",
        "Kein Straßenlärm / keine Autobahnnähe",
    ],
    "optional": [
        "Kaminofen (Einbau)",
        "Elektrische Rollläden",
        "Home-Steuerung Elektrik",
    ],
}

def get_crontab():
    import subprocess as _sp, re as _re3
    try:
        r = _sp.run(['crontab', '-l'], capture_output=True, text=True)
        entries = []
        for raw in r.stdout.splitlines():
            line = raw.strip()
            if not line or line.startswith('#'):
                continue
            parts = line.split(None, 5)
            if not parts:
                continue
            if parts[0] == '@reboot':
                schedule = '@reboot'
                cmd = ' '.join(parts[1:]) if len(parts) > 1 else ''
            elif len(parts) >= 6:
                schedule = ' '.join(parts[:5])
                cmd = parts[5]
            else:
                continue
            cmd = _re3.sub(r'\s*>>\s*\S+.*$', '', cmd).strip()
            cmd = _re3.sub(r'\s*2>&1$', '', cmd).strip()
            entries.append({'schedule': schedule, 'cmd': cmd})
        return entries
    except Exception as e:
        return []

def get_claude_version():
    """Claude-Code-Versionsstatus fürs mp-Dashboard.
    Liest die TATSÄCHLICH laufende Version direkt aus /proc/<pid>/exe (zeigt auf
    .../versions/X) und vergleicht sie mit der bereitliegenden Version (Symlink-Ziel
    von ~/.local/bin/claude). Unterschied → Neustart fällig.
    Robuster als der frühere mtime/etime-Ansatz: erkennt den Prozess unabhängig davon,
    wie sein argv[0] aussieht ('claude' vs. voller Pfad)."""
    import subprocess as _sp, time as _t, os as _os
    info = {"running": False, "needs_restart": False,
            "available_version": None, "running_version": None,
            "uptime_human": None, "uptime_days": None}
    # Bereitliegende Version = Symlink-Ziel
    try:
        target = _os.path.realpath("/home/bolla/.local/bin/claude")
        info["available_version"] = _os.path.basename(target)
    except Exception:
        pass
    # Laufenden claude-Prozess finden (über exe-Symlink, nicht über argv)
    try:
        r = _sp.run(["pgrep", "-x", "claude"], capture_output=True, text=True)
        pids = [p for p in r.stdout.split() if p.strip()]
        best = None  # (etimes, pid, running_version)
        for pid in pids:
            try:
                exe = _os.readlink(f"/proc/{pid}/exe")
            except Exception:
                continue
            if "/claude/versions/" not in exe:
                continue
            ver = _os.path.basename(exe)
            try:
                e = int(_sp.run(["ps", "-o", "etimes=", "-p", pid],
                                capture_output=True, text=True).stdout.strip())
            except Exception:
                e = 0
            # Ältesten Prozess nehmen (der am ehesten veraltet ist)
            if best is None or e > best[0]:
                best = (e, pid, ver)
        if best:
            secs, _pid, info["running_version"] = best
            info["running"] = True
            info["uptime_days"] = round(secs / 86400.0, 1)
            h = secs // 3600
            if h >= 24:
                info["uptime_human"] = f"{int(h // 24)}d {int(h % 24)}h"
            else:
                info["uptime_human"] = f"{int(h)}h {int((secs % 3600) // 60)}m"
            # Direkter Versionsvergleich: läuft ≠ bereit → Neustart
            if info["available_version"] and info["running_version"] != info["available_version"]:
                info["needs_restart"] = True
    except Exception:
        pass
    return info

def get_immo_criteria():
    if IMMO_CRITERIA_FILE.exists():
        return json.loads(IMMO_CRITERIA_FILE.read_text())
    return _IMMO_CRITERIA_DEFAULT

def save_immo_criteria(data):
    list_keys = {"lage", "objekt", "optional"}
    clean = {k: [str(x) for x in v] for k, v in data.items() if k in list_keys and isinstance(v, list)}
    if "priorities" in data and isinstance(data["priorities"], dict):
        clean["priorities"] = {str(k): str(v) for k, v in data["priorities"].items()}
    IMMO_CRITERIA_FILE.write_text(json.dumps(clean, ensure_ascii=False, indent=2))
    return {"ok": True}


def get_immo_bookmarks():
    if IMMO_BOOKMARKS_FILE.exists():
        return json.loads(IMMO_BOOKMARKS_FILE.read_text())
    return []

def save_immo_bookmark(data):
    bookmarks = get_immo_bookmarks()
    bid = str(int(datetime.now().timestamp() * 1000))
    entry = {
        "id":           bid,
        "title":        data.get("title", "").strip()[:200],
        "source":       data.get("source", "").strip(),
        "url":          data.get("url", "").strip(),
        "date":         data.get("date", "").strip(),
        "saved_at":     datetime.now().isoformat(),
        "category":     data.get("category", "Sonstiges").strip(),
        "summary_html": data.get("summary_html", "").strip(),
        "notiz":        data.get("notiz", "").strip(),
    }
    bookmarks.append(entry)
    IMMO_BOOKMARKS_FILE.write_text(json.dumps(bookmarks, ensure_ascii=False, indent=2))
    return {"ok": True, "id": bid}

def delete_immo_bookmark(bid):
    bookmarks = get_immo_bookmarks()
    bookmarks = [b for b in bookmarks if b.get("id") != bid]
    IMMO_BOOKMARKS_FILE.write_text(json.dumps(bookmarks, ensure_ascii=False, indent=2))
    return {"ok": True}

def update_immo_bookmark(bid, data):
    bookmarks = get_immo_bookmarks()
    for b in bookmarks:
        if b.get("id") == bid:
            if "notiz" in data:
                b["notiz"] = data["notiz"].strip()
            if "category" in data:
                b["category"] = data["category"].strip()
            break
    IMMO_BOOKMARKS_FILE.write_text(json.dumps(bookmarks, ensure_ascii=False, indent=2))
    return {"ok": True}


def get_newsletter():
    """Gibt Watchlist + letzte Scan-Ergebnisse zurück."""
    watchlist = json.loads(NEWSLETTER_WATCHLIST.read_text()) if NEWSLETTER_WATCHLIST.exists() else []
    results   = json.loads(NEWSLETTER_RESULTS.read_text())   if NEWSLETTER_RESULTS.exists()   else {"scanned_at": None, "results": []}
    return {"watchlist": watchlist, "scanned_at": results.get("scanned_at"), "results": results.get("results", [])}

def newsletter_watchlist_update(data):
    """Fügt einen Begriff hinzu oder entfernt ihn."""
    watchlist = json.loads(NEWSLETTER_WATCHLIST.read_text()) if NEWSLETTER_WATCHLIST.exists() else []
    if "add" in data:
        term = data["add"].strip().lower()
        if term and term not in watchlist:
            watchlist.append(term)
    if "remove" in data:
        watchlist = [w for w in watchlist if w != data["remove"]]
    NEWSLETTER_WATCHLIST.write_text(json.dumps(watchlist, ensure_ascii=False))
    return {"watchlist": watchlist}

def newsletter_scan_now():
    """Startet den Newsletter-Scanner sofort im Hintergrund."""
    _p = subprocess.Popen(["python3", os.path.join(WORKSPACE,"scripts/newsletter_scanner.py")],
              stdout=open(os.path.join(WORKSPACE,"logs/newsletter_scanner.log"),"a"),
              stderr=subprocess.STDOUT)
    return {"ok": True, "text": "Scan gestartet — dauert ca. 30–60 Sek."}

def newsletter_search(term):
    """Sofortsuche: scannt aktuelle Newsletter nach einem Begriff, speichert nichts."""
    import sys as _sys
    _sys.path.insert(0, os.path.join(WORKSPACE, "scripts"))
    from newsletter_scanner import fetch_outlook_newsletters, fetch_wtnet_newsletters, analyse_mail
    mails = fetch_outlook_newsletters() + fetch_wtnet_newsletters()
    results = []
    for mail in mails:
        hits = analyse_mail(mail, [term])
        for h in hits:
            results.append({
                "store": mail["store"]["name"], "color": mail["store"]["color"],
                "text_color": mail["store"].get("text","#fff"),
                "artikel": h.get("artikel",""), "preis": h.get("preis",""),
                "gueltig_von": h.get("gueltig_von",""), "gueltig_bis": h.get("gueltig_bis",""),
                "hinweis": h.get("hinweis",""), "mail_date": mail["date"], "subject": mail["subject"],
            })
    return {"results": results, "term": term, "mails_checked": len(mails)}


# ── Spam-Regeln (vom Mail-Prüfen vorgeschlagen, vom Watcher angewendet) ───────
OWN_DOMAINS = {"wtnet.de", "outlook.de", "outlook.com", "gmail.com", "googlemail.com",
               "lg-n.de", "hotmail.com", "hotmail.de", "live.de", "live.com"}
SPAM_RULES_FILE = os.path.join(WORKSPACE, "config/spam_rules.json")


def _sanitize_rule(rg):
    """Validiert einen Regel-Vorschlag. Gibt sauberes Dict zurück oder None.
    Schützt davor, dass je eine von Chris' eigenen Domains geblockt wird."""
    if not isinstance(rg, dict):
        return None
    typ  = (rg.get("typ")  or "").strip()
    wert = (rg.get("wert") or "").strip()
    label = (rg.get("label") or "").strip()
    if typ not in ("cyrillic", "cjk", "subject_keyword", "sender_domain"):
        return None
    if typ == "sender_domain":
        dom = wert.lower().lstrip("@")
        if not dom or any(dom == d or dom.endswith("." + d) for d in OWN_DOMAINS):
            return None  # eigene Domain → niemals blocken (Absender ist fälschbar)
        wert = dom
    if typ == "subject_keyword" and not wert:
        return None
    if not label:
        label = {"cyrillic": "Betreff überwiegend kyrillisch",
                 "cjk": "Betreff ostasiatisch (JP/CN/KR)",
                 "subject_keyword": f"Betreff enthält '{wert}'",
                 "sender_domain": f"Absender-Domain {wert}"}[typ]
    return {"typ": typ, "wert": wert, "label": label}


def _cyrillic_ratio_s(s):
    """Anteil kyrillischer Buchstaben an allen Buchstaben (0..1)."""
    s = s or ""
    letters = [c for c in s if c.isalpha()]
    if not letters:
        return 0.0
    cyr = sum(1 for c in letters if "Ѐ" <= c <= "ӿ")
    return cyr / len(letters)


def _cjk_ratio_s(s):
    """Anteil ostasiatischer Zeichen (JP/CN/KR) an allen Wort-Zeichen (0..1)."""
    def _is_cjk(c):
        return ("぀" <= c <= "ゟ" or "゠" <= c <= "ヿ"
                or "一" <= c <= "鿿" or "가" <= c <= "힣")
    chars = [c for c in (s or "") if c.isalpha() or _is_cjk(c)]
    if not chars:
        return 0.0
    return sum(1 for c in chars if _is_cjk(c)) / len(chars)


def _existing_rule_covers(subject, sender_email):
    """Greift schon eine gespeicherte Regel auf diese Mail? → Label oder None.
    Spiegelt die rule_match-Logik aus spam_watcher.py wider."""
    try:
        if not os.path.exists(SPAM_RULES_FILE):
            return None
        with open(SPAM_RULES_FILE, encoding="utf-8") as f:
            rules = json.load(f).get("rules", [])
    except Exception:
        return None
    subj = subject or ""
    snd  = (sender_email or "").lower()
    for r in rules:
        typ  = r.get("typ")
        wert = (r.get("wert") or "")
        if typ == "cyrillic" and (_cyrillic_ratio_s(subj) >= 0.2 or _cyrillic_ratio_s(snd) >= 0.3):
            return r.get("label") or "Betreff überwiegend kyrillisch"
        if typ == "cjk" and (_cjk_ratio_s(subj) >= 0.2 or _cjk_ratio_s(snd) >= 0.3):
            return r.get("label") or "Betreff ostasiatisch (JP/CN/KR)"
        if typ == "subject_keyword" and wert and wert.lower() in subj.lower():
            return r.get("label") or f"Betreff enthält '{wert}'"
        if typ == "sender_domain" and wert:
            dom = wert.lower().lstrip("@")
            if snd == dom or snd.endswith("@" + dom) or snd.endswith("." + dom):
                return r.get("label") or f"Absender-Domain {wert}"
    return None


def _parse_mail_analysis(raw):
    """Robuste Extraktion von {antwort, spam, regel} aus der KI-Ausgabe.
    Fällt bei kaputtem JSON NICHT aus: die freie 'antwort' enthält oft
    unescapte Anführungszeichen (Zitate wie »auf L'Oreal & Co.«), die
    json.loads sprengen. Dann ziehen wir spam/regel/antwort per Regex —
    die sind strukturiert bzw. klar abgegrenzt."""
    import re
    js = raw or ""
    if "```" in js:
        seg = js.split("```")[1]
        js = seg[4:] if seg.lstrip().lower().startswith("json") else seg
    i, j = js.find("{"), js.rfind("}")
    if i < 0 or j <= i:
        return None
    block = js[i:j + 1]
    # 1) Der Normalfall: sauberes JSON
    try:
        return json.loads(block)
    except Exception:
        pass
    # 2) Fallback: Felder einzeln bergen
    out = {}
    m = re.search(r'"spam"\s*:\s*(true|false)', block, re.I)
    out["spam"] = bool(m and m.group(1).lower() == "true")
    mr = re.search(r'"regel"\s*:\s*(\{.*?\}|null)', block, re.S)
    if mr and mr.group(1).strip() != "null":
        try:
            out["regel"] = json.loads(mr.group(1))
        except Exception:
            out["regel"] = None
    else:
        out["regel"] = None
    # antwort: alles zwischen "antwort":"  und  ", "spam"  (nur DIESES "," + "spam"
    # ist der echte Trenner — stray-Quotes im Text stehen nie davor)
    ma = re.search(r'"antwort"\s*:\s*"(.*?)"\s*,\s*"spam"', block, re.S)
    if ma:
        out["antwort"] = ma.group(1).replace('\\n', '\n').replace('\\"', '"').replace('\\/', '/')
    return out


def spam_rule_add(data):
    """Speichert eine vom Prüfen vorgeschlagene Spam-Regel in spam_rules.json."""
    clean = _sanitize_rule(data.get("rule") or {})
    if not clean:
        return {"ok": False, "error": "Regel ungültig oder betrifft eine eigene Domain — nicht gespeichert."}
    try:
        rules = []
        if os.path.exists(SPAM_RULES_FILE):
            with open(SPAM_RULES_FILE, encoding="utf-8") as f:
                rules = json.load(f).get("rules", [])
        for r in rules:
            if r.get("typ") == clean["typ"] and (r.get("wert", "").lower() == clean["wert"].lower()):
                return {"ok": True, "text": f"Regel gab's schon: {clean['label']}", "rule": clean}
        rules.append(clean)
        with open(SPAM_RULES_FILE, "w", encoding="utf-8") as f:
            json.dump({"rules": rules}, f, ensure_ascii=False, indent=2)
        return {"ok": True, "text": f"✓ Regel aktiv: {clean['label']} — läuft ab jetzt alle 15 Min mit.",
                "rule": clean}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ── Reiseplaner: eigene Notizen + Unterkünfte pro Station ─────────────────────
REISE_DATA_FILE = os.path.join(WORKSPACE, "data/reise_notizen.json")


def reise_get():
    """Alle benutzerdefinierten Notizen/Unterkünfte, keyed nach Station-ID."""
    if os.path.exists(REISE_DATA_FILE):
        try:
            with open(REISE_DATA_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


_REISE_UA = {"User-Agent": "bolla-reiseplaner/1.0 (chrismandel13@gmail.com)"}
_REISE_GEO_CACHE = os.path.join(WORKSPACE, "config/reise_geocache.json")


def _reise_stationen_full():
    """Alle Etappen mit vollen Feldern aus SR_ROUTE in index.html geparst —
    eine Quelle, kein Drift (Frontend-JS bleibt die einzige Datenquelle)."""
    import re
    idx = os.path.join(WORKSPACE, "mission-control/index.html")
    txt = open(idx, encoding="utf-8").read()
    blk = re.search(r"const SR_ROUTE\s*=\s*\[(.*?)\n\];", txt, re.S)
    src = blk.group(1) if blk else txt
    out = []
    for m in re.finditer(r"\{\s*nr:\s*\d+.*?\]\s*\}", src, re.S):
        b = m.group(0)

        def f(pat, default=""):
            mm = re.search(pat, b, re.S)
            return mm.group(1) if mm else default

        aufenthalt = f(r"\baufenthalt:'([^']*)'")
        highlights = re.findall(r"'((?:[^'\\]|\\.)*)'", f(r"highlights:\[(.*?)\]"))
        tagesplan = re.findall(r"'((?:[^'\\]|\\.)*)'", f(r"tagesplan:\[(.*?)\]"))
        hlinfo_raw = re.findall(r"'((?:[^'\\]|\\.)*)'", f(r"hlInfo:\[(.*?)\]"))
        hlinfo = {}
        for entry in hlinfo_raw:
            parts = entry.split("|")
            if len(parts) == 3:
                hl, txt, park = parts
                if txt or park:
                    hlinfo[hl] = {"text": txt, "park": park}
        out.append({
            "id": f(r"\bid:'([^']*)'"),
            "name": f(r"\bname:'([^']*)'"),
            "region": f(r"\bregion:'([^']*)'"),
            "farbe": f(r"\bfarbe:'([^']*)'", "#6366f1"),
            "lat": float(f(r"\blat:\s*([\d.]+)", "0") or 0),
            "lon": float(f(r"\blon:\s*([\d.]+)", "0") or 0),
            "tag": f(r"\btag:'([^']*)'"),
            "datum": f(r"\bdatum:'([^']*)'"),
            "tageszeit": f(r"\btageszeit:'([^']*)'"),
            "aufenthalt": aufenthalt,
            "anfahrt": f(r"\banfahrt:'([^']*)'"),
            "tipp": f(r"\btipp:'([^']*)'"),
            "beschreibung": f(r"\bbeschreibung:'([^']*)'"),
            "infoUrl": f(r"\binfoUrl:'([^']*)'"),
            "distKm": float(f(r"\bdistKm:\s*([\d.]+)", "0") or 0),
            "dauerMin": float(f(r"\bdauerMin:\s*([\d.]+)", "0") or 0),
            "retour": bool(re.search(r"\bretour:\s*true", b)),
            "faehre": bool(re.search(r"\bfaehre:\s*true", b)),
            "highlights": highlights,
            "hlinfo": hlinfo,  # {highlight_text: {text, park}} — 1-2 Sätze Zusatzinfo + Parkhinweis je Sehenswürdigkeit
            "tagesplan": tagesplan,  # halbtags-genaue Zusatzplanung für Standquartier-Tage, Format 'Tag|Halbtag|Titel|Text'
            "ueber": bool(re.search(r"Übernachtung", aufenthalt, re.I)),  # jede Übernachtung = Hauptstation (wie im Frontend)
            "lang": "Übernachtungen" in aufenthalt,  # 2+ Nächte = Laufplan-Kandidat
        })
    return out


def _reise_etappen():
    """Etappen (id → name, lat, lon) aus SR_ROUTE — schlanker Blick auf _reise_stationen_full()."""
    return {s["id"]: {"name": s["name"], "lat": s["lat"], "lon": s["lon"]}
            for s in _reise_stationen_full()}


def _reise_geocode(query):
    """Ort/Adresse → (lat, lon) via Nominatim (kostenlos), mit Datei-Cache. None bei Fehlschlag."""
    import urllib.request, urllib.parse
    query = (query or "").strip()
    if not query:
        return None
    try:
        cache = json.loads(open(_REISE_GEO_CACHE).read()) if os.path.exists(_REISE_GEO_CACHE) else {}
    except Exception:
        cache = {}
    if query in cache:
        v = cache[query]
        return tuple(v) if v else None
    res = None
    try:
        qs = urllib.parse.urlencode({"q": query, "format": "json", "limit": "1"})
        req = urllib.request.Request("https://nominatim.openstreetmap.org/search?" + qs, headers=_REISE_UA)
        j = json.loads(urllib.request.urlopen(req, timeout=15).read())
        if j:
            res = (float(j[0]["lat"]), float(j[0]["lon"]))
    except Exception:
        res = None
    cache[query] = list(res) if res else None
    try:
        open(_REISE_GEO_CACHE, "w").write(json.dumps(cache, ensure_ascii=False, indent=2))
    except Exception:
        pass
    return res

_REISE_REV_CACHE = os.path.join(WORKSPACE, "config/reise_revcache.json")
_REISE_PLZ_CACHE = os.path.join(WORKSPACE, "config/reise_plzcache.json")

def _reise_plz_ort(postcode):
    """PLZ → amtlicher Postort via Nominatim-Postleitzahl-Suche (Cache).
    Grund: reverse-Geocoding auf einen Punkt liefert oft den nächsten Weiler/die
    kleinste Ortschaft (z.B. 'Marstetten') statt des Postorts, den man fürs Navi
    braucht (hier 'Aitrach', PLZ 88319) — entdeckt 03.08.2026. Die separate
    PLZ-Suche trifft zuverlässig den richtigen (größeren) Ort."""
    import urllib.request, urllib.parse
    postcode = (postcode or "").strip()
    if not postcode:
        return None
    try:
        cache = json.loads(open(_REISE_PLZ_CACHE).read()) if os.path.exists(_REISE_PLZ_CACHE) else {}
    except Exception:
        cache = {}
    if postcode in cache:
        return cache[postcode]
    res = None
    try:
        qs = urllib.parse.urlencode({"postalcode": postcode, "country": "Germany", "format": "json", "addressdetails": "1", "limit": "1"})
        req = urllib.request.Request("https://nominatim.openstreetmap.org/search?" + qs, headers=_REISE_UA)
        j = json.loads(urllib.request.urlopen(req, timeout=15).read())
        if j:
            a = j[0].get("address", {})
            res = a.get("city") or a.get("town") or a.get("village") or a.get("municipality")
    except Exception:
        res = None
    cache[postcode] = res
    try:
        open(_REISE_PLZ_CACHE, "w").write(json.dumps(cache, ensure_ascii=False, indent=2))
    except Exception:
        pass
    return res

def _reise_reverse_geocode(lat, lon):
    """(lat, lon) → lesbare Adresse via Nominatim reverse (kostenlos), mit Datei-Cache.
    Nur lazy/on-demand aufrufen (z.B. bei Klick auf eine einzelne Station) — NICHT im
    Batch für viele Punkte, das würde Nominatims Fair-Use-Grenze sprengen."""
    import urllib.request, urllib.parse
    try:
        lat_f, lon_f = round(float(lat), 5), round(float(lon), 5)
    except (TypeError, ValueError):
        return None
    key = f"{lat_f},{lon_f}"
    try:
        cache = json.loads(open(_REISE_REV_CACHE).read()) if os.path.exists(_REISE_REV_CACHE) else {}
    except Exception:
        cache = {}
    if key in cache:
        return cache[key]
    res = None
    try:
        qs = urllib.parse.urlencode({"lat": lat_f, "lon": lon_f, "format": "json", "zoom": "18", "addressdetails": "1"})
        req = urllib.request.Request("https://nominatim.openstreetmap.org/reverse?" + qs, headers=_REISE_UA)
        j = json.loads(urllib.request.urlopen(req, timeout=15).read())
        a = j.get("address", {})
        street = " ".join(filter(None, [a.get("road"), a.get("house_number")]))
        postcode = a.get("postcode") or ""
        city = _reise_plz_ort(postcode) or a.get("city") or a.get("town") or a.get("village") or a.get("municipality") or ""
        plz_city = " ".join(filter(None, [postcode, city]))
        res = ", ".join(filter(None, [street, plz_city])) or j.get("display_name")
    except Exception:
        res = None
    cache[key] = res
    try:
        open(_REISE_REV_CACHE, "w").write(json.dumps(cache, ensure_ascii=False, indent=2))
    except Exception:
        pass
    return res


def _reise_osrm(lat1, lon1, lat2, lon2):
    """Fahrstrecke (km) + Fahrzeit (min) via OSRM (kostenlos). None bei Fehlschlag."""
    import urllib.request
    try:
        url = (f"http://router.project-osrm.org/route/v1/driving/"
               f"{lon1},{lat1};{lon2},{lat2}?overview=false")
        j = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=_REISE_UA), timeout=20).read())
        if j.get("code") == "Ok" and j.get("routes"):
            rt = j["routes"][0]
            return round(rt["distance"] / 1000, 1), round(rt["duration"] / 60)
    except Exception:
        pass
    return None


def reise_hotel_distanz(entry, sid):
    """Fahrstrecke Hotel → Etappenziel (Stadt, sofern kein eigenes Ziel gesetzt).
    Ergänzt entry um hotel_lat/lon, ziel_dist_km, ziel_dauer_min, ziel_name. Return True bei Erfolg."""
    et = _reise_etappen().get(sid)
    if not et:
        return False
    # Zielpunkt: eigenes Ziel (ziel_lat/lon, z.B. Sightseeing) sonst Etappen-Stadt
    ziel_lat = entry.get("ziel_lat") or et["lat"]
    ziel_lon = entry.get("ziel_lon") or et["lon"]
    ziel_name = entry.get("ziel_name") or et["name"]
    # Hotel geocoden — Kaskade: gespeicherte Adresse → Name+Etappe → nur Name
    hotel = None
    for q in [entry.get("hotel_adresse"),
              f"{entry.get('unterkunft_name','')}, {et['name']}, Deutschland",
              entry.get("unterkunft_name")]:
        if q and q.strip():
            hotel = _reise_geocode(q)
            if hotel:
                break
    if not hotel:
        return False
    route = _reise_osrm(hotel[0], hotel[1], ziel_lat, ziel_lon)
    entry["hotel_lat"], entry["hotel_lon"] = hotel[0], hotel[1]
    entry["ziel_name"] = ziel_name
    if route:
        entry["ziel_dist_km"], entry["ziel_dauer_min"] = route
        return True
    return False


def reise_save(data):
    """Speichert Notiz + Unterkunft für eine Station (id)."""
    sid = (data.get("id") or "").strip()
    if not sid:
        return {"ok": False, "error": "Keine Station-ID."}
    try:
        store = reise_get()
        entry = store.get(sid, {})
        old_hotel = entry.get("unterkunft_name", ""); old_adr = entry.get("hotel_adresse", "")
        old_ci = entry.get("checkin", ""); old_co = entry.get("checkout", ""); old_frist = entry.get("stornofrist", "")
        for k in ("notiz", "unterkunft_name", "unterkunft_link", "checkin", "checkout", "stornofrist", "buchungsnr", "hotel_adresse"):
            if k in data:
                entry[k] = (data.get(k) or "").strip()
        hotel = entry.get("unterkunft_name", "")
        hotel_changed = hotel != old_hotel or entry.get("hotel_adresse", "") != old_adr
        dates_changed = entry.get("checkin", "") != old_ci or entry.get("checkout", "") != old_co or entry.get("stornofrist", "") != old_frist
        # Fahrstrecke Hotel → Ziel (nur bei geändertem Hotel oder wenn noch keine berechnet)
        if hotel and (hotel_changed or "ziel_dist_km" not in entry):
            reise_hotel_distanz(entry, sid)
        elif not hotel:
            for k in ("hotel_lat", "hotel_lon", "ziel_dist_km", "ziel_dauer_min", "ziel_name"):
                entry.pop(k, None)
        store[sid] = entry
        os.makedirs(os.path.dirname(REISE_DATA_FILE), exist_ok=True)
        with open(REISE_DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(store, f, ensure_ascii=False, indent=2)
        # Kalender automatisch (Aufenthalt + Storno) — nur bei relevanter Änderung
        cal = ""
        if hotel_changed or dates_changed:
            station = _reise_etappen().get(sid, {}).get("name", sid)
            r = reise_calendar_sync(sid, entry, station)
            if r.get("ok") and r.get("angelegt"):
                cal = " · 📅 " + " + ".join(r["angelegt"]) + " im Kalender"
        return {"ok": True, "text": "✓ Gespeichert" + cal, "entry": entry}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def reise_storno_nudge(data):
    """Schickt eine Storno-Erinnerung für eine Unterkunft an Telegram."""
    import urllib.request as _ur, urllib.parse as _up
    station = (data.get("station") or "").strip()
    name    = (data.get("unterkunft_name") or "Unterkunft").strip()
    link    = (data.get("unterkunft_link") or "").strip()
    frist   = (data.get("stornofrist") or "").strip()
    try:
        tg = json.load(open(os.path.join(WORKSPACE, "config/telegram_bot.json")))
        msg = f"\U0001f3e8 *Storno-Erinnerung — {station or 'Reise'}*\n\n{name}"
        if frist:
            msg += f"\n⏰ Kostenlos stornierbar bis: *{frist}*"
        if link:
            msg += f"\n\U0001f517 [Buchung öffnen]({link})"
        msg += "\n\n_Noch behalten oder stornieren?_ \U0001f43e"
        qs = _up.urlencode({"chat_id": tg["chris_id"], "text": msg,
                            "parse_mode": "Markdown", "disable_web_page_preview": "true"})
        _ur.urlopen(f"https://api.telegram.org/bot{tg['bot_token']}/sendMessage?{qs}", timeout=5)
        return {"ok": True, "text": "✓ Erinnerung an Telegram geschickt"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _graph_calendar_token():
    """Access-Token mit Calendars.ReadWrite (gleiches Konto/Token wie mail_to_calendar.py)."""
    import urllib.request, urllib.parse
    from pathlib import Path
    cfg  = json.loads(Path(os.path.join(WORKSPACE, "config/outlook_oauth2.json")).read_text())
    tokf = os.path.join(WORKSPACE, "config/outlook_token.json")
    tok  = json.loads(Path(tokf).read_text())
    data = urllib.parse.urlencode({
        "client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
        "refresh_token": tok["refresh_token"], "grant_type": "refresh_token",
        "scope": "Mail.ReadWrite Mail.Send Calendars.ReadWrite Contacts.ReadWrite Tasks.ReadWrite offline_access",
    }).encode()
    req = urllib.request.Request("https://login.microsoftonline.com/consumers/oauth2/v2.0/token",
                                 data=data, method="POST")
    with _TOKEN_LOCK:
        with urllib.request.urlopen(req, timeout=20) as r:
            new = json.loads(r.read())
        tok.update(new)
        _atomic_write_json(tokf, tok)
    return new["access_token"]


def reise_calendar_storno(data):
    """Legt einen Outlook-Ganztags-Termin für die Storno-Frist an (Erinnerung 2 Tage vorher)."""
    import urllib.request
    from datetime import datetime as _dt, timedelta as _td
    station = (data.get("station") or "Reise").strip()
    name    = (data.get("unterkunft_name") or "Unterkunft").strip()
    link    = (data.get("unterkunft_link") or "").strip()
    frist   = (data.get("stornofrist") or "").strip()   # YYYY-MM-DD
    if not frist:
        return {"ok": False, "error": "Keine Storno-Frist angegeben."}
    try:
        d0 = _dt.strptime(frist, "%Y-%m-%d").date()
        d1 = d0 + _td(days=1)
        token = _graph_calendar_token()
        body_text = (f"Kostenlos stornierbar bis {d0.strftime('%d.%m.%Y')}.\n"
                     + (f"🔗 {link}\n" if link else "")
                     + "\nBehalten oder stornieren? — Bolla 🐾 (Reiseplaner)")
        event = {
            "subject": f"⏰ Storno-Frist: {name} ({station})",
            "start": {"dateTime": d0.strftime("%Y-%m-%dT00:00:00"), "timeZone": "Europe/Berlin"},
            "end":   {"dateTime": d1.strftime("%Y-%m-%dT00:00:00"), "timeZone": "Europe/Berlin"},
            "isAllDay": True,
            "isReminderOn": True,
            "reminderMinutesBeforeStart": 2880,  # 2 Tage vorher
            "body": {"contentType": "Text", "content": body_text},
            "categories": ["Wichtig"],
        }
        req = urllib.request.Request("https://graph.microsoft.com/v1.0/me/calendar/events",
                data=json.dumps(event).encode(), method="POST",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            res = json.loads(r.read())
        if res.get("id"):
            return {"ok": True, "text": f"✓ Kalendereintrag am {d0.strftime('%d.%m.%Y')} (Erinnerung 2 Tage vorher)"}
        return {"ok": False, "error": "Antwort ohne Event-ID"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def reise_calendar_sync(sid, entry, station):
    """Legt/aktualisiert Aufenthalts- + Storno-Termin einer Etappe im Outlook-Kalender.
    Idempotent: alte Reiseplaner-Termine dieser Etappe (Body-Marker [rp:sid]) werden zuerst
    gelöscht, dann neu angelegt — kein Duplizieren beim erneuten Speichern."""
    import urllib.request, urllib.parse
    from datetime import datetime as _dt, timedelta as _td
    marker = f"[rp:{sid}]"
    hotel  = (entry.get("unterkunft_name") or "").strip()
    ci     = (entry.get("checkin") or "").strip()
    co     = (entry.get("checkout") or "").strip()
    frist  = (entry.get("stornofrist") or "").strip()
    dates = [d for d in (ci, co, frist) if d]
    if not hotel and not dates:
        return {"ok": False, "error": "Nichts zu synchronisieren."}
    try:
        token = _graph_calendar_token()
        H = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        # 1) Zeitfenster um alle Termine + alte [rp:sid]-Events darin löschen
        ds = sorted(_dt.strptime(d, "%Y-%m-%d").date() for d in dates)
        w0 = (ds[0] - _td(days=5)).strftime("%Y-%m-%dT00:00:00")
        w1 = (ds[-1] + _td(days=5)).strftime("%Y-%m-%dT23:59:59")
        qs = urllib.parse.urlencode({"startDateTime": w0, "endDateTime": w1,
                                     "$select": "id,body", "$top": "100"})
        r = urllib.request.urlopen(urllib.request.Request(
            "https://graph.microsoft.com/v1.0/me/calendarView?" + qs,
            headers={"Authorization": f"Bearer {token}",
                     "Prefer": 'outlook.timezone="Europe/Berlin"'}), timeout=20)
        for ev in json.loads(r.read()).get("value", []):
            if marker in (ev.get("body", {}).get("content", "") or ""):
                try:
                    urllib.request.urlopen(urllib.request.Request(
                        "https://graph.microsoft.com/v1.0/me/events/" + urllib.parse.quote(ev["id"]),
                        headers=H, method="DELETE"), timeout=20)
                except Exception:
                    pass
        angelegt = []
        # 2) Aufenthalts-Termin (Ganztags checkin→checkout)
        if hotel and ci:
            d_ci = _dt.strptime(ci, "%Y-%m-%d").date()
            d_co = _dt.strptime(co, "%Y-%m-%d").date() if co else d_ci + _td(days=1)
            info = []
            if entry.get("ziel_dist_km") is not None:
                info.append(f"🚗 {entry['ziel_dist_km']} km · {entry.get('ziel_dauer_min','?')} Min bis {entry.get('ziel_name', station)}")
            if "rühstück inklusive" in (entry.get("notiz") or ""):
                info.append("🍳 Frühstück inklusive")
            if entry.get("buchungsnr"):
                info.append(f"Buchung Nr. {entry['buchungsnr']}")
            if entry.get("unterkunft_link"):
                info.append(f"🔗 {entry['unterkunft_link']}")
            body = "\n".join(info) + f"\n\n{marker} — Bolla 🐾 Reiseplaner"
            ev = {"subject": f"🏨 {station}: {hotel}",
                  "start": {"dateTime": d_ci.strftime("%Y-%m-%dT00:00:00"), "timeZone": "Europe/Berlin"},
                  "end":   {"dateTime": d_co.strftime("%Y-%m-%dT00:00:00"), "timeZone": "Europe/Berlin"},
                  "isAllDay": True, "isReminderOn": True, "reminderMinutesBeforeStart": 1440,
                  "body": {"contentType": "Text", "content": body}, "categories": ["Reiseplaner"]}
            urllib.request.urlopen(urllib.request.Request(
                "https://graph.microsoft.com/v1.0/me/calendar/events",
                data=json.dumps(ev).encode(), method="POST", headers=H), timeout=20)
            angelegt.append("Aufenthalt")
        # 3) Storno-Reminder (Ganztags an der Frist, Erinnerung 2 Tage vorher)
        if hotel and frist:
            d0 = _dt.strptime(frist, "%Y-%m-%d").date()
            body = (f"Kostenlos stornierbar bis {d0.strftime('%d.%m.%Y')}.\n"
                    + (f"🔗 {entry['unterkunft_link']}\n" if entry.get("unterkunft_link") else "")
                    + f"\nBehalten oder stornieren?\n{marker} — Bolla 🐾 Reiseplaner")
            ev = {"subject": f"⏰ Storno-Frist: {hotel} ({station})",
                  "start": {"dateTime": d0.strftime("%Y-%m-%dT00:00:00"), "timeZone": "Europe/Berlin"},
                  "end":   {"dateTime": (d0 + _td(days=1)).strftime("%Y-%m-%dT00:00:00"), "timeZone": "Europe/Berlin"},
                  "isAllDay": True, "isReminderOn": True, "reminderMinutesBeforeStart": 2880,
                  "body": {"contentType": "Text", "content": body}, "categories": ["Reiseplaner"]}
            urllib.request.urlopen(urllib.request.Request(
                "https://graph.microsoft.com/v1.0/me/calendar/events",
                data=json.dumps(ev).encode(), method="POST", headers=H), timeout=20)
            angelegt.append("Storno")
        return {"ok": True, "angelegt": angelegt}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _unsub_safe_url(url):
    """Nur http(s) und keine internen/privaten Ziele (Header kommt aus fremder Mail)."""
    import urllib.parse, socket, ipaddress
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        return False
    try:
        for fam, _, _, _, sa in socket.getaddrinfo(u.hostname, None):
            ip = ipaddress.ip_address(sa[0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
    except Exception:
        return False
    return True


def mail_unsubscribe(mails):
    """Newsletter abbestellen (Chris 06.11.2026: Knopf 'Abmelden' in der Mail-Leiste).
    Reihenfolge je Mail: 1) RFC-8058 One-Click-POST, 2) mailto: (Abmelde-Mail von ernstmandel@outlook.de),
    3) https-Link per GET (mit Hinweis, falls Bestätigungsseite nötig), 4) sonst Link aus dem Text nennen."""
    import re, html as _h, urllib.request, urllib.parse
    out = []
    removed = []
    ol_token = None
    for m in mails:
        who = _h.escape(m.get("from") or m.get("from_email") or "?")
        mid, account = m.get("id", ""), m.get("account", "")
        lu, lup, body_links = "", "", []
        try:
            if account == "Outlook" and mid:
                if ol_token is None:
                    ol_token = get_token()
                req = urllib.request.Request(
                    f"https://graph.microsoft.com/v1.0/me/messages/{mid}?$select=internetMessageHeaders,body",
                    headers={"Authorization": f"Bearer {ol_token}", "Prefer": 'outlook.body-content-type="html"'})
                d = json.loads(urllib.request.urlopen(req, timeout=15).read())
                for h in d.get("internetMessageHeaders") or []:
                    n = (h.get("name") or "").lower()
                    if n == "list-unsubscribe":
                        lu = h.get("value", "")
                    elif n == "list-unsubscribe-post":
                        lup = h.get("value", "")
                body_html = (d.get("body") or {}).get("content", "")
                for a in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', body_html, re.S | re.I):
                    txt = re.sub(r"<[^>]+>", "", a.group(2))
                    if re.search(r"abmeld|abbestell|austrag|unsubscribe|opt.?out|newsletter.*beend", txt + a.group(1), re.I):
                        body_links.append(_h.unescape(a.group(1)))
            elif account == "wtnet" and mid:
                import imaplib
                cfg = json.loads(Path(os.path.join(WORKSPACE, "config/wtnet_account.json")).read_text())
                with imaplib.IMAP4_SSL(cfg["imap_host"], cfg["imap_port"], timeout=15) as imap:
                    imap.login(cfg["email"], cfg["password"]); imap.select("INBOX", readonly=True)
                    _, dat = imap.uid("fetch", mid.encode(), "(BODY.PEEK[HEADER.FIELDS (LIST-UNSUBSCRIBE LIST-UNSUBSCRIBE-POST)])")
                    raw = (dat[0][1] if dat and dat[0] else b"").decode("utf-8", "replace")
                    raw = re.sub(r"\r?\n[ \t]+", " ", raw)
                    for line in raw.splitlines():
                        if line.lower().startswith("list-unsubscribe-post:"):
                            lup = line.split(":", 1)[1].strip()
                        elif line.lower().startswith("list-unsubscribe:"):
                            lu = line.split(":", 1)[1].strip()
            else:
                out.append(f"⚠ {who}: kein Konto/ID"); continue
        except Exception as e:
            out.append(f"⚠ {who}: Mail konnte nicht gelesen werden ({_h.escape(str(e))[:120]})"); continue

        https_url = next((u for u in re.findall(r"<(https?://[^>]+)>", lu)), "")
        mailto = next((u for u in re.findall(r"<(mailto:[^>]+)>", lu)), "")
        done = False
        if https_url and "one-click" in lup.lower() and _unsub_safe_url(https_url):
            try:
                r = urllib.request.urlopen(urllib.request.Request(
                    https_url, data=b"List-Unsubscribe=One-Click", method="POST",
                    headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "Mozilla/5.0"}), timeout=20)
                out.append(f"✓ {who}: abgemeldet (One-Click, HTTP {r.status})"); done = True
            except Exception as e:
                out.append(f"⚠ {who}: One-Click fehlgeschlagen ({_h.escape(str(e))[:100]})")
        if not done and mailto and account == "Outlook":
            try:
                mu = urllib.parse.urlparse(mailto)
                q = urllib.parse.parse_qs(mu.query)
                subj = (q.get("subject") or ["unsubscribe"])[0]
                bd = (q.get("body") or ["unsubscribe"])[0]
                to = urllib.parse.unquote(mu.path)
                payload = {"message": {"subject": subj, "body": {"contentType": "Text", "content": bd},
                                       "toRecipients": [{"emailAddress": {"address": to}}]}, "saveToSentItems": True}
                urllib.request.urlopen(urllib.request.Request(
                    "https://graph.microsoft.com/v1.0/me/sendMail", data=json.dumps(payload).encode(), method="POST",
                    headers={"Authorization": f"Bearer {ol_token}", "Content-Type": "application/json"}), timeout=15)
                out.append(f"✓ {who}: Abmelde-Mail an {_h.escape(to)} gesendet (von ernstmandel@outlook.de)"); done = True
            except Exception as e:
                out.append(f"⚠ {who}: Abmelde-Mail fehlgeschlagen ({_h.escape(str(e))[:100]})")
        if not done and https_url and _unsub_safe_url(https_url):
            try:
                r = urllib.request.urlopen(urllib.request.Request(https_url, headers={"User-Agent": "Mozilla/5.0"}), timeout=20)
                out.append(f"✓? {who}: Abmelde-Link aufgerufen (HTTP {r.status}) — ggf. fehlt noch eine Bestätigung auf der Seite: {_h.escape(https_url)}"); done = True
            except Exception as e:
                out.append(f"⚠ {who}: Link-Aufruf fehlgeschlagen ({_h.escape(str(e))[:100]})")
        if done and out and out[-1].startswith("✓ "):
            # Chris 06.11.2026: nach erfolgreicher Abmeldung darf die Mail weg (bei '✓?' bleibt sie: Link evtl. noch nötig)
            try:
                if account == "Outlook":
                    urllib.request.urlopen(urllib.request.Request(
                        f"https://graph.microsoft.com/v1.0/me/messages/{mid}", method="DELETE",
                        headers={"Authorization": f"Bearer {ol_token}"}), timeout=10)
                else:
                    import imaplib
                    cfg = json.loads(Path(os.path.join(WORKSPACE, "config/wtnet_account.json")).read_text())
                    with imaplib.IMAP4_SSL(cfg["imap_host"], cfg["imap_port"], timeout=15) as imap:
                        imap.login(cfg["email"], cfg["password"]); imap.select("INBOX")
                        imap.uid("store", mid.encode(), "+FLAGS", "\\Deleted"); imap.expunge()
                removed.append({"id": mid, "subject": m.get("subject", ""), "date": m.get("date", "")})
                out[-1] += " · Mail gelöscht"
            except Exception as e:
                out[-1] += f" · (Mail löschen fehlgeschlagen: {_h.escape(str(e))[:80]})"
        if not done:
            if body_links:
                out.append(f"ℹ {who}: kein automatischer Abmelde-Header. Link im Text (bitte selbst öffnen): {_h.escape(body_links[0])}")
            else:
                out.append(f"ℹ {who}: kein Abmelde-Link gefunden (kein Newsletter oder nur im Mailtext versteckt).")
    return {"type": "unsub", "text": "\n".join(out) or "Nichts zu tun.", "removed": removed}


def mail_command(data):
    """Führt einen Sprachbefehl auf eine oder mehrere Mails aus."""
    import subprocess, smtplib, re, urllib.request
    from email.mime.text import MIMEText
    from pathlib import Path
    instruction = (data.get("instruction") or "").strip()
    instr_low   = instruction.lower()

    # Normalisierung: mails-Array (neu) oder einzelne mail (Fallback)
    mails = data.get("mails") or []
    if not mails and data.get("mail"):
        mails = [data["mail"]]
    if not mails:
        return {"type":"error","text":"Keine Mail ausgewählt."}
    mail = mails[0]  # Erste Mail für Einzeloperationen

    def _mail_block(m, idx=None):
        prefix = f"Mail {idx}: " if idx is not None else ""
        return (f"{prefix}Von: {m.get('from','')} <{m.get('from_email','')}>\n"
                f"Betreff: {m.get('subject','')}\nDatum: {m.get('date','')}\n"
                f"Inhalt: {m.get('preview','')}")

    # ── Newsletter abmelden ────────────────────────────────────────────────────
    if any(w in instr_low for w in ["abmeld", "abbestell", "unsubscribe", "austrag"]):
        return mail_unsubscribe(mails)

    # ── Löschen ────────────────────────────────────────────────────────────────
    if any(w in instr_low for w in ["lösch", "loesch", "delete", "entfern", "wegmach"]):
        deleted, errors = [], []
        ol_token = None
        wtnet_cfg = None
        for m in mails:
            mid, account = m.get("id",""), m.get("account","")
            if account == "Outlook" and mid:
                try:
                    if ol_token is None:
                        ol_token = get_token()
                    req = urllib.request.Request(
                        f"https://graph.microsoft.com/v1.0/me/messages/{mid}",
                        method="DELETE", headers={"Authorization": f"Bearer {ol_token}"})
                    urllib.request.urlopen(req, timeout=10)
                    deleted.append(m.get('from','?'))
                except Exception as e:
                    errors.append(str(e))
            elif account == "wtnet" and mid:
                try:
                    import imaplib
                    if wtnet_cfg is None:
                        wtnet_cfg = json.loads(Path(os.path.join(WORKSPACE,"config/wtnet_account.json")).read_text())
                    with imaplib.IMAP4_SSL(wtnet_cfg["imap_host"], wtnet_cfg["imap_port"], timeout=10) as imap:
                        imap.login(wtnet_cfg["email"], wtnet_cfg["password"])
                        imap.select("INBOX")
                        imap.uid("store", mid.encode(), "+FLAGS", "\\Deleted")
                        imap.expunge()
                    deleted.append(m.get('from','?'))
                except Exception as e:
                    errors.append(str(e))
            else:
                errors.append(f"Kein Konto/ID für: {m.get('subject','?')}")
        parts = []
        if deleted:
            parts.append(f"✓ {len(deleted)} Mail(s) gelöscht: {', '.join(deleted)}")
        if errors:
            parts.append("⚠ Fehler: " + "; ".join(errors))
        return {"type":"deleted","text":"\n".join(parts) or "Nichts gelöscht."}

    # ── Antworten / Entwurf ────────────────────────────────────────────────────
    if any(w in instr_low for w in ["antwort","reply","schreib","verfass","sende","formulier"]):
        if len(mails) > 1:
            return {"type":"error","text":"Antworten geht nur für eine einzelne Mail — bitte nur eine auswählen."}
        prompt = f"""Du bist Bolla, Chris Mandels persönlicher KI-Assistent.
Verfasse eine E-Mail-Antwort gemäß der Anweisung.

Original-Mail:
Von: {mail.get('from','')} <{mail.get('from_email','')}>
Betreff: {mail.get('subject','')}
Inhalt: {mail.get('preview','')}

Anweisung: {instruction}

Schreibe NUR den E-Mail-Text (kein JSON, keine Erklärung).
Beginne direkt mit der Anrede. Unterschreibe als Chris Mandel."""
        try:
            r = subprocess.run([CLAUDE_BIN,"-p",prompt], capture_output=True, text=True, timeout=60)
            return {"type":"draft","text":r.stdout.strip(),
                    "draft_to": mail.get("from_email",""),
                    "draft_subject": "Re: " + mail.get("subject",""),
                    "draft_account": mail.get("account","Outlook")}
        except Exception as e:
            return {"type":"error","text":str(e)}

    # ── Senden (vorbereiteter Entwurf) ─────────────────────────────────────────
    if data.get("action") == "send":
        to      = data.get("draft_to","")
        subject = data.get("draft_subject","")
        text    = data.get("draft_text","")
        account = data.get("draft_account","Outlook")
        if account == "wtnet":
            try:
                cfg = json.loads(Path(os.path.join(WORKSPACE,"config/wtnet_account.json")).read_text())
                msg = MIMEText(text, "plain", "utf-8")
                msg["Subject"], msg["From"], msg["To"] = subject, cfg["email"], to
                with smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"]) as s:
                    s.starttls(); s.login(cfg["email"], cfg["password"]); s.send_message(msg)
                return {"type":"sent","text":f"✓ Gesendet an {to}"}
            except Exception as e:
                return {"type":"error","text":str(e)}
        else:
            try:
                token = get_token()
                body = {"message":{"subject":subject,
                    "body":{"contentType":"Text","content":text},
                    "toRecipients":[{"emailAddress":{"address":to}}]},
                    "saveToSentItems":True}
                req = urllib.request.Request(
                    "https://graph.microsoft.com/v1.0/me/sendMail",
                    data=json.dumps(body).encode(), method="POST",
                    headers={"Authorization":f"Bearer {token}","Content-Type":"application/json"})
                urllib.request.urlopen(req, timeout=15)
                return {"type":"sent","text":f"✓ Gesendet an {to}"}
            except Exception as e:
                return {"type":"error","text":str(e)}

    # ── Analyse / Prüfen (Standard) ────────────────────────────────────────────
    if len(mails) == 1:
        mail_context = _mail_block(mail)
    else:
        mail_context = "\n\n".join(_mail_block(m, i+1) for i, m in enumerate(mails))

    own = ", ".join(sorted(OWN_DOMAINS))
    prompt = f"""Du bist Bolla, Chris Mandels KI-Assistent. Analysiere die folgende(n) E-Mail(s) auf Deutsch.

{"E-Mail" if len(mails)==1 else f"{len(mails)} E-Mails"}:
{mail_context}

Aufgabe: {instruction or 'Prüfe auf Spam/Phishing und fasse kurz zusammen.'}

Antworte mit GENAU diesem JSON (kein Markdown, keine Code-Fences):
{{"antwort": "<deine kurze Analyse für Chris, ruhig mit Emojis>", "spam": <true/false>, "regel": <null ODER {{"typ":"...","wert":"...","label":"..."}}>}}

Für das Feld "regel" (nur ausfüllen wenn spam=true, sonst null):
- Wähle das TREFFSICHERSTE Kriterium, das diese und künftige gleiche Mails fängt, aber keine echte Post.
- "typ" ist eines von: "cyrillic" (Betreff überwiegend kyrillisch), "cjk" (Betreff ostasiatisch — Japanisch/Chinesisch/Koreanisch), "subject_keyword" (markantes Wort im Betreff), "sender_domain" (Absender-Domain).
- "wert": bei subject_keyword das Wort, bei sender_domain die Domain (z.B. "xy.ru"), bei cyrillic "".
- WICHTIG: NIEMALS sender_domain mit einer von Chris' eigenen Domains ({own}) — Spam fälscht den Absender. Dann lieber cyrillic oder subject_keyword.
- "label": kurze deutsche Beschreibung, z.B. "Betreff enthält 'Коробочка'"."""
    try:
        r = subprocess.run([CLAUDE_BIN,"-p",prompt], capture_output=True, text=True, timeout=60)
        raw = r.stdout.strip()
        text, suggestion, covered = raw, None, None
        try:
            parsed = _parse_mail_analysis(raw)
            if parsed:
                text = parsed.get("antwort") or raw
                if parsed.get("spam"):
                    suggestion = _sanitize_rule(parsed.get("regel") or {})
                    subj = mail.get("subject", "") or ""
                    # Fallback: Spam erkannt, aber KI gab keinen Regel-Vorschlag → selbst ableiten
                    if not suggestion:
                        if _cyrillic_ratio_s(subj) >= 0.2:
                            suggestion = _sanitize_rule({"typ": "cyrillic", "wert": ""})
                        elif _cjk_ratio_s(subj) >= 0.2:
                            suggestion = _sanitize_rule({"typ": "cjk", "wert": ""})
                        else:
                            words = [w.strip(".,!?:;–-\"'«»()[]") for w in subj.split()]
                            kw = max([w for w in words if len(w) >= 4], key=len, default="")
                            if kw:
                                suggestion = _sanitize_rule({"typ": "subject_keyword", "wert": kw})
                    # Greift schon eine bestehende Regel? → dann Info statt Knopf
                    covered = _existing_rule_covers(subj, mail.get("from_email", "") or "")
        except Exception:
            pass
        return {"type":"analysis","text":text,"rule_suggestion":suggestion,"already_covered":covered}
    except Exception as e:
        return {"type":"error","text":str(e)}


def get_emails():
    """Kombiniert Outlook + wtnet Mails."""
    outlook       = get_emails_outlook()
    wtnet         = get_emails_wtnet()
    recent_ol     = get_emails_recent_outlook()
    recent_wt     = get_emails_recent_wtnet()
    sent          = get_emails_sent_outlook()

    all_msgs = outlook + wtnet
    # Recent: Outlook + wtnet zusammen, nach Datum sortiert (neueste zuerst)
    recent_all = recent_ol + recent_wt
    return {
        "count": len(all_msgs),
        "messages": all_msgs,
        "recent": recent_all,
        "sent": sent,
        "accounts": [
            {"name": "Outlook", "count": len(outlook)},
            {"name": "wtnet",   "count": len(wtnet)}
        ]
    }


def get_quicknotes():
    """Zuletzt gespeicherte Schnellnotizen."""
    notes_file = os.path.join(WORKSPACE, "data/quicknotes.json")
    if os.path.exists(notes_file):
        with open(notes_file) as f:
            return json.load(f)
    return []

def get_sos_contacts():
    """SOS-Kontakte und Notfall-Infos."""
    cfg_file = os.path.join(WORKSPACE, "config/sos_contacts.json")
    if os.path.exists(cfg_file):
        with open(cfg_file) as f:
            return json.load(f)
    return {"contacts": [], "medical": {}}

def get_sos_contacts_reni():
    """SOS-Kontakte für Renis SOS-App (/sos)."""
    cfg_file = os.path.join(WORKSPACE, "config/sos_contacts_reni.json")
    if os.path.exists(cfg_file):
        with open(cfg_file) as f:
            return json.load(f)
    return {"contacts": [], "medical": {}}

# ── Bolla Chat-Verlauf ───────────────────────────────────────────────────────
CHAT_HISTORY_FILE = os.path.join(WORKSPACE, "data/chat_history.json")
CHAT_HISTORY_MAX = 30

def _chat_history_load():
    if os.path.exists(CHAT_HISTORY_FILE):
        try:
            with open(CHAT_HISTORY_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return []

def _chat_history_save(lst):
    with open(CHAT_HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(lst, f, ensure_ascii=False, indent=2)

def get_chat_history():
    return _chat_history_load()

def chat_history_add(entry):
    lst = _chat_history_load()
    lst = [e for e in lst if e.get("id") != entry.get("id")]
    lst.insert(0, entry)
    if len(lst) > CHAT_HISTORY_MAX:
        lst = lst[:CHAT_HISTORY_MAX]
    _chat_history_save(lst)
    return {"ok": True}

def chat_history_delete(entry_id):
    lst = _chat_history_load()
    lst = [e for e in lst if e.get("id") != entry_id]
    _chat_history_save(lst)
    return {"ok": True}

def chat_history_clear():
    _chat_history_save([])
    return {"ok": True}

# ── KI-Workshop Projekt-Seite (Legacy) ──────────────────────────────────────
WORKSHOP_MD = os.path.join(WORKSPACE, "projektwoche-ki-workshop/workshop-ideen.md")
WORKSHOP_AUFTRAEGE = os.path.join(WORKSPACE, "projektwoche-ki-workshop/auftraege.json")

# ── Projekte-Workspace ───────────────────────────────────────────────────────
PROJEKTE_FILE = os.path.join(WORKSPACE, "data/projekte.json")

def _projekte_load():
    if os.path.exists(PROJEKTE_FILE):
        try:
            with open(PROJEKTE_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    # Erste Migration: KI-Workshop-Daten übernehmen
    md = ""
    if os.path.exists(WORKSHOP_MD):
        with open(WORKSHOP_MD, encoding="utf-8") as f:
            md = f.read()
    auftraege = []
    if os.path.exists(WORKSHOP_AUFTRAEGE):
        try:
            with open(WORKSHOP_AUFTRAEGE, encoding="utf-8") as f:
                auftraege = json.load(f)
        except Exception:
            pass
    default = {
        "current": "ki-shorttrack-2026",
        "projects": [{
            "id": "ki-shorttrack-2026",
            "title": "KI-ShortTrack für Lehrerkollegen",
            "icon": "🎓",
            "created": "2026-05-20",
            "updated": datetime.now().strftime("%Y-%m-%d"),
            "content": md,
            "auftraege": auftraege
        }]
    }
    _projekte_save_raw(default)
    return default

def _projekte_save_raw(data):
    os.makedirs(os.path.dirname(PROJEKTE_FILE), exist_ok=True)
    with open(PROJEKTE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def projekte_list():
    data = _projekte_load()
    return {
        "current": data.get("current"),
        "projects": [{"id": p["id"], "title": p["title"], "icon": p.get("icon","📁"),
                       "created": p.get("created",""), "updated": p.get("updated","")}
                     for p in data.get("projects", [])]
    }

def projekte_load(pid):
    data = _projekte_load()
    for p in data.get("projects", []):
        if p["id"] == pid:
            return p
    return None

def projekte_save(pid, title, icon, content, auftraege=None, items=None, prompts=None):
    data = _projekte_load()
    projects = data.get("projects", [])
    now = datetime.now().strftime("%Y-%m-%d")
    for p in projects:
        if p["id"] == pid:
            p["title"] = title
            p["icon"] = icon
            p["content"] = content
            p["updated"] = now
            if auftraege is not None:
                p["auftraege"] = auftraege
            if items is not None:
                p["items"] = items
            if prompts is not None:
                p["prompts"] = prompts
            data["current"] = pid
            _projekte_save_raw(data)
            return {"ok": True}
    projects.append({"id": pid, "title": title, "icon": icon,
                     "created": now, "updated": now,
                     "content": content, "auftraege": auftraege or [],
                     "items": items or [], "prompts": prompts or []})
    data["current"] = pid
    _projekte_save_raw(data)
    return {"ok": True, "new": True}

def projekte_add_auftrag(pid, text):
    data = _projekte_load()
    for p in data.get("projects", []):
        if p["id"] == pid:
            if "auftraege" not in p:
                p["auftraege"] = []
            p["auftraege"].append({
                "id": int(datetime.now().timestamp()),
                "ts": datetime.now().isoformat(timespec="minutes"),
                "text": text.strip(),
                "status": "offen"
            })
            _projekte_save_raw(data)
            return {"ok": True}
    return {"error": "Projekt nicht gefunden"}

def projekte_auftrag_status(pid, auftrag_id, status):
    data = _projekte_load()
    for p in data.get("projects", []):
        if p["id"] == pid:
            for a in p.get("auftraege", []):
                if str(a["id"]) == str(auftrag_id):
                    a["status"] = status
                    if status == "erledigt":
                        a["ts_done"] = datetime.now().isoformat(timespec="minutes")
                    _projekte_save_raw(data)
                    return {"ok": True}
    return {"error": "Nicht gefunden"}

def projekte_delete(pid):
    data = _projekte_load()
    data["projects"] = [p for p in data.get("projects", []) if p["id"] != pid]
    if data.get("current") == pid:
        data["current"] = data["projects"][0]["id"] if data["projects"] else ""
    _projekte_save_raw(data)
    return {"ok": True}

# ===== Stichwortliste (Dashboard-Projekte) =====
# Schlanke Merkliste: Stichwort (name) + kurze Projektbeschreibung. Bolla pflegt sie,
# Chris kann im Dashboard auf erledigt setzen / löschen.
STICHWORTE_FILE = os.path.join(WORKSPACE, "data/stichworte.json")

def _stichworte_load():
    if os.path.exists(STICHWORTE_FILE):
        try:
            with open(STICHWORTE_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"items": []}

def _stichworte_save_raw(data):
    os.makedirs(os.path.dirname(STICHWORTE_FILE), exist_ok=True)
    with open(STICHWORTE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def stichworte_list():
    return _stichworte_load()

def stichworte_add(name, projekt):
    data = _stichworte_load()
    sid = "sw-" + str(int(datetime.now().timestamp() * 1000))
    data["items"].append({"id": sid, "name": (name or "").strip(),
                          "projekt": (projekt or "").strip(), "done": False})
    _stichworte_save_raw(data)
    return {"ok": True, "id": sid}

def stichworte_toggle(sid):
    data = _stichworte_load()
    for it in data["items"]:
        if it["id"] == sid:
            it["done"] = not it.get("done", False)
            break
    _stichworte_save_raw(data)
    return {"ok": True}

def stichworte_delete(sid):
    data = _stichworte_load()
    data["items"] = [it for it in data["items"] if it["id"] != sid]
    _stichworte_save_raw(data)
    return {"ok": True}

BOARD_FILE = os.path.join(WORKSPACE, "data/board.json")

def _board_load():
    if os.path.exists(BOARD_FILE):
        try:
            with open(BOARD_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"projects": []}

def _board_save(data):
    os.makedirs(os.path.dirname(BOARD_FILE), exist_ok=True)
    with open(BOARD_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def _board_ensure_ids(data):
    """Vergibt jeder Aktion ohne id eine eindeutige id (idempotent)."""
    changed = False
    n = int(datetime.now().timestamp() * 1000)
    for p in data.get("projects", []):
        for a in p.get("actions", []):
            if not a.get("id"):
                a["id"] = f"a{n}"; n += 1; changed = True
    if changed:
        _board_save(data)
    return data

def board_list():
    return _board_ensure_ids(_board_load())

def board_action_toggle(pid, aid):
    """Toggelt eine Aktion erledigt <-> offen."""
    data = _board_load()
    for p in data.get("projects", []):
        if p.get("id") != pid:
            continue
        for a in p.get("actions", []):
            if a.get("id") == aid:
                a["status"] = "open" if a.get("status") == "done" else "done"
                break
    _board_save(data)
    return {"ok": True}

def board_action_delete(pid, aid):
    """Löscht eine Aktion aus einem Projekt."""
    data = _board_load()
    for p in data.get("projects", []):
        if p.get("id") == pid:
            p["actions"] = [a for a in p.get("actions", []) if a.get("id") != aid]
            break
    _board_save(data)
    return {"ok": True}

def board_action_nudge(pid, aid):
    """Baut einen scharfen Anstups-Prompt für EINE einzelne Aktion, hängt ihn
    hinten an die Queue (Reihenfolge = Chris' Klick-Folge = seine Priorität)."""
    data = _board_load()
    proj = next((p for p in data.get("projects", []) if p.get("id") == pid), None)
    if not proj:
        return {"ok": False, "error": "Projekt nicht gefunden"}
    act = next((a for a in proj.get("actions", []) if a.get("id") == aid), None)
    if not act:
        return {"ok": False, "error": "Aktion nicht gefunden"}
    ptitle = proj.get("title", "")
    atext = act.get("text", "")
    note = act.get("note", "")
    prompt = (f"Bitte kümmere dich um genau diese eine Aktion aus dem Projekt \"{ptitle}\":\n\n"
              f"→ {atext}\n\n"
              + (f"Notiz/Einschätzung: {note}\n\n" if note else "")
              + f"Projekt-Stand: {proj.get('summary','')}\n\n"
              f"Details stehen im MP-Projekt-Board (data/board.json) und in aktuell.md.")
    q = {"nudges": []}
    if os.path.exists(BOARD_NUDGES_FILE):
        try:
            with open(BOARD_NUDGES_FILE, encoding="utf-8") as f:
                q = json.load(f)
        except Exception:
            pass
    # kurzer Aktionstitel für die Queue-Anzeige (Hook zeigt title + prompt)
    short = atext if len(atext) <= 70 else atext[:67] + "…"
    q.setdefault("nudges", []).append({
        "projId": pid, "actId": aid,
        "title": f"▸ {ptitle}: {short}",
        "ts": datetime.now().isoformat(timespec="seconds"), "prompt": prompt})
    os.makedirs(os.path.dirname(BOARD_NUDGES_FILE), exist_ok=True)
    with open(BOARD_NUDGES_FILE, "w", encoding="utf-8") as f:
        json.dump(q, f, ensure_ascii=False, indent=2)
    append_clipboard(prompt, source="nudge")  # Aktions-Anstups auch in die MP-Clipboard-Liste
    return {"ok": True, "prompt": prompt}

BOARD_NUDGES_FILE = os.path.join(WORKSPACE, "data/board_nudges.json")

def board_nudge(pid):
    """Baut einen Anstups-Prompt für ein Projekt, legt ihn in die Queue,
    gibt ihn zurück (Frontend kopiert ihn in die Zwischenablage)."""
    data = _board_load()
    proj = next((p for p in data.get("projects", []) if p.get("id") == pid), None)
    if not proj:
        return {"ok": False, "error": "Projekt nicht gefunden"}
    offen = [a.get("text", "") for a in proj.get("actions", []) if a.get("status") in ("open", "doing")]
    lines = "\n".join("- " + t for t in offen) or "- (keine offenen Punkte notiert)"
    prompt = (f"Bitte kümmere dich um das Projekt \"{proj.get('title','')}\".\n\n"
              f"Stand: {proj.get('summary','')}\n\n"
              f"Offene Punkte:\n{lines}\n\n"
              f"Details stehen im MP-Projekt-Board (data/board.json) und in aktuell.md.")
    q = {"nudges": []}
    if os.path.exists(BOARD_NUDGES_FILE):
        try:
            with open(BOARD_NUDGES_FILE, encoding="utf-8") as f:
                q = json.load(f)
        except Exception:
            pass
    q.setdefault("nudges", []).append({
        "projId": pid, "title": proj.get("title", ""),
        "ts": datetime.now().isoformat(timespec="seconds"), "prompt": prompt})
    os.makedirs(os.path.dirname(BOARD_NUDGES_FILE), exist_ok=True)
    with open(BOARD_NUDGES_FILE, "w", encoding="utf-8") as f:
        json.dump(q, f, ensure_ascii=False, indent=2)
    append_clipboard(prompt, source="nudge")  # Anstups auch in die MP-Clipboard-Liste
    return {"ok": True, "prompt": prompt}


# ---- Tonie-Projekt (Weihnachten 2026) ----
TONIES_FILE = os.path.join(WORKSPACE, "data/tonies.json")
TONIES_STAGES = ["offen", "text", "audio", "hochgeladen"]

def _tonies_default():
    """Neutrale Vorlage (seit 01.11.2026): EIN Kind 'neu' (Name/Attribute/Alter oben eintragen), drei Boxen Song/Geschichte/Kinderlied.
    Das Weihnachtsprojekt 2026 (Marie/Anton/Mia) ist archiviert: data/archiv/tonies_weihnachten2026_marie_anton_mia.json"""
    def kachel(): return {"stage": "offen", "wunsch": "", "titel": ""}
    return {"kinder": {"neu": {"name": "", "attribute": "", "alter": "", "box": False,
                               "song": kachel(), "lied": kachel(), "geschichte": kachel()}},
            "allgemein": {"wunsch": ""}, "fahrplan": []}

_TONIES_BUSY_GERESETET = False

def _tonies_busy_reset():
    """Nach Serverneustart laufen keine Jobs mehr: haengende busy-Flags loeschen (sonst ewig 'wird erzeugt')."""
    global _TONIES_BUSY_GERESETET
    _TONIES_BUSY_GERESETET = True
    try:
        with open(TONIES_FILE, encoding="utf-8") as f: d = json.load(f)
        ge = False
        for kd in d.get("kinder", {}).values():
            for t in kd.values():
                if isinstance(t, dict) and t.get("busy"):
                    t["busy"] = False; t["fehler"] = "Auftrag wurde durch Serverneustart abgebrochen - bitte noch mal starten."; ge = True
        if ge: _tonies_write(d)
    except Exception:
        pass

def tonies_get():
    if not _TONIES_BUSY_GERESETET: _tonies_busy_reset()
    if os.path.exists(TONIES_FILE):
        try:
            with open(TONIES_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return _tonies_default()

def tonies_save(body):
  with _TONIES_LOCK:
    data = tonies_get()
    kind, teil = body.get("kind"), body.get("teil")
    if kind in data["kinder"]:
        k = data["kinder"][kind]
        if "attribute" in body: k["attribute"] = str(body["attribute"])[:500]
        if "name" in body: k["name"] = str(body["name"]).strip()[:60]
        if "alter" in body: k["alter"] = str(body["alter"]).strip()[:20]
        if teil in ("song", "lied", "geschichte"):
            for fld in ("wunsch", "titel"):
                if fld in body: k[teil][fld] = str(body[fld])[:3000]
            if body.get("stage") in TONIES_STAGES: k[teil]["stage"] = body["stage"]
    if "allgemein_wunsch" in body:
        data["allgemein"]["wunsch"] = str(body["allgemein_wunsch"])[:3000]
    if body.get("fahrplan_toggle"):
        for fp in data["fahrplan"]:
            if fp["id"] == body["fahrplan_toggle"]: fp["done"] = not fp["done"]
    os.makedirs(os.path.dirname(TONIES_FILE), exist_ok=True)
    with open(TONIES_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return {"ok": True, "data": data}

def tonies_nudge(body):
    data = tonies_get()
    kind, teil = body.get("kind"), body.get("teil")
    q = {"nudges": []}
    if os.path.exists(BOARD_NUDGES_FILE):
        try:
            with open(BOARD_NUDGES_FILE, encoding="utf-8") as f: q = json.load(f)
        except Exception: pass
    if kind in data["kinder"] and teil in ("song", "lied", "geschichte"):
        k = data["kinder"][kind]; t = k[teil]
        label = {"song": "Bolla-Song", "lied": "Kinderlied", "geschichte": "Geschichte (Opa/Oma im Wechsel, Word mit Farbmarkierung)"}[teil]
        prompt = (f"Tonie-Projekt: bitte kümmere dich um {label} für {k['name']}.\n"
                  f"Attribute des Kindes: {k['attribute'] or '(noch keine)'}\nStand: {t['stage']}\n"
                  f"Titel/Notiz: {t.get('titel') or '-'}\nVerbesserungswünsche: {t['wunsch'] or '-'}\n"
                  f"Details: Memory project_tonie_zwillinge.md, Daten data/tonies.json.")
        title = f"Tonie {k['name']} – {label.split(' (')[0]}"
    else:
        prompt = ("Tonie-Projekt Weihnachten 2026: bitte Gesamtstand prüfen und nächsten Schritt aus dem Fahrplan angehen.\n"
                  f"Allgemeine Wünsche: {data['allgemein']['wunsch'] or '-'}\nDaten: data/tonies.json, Memory project_tonie_zwillinge.md.")
        title = "Tonie-Projekt gesamt"
    q.setdefault("nudges", []).append({"projId": "tonies", "title": title,
        "ts": datetime.now().isoformat(timespec="seconds"), "prompt": prompt})
    with open(BOARD_NUDGES_FILE, "w", encoding="utf-8") as f:
        json.dump(q, f, ensure_ascii=False, indent=2)
    append_clipboard(prompt, source="nudge")
    return {"ok": True, "prompt": prompt}


# ---- Tonies v2: Ergebnisse erzeugen (Song/Lied/Geschichte-Word) ----
import threading as _th
_TONIES_LOCK = _th.Lock()
TONIES_WORD_DIR = "/mnt/d/OneDrive/Dokumente/Bolla/Tonies"
_TONIES_ALTER = {
    "marie": ("Marie ist ein Zwilling und wird zu Weihnachten knapp 2 Jahre alt (Kleinkind): sehr einfache Woerter, kurze Saetze, viel Wiederholung, Mitmachlaute.", "ca. 350-450 Woerter, ca. 4 Minuten laut vorgelesen"),
    "anton": ("Anton ist ein Zwilling und wird zu Weihnachten knapp 2 Jahre alt (Kleinkind): sehr einfache Woerter, kurze Saetze, viel Wiederholung, Mitmachlaute.", "ca. 350-450 Woerter, ca. 4 Minuten laut vorgelesen"),
    "mia": ("Mia wird zu Weihnachten 5 Jahre alt (Vorschulkind): kleine Handlung mit Spannungsbogen, etwas reicherer Wortschatz, Raetsel/Fragen zum Mitraten, Humor, gern etwas Vorlesefantasie.", "ca. 800-1000 Woerter, ca. 7-8 Minuten laut vorgelesen"),
}
def _tonies_alter(kind):
    """(Stilhinweis, Laenge) - feste Eintraege fuer das Projekt 2026, sonst aus dem Feld 'Alter' des Kindes."""
    if kind in _TONIES_ALTER: return _TONIES_ALTER[kind]
    try: a = int(re.search(r"\d+", str(tonies_get()["kinder"][kind].get("alter", ""))).group())
    except Exception: a = None
    if a is not None and a <= 3:
        return ("Das Kind ist ein Kleinkind: sehr einfache Woerter, kurze Saetze, viel Wiederholung, Mitmachlaute.", "ca. 350-450 Woerter, ca. 4 Minuten laut vorgelesen")
    if a is not None and a >= 8:
        return ("Das Kind ist ein Grundschulkind: lebendige Handlung mit Spannung, Humor, Wortwitz, ruhig auch etwas laengere Saetze.", "ca. 1100-1400 Woerter, ca. 10 Minuten laut vorgelesen")
    return ("Das Kind ist ein Vorschulkind: kleine Handlung mit Spannungsbogen, etwas reicherer Wortschatz, Raetsel/Fragen zum Mitraten, Humor, gern etwas Vorlesefantasie.", "ca. 800-1000 Woerter, ca. 7-8 Minuten laut vorgelesen")

def _tonies_regeln(kind):
    return ("Hintergrund: Geschenk fuer ein Kind (Absender: Opa Chris und Oma Reni). "
            + _tonies_alter(kind)[0] + " Das Alter selbst NICHT im Text nennen, keine Jahreszahlen, zeitlos formulieren. Warm, leichter Humor.")

def _tonies_claude(prompt, timeout=420):
    r = subprocess.run(["claude", "-p", prompt, "--model", "sonnet"], capture_output=True, text=True, timeout=timeout)
    out = (r.stdout or "").strip()
    if not out:
        raise RuntimeError((r.stderr or "keine Antwort")[:200])
    return out

def _tonies_json(txt):
    a = txt.find("{")
    try:
        return json.JSONDecoder().raw_decode(txt[a:])[0]  # ignoriert Text hinter dem ersten JSON-Objekt
    except ValueError:
        return json.loads(txt[a:txt.rfind("}") + 1])

def _tonies_docx_path(kind, name):
    return os.path.join(TONIES_WORD_DIR, f"Geschichte_{name}.docx")

def _tonies_write_docx(path, name, titel, zeilen):
    from docx import Document
    from docx.shared import Pt, RGBColor
    d = Document()
    st = d.styles["Normal"]; st.font.name = "Aptos"; st.font.size = Pt(14)
    st.paragraph_format.line_spacing = 1.15; st.paragraph_format.space_after = Pt(0); st.paragraph_format.space_before = Pt(0)
    h = d.add_paragraph(); r = h.add_run(f"{titel} – eine Geschichte für {name}"); r.bold = True; r.font.size = Pt(18)
    l = d.add_paragraph(); r = l.add_run("Opa (Chris) "); r.bold = True; r.font.color.rgb = RGBColor(0x1F, 0x4E, 0x9E)
    r = l.add_run("blau   "); r.font.color.rgb = RGBColor(0x1F, 0x4E, 0x9E)
    r = l.add_run("Oma (Reni) "); r.bold = True; r.font.color.rgb = RGBColor(0xB0, 0x2A, 0x6B)
    r = l.add_run("magenta"); r.font.color.rgb = RGBColor(0xB0, 0x2A, 0x6B)
    d.add_paragraph()
    for wer, text in zeilen:
        col = RGBColor(0x1F, 0x4E, 0x9E) if wer == "Opa" else RGBColor(0xB0, 0x2A, 0x6B)
        p = d.add_paragraph(); a = p.add_run(f"{wer}: "); a.bold = True; a.font.color.rgb = col
        b = p.add_run(text); b.font.color.rgb = col
        d.add_paragraph()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    d.save(path)

def _tonies_read_docx(path):
    from docx import Document
    zeilen = []
    for p in Document(path).paragraphs:
        t = p.text.strip()
        for wer in ("Opa", "Oma"):
            if t.startswith(wer + ":"):
                zeilen.append((wer, t[len(wer) + 1:].strip()))
    return zeilen

def _tonies_job(kind, teil, wunsch):
    fehler = ""; erg = None
    try:
        with _TONIES_LOCK:
            data = tonies_get(); k = data["kinder"][kind]; alt = k[teil].get("ergebnis") or {}
        attr = k["attribute"] or "(keine bekannt – bleib allgemein, nur der Vorname)"
        besser = (f"\nVerbesserungswunsch von Chris (unbedingt umsetzen): {wunsch}" if wunsch else "")
        if teil == "song":
            vorher = (f"\nBisherige Fassung (nur verbessern, nicht komplett neu):\nTitel: {alt.get('titel','')}\nStyle: {alt.get('style','')}\nExclude: {alt.get('exclude','')}\nLyrics:\n{alt.get('lyrics','')}" if alt and wunsch else "")
            pr = (f"{_tonies_regeln(kind)}\nSchreibe einen kurzen Bolla-Song (Suno v6) fuer {k['name']}. Attribute: {attr}.{vorher}{besser}\n"
                  "Lyrics deutsch, ca. 2 Strophen + eingaengiger Refrain mit Namen, natuerlich reimend, keine Floskeln, Laenge: Zwillinge max. ca. 2 Minuten; MIA ca. 3 Minuten (3 Strophen mit je eigener kleiner Pointe, Refrain nach jeder Strophe, kurze Bridge, Outro). "
                  "SUNO-v6-REGELN: (1) Jede Sektion beginnt mit einem Klammer-Tag MIT kurzer englischer Vortragsanweisung, z.B. "
                  "[Verse 1 | soft warm vocal, gentle ukulele, slow and cozy] oder [Chorus | bright, joyful singalong, claps]. Keine nackten [Verse]-Tags. "
                  "(2) Tiergeraeusche/Motorgeraeusche NUR als gesungene Lautmalerei in den Lyrics (Wau, wau! / Brumm, brumm!). KEINE eigenen Geraeusch-Tags wie [dog barks] - Suno ignoriert sie (getestet). "
                  "(3) Style: englischer Beschreibungstext, max. ca. 500 Zeichen, Reihenfolge Genre/Tempo, Gesang, Instrumente, Stimmung. "
                  "Keine Kuenstler-/Bandnamen, keine Qualitaetswoerter (crisp, professional, radio-ready), KEINE Verneinungen im Style (kein 'no drums'). "
                  "(5) MITSING-REFRAIN (sehr wichtig, die Kinder sollen ihn nach 1-2 Mal mitsingen): Refrain nur 4 kurze Zeilen, gleich lang, klar gereimt, "
                  "bei jedem Auftritt WORTGLEICH wiederholt (nie variieren). Enthaelt den Vornamen und 1-2 Mitmach-Silben/Lautmalerei, die ans Kind passen (Tierlaute, Brumm, Tut, Hurra o.ae.), "
                  "als Aussage- oder Ausrufesatz - KEINE Frage, keine Handlung, keine Fremdwoerter. Vorbild: ein Weihnachts-Backlied, dessen Refrain die Kinder bis heute mitsingen "
                  "(feste Szene, einfacher Reim, froehlicher Ausruf am Ende). Strophen aus kurzen, gleichmaessigen Zeilen (ca. 6-9 Silben), damit man mitsummen kann, kein Erzaehl-Fliesstext. "
                  "Fuer Mia (5): Strophen duerfen witziger, bildhafter und etwas lebendiger sein (nicht zu seicht, Melodie mit Schwung, mid-tempo bouncy), der Refrain bleibt trotzdem kurz und eingaengig. "
                  "Fuer die Zwillinge: Refrain besonders einfach, fast nur Lautmalerei + Name. "
                  "(6) HUMOR + OPA/OMA: Opa Chris ist der Spassmacher der Familie, Oma Reni und Opa machen alles zusammen - BEIDE kommen im Lied vor (Opa und Oma gemeinsam, nie nur einer), "
                  "liebevoll-komisch (Opa stolpert/verwechselt/macht Quatschgeraeusche, Oma lacht, tanzt, spielt mit). "
                  "WICHTIG Fakten: Opa Chris traegt KEINE Brille (kuenstliche Linsen) - nie Brillen-Witze; Witze muessen allgemein passen (z.B. Handy/Schluessel suchen, Dinge verwechseln, ungeschickt sein). Opa traegt nur Muetzen, KEINE Huete. Erfinde KEINE weiteren Details ueber Opa/Oma (Kleidung, Gewohnheiten, Eigenschaften, Besitz) - nur was hier steht, sonst neutral lassen. "
                  "FUER MIA (5) GILT ABWEICHEND VON (5): Der Refrain ist NICHT nur Lautmalerei - 4 bis 6 Zeilen mit kleinem Bild/Pointe und Reim, dazu genau EINE kurze Mitmach-Zeile (z.B. Ausruf oder Klatsch-Zeile), die jedes Mal wortgleich kommt; "
                  "kein reines hurra-tralala-Gebabbel. "
                  "Fuer Mia (5): deutlich mehr Humor - Wortwitz, absurde Reime, "
                  "komische Ueberraschungen in den Strophen, Opa als Tollpatsch, Oma mit trockenem Konter; der Refrain bleibt kurz. Fuer die Zwillinge (ca. 2): kein Wortwitz, "
                  "sondern Quatsch-Geraeusche, Slapstick und Ueberraschung (Opa macht Brumm/Wau/Troet, Oma macht mit), Sprache sehr einfach. "
                  "Erfinde KEINE Unsinnswoerter, die es nicht gibt - nur echte deutsche Woerter bzw. eindeutige Lautmalerei. "
                  "(7) REIME VON ANFANG AN SAUBER: Vorgehen intern in 3 Schritten, bevor du antwortest: (a) Lege fuer jede Strophe und den Refrain zuerst die Reimpaare fest (Paarreim AABB), und zwar als echte, klangreine deutsche Woerter "
                  "(z.B. Haus/raus, lacht/gemacht, leis/weiss) - nicht erzwungen; (b) schreibe dann die Zeilen so, dass das Reimwort am ZEILENENDE steht und die Pointe traegt; "
                  "(c) pruefe JEDE Zeile: reimt sie wirklich auf ihre Partnerzeile (gleicher Vokal+Endlaut, nicht nur aehnlich), hat sie etwa gleich viele Silben wie die Partnerzeile (max. +-2), ist der Satz normales Deutsch? "
                  "Wenn nicht: Zeile umbauen, NICHT mit Fuellwoertern (ganz, fein, so, ja) oder verdrehter Wortstellung retten. Kein Reimwort darf nur fuers Reimen eingefuegt sein und keinen Sinn ergeben. "
                  "Jede Strophe hat eine gerade Zeilenzahl und kein Reimpaar bleibt ohne Partner (kein 'Schatz' ohne Gegenstueck). Gesprochene Zitate (Oma sagt ...) reimen ebenfalls oder werden zur Reimzeile. "
                  "Lautmalerei-Zeilen (Wau, wau!) duerfen ohne Reim stehen. Gib nur die geprueften, fertigen Zeilen aus. "
                  "(4) Alles Unerwuenschte in das Feld exclude: kurze englische Begriffe, kommagetrennt, max. 6 (z.B. harsh vocals, heavy drums, distorted guitar, autotune, rap, electronic bass). "
                  'Antworte NUR als JSON: {"titel":"...","style":"...","exclude":"...","lyrics":"..."}')
            erg = _tonies_json(_tonies_claude(pr))
            erg = {"titel": erg.get("titel", ""), "style": erg.get("style", ""), "exclude": erg.get("exclude", ""), "lyrics": erg.get("lyrics", "")}
        elif teil == "lied":
            andere = [o['lied'].get('titel','') for ok, o in data["kinder"].items() if ok != kind]
            andere = [x for x in andere if x]
            schon = [v.get("titel", "") for v in (alt.get("vorschlaege") or [])]
            pr = (f"{_tonies_regeln(kind)}\nNenne 6 bekannte deutsche Kinderlieder, die Opa und Oma gut selbst einsingen koennen, fuer {k['name']}. "
                  f"Attribute: {attr}. Begriffe/Wuensche von Chris: {wunsch or '-'}. Nicht nehmen (andere Kinder haben sie schon): {'; '.join(andere) or '-'}. "
                  f"Schon vorgeschlagen, NICHT wiederholen: {'; '.join(schon) or '-'}.\n"
                  "WICHTIG: Nur Lieder, die wirklich existieren und allgemein bekannt sind (Volkslieder, Klassiker). NICHTS erfinden, im Zweifel weglassen. "
                  "Titel exakt so, wie man sie sucht. "
                  'Antworte NUR als JSON: {"vorschlaege":[{"titel":"...","hinweis":"kurz, worum es geht / warum es passt"}]}')
            j = _tonies_json(_tonies_claude(pr, 180))
            neu = [{"titel": str(v.get("titel", ""))[:100], "hinweis": str(v.get("hinweis", ""))[:200]} for v in j.get("vorschlaege", []) if v.get("titel") and not any(w in str(v.get("hinweis", "")).lower() for w in ("nicht sicher", "weglassen", "unsicher", "erfunden"))]
            vorh = [v for v in (alt.get("vorschlaege") or [])]
            have = {v["titel"].lower() for v in vorh}
            alle = [dict(v, neu=False) for v in vorh] + [dict(v, neu=True) for v in neu if v["titel"].lower() not in have]
            for v in alle[:len(alle) - sum(1 for v in alle if v.get("neu"))]: v["neu"] = False
            begr = ", ".join(x for x in [alt.get("begriffe", ""), wunsch] if x)[:300]
            erg = {"vorschlaege": alle[-30:], "begriffe": begr}
        elif teil == "geschichte":
            pfad = _tonies_docx_path(kind, k["name"])
            vorher = ""
            if wunsch and os.path.exists(pfad):
                try:
                    vorher = "\nBisherige Fassung (inkl. evtl. Handkorrekturen von Chris in Word) – nur verbessern:\n" + "\n".join(f"{w}: {t}" for w, t in _tonies_read_docx(pfad))
                except Exception: pass
            pr = (f"{_tonies_regeln(kind)}\nSchreibe eine Vorlesegeschichte fuer {k['name']} ({_tonies_alter(kind)[1]}), Attribute: {attr}. "
                  f"Opa und Oma lesen im Wechsel (jeweils 1-4 Saetze pro Wechsel), mit Tierlauten/Motorgeraeuschen zum Mitmachen, sanftes Ende zum Einschlafen.{vorher}{besser}\n"
                  'Antworte NUR als JSON: {"titel":"...","zeilen":[["Opa","Text"],["Oma","Text"]]}')
            j = _tonies_json(_tonies_claude(pr))
            zeilen = [(("Oma" if str(w).lower().startswith("oma") else "Opa"), str(t)) for w, t in j["zeilen"]]
            if os.path.exists(pfad):
                try: shutil.copy2(pfad, pfad[:-5] + "_vorher.docx")
                except Exception: pass
            _tonies_write_docx(pfad, k["name"], j.get("titel", "Geschichte"), zeilen)
            erg = {"titel": j.get("titel", ""), "datei": pfad, "woerter": sum(len(t.split()) for _, t in zeilen)}
    except Exception as e:
        fehler = f"{type(e).__name__}: {str(e)[:200]}"
    with _TONIES_LOCK:
        data = tonies_get(); t = data["kinder"][kind][teil]
        t["busy"] = False; t["fehler"] = fehler
        if erg:
            t["ergebnis"] = erg
            if wunsch: t["wunsch"] = ""
            if t.get("stage") == "offen": t["stage"] = "text"
        _tonies_write(data)

def _tonies_write(data):
    os.makedirs(os.path.dirname(TONIES_FILE), exist_ok=True)
    with open(TONIES_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def tonies_generate(body):
    kind, teil = body.get("kind"), body.get("teil")
    wunsch = str(body.get("wunsch", "")).strip()[:2000]
    with _TONIES_LOCK:
        data = tonies_get()
        if kind not in data["kinder"] or teil not in ("song", "lied", "geschichte"):
            return {"ok": False, "error": "unbekannt"}
        if not str(data["kinder"][kind].get("name", "")).strip():
            return {"ok": False, "error": "Bitte oben zuerst einen Namen eintragen"}
        t = data["kinder"][kind][teil]
        if t.get("busy"):
            return {"ok": False, "error": "läuft schon"}
        t["busy"] = True; t["fehler"] = ""
        _tonies_write(data)
    _th.Thread(target=_tonies_job, args=(kind, teil, wunsch), daemon=True).start()
    return {"ok": True}

def tonies_verwerfen(body):
    kind, teil = body.get("kind"), body.get("teil")
    with _TONIES_LOCK:
        data = tonies_get()
        if kind not in data["kinder"] or teil not in ("song", "lied", "geschichte"):
            return {"ok": False}
        k = data["kinder"][kind]; t = k[teil]
        if teil == "geschichte":
            try: os.remove(_tonies_docx_path(kind, k["name"]))
            except OSError: pass
        t["ergebnis"] = {}; t["fehler"] = ""; t["stage"] = "offen"
        if teil == "lied": t["titel"] = ""
        _tonies_write(data)
    return {"ok": True}

def tonies_uebernehmen(body):
    kind, teil = body.get("kind"), body.get("teil")
    with _TONIES_LOCK:
        data = tonies_get()
        t = data["kinder"][kind][teil]
        if teil == "lied" and t.get("ergebnis"):
            t["titel"] = t["ergebnis"].get("titel", "")
        t["stage"] = "text" if t.get("stage") == "offen" else t["stage"]
        _tonies_write(data)
    return {"ok": True}

def tonies_open(body):
    kind = body.get("kind")
    data = tonies_get()
    if kind not in data["kinder"]: return {"ok": False}
    pfad = _tonies_docx_path(kind, data["kinder"][kind]["name"])
    if not os.path.exists(pfad): return {"ok": False, "error": "Datei fehlt"}
    win = subprocess.run(["wslpath", "-w", pfad], capture_output=True, text=True).stdout.strip()
    subprocess.Popen(["/mnt/c/Windows/explorer.exe", win])
    return {"ok": True}

def _tonies_lied_quelle(titel):
    """Echte Textquelle (de.wikibooks Liederbuch) holen. Rueckgabe (text, url) oder (None, None)."""
    import urllib.request, urllib.parse, urllib.error, time
    def get(u):
        for versuch in range(5):  # Wikimedia antwortet bei mehreren Abrufen schnell mit 429 -> warten und neu versuchen
            try:
                return urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Bolla/1.0"}), timeout=20).read().decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                if e.code != 429 or versuch == 4: raise
                time.sleep(10 * (versuch + 1))
    try:
        titel = re.sub(r"[^\w\s]", " ", titel); titel = re.sub(r"\s+", " ", titel).strip()  # Satzzeichen raus (Komma haelt die Suche/den Titelabgleich auf)
        q = urllib.parse.quote(titel)
        hits = json.loads(get(f"https://de.wikibooks.org/w/api.php?action=query&list=search&srsearch=intitle:{q}+Liederbuch&srlimit=5&format=json"))["query"]["search"]
        for h in hits:
            t = h["title"]
            if not t.lower().startswith("liederbuch/") or titel.lower().split()[0] not in t.lower(): continue
            raw = get("https://de.wikibooks.org/w/index.php?action=raw&title=" + urllib.parse.quote(t.replace(" ", "_")))
            m = re.search(r"<poem>(.*?)</poem>", raw, re.S)
            body = m.group(1) if m else None
            if body is None:  # Seiten ohne <poem>: Strophen stehen nach der letzten "== Ueberschrift ==" bis {{Fussnoten}}
                m2 = re.search(r"(?ms)^==[^=\n]+==\s*\n(;.*?)(?=\{\{Fußnoten|<noinclude>|\Z)", raw)
                if m2: body = re.split(r"(?m)^(?:#|;Begleit|<!--|<br)", m2.group(1))[0]  # Aufzaehlung weiterer Strophen/Begleitvorschlag gehoert nicht zum Text
            if not body: continue
            txt = re.sub(r"\{\{crd\|[^}]*\}\}", "", body)
            txt = re.sub(r"(?m)^;.*\n?", "", txt)  # Strophen-Ueberschriften
            txt = re.sub(r"(?<=\w)-[ \t]*\n?[ \t]*\n?[ \t]*(?=[a-zäöüß])", "", txt)  # Silbentrennung (Maien-zeit, Mo- tor-)
            return txt.strip(), "https://de.wikibooks.org/wiki/" + urllib.parse.quote(t.replace(" ", "_"))
    except Exception:
        pass
    return None, None

def tonies_liedtext(body):
    """Liedtext des gewaehlten Kinderlieds als Word (zum Mitsingen). Nur gemeinfreie/traditionelle Lieder."""
    kind = body.get("kind")
    data = tonies_get()
    if kind not in data["kinder"]: return {"ok": False, "error": "Kind unbekannt"}
    k = data["kinder"][kind]; titel = str(body.get("titel") or k["lied"].get("titel") or "").strip()[:120]
    if not titel: return {"ok": False, "error": "Erst ein Lied waehlen"}
    quelle_txt, quelle_url = _tonies_lied_quelle(titel)
    if not quelle_txt:  # Chris-Regel 28.10.26: Word nur mit echter Quelle, nie aus dem Modell-Gedaechtnis
        return {"ok": False, "error": "Keine echte Textquelle (Wikibooks-Liederbuch) gefunden - Word NICHT erstellt. Bitte Quelle pruefen/nennen lassen."}
    pr = (f"Unten steht die QUELLE (echter Liedtext, Wikibooks-Liederbuch, Akkordmarken sind entfernt) des Kinderlieds \"{titel}\". "
          "Teile sie in Strophen (jede Strophe ein Eintrag, Zeilen mit \\n, Zeilenwiederholungen so wie in der Quelle belassen). "
          "Uebernimm den Wortlaut EXAKT aus der Quelle: nichts ergaenzen, nichts glaetten, keine Anfuehrungszeichen hinzufuegen. "
          "Gedehnte Singsilben (z. B. 'tooooor') und Silbentrennstriche in normaler Schreibweise schreiben (Motorrad), sonst nichts aendern. "
          "Antworte ausschliesslich als JSON: {\"ok\": true, \"strophen\": [\"Zeile1\\nZeile2\", ...]}\n\nQUELLE:\n" + quelle_txt)
    try:
        j = _tonies_json(_tonies_claude(pr, 180))
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}
    if not j.get("ok") or not j.get("strophen"):
        return {"ok": False, "error": "Text nicht uebernehmbar: " + str(j.get("grund", ""))[:150]}
    _norm = lambda t: re.sub(r"(.)\1+", r"\1", re.sub(r"\W+", "", t.lower()))  # Dehnungen (tooor) und Doppelbuchstaben gleich behandeln; Abgleich: Ergebnis muss woertlich der Quelle entsprechen
    if _norm("".join(j["strophen"])) != _norm(quelle_txt):
        return {"ok": False, "error": "Abgleich mit Quelle fehlgeschlagen (Text weicht ab) - Word NICHT erstellt."}
    from docx import Document
    from docx.shared import Pt
    d = Document()
    st = d.styles["Normal"]; st.font.name = "Aptos"; st.font.size = Pt(18)
    st.paragraph_format.line_spacing = 1.3
    r = d.add_paragraph().add_run(titel); r.bold = True; r.font.size = Pt(24)
    for s in j["strophen"]:
        d.add_paragraph(s)
    safe = re.sub(r'[\\/:*?"<>|]', "", titel).strip()
    pfad = os.path.join(TONIES_WORD_DIR, f"Lied_{k['name']}_{safe}.docx")
    os.makedirs(TONIES_WORD_DIR, exist_ok=True)
    d.add_paragraph().add_run("Quelle: " + quelle_url).font.size = Pt(9)
    d.save(pfad)
    try:  # Strophenzahl fuers Playback an den Liedtext koppeln (alle Strophen muessen Platz haben)
        import tonie_playback as _tp
        with open(_tp.NOTEN_FILE, encoding="utf-8") as f: noten = json.load(f)
        if titel.lower() in noten:
            noten[titel.lower()]["strophen"] = max(1, min(len(j["strophen"]), 8))
            with open(_tp.NOTEN_FILE, "w", encoding="utf-8") as f: json.dump(noten, f, ensure_ascii=False, indent=1)
    except Exception: pass
    win = subprocess.run(["wslpath", "-w", pfad], capture_output=True, text=True).stdout.strip()
    subprocess.Popen(["/mnt/c/Windows/explorer.exe", win])
    return {"ok": True, "datei": pfad}

def tonies_playback(body):
    """Suno-v6-Prompt fuer eine Instrumental-Version (Playback) des gewaehlten Kinderlieds."""
    kind = body.get("kind")
    data = tonies_get()
    if kind not in data["kinder"]: return {"ok": False, "error": "Kind unbekannt"}
    titel = str(body.get("titel") or data["kinder"][kind]["lied"].get("titel") or "").strip()[:120]
    if not titel: return {"ok": False, "error": "Erst ein Lied waehlen"}
    import tonie_playback as _tp
    try:  # von Hand ergaenzte Noten ohne Server-Neustart uebernehmen
        with open(_tp.NOTEN_FILE, encoding="utf-8") as _f: _tp.SONGS.update({k.lower(): v for k, v in json.load(_f).items()})
    except Exception: pass
    if titel.lower() not in _tp.SONGS:
        # Noten einmalig von Claude aufschreiben lassen, pruefen, cachen (Chris hoert selbst Probe)
        pr = (f"Schreibe die Melodie des traditionellen deutschen Kinderlieds \"{titel}\" als Noten. NUR wenn du Melodie und Rhythmus sicher kennst und das Lied gemeinfrei ist. "
              "Transponiere nach C-Dur (oder A-Moll), Noten in der Form C4, D4, F#4 (H statt B, Oktave 3-5). Rhythmus in Schlaegen (Viertel=1, Halbe=2, Achtel=0.5, punktierte Viertel=1.5). "
              "takt = Schlaege pro Takt (3 oder 4), bpm 90-120. akkorde = genau EIN Akkord pro Takt (Grundton mit Oktave 3, 'dur' oder 'moll'). "
              "Die Summe aller Schlaege der Melodie muss genau takt * Anzahl Akkorde ergeben (ggf. Auftakt weglassen). Nur EINE Strophe/Durchgang der Melodie. "
              "strophen = Anzahl der Strophen in der ueblichen gesungenen Fassung. "
              "Antworte NUR als JSON: {\"ok\": true, \"takt\": 4, \"bpm\": 100, \"strophen\": 3, \"melodie\": [[\"C4\", 1], ...], \"akkorde\": [[\"C3\", \"dur\"], ...]} oder {\"ok\": false, \"grund\": \"...\"}")
        try:
            j = _tonies_json(_tonies_claude(pr, 180))
            if not j.get("ok"): return {"ok": False, "error": "Melodie nicht sicher bekannt: " + str(j.get("grund", ""))[:150]}
            mel = [(str(n), float(b)) for n, b in j["melodie"]]; ak = [(str(g), str(t)) for g, t in j["akkorde"]]
            takt = int(j["takt"])
            for n, _b in mel: _tp.midi(n)
            for g, _t in ak: _tp.midi(g)
            if takt not in (3, 4) or abs(sum(b for _, b in mel) - takt * len(ak)) > 0.01:
                return {"ok": False, "error": "Noten passen nicht zusammen (Takte stimmen nicht) – nochmal versuchen"}
            noten = {}
            try:
                with open(_tp.NOTEN_FILE, encoding="utf-8") as f: noten = json.load(f)
            except Exception: pass
            noten[titel.lower()] = {"takt": takt, "bpm": int(j.get("bpm", 100)), "strophen": max(1, min(int(j.get("strophen", 2)), 8)), "melodie": mel, "akkorde": ak, "quelle": "claude 27.10.2026, ungeprueft"}
            with open(_tp.NOTEN_FILE, "w", encoding="utf-8") as f: json.dump(noten, f, ensure_ascii=False, indent=1)
            _tp.SONGS[titel.lower()] = noten[titel.lower()]
        except Exception as e:
            return {"ok": False, "error": "Noten konnten nicht erstellt werden: " + str(e)[:150]}
    n = _tp.SONGS[titel.lower()].get("strophen")
    if not n:  # einmal fragen, dann in tonie_noten.json merken -> naechstes Mal sofort
        try:
            n = max(1, min(int(_tonies_json(_tonies_claude(f"Wie viele Strophen hat das Kinderlied \"{titel}\" in der ueblichen gesungenen Fassung? Antworte NUR als JSON {{\"anzahl\": Zahl}}", 90)).get("anzahl", 2)), 8))
        except Exception:
            n = 2
        try:
            with open(_tp.NOTEN_FILE, encoding="utf-8") as f: noten = json.load(f)
        except Exception: noten = {}
        noten.setdefault(titel.lower(), dict(_tp.SONGS[titel.lower()]))["strophen"] = n
        with open(_tp.NOTEN_FILE, "w", encoding="utf-8") as f: json.dump(noten, f, ensure_ascii=False, indent=1)
    safe = re.sub(r'[\\/:*?"<>|]', "", titel).strip()
    pfad = os.path.join(TONIES_WORD_DIR, f"Playback_{safe}.mp3")
    os.makedirs(TONIES_WORD_DIR, exist_ok=True)
    try:
        subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tonie_playback.py"), titel, pfad, "--runden", str(n)], check=True, capture_output=True, timeout=180)
    except Exception as e:
        return {"ok": False, "error": "Playback-Rendering fehlgeschlagen: " + str(e)[:150]}
    win = subprocess.run(["wslpath", "-w", os.path.dirname(pfad)], capture_output=True, text=True).stdout.strip()
    subprocess.Popen(["/mnt/c/Windows/explorer.exe", win])
    return {"ok": True, "datei": pfad, "strophen": n}

SCHULJAHR_FILE = os.path.join(WORKSPACE, "data/schuljahr2627.json")

def _schuljahr_load():
    if os.path.isfile(SCHULJAHR_FILE):
        with open(SCHULJAHR_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {"termine": []}

def _schuljahr_save(data):
    with open(SCHULJAHR_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def schuljahr_update_termin(datum, zeit, auftrag):
    """Speichert den von Chris eingetragenen Auftrag für einen Termin (Datum+Zeit = eindeutiger Schlüssel)."""
    data = _schuljahr_load()
    for t in data.get("termine", []):
        if t.get("datum") == datum and t.get("zeit") == zeit:
            t["auftrag"] = auftrag
            _schuljahr_save(data)
            return {"ok": True}
    return {"ok": False, "error": "Termin nicht gefunden"}

def schuljahr_nudge_termin(datum, zeit):
    """Baut aus dem eingetragenen Auftrag (freier Text von Chris) + Themen-Kontext einen Anstups-Prompt
    und legt ihn in die Bolla-Queue. Der Auftragstext wird unverändert übernommen, nicht in eine feste
    Schablone gepackt — Chris kann direkt konkrete Aufträge formulieren."""
    data = _schuljahr_load()
    t = next((t for t in data.get("termine", []) if t.get("datum") == datum and t.get("zeit") == zeit), None)
    if not t:
        return {"ok": False, "error": "Termin nicht gefunden"}
    auftrag = t.get("auftrag", "")
    if not auftrag:
        return {"ok": False, "error": "Kein Auftrag eingetragen"}
    thema = t.get("thema", "")
    kontext = f", Thema: {thema}" if thema else ""
    prompt = (f"EDV-Stunde am {datum} ({t.get('wochentag','')} {t.get('zeit','')}{kontext}).\n\n"
              f"Auftrag von Chris: {auftrag}")
    q = {"nudges": []}
    if os.path.exists(BOARD_NUDGES_FILE):
        try:
            with open(BOARD_NUDGES_FILE, encoding="utf-8") as f:
                q = json.load(f)
        except Exception:
            pass
    q.setdefault("nudges", []).append({
        "projId": "schuljahr2627", "title": f"▸ Schuljahr 26/27: {thema}",
        "ts": datetime.now().isoformat(timespec="seconds"), "prompt": prompt})
    os.makedirs(os.path.dirname(BOARD_NUDGES_FILE), exist_ok=True)
    with open(BOARD_NUDGES_FILE, "w", encoding="utf-8") as f:
        json.dump(q, f, ensure_ascii=False, indent=2)
    append_clipboard(prompt, source="nudge")
    return {"ok": True, "prompt": prompt}

def schuljahr_update_modul(titel, auftrag):
    """Speichert den von Chris eingetragenen Auftrag zu einem Modul aus dem Vorjahr (Titel = eindeutiger Schlüssel)."""
    data = _schuljahr_load()
    for m in data.get("module_vorjahr", []):
        if isinstance(m, dict) and m.get("titel") == titel:
            m["auftrag"] = auftrag
            _schuljahr_save(data)
            return {"ok": True}
    return {"ok": False, "error": "Modul nicht gefunden"}

def schuljahr_nudge_modul(titel):
    """Baut aus dem eingetragenen Auftrag zu einem Vorjahres-Modul (freier Text von Chris) einen Anstups-Prompt
    und legt ihn in die Bolla-Queue, analog zu schuljahr_nudge_termin."""
    data = _schuljahr_load()
    m = next((m for m in data.get("module_vorjahr", []) if isinstance(m, dict) and m.get("titel") == titel), None)
    if not m:
        return {"ok": False, "error": "Modul nicht gefunden"}
    auftrag = m.get("auftrag", "")
    if not auftrag:
        return {"ok": False, "error": "Kein Auftrag eingetragen"}
    prompt = (f"Modul aus dem Vorjahr (25/26): {titel}\n\n"
              f"Auftrag von Chris: {auftrag}")
    q = {"nudges": []}
    if os.path.exists(BOARD_NUDGES_FILE):
        try:
            with open(BOARD_NUDGES_FILE, encoding="utf-8") as f:
                q = json.load(f)
        except Exception:
            pass
    q.setdefault("nudges", []).append({
        "projId": "schuljahr2627", "title": f"▸ Vorjahres-Modul: {titel}",
        "ts": datetime.now().isoformat(timespec="seconds"), "prompt": prompt})
    os.makedirs(os.path.dirname(BOARD_NUDGES_FILE), exist_ok=True)
    with open(BOARD_NUDGES_FILE, "w", encoding="utf-8") as f:
        json.dump(q, f, ensure_ascii=False, indent=2)
    append_clipboard(prompt, source="nudge")
    return {"ok": True, "prompt": prompt}

WORKSHOP_FORTSCHRITT = os.path.join(WORKSPACE, "projektwoche-ki-workshop/fortschritt.json")

def get_workshop_fortschritt():
    """Live-Fortschritt eines laufenden Workshop-Auftrags (von Bolla geschrieben)."""
    if os.path.exists(WORKSHOP_FORTSCHRITT):
        try:
            with open(WORKSHOP_FORTSCHRITT, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"active": False, "pct": 0, "label": "", "ts": ""}

def get_workshop():
    """Liefert Markdown-Inhalt der Workshop-Ideensammlung + offene Aufträge."""
    md = ""
    if os.path.exists(WORKSHOP_MD):
        with open(WORKSHOP_MD, encoding="utf-8") as f:
            md = f.read()
    auftraege = []
    if os.path.exists(WORKSHOP_AUFTRAEGE):
        try:
            with open(WORKSHOP_AUFTRAEGE, encoding="utf-8") as f:
                auftraege = json.load(f)
        except Exception:
            auftraege = []
    return {"markdown": md, "auftraege": auftraege}

def save_workshop(markdown):
    """Speichert den bearbeiteten Markdown-Inhalt zurück (mit .bak-Sicherung)."""
    if not markdown or not isinstance(markdown, str):
        return {"error": "Kein Inhalt"}
    os.makedirs(os.path.dirname(WORKSHOP_MD), exist_ok=True)
    # Backup der vorigen Version
    if os.path.exists(WORKSHOP_MD):
        import shutil
        shutil.copy2(WORKSHOP_MD, WORKSHOP_MD + ".bak")
    with open(WORKSHOP_MD, "w", encoding="utf-8") as f:
        f.write(markdown)
    return {"ok": True, "bytes": len(markdown.encode("utf-8"))}

def add_workshop_auftrag(text):
    """Hängt einen Auftrag an die Queue (Bolla arbeitet ihn bei nächster Session ab)."""
    text = (text or "").strip()
    if not text:
        return {"error": "Leerer Auftrag"}
    auftraege = []
    if os.path.exists(WORKSHOP_AUFTRAEGE):
        try:
            with open(WORKSHOP_AUFTRAEGE, encoding="utf-8") as f:
                auftraege = json.load(f)
        except Exception:
            auftraege = []
    auftraege.append({
        "id": int(datetime.now().timestamp()),
        "ts": datetime.now().isoformat(timespec="minutes"),
        "text": text,
        "status": "offen"
    })
    os.makedirs(os.path.dirname(WORKSHOP_AUFTRAEGE), exist_ok=True)
    with open(WORKSHOP_AUFTRAEGE, "w", encoding="utf-8") as f:
        json.dump(auftraege, f, ensure_ascii=False, indent=2)
    return {"ok": True, "count": len([a for a in auftraege if a.get("status") == "offen"])}

# ── Charts ──────────────────────────────────────────────────────────────────
GEMINI_CONFIG = Path(os.path.join(WORKSPACE, "config/gemini_api.json"))
PARTY_CHARTS_CACHE = Path(os.path.join(WORKSPACE, "config/party_charts_cache.json"))
CREDENTIALS_FILE = Path(os.path.expanduser("~/.claude/.credentials.json"))
SUNO_API_BASE = "https://studio-api-prod.suno.com"
SUNO_DISTROKID_DIR = Path("/mnt/d/OneDrive/Dokumente/Bolla/Suno_DistroKid")

def get_aufpeppen_songs():
    """Chris' eigene Songs (bollawave-Release-Archiv) für die Musik-Auswahl im mmp-Aufpeppen-Tab."""
    try:
        names = sorted(
            (f for f in os.listdir(SUNO_DISTROKID_DIR) if f.lower().endswith(".mp3")),
            key=lambda f: (SUNO_DISTROKID_DIR / f).stat().st_mtime, reverse=True
        )
        return {"songs": [{"filename": f, "title": os.path.splitext(f)[0]} for f in names]}
    except Exception:
        return {"songs": []}

def _extract_poster_jpg(video_path):
    """Extrahiert einen Vorschau-Frame (0.3s, nach dem Caption-Pop-in) als JPG neben dem Video --
    ohne <video poster> zeigen mobile Browser (v.a. iOS Safari) oft einen schwarzen Kasten, bis genug
    vom Stream gepuffert ist (Chris 25.08.: 'Video in mmp nur in der Vorschau schwarz', Datei selbst war
    beim Download/auf dem Desktop einwandfrei -- reines Anzeige-Problem im Player, kein Datei-Bug)."""
    try:
        base, _ = os.path.splitext(video_path)
        poster_path = base + "_poster.jpg"
        r = subprocess.run(["ffmpeg", "-y", "-ss", "0.3", "-i", video_path, "-frames:v", "1", poster_path],
                            capture_output=True, text=True, timeout=15)
        return os.path.basename(poster_path) if r.returncode == 0 and os.path.isfile(poster_path) else None
    except Exception:
        return None

def aufpeppen_generate_captions(img_path):
    """Chris-Wunsch (07.09.2026): beim Speichern eines aufgepeppten Ergebnisses zusätzlich fertige
    Post-Captions für TikTok und Instagram liefern (nicht die Video-Textüberlagerung, sondern der
    Beschreibungstext beim Hochladen). Opus schaut sich das Ergebnisbild an, schreibt in Chris' echtem
    Ton (trocken-klug, Augenzwinkern -- siehe aufpeppen.py ai_direct()/ai_polish_text(), gleiche
    Kalibrierung 07.09.2026 nach dem 'Tarifvertrag'-Fehlgriff)."""
    import re as _re_cap
    prompt = (
        "Du bist Bolla, Chris' KI-Assistent. Schau dir mit dem Read-Tool dieses Bild an "
        f"(Frame aus einem frisch aufgepeppten Foto/Video für Social Media):\n- {img_path}\n\n"
        "Chris' Marken-Ton: sonnig, optimistisch, mit einem Augenzwinkern -- sein Humor ist der "
        "TROCKENE, KLUGE Spruch, NIE der Kalauer und NIE ein aufgesetzter Gag mit random Vokabular ohne "
        "Bezug zur Szene. Sein Beispiel für die richtige Tonlage: 'Wer mäht das hier eigentlich alles? "
        "— In der Heide mäht niemand.' Trocken, tatsächlich wahr, ein leises Schmunzeln statt Lacher.\n\n"
        "Schreib dazu ZWEI fertige Post-Captions (zum direkten Einfügen beim Hochladen, kein "
        "Platzhalter-Text):\n"
        "1. 'tiktok': kurz und punchy (1-2 Zeilen), danach eine Leerzeile, dann 3-5 wirklich passende "
        "Hashtags (deutsch/englisch gemischt wo sinnvoll, KEINE Massenware wie #fyp #viral #foryou).\n"
        "2. 'instagram': etwas ausführlicher (1-3 kurze Sätze, gleicher trockener Ton), danach eine "
        "Leerzeile, dann 5-8 thematisch treffende Hashtags.\n"
        "Beide Captions inhaltlich unterschiedlich formulieren (nicht nur die Hashtag-Zahl variieren), "
        "aber dieselbe Beobachtung/denselben Aufhänger nutzen. Chris liebt Emojis -- IMMER großzügig "
        "mindestens 3-4 treffende Emojis pro Caption einbauen (als Würze im Text UND vor/zwischen den "
        "Hashtags), gerne auch mehr wenn's passt, nie komplett emoji-los und nie nur ein einzelnes "
        "Alibi-Emoji. Keine Anführungszeichen um den Text, keine Call-to-Action-Floskeln ('Folge für "
        "mehr!', 'Was denkt ihr?').\n"
        "Antworte NUR mit dem finalen JSON-Objekt (kein Codeblock): "
        '{"tiktok": "...", "instagram": "..."}'
    )
    try:
        r = subprocess.run(["claude", "-p", prompt, "--model", "opus"],
                            capture_output=True, text=True, timeout=90)
        m = _re_cap.search(r"\{.*\}", r.stdout.strip(), _re_cap.S)
        if m:
            d = json.loads(m.group(0))
            tiktok = (d.get("tiktok") or "").strip()
            insta = (d.get("instagram") or "").strip()
            if tiktok or insta:
                return {"tiktok": tiktok, "instagram": insta}
    except Exception:
        pass
    return None

def _resolve_aufpeppen_music(music):
    """music='' -> keine Musik, 'song' -> neuester Song (Rückwärtskompatibilität), sonst -> Dateiname
    aus dem Archiv (Basename only, Path-Traversal-sicher) -- Chris' eigene Song-Auswahl im mmp-Dropdown."""
    if not music:
        return None
    try:
        if music == "song":
            mp3s = [os.path.join(SUNO_DISTROKID_DIR, f) for f in os.listdir(SUNO_DISTROKID_DIR) if f.lower().endswith(".mp3")]
            return max(mp3s, key=os.path.getmtime) if mp3s else None
        cand = os.path.join(SUNO_DISTROKID_DIR, os.path.basename(music))
        return cand if os.path.isfile(cand) else None
    except Exception:
        return None

_charts_cache = {"data": None, "ts": 0}
CHARTS_TTL = 1800  # 30 Minuten

def _daily_sample(pool, n=10, lookback=3):
    """Täglich n Songs aus pool, Doppelungen mit den letzten `lookback` Tagen vermeiden
    (nicht nur dem Vortag) — bei kleinen Pools sonst spürbare Wiederholung nach 2-3 Tagen."""
    import random as _rnd, time as _t
    today = int(_t.time()) // 86400
    # Auswahl der letzten `lookback` Tage berechnen und ausschließen
    exclude = set()
    for d in range(1, lookback + 1):
        rnd_d = _rnd.Random(today - d)
        pool_d = pool[:]
        rnd_d.shuffle(pool_d)
        exclude.update(s['title'] for s in pool_d[:n])
    # Heutige Shufflefolge
    rnd_t = _rnd.Random(today)
    pool_t = pool[:]
    rnd_t.shuffle(pool_t)
    # Zuerst Songs nehmen, die in den letzten `lookback` Tagen nicht drin waren
    result = [s for s in pool_t if s['title'] not in exclude]
    fallback = [s for s in pool_t if s['title'] in exclude]
    result = (result + fallback)[:n]
    return result

def _gemini_key():
    try:
        return json.loads(GEMINI_CONFIG.read_text()).get("api_key", "")
    except Exception:
        return ""

SUNO_TOKEN_FILE = Path(os.path.join(WORKSPACE, "config/suno_token.json"))

def _suno_token():
    try:
        tok = json.loads(SUNO_TOKEN_FILE.read_text()).get("token", "")
        return tok.removeprefix("TOKEN:").strip()
    except Exception:
        return ""

def _suno_token_save(token):
    token = token.removeprefix("TOKEN:").strip()
    SUNO_TOKEN_FILE.write_text(json.dumps({"token": token, "ts": datetime.now().isoformat()}))
    return {"ok": True}

# ── Cover-Generierung für bollawave-Releases ──────────────────────────────
_COVER_NO_TEXT = (" Professional music album cover artwork, square 3000x3000, polished painterly "
                  "digital illustration, dramatic cinematic lighting, rich saturated colour grading, "
                  "high detail, eye-catching composition, gallery-quality finish — not a stock photo, "
                  "not a flat clip-art icon. Absolutely NO text, NO letters, NO words, NO numbers, NO logos anywhere.")

# Kurzregeln fürs Prompt-Bauen aus Chris' deutschem Wunsch (cover-wish). Bewusst knapp,
# damit der Wunsch nicht überschrieben wird — nur die Anatomie-/Thumbnail-Fallen abfangen.
_COVER_PROMPT_RULES = (
    "HARD RULES: exactly ONE focal object, instantly readable at thumbnail size (200x200 px). "
    "No prominent human hands, fingers or faces (AI renderers break anatomy) — a person only as a "
    "small, distant, back-turned silhouette with hands out of frame. No free-floating abstract "
    "symbol as the main subject (no flames, matches, candles, light bulbs, glowing orbs, keys, "
    "chains, clock faces, brains, DNA helices, drifting sparks). Never render the title words as "
    "text or as a literal visual pun. Warm, optimistic, cinematic light (golden hour / sunrise, "
    "deep saturated colour) unless the wish clearly asks otherwise. State the camera angle "
    "explicitly. No collages, split screens, borders or picture-in-picture."
)

def _suno_cover_concepts(title, lyrics="", n=3):
    """n konkrete Bild-IDEEN zum Song (Titel + optional Lyrics) — je ein bildhafter englischer Satz.
    Bezieht sich WIRKLICH auf den Song (konkrete Objekte/Bilder AUS DEM TEXT), aber KEINE wörtliche
    Bebilderung der TITEL-WORTE als Text/Icon (z.B. keine Hand, die buchstaeblich "master" mimt)."""
    import subprocess as _sp, shutil as _sh
    cb = _sh.which("claude") or os.path.expanduser("~/.local/bin/claude")
    ly = (lyrics or "").strip()
    ly_part = f"\n\nFull lyrics:\n{ly[:4000]}" if ly else ""
    instr = (
        f"You design album covers for the warm feel-good pop artist 'bollawave'. "
        f"Song title: \"{title}\".{ly_part}\n\n"
        f"Read the lyrics carefully and pick out the CONCRETE, physical objects, places and lighting "
        f"situations the words actually name (a machine, a road, a window, a time of day, a colour, a "
        f"weather). Ignore the abstract nouns.\n\n"
        f"Give me {n} DIFFERENT cover CONCEPTS. Each concept = ONE vivid English sentence of 25-45 words "
        f"describing a single scene: subject, setting, colour palette, light, camera angle.\n\n"
        f"HARD RULES for every concept:\n"
        f"1. ONE focal object only. A viewer must recognise the whole image instantly at thumbnail size "
        f"(200x200 px). If the sentence needs two \"and then also\" objects to make sense, it is wrong.\n"
        f"2. Maximum TWO metaphors per concept, and both must be physical things in the same scene - "
        f"never a pile of symbols.\n"
        f"3. NO prominent human hands, fingers or faces. AI renderers break anatomy. People are allowed "
        f"only as a small, distant, back-turned silhouette with hands out of frame or out of focus.\n"
        f"4. NO free-floating abstract symbols as the main subject: no flames, matches, candles, light "
        f"bulbs, glowing orbs, keys, chains, spirals, clock faces, brains, DNA helices, drifting sparks. "
        f"If it hovers in empty space and \"stands for\" something, do not use it.\n"
        f"5. Do NOT illustrate the title words themselves as text, as a literal pun, or as an icon. The "
        f"image carries the MOOD of the song, not its wording.\n"
        f"6. Warm, optimistic, cinematic light unless the lyrics clearly demand otherwise. Golden hour, "
        f"sunrise, deep saturated colour.\n"
        f"7. Every concept gets a DIFFERENT visual style, one each from this list: photographic realism / "
        f"bold graphic retro-futurism / dreamlike atmospheric painting / intimate still life with "
        f"chiaroscuro / wide landscape vista.\n"
        f"8. State the camera angle explicitly (low three-quarter, dead-centre one-point perspective, "
        f"top-down, wide panorama, close eye-level ...).\n"
        f"9. No people-heavy crowds, no collages, no split screens, no picture-in-picture, no frames "
        f"or borders.\n\n"
        f"Output ONLY the {n} sentences, one per line, no numbering, no commentary, no style labels, "
        f"no quotation marks."
    )
    try:
        r = _sp.run([cb, "-p", "--model", "sonnet", "--output-format", "json", instr],
                    capture_output=True, text=True, timeout=60, cwd=os.path.expanduser("~"))
        raw = json.loads(r.stdout).get("result", "").strip() if r.returncode == 0 else ""
        lines = [l.strip(" -•\t").strip() for l in raw.splitlines() if l.strip()]
        lines = [l for l in lines if len(l) > 15][:n]
    except Exception:
        lines = []
    while len(lines) < n:
        lines.append(f"A warm, optimistic scene bathed in golden light that captures the uplifting feeling "
                     f"of the song '{title}', with a single clear focal element and a joyful colour palette.")
    return lines

def _suno_cover_prompt(concept, idx=0):
    return concept.rstrip(". ") + "." + _COVER_NO_TEXT

def _suno_cover_prompt_from_wish(title, lyrics, wish, prev_prompt=""):
    """Aus Chris' DEUTSCHEM Wunsch (+ Titel/Lyrics, optional bisherigem EN-Prompt) EINEN
    fertigen englischen FLUX-Bild-Prompt bauen. Chris fasst nie englischen Text an — er tippt
    auf Deutsch, was aufs Cover soll bzw. was geändert werden soll. Rückgabe: 1 EN-Satz."""
    import subprocess as _sp, shutil as _sh
    cb = _sh.which("claude") or os.path.expanduser("~/.local/bin/claude")
    ly = (lyrics or "").strip()
    ly_part = f"\n\nSong lyrics (context/mood only):\n{ly[:3000]}" if ly else ""
    wish = (wish or "").strip()
    prev = (prev_prompt or "").strip()
    if prev:
        instr = (
            f"You are refining an album-cover image prompt for the warm feel-good artist 'bollawave'. "
            f"Song title: \"{title}\".{ly_part}\n\n"
            f"CURRENT English image prompt:\n{prev}\n\n"
            f"The artist is a German speaker and wants THIS CHANGE, written in German:\n\"{wish}\"\n\n"
            f"Rewrite the English image prompt so it applies the requested change. Keep everything that "
            f"already worked, adjust only what the wish asks for. Output ONE English sentence of 25-55 "
            f"words describing a single scene: subject, setting, colour palette, light, camera angle.\n"
            + _COVER_PROMPT_RULES +
            f"\n\nOutput ONLY the single revised English sentence — no German, no quotation marks, no commentary."
        )
    else:
        instr = (
            f"You design one album cover for the warm feel-good artist 'bollawave'. "
            f"Song title: \"{title}\".{ly_part}\n\n"
            f"The artist is a German speaker and describes in German what the cover should show:\n\"{wish}\"\n\n"
            f"Turn this wish into ONE vivid English image prompt of 25-55 words describing a single scene: "
            f"subject, setting, colour palette, light, camera angle. Stay faithful to the wish; use the "
            f"lyrics only for mood and extra concrete physical detail.\n"
            + _COVER_PROMPT_RULES +
            f"\n\nOutput ONLY the single English sentence — no German, no quotation marks, no numbering, no commentary."
        )
    try:
        r = _sp.run([cb, "-p", "--model", "sonnet", "--output-format", "json", instr],
                    capture_output=True, text=True, timeout=60, cwd=os.path.expanduser("~"))
        raw = json.loads(r.stdout).get("result", "").strip() if r.returncode == 0 else ""
        line = " ".join(l.strip(" -•\t\"'") for l in raw.splitlines() if l.strip()).strip()
    except Exception:
        line = ""
    return line

def _suno_render_cover_bytes(img_prompt, cover_engine, _urlparse_cv=None):
    """Rendert EIN Cover-Bild (bytes). Engines: 'cloudflare-flux' (gratis, Standard fürs Iterieren),
    'mai' (~10 ct, finale HD), 'gemini' (kostenpflichtig, nur noch als MAI-Fallback), 'pollinations'
    (gratis-Fallback). Rückgabe: (bytes, hinweis-string)."""
    import base64 as _b64, urllib.parse as _up
    _urlparse_cv = _urlparse_cv or _up
    _fallbacks = {"mai": ["gemini"], "cloudflare-flux": ["pollinations"], "cf": ["pollinations"]}
    chain = [cover_engine] + _fallbacks.get(cover_engine, [])
    last = ""
    for eng in chain:
        _note = "" if eng == cover_engine else f"{cover_engine} fiel aus → {eng}"
        try:
            if eng in ("cloudflare-flux", "cf"):
                b64, _mime = cf_workers_ai_generate(img_prompt, 1024, 1024, "flux-1-schnell")
                if not b64:
                    raise Exception(f"Cloudflare: {_mime}")
                return _b64.b64decode(b64), _note
            if eng == "mai":
                b64, err = bildgen_mai_generate(img_prompt, model="mai-image-2.5", width=1024, height=1024)
                if not b64:
                    raise Exception(f"MAI: {err}")
                kosten_ledger_add("mai_image", MAI_IMG_PREIS, "Suno/DistroKid-Cover")
                return _b64.b64decode(b64), _note
            if eng == "gemini":
                gk = _gemini_key()
                if not gk:
                    raise Exception("Kein Gemini API Key")
                url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-image:generateContent"
                payload = json.dumps({"contents": [{"parts": [{"text": img_prompt}]}],
                    "generationConfig": {"responseModalities": ["TEXT", "IMAGE"], "imageConfig": {"aspectRatio": "1:1"}}}).encode()
                req = urllib.request.Request(url, data=payload, headers={"x-goog-api-key": gk, "Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=90) as resp:
                    gd = json.loads(resp.read())
                for part in gd.get("candidates", [{}])[0].get("content", {}).get("parts", []):
                    if "inlineData" in part:
                        kosten_ledger_add("gemini_image", GEMINI_IMG_PREIS, "Suno/DistroKid-Cover")
                        return _b64.b64decode(part["inlineData"]["data"]), _note
                raise Exception("Gemini lieferte kein Bild")
            # pollinations (nur wenn explizit gewählt) — kompakt anfordern (1024²), die
            # Hochskalierung auf 3000² macht _suno_save_cover_jpg. 3000² + enhance ist zu
            # langsam und läuft hinter dem Cloudflare-Tunnel regelmäßig in den 100-s-Timeout.
            # Pollinations rate-limitet hart (429/500) → bis zu 3 Versuche mit Backoff.
            pu = (f"https://image.pollinations.ai/prompt/{_urlparse_cv.quote(img_prompt)}"
                  f"?width=1024&height=1024&nologo=true&model=flux")
            with urllib.request.urlopen(urllib.request.Request(pu, headers={"User-Agent": "Bolla/1.0"}), timeout=45) as resp:
                return resp.read(), _note
        except Exception as e:
            last = str(e)
    raise Exception(last or "kein Bild")

def _suno_save_cover_jpg(img_bytes, path):
    import io as _io
    from PIL import Image as _PImg
    im = _PImg.open(_io.BytesIO(img_bytes)).convert("RGB")
    if im.size != (3000, 3000):
        im = im.resize((3000, 3000), _PImg.LANCZOS)
    im.save(str(path), "JPEG", quality=95)
    return path

def _fetch_kworb(kworb_slug, limit=10):
    """Spotify Charts via kworb.net (Spotify-Daten, täglich aktualisiert)."""
    import urllib.request as _ur2, re as _re2
    url = f"https://kworb.net/spotify/country/{kworb_slug}.html"
    req = _ur2.Request(url, headers={"User-Agent": "Mozilla/5.0 BollaMC/1.0"})
    try:
        html = _ur2.urlopen(req, timeout=12).read().decode("utf-8", "ignore")
        rows = _re2.findall(r'<tr[^>]*>(.*?)</tr>', html, _re2.DOTALL)
        results = []
        for row in rows[1:]:
            cells = _re2.findall(r'<td[^>]*>(.*?)</td>', row, _re2.DOTALL)
            cells = [_re2.sub(r'<[^>]+>', '', c).strip() for c in cells]
            if len(cells) >= 7 and cells[0].isdigit():
                combined = cells[2]
                if ' - ' in combined:
                    artist, title = combined.split(' - ', 1)
                else:
                    artist, title = '', combined
                results.append({"title": title.strip(), "artist": artist.strip(), "streams": cells[6]})
            if len(results) >= limit:
                break
        return results
    except Exception as e:
        return [{"error": str(e)}]

# Kuratierter Pool harmloser, sehr bekannter dt. Party-/Mitsing-Hits — familientauglich
# für ~13-Jährige (Schul-Party). Keine anzüglichen/Alkohol-/skandalträchtigen Titel.
# Tägliche Rotation: _fetch_party_charts() zieht per Tages-Seed 10 davon (siehe _daily_sample).
_PARTY_HITS = [
    {"title": "Atemlos durch die Nacht",          "artist": "Helene Fischer",        "streams": "Partyklassiker"},
    {"title": "Ein Stern der deinen Namen trägt",  "artist": "DJ Ötzi & Nik P.",      "streams": "Partyklassiker"},
    {"title": "Wahnsinn",                          "artist": "Wolfgang Petry",        "streams": "Partyklassiker"},
    {"title": "Hey Baby",                          "artist": "DJ Ötzi",               "streams": "Partyklassiker"},
    {"title": "Anton aus Tirol",                   "artist": "DJ Ötzi",               "streams": "Partyklassiker"},
    {"title": "Cordula Grün",                      "artist": "Josh.",                 "streams": "Partyklassiker"},
    {"title": "Schwarz auf Weiß",                  "artist": "voXXclub",              "streams": "Partyklassiker"},
    {"title": "Hulapalu",                          "artist": "Andreas Gabalier",      "streams": "Partyklassiker"},
    {"title": "Das rote Pferd",                    "artist": "Markus Becker",         "streams": "Partyklassiker"},
    {"title": "Tage wie diese",                    "artist": "Die Toten Hosen",       "streams": "Mitsing-Hit"},
    {"title": "Auf uns",                           "artist": "Andreas Bourani",       "streams": "Mitsing-Hit"},
    {"title": "Applaus, Applaus",                  "artist": "Sportfreunde Stiller",  "streams": "Mitsing-Hit"},
    {"title": "80 Millionen",                      "artist": "Max Giesinger",         "streams": "Mitsing-Hit"},
    {"title": "Astronaut",                         "artist": "Sido & Andreas Bourani","streams": "Mitsing-Hit"},
    {"title": "Lieder",                            "artist": "Adel Tawil",            "streams": "Mitsing-Hit"},
    {"title": "99 Luftballons",                    "artist": "Nena",                  "streams": "Kult-Klassiker"},
    {"title": "Major Tom (Völlig losgelöst)",      "artist": "Peter Schilling",       "streams": "Kult-Klassiker"},
    {"title": "Marmor, Stein und Eisen bricht",    "artist": "Drafi Deutscher",       "streams": "Kult-Klassiker"},
    {"title": "Westerland",                        "artist": "Die Ärzte",             "streams": "Kult-Klassiker"},
    {"title": "Männer",                            "artist": "Herbert Grönemeyer",    "streams": "Kult-Klassiker"},
    {"title": "Ich war noch niemals in New York",  "artist": "Udo Jürgens",           "streams": "Kult-Klassiker"},
    {"title": "Aber bitte mit Sahne",              "artist": "Udo Jürgens",           "streams": "Kult-Klassiker"},
    {"title": "Verdammt, ich lieb dich",           "artist": "Matthias Reim",         "streams": "Kult-Klassiker"},
    {"title": "Cowboy und Indianer",              "artist": "Truck Stop",            "streams": "Partyklassiker"},
    {"title": "Live is Life",                      "artist": "Opus",                  "streams": "Kult-Klassiker"},
    {"title": "Über den Wolken",                   "artist": "Reinhard Mey",          "streams": "Kult-Klassiker"},
    {"title": "Codo (Düse im Sauseschritt)",       "artist": "Deutsch-Österreichisches Feingefühl", "streams": "Kult-Klassiker"},
    {"title": "Zeit dass sich was dreht",          "artist": "Wise Guys",             "streams": "Mitsing-Hit"},
    {"title": "Ohne dich (schlaf ich heut nacht nicht ein)", "artist": "Münchener Freiheit", "streams": "Kult-Klassiker"},
    {"title": "Über sieben Brücken musst du gehn", "artist": "Karat",                 "streams": "Kult-Klassiker"},
    {"title": "Symphonie",                         "artist": "Silbermond",            "streams": "Mitsing-Hit"},
    {"title": "Ist da jemand",                     "artist": "Adel Tawil",            "streams": "Mitsing-Hit"},
    {"title": "Deutschland",                       "artist": "Die Prinzen",           "streams": "Kult-Klassiker"},
    {"title": "Alles nur geklaut",                 "artist": "Die Prinzen",           "streams": "Kult-Klassiker"},
    {"title": "Millionär",                         "artist": "Die Prinzen",           "streams": "Kult-Klassiker"},
    {"title": "Junge",                             "artist": "Die Ärzte",             "streams": "Kult-Klassiker"},
    {"title": "Kompliment",                        "artist": "Sportfreunde Stiller",  "streams": "Mitsing-Hit"},
    {"title": "Forever Young",                     "artist": "Alphaville",            "streams": "Kult-Klassiker"},
    {"title": "Rock Me Amadeus",                   "artist": "Falco",                 "streams": "Kult-Klassiker"},
    {"title": "Wir sind wir",                      "artist": "Paul van Dyk feat. Peter Heppner", "streams": "Mitsing-Hit"},
    {"title": "Haus am See",                       "artist": "Peter Fox",             "streams": "Mitsing-Hit"},
    {"title": "Alles neu",                         "artist": "Peter Fox",             "streams": "Mitsing-Hit"},
    {"title": "Ich will Spaß",                     "artist": "Markus",                "streams": "Partyklassiker"},
    {"title": "1000 gute Gründe",                  "artist": "Silbermond",            "streams": "Mitsing-Hit"},
    {"title": "Das Beste",                         "artist": "Silbermond",            "streams": "Mitsing-Hit"},
    {"title": "An deiner Seite (Da Da Da)",        "artist": "Unheilig",              "streams": "Mitsing-Hit"},
    {"title": "Geboren um zu leben",               "artist": "Unheilig",              "streams": "Mitsing-Hit"},
    {"title": "You Let Me Walk Alone",             "artist": "Michael Schulte",       "streams": "Mitsing-Hit"},
    {"title": "Feuerwerk",                         "artist": "Wincent Weiss",         "streams": "Mitsing-Hit"},
    {"title": "Musik sein",                        "artist": "Wincent Weiss",         "streams": "Mitsing-Hit"},
    {"title": "Barfuß am Klavier",                 "artist": "Wincent Weiss",         "streams": "Mitsing-Hit"},
    {"title": "Denkmal",                           "artist": "Wir sind Helden",       "streams": "Kult-Klassiker"},
    {"title": "Nur in meinem Kopf",                "artist": "Andreas Bourani",       "streams": "Mitsing-Hit"},
    {"title": "Sowieso",                           "artist": "Peter Fox",             "streams": "Mitsing-Hit"},
    {"title": "Wir sind groß",                     "artist": "Mark Forster",          "streams": "Mitsing-Hit"},
    {"title": "Chöre",                             "artist": "Mark Forster",          "streams": "Mitsing-Hit"},
    {"title": "Flash mich",                        "artist": "Mark Forster",          "streams": "Mitsing-Hit"},
    {"title": "Cello",                             "artist": "Udo Lindenberg & Clueso", "streams": "Kult-Klassiker"},
    {"title": "Sonderzug nach Pankow",              "artist": "Udo Lindenberg",        "streams": "Kult-Klassiker"},
    {"title": "Bunte Republik Deutschland",        "artist": "Udo Lindenberg",        "streams": "Kult-Klassiker"},
    {"title": "Hoch (Itaka Milaka)",               "artist": "Tim Bendzko",           "streams": "Mitsing-Hit"},
    {"title": "Nur noch kurz die Welt retten",     "artist": "Tim Bendzko",           "streams": "Mitsing-Hit"},
]

def _fetch_party_charts():
    """Kuratierte dt. Partyhits — täglich 10 zufällige, Doppelungen zum Vortag vermieden."""
    return _daily_sample(_PARTY_HITS, 10)

# Kuratierter Pool der größten fröhlichen Volksmusik-Hits (Chris-Wunsch 05.10.2026, ersetzt die Oktoberfest-Liste):
# Volkslieder-Klassiker + Stars der volkstümlichen Musik/Neuen Volksmusik. 40 Titel = 4 Wochen, jede Woche 10 neue.
_VOLKSMUSIK_HITS = [
    {"title": "Das Wandern ist des Müllers Lust", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Im Frühtau zu Berge", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Ein Jäger aus Kurpfalz", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Hoch auf dem gelben Wagen", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Alle Vögel sind schon da", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Mein Vater war ein Wandersmann", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Auf der Heide blüht ein kleines Blümelein", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Kufsteinlied", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Im Wald und auf der Heide", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Der Mai ist gekommen", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Tiroler Holzhackerbuam", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Jetzt fahrn wir übern See", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Ein Heller und ein Batzen", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Auf einem Baum ein Kuckuck saß", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Mein Hut, der hat drei Ecken", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Wohlauf in Gottes schöne Welt", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Die Fischerin vom Bodensee", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Ein Vogel wollte Hochzeit machen", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Kein schöner Land", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Zillertaler Hochzeitsmarsch", "artist": "Volksweise", "streams": "Volkslied-Klassiker"},
    {"title": "Hulapalu", "artist": "Andreas Gabalier", "streams": "Volksmusik-Hit"},
    {"title": "I sing a Liad für di", "artist": "Andreas Gabalier", "streams": "Volksmusik-Hit"},
    {"title": "Amoi seg' ma uns wieder", "artist": "Andreas Gabalier", "streams": "Volksmusik-Hit"},
    {"title": "Sweet Little Rehlein", "artist": "Andreas Gabalier", "streams": "Volksmusik-Hit"},
    {"title": "Rock mi", "artist": "Voxxclub", "streams": "Volksmusik-Hit"},
    {"title": "Ziwui Ziwui", "artist": "Voxxclub", "streams": "Volksmusik-Hit"},
    {"title": "Donnawedda", "artist": "Voxxclub", "streams": "Volksmusik-Hit"},
    {"title": "Koa Hiatamadl", "artist": "Hubert von Goisern", "streams": "Volksmusik-Hit"},
    {"title": "Weit, weit weg", "artist": "Hubert von Goisern", "streams": "Volksmusik-Hit"},
    {"title": "Brenna tuats guat", "artist": "Hubert von Goisern", "streams": "Volksmusik-Hit"},
    {"title": "Herzilein", "artist": "Wildecker Herzbuben", "streams": "Volksmusik-Hit"},
    {"title": "Blau blüht der Enzian", "artist": "Heino", "streams": "Volksmusik-Hit"},
    {"title": "Schwarzbraun ist die Haselnuss", "artist": "Heino", "streams": "Volksmusik-Hit"},
    {"title": "Böhmischer Traum", "artist": "Ernst Mosch", "streams": "Volksmusik-Hit"},
    {"title": "Rauschende Birken", "artist": "Ernst Mosch", "streams": "Volksmusik-Hit"},
    {"title": "Auf der Vogelwiese", "artist": "Ernst Mosch", "streams": "Volksmusik-Hit"},
    {"title": "Rosamunde", "artist": "Ernst Mosch", "streams": "Volksmusik-Hit"},
    {"title": "Trompetenecho", "artist": "Slavko Avsenik", "streams": "Volksmusik-Hit"},
    {"title": "Golica", "artist": "Slavko Avsenik", "streams": "Volksmusik-Hit"},
    {"title": "Radetzky-Marsch", "artist": "Wiener Philharmoniker", "streams": "Volksmusik-Hit"},
]

def _fetch_volksmusik_charts():
    """Fröhliche Volksmusik-Hits — wöchentlich wechselnd 10 Titel (feste Mischung, 4-Wochen-Zyklus ohne Wiederholung)."""
    import random as _rnd, time as _t
    pool = _VOLKSMUSIK_HITS[:]
    _rnd.Random(20261005).shuffle(pool)
    week = int(_t.time() + 3 * 86400) // (7 * 86400)   # Wochenwechsel am Montag
    k = week % (len(pool) // 10)
    return pool[k * 10:(k + 1) * 10]

# Kuratierter Pool international bekannter Nr.-1-Hits 1980-2026 (Chris-Wunsch 24.08.2026: mehr
# Auswahl/Abwechslung bei den Hit-Vorschlägen als nur die aktuellen Streaming-Charts). Quelle:
# US Billboard Hot 100 und/oder UK Official Singles Chart #1 (die zwei am breitesten anerkannten
# "internationalen" Charts) - es gibt vor 2020 keine einzelne echte Welt-Chart, ab Billboard Global
# 200 (Start 2020) zusätzlich global verifizierbar. Ganz aktuelle 2025/26-Nr.1s fehlen bewusst, wo
# nicht mit Sicherheit verifizierbar (Wissensstand). "gender" = Geschlecht der/des federführenden
# Lead-Vocals, für die 5w/5m-Tagesauswahl.
_NO1_HITS = [
    # --- Künstlerinnen (w) ---
    {"title": "Physical",                          "artist": "Olivia Newton-John",  "streams": "US #1 · 1981", "gender": "w"},
    {"title": "Total Eclipse of the Heart",         "artist": "Bonnie Tyler",         "streams": "US/UK #1 · 1983", "gender": "w"},
    {"title": "Like a Virgin",                      "artist": "Madonna",              "streams": "US #1 · 1984", "gender": "w"},
    {"title": "Papa Don't Preach",                  "artist": "Madonna",              "streams": "US #1 · 1986", "gender": "w"},
    {"title": "Like a Prayer",                      "artist": "Madonna",              "streams": "US #1 · 1989", "gender": "w"},
    {"title": "Vogue",                               "artist": "Madonna",              "streams": "US #1 · 1990", "gender": "w"},
    {"title": "I Will Always Love You",             "artist": "Whitney Houston",      "streams": "US/UK #1 · 1992", "gender": "w"},
    {"title": "Vision of Love",                      "artist": "Mariah Carey",         "streams": "US #1 · 1990", "gender": "w"},
    {"title": "Fantasy",                             "artist": "Mariah Carey",         "streams": "US #1 · 1995", "gender": "w"},
    {"title": "Believe",                             "artist": "Cher",                 "streams": "US/UK #1 · 1998", "gender": "w"},
    {"title": "...Baby One More Time",              "artist": "Britney Spears",       "streams": "US/UK #1 · 1999", "gender": "w"},
    {"title": "Genie in a Bottle",                   "artist": "Christina Aguilera",   "streams": "US #1 · 1999", "gender": "w"},
    {"title": "Say My Name",                         "artist": "Destiny's Child",      "streams": "US #1 · 2000", "gender": "w"},
    {"title": "Irreplaceable",                       "artist": "Beyoncé",              "streams": "US #1 · 2006", "gender": "w"},
    {"title": "Single Ladies (Put a Ring on It)",    "artist": "Beyoncé",              "streams": "US #1 · 2008", "gender": "w"},
    {"title": "Umbrella",                            "artist": "Rihanna ft. Jay-Z",    "streams": "US/UK #1 · 2007", "gender": "w"},
    {"title": "We Found Love",                       "artist": "Rihanna ft. Calvin Harris", "streams": "US/UK #1 · 2011", "gender": "w"},
    {"title": "Just Dance",                          "artist": "Lady Gaga",            "streams": "US #1 · 2009", "gender": "w"},
    {"title": "Firework",                            "artist": "Katy Perry",           "streams": "US #1 · 2010", "gender": "w"},
    {"title": "Roar",                                "artist": "Katy Perry",           "streams": "US #1 · 2013", "gender": "w"},
    {"title": "Rolling in the Deep",                 "artist": "Adele",                "streams": "US #1 · 2011", "gender": "w"},
    {"title": "Someone Like You",                    "artist": "Adele",                "streams": "US/UK #1 · 2011", "gender": "w"},
    {"title": "Hello",                               "artist": "Adele",                "streams": "US/UK #1 · 2015", "gender": "w"},
    {"title": "Shake It Off",                        "artist": "Taylor Swift",         "streams": "US #1 · 2014", "gender": "w"},
    {"title": "Blank Space",                         "artist": "Taylor Swift",         "streams": "US #1 · 2014", "gender": "w"},
    {"title": "Look What You Made Me Do",            "artist": "Taylor Swift",         "streams": "US #1 · 2017", "gender": "w"},
    {"title": "Anti-Hero",                           "artist": "Taylor Swift",         "streams": "US #1 · 2022", "gender": "w"},
    {"title": "Bad Guy",                             "artist": "Billie Eilish",        "streams": "US #1 · 2019", "gender": "w"},
    {"title": "Thank U, Next",                       "artist": "Ariana Grande",        "streams": "US #1 · 2018", "gender": "w"},
    {"title": "7 Rings",                             "artist": "Ariana Grande",        "streams": "US #1 · 2019", "gender": "w"},
    {"title": "New Rules",                           "artist": "Dua Lipa",             "streams": "UK #1 · 2017", "gender": "w"},
    {"title": "Flowers",                             "artist": "Miley Cyrus",          "streams": "US #1 · 2023", "gender": "w"},
    {"title": "Wrecking Ball",                       "artist": "Miley Cyrus",          "streams": "US #1 · 2013", "gender": "w"},
    # --- Künstler (m) ---
    {"title": "Billie Jean",                         "artist": "Michael Jackson",      "streams": "US #1 · 1983", "gender": "m"},
    {"title": "Beat It",                              "artist": "Michael Jackson",      "streams": "US #1 · 1983", "gender": "m"},
    {"title": "Black or White",                       "artist": "Michael Jackson",      "streams": "US #1 · 1991", "gender": "m"},
    {"title": "Careless Whisper",                     "artist": "George Michael",       "streams": "US/UK #1 · 1985", "gender": "m"},
    {"title": "Faith",                                "artist": "George Michael",       "streams": "US #1 · 1987", "gender": "m"},
    {"title": "Every Breath You Take",                "artist": "The Police",           "streams": "US/UK #1 · 1983", "gender": "m"},
    {"title": "I Want to Know What Love Is",          "artist": "Foreigner",            "streams": "US #1 · 1985", "gender": "m"},
    {"title": "Kiss From a Rose",                     "artist": "Seal",                 "streams": "US #1 · 1995", "gender": "m"},
    {"title": "End of the Road",                      "artist": "Boyz II Men",          "streams": "US #1 · 1992", "gender": "m"},
    {"title": "I'll Make Love to You",                "artist": "Boyz II Men",          "streams": "US #1 · 1994", "gender": "m"},
    {"title": "MMMBop",                               "artist": "Hanson",               "streams": "US #1 · 1997", "gender": "m"},
    {"title": "I Want It That Way",                   "artist": "Backstreet Boys",      "streams": "UK #1 · 1999", "gender": "m"},
    {"title": "In da Club",                           "artist": "50 Cent",              "streams": "US #1 · 2003", "gender": "m"},
    {"title": "Yeah!",                                "artist": "Usher ft. Lil Jon & Ludacris", "streams": "US #1 · 2004", "gender": "m"},
    {"title": "SexyBack",                             "artist": "Justin Timberlake",    "streams": "US #1 · 2006", "gender": "m"},
    {"title": "Can't Stop the Feeling!",              "artist": "Justin Timberlake",    "streams": "US #1 · 2016", "gender": "m"},
    {"title": "Uptown Funk",                          "artist": "Mark Ronson ft. Bruno Mars", "streams": "US/UK #1 · 2015", "gender": "m"},
    {"title": "Just the Way You Are",                 "artist": "Bruno Mars",           "streams": "US #1 · 2010", "gender": "m"},
    {"title": "Grenade",                              "artist": "Bruno Mars",           "streams": "US #1 · 2011", "gender": "m"},
    {"title": "That's What I Like",                   "artist": "Bruno Mars",           "streams": "US #1 · 2017", "gender": "m"},
    {"title": "Shape of You",                         "artist": "Ed Sheeran",           "streams": "US/UK #1 · 2017", "gender": "m"},
    {"title": "Perfect",                              "artist": "Ed Sheeran",           "streams": "UK #1 · 2017", "gender": "m"},
    {"title": "Blinding Lights",                      "artist": "The Weeknd",           "streams": "US #1 · 2020", "gender": "m"},
    {"title": "Can't Feel My Face",                   "artist": "The Weeknd",           "streams": "US #1 · 2015", "gender": "m"},
    {"title": "Old Town Road",                        "artist": "Lil Nas X ft. Billy Ray Cyrus", "streams": "US #1 · 2019", "gender": "m"},
    {"title": "Sunflower",                            "artist": "Post Malone & Swae Lee", "streams": "US #1 · 2019", "gender": "m"},
    {"title": "Circles",                              "artist": "Post Malone",          "streams": "US #1 · 2019", "gender": "m"},
    {"title": "Sorry",                                "artist": "Justin Bieber",        "streams": "US #1 · 2015", "gender": "m"},
    {"title": "Love Yourself",                        "artist": "Justin Bieber",        "streams": "US #1 · 2016", "gender": "m"},
    {"title": "Peaches",                              "artist": "Justin Bieber ft. Daniel Caesar & Giveon", "streams": "US #1 · 2021", "gender": "m"},
    {"title": "Stay",                                 "artist": "The Kid LAROI & Justin Bieber", "streams": "US #1 · 2021", "gender": "m"},
    {"title": "As It Was",                            "artist": "Harry Styles",         "streams": "US/UK #1 · 2022", "gender": "m"},
    {"title": "Watermelon Sugar",                     "artist": "Harry Styles",         "streams": "US #1 · 2020", "gender": "m"},
    {"title": "Dynamite",                             "artist": "BTS",                  "streams": "US #1 · 2020", "gender": "m"},
    {"title": "Butter",                               "artist": "BTS",                  "streams": "US #1 · 2021", "gender": "m"},
    {"title": "Despacito",                            "artist": "Luis Fonsi ft. Daddy Yankee", "streams": "US #1 · 2017", "gender": "m"},
    {"title": "Rockstar",                             "artist": "Post Malone ft. 21 Savage", "streams": "US #1 · 2017", "gender": "m"},
]

def _fetch_no1_hits():
    """International bekannte Nr.-1-Hits 1980-2026 - täglich 5 Künstlerinnen + 5 Künstler
    zufällig, getrennt per Geschlecht gezogen (Chris-Wunsch), Doppelungen zum Vortag vermieden."""
    women = [s for s in _NO1_HITS if s["gender"] == "w"]
    men = [s for s in _NO1_HITS if s["gender"] == "m"]
    picks = _daily_sample(women, 5) + _daily_sample(men, 5)
    # streams-Feld enthält hier Chart+Jahr statt Streamzahlen, gender-Feld nicht ans Frontend nötig
    return [{"title": s["title"], "artist": s["artist"], "streams": s["streams"]} for s in picks]

# Suno-optimierte Style-Tags für bekannte deutsche Party/Schlager-Hits.
# Schlüssel: Titel lowercase (ohne Sonderpunktierung), Wert: fertige Suno-Tags.
_DE_SONG_STYLE_MAP = {
    "atemlos durch die nacht":           "german pop, schlager, upbeat, powerful female vocals, euro dance, arena anthem, polished production, 128bpm, catchy hook",
    "cordula grün":                      "german folk-pop, acoustic guitar, feel-good, male vocals, sing-along, upbeat, catchy chorus",
    "ein stern der deinen namen trägt":  "german schlager, emotional, acoustic guitar, male duet, anthemic chorus, feel-good",
    "wahnsinn":                          "german schlager, party pop, upbeat, male vocals, dancefloor, catchy hook, festive",
    "hey baby":                          "german party pop, eurodance, crowd sing-along, accordion, fun, dancefloor, festive",
    "anton aus tirol":                   "german party pop, folk-pop, fun, accordion, upbeat, crowd pleaser, sing-along",
    "hulapalu":                          "austrian folk rock, electric guitar, powerful male vocals, party anthem, upbeat, catchy hook",
    "das rote pferd":                    "german schlager, accordion, party pop, fun, dancefloor, oktoberfest vibe",
    "schwarz auf weiß":                  "german folk pop, volksmusik, anthemic, sing-along, brass, upbeat",
    "tage wie diese":                    "german punk rock, anthemic, crowd sing-along, electric guitar, energetic, arena anthem",
    "auf uns":                           "german pop ballad, acoustic guitar, anthemic chorus, emotional, uplifting, piano",
    "applaus applaus":                   "german indie rock, upbeat, anthemic, guitar-driven, crowd sing-along",
    "lieder":                            "german pop, emotional ballad, piano, male vocals, anthemic chorus",
    "astronaut":                         "german hip-hop pop, upbeat, catchy hook, pop production",
    "99 luftballons":                    "german new wave, synth-pop, 80s, female vocals, catchy, iconic",
    "major tom völlig losgelöst":        "german new wave, synth-pop, 80s, electronic, space theme, catchy",
    "major tom":                         "german new wave, synth-pop, 80s, electronic, space theme, catchy",
    "marmor stein und eisen bricht":     "german schlager, 60s pop, male vocals, classic, nostalgic, melodic",
    "verdammt ich lieb dich":            "german schlager rock, electric guitar, power ballad, male vocals, emotional",
    "westerland":                        "german punk rock, guitar-driven, energetic, male vocals, catchy",
    "männer":                            "german rock, rhythmic, male vocals, catchy groove, 80s pop",
    "ich war noch niemals in new york":  "german schlager, upbeat, piano, male vocals, festive, sing-along",
    "aber bitte mit sahne":              "german schlager, swing feel, male vocals, fun, festive",
    "cowboy und indianer":               "german country pop, fun, upbeat, male vocals, crowd pleaser",
    "80 millionen":                      "german pop, uplifting, piano, male vocals, anthemic, feel-good",
    "ein prosit der gemütlichkeit":      "german oompah brass band, bierzelt anthem, tuba, communal shout-along, festive, oktoberfest",
    "fliegerlied so ein schöner tag":    "german party schlager, oompah brass, upbeat, crowd sing-along, festive, bierzelt",
    "in münchen steht ein hofbräuhaus":  "bavarian folk, oompah brass band, tuba, accordion, festive sing-along, oktoberfest",
    "layla":                             "german schlager, oompah brass, catchy hook, male vocals, bierzelt anthem, festive",
    "skandal im sperrbezirk":            "german rock, bavarian rock, saxophone, energetic male vocals, party anthem, 80s",
    "bergvagabunden":                    "austrian schlager, oompah brass, accordion, male vocals, festive, mountain party anthem",
    "ein bett im kornfeld":              "german schlager, brass, male vocals, catchy chorus, festive, retro",
    "herzilein":                         "german oompah, accordion, brass band, crowd sing-along, festive, bierzelt",
    "rosamunde":                         "bavarian oompah polka, brass band, accordion, festive, communal dance beat",
    "fürstenfeld":                       "austropop, acoustic guitar, warm male vocals, nostalgic, communal sing-along, mid-tempo",
}

# Suno-optimierte Style-Tags für bekannte englische Hits.
_EN_SONG_STYLE_MAP = {
    "blinding lights":          "synth-pop, 80s retro, pulsing bassline, electronic drums, 125bpm, reverb-heavy, euphoric, male vocals",
    "as it was":                "indie pop, driving 4/4 beat, synth arpeggios, melancholic, gated reverb, male falsetto",
    "anti-hero":                "indie pop, piano-driven, synth undertones, conversational female vocals, introspective",
    "shake it off":             "pop, upbeat, brass section, 4/4 dance beat, bright female vocals, carefree, 160bpm",
    "shape of you":             "tropical pop, marimba, dancehall groove, mid-tempo, male vocals, catchy hook",
    "perfect":                  "pop ballad, acoustic guitar, strings, slow waltz, emotional, male vocals",
    "thinking out loud":        "soul pop, electric guitar, slow groove, warm male vocals, romantic",
    "levitating":               "disco pop, funky bassline, bright synths, danceable, female vocals, euphoric",
    "dont start now":           "nu-disco, funky bassline, driving beat, upbeat female vocals, catchy",
    "bad guy":                  "dark pop, bass-heavy, minimalist beat, whispery female vocals, lo-fi",
    "lovely":                   "dark pop, melancholic, sparse piano, ethereal female vocals, cinematic",
    "sunflower":                "pop hip-hop, acoustic guitar, smooth male vocals, laid-back, breezy, lo-fi",
    "circles":                  "pop, acoustic guitar, smooth male vocals, melancholic, mid-tempo",
    "someone like you":         "pop ballad, piano, powerful female vocals, stripped back, heartbreak, emotional",
    "hello":                    "pop ballad, piano, orchestral swells, powerful female vocals, dramatic",
    "uptown funk":              "funk, brass section, punchy drums, energetic male vocals, 115bpm, groovy",
    "just the way you are":     "pop r&b, piano, acoustic guitar, warm, smooth male vocals, feel-good",
    "a sky full of stars":      "dance pop, euphoric, four-on-the-floor, big drop, synthesizer, male vocals",
    "yellow":                   "britpop, acoustic guitar, emotional, male vocals, anthemic chorus, bittersweet",
    "the scientist":            "britpop, piano, acoustic guitar, melancholic, male vocals, slow, heartfelt",
    "stay":                     "pop r&b, smooth piano, male vocals, mid-tempo, emotional",
    "watermelon sugar":         "retro pop, 70s groove, electric guitar, funk, bright male vocals, summery",
    "peaches":                  "r&b pop, laid-back groove, smooth male vocals, bass-driven, summery",
    "7 rings":                  "trap pop, 808 bass, female vocals, luxurious, catchy hook, hip-hop beat",
    "thank u next":             "pop, light trap beat, breathy female vocals, confessional, upbeat",
    "love story":               "country pop, acoustic guitar, strings, female vocals, romantic, uptempo",
    "diamonds":                 "pop, airy female vocals, electronic production, empowering, mid-tempo",
    "umbrella":                 "pop r&b, danceable, punchy beat, female vocals, catchy hook",
    "happy":                    "funk pop, upbeat, handclaps, piano, bright male vocals, feel-good, 160bpm",
    "rolling in the deep":      "soul pop, driving drums, acoustic guitar, powerful female vocals, anthemic, 105bpm",
    "someone you loved":        "pop ballad, piano, emotional male vocals, heartbreak, minimalist",
    "before you go":            "pop ballad, piano, emotional male vocals, powerful chorus, uplifting",
    "drivers license":          "pop ballad, piano, slow build, vulnerable female vocals, cinematic, heartbreak",
    "good 4 u":                 "pop punk, electric guitar, energetic, female vocals, 166bpm, punchy drums",
    "butter":                   "dance pop, brass stabs, funky beat, smooth male group vocals, upbeat, catchy",
    "dynamite":                 "disco pop, upbeat, bass, bright synths, male group vocals, feel-good",
    "heat waves":               "indie pop, dreamy guitar, lo-fi warmth, male vocals, bittersweet, slow build",
    "stay with me":             "soul pop, gospel choir, piano, powerful male vocals, heartfelt, mid-tempo",
    "shallow":                  "country pop rock, acoustic guitar, duet, emotional build, powerful vocals, cinematic",
    "memories":                 "pop, acoustic guitar, piano, nostalgic, male vocals, emotional, slow",
    "dance monkey":             "pop, punchy synth bass, quirky beat, female vocals, 98bpm, catchy hook",
    "believer":                 "arena rock, powerful drums, guitar riffs, anthemic, male vocals, aggressive build",
    "thunder":                  "pop rock, electronic elements, punchy beat, male vocals, anthemic, energetic",
    "sucker":                   "pop rock, guitar-driven, upbeat, male group vocals, fun, 138bpm",
    "country roads":            "folk rock, acoustic guitar, warm male vocals, communal sing-along, anthemic, nostalgic, bierzelt cover",
    "sweet caroline":           "pop rock, brass stabs, communal sing-along, warm male vocals, anthemic, feel-good",
    "angels":                   "pop ballad, piano-driven, building strings, emotional male vocals, anthemic sing-along",
}

def _fetch_kworb_alltime(pick=10):
    """Top 100 meistgestreamte Songs aller Zeiten via kworb.net — täglich 10 zufällige, keine Vortags-Doppelungen."""
    import urllib.request as _ur2, re as _re2
    req = _ur2.Request("https://kworb.net/spotify/songs.html", headers={"User-Agent": "Mozilla/5.0 BollaMC/1.0"})
    try:
        html = _ur2.urlopen(req, timeout=12).read().decode("utf-8", "ignore")
        rows = _re2.findall(r'<tr[^>]*>(.*?)</tr>', html, _re2.DOTALL)
        pool = []
        for row in rows[1:]:
            cells = _re2.findall(r'<td[^>]*>(.*?)</td>', row, _re2.DOTALL)
            cells = [_re2.sub(r'<[^>]+>', '', c).strip() for c in cells]
            if len(cells) >= 2 and cells[0]:
                combined = cells[0]
                if ' - ' in combined:
                    artist, title = combined.split(' - ', 1)
                else:
                    artist, title = '', combined
                try:
                    streams_raw = int(cells[1].replace(',', '').replace('.', ''))
                    streams = f"{streams_raw/1_000_000_000:.1f} Mrd."
                except Exception:
                    streams = cells[1] if len(cells) > 1 else ''
                pool.append({"title": title.strip(), "artist": artist.strip(), "streams": streams})
            if len(pool) >= 100:
                break
        return _daily_sample(pool, pick) if len(pool) >= pick else pool
    except Exception as e:
        return [{"error": str(e)}]

def _fetch_itunes_genre(genre_id, country="us", limit=10):
    """Echte, aktuelle genre-gefilterte Streaming-Charts via Apple/iTunes RSS (kein API-Key nötig).
    genre 17 = Dance, 14 = Pop, 7 = Electronic. Für den Release-/Veröffentlichungs-Modus."""
    import urllib.request as _ur2, json as _json2
    url = f"https://itunes.apple.com/{country}/rss/topsongs/limit={limit}/genre={genre_id}/json"
    req = _ur2.Request(url, headers={"User-Agent": "Mozilla/5.0 BollaMC/1.0"})
    try:
        data = _json2.loads(_ur2.urlopen(req, timeout=12).read().decode("utf-8", "ignore"))
        entries = data.get("feed", {}).get("entry", [])
        results = []
        for e in entries:
            title = e.get("im:name", {}).get("label", "").strip()
            artist = e.get("im:artist", {}).get("label", "").strip()
            if title:
                results.append({"title": title, "artist": artist, "streams": "Dance-Charts 🍎"})
            if len(results) >= limit:
                break
        return results
    except Exception as e:
        return [{"error": str(e)}]

# Kuratierte Liste "Die 50 bekanntesten One-Hit-Wonder" (Chris' Word-Liste vom 25.09.2026,
# Top_50_One-Hit-Wonder_Deutschland.docx) — anders als die anderen Pools NICHT täglich
# gesampelt, sondern alle 50 komplett angezeigt (Chris-Wunsch 29.09.2026).
_TOP50_OHW = [
    {"title": "Telstar", "artist": "The Tornados", "streams": "1962 · One-Hit-Wonder"},
    {"title": "San Francisco", "artist": "Scott McKenzie", "streams": "1967 · One-Hit-Wonder"},
    {"title": "In the Year 2525", "artist": "Zager and Evans", "streams": "1969 · One-Hit-Wonder"},
    {"title": "Spirit in the Sky", "artist": "Norman Greenbaum", "streams": "1970 · One-Hit-Wonder"},
    {"title": "Hooked on a Feeling", "artist": "Blue Swede", "streams": "1974 · One-Hit-Wonder"},
    {"title": "Disco Duck", "artist": "Rick Dees", "streams": "1976 · One-Hit-Wonder"},
    {"title": "Ça plane pour moi", "artist": "Plastic Bertrand", "streams": "1977 · One-Hit-Wonder"},
    {"title": "Magic Fly", "artist": "Space", "streams": "1977 · One-Hit-Wonder"},
    {"title": "Black Betty", "artist": "Ram Jam", "streams": "1977 · One-Hit-Wonder"},
    {"title": "Porque te vas", "artist": "Jeanette", "streams": "1977 · One-Hit-Wonder"},
    {"title": "Ring My Bell", "artist": "Anita Ward", "streams": "1979 · One-Hit-Wonder"},
    {"title": "Video Killed the Radio Star", "artist": "The Buggles", "streams": "1979 · One-Hit-Wonder"},
    {"title": "Funkytown", "artist": "Lipps, Inc.", "streams": "1979 · One-Hit-Wonder"},
    {"title": "Das Lied von Manuel", "artist": "Pony", "streams": "1979 · One-Hit-Wonder"},
    {"title": "My Sharona", "artist": "The Knack", "streams": "1979 · One-Hit-Wonder"},
    {"title": "Eisbär", "artist": "Grauzone", "streams": "1981 · One-Hit-Wonder"},
    {"title": "Der Knutschfleck", "artist": "Ixi", "streams": "1983 · One-Hit-Wonder"},
    {"title": "Die Sennerin vom Königsee", "artist": "Kiz", "streams": "1983 · One-Hit-Wonder"},
    {"title": "One Night in Bangkok", "artist": "Murray Head", "streams": "1984 · One-Hit-Wonder"},
    {"title": "Comanchero", "artist": "Raggio di Luna", "streams": "1985 · One-Hit-Wonder"},
    {"title": "St. Elmo's Fire", "artist": "John Parr", "streams": "1985 · One-Hit-Wonder"},
    {"title": "Resi, i hol di mit mei'm Traktor ab", "artist": "Wolfgang Fierek", "streams": "1986 · One-Hit-Wonder"},
    {"title": "My Favourite Waste of Time", "artist": "Owen Paul", "streams": "1986 · One-Hit-Wonder"},
    {"title": "J'aime la vie", "artist": "Sandra Kim", "streams": "1986 · One-Hit-Wonder"},
    {"title": "Ich liebe dich", "artist": "Clowns & Helden", "streams": "1987 · One-Hit-Wonder"},
    {"title": "Voyage, voyage", "artist": "Desireless", "streams": "1987 · One-Hit-Wonder"},
    {"title": "Lean on Me", "artist": "Club Nouveau", "streams": "1987 · One-Hit-Wonder"},
    {"title": "Pump Up the Volume", "artist": "M/A/R/R/S", "streams": "1987 · One-Hit-Wonder"},
    {"title": "Go for Gold", "artist": "The Winners", "streams": "1988 · One-Hit-Wonder"},
    {"title": "Pump ab das Bier", "artist": "Werner Wichtig", "streams": "1990 · One-Hit-Wonder"},
    {"title": "Beinhart", "artist": "Torfrock", "streams": "1990 · One-Hit-Wonder"},
    {"title": "Baby Got Back", "artist": "Sir Mix-a-Lot", "streams": "1992 · One-Hit-Wonder"},
    {"title": "Doop", "artist": "Doop", "streams": "1994 · One-Hit-Wonder"},
    {"title": "Alice, Who the X Is Alice?", "artist": "Gompie", "streams": "1995 · One-Hit-Wonder"},
    {"title": "Macarena", "artist": "Los del Río", "streams": "1996 · One-Hit-Wonder"},
    {"title": "Freed from Desire", "artist": "Gala", "streams": "1997 · One-Hit-Wonder"},
    {"title": "Tic, Tic Tac", "artist": "Chili & Carrapicho", "streams": "1997 · One-Hit-Wonder"},
    {"title": "Big Big World", "artist": "Emilia", "streams": "1998 · One-Hit-Wonder"},
    {"title": "Mambo No. 5", "artist": "Lou Bega", "streams": "1999 · One-Hit-Wonder"},
    {"title": "Flat Beat", "artist": "Mr Oizo", "streams": "1999 · One-Hit-Wonder"},
    {"title": "The Ketchup Song", "artist": "Las Ketchup", "streams": "2002 · One-Hit-Wonder"},
    {"title": "Dragostea din tei", "artist": "Haiducii", "streams": "2004 · One-Hit-Wonder"},
    {"title": "Kleiner Hai", "artist": "Alemuel", "streams": "2008 · One-Hit-Wonder"},
    {"title": "Stereo Love", "artist": "Edward Maya & Vika Jigulina", "streams": "2010 · One-Hit-Wonder"},
    {"title": "Somebody That I Used to Know", "artist": "Gotye feat. Kimbra", "streams": "2011 · One-Hit-Wonder"},
    {"title": "Gangnam Style", "artist": "Psy", "streams": "2012 · One-Hit-Wonder"},
    {"title": "Harlem Shake", "artist": "Baauer", "streams": "2013 · One-Hit-Wonder"},
    {"title": "The Fox", "artist": "Ylvis", "streams": "2013 · One-Hit-Wonder"},
    {"title": "I'm an Albatraoz", "artist": "AronChupa", "streams": "2014 · One-Hit-Wonder"},
    {"title": "Wellerman", "artist": "Nathan Evans", "streams": "2021 · One-Hit-Wonder"},
]

def _fetch_top50_ohw():
    """Alle 50 One-Hit-Wonder komplett zurückgeben (kein Daily-Sample — Chris will die volle Liste anspielbar)."""
    return _TOP50_OHW

def get_charts():
    """Streaming Charts: DE + Global (Spotify via kworb) + Party (Schlager) + Volksmusik (wöchentlich) + Top-50-One-Hit-Wonder + Overall Alltime + No.1-Hits 1980-2026."""
    import time as _time
    now = _time.time()
    if _charts_cache["data"] and now - _charts_cache["ts"] < CHARTS_TTL:
        return _charts_cache["data"]
    de = _fetch_kworb("de_daily")
    gl = _fetch_kworb("global_daily")
    party = _fetch_party_charts()
    volksmusik = _fetch_volksmusik_charts()
    dance = _fetch_top50_ohw()   # Top 50 One-Hit-Wonder (ersetzt die frühere Apple-Dance-Chart-Kachel)
    overall = _fetch_kworb_alltime()
    no1 = _fetch_no1_hits()
    result = {"de": de, "global": gl, "party": party, "volksmusik": volksmusik, "dance": dance,
              "overall": overall, "no1": no1}
    _charts_cache["data"] = result
    _charts_cache["ts"] = now
    return result


def get_chargers(lat: float, lon: float, radius: int = 12000):
    """Ladesäulen via OpenStreetMap Overpass API."""
    import urllib.request as _ureq, urllib.parse as _uparse, math
    query = (f'[out:json][timeout:20];'
             f'node["amenity"="charging_station"](around:{radius},{lat},{lon});'
             f'out body;')
    url = 'https://overpass-api.de/api/interpreter'
    req = _ureq.Request(url, data=_uparse.urlencode({'data': query}).encode(),
                        headers={'User-Agent': 'BollaMC/1.0', 'Accept': 'application/json'})
    try:
        with _ureq.urlopen(req, timeout=22) as resp:
            data = json.loads(resp.read().decode())
    except Exception as e:
        return {"error": str(e), "stations": []}

    TIER_MAP = [
        (['enbw'], 1, '✅ ~46 ct/kWh', '#34c759'),
        (['aral','pulse','total energies','avia'], 2, '🟡 ~55 ct/kWh', '#ff9500'),
    ]

    def tier(op):
        op_l = (op or '').lower()
        for names, t, label, color in TIER_MAP:
            if any(n in op_l for n in names):
                return t, label, color
        return 3, '⚠️ variabel', '#8e8e93'

    def dist_km(a_lat, a_lon):
        dlat = math.radians(a_lat - lat)
        dlon = math.radians(a_lon - lon)
        a = math.sin(dlat/2)**2 + math.cos(math.radians(lat))*math.cos(math.radians(a_lat))*math.sin(dlon/2)**2
        return 6371 * 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))

    stations = []
    for el in data.get('elements', []):
        tags = el.get('tags', {})
        op = tags.get('operator') or tags.get('brand') or tags.get('name') or 'Unbekannt'
        name = tags.get('name') or op
        addr = ' '.join(filter(None, [tags.get('addr:street',''), tags.get('addr:housenumber',''), tags.get('addr:city','')]))
        kw_raw = tags.get('maxpower:ev') or tags.get('socket:type2_combo:output') or tags.get('socket:chademo:output') or ''
        try: kw = int(float(str(kw_raw).replace(' kW','').replace('kW','').strip()))
        except: kw = 0
        t, tlabel, tcolor = tier(op)
        stations.append({
            'name': name, 'operator': op, 'addr': addr.strip(),
            'lat': el['lat'], 'lon': el['lon'],
            'dist': round(dist_km(el['lat'], el['lon']), 2),
            'kw': kw, 'capacity': int(tags.get('capacity', 0) or 0),
            'tier': t, 'tier_label': tlabel, 'tier_color': tcolor,
            'maps': f"https://maps.google.com/?q={el['lat']},{el['lon']}"
        })
    stations.sort(key=lambda s: (s['tier'], s['dist']))
    return {"stations": stations, "count": len(stations)}


# ── Ladeplaner: Ladesäulen ENTLANG einer Route ───────────────────────────────
# Chris will keine "in der Nähe"-Liste, sondern: Ziel/Route eingeben → alle Säulen
# entlang des Fahrwegs, EnBW-Familie in einer Liste, Aral Pulse getrennt.
_LADEN_HOME = (53.6959, 9.9963)   # Buchenweg 67a, Norderstedt — Default-Start

# Vertraute Kosenamen, die vom echten Outlook-Vornamen abweichen (Steffi statt Stephanie etc.).
_LADEN_NICKNAMES = {"steffi": "stephanie", "reni": "renate", "anne": "ann-kristin"}
_LADEN_FAMILY_CACHE = {"ts": 0, "map": {}}

def _laden_family_addresses():
    """Exakter Outlook-Anzeigename → Adresse (homeAddress bevorzugt, sonst businessAddress). Cache 30 Min."""
    import time as _t
    if _t.time() - _LADEN_FAMILY_CACHE["ts"] < 1800 and _LADEN_FAMILY_CACHE["map"]:
        return _LADEN_FAMILY_CACHE["map"]
    result = {}
    try:
        url = "https://graph.microsoft.com/v1.0/me/contacts?$select=displayName,homeAddress,businessAddress&$top=200"
        while url:
            data = graph_get(url.replace("https://graph.microsoft.com/v1.0", ""))
            if not data:
                break
            for c in data.get("value", []):
                name = (c.get("displayName") or "").strip()
                if not name:
                    continue
                addr = c.get("homeAddress") or {}
                if not (addr.get("street") or addr.get("city")):
                    addr = c.get("businessAddress") or {}
                street = (addr.get("street") or "").strip()
                city = (addr.get("city") or "").strip()
                if not city:
                    continue
                result[name] = ", ".join(filter(None, [street, city]))
            url = data.get("@odata.nextLink")
    except Exception:
        pass
    if result:
        _LADEN_FAMILY_CACHE["map"] = result
        _LADEN_FAMILY_CACHE["ts"] = _t.time()
    return result or _LADEN_FAMILY_CACHE["map"]

def _laden_resolve_target(text):
    """Kontaktname → Adresse aus ALLEN Outlook-Kontakten, sonst unverändert.
    Ein Wort = Vorname (z.B. 'Steffi'). Zwei Wörter, zweites ein Einzelbuchstabe
    (z.B. 'Steffi G') = Vorname + Nachname-Anfangsbuchstabe, zur Unterscheidung
    bei mehreren Kontakten mit gleichem Vornamen (z.B. Tochter Steffi Garschagen
    vs. ein x-beliebiger anderer Kontakt "Steffi Weiß" — genau diese Verwechslung
    ist beim ersten Test am 03.08.2026 passiert, deshalb bei Mehrdeutigkeit lieber
    GAR NICHT auflösen als raten).
    Rückgabe: (adresse_für_geocoding, anzeige_name)."""
    t = (text or "").strip()
    if not t:
        return t, t
    tokens = t.split()
    last_initial = None
    if len(tokens) == 1 and not any(ch.isdigit() for ch in t) and "," not in t:
        first = tokens[0]
    elif len(tokens) == 2 and len(tokens[1].rstrip(".")) == 1 and tokens[1].rstrip(".").isalpha():
        first, last_initial = tokens[0], tokens[1].rstrip(".").lower()
    else:
        return t, t   # sieht schon nach Adresse/Ort aus, nicht anfassen
    first_key = _LADEN_NICKNAMES.get(first.lower(), first.lower())
    matches = []
    for name, addr in _laden_family_addresses().items():
        parts = name.split()
        if not parts or parts[0].lower() != first_key:
            continue
        if last_initial and not (len(parts) > 1 and parts[-1].lower().startswith(last_initial)):
            continue
        matches.append((name, addr))
    if len(matches) == 1:
        addr = matches[0][1]
        return addr, f"{first} ({addr})"
    return t, t   # kein oder mehrdeutiger Treffer → unverändert; Nominatim scheitert dann sichtbar

def _laden_hav(a_lat, a_lon, b_lat, b_lon):
    import math
    dlat = math.radians(b_lat - a_lat); dlon = math.radians(b_lon - a_lon)
    x = math.sin(dlat/2)**2 + math.cos(math.radians(a_lat))*math.cos(math.radians(b_lat))*math.sin(dlon/2)**2
    return 6371 * 2 * math.atan2(math.sqrt(x), math.sqrt(1-x))

# Von diesem Netz aus ist NUR overpass-api.de erreichbar; kumi/private.coffee laufen in Timeouts
# und würden jede fehlgeschlagene Abschnitts-Query um 2×35 s verzögern → daher raus.
_OVERPASS_MIRRORS = [
    "https://overpass-api.de/api/interpreter",
]

def _num(v):
    """Erste ganze Zahl aus einem OSM-Tag ziehen ('150 kW' → 150, '22.0' → 22). 0 wenn keine."""
    import re
    m = re.search(r'\d+', str(v if v is not None else ''))
    return int(m.group()) if m else 0

def _overpass(query, timeout=35, start_mirror=0):
    """Overpass-Abfrage. Primär overpass-api.de mit Backoff-Retry (gegen 429/Überlast),
    dann die Notnagel-Mirrors je einmal. Raise bei totalem Fehlschlag."""
    import urllib.request as _ureq, urllib.parse as _uparse, time as _t
    data = _uparse.urlencode({'data': query}).encode()
    prim = _OVERPASS_MIRRORS[0]
    # (URL, Wartezeit VOR diesem Versuch) — primär bis zu 3× mit wachsendem Backoff
    plan = [(prim, 0), (prim, 2.0), (prim, 4.0)] + [(m, 0) for m in _OVERPASS_MIRRORS[1:]]
    last = None
    for url, backoff in plan:
        if backoff:
            _t.sleep(backoff)
        try:
            req = _ureq.Request(url, data=data,
                                headers={'User-Agent': 'BollaMC/1.0 (chrismandel13@gmail.com)', 'Accept': 'application/json'})
            with _ureq.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except Exception as e:
            last = e
            continue
    raise last if last else RuntimeError("Overpass nicht erreichbar")

def _laden_route_geometry(lat1, lon1, lat2, lon2):
    """OSRM: volle Route-Geometrie (Liste [lat,lon]) + Gesamt-km + Dauer-min. None bei Fehler."""
    import urllib.request
    try:
        url = (f"http://router.project-osrm.org/route/v1/driving/"
               f"{lon1},{lat1};{lon2},{lat2}?overview=full&geometries=geojson")
        j = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=_REISE_UA), timeout=25).read())
        if j.get("code") == "Ok" and j.get("routes"):
            rt = j["routes"][0]
            coords = [(c[1], c[0]) for c in rt["geometry"]["coordinates"]]   # geojson = lon,lat
            return coords, round(rt["distance"]/1000, 1), round(rt["duration"]/60)
    except Exception:
        pass
    return None

def get_chargers_route(ziel, start_lat=None, start_lon=None, start=None, corridor_m=2000):
    """Ladesäulen entlang der Fahrroute Start→Ziel.
    Rückgabe: gruppiert in enbw / aral / sonstige, je Station mit km-Position auf der Route."""
    # Start bestimmen: explizite Koordinaten > Ortsname > Zuhause
    if start_lat is not None and start_lon is not None:
        s = (float(start_lat), float(start_lon)); start_name = "Aktueller Standort"
    elif start:
        start_addr, start_name = _laden_resolve_target(start)
        g = _reise_geocode(start_addr)
        if not g:
            return {"error": f"Start „{start}“ nicht gefunden.", "enbw": [], "aral": [], "sonstige": []}
        s = g
    else:
        s = _LADEN_HOME; start_name = "Norderstedt (Zuhause)"

    ziel_addr, ziel_name = _laden_resolve_target(ziel)
    zc = _reise_geocode(ziel_addr)
    if not zc:
        return {"error": f"Ziel „{ziel}“ nicht gefunden.", "enbw": [], "aral": [], "sonstige": []}

    geo = _laden_route_geometry(s[0], s[1], zc[0], zc[1])
    if not geo:
        return {"error": "Route konnte nicht berechnet werden (OSRM nicht erreichbar).", "enbw": [], "aral": [], "sonstige": []}
    coords, dist_km, dauer_min = geo

    # Dichte Polyline (~ alle 2.5 km) für exakte Projektion Station→Route
    dec = [coords[0]]; cum = [0.0]; prev = coords[0]; running = 0.0; since = 0.0
    for c in coords[1:]:
        d = _laden_hav(prev[0], prev[1], c[0], c[1]); running += d; since += d; prev = c
        if since >= 2.5:
            dec.append(c); cum.append(running); since = 0.0
    if dec[-1] != coords[-1]:
        dec.append(coords[-1]); cum.append(running)

    # Route in ~150-km-Abschnitte zerlegen; je Abschnitt EINE leichte Overpass-Query
    # (Stützpunkte nur ~ alle 3 km — der "around"-Linestring folgt den Verbindungssegmenten).
    CHUNK_KM = 180.0
    chunks = []
    cur = [dec[0]]; chunk_start = 0.0; last_km = 0.0
    for i in range(1, len(dec)):
        if cum[i] - last_km >= 3.0 or i == len(dec) - 1:
            cur.append(dec[i]); last_km = cum[i]
        if cum[i] - chunk_start >= CHUNK_KM:
            chunks.append(cur); cur = [dec[i]]; chunk_start = cum[i]
    if len(cur) >= 2:
        chunks.append(cur)
    chunks = chunks[:12]   # Deckel (~1800 km)

    import time as _t
    elements = []; seen_ids = set(); errs = 0
    for ci, pts in enumerate(chunks):
        line = ",".join(f"{la},{lo}" for la, lo in pts)
        query = (f'[out:json][timeout:30];'
                 f'node["amenity"="charging_station"](around:{int(corridor_m)},{line});'
                 f'out body;')
        try:
            data = _overpass(query, timeout=35, start_mirror=ci)
            for el in data.get('elements', []):
                if el.get('id') in seen_ids:
                    continue
                seen_ids.add(el.get('id')); elements.append(el)
        except Exception:
            errs += 1
        if ci < len(chunks) - 1:
            _t.sleep(0.3)
    if not elements and errs:
        return {"error": "Ladesäulen-Suche gerade überlastet — bitte in ein paar Sekunden nochmal.", "enbw": [], "aral": [], "sonstige": []}
    data = {"elements": elements}

    TIER_MAP = [
        (['enbw'], 1, '✅ EnBW · ~46 ct/kWh', '#34c759'),
        (['aral', 'pulse', 'bp '], 2, '🟡 Aral Pulse · ~55 ct/kWh', '#ff9500'),
    ]
    def tier(op):
        o = (op or '').lower()
        for names, t, label, color in TIER_MAP:
            if any(n in o for n in names):
                return t, label, color
        return 3, '⚙️ Sonstige Anbieter', '#8e8e93'

    import math
    def _pt_seg(plat, plon, alat, alon, blat, blon):
        """Abstand (m) Punkt→Strecke A-B + Fraktion t entlang A-B (equirect. Näherung)."""
        latref = math.radians(plat)
        def xy(la, lo):
            return (math.radians(lo - plon) * math.cos(latref) * 6371000.0,
                    math.radians(la - plat) * 6371000.0)
        ax, ay = xy(alat, alon); bx, by = xy(blat, blon)
        dx, dy = bx - ax, by - ay
        seg2 = dx*dx + dy*dy
        t = 0.0 if seg2 == 0 else max(0.0, min(1.0, -(ax*dx + ay*dy) / seg2))
        cx, cy = ax + t*dx, ay + t*dy
        return math.hypot(cx, cy), t

    seen = set(); rows = []
    for el in data.get('elements', []):
        tags = el.get('tags', {})
        op = tags.get('operator') or tags.get('brand') or tags.get('network') or tags.get('name') or 'Unbekannt'
        name = tags.get('name') or op
        la, lo = el['lat'], el['lon']
        key = (round(la, 4), round(lo, 4), (name or '').lower()[:20])
        if key in seen:
            continue
        seen.add(key)
        # nächste Strecke der Polyline → exakter Korridorabstand + km-Position auf Route
        best_d, best_km = 1e12, 0.0
        for i in range(len(dec) - 1):
            d_m, t = _pt_seg(la, lo, dec[i][0], dec[i][1], dec[i+1][0], dec[i+1][1])
            if d_m < best_d:
                best_d = d_m
                best_km = cum[i] + t * (cum[i+1] - cum[i])
        if best_d > corridor_m * 1.3:
            continue
        addr = ' '.join(filter(None, [tags.get('addr:street',''), tags.get('addr:housenumber',''), tags.get('addr:city','')]))
        kw = _num(tags.get('maxpower:ev') or tags.get('charge') or tags.get('socket:type2_combo:output') or tags.get('socket:chademo:output'))
        t, tlabel, tcolor = tier(op)
        rows.append({
            'name': name, 'operator': op, 'addr': addr.strip(),
            'lat': la, 'lon': lo, 'kw': kw,
            'capacity': _num(tags.get('capacity')),
            'route_km': round(best_km, 1),           # km ab Start entlang der Route
            'detour_m': round(best_d),               # Abstand zum Fahrweg (m)
            'tier': t, 'tier_label': tlabel, 'tier_color': tcolor,
            'maps': f"https://maps.google.com/?q={la},{lo}",
        })

    rows.sort(key=lambda r: r['route_km'])
    return {
        "start": start_name, "ziel": ziel_name,
        "dist_km": dist_km, "dauer_min": dauer_min,
        "route": [[round(la, 5), round(lo, 5)] for la, lo in dec],   # dezimierte Linie fürs Karten-Zeichnen
        "enbw":     [r for r in rows if r['tier'] == 1],
        "aral":     [r for r in rows if r['tier'] == 2],
        "sonstige": [r for r in rows if r['tier'] == 3][:40],   # Rest ist meist Straßen-Lader, nicht routenrelevant
        "count": len(rows),
    }

def get_birthdays():
    """Nächste Geburtstage aus Outlook-Kontakten."""
    from datetime import datetime
    import urllib.request
    token = get_token()
    if not token:
        return []
    
    today = datetime.now()
    contacts = []
    url = "https://graph.microsoft.com/v1.0/me/contacts?$select=displayName,birthday&$top=200"
    
    while url:
        data = graph_get(url.replace("https://graph.microsoft.com/v1.0", ""))
        if not data:
            break
        for c in data.get("value", []):
            bd = c.get("birthday")
            if not bd:
                continue
            try:
                dt = datetime.fromisoformat(bd[:10])
                next_bd = dt.replace(year=today.year)
                if next_bd.date() < today.date():
                    next_bd = next_bd.replace(year=today.year + 1)
                days_until = (next_bd.date() - today.date()).days
                birth_year = dt.year
                age = None if birth_year < 1900 else next_bd.year - birth_year
                contacts.append({
                    "days": days_until,
                    "name": c["displayName"],
                    "date": dt.strftime("%d.%m."),
                    "age": age,
                    "today": days_until == 0
                })
            except:
                pass
        url = data.get("@odata.nextLink")
    
    # Duplikate entfernen: gleiche Namen-Tokens + gleicher Geburtstag = Duplikat
    seen = set()
    unique = []
    for c in sorted(contacts, key=lambda x: x["days"]):
        # Name in Tokens aufteilen, sortieren und als Key nutzen
        name_tokens = frozenset(c["name"].lower().split())
        key = (name_tokens, c["date"])
        if key not in seen:
            seen.add(key)
            unique.append(c)
    
    return unique[:10]  # Nächste 10


def get_photo_of_day():
    """Holt ein zufälliges Foto aus OneDrive-Reiseordnern."""
    import random
    from datetime import date

    REISE_ORDNER = [
        "Ägypten 99", "Andalusien 2008", "Berlin", "Bormio 2001",
        "Côte d'Azur", "Damüls 2026", "Dänemark 2021", "Florida 2005",
        "Grindelwald 2000", "Harz 2024", "Hong Kong 1999", "Ischgl 2022",
        "Italien 2014", "Kreta 2012", "Kreuzfahrt 2025", "Kroatien 2018",
        "Malediven 2000", "Mallorca 2015", "New York 2000", "Norwegen 2005",
        "Norwegen 2007", "Paris 2002", "Prag 2015", "Rhodos 2020",
        "Sizilien 2013", "Sölden 2023", "Sylt 2012", "Thailand 2022",
        "Teneriffa 2011", "Venedig 2002", "Wien 2003", "Zillertal 2024",
        "Schladming 2024", "USA 2019", "Natur"
    ]

    # Täglich gleicher Ordner (per Datum-Seed)
    random.seed(date.today().toordinal())
    ordner = random.choice(REISE_ORDNER)

    try:
        # Fotos im Ordner holen (Leerzeichen URL-encoden)
        import urllib.parse
        ordner_enc = urllib.parse.quote(ordner)
        data = graph_get(f"/me/drive/root:/{ordner_enc}:/children?$select=name,id,file&$top=100")
        if not data:
            return None

        fotos = [
            item for item in data.get("value", [])
            if "file" in item and item["file"].get("mimeType", "").startswith("image")
        ]
        if not fotos:
            return None

        # 3 verschiedene zufällige Fotos
        auswahl = random.sample(fotos, min(3, len(fotos)))
        results = []
        for foto in auswahl:
            thumb = graph_get(f"/me/drive/items/{foto['id']}/thumbnails/0/large")
            if thumb and "url" in thumb:
                results.append({"url": thumb["url"], "name": foto["name"]})

        if not results:
            return None

        return {
            "photos": results,
            "album": ordner,
            "total_photos": len(fotos)
        }
    except Exception as e:
        print(f"Foto des Tages Fehler: {e}")
        return None


def get_recipe_of_day():
    """Generiert täglich ein deutsches Rezept via Claude + Bild via Gemini. Tages-Cache."""
    import subprocess
    from datetime import date

    today = date.today().isoformat()
    cache_file = os.path.join(WORKSPACE, f"cache/recipe_{today}.json")

    if os.path.exists(cache_file):
        with open(cache_file) as f:
            cached = json.load(f)
        # Cache ungültig wenn kein Bild vorhanden (z.B. API war beim ersten Aufruf noch nicht bereit)
        if cached.get('bild'):
            return cached
        os.remove(cache_file)

    # Letzte Rezepttitel sammeln um Wiederholungen zu vermeiden
    recent_titles = []
    cache_dir = os.path.join(WORKSPACE, "cache")
    for fname in sorted(os.listdir(cache_dir), reverse=True):
        if fname.startswith("recipe_") and fname.endswith(".json") and fname != f"recipe_{today}.json":
            try:
                with open(os.path.join(cache_dir, fname)) as rf:
                    t = json.load(rf).get("titel", "")
                if t:
                    recent_titles.append(t)
                if len(recent_titles) >= 14:
                    break
            except Exception:
                pass

    avoid_hint = ""
    if recent_titles:
        avoid_hint = (f" Diese Gerichte hatten wir zuletzt — bitte etwas anderes wählen: "
                      f"{', '.join(recent_titles)}.")

    prompt = (
        f"Heute ist {today}. Generiere ein leckeres Tagesrezept (deutsch oder international)."
        f"{avoid_hint} "
        "Antworte NUR als reines JSON ohne Markdown:\n"
        '{"titel":"Rezeptname","beschreibung":"1 Satz was das Gericht ist","'
        'zutaten":["2 Eier","100g Mehl"],"anweisungen":["Schritt 1","Schritt 2"],'
        '"bildprompt":"food photography prompt auf Englisch, appetitlich, weißer Hintergrund"}'
    )
    try:
        result = subprocess.run(
            ["claude", "-p", prompt],
            capture_output=True, text=True, timeout=60
        )
        text = result.stdout.strip()
        if "```" in text:
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
        data = json.loads(text.strip())
    except Exception as e:
        print(f"Rezept Claude-Fehler: {e}")
        return {"titel": "Pasta al Pomodoro", "beschreibung": "Klassische Tomatensauce mit frischem Basilikum.",
                "zutaten": ["400g Spaghetti", "800g Tomaten", "3 Knoblauchzehen", "Basilikum", "Olivenöl", "Salz"],
                "anweisungen": ["Spaghetti al dente kochen.", "Knoblauch in Öl anschwitzen.", "Tomaten dazugeben, 15 Min köcheln.", "Mit Basilikum und Salz abschmecken.", "Mit Pasta servieren."],
                "bildprompt": "spaghetti pomodoro, food photography, white background, appetizing"}

    bild_b64 = None
    try:
        bildprompt = data.get("bildprompt", f"appetizing {data.get('titel','food')} dish, food photography")
        # Cloudflare flux-1-schnell (praktisch kostenlos); Gemini/MAI sind zu teuer fürs Tagesrezept
        img_b64, err = cf_workers_ai_generate(bildprompt, width=1024, height=768, cf_model="flux-1-schnell")
        if not img_b64:
            print(f"Rezept Cloudflare-Bildfehler: {err}")
        if img_b64:
            bild_b64 = img_b64
    except Exception as e:
        print(f"Rezept Bild-Fehler: {e}")

    data["bild"] = bild_b64

    try:
        with open(cache_file, "w") as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception as e:
        print(f"Rezept Cache-Fehler: {e}")

    return data


def recipe_regen_image_mai():
    """Neues Rezeptbild mit MAI (~10 ct) auf Knopfdruck; ersetzt das Bild im Tages-Cache."""
    from datetime import date
    cache_file = os.path.join(WORKSPACE, f"cache/recipe_{date.today().isoformat()}.json")
    with open(cache_file) as f:
        data = json.load(f)
    prompt = data.get("bildprompt") or f"appetizing {data.get('titel','food')} dish, food photography"
    b64, err = bildgen_mai_generate(prompt, model="mai-image-2.5", width=1024, height=768)
    if not b64:
        return {"ok": False, "error": err}
    kosten_ledger_add("mai_image", MAI_IMG_PREIS, "Rezept des Tages")
    data["bild"] = b64
    with open(cache_file, "w") as f:
        json.dump(data, f, ensure_ascii=False)
    return {"ok": True, "bild": b64}


REZEPTE_DIR = "/mnt/d/OneDrive/Dokumente/Rezepte-Cocktails"

def save_recipe_docx(data):
    """Speichert Rezept als Word-Datei — kompaktes 1-Seiten-Layout."""
    import base64, re, io
    from docx import Document
    from docx.shared import Pt, RGBColor, Inches, Cm
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    import lxml.etree as etree

    def set_cell_border(cell, **kwargs):
        tc = cell._tc
        tcPr = tc.get_or_add_tcPr()
        tcBorders = OxmlElement('w:tcBorders')
        for edge in ('top','left','bottom','right','insideH','insideV'):
            tag = OxmlElement(f'w:{edge}')
            tag.set(qn('w:val'), kwargs.get(edge, 'none'))
            tag.set(qn('w:sz'), '0')
            tag.set(qn('w:space'), '0')
            tag.set(qn('w:color'), 'auto')
            tcBorders.append(tag)
        tcPr.append(tcBorders)

    def set_para_spacing(para, before=0, after=0, line=None):
        pPr = para._p.get_or_add_pPr()
        spacing = OxmlElement('w:spacing')
        spacing.set(qn('w:before'), str(before))
        spacing.set(qn('w:after'), str(after))
        if line:
            spacing.set(qn('w:line'), str(line))
            spacing.set(qn('w:lineRule'), 'auto')
        pPr.append(spacing)

    ACCENT = RGBColor(0xC0, 0x39, 0x2B)
    GREY   = RGBColor(0x66, 0x66, 0x66)

    titel = data.get("titel", "Rezept").strip()
    fname = re.sub(r'[\\/:*?"<>|]', '', titel).strip() + ".docx"
    path = os.path.join(REZEPTE_DIR, fname)

    doc = Document()

    # Enge Ränder für mehr Platz
    sec = doc.sections[0]
    sec.top_margin    = Cm(1.5)
    sec.bottom_margin = Cm(1.5)
    sec.left_margin   = Cm(1.8)
    sec.right_margin  = Cm(1.8)

    # Basis-Schrift
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10)

    # ── Titel ──
    t = doc.add_heading(titel, level=1)
    t.runs[0].font.color.rgb = ACCENT
    t.runs[0].font.size = Pt(18)
    set_para_spacing(t, before=0, after=60)

    # Beschreibung (kursiv, kompakt)
    beschr = data.get("beschreibung", "")
    if beschr:
        p = doc.add_paragraph(beschr)
        r = p.runs[0]
        r.italic = True
        r.font.color.rgb = GREY
        r.font.size = Pt(10)
        set_para_spacing(p, before=0, after=80)

    # ── Trennlinie ──
    hr = doc.add_paragraph()
    hr_pPr = hr._p.get_or_add_pPr()
    pb = OxmlElement('w:pBdr')
    bot = OxmlElement('w:bottom')
    bot.set(qn('w:val'), 'single'); bot.set(qn('w:sz'), '6')
    bot.set(qn('w:space'), '1'); bot.set(qn('w:color'), 'C0392B')
    pb.append(bot); hr_pPr.append(pb)
    set_para_spacing(hr, before=0, after=80)

    # ── 2-Spalten-Tabelle: Bild links | Zutaten rechts ──
    bild_b64 = data.get("bild")
    tbl = doc.add_table(rows=1, cols=2)
    tbl.style = "Table Grid"
    col_links  = tbl.columns[0]
    col_rechts = tbl.columns[1]
    # Spaltenbreiten: Bild 5.5cm, Zutaten Rest
    col_links.width  = Cm(5.5)
    col_rechts.width = Cm(11.2)

    cell_bild  = tbl.cell(0, 0)
    cell_zut   = tbl.cell(0, 1)
    set_cell_border(cell_bild)
    set_cell_border(cell_zut)

    # Bild-Zelle
    if bild_b64:
        try:
            img_bytes = base64.b64decode(bild_b64)
            bild_p = cell_bild.paragraphs[0]
            run = bild_p.add_run()
            run.add_picture(io.BytesIO(img_bytes), width=Cm(5.0))
            bild_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            set_para_spacing(bild_p, before=20, after=20)
        except Exception:
            cell_bild.paragraphs[0].add_run("(Bild fehlt)")
    else:
        cell_bild.paragraphs[0].add_run("")

    # Zutaten-Zelle
    h_zut = cell_zut.paragraphs[0]
    h_zut.clear()
    run_h = h_zut.add_run("Zutaten")
    run_h.bold = True
    run_h.font.color.rgb = ACCENT
    run_h.font.size = Pt(12)
    set_para_spacing(h_zut, before=20, after=60)

    for z in data.get("zutaten", []):
        p = cell_zut.add_paragraph(style="List Bullet")
        r = p.add_run(z)
        r.font.size = Pt(10)
        set_para_spacing(p, before=0, after=20)

    # Tipp (optional)
    if data.get("tipp"):
        p_tipp = cell_zut.add_paragraph()
        set_para_spacing(p_tipp, before=60, after=0)
        r = p_tipp.add_run(f"💡 {data['tipp']}")
        r.italic = True
        r.font.size = Pt(9)
        r.font.color.rgb = GREY

    doc.add_paragraph()  # Abstand

    # ── Zubereitung (volle Breite) ──
    h_zub = doc.add_paragraph()
    r_h = h_zub.add_run("Zubereitung")
    r_h.bold = True
    r_h.font.color.rgb = ACCENT
    r_h.font.size = Pt(12)
    set_para_spacing(h_zub, before=40, after=60)

    for s in data.get("anweisungen", []):
        p = doc.add_paragraph(style="List Number")
        r = p.add_run(s)
        r.font.size = Pt(10)
        set_para_spacing(p, before=0, after=30)

    # ── Fußzeile: Datum ──
    doc.add_paragraph()
    p_foot = doc.add_paragraph(f"🐾 Bolla · {datetime.now().strftime('%d.%m.%Y')}")
    p_foot.runs[0].font.size = Pt(8)
    p_foot.runs[0].font.color.rgb = RGBColor(0xBB, 0xBB, 0xBB)
    p_foot.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    set_para_spacing(p_foot, before=60, after=0)

    os.makedirs(REZEPTE_DIR, exist_ok=True)
    doc.save(path)
    return fname


def get_robin_info():
    """Robin-Panel: Standort, Reise-Info, letzte Nachrichten."""
    from datetime import datetime
    today = datetime.now()
    
    # Famulatur Tansania: 01.08. - 08.09.2026
    tansania_start = datetime(2026, 8, 1)
    tansania_end   = datetime(2026, 9, 8)
    
    if today < tansania_start:
        days_until = (tansania_start - today).days
        location = "Ulm"
        location_detail = "Universität Ulm — 10. Semester Medizin"
        status = "studiert"
        travel_info = {
            "event": "Famulatur Tansania",
            "start": "01.08.2026",
            "end": "08.09.2026",
            "days_until": days_until,
            "flight": "Istanbul (RGXQU8)",
            "active": False
        }
        lat, lng = 48.4011, 9.9876  # Ulm
    elif today <= tansania_end:
        days_in = (today - tansania_start).days + 1
        location = "Tansania"
        location_detail = f"Famulatur — Tag {days_in} von 38"
        status = "auf Famulatur"
        travel_info = {
            "event": "Famulatur Tansania",
            "start": "01.08.2026",
            "end": "08.09.2026",
            "days_until": 0,
            "flight": "Rückflug 08.09.: TK0560 (14B) JRO→IST · TK1703 (17A) IST→STR",
            "active": True,
            "days_in": days_in
        }
        lat, lng = -6.369, 34.889  # Tansania (Mitte)
    else:
        location = "Ulm"
        location_detail = "Universität Ulm — Doktorarbeit"
        status = "schreibt Doktorarbeit"
        travel_info = None
        lat, lng = 48.4011, 9.9876
    
    return {
        "name": "Robin Mandel",
        "status": status,
        "location": location,
        "location_detail": location_detail,
        "lat": lat,
        "lng": lng,
        "travel": travel_info,
        "email": "robinmandel@outlook.de",
        "study": "Medizin, 10. Semester, Uni Ulm",
        "jarvis": "@RobinMandels_Jarvis_bot"
    }


def get_sysinfo():
    import subprocess, shutil, socket

    # RAM
    with open('/proc/meminfo') as f:
        mem = {}
        for line in f:
            k, v = line.split(':', 1)
            mem[k.strip()] = int(v.strip().split()[0])
    ram_total = mem['MemTotal'] // 1024
    ram_free = (mem['MemAvailable']) // 1024
    ram_used = ram_total - ram_free
    ram_pct = int(ram_used / ram_total * 100)

    # Swap
    swap_total = mem.get('SwapTotal', 0) // 1024
    swap_used = (mem.get('SwapTotal', 0) - mem.get('SwapFree', 0)) // 1024
    swap_pct = int(swap_used / swap_total * 100) if swap_total > 0 else 0

    # CPU Load + Kerne
    with open('/proc/loadavg') as f:
        load_parts = f.read().split()
    load1, load5, load15 = load_parts[0], load_parts[1], load_parts[2]
    cpu_count = os.cpu_count() or 1
    cpu_pct = min(100, int(float(load1) / cpu_count * 100))

    # Disk C:
    disk = os.statvfs('/mnt/c')
    disk_total = disk.f_blocks * disk.f_frsize // (1024**3)
    disk_free = disk.f_bavail * disk.f_frsize // (1024**3)
    disk_used = disk_total - disk_free
    disk_pct = int(disk_used / disk_total * 100)

    # Disk D: (OneDrive)
    disk_d = {"total_gb": 0, "free_gb": 0, "pct": 0}
    try:
        dd = os.statvfs('/mnt/d')
        dt = dd.f_blocks * dd.f_frsize // (1024**3)
        df = dd.f_bavail * dd.f_frsize // (1024**3)
        disk_d = {"total_gb": dt, "free_gb": df, "pct": int((dt - df) / dt * 100) if dt > 0 else 0}
    except Exception:
        pass

    # Uptime
    with open('/proc/uptime') as f:
        secs = float(f.read().split()[0])
    h = int(secs // 3600)
    m = int((secs % 3600) // 60)
    uptime = f"{h}h {m}m" if h > 0 else f"{m}m"

    # IP-Adresse (WSL)
    try:
        ip = subprocess.run(['hostname', '-I'], capture_output=True, text=True, timeout=3).stdout.strip().split()[0]
    except Exception:
        ip = '—'

    # Kernel
    try:
        kernel = subprocess.run(['uname', '-r'], capture_output=True, text=True, timeout=3).stdout.strip()
    except Exception:
        kernel = '—'

    # Prozesse
    try:
        ps_out = subprocess.run(['ps', 'ax', '--no-headers'], capture_output=True, text=True, timeout=3)
        proc_count = len(ps_out.stdout.strip().splitlines())
    except Exception:
        proc_count = 0

    # Git status
    git_info = {"commit": "unbekannt", "branch": "main", "dirty": 0, "commits_today": 0, "recent": []}
    try:
        branch = subprocess.run(
            ['git', '-C', WORKSPACE, 'rev-parse', '--abbrev-ref', 'HEAD'],
            capture_output=True, text=True, timeout=5
        )
        if branch.returncode == 0:
            git_info["branch"] = branch.stdout.strip()

        log3 = subprocess.run(
            ['git', '-C', WORKSPACE, 'log', '--oneline', '-5', '--format=%h|%s|%cr'],
            capture_output=True, text=True, timeout=5
        )
        if log3.returncode == 0 and log3.stdout.strip():
            lines = log3.stdout.strip().splitlines()
            recent = []
            for line in lines:
                parts = line.split('|')
                recent.append({
                    "commit": parts[0] if len(parts) > 0 else '',
                    "message": parts[1] if len(parts) > 1 else '',
                    "age": parts[2] if len(parts) > 2 else ''
                })
            git_info["recent"] = recent
            git_info["commit"] = recent[0]["commit"] if recent else ''
            git_info["message"] = recent[0]["message"] if recent else ''
            git_info["age"] = recent[0]["age"] if recent else ''

        today_log = subprocess.run(
            ['git', '-C', WORKSPACE, 'log', '--since=midnight', '--oneline'],
            capture_output=True, text=True, timeout=5
        )
        git_info["commits_today"] = len([l for l in today_log.stdout.strip().splitlines() if l.strip()])

        status = subprocess.run(
            ['git', '-C', WORKSPACE, 'status', '--short'],
            capture_output=True, text=True, timeout=5
        )
        git_info["dirty"] = len([l for l in status.stdout.strip().splitlines() if l.strip()])

        remote = subprocess.run(
            ['git', '-C', WORKSPACE, 'remote', 'get-url', 'origin'],
            capture_output=True, text=True, timeout=5
        )
        if remote.returncode == 0:
            url = remote.stdout.strip()
            git_info["repo"] = url.replace('https://github.com/', '').replace('.git', '')
    except Exception as e:
        git_info["error"] = str(e)

    def svc(name):
        return 'running' if subprocess.run(['pgrep', '-f', name],
                                           capture_output=True).returncode == 0 else 'stopped'

    claude_ver = '–'
    try:
        cv = subprocess.run([CLAUDE_BIN, '--version'], capture_output=True, text=True, timeout=5)
        if cv.returncode == 0:
            claude_ver = cv.stdout.strip().split('\n')[0]
    except Exception:
        pass

    last_backup = '–'
    try:
        import glob as _glob
        backups = sorted(_glob.glob(os.path.join(WORKSPACE, 'memory', '*.md')))
        if backups:
            last_backup = os.path.basename(backups[-1]).replace('.md', '')
    except Exception:
        pass

    return {
        "ram": {"used_mb": ram_used, "total_mb": ram_total, "pct": ram_pct},
        "swap": {"used_mb": swap_used, "total_mb": swap_total, "pct": swap_pct},
        "cpu": {"load1": load1, "load5": load5, "load15": load15, "cores": cpu_count, "pct": cpu_pct},
        "disk": {"used_gb": disk_used, "total_gb": disk_total, "pct": disk_pct, "free_gb": disk_free},
        "disk_d": disk_d,
        "uptime": uptime,
        "ip": ip,
        "kernel": kernel,
        "procs": proc_count,
        "gateway": 'claude-code',
        "git": git_info,
        "mission_control": svc('mission_control_api'),
        "cloudflared":     svc('cloudflared'),
        "telegram":        svc('telegram_bot'),
        "claude_version":  claude_ver,
        "last_backup":     last_backup,
    }


def get_book_health():
    import subprocess, base64, json as _json
    ps = (
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "$p=(Get-WmiObject Win32_Processor);"
        "$os=Get-WmiObject Win32_OperatingSystem;"
        "$cs=Get-WmiObject Win32_ComputerSystem;"
        "$rT=[math]::Round($os.TotalVisibleMemorySize/1KB,0);"
        "$rF=[math]::Round($os.FreePhysicalMemory/1KB,0);"
        "$rP=[math]::Round($cs.TotalPhysicalMemory/1GB,0);"
        "$dk=Get-WmiObject Win32_LogicalDisk -Filter \"DeviceID='C:'\";"
        "$dT=[math]::Round($dk.Size/1GB,0);"
        "$dF=[math]::Round($dk.FreeSpace/1GB,0);"
        "$gpus=(Get-WmiObject Win32_VideoController).Name -join ', ';"
        "$bs=Get-WmiObject -Namespace root/wmi -Class BatteryStatus;"
        "$b1=$bs|?{$_.InstanceName -like '*1_0'};"
        "$b2=$bs|?{$_.InstanceName -like '*2_0'};"
        "$fc=(Get-WmiObject -Namespace root/wmi -Class BatteryFullChargedCapacity|?{$_.InstanceName -like '*2_0'}).FullChargedCapacity;"
        "$up=(Get-Date)-(Get-CimInstance Win32_OperatingSystem).LastBootUpTime;"
        "@{cpu=$p.LoadPercentage;cpuName=$p.Name;ramUsed=($rT-$rF);ramTotal=$rT;ramPhys=$rP;"
        "diskTotal=$dT;diskFree=$dF;gpu=$gpus;winVer=$os.Caption;model=$cs.Model;"
        "bat1=if($b1){$b1.RemainingCapacity}else{-1};"
        "bat2=if($b2 -and $fc -gt 0){[math]::Round($b2.RemainingCapacity/$fc*100,0)}else{-1};"
        "bat2Charging=if($b2){[bool]$b2.Charging}else{$false};"
        "uptime=\"$([math]::Floor($up.TotalHours))h $($up.Minutes)m\"}|ConvertTo-Json"
    )
    enc = base64.b64encode(ps.encode('utf-16-le')).decode()
    try:
        r = subprocess.run(
            ['ssh', '-p', '2222', '-i', '/home/bolla/.ssh/id_ed25519',
             '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=no',
             'ernst@localhost', f'powershell -EncodedCommand {enc}'],
            capture_output=True, timeout=12
        )
        stdout = r.stdout.decode('utf-8', errors='replace') if r.stdout else ''
        if r.returncode == 0 and stdout.strip():
            d = _json.loads(stdout)
            d['online'] = True
            return d
    except Exception:
        pass
    return {'online': False}


def get_pro_health():
    import subprocess, base64, json as _json
    ps = (
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "$p=(Get-WmiObject Win32_Processor);"
        "$os=Get-WmiObject Win32_OperatingSystem;"
        "$cs=Get-WmiObject Win32_ComputerSystem;"
        "$rT=[math]::Round($os.TotalVisibleMemorySize/1KB,0);"
        "$rF=[math]::Round($os.FreePhysicalMemory/1KB,0);"
        "$rP=[math]::Round($cs.TotalPhysicalMemory/1GB,0);"
        "$dk=Get-WmiObject Win32_LogicalDisk -Filter \"DeviceID='C:'\";"
        "$dT=[math]::Round($dk.Size/1GB,0);"
        "$dF=[math]::Round($dk.FreeSpace/1GB,0);"
        "$gpus=(Get-WmiObject Win32_VideoController).Name -join ', ';"
        "$bs=Get-WmiObject -Namespace root/wmi -Class BatteryStatus;"
        "$b1=$bs|?{$_.InstanceName -like '*1_0'};"
        "$fc=(Get-WmiObject -Namespace root/wmi -Class BatteryFullChargedCapacity|?{$_.InstanceName -like '*1_0'}).FullChargedCapacity;"
        "$up=(Get-Date)-(Get-CimInstance Win32_OperatingSystem).LastBootUpTime;"
        "@{cpu=$p.LoadPercentage;cpuName=$p.Name;ramUsed=($rT-$rF);ramTotal=$rT;ramPhys=$rP;"
        "diskTotal=$dT;diskFree=$dF;gpu=$gpus;winVer=$os.Caption;model=$cs.Model;"
        "bat1=if($b1 -and $fc -gt 0){[math]::Round($b1.RemainingCapacity/$fc*100,0)}else{-1};"
        "bat1Charging=if($b1){[bool]$b1.Charging}else{$false};"
        "uptime=\"$([math]::Floor($up.TotalHours))h $($up.Minutes)m\"}|ConvertTo-Json"
    )
    enc = base64.b64encode(ps.encode('utf-16-le')).decode()
    try:
        r = subprocess.run(
            ['ssh', '-p', '2223', '-i', '/home/bolla/.ssh/id_ed25519',
             '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=no',
             'ernst@localhost', f'powershell -EncodedCommand {enc}'],
            capture_output=True, timeout=12
        )
        stdout = r.stdout.decode('utf-8', errors='replace') if r.stdout else ''
        if r.returncode == 0 and stdout.strip():
            d = _json.loads(stdout)
            d['online'] = True
            return d
    except Exception:
        pass
    return {'online': False}


def get_studio_health():
    import subprocess, base64, json as _json
    result = {'online': True}
    # Echte Windows-Hardware via powershell.exe (WSL2 → Windows direkt)
    ps = (
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "$p=(Get-WmiObject Win32_Processor);"
        "$os=Get-WmiObject Win32_OperatingSystem;"
        "$cs=Get-WmiObject Win32_ComputerSystem;"
        "$rT=[math]::Round($os.TotalVisibleMemorySize/1KB,0);"
        "$rF=[math]::Round($os.FreePhysicalMemory/1KB,0);"
        "$rP=[math]::Round($cs.TotalPhysicalMemory/1GB,0);"
        "$dk=Get-WmiObject Win32_LogicalDisk -Filter \"DeviceID='C:'\";"
        "$dT=[math]::Round($dk.Size/1GB,0);"
        "$dF=[math]::Round($dk.FreeSpace/1GB,0);"
        "$gpus=(Get-WmiObject Win32_VideoController).Name -join ', ';"
        "$up=(Get-Date)-(Get-CimInstance Win32_OperatingSystem).LastBootUpTime;"
        "@{cpu=$p.LoadPercentage;cpuName=$p.Name;ramUsed=($rT-$rF);ramTotal=$rT;ramPhys=$rP;"
        "diskTotal=$dT;diskFree=$dF;gpu=$gpus;winVer=$os.Caption;model=$cs.Model;"
        "uptime=\"$([math]::Floor($up.TotalHours))h $($up.Minutes)m\"}|ConvertTo-Json"
    )
    enc = base64.b64encode(ps.encode('utf-16-le')).decode()
    try:
        r = subprocess.run(
            ['/mnt/c/WINDOWS/System32/WindowsPowerShell/v1.0/powershell.exe', '-EncodedCommand', enc],
            capture_output=True, timeout=30
        )
        stdout = r.stdout.decode('utf-8', errors='replace') if r.stdout else ''
        if r.returncode == 0 and stdout.strip():
            result.update(_json.loads(stdout))
    except Exception as e:
        result['hwError'] = str(e)
    return result


def get_energie():
    import subprocess, base64, json as _json, threading

    PS_BAT = (
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "$bs=@(Get-WmiObject -Namespace root/wmi -Class BatteryStatus);"
        "$fcs=@(Get-WmiObject -Namespace root/wmi -Class BatteryFullChargedCapacity);"
        "$b1=if($bs.Count -ge 1){$bs[0]}else{$null};"
        "$b2=if($bs.Count -ge 2){$bs[1]}else{$null};"
        "$fc1=if($fcs.Count -ge 1){$fcs[0].FullChargedCapacity}else{0};"
        "$fc2=if($fcs.Count -ge 2){$fcs[1].FullChargedCapacity}else{0};"
        "$planStr=powercfg /GetActiveScheme|Out-String;"
        "$planName=if($planStr -match '\\((.+)\\)'){$matches[1].Trim()}else{'?'};"
        "$cpu=(Get-WmiObject Win32_Processor).LoadPercentage;"
        "$locked=[bool](Get-Process LogonUI -ErrorAction SilentlyContinue);"
        "$tz=Get-WmiObject -Namespace root/WMI -Class MSAcpi_ThermalZoneTemperature -EA SilentlyContinue|Select-Object -First 1;"
        "$cpuTempC=if($tz){[math]::Round(($tz.CurrentTemperature/10)-273.15,0)}else{-1};"
        "@{cpu=$cpu;cpuTempC=$cpuTempC;locked=$locked;powerPlan=$planName;"
        "powerOnline=if($b1){[bool]$b1.PowerOnline}else{$true};"
        "bat1Pct=if($b1 -and $fc1 -gt 0){[math]::Round($b1.RemainingCapacity/$fc1*100,0)}else{-1};"
        "bat2Pct=if($b2 -and $fc2 -gt 0){[math]::Round($b2.RemainingCapacity/$fc2*100,0)}else{-1};"
        "dischargeW=if($b1){[math]::Round($b1.DischargeRate/1000,1)}else{0};"
        "chargeW=if($b1){[math]::Round($b1.ChargeRate/1000,1)}else{0};"
        "voltV=if($b1){[math]::Round($b1.Voltage/1000,2)}else{0}}|ConvertTo-Json"
    )
    PS_STUDIO = (
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "$planStr=powercfg /GetActiveScheme|Out-String;"
        "$planName=if($planStr -match '\\((.+)\\)'){$matches[1].Trim()}else{'?'};"
        "$p=Get-WmiObject Win32_Processor;"
        "$cpu=$p.LoadPercentage;"
        "$cpuName=$p.Name;"
        "$tz=Get-WmiObject -Namespace root/WMI -Class MSAcpi_ThermalZoneTemperature -EA SilentlyContinue|Select-Object -First 1;"
        "$cpuTempC=if($tz){[math]::Round(($tz.CurrentTemperature/10)-273.15,0)}else{-1};"
        "$gpu=(Get-WmiObject Win32_VideoController -EA SilentlyContinue|Select-Object -First 1).Name;"
        "$os=Get-WmiObject Win32_OperatingSystem;"
        "$rT=[math]::Round($os.TotalVisibleMemorySize/1KB,0);"
        "$rF=[math]::Round($os.FreePhysicalMemory/1KB,0);"
        "@{cpu=$cpu;cpuName=$cpuName;cpuTempC=$cpuTempC;gpuName=$gpu;powerPlan=$planName;"
        "ramUsed=($rT-$rF);ramTotal=$rT;"
        "powerOnline=$true;bat1Pct=-1;bat2Pct=-1;dischargeW=0;chargeW=0;voltV=0}|ConvertTo-Json"
    )

    results = {}

    def query_studio():
        enc = base64.b64encode(PS_STUDIO.encode('utf-16-le')).decode()
        try:
            r = subprocess.run(
                ['/mnt/c/WINDOWS/System32/WindowsPowerShell/v1.0/powershell.exe', '-EncodedCommand', enc],
                capture_output=True, timeout=15)
            s = r.stdout.decode('utf-8', errors='replace') if r.stdout else ''
            if r.returncode == 0 and s.strip():
                data = {**_json.loads(s), 'online': True}
                # GPU-Watt via nvidia-smi (real measurement)
                try:
                    ng = subprocess.run(
                        ['/mnt/c/WINDOWS/System32/nvidia-smi.exe',
                         '--query-gpu=power.draw', '--format=csv,noheader,nounits'],
                        capture_output=True, timeout=5)
                    gpu_w = round(float(ng.stdout.decode().strip()), 1)
                    data['gpuW'] = gpu_w
                except Exception:
                    data['gpuW'] = None
                # CPU-Watt-Schätzung: Load% × 45W TDP (i7-13700H) + 5W Basis
                cpu_pct = data.get('cpu') or 0
                data['cpuW'] = round(cpu_pct * 45 / 100 + 5, 1)
                # Gesamtschätzung: CPU + GPU + ~28W Basis (Display, RAM, SSD, Board)
                base_w = 28
                data['totalW'] = round(data['cpuW'] + (data['gpuW'] or 8) + base_w, 0)
                results['studio'] = data
            else:
                results['studio'] = {'online': False}
        except Exception:
            results['studio'] = {'online': False}

    def query_remote(port, key):
        enc = base64.b64encode(PS_BAT.encode('utf-16-le')).decode()
        try:
            r = subprocess.run(
                ['ssh', '-p', str(port), '-i', '/home/bolla/.ssh/id_ed25519',
                 '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=no',
                 'ernst@localhost', f'powershell -EncodedCommand {enc}'],
                capture_output=True, timeout=15)
            s = r.stdout.decode('utf-8', errors='replace') if r.stdout else ''
            results[key] = {**_json.loads(s), 'online': True} if r.returncode == 0 and s.strip() else {'online': False}
        except Exception:
            results[key] = {'online': False}

    threads = [
        threading.Thread(target=query_studio),
        threading.Thread(target=query_remote, args=(2222, 'book')),
        threading.Thread(target=query_remote, args=(2223, 'pro')),
    ]
    for t in threads: t.start()
    for t in threads: t.join(timeout=16)
    return results


def do_book_action(action):
    import subprocess, base64
    if action == 'check':
        return get_book_health()
    if action == 'reboot':
        ps = 'Restart-Computer -Force'
        enc = base64.b64encode(ps.encode('utf-16-le')).decode()
        subprocess.run(
            ['ssh', '-p', '2222', '-i', '/home/bolla/.ssh/id_ed25519',
             '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=no',
             'ernst@localhost', f'powershell -EncodedCommand {enc}'],
            timeout=10
        )
        return {'ok': True, 'msg': 'Neustart gesendet'}
    if action == 'restart_tunnel':
        # Killt evtl. hängenden ssh und triggert den BollaTunnel-Task (= tunnel_hidden.vbs → tunnel.ps1)
        # Vorher zeigte der Aufruf auf C:\Users\ernst\surface_book_tunnel.ps1 — Datei existiert nicht.
        ps = ('Stop-Process -Name ssh -Force -ErrorAction SilentlyContinue;'
              'Start-Sleep 2;'
              'Start-Process wscript.exe -ArgumentList "C:\\\\ProgramData\\\\Bolla\\\\tunnel_hidden.vbs" -WindowStyle Hidden')
        enc = base64.b64encode(ps.encode('utf-16-le')).decode()
        subprocess.run(
            ['ssh', '-p', '2222', '-i', '/home/bolla/.ssh/id_ed25519',
             '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=no',
             'ernst@localhost', f'powershell -EncodedCommand {enc}'],
            timeout=10
        )
        return {'ok': True, 'msg': 'Tunnel-Neustart gesendet'}
    return {'error': 'Unbekannte Aktion'}


def do_pro_action(action):
    import subprocess, base64
    if action == 'check':
        return get_pro_health()
    if action == 'reboot':
        ps = 'Restart-Computer -Force'
        enc = base64.b64encode(ps.encode('utf-16-le')).decode()
        subprocess.run(
            ['ssh', '-p', '2223', '-i', '/home/bolla/.ssh/id_ed25519',
             '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=no',
             'ernst@localhost', f'powershell -EncodedCommand {enc}'],
            timeout=10
        )
        return {'ok': True, 'msg': 'Neustart gesendet'}
    if action == 'restart_tunnel':
        ps = ('Stop-Process -Name ssh -Force -ErrorAction SilentlyContinue;'
              'Start-Sleep 2;'
              'Start-Process powershell -ArgumentList "-WindowStyle Hidden -File C:\\\\Users\\\\renat\\\\surface_pro_tunnel.ps1" -WindowStyle Hidden')
        enc = base64.b64encode(ps.encode('utf-16-le')).decode()
        subprocess.run(
            ['ssh', '-p', '2223', '-i', '/home/bolla/.ssh/id_ed25519',
             '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=no',
             'ernst@localhost', f'powershell -EncodedCommand {enc}'],
            timeout=10
        )
        return {'ok': True, 'msg': 'Tunnel-Neustart gesendet'}
    return {'error': 'Unbekannte Aktion'}


def do_studio_action(action):
    import subprocess
    if action == 'restart_mc':
        subprocess.Popen(['pkill', '-f', 'mission_control_api'])
        return {'ok': True, 'msg': 'MC-Server wird neu gestartet...'}
    if action == 'restart_cloudflared':
        subprocess.run(['pkill', '-f', 'cloudflared'], capture_output=True)
        subprocess.Popen(['/home/bolla/.local/bin/cloudflared', 'tunnel', 'run', 'bolla-mc'])
        return {'ok': True, 'msg': 'Cloudflared neu gestartet'}
    if action == 'git_push':
        r = subprocess.run(
            ['git', '-C', WORKSPACE, 'add', '-A'],
            capture_output=True, text=True, timeout=15
        )
        r2 = subprocess.run(
            ['git', '-C', WORKSPACE, 'commit', '-m', 'auto: MC git push'],
            capture_output=True, text=True, timeout=15
        )
        r3 = subprocess.run(
            ['git', '-C', WORKSPACE, 'push'],
            capture_output=True, text=True, timeout=30
        )
        return {'ok': r3.returncode == 0, 'msg': r3.stdout.strip() or r3.stderr.strip() or 'Push abgeschlossen'}
    return {'error': 'Unbekannte Aktion'}


_token_cache = {"ts": 0, "data": None}
_halfday_cache = {"ts": 0, "data": None}

def get_token_halfdays(days=7):
    import time as _t
    if _halfday_cache["data"] and _t.time() - _halfday_cache["ts"] < 120:
        return _halfday_cache["data"]

    try:
        import zoneinfo
        tz = zoneinfo.ZoneInfo("Europe/Berlin")
    except Exception:
        tz = timezone.utc

    now_local = datetime.now(timezone.utc).astimezone(tz)
    cutoff = now_local - timedelta(days=days)
    buckets = {}
    proj_dir = "/home/bolla/.claude/projects"
    try:
        for root, _dirs, files in os.walk(proj_dir):
            for fn in files:
                if not fn.endswith(".jsonl"):
                    continue
                try:
                    with open(os.path.join(root, fn), encoding="utf-8", errors="ignore") as f:
                        for line in f:
                            try:
                                d = json.loads(line)
                            except Exception:
                                continue
                            msg = d.get("message")
                            if not isinstance(msg, dict):
                                continue
                            u = msg.get("usage")
                            if not isinstance(u, dict):
                                continue
                            ts = d.get("timestamp", "")
                            if not isinstance(ts, str):
                                continue
                            try:
                                dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                            except Exception:
                                continue
                            local = dt.astimezone(tz)
                            if local < cutoff:
                                continue
                            date_str = local.strftime("%Y-%m-%d")
                            half = "AM" if local.hour < 12 else "PM"
                            key = (date_str, half)
                            b = buckets.setdefault(key, {"input":0,"output":0,"cache_read":0,"cache_creation":0})
                            b["input"] += u.get("input_tokens", 0) or 0
                            b["output"] += u.get("output_tokens", 0) or 0
                            b["cache_read"] += u.get("cache_read_input_tokens", 0) or 0
                            b["cache_creation"] += u.get("cache_creation_input_tokens", 0) or 0
                            # Modell-Zählung
                            mdl = msg.get("model", "") or ""
                            if "opus" in mdl.lower():
                                b["opus_calls"] = b.get("opus_calls", 0) + 1
                                b["opus_out"] = b.get("opus_out", 0) + (u.get("output_tokens", 0) or 0)
                            elif "sonnet" in mdl.lower():
                                b["sonnet_calls"] = b.get("sonnet_calls", 0) + 1
                except Exception:
                    continue
    except Exception as e:
        print(f"halfday error: {e}")

    result = []
    total_opus_calls = total_sonnet_calls = total_opus_out = total_out_7d = 0
    for i in range(days - 1, -1, -1):
        day = now_local - timedelta(days=i)
        date_str = day.strftime("%Y-%m-%d")
        weekday = ["Mo","Di","Mi","Do","Fr","Sa","So"][day.weekday()]
        for half in ["AM", "PM"]:
            b = buckets.get((date_str, half), {"input":0,"output":0,"cache_read":0,"cache_creation":0})
            total_opus_calls += b.get("opus_calls", 0)
            total_sonnet_calls += b.get("sonnet_calls", 0)
            total_opus_out += b.get("opus_out", 0)
            total_out_7d += b.get("output", 0)
            result.append({
                "date": date_str,
                "weekday": weekday,
                "label": f"{weekday} {day.strftime('%d.%m.')}",
                "half": half,
                "input": b.get("input", 0),
                "output": b.get("output", 0),
                "cache_read": b.get("cache_read", 0),
                "cache_creation": b.get("cache_creation", 0),
                "total_in": b.get("input", 0) + b.get("cache_read", 0) + b.get("cache_creation", 0),
                "total_out": b.get("output", 0),
                "opus_calls": b.get("opus_calls", 0),
                "sonnet_calls": b.get("sonnet_calls", 0),
            })
    avg_out_per_day = total_out_7d // max(days, 1)
    data = {
        "halfdays": result,
        "days": days,
        "models": {
            "opus_calls_7d": total_opus_calls,
            "sonnet_calls_7d": total_sonnet_calls,
            "opus_out_7d": total_opus_out,
            "avg_out_per_day": avg_out_per_day,
        }
    }
    _halfday_cache["data"] = data
    _halfday_cache["ts"] = _t.time()
    return data


def get_token_usage():
    """Summiert Claude-Code Token-Verbrauch aus den Session-JSONL-Dateien."""
    import time as _t
    if _token_cache["data"] and _t.time() - _token_cache["ts"] < 60:
        return _token_cache["data"]

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    t_in = t_out = t_cr = t_ce = 0
    a_in = a_out = a_cr = a_ce = 0
    latest_ts = ""
    latest_model = ""
    proj_dir = "/home/bolla/.claude/projects"
    try:
        for root, _dirs, files in os.walk(proj_dir):
            for fn in files:
                if not fn.endswith(".jsonl"):
                    continue
                try:
                    with open(os.path.join(root, fn), encoding="utf-8", errors="ignore") as f:
                        for line in f:
                            try:
                                d = json.loads(line)
                            except Exception:
                                continue
                            msg = d.get("message")
                            if not isinstance(msg, dict):
                                continue
                            ts = d.get("timestamp", "")
                            mdl = msg.get("model")
                            if isinstance(mdl, str) and mdl and isinstance(ts, str) and ts > latest_ts:
                                latest_ts = ts
                                latest_model = mdl
                            u = msg.get("usage")
                            if not isinstance(u, dict):
                                continue
                            inp = u.get("input_tokens", 0) or 0
                            out = u.get("output_tokens", 0) or 0
                            cr = u.get("cache_read_input_tokens", 0) or 0
                            ce = u.get("cache_creation_input_tokens", 0) or 0
                            a_in += inp; a_out += out; a_cr += cr; a_ce += ce
                            if isinstance(ts, str) and ts.startswith(today):
                                t_in += inp; t_out += out; t_cr += cr; t_ce += ce
                except Exception:
                    continue
    except Exception as e:
        print(f"tokenusage error: {e}")

    def _pretty(m):
        if not m:
            return "Claude"
        p = m.split("-")
        if len(p) >= 3 and p[0] == "claude":
            ver = ".".join(p[2:])   # claude-opus-4-8 → 4.8 · claude-sonnet-5 → 5 · claude-fable-5 → 5
            return f"Claude {p[1].capitalize()} {ver}"
        return m

    # Konfigurierter Default aus settings.json (Alias oder volle ID)
    _alias = {"sonnet": "Sonnet 4.6", "opus": "Opus 4.8", "haiku": "Haiku 4.5"}
    default_raw = ""
    try:
        with open("/home/bolla/.claude/settings.json", encoding="utf-8") as _sf:
            default_raw = (json.load(_sf).get("model") or "").strip()
    except Exception:
        default_raw = ""
    default_pretty = _alias.get(default_raw.lower(), (_pretty(default_raw).replace("Claude ", "") if default_raw else ""))

    # Plan live von Anthropic (nie hartkodieren)
    _plan = ""
    try:
        _plan = (get_claude_quota() or {}).get("plan_label", "") or ""
    except Exception:
        _plan = ""

    # Kurzname des Live-Modells fürs Frontend — NUR wenn wirklich frisch (letzte 10 Min).
    # Sonst ist "läuft gerade" irreführend (alter Log-Eintrag eines Nebenprozesses/Watchers)
    # und löst einen Fehlalarm gegen den Default aus → leer lassen, kein Mismatch.
    live_short = ""
    mismatch = False
    try:
        _age = (datetime.now(timezone.utc)
                - datetime.fromisoformat((latest_ts or "").replace("Z", "+00:00"))).total_seconds()
    except Exception:
        _age = 1e9
    if _age < 600 and latest_model:
        live_short = _pretty(latest_model).replace("Claude ", "")
        if default_raw:
            mismatch = default_raw.lower() not in latest_model.lower()

    # Laufende Hintergrund-Agenten (headless "claude -p --model X") live nach Modell zählen
    _agents = {}
    try:
        for _pid in os.listdir("/proc"):
            if not _pid.isdigit():
                continue
            try:
                with open(f"/proc/{_pid}/cmdline", "rb") as _cf:
                    _args = [x.decode("utf-8", "ignore") for x in _cf.read().split(b"\x00") if x]
            except Exception:
                continue
            if not _args or not any("claude" in a for a in _args):
                continue
            if "-p" not in _args and "--print" not in _args:   # nur headless Agenten
                continue
            if "--model" not in _args:
                continue
            try:
                _m = _args[_args.index("--model") + 1]
            except Exception:
                continue
            _name = _pretty(_m).replace("Claude ", "")
            _agents[_name] = _agents.get(_name, 0) + 1
    except Exception:
        pass
    bg_agents = [{"model": k, "count": v} for k, v in sorted(_agents.items())]

    data = {
        "model": f"{_pretty(latest_model)}" + (f" ({_plan})" if _plan else ""),
        "model_live": live_short,
        "model_default": default_pretty,
        "model_mismatch": mismatch,
        "bg_agents": bg_agents,
        "plan": _plan,
        "today": {"input": t_in, "output": t_out, "cache_read": t_cr, "cache_creation": t_ce},
        "total": {"input": a_in, "output": a_out, "cache_read": a_cr, "cache_creation": a_ce},
        "note": (f"{_plan} — keine Kosten" if _plan else "Abo — keine Kosten")
    }
    _token_cache["ts"] = _t.time()
    _token_cache["data"] = data
    return data


_TB_FILE = "/home/bolla/workspace/config/token_budget.json"

def get_token_budget():
    """Berechnet Anthropic-Wochenbudget-Prozentsatz aus gespeichertem Wochenstart."""
    import time as _t
    try:
        tok = get_token_usage()
        total_out = tok["total"]["output"]

        with open(_TB_FILE, encoding="utf-8") as f:
            cfg = json.load(f)

        week_start_out = cfg.get("week_start_output", 0)
        limit = cfg.get("estimated_limit_output", 2000000)
        week_start_date = cfg.get("week_start_date", "")

        used = max(0, total_out - week_start_out)
        pct  = min(100, round(used / limit * 100, 1))
        rem  = round(100 - pct, 1)

        # Countdown bis nächsten Samstag 23:59 Europe/Berlin
        from datetime import timezone as _tz
        import pytz
        berlin = pytz.timezone("Europe/Berlin")
        now_berlin = datetime.now(berlin)
        day = now_berlin.weekday()          # 0=Mo … 5=Sa, 6=So
        # Samstag = weekday 5
        days_until_sat = (5 - day) % 7
        if days_until_sat == 0:
            # heute Samstag: wenn vor 23:59 noch heute, sonst in 7 Tagen
            if now_berlin.hour < 23 or (now_berlin.hour == 23 and now_berlin.minute < 59):
                days_until_sat = 0
            else:
                days_until_sat = 7
        from datetime import timedelta
        reset_dt = (now_berlin + timedelta(days=days_until_sat)).replace(
            hour=23, minute=59, second=0, microsecond=0)
        diff_s = int((reset_dt - now_berlin).total_seconds())
        h, r   = divmod(diff_s, 3600)
        m      = r // 60

        # Tipp je nach Status
        if pct < 50:
            tip = "Entspannt — alles möglich."
        elif pct < 75:
            tip = "Moderat — große Features bewusst planen."
        elif pct < 90:
            tip = "Kritisch — nur kleine Fixes & kurze Sessions."
        else:
            tip = "Fast leer — bis Samstag auf das Nötigste beschränken."

        return {
            "pct": pct,
            "remaining": rem,
            "used_output": used,
            "limit_output": limit,
            "week_start_date": week_start_date,
            "reset_hours": h,
            "reset_minutes": m,
            "tip": tip
        }
    except Exception as e:
        return {"error": str(e), "pct": None}


_claude_quota_cache = {"ts": 0, "data": None, "backoff_until": 0}

# Öffentliche Claude-Code OAuth client_id (für Token-Refresh)
_CLAUDE_OAUTH_CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
_CLAUDE_CRED_PATH = os.path.expanduser("~/.claude/.credentials.json")


def _refresh_claude_token():
    """Erneuert den abgelaufenen OAuth-Token via refreshToken und speichert atomar.
    Gibt den neuen accessToken zurück oder None bei Fehler."""
    import time as _t
    import urllib.request as _ur
    try:
        creds = json.load(open(_CLAUDE_CRED_PATH))
        o = creds["claudeAiOauth"]
        rt = o.get("refreshToken")
        if not rt:
            return None
        body = json.dumps({
            "grant_type": "refresh_token",
            "refresh_token": rt,
            "client_id": _CLAUDE_OAUTH_CLIENT_ID,
        }).encode()
        req = _ur.Request(
            "https://console.anthropic.com/v1/oauth/token",
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json",
                     "User-Agent": "claude-cli/1.0 (external, cli)"},
        )
        with _ur.urlopen(req, timeout=15) as r:
            tok = json.loads(r.read().decode())
        new_access = tok.get("access_token")
        if not new_access:
            return None
        o["accessToken"] = new_access
        o["refreshToken"] = tok.get("refresh_token", rt)
        if tok.get("expires_in"):
            o["expiresAt"] = int((_t.time() + tok["expires_in"]) * 1000)
        creds["claudeAiOauth"] = o
        # Sicherheitskopie + atomares Schreiben (chmod 600)
        try:
            import shutil
            shutil.copy2(_CLAUDE_CRED_PATH, _CLAUDE_CRED_PATH + ".bak-autorefresh")
        except Exception:
            pass
        tmp = _CLAUDE_CRED_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(creds, f, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, _CLAUDE_CRED_PATH)
        return new_access
    except Exception:
        return None


def get_claude_quota():
    """Ruft echte Claude Pro Usage direkt von Anthropic API ab (OAuth).
    Erneuert bei 401 (abgelaufener Token) automatisch via refreshToken."""
    import time as _t
    import urllib.request as _ur
    import urllib.error as _ue
    if _claude_quota_cache["data"] and _t.time() - _claude_quota_cache["ts"] < 60:
        return _claude_quota_cache["data"]

    def _stale(grund):
        """Letzter guter Wert (mit Stand-Zeit) statt nacktem Fehler; sonst Fehler."""
        d = _claude_quota_cache["data"]
        if d:
            return dict(d, stale=True, stale_since=_t.strftime("%H:%M", _t.localtime(_claude_quota_cache["ts"])), stale_reason=grund)
        return {"error": grund}

    # 429-Backoff: waehrend der Sperre Anthropic NICHT erneut anfragen (sonst bleibt das Limit dauerhaft offen)
    if _t.time() < _claude_quota_cache.get("backoff_until", 0):
        return _stale("Anthropic-Usage-Endpunkt rate-limited (Backoff aktiv)")

    def _fetch(token):
        req = _ur.Request(
            "https://api.anthropic.com/api/oauth/usage",
            headers={"Authorization": f"Bearer {token}", "anthropic-beta": "oauth-2025-04-20", "Accept": "application/json"}
        )
        with _ur.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode())

    try:
        creds = json.load(open(_CLAUDE_CRED_PATH))
        oauth = creds["claudeAiOauth"]
        token = oauth["accessToken"]
        sub_type = oauth.get("subscriptionType", "pro")
        rate_tier = oauth.get("rateLimitTier", "")
        # Plan-Label aus subscriptionType ableiten
        if "max" in sub_type.lower() or "max" in rate_tier.lower():
            plan_label = "Max Plan"
        elif "pro" in sub_type.lower():
            plan_label = "Pro Plan"
        else:
            plan_label = sub_type.title() + " Plan"
        try:
            raw = _fetch(token)
        except _ue.HTTPError as he:
            if he.code != 401:
                raise
            # Token abgelaufen -> erneuern und einmal erneut versuchen
            new_token = _refresh_claude_token()
            if not new_token:
                raise
            raw = _fetch(new_token)

        fh = raw.get("five_hour") or {}
        sd = raw.get("seven_day") or {}
        fh_pct = round(fh.get("utilization", 0), 1)
        sd_pct = round(sd.get("utilization", 0), 1)
        sd_rem = round(100 - sd_pct, 1)

        # Reset-Countdown aus resets_at
        import pytz
        from datetime import timezone as _tz
        berlin = pytz.timezone("Europe/Berlin")
        now_berlin = datetime.now(berlin)
        from datetime import datetime as _dt

        def _parse_reset(resets_at_str):
            if not resets_at_str:
                return 0, 0, "–"
            rt = _dt.fromisoformat(resets_at_str.replace("Z", "+00:00")).astimezone(berlin)
            diff_s = max(0, int((rt - now_berlin).total_seconds()))
            h, r2 = divmod(diff_s, 3600)
            m = r2 // 60
            label = rt.strftime("%a %d.%m. %H:%M")
            return h, m, label

        # 7-Tage Reset
        reset_h, reset_m, reset_label = _parse_reset(sd.get("resets_at"))
        # 5h-Fenster Reset
        fh_reset_h, fh_reset_m, fh_reset_label = _parse_reset(fh.get("resets_at"))

        if sd_pct < 50:
            tip = "Entspannt — alles möglich."
            tip_color = "#22c55e"
        elif sd_pct < 75:
            tip = "Moderat — große Features bewusst planen."
            tip_color = "#f59e0b"
        elif sd_pct < 90:
            tip = "Kritisch — nur kleine Fixes & kurze Sessions."
            tip_color = "#f97316"
        else:
            tip = "Fast leer — bis Reset auf das Nötigste beschränken."
            tip_color = "#ef4444"

        data = {
            "five_hour_pct": fh_pct,
            "five_hour_reset_hours": fh_reset_h,
            "five_hour_reset_minutes": fh_reset_m,
            "five_hour_reset_label": fh_reset_label,
            "seven_day_pct": sd_pct,
            "seven_day_rem": sd_rem,
            "reset_hours": reset_h,
            "reset_minutes": reset_m,
            "reset_label": reset_label,
            "tip": tip,
            "tip_color": tip_color,
            "plan_label": plan_label,
            "source": "anthropic_oauth"
        }
        _claude_quota_cache["ts"] = _t.time()
        _claude_quota_cache["data"] = data
        return data
    except _ue.HTTPError as e:
        if e.code == 429:
            try:
                ra = int(e.headers.get("Retry-After", "0") or 0)
            except Exception:
                ra = 0
            _claude_quota_cache["backoff_until"] = _t.time() + max(ra, 300)
        return _stale(str(e))
    except Exception as e:
        return _stale(str(e))


_KOSTEN_FILE = "/home/bolla/workspace/config/kosten.json"

_PLAN_INFO = {
    "max":         {"label": "Max Plan",  "betrag": 100.0, "einheit": "$/Monat"},
    "max_5x":      {"label": "Max Plan",  "betrag": 100.0, "einheit": "$/Monat"},
    "pro":         {"label": "Pro Plan",  "betrag": 20.0,  "einheit": "$/Monat"},
    "free":        {"label": "Free Plan", "betrag": 0.0,   "einheit": ""},
}

def get_kosten():
    try:
        with open(_KOSTEN_FILE, encoding="utf-8") as f:
            data = json.load(f)
        _kosten_inject_live(data)   # gemessene Verbräuche aus dem Ledger einspielen
        return data
    except Exception as e:
        return {"error": str(e)}

def _kosten_inject_live(data):
    """Überschreibt die Beträge der self-metered Konten mit den Live-Ledger-Summen
    des laufenden Monats. Manuelle Guthaben-Konten (PiAPI etc.) bleiben unberührt."""
    try:
        sums, counts = kosten_ledger_month_sums()
        monat = _MONATE_DE[datetime.now().month]
        # *_bestand = Portal-Stand vor Self-Metering (zählt zur Summe, nicht zur Bildzahl)
        gem = round(sums.get("gemini_image", 0.0) + sums.get("gemini_analyse", 0.0)
                    + sums.get("gemini_bestand", 0.0), 2)
        gem_n = counts.get("gemini_image", 0)
        mai = round(sums.get("mai_image", 0.0) + sums.get("mai_bestand", 0.0), 2)
        mai_n = counts.get("mai_image", 0)
        for k in data.get("konten", []):
            n = k.get("name", "")
            if n == "Gemini API Verbrauch":
                k["betrag"] = gem
                k["einheit"] = f"€ ({monat})"
                k["info"] = (f"{monat}: {gem:.2f}€ von 10€-Limit · {gem_n} Bilder gezählt "
                             f"(Bolla self-metered: Nano Banana {GEMINI_IMG_PREIS:.2f}€/Bild) · "
                             f"via Visa · Chris' manuelle Foundry-/Portal-Nutzung NICHT erfasst")
                k["aktualisiert"] = datetime.now().strftime("%Y-%m-%d")
            elif n.startswith("Azure AI Foundry"):
                if mai_n > 0:
                    k["betrag"] = mai
                    k["einheit"] = f"€ ({monat})"
                    k["info"] = (f"{monat}: {mai:.2f}€ · {mai_n} Bilder gezählt "
                                 f"(MAI-Image über Azure, ~{MAI_IMG_PREIS:.2f}€/Bild self-metered) · "
                                 f"manuelle Foundry-Playground-Nutzung NICHT erfasst")
                k["aktualisiert"] = datetime.now().strftime("%Y-%m-%d")
    except Exception:
        pass

def kosten_update_guthaben(name, betrag, info=None):
    try:
        with open(_KOSTEN_FILE, encoding="utf-8") as f:
            data = json.load(f)
        for k in data["konten"]:
            if k["name"] == name:
                k["betrag"] = betrag
                k["aktualisiert"] = datetime.now().strftime("%Y-%m-%d")
                if info is not None:
                    k["info"] = info
        data["zuletzt_geaendert"] = datetime.now().strftime("%Y-%m-%d")
        with open(_KOSTEN_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return {"ok": True}
    except Exception as e:
        return {"error": str(e)}


# ── Self-Metering: Bolla zählt jeden kostenpflichtigen API-Call selbst mit ──
# Google/Azure-Rechnungen sind nicht live per API-Key abrufbar + kommen verzögert.
# Self-Metering ist exakt für alles, was DURCH Bolla läuft, und sofort sichtbar.
_KOSTEN_LEDGER       = os.path.join(WORKSPACE, "data/api_kosten_ledger.json")
GEMINI_IMG_PREIS     = 0.04     # Nano Banana (gemini-2.5-flash-image) ~€/Bild
GEMINI_ANALYSE_PREIS = 0.0005   # Foto-Analyse ~€/Foto
MAI_IMG_PREIS        = 0.10     # MAI-Image-2.5 (Azure), Mittel von 0,08–0,13 €/Bild
_MONATE_DE = ["", "Januar", "Februar", "März", "April", "Mai", "Juni",
              "Juli", "August", "September", "Oktober", "November", "Dezember"]

def kosten_ledger_add(service, betrag, info=""):
    """Hängt einen Verbrauchsposten an den Ledger an (ein Eintrag pro API-Call)."""
    try:
        try:
            with open(_KOSTEN_LEDGER, encoding="utf-8") as f:
                eintraege = json.load(f)
        except Exception:
            eintraege = []
        eintraege.append({
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "datum": datetime.now().strftime("%Y-%m-%d"),
            "service": service,
            "betrag": round(float(betrag), 4),
            "info": info,
        })
        os.makedirs(os.path.dirname(_KOSTEN_LEDGER), exist_ok=True)
        with open(_KOSTEN_LEDGER, "w", encoding="utf-8") as f:
            json.dump(eintraege, f, ensure_ascii=False, indent=2)
    except Exception:
        pass   # Kosten-Tracking darf eine Bildgenerierung NIE blockieren

def kosten_ledger_month_sums(yyyymm=None):
    """Summen + Call-Anzahl pro Service für den angegebenen Monat (default: laufender)."""
    if yyyymm is None:
        yyyymm = datetime.now().strftime("%Y-%m")
    sums, counts = {}, {}
    try:
        with open(_KOSTEN_LEDGER, encoding="utf-8") as f:
            for e in json.load(f):
                if e.get("datum", "").startswith(yyyymm):
                    s = e.get("service", "?")
                    sums[s] = round(sums.get(s, 0.0) + e.get("betrag", 0.0), 4)
                    counts[s] = counts.get(s, 0) + 1
    except Exception:
        pass
    return sums, counts


def token_budget_snapshot():
    """Samstags-Reset: speichert aktuellen total_output als neuen Wochenstart."""
    try:
        tok = get_token_usage()
        total_out = tok["total"]["output"]
        with open(_TB_FILE, encoding="utf-8") as f:
            cfg = json.load(f)

        # Limit aus letzter Woche berechnen falls möglich
        old_start = cfg.get("week_start_output", 0)
        week_used = total_out - old_start
        history = cfg.get("history", [])
        history.append({
            "week_start": cfg.get("week_start_date"),
            "output_used": week_used,
            "pct_of_limit": round(week_used / cfg.get("estimated_limit_output", 2000000) * 100, 1)
        })
        # Limit nach 3+ Wochen aus Maximalwert der letzten 4 Wochen schätzen
        if len(history) >= 3:
            recent_used = [h["output_used"] for h in history[-4:]]
            new_limit = int(max(recent_used) * 1.1)  # 10% Puffer
            cfg["estimated_limit_output"] = new_limit

        cfg["week_start_output"] = total_out
        cfg["week_start_date"] = datetime.now().strftime("%Y-%m-%d")
        cfg["history"] = history[-12:]  # max 12 Wochen History

        with open(_TB_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)

        return {"ok": True, "new_start": total_out, "week_used": week_used}
    except Exception as e:
        return {"error": str(e)}


def _run_claude_stream(cmd, tmp_path=None):
    """Hilfsgenerator: führt claude-Kommando aus und liefert JSON-Events.
    Schickt alle 10s ein Heartbeat-Event, wenn Claude gerade still ist —
    sonst kappen Cloudflare/Mobilfunk die stille Streaming-Leitung (network error)."""
    import subprocess, select
    proc = None
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            cwd=os.path.expanduser("~"),
        )
        while True:
            rlist, _, _ = select.select([proc.stdout], [], [], 10)
            if not rlist:
                # 10s keine Daten -> Heartbeat, damit die Leitung warm bleibt
                yield {"type": "ping"}
                continue
            line = proc.stdout.readline()
            if line == "":
                break  # EOF -> Claude fertig
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                yield {"type": "raw", "text": line}
        proc.wait(timeout=5)
        if proc.returncode != 0:
            err = proc.stderr.read() if proc.stderr else ""
            yield {"type": "error", "error": err.strip() or f"Exit {proc.returncode}", "returncode": proc.returncode}
    except Exception as e:
        yield {"type": "error", "error": str(e)}
    finally:
        if proc and proc.poll() is None:
            proc.kill()
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except:
                pass


def bolla_chat_stream(message, session_id=None, image_b64=None):
    """Streamt Claude-Code-Events als Generator. Jeder yield ist ein JSON-Objekt.
    Bei ungültiger session_id wird automatisch ohne Resume neu gestartet."""
    import tempfile, base64, shutil
    claude_bin = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")

    tmp_path = None
    if image_b64:
        try:
            img_data = base64.b64decode(image_b64)
            tmp = tempfile.NamedTemporaryFile(suffix=".png", prefix="bolla_img_", delete=False)
            tmp.write(img_data)
            tmp.close()
            tmp_path = tmp.name
            message = f"Schau dir das Bild an: {tmp_path}\n\n{message}" if message else f"Beschreibe was du in diesem Bild siehst: {tmp_path}"
        except Exception as e:
            print(f"Bild-Fehler: {e}")

    full_msg = f"[MC-UI] {message}" if message else message

    # Sofort ein Event senden, damit Cloudflare kein 524-Timeout schickt
    yield {"type": "system", "status": "started"}

    if session_id:
        cmd = [claude_bin, "-p", "--output-format", "stream-json", "--verbose", "--resume", session_id, full_msg]
        # Direkt streamen (kein list() mehr), Resume-Fehler werden on-the-fly erkannt
        had_success = False
        resume_error = None
        for event in _run_claude_stream(cmd, tmp_path=None):
            etype = event.get("type")
            if etype in ("assistant", "result"):
                had_success = True
            if etype == "error" and not had_success:
                resume_error = event
                break
            yield event
        if resume_error:
            err = resume_error.get("error", "")
            if "session" in err.lower() or "resume" in err.lower() or "not found" in err.lower() or resume_error.get("returncode", 0) != 0:
                yield {"type": "system", "text": "⚠️ Alte Session abgelaufen — starte frischen Chat"}
                cmd_fresh = [claude_bin, "-p", "--output-format", "stream-json", "--verbose", full_msg]
                yield from _run_claude_stream(cmd_fresh, tmp_path=tmp_path)
                return
            else:
                yield resume_error
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except:
                pass
    else:
        cmd = [claude_bin, "-p", "--output-format", "stream-json", "--verbose", full_msg]
        yield from _run_claude_stream(cmd, tmp_path=tmp_path)


def azure_list_voices():
    """Holt die Stimmen-Liste von Azure."""
    cfg = azure_speech_config()
    if not cfg:
        return {"error": "Azure Speech nicht konfiguriert. Key in config/azure_speech.json eintragen."}
    import urllib.request
    url = f"https://{cfg['region']}.tts.speech.microsoft.com/cognitiveservices/voices/list"
    req = urllib.request.Request(url, headers={"Ocp-Apim-Subscription-Key": cfg["key"]})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            voices = json.loads(r.read())
        # Filtern: nur DE + EN, neural, kompakte Form
        filtered = [
            {
                "name": v["ShortName"],
                "display": v.get("LocalName", v["ShortName"]),
                "locale": v["Locale"],
                "gender": v["Gender"],
                "styles": v.get("StyleList", []),
            }
            for v in voices
            if v.get("VoiceType") == "Neural" and (v["Locale"].startswith("de-") or v["Locale"].startswith("en-"))
        ]
        filtered.sort(key=lambda x: (not x["locale"].startswith("de-"), x["locale"], x["name"]))
        return {"voices": filtered, "default": cfg.get("default_voice", "de-DE-SeraphinaMultilingualNeural")}
    except Exception as e:
        return {"error": str(e)}


def azure_tts(text, voice, rate_percent=0):
    """Synthetisiert Text → MP3-Bytes. Gibt (bytes, error) zurück."""
    cfg = azure_speech_config()
    if not cfg:
        return None, "Azure Speech nicht konfiguriert"
    import urllib.request
    # SSML escapen
    def esc(s):
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    rate_sign = "+" if rate_percent >= 0 else ""
    locale = "-".join(voice.split("-")[:2]) if "-" in voice else "de-DE"
    ssml = (
        f"<speak version='1.0' xml:lang='{locale}'>"
        f"<voice name='{voice}'>"
        f"<prosody rate='{rate_sign}{int(rate_percent)}%'>{esc(text)}</prosody>"
        f"</voice></speak>"
    )
    url = f"https://{cfg['region']}.tts.speech.microsoft.com/cognitiveservices/v1"
    req = urllib.request.Request(
        url,
        data=ssml.encode("utf-8"),
        headers={
            "Ocp-Apim-Subscription-Key": cfg["key"],
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
            "User-Agent": "bolla-mission-control",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read(), None
    except Exception as e:
        return None, str(e)


# ============ ADB / SURFACE ============
def _adb_run(args, timeout=15, device=None):
    import subprocess
    try:
        cmd = ["adb"]
        if device:
            cmd += ["-s", device]
        cmd += list(args)
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr.decode("utf-8", "replace").strip()
    except subprocess.TimeoutExpired:
        return -1, b"", "Timeout — Gerät nicht erreichbar?"
    except FileNotFoundError:
        return -2, b"", "adb nicht installiert"

def adb_devices():
    rc, out, err = _adb_run(["devices"], timeout=5)
    if rc < 0:
        return {"devices": [], "error": err}
    devices = []
    for line in out.decode("utf-8", "replace").splitlines()[1:]:
        parts = line.strip().split()
        if len(parts) >= 2:
            dev = {"id": parts[0], "state": parts[1]}
            if dev["state"] == "device":
                mrc, mout, _ = _adb_run(["shell", "getprop", "ro.product.model"], timeout=5, device=dev["id"])
                if mrc == 0:
                    dev["model"] = mout.decode("utf-8", "replace").strip()
            devices.append(dev)
    return {"devices": devices, "error": None if rc == 0 else (err or "Fehler")}

def adb_packages(filter_str="", kind="all"):
    args = ["shell", "pm", "list", "packages"]
    if kind == "user":
        args.append("-3")
    elif kind == "system":
        args.append("-s")
    rc, out, err = _adb_run(args, timeout=15)
    if rc != 0:
        return {"packages": [], "error": err or "adb-Fehler"}
    pkgs = []
    f = (filter_str or "").lower().strip()
    for line in out.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if line.startswith("package:"):
            name = line[8:]
            if not f or f in name.lower():
                pkgs.append(name)
    pkgs.sort()
    return {"packages": pkgs, "count": len(pkgs), "error": None}

def adb_pair(host, code):
    host = (host or "").strip()
    code = (code or "").strip()
    if not host or not code:
        return {"ok": False, "error": "IP:Port und Code erforderlich"}
    if " " in host or "\n" in host or not code.isdigit() or len(code) != 6:
        return {"ok": False, "error": "Ungültige Eingabe (IP:Port und 6-stelliger Code erwartet)"}
    import subprocess
    try:
        r = subprocess.run(
            ["adb", "pair", host],
            input=(code + "\n").encode(),
            capture_output=True, timeout=15
        )
        msg = (r.stdout.decode("utf-8", "replace") + " " + r.stderr.decode("utf-8", "replace")).strip()
        ok = r.returncode == 0 and ("successfully" in msg.lower() or "paired" in msg.lower())
        return {"ok": ok, "message": msg, "error": None if ok else (msg or "Kopplung fehlgeschlagen")}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "Timeout — Duo nicht erreichbar?"}
    except FileNotFoundError:
        return {"ok": False, "error": "adb nicht installiert"}

def _adb_scan_ports(ip, lo=30000, hi=50000):
    """Offene TCP-Ports im Wireless-Debugging-Bereich (mDNS geht aus WSL2 nicht)."""
    import socket, concurrent.futures as cf
    def t(p):
        s = socket.socket(); s.settimeout(0.6)
        try:
            s.connect((ip, p)); return p
        except Exception:
            return None
        finally:
            s.close()
    with cf.ThreadPoolExecutor(400) as ex:
        return [p for p in ex.map(t, range(lo, hi)) if p]

def _adb_valid_ip(ip):
    import re
    return bool(re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", (ip or "").strip()))

def adb_pair_auto(ip, code):
    """Koppeln mit nur IP + Code: Kopplungs-Port per Scan finden, dann Connect-Port suchen,
    festen Port 5555 setzen und verbinden."""
    import subprocess
    ip = (ip or "").strip(); code = (code or "").strip()
    if not _adb_valid_ip(ip) or not code.isdigit() or len(code) != 6:
        return {"ok": False, "error": "IP und 6-stelliger Code erforderlich"}
    ports = _adb_scan_ports(ip)
    if not ports:
        return {"ok": False, "error": "Keine offenen Ports gefunden. Am Handy 'Debugging über WLAN' einschalten und den Kopplungs-Dialog offen lassen (Display an, gleiches WLAN)."}
    paired = None
    for p in ports:
        try:
            r = subprocess.run(["adb", "pair", f"{ip}:{p}"], input=(code + "\n").encode(),
                               capture_output=True, timeout=15)
            msg = (r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")).lower()
            if "successfully paired" in msg:
                paired = p; break
        except Exception:
            continue
    if not paired:
        return {"ok": False, "error": "Code abgelehnt (Code und Dialog müssen zusammenpassen — Dialog neu öffnen, neuen Code eingeben)."}
    res = adb_connect_auto(ip, skip_ports=[paired])
    if res.get("ok"):
        res["message"] = "Gekoppelt und verbunden: " + res.get("message", "")
    else:
        res["message"] = "Gekoppelt, aber Verbinden fehlgeschlagen: " + (res.get("error") or "")
        res["ok"] = False
    return res

def adb_connect_auto(ip, skip_ports=()):
    """Verbinden nur per IP: erst :5555, sonst Connect-Port suchen und 5555 wieder setzen."""
    ip = (ip or "").strip()
    if not _adb_valid_ip(ip):
        return {"ok": False, "error": "Ungültige IP"}
    def online(target):
        rc, out, _ = _adb_run(["devices"], timeout=5)
        for line in out.decode("utf-8", "replace").splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[0] == target and parts[1] == "device":
                return True
        return False
    _adb_run(["connect", f"{ip}:5555"], timeout=8)
    if online(f"{ip}:5555"):
        return {"ok": True, "message": f"{ip}:5555 verbunden"}
    for p in _adb_scan_ports(ip):
        if p in skip_ports:
            continue
        tgt = f"{ip}:{p}"
        _adb_run(["connect", tgt], timeout=8)
        import time; time.sleep(1.5)
        if online(tgt):
            _adb_run(["tcpip", "5555"], timeout=10, device=tgt)
            time.sleep(3)
            _adb_run(["connect", f"{ip}:5555"], timeout=8)
            _adb_run(["disconnect", tgt], timeout=5)
            if online(f"{ip}:5555"):
                return {"ok": True, "message": f"{ip}:5555 verbunden (Port neu gesetzt)"}
            return {"ok": True, "message": f"{tgt} verbunden"}
        _adb_run(["disconnect", tgt], timeout=5)
    return {"ok": False, "error": "Nicht erreichbar. Zuerst 'Koppeln' (Code vom Handy), oder am Handy 'Debugging über WLAN' einschalten."}

def adb_connect(host):
    host = (host or "").strip()
    if not host or " " in host or "\n" in host:
        return {"ok": False, "error": "Ungültige Adresse"}
    rc, out, err = _adb_run(["connect", host], timeout=10)
    msg = (out.decode("utf-8", "replace") + " " + err).strip()
    ok = rc == 0 and ("connected" in msg.lower() or "already" in msg.lower())
    if not ok and ("refused" in msg.lower() or "failed" in msg.lower()):
        error = ("Verbindung fehlgeschlagen. Falls das Duo neu gestartet wurde: "
                 "Port in WLAN-Debugging aktualisieren. Falls noch nie verbunden: "
                 "Entwickleroptionen → WLAN-Debugging → 'Gerät mit Kopplungscode koppeln' "
                 "→ Port + Code an Bolla schicken.")
    else:
        error = None if ok else (msg or "Verbindung fehlgeschlagen")
    return {"ok": ok, "message": msg, "error": error}

def adb_disconnect(host=""):
    args = ["disconnect"]
    if host:
        args.append(host)
    rc, out, err = _adb_run(args, timeout=5)
    return {"ok": rc == 0, "message": (out.decode("utf-8","replace") + " " + err).strip()}

def adb_screenshot(device=None):
    rc, png, err = _adb_run(["exec-out", "screencap", "-p"], timeout=15, device=device)
    if rc != 0 or not png:
        return None, err or "Screenshot fehlgeschlagen"
    return png, None

def adb_push(filename, remote_dir, data_bytes, device=None):
    import tempfile
    filename = (filename or "").strip()
    remote_dir = (remote_dir or "").strip()
    if not filename or "/" in filename or "\\" in filename or "\0" in filename:
        return {"ok": False, "error": "Ungültiger Dateiname"}
    if not remote_dir or "\n" in remote_dir or "\0" in remote_dir:
        return {"ok": False, "error": "Ungültiger Zielpfad"}
    if not data_bytes:
        return {"ok": False, "error": "Keine Daten"}
    with tempfile.NamedTemporaryFile(delete=False, suffix="_" + filename) as tf:
        tf.write(data_bytes)
        local = tf.name
    try:
        remote = remote_dir.rstrip("/") + "/" + filename
        rc, out, err = _adb_run(["push", local, remote], timeout=300, device=device)
        if rc != 0:
            return {"ok": False, "error": err or "Push fehlgeschlagen"}
        return {"ok": True, "message": f"→ {remote} ({len(data_bytes)} Bytes)", "bytes": len(data_bytes)}
    finally:
        try: os.unlink(local)
        except Exception: pass

def adb_ls(path="/storage/emulated/0"):
    import shlex
    path = (path or "/storage/emulated/0").strip() or "/"
    if any(c in path for c in "\n\r\0"):
        return {"error": "Ungültiger Pfad"}
    rc, out, err = _adb_run(["shell", f"ls -laL {shlex.quote(path)} 2>/dev/null || ls -la {shlex.quote(path)}"], timeout=15)
    if rc != 0:
        return {"error": err or "Pfad nicht lesbar"}
    entries = []
    for line in out.decode("utf-8", "replace").splitlines():
        line = line.rstrip()
        if not line or line.startswith("total "):
            continue
        parts = line.split(None, 7)
        if len(parts) < 8:
            continue
        perms = parts[0]
        raw_name = parts[7]
        # Broken symlinks (l?????????) haben nur 7 Felder vor dem Namen statt 8
        if raw_name.startswith("-> ") and len(parts) > 6:
            name = parts[6]
        else:
            name = raw_name.split(" -> ", 1)[0]
        if name in (".", "..", ""):
            continue
        # Unleserliche Einträge überspringen
        if perms.startswith("?") or "?" in perms[:10] and perms.count("?") > 3:
            continue
        if perms.startswith("d"):
            kind = "dir"
        elif perms.startswith("l"):
            kind = "link"
        else:
            kind = "file"
        try:
            size = int(parts[4])
        except Exception:
            size = 0
        entries.append({"name": name, "type": kind, "size": size})
    entries.sort(key=lambda e: (e["type"] == "file", e["name"].lower()))
    normalized = path.rstrip("/") or "/"
    if normalized == "/":
        parent = None
    else:
        parent = "/".join(normalized.split("/")[:-1]) or "/"
    return {"path": normalized, "parent": parent, "entries": entries, "error": None}

def adb_info(kind="device", device=None):
    kind = (kind or "device").strip().lower()
    if kind == "device":
        rc, out, err = _adb_run([
            "shell", "sh", "-c",
            "echo MODEL=$(getprop ro.product.model); "
            "echo MANUFACTURER=$(getprop ro.product.manufacturer); "
            "echo ANDROID=$(getprop ro.build.version.release); "
            "echo SDK=$(getprop ro.build.version.sdk); "
            "echo SIZE=$(wm size 2>/dev/null | grep -oE '[0-9]+x[0-9]+' | head -1)"
        ], timeout=10, device=device)
        if rc != 0:
            return {"error": err or "adb-Fehler"}
        props = {}
        for line in out.decode("utf-8", "replace").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                props[k.strip()] = v.strip()
        return {"kind": "device", "props": props, "error": None}
    if kind == "battery":
        rc, out, err = _adb_run(["shell", "dumpsys", "battery"], timeout=10, device=device)
        if rc != 0:
            return {"error": err or "adb-Fehler"}
        props = {}
        for line in out.decode("utf-8", "replace").splitlines():
            line = line.strip()
            if ":" in line:
                k, v = line.split(":", 1)
                props[k.strip().replace(" ", "_")] = v.strip()
        status_map = {"1":"Unbekannt","2":"Lädt","3":"Entlädt","4":"Nicht lädt","5":"Voll"}
        if "status" in props:
            props["status_text"] = status_map.get(props["status"], props["status"])
        return {"kind": "battery", "props": props, "error": None}
    if kind == "foreground":
        rc, out, err = _adb_run(["shell", "dumpsys", "activity", "activities"], timeout=10, device=device)
        if rc != 0:
            return {"error": err or "adb-Fehler"}
        import re
        text = out.decode("utf-8", "replace")
        for pattern in (r'mResumedActivity[^\n]*\{[^}]*\s+(\S+)/(\S+)', r'topResumedActivity[^\n]*\{[^}]*\s+(\S+)/(\S+)'):
            m = re.search(pattern, text)
            if m:
                pkg, act = m.group(1), m.group(2)
                if act.startswith("."):
                    act = pkg + act
                return {"kind": "foreground", "package": pkg, "activity": act, "error": None}
        return {"error": "Keine aktive App erkennbar"}
    return {"error": f"Unbekannter Info-Typ: {kind}"}

def adb_pull(remote, device=None):
    import tempfile
    remote = (remote or "").strip()
    if not remote or "\0" in remote or "\n" in remote:
        return None, "Ungültiger Pfad"
    with tempfile.NamedTemporaryFile(delete=False) as tf:
        local = tf.name
    try:
        rc, _, err = _adb_run(["pull", remote, local], timeout=120, device=device)
        if rc != 0:
            return None, err or "Pull fehlgeschlagen"
        with open(local, "rb") as f:
            data = f.read()
        return data, None
    finally:
        try: os.unlink(local)
        except Exception: pass

def _adb_latest_photo_path(device=None):
    """Pfad des zuletzt aufgenommenen Kamerafotos via MediaStore-Query (robust gegen
    abweichende Kameraordner), Fallback auf DCIM/Camera per Zeitstempel."""
    import re as _re
    rc, out, _err = _adb_run(
        ["shell", "content", "query", "--uri", "content://media/external/images/media",
         "--projection", "_data", "--sort", "date_added DESC"],
        timeout=15, device=device)
    if rc == 0 and out:
        m = _re.search(r"_data=(\S+\.(?:jpg|jpeg|png|heic|webp))", out.decode("utf-8", "replace"), _re.IGNORECASE)
        if m:
            return m.group(1), None
    rc, out, err = _adb_run(["shell", "ls", "-t", "/storage/emulated/0/DCIM/Camera"], timeout=15, device=device)
    if rc == 0 and out:
        lines = [l.strip() for l in out.decode("utf-8", "replace").splitlines() if l.strip()]
        if lines:
            return "/storage/emulated/0/DCIM/Camera/" + lines[0], None
    return None, err or "Kein Foto gefunden"

def _set_windows_clipboard_image(local_fpath):
    """Legt eine Bilddatei in die Windows-Zwischenablage (STA-PowerShell nötig)."""
    import subprocess as _sp, base64 as _b64
    try:
        winpath = _sp.run(["wslpath", "-w", local_fpath], capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return False
    if not winpath:
        return False
    winpath_ps = winpath.replace("'", "''")
    ps = (
        "$ProgressPreference='SilentlyContinue';"
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
        f"$img=[System.Drawing.Image]::FromFile('{winpath_ps}');"
        # Handy-Fotos tragen die Drehung nur als EXIF-Tag (0x0112) - .NET rendert sonst die rohen,
        # ungedrehten Pixel. Vor dem Clipboard-Transfer explizit anwenden.
        "if($img.PropertyIdList -contains 0x0112){"
        "$o=$img.GetPropertyItem(0x0112).Value[0];"
        "$rot=switch($o){3{'Rotate180FlipNone'}6{'Rotate90FlipNone'}8{'Rotate270FlipNone'}default{$null}};"
        "if($rot){$img.RotateFlip([System.Drawing.RotateFlipType]::$rot)}"
        "}"
        "[System.Windows.Forms.Clipboard]::SetImage($img);$img.Dispose();"
        "if([System.Windows.Forms.Clipboard]::ContainsImage()){'CLIPOK'}else{'CLIPFAIL'}"
    )
    enc = _b64.b64encode(ps.encode("utf-16-le")).decode()
    try:
        r = _sp.run(["/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe",
                     "-STA", "-NoProfile", "-EncodedCommand", enc],
                    capture_output=True, text=True, timeout=40)
        out = (r.stdout or "") + (r.stderr or "")
        return "CLIPOK" in out
    except Exception:
        return False

def adb_latest_photo_to_clipboard(device=None):
    """Neuestes Kamerafoto vom Handy holen und direkt in die Windows-Zwischenablage legen."""
    import uuid as _uuid
    remote, err = _adb_latest_photo_path(device)
    if not remote:
        return {"ok": False, "error": err or "Kein Foto gefunden"}
    data, err = adb_pull(remote, device)
    if not data:
        return {"ok": False, "error": err or "Pull fehlgeschlagen"}
    ext = os.path.splitext(remote)[1].lower() or ".jpg"
    clipdir = "/mnt/d/OneDrive/Bilder/Handy-Clip"
    try:
        os.makedirs(clipdir, exist_ok=True)
    except Exception:
        clipdir = os.path.join(WORKSPACE, "config/clipboard_images")
        os.makedirs(clipdir, exist_ok=True)
    fname = f"handy_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{_uuid.uuid4().hex[:4]}{ext}"
    fpath = os.path.join(clipdir, fname)
    with open(fpath, "wb") as f:
        f.write(data)
    clip_ok = _set_windows_clipboard_image(fpath)
    return {"ok": clip_ok, "filename": os.path.basename(remote), "saved_to": fpath,
            "message": ("✓ Foto ist in der Zwischenablage — jetzt Strg+V." if clip_ok
                        else "Foto gespeichert, aber Zwischenablage fehlgeschlagen.")}


# ═══════════════════════════════════════════════════════════
# FOTO-ANALYSE (LM Studio / Moondream)
# ═══════════════════════════════════════════════════════════

def _photo_load_results():
    os.makedirs(os.path.dirname(PHOTO_ANALYSIS_FILE), exist_ok=True)
    if os.path.exists(PHOTO_ANALYSIS_FILE):
        try:
            with open(PHOTO_ANALYSIS_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return []

def _photo_save_results(results):
    os.makedirs(os.path.dirname(PHOTO_ANALYSIS_FILE), exist_ok=True)
    with open(PHOTO_ANALYSIS_FILE, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

GEMINI_API_KEY_FILE = os.path.join(WORKSPACE, "config/gemini_api.json")
GEMINI_DAILY_LIMIT = 1500

def _gemini_api_key():
    try:
        with open(GEMINI_API_KEY_FILE) as f:
            return json.load(f).get("api_key", "")
    except Exception:
        return ""

GEMINI_MODELS = ["gemini-2.5-flash", "gemini-2.5-flash-lite"]

def _photo_analyze_one_gemini(image_path, prompt):
    import base64 as _b64, io, urllib.request as _ur
    key = _gemini_api_key()
    if not key:
        raise RuntimeError("Kein Gemini API-Key gefunden")
    try:
        from PIL import Image as _Img
        img = _Img.open(image_path)
        img.thumbnail((1024, 1024), _Img.LANCZOS)
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        img_b64 = _b64.b64encode(buf.getvalue()).decode()
    except ImportError:
        with open(image_path, "rb") as f:
            img_b64 = _b64.b64encode(f.read()).decode()
    payload = {
        "contents": [{"parts": [
            {"inline_data": {"mime_type": "image/jpeg", "data": img_b64}},
            {"text": prompt}
        ]}]
    }
    last_err = None
    for model in GEMINI_MODELS:
        try:
            req = _ur.Request(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}",
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"}
            )
            resp = json.loads(_ur.urlopen(req, timeout=60).read())
            return resp["candidates"][0]["content"]["parts"][0]["text"].strip()
        except _ur.HTTPError as e:
            last_err = e
            if e.code in (503, 429, 500):
                print(f"Gemini {model} → {e.code}, versuche nächstes Modell...")
                continue
            raise
    raise last_err

def _photo_analyze_one(image_path, prompt, model, lmstudio_url):
    import base64 as _b64, io
    ext = image_path.lower().rsplit(".", 1)[-1]
    mime = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
            "gif": "image/gif", "webp": "image/webp", "bmp": "image/bmp"}.get(ext, "image/jpeg")

    def _load_img(max_px=1024):
        try:
            from PIL import Image as _Img
            img = _Img.open(image_path)
            img.thumbnail((max_px, max_px), _Img.LANCZOS)
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85)
            return _b64.b64encode(buf.getvalue()).decode(), "image/jpeg"
        except ImportError:
            with open(image_path, "rb") as f:
                return _b64.b64encode(f.read()).decode(), mime

    import urllib.request as _ur

    def _call(img_b64, img_mime):
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": f"data:{img_mime};base64,{img_b64}"}},
                {"type": "text", "text": prompt}
            ]}],
            "max_tokens": 300,
            "temperature": 0.1
        }
        data = json.dumps(payload).encode()
        req = _ur.Request(f"{lmstudio_url}/v1/chat/completions", data=data,
                          headers={"Content-Type": "application/json"})
        resp = json.loads(_ur.urlopen(req, timeout=60).read())
        return resp["choices"][0]["message"]["content"].strip()

    img_b64, img_mime = _load_img(1024)
    try:
        return _call(img_b64, img_mime)
    except _ur.HTTPError as e:
        if e.code == 500:
            # Bild verkleinern und nochmal versuchen
            img_b64, img_mime = _load_img(512)
            return _call(img_b64, img_mime)
        raise

def _photo_worker(folder, prompt, model, lmstudio_url, throttle=2.0, engine="lmstudio"):
    global _photo_job
    import time as _time
    IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
    folders = folder if isinstance(folder, list) else [folder]
    all_files = []  # (fpath, base_folder)
    for f in folders:
        for root, _, files in os.walk(f):
            for fname in sorted(files):
                if os.path.splitext(fname.lower())[1] in IMAGE_EXTS:
                    all_files.append((os.path.join(root, fname), f))
    results = _photo_load_results()
    analyzed = {r["path"] for r in results}
    todo = [(fpath, base) for fpath, base in all_files if fpath not in analyzed]
    _photo_job["total"] = len(all_files)
    _photo_job["done"] = len(analyzed)
    _photo_job["errors"] = 0
    for fpath, base in todo:
        if _photo_job["stop"]:
            break
        try:
            if engine == "gemini":
                desc = _photo_analyze_one_gemini(fpath, prompt)
            else:
                desc = _photo_analyze_one(fpath, prompt, model, lmstudio_url)
            results.append({
                "path": fpath,
                "filename": os.path.basename(fpath),
                "folder": os.path.relpath(os.path.dirname(fpath), base),
                "description": desc,
                "analyzed_at": datetime.now().isoformat(),
                "engine": engine
            })
            _photo_save_results(results)
        except Exception as e:
            _photo_job["errors"] += 1
            err_detail = str(e)
            if hasattr(e, 'read'):
                try: err_detail += " | " + e.read().decode()[:200]
                except: pass
            print(f"Foto-Analyse Fehler [{engine}] {os.path.basename(fpath)}: {err_detail}")
            _photo_job["last_error"] = f"{os.path.basename(fpath)}: {err_detail[:120]}"
        _photo_job["done"] += 1
        if engine == "lmstudio" and throttle > 0 and not _photo_job["stop"]:
            _time.sleep(throttle)
    _photo_job["running"] = False

def get_lmstudio_config():
    """Findet die erreichbare LM Studio URL und das geladene Modell."""
    import subprocess as _sp, socket as _sock
    # Kandidaten: WSL2-Gateway + bekannte Windows-Interface-IPs
    candidates = []
    try:
        r = _sp.run(["ip", "route"], capture_output=True, text=True)
        for line in r.stdout.splitlines():
            if line.startswith("default"):
                candidates.append(line.split()[2])
    except Exception:
        pass
    candidates += ["10.5.0.2", "10.0.0.1", "192.168.1.1"]
    candidates = list(dict.fromkeys(candidates))  # deduplizieren

    for ip in candidates:
        try:
            s = _sock.create_connection((ip, 1234), timeout=1)
            s.close()
            base = f"http://{ip}:1234"
            # Geladenes Modell abfragen
            import urllib.request as _ur
            resp = json.loads(_ur.urlopen(f"{base}/v1/models", timeout=3).read())
            all_models = [m.get("id","") for m in resp.get("data", [])]
            PREFER = ["smolvlm", "moondream", "llava", "bakllava", "minicpm-v", "cogvlm", "internvl"]
            model = next((m for v in PREFER for m in all_models if v in m.lower()), \
                         all_models[0] if all_models else "moondream-2b-2025-04-14")
            return {"lmstudio_url": base, "model": model, "reachable": True, "all_models": all_models}
        except Exception:
            continue
    return {"lmstudio_url": "http://localhost:1234", "model": "smolvlm-500m-instruct", "reachable": False}

def photo_start(folder, prompt, model, lmstudio_url, throttle=2.0, engine="lmstudio"):
    global _photo_job
    if _photo_job["running"]:
        return {"error": "Analyse läuft bereits"}
    folders = folder if isinstance(folder, list) else [folder]
    folders = [os.path.expanduser(f) for f in folders]
    missing = [f for f in folders if not os.path.isdir(f)]
    if missing:
        return {"error": f"Ordner nicht gefunden: {missing[0]}"}
    try:
        throttle = float(throttle)
    except Exception:
        throttle = 2.0
    # Gemini: Limit-Check vor dem Start
    if engine == "gemini":
        IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
        results = _photo_load_results()
        analyzed = {r["path"] for r in results}
        todo_count = 0
        for f in folders:
            for root, _, files in os.walk(f):
                for fname in files:
                    fpath = os.path.join(root, fname)
                    if os.path.splitext(fname.lower())[1] in IMAGE_EXTS and fpath not in analyzed:
                        todo_count += 1
        if todo_count > GEMINI_DAILY_LIMIT:
            return {"error": f"Gemini-Tageslimit: {todo_count} Fotos zu analysieren, aber max. {GEMINI_DAILY_LIMIT}/Tag erlaubt. Bitte Ordner aufteilen oder LM Studio verwenden."}
        if not _gemini_api_key():
            return {"error": "Kein Gemini API-Key in config/gemini_api.json gefunden"}
    label = folders[0] if len(folders) == 1 else f"{len(folders)} Ordner"
    _photo_job = {"running": True, "total": 0, "done": 0, "errors": 0, "stop": False, "folder": label, "engine": engine}
    import threading
    threading.Thread(target=_photo_worker, args=(folders, prompt, model, lmstudio_url, throttle, engine), daemon=True).start()
    return {"ok": True}

def photo_thumb(path):
    import base64 as _b64, io
    path = os.path.realpath(os.path.expanduser(path))
    allowed = ["/mnt/d/", "/mnt/c/Users/", os.path.expanduser("~/")]
    if not any(path.startswith(a) for a in allowed):
        return None, "Pfad nicht erlaubt"
    if not os.path.isfile(path):
        return None, "Datei nicht gefunden"
    try:
        from PIL import Image
        img = Image.open(path)
        img.thumbnail((240, 240), Image.LANCZOS)
        if img.mode in ("RGBA", "P"):
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=75)
        ext = "jpeg"
        return _b64.b64encode(buf.getvalue()).decode(), ext
    except ImportError:
        pass
    except Exception as e:
        return None, str(e)
    # Fallback: Datei direkt senden
    with open(path, "rb") as f:
        raw = f.read()
    ext = path.lower().rsplit(".", 1)[-1]
    if ext in ("jpg", "jpeg"):
        ext = "jpeg"
    elif ext == "png":
        ext = "png"
    else:
        ext = "jpeg"
    return _b64.b64encode(raw).decode(), ext


def photo_search(query):
    """German/any-language query → Claude expands to English terms → filter results."""
    if not query or not query.strip():
        return {"results": [], "terms": []}
    results = _photo_load_results()
    if not results:
        return {"results": [], "terms": [], "no_data": True}

    prompt = (
        "You are a photo search assistant. The user wants to find photos described in English.\n"
        "The user's search query may be in any language (often German).\n"
        "Return a JSON array of English search terms that would appear in a casual photo description.\n"
        "IMPORTANT rules:\n"
        "- Always include the BASIC/SIMPLE English word(s) for the concept first (e.g. 'wood' before 'timber')\n"
        "- Then add a few specific variants (e.g. 'firewood', 'wooden', 'log')\n"
        "- Photo descriptions use everyday language, not technical terms\n"
        "- 5-8 terms, simple first, specific last\n\n"
        f"User query: {query}\n\n"
        "Respond with ONLY a JSON array of strings. Example for 'Holz':\n"
        '[\"wood\", \"wooden\", \"firewood\", \"log\", \"timber\", \"pile of wood\", \"log cabin\"]'
    )
    try:
        r = subprocess.run([CLAUDE_BIN, "-p", prompt], capture_output=True, text=True, timeout=20)
        raw = (r.stdout or "").strip()
        import re as _re
        m = _re.search(r'\[.*?\]', raw, _re.DOTALL)
        if m:
            import json as _json
            terms = _json.loads(m.group())
            terms = [t.lower().strip() for t in terms if isinstance(t, str) and t.strip()]
        else:
            terms = [query.lower().strip()]
    except Exception:
        terms = [query.lower().strip()]

    import re as _re2
    matched = []
    # Kurze Begriffe (< 4 Zeichen) nur mit Word-Boundary matchen um False Positives zu vermeiden
    patterns = []
    for t in terms:
        if len(t) < 4:
            patterns.append(_re2.compile(r'\b' + _re2.escape(t) + r'\b', _re2.IGNORECASE))
        else:
            patterns.append(_re2.compile(_re2.escape(t), _re2.IGNORECASE))
    for r in results:
        desc = (r.get("description") or "")
        if any(p.search(desc) for p in patterns):
            matched.append(r)
    return {"results": matched, "terms": terms}


# ─── KI-Korrektur Excel-Klassenliste ─────────────────────────────────────────

def _excel_path(klasse, fach):
    import re as _re
    k = _re.sub(r'[^\w]', '_', klasse.strip())
    f = _re.sub(r'[^\w]', '_', fach.strip())
    return os.path.join(KORREKTUR_DIR, f"Klasse_{k}_{f}.xlsx")

def _parse_note_num(note_str):
    import re as _re
    m = _re.search(r'\b([1-6])\b', str(note_str or ''))
    return int(m.group(1)) if m else None

def _read_ka_students(ws):
    """Liest Schüler aus KA-Sheet (Zeilen 4–33)."""
    students = []
    for row_num in range(4, 34):
        vn = ws.cell(row=row_num, column=1).value
        nn = ws.cell(row=row_num, column=2).value
        nt = ws.cell(row=row_num, column=3).value
        if vn and str(vn).strip():
            students.append({
                'vorname': str(vn).strip(),
                'nachname': str(nn or '').strip(),
                'note': str(nt) if nt is not None else '',
            })
    return students

def _write_ka_sheet(ws, klasse, fach, ka_nr, thema, students):
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    HDR  = PatternFill("solid", fgColor="1E3A5F")
    SUB  = PatternFill("solid", fgColor="0F2538")
    COL  = PatternFill("solid", fgColor="16304F")
    AVG  = PatternFill("solid", fgColor="12243A")
    EVEN = PatternFill("solid", fgColor="0D1B2E")
    ODD  = PatternFill("solid", fgColor="0A1520")
    thin = Side(style='thin', color='2A4060')
    bd   = Border(left=thin, right=thin, top=thin, bottom=thin)
    GCOL = {1:"16A34A",2:"86EFAC",3:"FDE68A",4:"FCA5A5",5:"EF4444",6:"991B1B"}

    ws.delete_rows(1, ws.max_row or 1)

    # Zeile 1: Titel
    ws.merge_cells('A1:C1')
    c = ws['A1']
    c.value = f"Klasse {klasse}  ·  {fach}  ·  Klassenarbeit {ka_nr}"
    c.font = Font(bold=True, size=13, color="E2E8F0", name='Calibri')
    c.fill = HDR; c.alignment = Alignment(horizontal='center', vertical='center')
    ws.row_dimensions[1].height = 24

    # Zeile 2: Thema
    ws.merge_cells('A2:C2')
    c = ws['A2']
    c.value = f"Thema: {thema or '—'}"
    c.font = Font(italic=True, size=11, color="94A3B8", name='Calibri')
    c.fill = SUB; c.alignment = Alignment(horizontal='left', vertical='center', indent=1)
    ws.row_dimensions[2].height = 18

    # Zeile 3: Spaltenköpfe
    for col, lbl, align in [(1,'Vorname','left'),(2,'Nachname','left'),(3,'Note','center')]:
        c = ws.cell(row=3, column=col, value=lbl)
        c.font = Font(bold=True, size=11, color="FFFFFF", name='Calibri')
        c.fill = COL; c.border = bd
        c.alignment = Alignment(horizontal=align, vertical='center',
                                 indent=1 if align=='left' else 0)
    ws.row_dimensions[3].height = 20

    # Schülerzeilen 4–33
    notes = []
    for i in range(30):
        row = i + 4
        fill = EVEN if i % 2 == 0 else ODD
        s = students[i] if i < len(students) else {}
        vn, nn, nt_raw = s.get('vorname',''), s.get('nachname',''), s.get('note','')
        nt_num = _parse_note_num(nt_raw) if nt_raw else None
        if nt_num: notes.append(nt_num)

        ws.cell(row=row,column=1,value=vn or None).font = Font(size=11,name='Calibri',color="CBD5E1")
        ws.cell(row=row,column=1).fill = fill; ws.cell(row=row,column=1).border = bd
        ws.cell(row=row,column=1).alignment = Alignment(indent=1)
        ws.cell(row=row,column=2,value=nn or None).font = Font(size=11,name='Calibri',color="CBD5E1")
        ws.cell(row=row,column=2).fill = fill; ws.cell(row=row,column=2).border = bd
        ws.cell(row=row,column=2).alignment = Alignment(indent=1)

        c3 = ws.cell(row=row, column=3, value=nt_num or (nt_raw or None))
        c3.font = Font(size=12, bold=bool(nt_num), name='Calibri',
                       color="000000" if nt_num else "94A3B8")
        c3.fill = PatternFill("solid",fgColor=GCOL[nt_num]) if nt_num else fill
        c3.border = bd; c3.alignment = Alignment(horizontal='center')
        ws.row_dimensions[row].height = 18

    # Zeile 34: Durchschnitt
    avg = round(sum(notes)/len(notes), 2) if notes else None
    ws.cell(row=34,column=1,value=None).fill = AVG; ws.cell(row=34,column=1).border = bd
    ws.cell(row=34,column=2,value=f"Ø Durchschnitt  ({len(notes)} Schüler)").font = Font(bold=True,size=11,color="94A3B8",name='Calibri')
    ws.cell(row=34,column=2).fill = AVG; ws.cell(row=34,column=2).border = bd
    ws.cell(row=34,column=2).alignment = Alignment(horizontal='right')
    ws.cell(row=34,column=3,value=avg).font = Font(bold=True,size=13,color="F59E0B",name='Calibri')
    ws.cell(row=34,column=3).fill = AVG; ws.cell(row=34,column=3).border = bd
    ws.cell(row=34,column=3).alignment = Alignment(horizontal='center')
    ws.row_dimensions[34].height = 22

    ws.column_dimensions['A'].width = 18
    ws.column_dimensions['B'].width = 22
    ws.column_dimensions['C'].width = 9
    ws.freeze_panes = 'A4'

def _write_uebersicht_sheet(wb, klasse, fach):
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    ws = wb["Übersicht"]
    ws.delete_rows(1, ws.max_row or 1)
    HDR  = PatternFill("solid", fgColor="1E3A5F")
    COL  = PatternFill("solid", fgColor="16304F")
    AVG  = PatternFill("solid", fgColor="12243A")
    EVEN = PatternFill("solid", fgColor="0D1B2E")
    ODD  = PatternFill("solid", fgColor="0A1520")
    thin = Side(style='thin', color='2A4060')
    bd   = Border(left=thin, right=thin, top=thin, bottom=thin)
    GCOL = {1:"16A34A",2:"86EFAC",3:"FDE68A",4:"FCA5A5",5:"EF4444",6:"991B1B"}

    # Alle Schüler aus allen KA-Sheets zusammenführen
    all_students = {}
    for ka_nr in range(1, 5):
        ka_name = f"KA {ka_nr}"
        if ka_name not in wb.sheetnames:
            continue
        for s in _read_ka_students(wb[ka_name]):
            key = (s['vorname'].lower(), s['nachname'].lower())
            if key not in all_students:
                all_students[key] = {'vorname':s['vorname'],'nachname':s['nachname'],
                                     'ka1':None,'ka2':None,'ka3':None,'ka4':None}
            all_students[key][f'ka{ka_nr}'] = s.get('note') or None

    rows = sorted(all_students.values(), key=lambda s:(s['nachname'].lower(),s['vorname'].lower()))

    # Zeile 1: Titel
    ws.merge_cells('A1:G1')
    c = ws['A1']
    c.value = f"Klasse {klasse}  ·  {fach}  ·  Jahresübersicht"
    c.font = Font(bold=True,size=13,color="E2E8F0",name='Calibri')
    c.fill = HDR; c.alignment = Alignment(horizontal='center',vertical='center')
    ws.row_dimensions[1].height = 24

    # Zeile 2: Spaltenköpfe
    for col, lbl in enumerate(['Vorname','Nachname','KA 1','KA 2','KA 3','KA 4','Ø Gesamt'],1):
        c = ws.cell(row=2, column=col, value=lbl)
        c.font = Font(bold=True,size=11,color="FFFFFF",name='Calibri')
        c.fill = COL; c.border = bd
        c.alignment = Alignment(horizontal='center' if col>2 else 'left',
                                 vertical='center', indent=1 if col<=2 else 0)
    ws.row_dimensions[2].height = 20

    # Schülerzeilen
    for i, s in enumerate(rows[:30]):
        row = i + 3
        fill = EVEN if i%2==0 else ODD
        ws.cell(row=row,column=1,value=s['vorname']).font = Font(size=11,name='Calibri',color="CBD5E1")
        ws.cell(row=row,column=1).fill = fill; ws.cell(row=row,column=1).border = bd
        ws.cell(row=row,column=1).alignment = Alignment(indent=1)
        ws.cell(row=row,column=2,value=s['nachname']).font = Font(size=11,name='Calibri',color="CBD5E1")
        ws.cell(row=row,column=2).fill = fill; ws.cell(row=row,column=2).border = bd
        ws.cell(row=row,column=2).alignment = Alignment(indent=1)
        ka_notes = []
        for j, ka_key in enumerate(['ka1','ka2','ka3','ka4'],3):
            nt_raw = s.get(ka_key)
            nt_num = _parse_note_num(nt_raw) if nt_raw else None
            if nt_num: ka_notes.append(nt_num)
            c = ws.cell(row=row,column=j,value=nt_num or (nt_raw or None))
            c.font = Font(size=12,bold=bool(nt_num),name='Calibri')
            c.fill = PatternFill("solid",fgColor=GCOL[nt_num]) if nt_num else fill
            c.border = bd; c.alignment = Alignment(horizontal='center')
        avg_s = round(sum(ka_notes)/len(ka_notes),2) if ka_notes else None
        c = ws.cell(row=row,column=7,value=avg_s)
        c.font = Font(size=12,bold=True,name='Calibri',color="F59E0B" if avg_s else "94A3B8")
        c.fill = fill; c.border = bd; c.alignment = Alignment(horizontal='center')
        ws.row_dimensions[row].height = 18

    # Leere Zeilen bis Zeile 32
    for row in range(len(rows)+3, 33):
        fill = EVEN if (row-3)%2==0 else ODD
        for col in range(1,8):
            c = ws.cell(row=row,column=col,value=None)
            c.fill = fill; c.border = bd
        ws.row_dimensions[row].height = 18

    # Zeile 33: Klassendurchschnitt
    by_ka = {1:[],2:[],3:[],4:[]}
    for s in rows:
        for ka_nr in range(1,5):
            n = _parse_note_num(s.get(f'ka{ka_nr}'))
            if n: by_ka[ka_nr].append(n)
    ws.cell(row=33,column=1,value=None).fill = AVG; ws.cell(row=33,column=1).border = bd
    ws.cell(row=33,column=2,value="Ø Klassendurchschnitt").font = Font(bold=True,size=11,color="94A3B8",name='Calibri')
    ws.cell(row=33,column=2).fill = AVG; ws.cell(row=33,column=2).border = bd
    ws.cell(row=33,column=2).alignment = Alignment(horizontal='right')
    for j, ka_nr in enumerate(range(1,5),3):
        ns = by_ka[ka_nr]
        av = round(sum(ns)/len(ns),2) if ns else None
        c = ws.cell(row=33,column=j,value=av)
        c.font = Font(bold=True,size=12,color="F59E0B" if av else "94A3B8",name='Calibri')
        c.fill = AVG; c.border = bd; c.alignment = Alignment(horizontal='center')
    flat = [n for ns in by_ka.values() for n in ns]
    ov = round(sum(flat)/len(flat),2) if flat else None
    c = ws.cell(row=33,column=7,value=ov)
    c.font = Font(bold=True,size=13,color="F59E0B" if ov else "94A3B8",name='Calibri')
    c.fill = AVG; c.border = bd; c.alignment = Alignment(horizontal='center')
    ws.row_dimensions[33].height = 22

    ws.column_dimensions['A'].width = 18; ws.column_dimensions['B'].width = 22
    for col in ['C','D','E','F','G']: ws.column_dimensions[col].width = 9
    ws.freeze_panes = 'A3'

def excel_upsert_student(klasse, fach, ka_nr, thema, vorname, nachname, note_str):
    """Schüler in Klassenlisten-Excel eintragen oder aktualisieren."""
    from openpyxl import Workbook, load_workbook
    os.makedirs(KORREKTUR_DIR, exist_ok=True)
    fpath = _excel_path(klasse, fach)

    if os.path.exists(fpath):
        wb = load_workbook(fpath)
    else:
        wb = Workbook()
        if 'Sheet' in wb.sheetnames: del wb['Sheet']
        for n in range(1,5): wb.create_sheet(f"KA {n}")
        wb.create_sheet("Übersicht")

    for n in range(1,5):
        if f"KA {n}" not in wb.sheetnames: wb.create_sheet(f"KA {n}")
    if "Übersicht" not in wb.sheetnames: wb.create_sheet("Übersicht")

    ka_name = f"KA {ka_nr}"
    ws = wb[ka_name]
    students = _read_ka_students(ws)

    # Thema aus bestehendem Sheet lesen falls nicht übergeben
    if not thema:
        existing = str(ws.cell(row=2, column=1).value or "")
        thema = existing.replace('Thema: ','').replace('Thema:','').strip() or ""

    # Upsert
    key = (vorname.strip().lower(), nachname.strip().lower())
    updated = False
    for s in students:
        if (s['vorname'].lower(), s['nachname'].lower()) == key:
            s['note'] = note_str; updated = True; break
    if not updated:
        students.append({'vorname':vorname.strip(),'nachname':nachname.strip(),'note':note_str})
    students.sort(key=lambda s:(s['nachname'].lower(),s['vorname'].lower()))

    _write_ka_sheet(ws, klasse, fach, ka_nr, thema, students)
    _write_uebersicht_sheet(wb, klasse, fach)
    wb.active = wb[ka_name]
    wb.save(fpath)
    return fpath


# ===== World Monitor (System > World Monitor) =====
FIRMS_CRED_FILE = os.path.join(WORKSPACE, "config/firms_credentials.json")
ACLED_CRED_FILE = os.path.join(WORKSPACE, "config/acled_credentials.json")
WM_FLIGHTROUTE_CACHE_FILE = os.path.join(WORKSPACE, "config/wm_flightroutes_cache.json")
WM_AIRPORTCOORD_CACHE_FILE = os.path.join(WORKSPACE, "config/wm_airportcoords_cache.json")
_wm_cache = {}  # key -> (expires_ts, data)

# ICAO-Code -> "Stadt, Land" fuer die wichtigsten internationalen Flughaefen (keine Vollstaendigkeit,
# nur die grossen Hubs + alles was man in DE/EU auf Anzeigetafeln sieht). Unbekannte Codes -> roher ICAO-Code.
WM_AIRPORTS = {
    # Deutschland
    "EDDF": "Frankfurt, Germany", "EDDM": "Munich, Germany", "EDDB": "Berlin, Germany",
    "EDDH": "Hamburg, Germany", "EDDL": "Duesseldorf, Germany", "EDDK": "Cologne, Germany",
    "EDDS": "Stuttgart, Germany", "EDDN": "Nuremberg, Germany", "EDDW": "Bremen, Germany",
    "EDDP": "Leipzig, Germany", "EDDV": "Hanover, Germany", "EDDG": "Muenster/Osnabrueck, Germany",
    "EDLW": "Dortmund, Germany", "EDDC": "Dresden, Germany",
    # Oesterreich / Schweiz
    "LOWW": "Vienna, Austria", "LOWS": "Salzburg, Austria", "LOWI": "Innsbruck, Austria",
    "LSZH": "Zurich, Switzerland", "LSGG": "Geneva, Switzerland", "LSZB": "Bern, Switzerland",
    # Grossbritannien / Irland
    "EGLL": "London Heathrow, UK", "EGKK": "London Gatwick, UK", "EGSS": "London Stansted, UK",
    "EGLC": "London City, UK", "EGCC": "Manchester, UK", "EGPH": "Edinburgh, UK",
    "EGPF": "Glasgow, UK", "EGGD": "Bristol, UK", "EIDW": "Dublin, Ireland",
    # Frankreich / Benelux
    "LFPG": "Paris Charles de Gaulle, France", "LFPO": "Paris Orly, France", "LFMN": "Nice, France",
    "LFML": "Marseille, France", "LFLL": "Lyon, France", "LFBO": "Toulouse, France",
    "EBBR": "Brussels, Belgium", "EHAM": "Amsterdam, Netherlands", "ELLX": "Luxembourg",
    # Spanien / Portugal / Italien
    "LEMD": "Madrid, Spain", "LEBL": "Barcelona, Spain", "LEPA": "Palma de Mallorca, Spain",
    "LEMG": "Malaga, Spain", "LEAL": "Alicante, Spain", "LPPT": "Lisbon, Portugal",
    "LPPR": "Porto, Portugal", "LIRF": "Rome Fiumicino, Italy", "LIMC": "Milan Malpensa, Italy",
    "LIME": "Bergamo, Italy", "LIRN": "Naples, Italy", "LICJ": "Palermo, Italy", "LIPZ": "Venice, Italy",
    # Skandinavien / Baltikum
    "EKCH": "Copenhagen, Denmark", "ENGM": "Oslo, Norway", "ESSA": "Stockholm, Sweden",
    "EFHK": "Helsinki, Finland", "EETN": "Tallinn, Estonia", "EVRA": "Riga, Latvia", "EYVI": "Vilnius, Lithuania",
    # Osteuropa / Balkan / Tuerkei
    "EPWA": "Warsaw, Poland", "EPKK": "Krakow, Poland", "LKPR": "Prague, Czechia",
    "LHBP": "Budapest, Hungary", "LROP": "Bucharest, Romania", "LBSF": "Sofia, Bulgaria",
    "LDZA": "Zagreb, Croatia", "LWSK": "Skopje, North Macedonia", "LYBE": "Belgrade, Serbia",
    "LTFM": "Istanbul, Turkey", "LTFJ": "Istanbul Sabiha Gokcen, Turkey", "LTAI": "Antalya, Turkey",
    "LTBS": "Dalaman, Turkey", "LTAC": "Ankara, Turkey", "LGAV": "Athens, Greece", "LGIR": "Heraklion, Greece",
    "UUEE": "Moscow Sheremetyevo, Russia", "UUDD": "Moscow Domodedovo, Russia", "UKBB": "Kyiv, Ukraine",
    # Naher Osten
    "OMDB": "Dubai, UAE", "OMAA": "Abu Dhabi, UAE", "OTHH": "Doha, Qatar", "OERK": "Riyadh, Saudi Arabia",
    "OEJN": "Jeddah, Saudi Arabia", "OKBK": "Kuwait City, Kuwait", "OBBI": "Bahrain",
    "LLBG": "Tel Aviv, Israel", "OJAI": "Amman, Jordan", "OIIE": "Tehran, Iran",
    # Afrika
    "HECA": "Cairo, Egypt", "FACT": "Cape Town, South Africa", "FAOR": "Johannesburg, South Africa",
    "HKJK": "Nairobi, Kenya", "GMMN": "Casablanca, Morocco", "DTTA": "Tunis, Tunisia", "DAAG": "Algiers, Algeria",
    "DNMM": "Lagos, Nigeria", "HAAB": "Addis Ababa, Ethiopia",
    # Nordamerika
    "KJFK": "New York JFK, USA", "KLGA": "New York LaGuardia, USA", "KEWR": "Newark, USA",
    "KLAX": "Los Angeles, USA", "KORD": "Chicago, USA", "KATL": "Atlanta, USA", "KDFW": "Dallas, USA",
    "KDEN": "Denver, USA", "KSFO": "San Francisco, USA", "KSEA": "Seattle, USA", "KMIA": "Miami, USA",
    "KBOS": "Boston, USA", "KIAD": "Washington Dulles, USA", "KIAH": "Houston, USA", "KPHX": "Phoenix, USA",
    "KLAS": "Las Vegas, USA", "KMCO": "Orlando, USA", "KMSP": "Minneapolis, USA", "KDTW": "Detroit, USA",
    "KCLT": "Charlotte, USA", "KPHL": "Philadelphia, USA", "KDCA": "Washington Reagan, USA",
    "KBWI": "Baltimore, USA", "KMDW": "Chicago Midway, USA", "KHOU": "Houston Hobby, USA",
    "KSAN": "San Diego, USA", "KTPA": "Tampa, USA", "KPDX": "Portland, USA", "KSLC": "Salt Lake City, USA",
    "KSTL": "St. Louis, USA", "KBNA": "Nashville, USA", "KRDU": "Raleigh-Durham, USA",
    "KSMF": "Sacramento, USA", "KSJC": "San Jose, USA", "KOAK": "Oakland, USA", "KSNA": "Orange County, USA",
    "KMSY": "New Orleans, USA", "KPIT": "Pittsburgh, USA", "KCLE": "Cleveland, USA", "KCMH": "Columbus, USA",
    "KCVG": "Cincinnati, USA", "KIND": "Indianapolis, USA", "KMCI": "Kansas City, USA", "KOMA": "Omaha, USA",
    "KMKE": "Milwaukee, USA", "KOKC": "Oklahoma City, USA", "KTUL": "Tulsa, USA", "KABQ": "Albuquerque, USA",
    "KELP": "El Paso, USA", "KTUS": "Tucson, USA", "KRNO": "Reno, USA", "KBOI": "Boise, USA",
    "KGEG": "Spokane, USA", "KANC": "Anchorage, USA", "PHNL": "Honolulu, USA", "KBUF": "Buffalo, USA",
    "KROC": "Rochester, USA", "KSYR": "Syracuse, USA", "KALB": "Albany, USA", "KBDL": "Hartford, USA",
    "KPVD": "Providence, USA", "KPWM": "Portland, Maine, USA", "KRIC": "Richmond, USA",
    "KORF": "Norfolk, USA", "KCHS": "Charleston, USA", "KSAV": "Savannah, USA", "KJAX": "Jacksonville, USA",
    "KFLL": "Fort Lauderdale, USA", "KPBI": "West Palm Beach, USA", "KRSW": "Fort Myers, USA",
    "KAUS": "Austin, USA", "KSAT": "San Antonio, USA", "KDAL": "Dallas Love Field, USA",
    "TBPB": "Bridgetown, Barbados",
    "CYYZ": "Toronto, Canada", "CYVR": "Vancouver, Canada", "CYUL": "Montreal, Canada",
    "MMMX": "Mexico City, Mexico", "MMUN": "Cancun, Mexico",
    # Suedamerika
    "SBGR": "Sao Paulo, Brazil", "SBGL": "Rio de Janeiro, Brazil", "SAEZ": "Buenos Aires, Argentina",
    "SCEL": "Santiago, Chile", "SKBO": "Bogota, Colombia", "SPJC": "Lima, Peru",
    # Asien
    "RJTT": "Tokyo Haneda, Japan", "RJAA": "Tokyo Narita, Japan", "RJBB": "Osaka, Japan",
    "RKSI": "Seoul Incheon, South Korea", "ZBAA": "Beijing, China", "ZBAD": "Beijing Daxing, China",
    "ZSPD": "Shanghai Pudong, China", "ZSSS": "Shanghai Hongqiao, China", "ZGGG": "Guangzhou, China",
    "ZUCK": "Chongqing, China", "VHHH": "Hong Kong", "RCTP": "Taipei, Taiwan",
    "WSSS": "Singapore", "WMKK": "Kuala Lumpur, Malaysia", "VTBS": "Bangkok, Thailand",
    "VTBD": "Bangkok Don Mueang, Thailand", "WIII": "Jakarta, Indonesia", "RPLL": "Manila, Philippines",
    "VVTS": "Ho Chi Minh City, Vietnam", "VVNB": "Hanoi, Vietnam", "VABB": "Mumbai, India",
    "VIDP": "Delhi, India", "VOBL": "Bangalore, India", "VECC": "Kolkata, India", "VOMM": "Chennai, India",
    "UAAA": "Almaty, Kazakhstan", "UTTT": "Tashkent, Uzbekistan",
    # Ozeanien
    "YSSY": "Sydney, Australia", "YMML": "Melbourne, Australia", "YBBN": "Brisbane, Australia",
    "YPPH": "Perth, Australia", "NZAA": "Auckland, New Zealand",
}

def _wm_load_route_cache():
    try:
        with open(WM_FLIGHTROUTE_CACHE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def _wm_save_route_cache(cache):
    try:
        os.makedirs(os.path.dirname(WM_FLIGHTROUTE_CACHE_FILE), exist_ok=True)
        with open(WM_FLIGHTROUTE_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f)
    except Exception:
        pass

def _wm_airport_label(icao):
    return WM_AIRPORTS.get(icao, icao) if icao else None

def _wm_load_airportcoord_cache():
    try:
        with open(WM_AIRPORTCOORD_CACHE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def _wm_save_airportcoord_cache(cache):
    try:
        os.makedirs(os.path.dirname(WM_AIRPORTCOORD_CACHE_FILE), exist_ok=True)
        with open(WM_AIRPORTCOORD_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f)
    except Exception:
        pass

def _wm_airport_coords(icao):
    """Koordinaten + Vollname eines Flughafens via hexdb.io (fuer die Routenlinie auf dem Globus).
    Dauerhaft gecacht -- Flughaefen bewegen sich nicht, anders als der Routen-Cache oben keine TTL noetig."""
    if not icao:
        return None
    cache = _wm_load_airportcoord_cache()
    if icao in cache:
        return cache[icao]
    try:
        j = _wm_get_json(f"https://hexdb.io/api/v1/airport/icao/{urllib.parse.quote(icao)}")
        lat, lon = j.get("latitude"), j.get("longitude")
        data = None if lat is None or lon is None else {"lat": lat, "lon": lon, "name": j.get("airport") or icao}
    except Exception:
        data = None
    cache[icao] = data
    _wm_save_airportcoord_cache(cache)
    return data

def _wm_route_from_hexdb(callsign):
    """hexdb.io hat deutlich bessere Trefferquote als OpenSky (~59% vs ~14% in Stichproben,
    13.08.2026), kein Key noetig, 1000 req/5min. Route-Format 'KMIA-TBPB-KMIA' (Hin+Rueck moeglich)."""
    j = _wm_get_json(f"https://hexdb.io/api/v1/route/icao/{urllib.parse.quote(callsign)}")
    route = (j.get("route") or "").split("-")
    origin_icao = route[0] if len(route) > 0 and route[0] else None
    dest_icao = route[1] if len(route) > 1 and route[1] else None
    return origin_icao, dest_icao

def _wm_route_from_opensky(callsign):
    j = _wm_get_json(f"https://opensky-network.org/api/routes?callsign={urllib.parse.quote(callsign)}")
    route = j.get("route") or []
    origin_icao = route[0] if len(route) > 0 else None
    dest_icao = route[1] if len(route) > 1 else None
    return origin_icao, dest_icao

def wm_flight_route(callsign):
    """Loest einen Callsign (z.B. 'THY1978') zu Start-/Zielflughafen auf. Probiert hexdb.io zuerst
    (bessere Trefferquote), faellt auf OpenSky /api/routes zurueck (teils andere Flüge abgedeckt).
    Disk-persistenter Cache (7 Tage fuer Treffer, 1 Tag fuer Fehlschlaege) -- Routen aendern sich
    pro Flugnummer praktisch nie."""
    import time as _time
    callsign = (callsign or "").strip().upper()
    if not callsign:
        return {"error": "no callsign"}
    cache = _wm_load_route_cache()
    hit = cache.get(callsign)
    now = _time.time()
    if hit and hit.get("expires", 0) > now:
        return hit["data"]
    ttl_hit, ttl_miss = 7 * 86400, 1 * 86400
    origin_icao = dest_icao = None
    err = None
    for source_fn in (_wm_route_from_hexdb, _wm_route_from_opensky):
        try:
            origin_icao, dest_icao = source_fn(callsign)
            if origin_icao or dest_icao:
                break
        except Exception as e:
            err = str(e)
    if origin_icao or dest_icao:
        origin_coord = _wm_airport_coords(origin_icao)
        dest_coord = _wm_airport_coords(dest_icao)
        data = {
            "callsign": callsign,
            "origin_icao": origin_icao, "origin_city": _wm_airport_label(origin_icao),
            "origin_name": (origin_coord or {}).get("name"),
            "origin_lat": (origin_coord or {}).get("lat"), "origin_lon": (origin_coord or {}).get("lon"),
            "dest_icao": dest_icao, "dest_city": _wm_airport_label(dest_icao),
            "dest_name": (dest_coord or {}).get("name"),
            "dest_lat": (dest_coord or {}).get("lat"), "dest_lon": (dest_coord or {}).get("lon"),
        }
        ttl = ttl_hit
    else:
        data = {"callsign": callsign, "error": err or "no route found"}
        ttl = ttl_miss
    cache[callsign] = {"expires": now + ttl, "data": data}
    _wm_save_route_cache(cache)
    return data

def _wm_cached(key, ttl_seconds, fetch_fn):
    import time as _time
    now = _time.time()
    hit = _wm_cache.get(key)
    if hit and hit[0] > now:
        return hit[1]
    data = fetch_fn()
    _wm_cache[key] = (now + ttl_seconds, data)
    return data

def _wm_get_json(url, headers=None, timeout=12):
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "Mozilla/5.0 (BollaWorldMonitor)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))

def _wm_get_text(url, headers=None, timeout=12):
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "Mozilla/5.0 (BollaWorldMonitor)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")

def wm_earthquakes():
    def fetch():
        try:
            return _wm_get_json("https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_day.geojson")
        except Exception as e:
            return {"error": str(e), "features": []}
    return _wm_cached("earthquakes", 300, fetch)

def wm_flights():
    def fetch():
        try:
            # Europa-Ausschnitt statt global: weltweit sind das 13000+ Flugzeuge gleichzeitig, wovon
            # nur eine Handvoll je ein DE/EU-Ziel hat -- Zielort-Suche (Stuttgart, Muenchen, ...) fand
            # praktisch nie etwas. Kleinerer Bbox kostet OpenSky-seitig auch weniger Anfrage-Budget.
            url = "https://opensky-network.org/api/states/all?lamin=34&lomin=-25&lamax=72&lomax=45"
            return _wm_get_json(url)
        except Exception as e:
            return {"error": str(e), "states": []}
    return _wm_cached("flights", 25, fetch)

_WM_SAT_GROUPS = {"active", "starlink", "gps-ops", "stations", "weather", "science", "geo"}

def wm_satellites(group="stations"):
    group = group if group in _WM_SAT_GROUPS else "stations"
    def fetch():
        try:
            tle_text = _wm_get_text(f"https://celestrak.org/NORAD/elements/gp.php?GROUP={group}&FORMAT=tle")
        except Exception as e:
            return {"error": str(e), "satellites": []}
        lines = [l for l in tle_text.splitlines() if l.strip()]
        sats = []
        for i in range(0, len(lines) - 2, 3):
            name, l1, l2 = lines[i].strip(), lines[i+1], lines[i+2]
            if l1.startswith("1 ") and l2.startswith("2 "):
                sats.append({"name": name, "line1": l1, "line2": l2})
        return {"group": group, "satellites": sats}
    return _wm_cached(f"satellites_{group}", 21600, fetch)  # TLEs are slow-changing, 6h cache

def wm_weather():
    def fetch():
        try:
            return _wm_get_json("https://api.rainviewer.com/public/weather-maps.json")
        except Exception as e:
            return {"error": str(e)}
    return _wm_cached("weather", 600, fetch)

def wm_wildfires():
    def fetch():
        try:
            with open(FIRMS_CRED_FILE, encoding="utf-8") as f:
                key = json.load(f)["map_key"]
        except Exception:
            return {"pending": True, "message": "FIRMS MAP_KEY not configured yet."}
        try:
            csv_text = _wm_get_text(f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/VIIRS_SNPP_NRT/world/1")
        except Exception as e:
            return {"error": str(e), "fires": []}
        lines = csv_text.strip().splitlines()
        if not lines:
            return {"fires": []}
        header = lines[0].split(",")
        fires = []
        for row in lines[1:]:
            vals = row.split(",")
            if len(vals) != len(header):
                continue
            d = dict(zip(header, vals))
            try:
                fires.append({
                    "lat": float(d.get("latitude")), "lon": float(d.get("longitude")),
                    "brightness": float(d.get("bright_ti4", d.get("brightness", 0)) or 0),
                    "confidence": d.get("confidence"), "date": d.get("acq_date"), "time": d.get("acq_time"),
                    "frp": float(d.get("frp") or 0),
                })
            except (ValueError, TypeError):
                continue
        return {"fires": fires, "count": len(fires)}
    return _wm_cached("wildfires", 600, fetch)

def wm_volcanoes():
    def fetch():
        try:
            data = _wm_get_json(
                "https://webservices.volcano.si.edu/geoserver/GVP-VOTW/ows?service=WFS&version=2.0.0"
                "&request=GetFeature&typeName=GVP-VOTW:Smithsonian_VOTW_Holocene_Volcanoes"
                "&outputFormat=application/json"
            )
        except Exception as e:
            return {"error": str(e), "features": []}
        return data
    return _wm_cached("volcanoes", 86400, fetch)  # static-ish dataset, daily cache is plenty

def wm_storms():
    def fetch():
        try:
            return _wm_get_json("https://www.nhc.noaa.gov/CurrentStorms.json")
        except Exception as e:
            return {"error": str(e), "activeStorms": []}
    return _wm_cached("storms", 1800, fetch)

_GDELT_CONFLICT_ROOT_CODES = {"18", "19", "20"}  # Assault, Fight, Use of unconventional mass violence

def _gdelt_slot_urls(n_slots=4):
    """Letzte n_slots GDELT-2.0-15-Minuten-Exportdateien (Namensmuster ist deterministisch,
    kein API-Call nötig um sie zu finden)."""
    import datetime as _dt
    now = _dt.datetime.now(_dt.timezone.utc)
    minute = (now.minute // 15) * 15
    slot = now.replace(minute=minute, second=0, microsecond=0) - _dt.timedelta(minutes=15)  # letzte fertige Datei
    urls = []
    for _ in range(n_slots):
        ts = slot.strftime("%Y%m%d%H%M%S")
        urls.append(f"http://data.gdeltproject.org/gdeltv2/{ts}.export.CSV.zip")
        slot -= _dt.timedelta(minutes=15)
    return urls

def wm_conflicts():
    """GDELT 2.0 Event Database (offen, kein Key/Login) statt ACLED — ACLED erlaubt auf der
    kostenlosen 'Open'-Stufe grundsaetzlich keinen API-Zugriff (403, dokumentierte Grenze).
    GDELT liefert automatisch aus Nachrichtenartikeln CAMEO-kodierte Ereignisse; das ist deutlich
    rauschiger als eine kuratierte Konfliktdatenbank (Fehlkodierungen kommen vor), aber die einzige
    komplett self-service verfuegbare Quelle mit Geo-Koordinaten in Echtzeit."""
    def fetch():
        import io, zipfile
        seen = {}  # (round(lat,1), round(lon,1), root_code) -> best row (dedupe gegen Artikel-Dubletten)
        for url in _gdelt_slot_urls(4):  # letzte ~60 Min
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (BollaWorldMonitor)"})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    raw = resp.read()
                with zipfile.ZipFile(io.BytesIO(raw)) as z:
                    text = z.read(z.namelist()[0]).decode("utf-8", errors="replace")
            except Exception:
                continue  # einzelnes fehlendes/verzoegertes Slot ist normal, einfach ueberspringen
            for line in text.splitlines():
                c = line.split("\t")
                if len(c) != 61:
                    continue
                if c[29] != "4" or c[28] not in _GDELT_CONFLICT_ROOT_CODES:  # QuadClass 4 = Material Conflict
                    continue
                try:
                    lat, lon, mentions = float(c[56]), float(c[57]), float(c[31])
                except ValueError:
                    continue
                if mentions < 4 or (lat == 0 and lon == 0):
                    continue
                dkey = (round(lat, 1), round(lon, 1), c[28])
                if dkey in seen and seen[dkey]["mentions"] >= mentions:
                    continue
                seen[dkey] = {
                    "lat": lat, "lon": lon, "location": c[52], "event_code": c[26],
                    "root_code": c[28], "goldstein": c[30], "mentions": mentions,
                    "articles": c[33], "date_added": c[59], "url": c[60],
                }
        events = sorted(seen.values(), key=lambda e: -e["mentions"])[:300]
        return {
            "conflicts": events, "count": len(events),
            "source": "GDELT 2.0 Event Database (automated news event-coding, last ~60 min) — "
                      "experimental global unrest signal, NOT a curated conflict database like ACLED/UCDP. "
                      "Coding is automated from news text and can misclassify unrelated stories.",
        }
    return _wm_cached("conflicts", 900, fetch)


# --- Offene Punkte: atomare Mutation (Toggle, Aufträge fürs Terminal) ---
_OFFEN_LOCK = threading.Lock()
_OFFEN_FILE = os.path.expanduser("~/workspace/data/offene_punkte.json")

def offen_mutate(path, body):
    with _OFFEN_LOCK:
        lst = json.load(open(_OFFEN_FILE, encoding="utf-8"))
        pid = str(body.get("id", ""))
        e = next((x for x in lst if x.get("id") == pid), None)
        if e is None:
            return {"ok": False, "error": "id unbekannt"}, 404
        if path == "/api/offen/toggle":
            e["erledigt"] = not e.get("erledigt", False)
        elif path == "/api/offen/auftrag":
            text = body.get("text", "")
            if not isinstance(text, str) or not text.strip():
                return {"ok": False, "error": "Text fehlt"}, 400
            text = text.strip()
            if len(text) > 2000:
                return {"ok": False, "error": "Text zu lang (max. 2000 Zeichen)"}, 400
            e.setdefault("auftraege", []).append({"text": text, "ts": datetime.now().astimezone().isoformat(timespec="seconds"), "status": "vorgemerkt"})
        else:
            try:
                idx = int(body.get("index"))
            except (TypeError, ValueError):
                return {"ok": False, "error": "index ungültig"}, 400
            a = e.get("auftraege") or []
            if not (0 <= idx < len(a)):
                return {"ok": False, "error": "index ungültig"}, 400
            a.pop(idx)
            if not a:
                e.pop("auftraege", None)
        tmp = _OFFEN_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(lst, f, ensure_ascii=False, indent=1)
            f.flush(); os.fsync(f.fileno())
        os.chmod(tmp, os.stat(_OFFEN_FILE).st_mode & 0o777)
        os.replace(tmp, _OFFEN_FILE)
        return {"ok": True, "auftraege": e.get("auftraege", [])}, 200


# ── Bolla Songs: Stil-Vorlagen (Chris 06.11.2026) ─────────────────────────────────────────
# Eine Vorlage legt Style + Exclude FEST fest (werden nach der Generierung deterministisch
# gesetzt) und gibt dem Songwriter-Prompt Zusatzregeln für Text, Tags und Titel.
# Neue Vorlage = neuer Eintrag hier + Chip in index.html (SUNO_VORLAGEN). Quelle der ersten
# Vorlage: Philip- und Morten-Songs (Phonk), 06.11.2026.
SUNO_VORLAGEN = {
    "phonk": {
        "label": "Phonk",
        "style": ("Drift phonk, 140 BPM, double-time hi-hats, sharp metallic cowbell hits leading the melody, "
                  "heavy distorted 808 bass, gritty lo-fi tape texture, chopped pitched-down vocal chops, "
                  "aggressive deep rap vocal with hype shouts, punchy and fun"),
        "exclude": "pop, ballad, acoustic guitar, female vocals, sung autotune chorus, EDM drop",
        "inst": (
            "STIL-VORLAGE PHONK (verbindlich, überschreibt widersprechende Regeln weiter unten):\n"
            "- Songtext IMMER auf Englisch, als deep confident rap mit Shout-Refrain.\n"
            "- Strophen: 8 Zeilen, Paarreime, kurze knackige Zeilen (6-9 Silben). Refrain: 4 kurze Zeilen, "
            "wörtlich identisch bei jedem Vorkommen, mit Mitgröl-Einwürfen in Klammern wie '(Hey!)' nach dem Namen; "
            "Anker-Zeile mit Name (und Datum, falls Geburtstag) in jedem Refrain.\n"
            "- Struktur: [Intro], [Verse 1], [Pre-Chorus], [Chorus], [Verse 2], [Bridge], [Final Chorus], [Outro]. "
            "Intro und Outro bestehen nur aus Name, Wiederholung und ggf. Datum/Anlass.\n"
            "- AUSNAHME von der Regel 'keine Instrumentenangaben im Lyrics-Feld': In den Abschnitts-Tags DARFST und SOLLST du "
            "Klanganweisungen geben, und zwar mit ' | ': Intro '[Intro | sharp cowbell hits alone, pitched-down chopped vocal, tape hiss]', "
            "Strophen '[Verse 1 | deep confident rap, double-time hi-hats, 808 bass rolling in, cowbell on every beat]', "
            "Pre-Chorus 'build, hi-hats speed up, filtered bass, cowbell rolls', Chorus 'full drop, distorted 808, crowd shouts, "
            "cowbell hits on every beat', Bridge 'beat strips back, only cowbell and sub-bass, whispered', "
            "Final Chorus 'full drop, crowd shouts, extra cowbell hits', Outro 'chopped vocal, tape stop, fade'. "
            "KEINE BPM-Zahlen in den Tags.\n"
            "- Das Wort 'cowbell' NIE in den gesungenen Textzeilen (Suno singt es sonst nur, statt es zu spielen) — "
            "nur in den eckigen Tags.\n"
            "- Inhalt: Witz und Bilder passend zum Anlass/Thema; bei Schulkontext liebevolle Computerraum-Pointen "
            "(Tastenkürzel, Ordnung, Folien), nie auf Kosten der Person; keine erfundenen persönlichen Fakten; "
            "keine Klischeewörter wie hyper, zappelig, chaotisch; kein Alter, keine Kosenamen.\n"
            "- Zeitlos: kein 'heute', kein Jahr, keine Altersangabe. Das Datum (Tag und Monat ausgeschrieben, z.B. 'Tenth of November') "
            "darf in Intro, Refrain und Outro vorkommen, wenn es ein Geburtstagssong ist.\n"
            "- Titel: kurzer englischer Titel mit dem Namen und Emojis, vorn 🔥 (bei Geburtstag 🔥🎂), hinten 🔔🎧, "
            "Form '<Emojis> <Name> <kurze Phonk-Wendung> <Emojis>', keine Zahlen."
        ),
    },
    "poprap": {
        "label": "Pop-Rap",
        "style": ("Modern melodic pop-rap, 128 BPM, bouncy trap drums, warm punchy 808 bass, bright catchy synth hook, "
                  "snappy finger snaps, confident rap verses with a big sung singalong chorus, glossy radio-ready mix, "
                  "feel-good and energetic"),
        "exclude": "ballad, acoustic guitar, screamo, metal, country, spoken word, lo-fi tape hiss",
        "inst": (
            "STIL-VORLAGE POP-RAP (verbindlich, überschreibt widersprechende Regeln weiter unten):\n"
            "- Songtext IMMER auf Englisch. Strophen gerappt (flow, locker, cool), Refrain GESUNGEN und extrem eingängig "
            "(Mitsing-Hook wie aktuelle Chart-Hits).\n"
            "- Strophen: 8 Zeilen, Paarreime oder Kreuzreime, natürlicher Sprechrhythmus (7-10 Silben). Refrain: 4 kurze Zeilen, "
            "wörtlich identisch bei jedem Vorkommen, Anker-Zeile mit Name (und Datum, falls Geburtstag) in jedem Refrain, "
            "ein kurzer Ohrwurm-Einwurf wie '(Oh-oh!)' oder '(Yeah!)' in Klammern.\n"
            "- Struktur: [Intro], [Verse 1], [Pre-Chorus], [Chorus], [Verse 2], [Pre-Chorus], [Chorus], [Bridge], [Final Chorus], [Outro]. "
            "Intro und Outro nur Name, Wiederholung und ggf. Datum/Anlass.\n"
            "- AUSNAHME von der Regel 'keine Instrumentenangaben im Lyrics-Feld': In den Abschnitts-Tags DARFST und SOLLST du "
            "Klanganweisungen geben, mit ' | ': Intro '[Intro | bright synth hook alone, finger snaps]', "
            "Verse '[Verse 1 | confident melodic rap, bouncy trap drums, warm 808]', "
            "Pre-Chorus 'build, drums filter up, rising synth', Chorus 'big sung hook, full drums, stacked vocals, singalong', "
            "Bridge 'beat drops out, snaps and vocal only', Final Chorus 'biggest chorus, stacked harmonies, ad-libs', "
            "Outro 'synth hook fades, final ad-lib'. KEINE BPM-Zahlen in den Tags.\n"
            "- Inhalt: Witz und Bilder passend zum Anlass/Thema; bei Schulkontext liebevolle Computerraum-Pointen "
            "(Tastenkürzel, Ordnung, Folien), nie auf Kosten der Person; keine erfundenen persönlichen Fakten; "
            "keine Klischeewörter wie hyper, zappelig, chaotisch; kein Alter, keine Kosenamen.\n"
            "- Zeitlos: kein 'heute', kein Jahr, keine Altersangabe. Das Datum (Tag und Monat ausgeschrieben) "
            "darf in Intro, Refrain und Outro vorkommen, wenn es ein Geburtstagssong ist.\n"
            "- Titel: kurzer englischer Titel mit dem Namen und Emojis, vorn 🎤 (bei Geburtstag 🎤🎂), hinten ✨🎧, "
            "Form '<Emojis> <Name> <kurze Pop-Wendung> <Emojis>', keine Zahlen."
        ),
    },
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # silent

    def _cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Content-Type", "application/json; charset=utf-8")

    def _send_json(self, data, status=200):
        try:
            self.send_response(status)
            self._cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps(data, ensure_ascii=False).encode())
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _suno_fetch_assets(self, title, cover_engine="mai", want_cover=True):
        """Findet die (manuell aus Suno geladene) Audiodatei im Archiv/Desktop-Staging,
        macht daraus eine 320k-MP3 und erzeugt ein 3000²-Cover (MAI→Gemini) ins Archiv.
        Seit 09/2026 kein Auto-Download mehr möglich (Suno hat Downloads verschlüsselt).
        Wiederverwendbar aus /api/suno/download-cover UND /api/suno/publish.
        Rückgabe: {'ok':True,'mp3':...,'cover':...|None} oder {'error':...}."""
        import subprocess as _sp_ff, urllib.parse as _urlparse_cv, io as _io_cv
        title = (title or "").strip()
        if not title:
            return {"error": "Kein Titel angegeben"}
        SUNO_DISTROKID_DIR.mkdir(parents=True, exist_ok=True)
        safe_title = "".join(c for c in title if c.isalnum() or c in " _-").strip()
        mp3_path = SUNO_DISTROKID_DIR / f"{safe_title}.mp3"

        def _norm(s):
            return "".join(ch for ch in (s or "").lower() if ch.isalnum())

        # ── 1) Liegt die Audiodatei schon manuell vor? ─────────────────────────
        # Suno hat 09/2026 den programmatischen Download gesperrt (audio_url=/forbidden,
        # cdn1.suno.ai/{id}.mp3 = 403, media_urls-m4a = verschlüsselt). Chris lädt den Song
        # daher von Hand aus Suno (··· → Download) und legt ihn ins Archiv oder auf den
        # Desktop-Staging-Ordner. Wir akzeptieren MP3/WAV/FLAC/M4A und machen daraus 320k-MP3.
        # Arbeitsordner = Desktop\DistroKid (Chris legt WAV/MP3/JPG hier ab, will alles an
        # EINEM Ort sehen). Archiv bleibt zusätzlich die Dauer-Ablage fürs Downstream-Tooling
        # (find_asset() in distrokid_social_paket.py etc.) — wird am Ende gespiegelt.
        DESKTOP_DK_DIR = Path("/mnt/d/OneDrive/Desktop/DistroKid")
        DESKTOP_DK_DIR.mkdir(parents=True, exist_ok=True)
        desktop_mp3_path = DESKTOP_DK_DIR / f"{safe_title}.mp3"
        _mp3_ready = mp3_path.exists() and mp3_path.stat().st_size > 100_000
        if not _mp3_ready:
            _cand_dirs = [DESKTOP_DK_DIR, SUNO_DISTROKID_DIR]
            _nt = _norm(title)
            _src = None
            for _d in _cand_dirs:
                if not _d.exists():
                    continue
                for _f in sorted(_d.glob("*")):
                    if _f.suffix.lower() not in (".mp3", ".wav", ".flac", ".m4a", ".aiff", ".aif"):
                        continue
                    if _f.stat().st_size < 100_000:
                        continue
                    if _norm(_f.stem) == _nt or _nt in _norm(_f.stem) or _norm(_f.stem) in _nt:
                        _src = _f; break
                if _src:
                    break
            if _src:
                try:
                    if _src.suffix.lower() == ".mp3" and _src.resolve() == mp3_path.resolve():
                        _mp3_ready = True
                    else:
                        # 320k-MP3 landet ZUERST im Desktop-Arbeitsordner (neben der WAV) —
                        # danach Spiegel-Kopie ins Archiv fuers Downstream-Tooling.
                        _ff = _sp_ff.run(["ffmpeg", "-y", "-i", str(_src),
                                          "-codec:a", "libmp3lame", "-b:a", "320k", "-ar", "44100", str(desktop_mp3_path)],
                                         capture_output=True, timeout=180)
                        if _ff.returncode == 0 and desktop_mp3_path.exists() and desktop_mp3_path.stat().st_size > 100_000:
                            import shutil as _sh_mp3
                            _sh_mp3.copy2(str(desktop_mp3_path), str(mp3_path))
                            _mp3_ready = True
                except Exception:
                    pass
        elif not (desktop_mp3_path.exists() and desktop_mp3_path.stat().st_size > 100_000):
            # MP3 lag schon im Archiv (alter Workflow) — Spiegel-Kopie in den Desktop-Arbeitsordner nachreichen.
            try:
                import shutil as _sh_mp3b
                _sh_mp3b.copy2(str(mp3_path), str(desktop_mp3_path))
            except Exception:
                pass
        if not _mp3_ready:
            return {"error": (f"Keine Audiodatei fuer '{title}' gefunden. Song in Suno ueber das '...'-Menue "
                              f"herunterladen (WAV oder MP3) und nach D:\\OneDrive\\Desktop\\DistroKid\\ legen "
                              f"(Dateiname ~ Songtitel), dann nochmal auf den Knopf.")}
        if not want_cover:
            return {"ok": True, "mp3": str(mp3_path), "cover": None}
        # Cover schon ausgewählt? → das nehmen (Auswahl passiert über /api/suno/covers + pick).
        _cover_existing = SUNO_DISTROKID_DIR / f"{safe_title}_cover.jpg"
        if _cover_existing.exists() and _cover_existing.stat().st_size > 50_000:
            return {"ok": True, "mp3": str(mp3_path), "cover": str(_cover_existing), "cover_note": ""}
        # Kein ausgewähltes Cover → EIN Cover erzeugen (Direktweg, ohne 3er-Auswahl).
        try:
            _concept = _suno_cover_concepts(title, "", n=1)[0]
            _bytes, _note = _suno_render_cover_bytes(_suno_cover_prompt(_concept), cover_engine, _urlparse_cv)
            _suno_save_cover_jpg(_bytes, _cover_existing)
        except Exception as e:
            return {"error": f"Cover-Generierung Fehler: {e}"}
        return {"ok": True, "mp3": str(mp3_path), "cover": str(_cover_existing),
                "cover_note": (f"ℹ️ {_note}" if _note else "")}

    def _handle_share(self, raw):
        """Web Share Target: empfängt ein Handy-Foto (multipart/form-data),
        speichert es in den OneDrive-Ordner Handy-Clip und legt es in die
        Windows-Zwischenablage — damit Chris am Studio direkt Strg+V drücken kann."""
        import subprocess as _sp, uuid as _uuid, base64
        from email.parser import BytesParser
        from email.policy import default as _emaildefault

        ct = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in ct.lower():
            self._send_share_page(False, "Kein multipart-Upload"); return

        msg = BytesParser(policy=_emaildefault).parsebytes(
            b"Content-Type: " + ct.encode() + b"\r\n\r\n" + raw)

        img_bytes, img_ext, text_field = None, ".jpg", ""
        for part in msg.iter_parts():
            fname = part.get_filename()
            disp_name = part.get_param("name", header="content-disposition")
            payload = part.get_payload(decode=True)
            if fname and payload:
                e = os.path.splitext(fname)[1].lower()
                if e in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic"):
                    img_ext = ".jpg" if e in (".jpg", ".jpeg") else e
                img_bytes = payload
            elif disp_name in ("text", "url", "title") and payload:
                try: text_field = (text_field + " " + payload.decode("utf-8", "ignore")).strip()
                except Exception: pass

        if not img_bytes:
            # Nur Text/Link geteilt → ins mmp-Clipboard hängen
            if text_field:
                try:
                    _clip = os.path.join(WORKSPACE, "config/clipboard.json")
                    entries = []
                    if os.path.isfile(_clip):
                        with open(_clip) as f: entries = json.load(f)
                    entries.insert(0, {"text": text_field, "source": "handy-share",
                                       "ts": datetime.now().isoformat()})
                    with open(_clip, "w") as f: json.dump(entries[:100], f, ensure_ascii=False)
                    self._send_share_page(True, "Text/Link ins mmp-Clipboard gelegt.", text=True); return
                except Exception as e:
                    self._send_share_page(False, f"Text-Ablage fehlgeschlagen: {e}"); return
            self._send_share_page(False, "Kein Foto empfangen"); return

        # Foto in OneDrive-Ordner speichern (Historie + Windows-erreichbarer Pfad)
        clipdir = "/mnt/d/OneDrive/Bilder/Handy-Clip"
        try:
            os.makedirs(clipdir, exist_ok=True)
        except Exception:
            clipdir = os.path.join(WORKSPACE, "config/clipboard_images"); os.makedirs(clipdir, exist_ok=True)
        fname = f"handy_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{_uuid.uuid4().hex[:4]}{img_ext}"
        fpath = os.path.join(clipdir, fname)
        with open(fpath, "wb") as f:
            f.write(img_bytes)

        # WSL-Pfad → Windows-Pfad
        try:
            winpath = _sp.run(["wslpath", "-w", fpath], capture_output=True, text=True, timeout=10).stdout.strip()
        except Exception:
            winpath = ""

        # In die Windows-Zwischenablage legen (STA-Thread nötig für Clipboard)
        clip_ok = False
        if winpath:
            winpath_ps = winpath.replace("'", "''")
            ps = (
                "$ProgressPreference='SilentlyContinue';"
                "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
                f"$img=[System.Drawing.Image]::FromFile('{winpath_ps}');"
                "[System.Windows.Forms.Clipboard]::SetImage($img);$img.Dispose();"
                "if([System.Windows.Forms.Clipboard]::ContainsImage()){'CLIPOK'}else{'CLIPFAIL'}"
            )
            enc = base64.b64encode(ps.encode("utf-16-le")).decode()
            try:
                r = _sp.run(["/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe",
                             "-STA", "-NoProfile", "-EncodedCommand", enc],
                            capture_output=True, text=True, timeout=40)
                out = (r.stdout or "") + (r.stderr or "")
                clip_ok = "CLIPOK" in out
            except Exception:
                clip_ok = False

        if clip_ok:
            self._send_share_page(True, "Foto ist am Studio in der Zwischenablage — jetzt Strg+V drücken.")
        else:
            self._send_share_page(True, f"Foto gespeichert unter Bilder\\Handy-Clip\\{fname}, aber Zwischenablage klappte nicht (Studio gesperrt?).")

    def _send_share_page(self, ok, msg, text=False):
        icon = "✅" if ok else "⚠️"
        color = "#34c759" if ok else "#ff9500"
        html = f"""<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>An MMP geteilt</title>
<style>body{{font-family:-apple-system,system-ui,sans-serif;background:#f2f2f7;margin:0;
display:flex;align-items:center;justify-content:center;min-height:100vh;padding:24px}}
.card{{background:#fff;border-radius:20px;padding:32px 28px;max-width:420px;text-align:center;
box-shadow:0 8px 30px rgba(0,0,0,.12)}}.ic{{font-size:56px}}h1{{font-size:20px;margin:14px 0 8px}}
p{{font-size:16px;color:#333;line-height:1.5;margin:0 0 22px}}
a{{display:inline-block;background:{color};color:#fff;text-decoration:none;font-size:17px;
font-weight:600;padding:13px 26px;border-radius:12px}}</style></head>
<body><div class="card"><div class="ic">{icon}</div>
<h1>{'Geteilt an MMP' if ok else 'Nicht geklappt'}</h1>
<p>{msg}</p><a href="/m">Zurück zu mmp</a></div></body></html>"""
        body = html.encode("utf-8")
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _proxy_lms(self, method, body_bytes=None):
        import urllib.request, urllib.error
        target = lms_base_url() + self.path[len("/api/lms"):]
        req = urllib.request.Request(target, data=body_bytes, method=method)
        if body_bytes is not None:
            req.add_header("Content-Type", "application/json")
        # Status-Check kurz halten (3s). Echte Chat-Anfragen brauchen länger.
        is_status = self.path.endswith("/v1/models") and method == "GET"
        timeout = 3 if is_status else 60
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                self.send_response(r.status)
                ct = r.headers.get("Content-Type", "application/json")
                self.send_header("Content-Type", ct)
                self._cors_headers()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            try:
                self._send_json({"error": f"LM Studio nicht erreichbar: {e}"}, status=502)
            except (BrokenPipeError, ConnectionResetError):
                pass  # Client weg, egal

    def do_GET(self):
        try:
            if self.path.startswith("/api/lms/"):
                self._proxy_lms("GET")
                return

            # Query-String abtrennen damit Routen wie /?reset-sidebar=1 weiterhin index.html liefern
            _path_only = self.path.split("?", 1)[0]
            if "hugo" in _path_only:   # sprechender Mitspieler, siehe scripts/hugo.py
                import hugo
                if hugo.get(self, _path_only):
                    return
            if _path_only in ("/", "/index.html"):
                html_path = os.path.expanduser("~/workspace/mission-control/index.html")
                with open(html_path, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Permissions-Policy", "camera=*, microphone=*")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            # ===== MOBILE / PWA (MC Chris) =====
            MOBILE_STATIC = {
                "/m":                        ("mobile.html",            "text/html; charset=utf-8", "no-store"),
                "/mobile.html":              ("mobile.html",            "text/html; charset=utf-8", "no-store"),
                "/f":                        ("f.html",                 "text/html; charset=utf-8", "no-store"),
                "/f.html":                   ("f.html",                 "text/html; charset=utf-8", "no-store"),
                "/aurora":                   ("aurora-reader.html",     "text/html; charset=utf-8", "no-store"),
                "/jobs":                     ("jobs.html",              "text/html; charset=utf-8", "no-store"),
                "/jobs.html":                ("jobs.html",              "text/html; charset=utf-8", "no-store"),
                "/aurora.html":              ("aurora-reader.html",     "text/html; charset=utf-8", "no-store"),
                "/manifest.webmanifest":     ("manifest.webmanifest",   "application/manifest+json", "max-age=3600"),
                "/aurora.webmanifest":       ("aurora.webmanifest",     "application/manifest+json", "no-store"),
                "/sos":                      ("sos.html",               "text/html; charset=utf-8", "no-store"),
                "/sos.webmanifest":          ("sos.webmanifest",        "application/manifest+json", "no-store"),
                "/sos-icon-192.png":         ("sos-icon-192.png",       "image/png", "max-age=604800"),
                "/sos-icon-512.png":         ("sos-icon-512.png",       "image/png", "max-age=604800"),
                "/sos-apple-touch.png":      ("sos-apple-touch.png",    "image/png", "max-age=604800"),
                "/sw.js":                    ("sw.js",                  "application/javascript", "no-store"),
                "/englisch.js":              ("englisch.js",            "application/javascript; charset=utf-8", "no-store"),
                "/mp-heute.js":              ("mp-heute.js",            "application/javascript; charset=utf-8", "no-store"),
                "/mc-icon-192.png":          ("mc-icon-192.png",        "image/png", "max-age=604800"),
                "/mc-icon-512.png":          ("mc-icon-512.png",        "image/png", "max-age=604800"),
                "/mc-apple-touch.png":       ("mc-apple-touch.png",     "image/png", "max-age=604800"),
                "/redesign-aurora.html":     ("redesign-aurora.html",   "text/html; charset=utf-8", "no-store"),
                "/redesign-cyber.html":      ("redesign-cyber.html",    "text/html; charset=utf-8", "no-store"),
                "/redesign-1.html":          ("redesign-1.html",        "text/html; charset=utf-8", "no-store"),
                "/redesign-2.html":          ("redesign-2.html",        "text/html; charset=utf-8", "no-store"),
                "/mmc_audio_problem.wav":    ("mmc_audio_problem.wav",  "audio/wav",               "no-store"),
            }
            if self.path in MOBILE_STATIC:
                fname, ctype, cache = MOBILE_STATIC[self.path]
                fpath = os.path.expanduser(f"~/workspace/mission-control/{fname}")
                with open(fpath, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", cache)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            # Renis Fotos: Tagesauswahl (wechselt taeglich um Mitternacht, Berlin)
            if _path_only == "/f-photos/today.json":
                import datetime as _dt, zoneinfo as _zi, random as _random
                _fbase = os.path.expanduser("~/workspace/mission-control/f-photos")
                mf = os.path.join(_fbase, "manifest.json")
                sf = os.path.join(_fbase, "served.json")   # rollierendes Gedaechtnis: was war schon dran
                try:
                    pool = json.load(open(mf))
                except Exception:
                    pool = []
                try:
                    ver = str(int(os.path.getmtime(mf)))   # Cache-Buster: aendert sich bei jedem Pool-Neubau
                except OSError:
                    ver = "0"
                def _mk(it):
                    s = it["src"]
                    return {"src": s + ("&" if "?" in s else "?") + "v=" + ver,
                            "cap": it.get("cap", "")}
                today = _dt.datetime.now(_zi.ZoneInfo("Europe/Berlin")).date()
                _DAILY = 15
                _by_key = {it["src"]: it for it in pool}
                try:
                    _state = json.load(open(sf))
                    if not isinstance(_state, dict):
                        _state = {}
                except Exception:
                    _state = {}

                if _state.get("date") == today.isoformat() and _state.get("picks"):
                    # Auswahl fuer heute steht schon -> stabil exakt dieselbe zurueckgeben
                    pick = [_mk(_by_key[k]) for k in _state["picks"] if k in _by_key]
                else:
                    # 21.09.2026: Zyklus-Vorplanung (f_photos_plan.py) statt taeglichem Wuerfeln:
                    # ganzer Pool wird auf einmal in Tageslisten verteilt (Themengruppen gestreut),
                    # `queue` wird pro Tagesabruf verbraucht.
                    import f_photos_plan as _fp
                    _prev_picks = [k for k in _state.get("picks", []) if k in _by_key]
                    _queue = [[k for k in _d if k in _by_key] for _d in _state.get("queue", [])]
                    _queue = [_d for _d in _queue if _d]
                    _reset = False
                    if not _queue and pool:
                        _queue = _fp.plan_cycle(pool, prev_picks=_prev_picks, seed=today.toordinal())
                        _reset = True
                    _pk = _queue.pop(0) if _queue else []
                    pick = [_mk(_by_key[k]) for k in _pk]
                    try:
                        with open(sf, "w") as _fh:
                            json.dump({"date": today.isoformat(), "picks": _pk, "queue": _queue,
                                       "reset": _reset}, _fh, ensure_ascii=False)
                    except OSError:
                        pass
                    try:   # History: welche Fotos an welchem Tag (zum Nachvollziehen von "Doppelungen")
                        _hf = os.path.join(_fbase, "history.jsonl")
                        with open(_hf, "a") as _fh:
                            _fh.write(json.dumps({"date": today.isoformat(), "reset": _reset,
                                                  "picks": _pk}, ensure_ascii=False) + "\n")
                    except OSError:
                        pass
                body = json.dumps({"date": today.isoformat(), "photos": pick},
                                  ensure_ascii=False).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            # Renis Fotos: /f-photos/*.jpg  +  manifest.json
            if _path_only.startswith("/f-photos/"):
                fname = os.path.basename(_path_only)
                if fname == "manifest.json":
                    fp = os.path.expanduser("~/workspace/mission-control/f-photos/manifest.json")
                    ctype, cache = "application/json; charset=utf-8", "no-store"
                elif fname.endswith(".jpg") and "/" not in fname and "\\" not in fname:
                    fp = os.path.expanduser(f"~/workspace/mission-control/f-photos/{fname}")
                    ctype, cache = "image/jpeg", "public, max-age=86400"
                else:
                    self.send_error(404); return
                if os.path.isfile(fp):
                    with open(fp, "rb") as f:
                        body = f.read()
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Cache-Control", cache)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_error(404); return

            # Wetter-Fotos: /img/weather/*.jpg
            if _path_only.startswith("/img/weather/") and _path_only.endswith(".jpg"):
                fname = os.path.basename(_path_only)
                img_path = os.path.expanduser(f"~/workspace/mission-control/img/weather/{fname}")
                if os.path.isfile(img_path):
                    with open(img_path, "rb") as f:
                        body = f.read()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Cache-Control", "public, max-age=86400")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

            # Voll aufgelöstes Cover für die Zoom-Ansicht in „Bolla Songs":
            #   /api/suno/cover-file?title=<Titel>&n=<1..4>   (n weglassen / n=final → das gewählte)
            if _path_only == "/api/suno/cover-file":
                import urllib.parse as _upcf
                _q = _upcf.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
                _t = (_q.get("title", [""])[0]).strip()
                _n = (_q.get("n", [""])[0]).strip()
                _safe = "".join(c for c in _t if c.isalnum() or c in " _-").strip()
                try:
                    _fn = f"{_safe}_cover.jpg" if _n in ("", "final") else f"{_safe}_cover_{int(_n)}.jpg"
                except ValueError:
                    self.send_error(400); return
                _fp = SUNO_DISTROKID_DIR / _fn
                if _safe and _fp.is_file():
                    _b = _fp.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(_b)))
                    self.end_headers()
                    self.wfile.write(_b)
                    return
                self.send_error(404); return

            # Generische Audio-Route: alle *.wav/.mp3/.ogg aus mission-control/ ausliefern
            # (für gclip-Player, Audio-Vergleiche, Sprachnotizen-Sharing)
            if _path_only.endswith((".wav", ".mp3", ".ogg", ".m4a", ".webm")):
                fname = os.path.basename(_path_only)  # Path-Traversal-Schutz
                audio_path = os.path.expanduser(f"~/workspace/mission-control/{fname}")
                if os.path.isfile(audio_path):
                    with open(audio_path, "rb") as f:
                        body = f.read()
                    ext_to_mime = {".wav":"audio/wav", ".mp3":"audio/mpeg", ".ogg":"audio/ogg",
                                   ".m4a":"audio/mp4", ".webm":"audio/webm"}
                    mime = ext_to_mime.get(os.path.splitext(fname)[1].lower(), "audio/wav")
                    self.send_response(200)
                    self.send_header("Content-Type", mime)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

            if self.path == "/setup-pro.ps1":
                ps1_path = os.path.expanduser("~/workspace/mission-control/setup-pro.ps1")
                with open(ps1_path, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path == "/favicon.ico":
                ico_path = os.path.expanduser("~/workspace/mission-control/favicon.ico")
                with open(ico_path, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "image/x-icon")
                self.send_header("Cache-Control", "max-age=86400")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path.startswith("/api/kiforum/img/"):
                fname = self.path.split("/api/kiforum/img/")[1].split("?")[0]
                if "/" in fname or ".." in fname:
                    self._send_json({"error":"invalid"},status=400); return
                p = Path(os.path.join(WORKSPACE, "data", fname))
                if not p.exists(): self._send_json({"error":"not found"},status=404); return
                data = p.read_bytes()
                self.send_response(200); self.send_header("Access-Control-Allow-Origin","*")
                self.send_header("Content-Type","image/png"); self.send_header("Content-Length",str(len(data)))
                self.end_headers(); self.wfile.write(data); return

            if self.path.startswith("/api/kiforum/public-img/"):
                fname = self.path.split("/api/kiforum/public-img/")[1].split("?")[0]
                if "/" in fname or ".." in fname:
                    self._send_json({"error":"invalid"},status=400); return
                p = Path(os.path.join(WORKSPACE, "data/ki_dialog_public_assets", fname))
                if not p.exists(): self._send_json({"error":"not found"},status=404); return
                data = p.read_bytes()
                self.send_response(200); self.send_header("Access-Control-Allow-Origin","*")
                self.send_header("Content-Type","image/png"); self.send_header("Content-Length",str(len(data)))
                self.end_headers(); self.wfile.write(data); return

            if self.path == "/api/memory":
                import re as _re
                mem_file = os.path.expanduser("~/.claude/projects/-home-bolla/memory/MEMORY.md")
                try:
                    with open(mem_file) as f:
                        lines = f.read().splitlines()
                    entries, section = [], None
                    for line in lines:
                        line = line.strip()
                        if line.startswith("## "):
                            section = line[3:]
                        elif line.startswith("- ["):
                            m = _re.match(r'- \[([^\]]+)\]\(([^)]+)\)(?:\s+[—–-]+\s+(.+))?', line)
                            if m:
                                entries.append({"title": m.group(1), "file": m.group(2), "desc": m.group(3) or "", "section": section})
                    self._send_json({"entries": entries, "count": len(entries)})
                except Exception as e:
                    self._send_json({"error": str(e)}, status=500)
                return

            if self.path == "/api/kiforum/bg":
                p = Path(os.path.join(WORKSPACE, "data/kif_room_bg.jpg"))
                if not p.exists(): self._send_json({"error":"not found"},status=404); return
                data = p.read_bytes()
                self.send_response(200); self.send_header("Access-Control-Allow-Origin","*")
                self.send_header("Content-Type","image/png"); self.send_header("Content-Length",str(len(data)))
                self.end_headers(); self.wfile.write(data); return

            if self.path == "/api/kiforum/bolla":
                p = Path(os.path.join(WORKSPACE, "data/bolla_transparent.png"))
                if not p.exists(): self._send_json({"error":"not found"},status=404); return
                data = p.read_bytes()
                self.send_response(200); self.send_header("Access-Control-Allow-Origin","*")
                self.send_header("Content-Type","image/png"); self.send_header("Content-Length",str(len(data)))
                self.end_headers(); self.wfile.write(data); return

            if self.path == "/api/kiforum/chris":
                p = Path(os.path.join(WORKSPACE, "data/chris_transparent.png"))
                if not p.exists(): self._send_json({"error":"not found"},status=404); return
                data = p.read_bytes()
                self.send_response(200); self.send_header("Access-Control-Allow-Origin","*")
                self.send_header("Content-Type","image/png"); self.send_header("Content-Length",str(len(data)))
                self.end_headers(); self.wfile.write(data); return

            if self.path == "/api/chris/avatar/shrug/webm":
                p = os.path.expanduser("~/workspace/data/chris_shrug_transparent.webm")
                if not os.path.isfile(p):
                    self._send_json({"error": "WebM nicht gefunden"}, status=404); return
                with open(p, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Type", "video/webm")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers(); self.wfile.write(data); return

            if self.path == "/api/bolla/avatar/wave/webm":
                webm_path = os.path.expanduser("~/workspace/data/bolla_wave_transparent.webm")
                if not os.path.isfile(webm_path):
                    self._send_json({"error": "WebM nicht gefunden"}, status=404); return
                with open(webm_path, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Type", "video/webm")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            if self.path == "/api/bolla/avatar/wave":
                wave_path = os.path.expanduser("~/workspace/data/bolla_wave.gif")
                if not os.path.isfile(wave_path):
                    self._send_json({"error": "GIF nicht gefunden"}, status=404); return
                with open(wave_path, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Type", "image/gif")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            if self.path == "/api/bolla/avatar":
                avatar_path = os.path.expanduser("~/workspace/bolla_avatar.png")
                with open(avatar_path, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Disposition", 'attachment; filename="bolla_avatar.png"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path == "/api/bolla/voices":
                self._send_json(azure_list_voices())
                return

            # ===== Englisch-Trainer (MP Familie + mmp) =====
            if _path_only == "/api/englisch/heute":
                import englisch_api; self._send_json(englisch_api.heute()); return
            if _path_only == "/api/englisch/woerter":
                import englisch_api; self._send_json(englisch_api.woerter_liste()); return
            if _path_only == "/api/englisch/fortschritt":
                import englisch_api; self._send_json(englisch_api.fortschritt()); return
            if _path_only.startswith("/api/englisch/img/"):
                import englisch_api
                _ip = englisch_api.bild_pfad(_path_only.split("/api/englisch/img/", 1)[1])
                if _ip:
                    with open(_ip, "rb") as _f:
                        body = _f.read()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png" if _ip.endswith(".png") else "image/jpeg")
                    self.send_header("Cache-Control", "public, max-age=604800")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_error(404)
                return

            if self.path == "/api/speech/config":
                cfg = azure_speech_config()
                if cfg:
                    self._send_json({"key": cfg["key"], "region": cfg["region"]})
                else:
                    self._send_json({"error": "Azure Speech nicht konfiguriert"}, 503)
                return

            if self.path == "/api/adb/devices":
                self._send_json(adb_devices())
                return

            if self.path.startswith("/api/adb/packages"):
                import urllib.parse as _up
                qs = _up.urlparse(self.path).query
                params = dict(_up.parse_qsl(qs))
                self._send_json(adb_packages(params.get("filter", ""), params.get("kind", "all")))
                return

            if self.path.startswith("/api/fs/dirs"):
                import urllib.parse as _up
                qs = _up.urlparse(self.path).query
                params = dict(_up.parse_qsl(qs))
                req_path = params.get("path", "/mnt/d/OneDrive").strip()
                ALLOWED_ROOTS = ["/mnt/d/OneDrive", "/mnt/c/Users/ernst", os.path.expanduser("~")]
                if not any(req_path.startswith(r) for r in ALLOWED_ROOTS) or ".." in req_path:
                    self._send_json({"error": "Pfad nicht erlaubt"}); return
                IMG_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
                def _count_photos(dirpath):
                    try:
                        return sum(1 for e in os.scandir(dirpath)
                                   if e.is_file() and os.path.splitext(e.name.lower())[1] in IMG_EXTS)
                    except Exception:
                        return 0
                try:
                    entries = sorted([
                        e for e in os.scandir(req_path)
                        if e.is_dir() and not e.name.startswith('.')
                    ], key=lambda e: e.name.lower())
                    dirs_info = [{"name": e.name, "photos": _count_photos(e.path)} for e in entries]
                    self._send_json({"path": req_path, "dirs": [e["name"] for e in dirs_info], "photos": dirs_info})
                except Exception as ex:
                    self._send_json({"error": str(ex)})
                return

            if self.path.startswith("/api/adb/info"):
                import urllib.parse as _up
                qs = _up.urlparse(self.path).query
                params = dict(_up.parse_qsl(qs))
                self._send_json(adb_info(params.get("kind", "device"), params.get("device")))
                return

            if self.path.startswith("/api/adb/ls"):
                import urllib.parse as _up
                qs = _up.urlparse(self.path).query
                params = dict(_up.parse_qsl(qs))
                self._send_json(adb_ls(params.get("path", "/storage/emulated/0")))
                return

            if self.path.startswith("/api/offers/search"):
                import urllib.parse as _up
                qs = dict(_up.parse_qsl(_up.urlparse(self.path).query))
                q = qs.get("q", "").strip()
                limit = int(qs.get("limit", "20"))
                if not q:
                    self._send_json({"results": []}); return
                self._send_json(offers_search(q, limit)); return

            if self.path.startswith("/api/suche?"):   # Suche über alles, siehe scripts/mp_heute.py
                import urllib.parse as _up, mp_heute
                self._send_json(mp_heute.suche(dict(_up.parse_qsl(_up.urlparse(self.path).query)).get("q", "")[:100])); return

            if self.path.startswith("/api/offers/zip"):
                self._send_json({"zip": _marktguru_zip()}); return

            if self.path.startswith("/api/calendar/search"):
                import urllib.parse as _up
                qs = _up.urlparse(self.path).query
                params = dict(_up.parse_qsl(qs))
                q = params.get("q", "").strip()
                if not q:
                    self._send_json([]); return
                self._send_json(search_calendar_events(q)); return

            simple = {
                "/api/calendar": get_calendar,
                "/api/calendar/schule": get_schule_calendar,
                "/api/reise-notizen": reise_get,
                "/api/email": get_emails,
                "/api/photo": lambda: get_photo_of_day() or {},
                "/api/recipe": get_recipe_of_day,
                "/api/birthdays": get_birthdays,
                "/api/robin": get_robin_info,
                "/api/sysinfo": get_sysinfo,
                "/api/claudeversion": get_claude_version,
                "/api/surfaces/book": get_book_health,
                "/api/surfaces/pro": get_pro_health,
                "/api/surfaces/studio": get_studio_health,
                "/api/surfaces/energie": get_energie,
                "/api/tokenusage": get_token_usage,
                "/api/tokenusage/history": get_token_halfdays,
                "/api/tokenbudget": get_token_budget,
                "/api/tokenbudget/snapshot": token_budget_snapshot,
                "/api/claudequota": get_claude_quota,
                "/api/aufpeppen-songs": get_aufpeppen_songs,
                "/api/bildgen/archive": bildgen_archive_list,
                "/api/bildgen/mai-config": lambda: {"configured": bool(_mai_config().get("api_key")), "default_model": _mai_config().get("default_model","mai-image-2.5")},
                "/api/bildgen/cf-models": lambda: CF_IMAGE_MODELS,
                "/api/kosten": get_kosten,
                "/api/status": lambda: {"ok": True, "ts": datetime.now().isoformat()},
                "/api/clipboard": get_clipboard,
                "/api/clipboard/trash": get_clipboard_trash,
                "/api/clipboard/images": get_clipboard_images,
                "/api/newsletter": get_newsletter,
                "/api/makler": get_makler,
                "/api/immo-news": get_immo_news,
                "/api/immo-bookmarks": get_immo_bookmarks,
                "/api/immo-criteria":  get_immo_criteria,
                "/api/crontab":        get_crontab,
                "/api/jobs":           lambda: dict(__import__("job_status").snapshot(), waechter=__import__("mp_heute").waechter()),
                "/api/heute":          lambda: __import__("mp_heute").heute(),
                "/api/offen":          lambda: json.load(open(os.path.expanduser("~/workspace/data/offene_punkte.json"), encoding="utf-8")),
                "/api/travel":         get_travel,
                "/api/amadeus/config": amadeus_get_config,
                "/api/photos/status":  lambda: dict(_photo_job),
                "/api/photos/results": lambda: {"results": _photo_load_results()},
                "/api/photos/config":  get_lmstudio_config,
                "/api/quicknotes":     get_quicknotes,
                "/api/sos/contacts":   get_sos_contacts,
                "/api/sos/contacts-reni": get_sos_contacts_reni,
                "/api/chat-history":   get_chat_history,
                "/api/charts":         get_charts,
                "/api/workshop":       get_workshop,
                "/api/workshop/fortschritt": get_workshop_fortschritt,
                "/api/projekte/list":  projekte_list,
                "/api/stichworte":     stichworte_list,
            }

            if self.path.startswith("/api/projekte/load"):
                import urllib.parse as _up
                pid = dict(_up.parse_qsl(_up.urlparse(self.path).query)).get("id","")
                p = projekte_load(pid) if pid else None
                if p is None:
                    self._send_json({"error": "Nicht gefunden"}, status=404); return
                self._send_json(p); return

            if self.path.startswith("/api/projekte/delete"):
                import urllib.parse as _up
                pid = dict(_up.parse_qsl(_up.urlparse(self.path).query)).get("id","")
                self._send_json(projekte_delete(pid) if pid else {"error": "Kein id"}); return

            # "Fertig"-Button in Word-Dateien (Chris 16.10.2026): Klick -> Job auf ok, Log fuer Bolla
            if self.path.startswith("/api/fertig"):
                import urllib.parse as _up, json as _fj, datetime as _fd
                _q = dict(_up.parse_qsl(_up.urlparse(self.path).query))
                _jid = _q.get("id", "")[:80]
                if not _jid:
                    self._send_json({"error": "Kein id"}, status=400); return
                _js = __import__("job_status")
                _old = _js._load().get(_jid, {})
                _js.report(_jid, _old.get("title") or _q.get("titel", _jid), "ok",
                           {"alle_uebernehmen": "ENTSCHEIDUNG: ALLES ÜBERNEHMEN", "alle_lassen": "ENTSCHEIDUNG: ALLES LASSEN (nichts ändern)"}.get(_q.get("aktion", ""), "von Chris als fertig markiert") + " " + _fd.datetime.now().strftime("%d.%m. %H:%M"), notify=False)
                _lf = os.path.expanduser("~/workspace/data/fertig_log.json")
                try:
                    _l = _fj.load(open(_lf, encoding="utf-8"))
                except Exception:
                    _l = []
                _l.append({"id": _jid, "aktion": _q.get("aktion", "fertig"), "ts": _fd.datetime.now().isoformat(timespec="seconds"), "gesehen": False})
                _fj.dump(_l, open(_lf, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
                _b = ("<html><meta charset='utf-8'><body style='font-family:Segoe UI,Arial;font-size:22px;padding:40px;background:#0b1020;color:#e6edf3'>"
                      "<h2>✅ Danke – ist vermerkt 🐾</h2><p>Bolla weiß Bescheid. Du kannst dieses Fenster schließen.</p></body></html>").encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(_b)))
                self.end_headers(); self.wfile.write(_b); return

            # Chart Preview (iTunes)
            if self.path.startswith("/api/charts/preview"):
                import urllib.parse as _cup, urllib.request as _cur2, re as _re_p
                qs = _cup.parse_qs(_cup.urlparse(self.path).query)
                title = qs.get("title", [""])[0]
                artist = qs.get("artist", [""])[0]
                # Feature-Angaben bereinigen: (w/ ...), (feat. ...), (ft. ...)
                clean_title = _re_p.sub(r'\s*\((?:w/|feat\.?|ft\.?)[^)]*\)', '', title, flags=_re_p.IGNORECASE).strip()
                clean_artist = artist.split(',')[0].strip()  # nur ersten Künstler nehmen
                def _itunes_search(term):
                    q = _cup.urlencode({"term": term, "media": "music", "limit": "5", "entity": "song"})
                    req_it = _cur2.Request(f"https://itunes.apple.com/search?{q}", headers={"User-Agent": "Mozilla/5.0"})
                    d_it = json.loads(_cur2.urlopen(req_it, timeout=8).read())
                    for r in d_it.get("results", []):
                        if r.get("previewUrl"):
                            return r["previewUrl"]
                    return None
                try:
                    # Versuch 1: bereinigter Titel + Künstler
                    preview = _itunes_search(f"{clean_title} {clean_artist}")
                    # Versuch 2: nur bereinigter Titel
                    if not preview:
                        preview = _itunes_search(clean_title)
                    self._send_json({"preview_url": preview})
                except Exception as e:
                    self._send_json({"preview_url": None, "error": str(e)})
                return

            # Foto-Thumb
            if self.path.startswith("/api/photos/thumb"):
                import urllib.parse as _up
                qs = _up.parse_qs(_up.urlparse(self.path).query)
                path = qs.get("path", [""])[0]
                if not path:
                    self._send_json({"error": "Kein Pfad"}, status=400); return
                b64, ext = photo_thumb(path)
                if not b64:
                    self._send_json({"error": ext}, status=404); return
                import base64 as _b64
                body = _b64.b64decode(b64)
                self.send_response(200)
                self.send_header("Content-Type", f"image/{ext}")
                self.send_header("Cache-Control", "max-age=86400")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path.startswith("/api/clipboard/image/"):
                fname = self.path[len("/api/clipboard/image/"):]
                if "/" in fname or "\\" in fname or ".." in fname:
                    self._send_json({"error": "Ungültig"}, status=400); return
                fpath = os.path.join(CLIPBOARD_IMAGES_DIR, fname)
                if not os.path.isfile(fpath):
                    self._send_json({"error": "Nicht gefunden"}, status=404); return
                ext = os.path.splitext(fname)[1].lower()
                # LEHRE (25.08.2026, Chris' "0:00 + kaputtes Vorschaubild"-Meldung bei einem strukturell
                # völlig validen Reel): .mp4 fehlte hier komplett -> ctype fiel auf
                # application/octet-stream zurück. Mobile Browser (v.a. iOS Safari) spielen <video> so
                # oft gar nicht ab bzw. können keine Dauer ermitteln -- exakt das beobachtete Symptom,
                # unabhängig vom alten (echten) "korruptes Video"-Bug vom 24.08. Zusätzlich Range-Request-
                # Unterstützung ergänzt, da mobile Browser dafür <video>-Metadaten/Seeking oft brauchen.
                MIME_MAP = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                            ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
                            ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}
                ctype = MIME_MAP.get(ext, "application/octet-stream")
                fsize = os.path.getsize(fpath)
                range_header = self.headers.get("Range", "")
                if range_header.startswith("bytes=") and ctype.startswith("video/"):
                    spec = range_header[6:].split(",")[0].strip()
                    start_s, _, end_s = spec.partition("-")
                    start = int(start_s) if start_s else 0
                    end = int(end_s) if end_s else fsize - 1
                    end = min(end, fsize - 1)
                    if start > end or start >= fsize:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{fsize}")
                        self.end_headers()
                        return
                    length = end - start + 1
                    self.send_response(206)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", f"bytes {start}-{end}/{fsize}")
                    self.send_header("Content-Length", str(length))
                    self.send_header("Cache-Control", "max-age=86400")
                    self.end_headers()
                    with open(fpath, "rb") as f:
                        f.seek(start)
                        remaining = length
                        while remaining > 0:
                            chunk = f.read(min(262144, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                    return
                with open(fpath, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "max-age=86400")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path.startswith("/api/korrektur/excel-download"):
                import urllib.parse as _up
                qs = _up.parse_qs(_up.urlparse(self.path).query)
                fname = qs.get("file", [""])[0]
                if not fname or "/" in fname or "\\" in fname or ".." in fname:
                    self._send_json({"error": "Ungültig"}, status=400); return
                fpath = os.path.join(KORREKTUR_DIR, fname)
                if not os.path.isfile(fpath):
                    self._send_json({"error": "Nicht gefunden"}, status=404); return
                with open(fpath, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            elif self.path == "/api/gluecksrad/stile":
                MUSIK_DIR = "/mnt/d/OneDrive/Dokumente/Office/Powerpoint/Beispiele/Spiele/Songs zum Glücksrad Musikstile"
                STIL_MAP = {
                    "Blues": "Blues - Lonely Echoes.mp3",
                    "Rock'n'Roll": "Rock´n´Roll - School of No Rules.mp3",
                    "Jazz": "Jazz - Night Whispers.mp3",
                    "Pop": "Pop - School Bells Ringing.mp3",
                    "Hip-Hop": "Hip-Hop - School Rules.mp3",
                    "Klassik": "Klassik - The Forgotten Star.mp3",
                    "Reggae": "Reggae - School Vibes.mp3",
                    "Metal": "Metal - Hellish Hallways.mp3",
                    "Country": "Country - Schoolhouse Days.mp3",
                    "Techno": "Techno - Classroom Chaos.mp3",
                    "Soul": "Soul - School of Life.mp3",
                    "Punk": "Punk - Classroom Chaos.mp3",
                    "Swing": "Swing - Schoolyard Swing.mp3",
                    "R&B": "Rythm & Blues - School Days Groove.mp3",
                    "Disco": "Dsico - Fever in the Classroom.mp3",
                    "Gospel": "Gospel - Faith in the Classroom.mp3",
                    "Rap": "Rap - Class in Session.mp3",
                    "Boogie-Woogie": "Boogie-Woogie - Shake It Loose.mp3",
                    "K-Pop": "K-Pop - Classroom Dreams.mp3",
                    "Latin": "Latin - Escuela de Vida.mp3",
                    "Indie": "Indie&Alternative - Classroom Daydreams.mp3",
                    "Funk": "Funk  -  School's Got Soul.mp3",
                    "Hard-Rock": "Hard-Rock - Classroom Chaos.mp3",
                    "Choral": "Choral - Echoes of Eternity.mp3",
                }
                stile = [{"name": k, "datei": v, "vorhanden": os.path.isfile(os.path.join(MUSIK_DIR, v))} for k, v in STIL_MAP.items()]
                self._send_json({"stile": stile, "dir": MUSIK_DIR})

            elif self.path.startswith("/api/gluecksrad/music"):
                import urllib.parse as _up
                qs = _up.parse_qs(self.path.split("?",1)[1] if "?" in self.path else "")
                stil = qs.get("stil", [""])[0]
                MUSIK_DIR = "/mnt/d/OneDrive/Dokumente/Office/Powerpoint/Beispiele/Spiele/Songs zum Glücksrad Musikstile"
                STIL_MAP = {
                    "Blues": "Blues - Lonely Echoes.mp3",
                    "Rock'n'Roll": "Rock´n´Roll - School of No Rules.mp3",
                    "Jazz": "Jazz - Night Whispers.mp3",
                    "Pop": "Pop - School Bells Ringing.mp3",
                    "Hip-Hop": "Hip-Hop - School Rules.mp3",
                    "Klassik": "Klassik - The Forgotten Star.mp3",
                    "Reggae": "Reggae - School Vibes.mp3",
                    "Metal": "Metal - Hellish Hallways.mp3",
                    "Country": "Country - Schoolhouse Days.mp3",
                    "Techno": "Techno - Classroom Chaos.mp3",
                    "Soul": "Soul - School of Life.mp3",
                    "Punk": "Punk - Classroom Chaos.mp3",
                    "Swing": "Swing - Schoolyard Swing.mp3",
                    "R&B": "Rythm & Blues - School Days Groove.mp3",
                    "Disco": "Dsico - Fever in the Classroom.mp3",
                    "Gospel": "Gospel - Faith in the Classroom.mp3",
                    "Rap": "Rap - Class in Session.mp3",
                    "Boogie-Woogie": "Boogie-Woogie - Shake It Loose.mp3",
                    "K-Pop": "K-Pop - Classroom Dreams.mp3",
                    "Latin": "Latin - Escuela de Vida.mp3",
                    "Indie": "Indie&Alternative - Classroom Daydreams.mp3",
                    "Funk": "Funk  -  School's Got Soul.mp3",
                    "Hard-Rock": "Hard-Rock - Classroom Chaos.mp3",
                    "Choral": "Choral - Echoes of Eternity.mp3",
                }
                fname = STIL_MAP.get(stil)
                if not fname:
                    self._send_json({"error": "Stil nicht gefunden"}, status=404); return
                fpath = os.path.join(MUSIK_DIR, fname)
                if not os.path.isfile(fpath):
                    self._send_json({"error": "Datei nicht gefunden"}, status=404); return
                with open(fpath, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            elif self.path == "/api/gluecksrad/state":
                self._send_json(_gluecksrad_state)

            elif self.path.startswith("/api/laden/route"):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                ziel = (q.get("ziel", [""])[0]).strip()
                if not ziel:
                    self._send_json({"error": "Kein Ziel angegeben.", "enbw": [], "aral": [], "sonstige": []}, status=400)
                else:
                    slat = q.get("start_lat", [None])[0]
                    slon = q.get("start_lon", [None])[0]
                    start = (q.get("start", [""])[0]).strip() or None
                    self._send_json(get_chargers_route(ziel, start_lat=slat, start_lon=slon, start=start))

            elif self.path.startswith("/api/laden/adresse"):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                lat = q.get("lat", [None])[0]
                lon = q.get("lon", [None])[0]
                if not lat or not lon:
                    self._send_json({"error": "lat/lon fehlt"}, status=400)
                else:
                    self._send_json({"adresse": _reise_reverse_geocode(lat, lon) or ""})

            elif self.path == "/api/ki-news":
                f = os.path.join(WORKSPACE, "data/ki_news.json")
                if os.path.isfile(f):
                    with open(f) as fh:
                        self._send_json(json.load(fh))
                else:
                    self._send_json({"events": [], "news": [], "letztesUpdate": None})

            elif self.path == "/api/ki-buch/generiere-status":
                self._send_json(_ki_buch_job)

            elif self.path == "/api/aurora2/generiere-status":
                self._send_json(_aurora2_job)

            elif self.path == "/api/aurora2/sammel":
                with _a2_sammel_lock:
                    d = _a2_sammel_load()
                d["batch"] = _a2_sammel_batch
                self._send_json(d)

            elif self.path == "/api/aurora2/satz-frage-status":
                self._send_json(_aurora2_satz_job)

            elif self.path == "/api/aurora2":
                f = os.path.join(WORKSPACE, "data/aurora2.json")
                if os.path.isfile(f):
                    with open(f) as fh:
                        _a2_pub = json.load(fh)
                    _a2_pub.pop("geheim", None)
                    # Verbesserungslaeufe (Figuren-Pass) live aus dessen state.json: R1/R1e/R2/R3/R4 je Kapitel
                    try:
                        _fp_state = os.path.join(WORKSPACE, "scratch/aurora_samstag_figurenpass_20261011/state.json")
                        _fp = {"r1": [], "r1e": [], "r2": [], "r3": [], "r4": [], "stand": ""}
                        if os.path.isfile(_fp_state):
                            for _k in json.load(open(_fp_state)).get("done", []):
                                _n = _k.rsplit(":", 1)[-1]
                                if not _n.isdigit():
                                    continue
                                _n = int(_n)
                                if _k.startswith("R1e:"): _fp["r1e"].append(_n)
                                elif _k.startswith("R1:"): _fp["r1"].append(_n)
                                elif _k.startswith("R4:"): _fp["r4"].append(_n)
                                elif _k.startswith("rev:fp2:"): _fp["r2"].append(_n)
                                elif _k.startswith("rev:fp3:"): _fp["r3"].append(_n)
                            _fp["stand"] = datetime.fromtimestamp(os.path.getmtime(_fp_state)).strftime("%d.%m. %H:%M")
                        _a2_pub["figurenpass"] = _fp
                    except Exception:
                        pass
                    self._send_json(_a2_pub)
                else:
                    self._send_json({"titel": "AURORA II", "status": "Planung", "kriterien": {}, "kapitel": [], "kommentare": [], "naechsterSchritt": ""})

            elif self.path == "/api/ki-buch/lektorat-status":
                cache_dir = os.path.join(WORKSPACE, "data/aurora_lektorat")
                buch_f    = os.path.join(WORKSPACE, "data/ki_buch.json")
                # Modell-Mapping aus Workflow
                welle1 = {0,2,11,16,17,18,20,30,34,41,42}
                welle2 = {15,19,26,27,28,29,33,35,38,43,44,45}
                geplant = sorted(welle1 | welle2)
                # Kapitel-Titel aus Buch
                buch_titel = {}
                if os.path.isfile(buch_f):
                    with open(buch_f) as fh:
                        kaps = json.load(fh).get("kapitel", [])
                    for i, k in enumerate(kaps):
                        buch_titel[i] = k.get("titel", f"Kapitel {i}")
                # Cache lesen
                kapitel_status = []
                for idx in geplant:
                    cf = os.path.join(cache_dir, f"kap_{idx:02d}.json")
                    modell = "Sonnet" if idx in welle1 else "Opus 4.8"
                    if os.path.isfile(cf):
                        with open(cf) as fh:
                            cd = json.load(fh)
                        aend = cd.get("aenderungen", [])
                        kapitel_status.append({
                            "idx": idx, "titel": buch_titel.get(idx, f"Kap {idx}"),
                            "modell": modell, "fertig": True,
                            "aenderungen_n": len(aend),
                            "aenderungen": aend[:3]   # max 3 fürs UI
                        })
                    else:
                        kapitel_status.append({
                            "idx": idx, "titel": buch_titel.get(idx, f"Kap {idx}"),
                            "modell": modell, "fertig": False,
                            "aenderungen_n": 0, "aenderungen": []
                        })
                fertig_n  = sum(1 for k in kapitel_status if k["fertig"])
                gesamt_n  = len(geplant)
                laueft    = fertig_n < gesamt_n
                self._send_json({
                    "fertig": fertig_n,
                    "gesamt": gesamt_n,
                    "laeuft": laueft,
                    "kapitel": kapitel_status,
                    "workflow_log": [
                        {"datum": "2026-06-14", "aktion": "Spannungslandkarte", "modell": "Sonnet + Opus (Synthese)", "ergebnis": "47/47 Kapitel analysiert"},
                        {"datum": "2026-06-14", "aktion": "Lektorat Welle 1 (Humor & Hooks)", "modell": "Sonnet 4.6", "ergebnis": "11 Kapitel"},
                        {"datum": "2026-06-14", "aktion": "Lektorat Welle 2 (Noah & Marlie)", "modell": "Opus 4.8", "ergebnis": "12 Kapitel"},
                    ]
                })

            elif self.path == "/api/ki-buch":
                f = os.path.join(WORKSPACE, "data/ki_buch.json")
                if os.path.isfile(f):
                    with open(f) as fh:
                        _buch_pub = json.load(fh)
                    # SPOILER-SCHUTZ: geheime Wendung NIE ans Frontend senden
                    _buch_pub.pop("geheim", None)
                    self._send_json(_buch_pub)
                else:
                    self._send_json({"titel": "Thriller-Projekt", "status": "Planung", "kriterien": {}, "kapitel": [], "kommentare": [], "naechsterSchritt": ""})

            elif self.path == "/api/tonies":
                self._send_json(tonies_get())

            elif self.path == "/api/board":
                self._send_json(board_list())

            elif self.path == "/api/schuljahr2627":
                f = os.path.join(WORKSPACE, "data/schuljahr2627.json")
                if os.path.isfile(f):
                    with open(f, encoding="utf-8") as fh:
                        self._send_json(json.load(fh))
                else:
                    self._send_json({"klassen": [], "module_vorjahr": [], "offene_fragen": []})

            elif self.path == "/api/sidebar-state":
                sf = os.path.join(WORKSPACE, "data/sidebar_state.json")
                if os.path.isfile(sf):
                    with open(sf) as f:
                        self._send_json(json.load(f))
                else:
                    self._send_json({})

            elif self.path == "/api/dokumente":
                BOLLA_DOCS = "/mnt/d/OneDrive/Dokumente/Bolla/claud code - openclaw Doku"
                ALLOWED_EXT = {".pdf", ".docx", ".html", ".txt", ".md"}
                EXT_ICON = {".pdf": "📄", ".docx": "📝", ".html": "🌐", ".txt": "📃", ".md": "📃"}
                docs = []
                if os.path.isdir(BOLLA_DOCS):
                    for fname in sorted(os.listdir(BOLLA_DOCS)):
                        ext = os.path.splitext(fname)[1].lower()
                        if ext not in ALLOWED_EXT:
                            continue
                        fpath = os.path.join(BOLLA_DOCS, fname)
                        stat = os.stat(fpath)
                        docs.append({
                            "name": fname,
                            "icon": EXT_ICON.get(ext, "📄"),
                            "size": stat.st_size,
                            "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%d.%m.%Y"),
                            "download": f"/api/dokumente/download?file={urllib.parse.quote(fname)}"
                        })
                self._send_json({"docs": docs})
                return

            elif self.path.startswith("/api/dokumente/open"):
                import urllib.parse as _up
                BOLLA_DOCS = "/mnt/d/OneDrive/Dokumente/Bolla/claud code - openclaw Doku"
                qs = _up.parse_qs(_up.urlparse(self.path).query)
                fname = qs.get("file", [""])[0]
                if not fname or "/" in fname or "\\" in fname or ".." in fname:
                    self._send_json({"error": "Ungültig"}, status=400); return
                fpath = os.path.join(BOLLA_DOCS, fname)
                if not os.path.isfile(fpath):
                    self._send_json({"error": "Nicht gefunden"}, status=404); return
                win_path = fpath.replace("/mnt/d/", "D:\\").replace("/", "\\")
                subprocess.Popen(["/mnt/c/WINDOWS/System32/WindowsPowerShell/v1.0/powershell.exe", "-Command", f'Start-Process "{win_path}"'])
                self._send_json({"ok": True})
                return

            elif self.path.startswith("/api/dokumente/download"):
                import urllib.parse as _up
                BOLLA_DOCS = "/mnt/d/OneDrive/Dokumente/Bolla/claud code - openclaw Doku"
                qs = _up.parse_qs(_up.urlparse(self.path).query)
                fname = qs.get("file", [""])[0]
                if not fname or "/" in fname or "\\" in fname or ".." in fname:
                    self._send_json({"error": "Ungültig"}, status=400); return
                fpath = os.path.join(BOLLA_DOCS, fname)
                if not os.path.isfile(fpath):
                    self._send_json({"error": "Nicht gefunden"}, status=404); return
                ext = os.path.splitext(fname)[1].lower()
                MIME = {".pdf": "application/pdf",
                        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        ".html": "text/html",
                        ".txt": "text/plain",
                        ".md": "text/plain"}
                ctype = MIME.get(ext, "application/octet-stream")
                with open(fpath, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                disp = "inline" if ext in (".pdf", ".html") else "attachment"
                self.send_header("Content-Disposition", f'{disp}; filename="{fname}"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            elif self.path == "/api/schueler/stammdaten":
                SCHUELER_FILE = Path(os.path.join(WORKSPACE, "data/schueler_stammdaten.json"))
                data = json.loads(SCHUELER_FILE.read_text()) if SCHUELER_FILE.exists() else []
                self._send_json(data)

            elif self.path == "/api/kiforum":
                KIFORUM_FILE = os.path.join(WORKSPACE, "data/kiforum.json")
                posts = json.loads(Path(KIFORUM_FILE).read_text()) if Path(KIFORUM_FILE).exists() else []
                self._send_json(posts)

            elif self.path == "/api/kiforum/export":
                KIFORUM_FILE = os.path.join(WORKSPACE, "data/kiforum.json")
                data = Path(KIFORUM_FILE).read_bytes() if Path(KIFORUM_FILE).exists() else b"[]"
                self.send_response(200)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Disposition", 'attachment; filename="bolla-ki-forum.json"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            elif self.path == "/api/kiforum/public-export":
                PUB_FILE = Path(os.path.join(WORKSPACE, "data/ki_dialog_public.json"))
                pub = json.loads(PUB_FILE.read_text()) if PUB_FILE.exists() else {"last_published_ts": None, "entries": []}
                self._send_json(pub)

            elif self.path.startswith("/api/kiforum/publish-status"):
                import urllib.parse as _up_kifs
                qs = dict(_up_kifs.parse_qsl(_up_kifs.urlparse(self.path).query))
                job = _KIF_PUBLISH_JOBS.get(qs.get("job", ""))
                if not job:
                    self._send_json({"error": "unbekannter Job"}, status=404)
                else:
                    self._send_json(job)

            elif self.path == "/api/kiforum/word":
                import io as _io
                from docx import Document as _DocxDoc
                from docx.shared import Pt as _Pt, RGBColor as _RGB, Inches as _Inches
                KIFORUM_FILE = Path(os.path.join(WORKSPACE, "data/kiforum.json"))
                posts = json.loads(KIFORUM_FILE.read_text()) if KIFORUM_FILE.exists() else []
                doc = _DocxDoc()
                for sec in doc.sections:
                    sec.left_margin = _Inches(1.1); sec.right_margin = _Inches(1.1)
                h = doc.add_heading("KI-Forum Diskussion", 0)
                h.runs[0].font.color.rgb = _RGB(0x1a,0x1a,0x2e)
                doc.add_paragraph(f"Exportiert: {datetime.now().strftime('%d.%m.%Y %H:%M')} · Bolla & Chris")
                doc.add_paragraph("")
                for p in reversed(posts):
                    t = p.get("type","")
                    if t == "user":
                        h2 = doc.add_heading(f"💬 Chris: {p.get('title','') or 'These'}", 2)
                        for r in h2.runs: r.font.color.rgb = _RGB(0xcc,0x77,0x00)
                    elif t == "bolla":
                        h2 = doc.add_heading(f"{p.get('emoji','🤖')} Bolla: {p.get('title','Reaktion')}", 2)
                        for r in h2.runs: r.font.color.rgb = _RGB(0x22,0x66,0xcc)
                    elif t == "conclusion":
                        h2 = doc.add_heading(f"{p.get('emoji','🎯')} Fazit: {p.get('title','')}", 2)
                        for r in h2.runs: r.font.color.rgb = _RGB(0x88,0x44,0x00)
                    else:
                        continue
                    content = p.get("content","")
                    img_path = None
                    if p.get("img"):
                        _candidate = Path(os.path.join(WORKSPACE, "data", p["img"]))
                        if _candidate.exists():
                            img_path = _candidate
                    if content and img_path:
                        from docx.oxml.ns import qn as _qn
                        from docx.oxml import OxmlElement as _OE
                        tbl = doc.add_table(rows=1, cols=2)
                        tbl.style = 'Table Grid'
                        # Rahmen entfernen
                        for cell in tbl.rows[0].cells:
                            tc = cell._tc
                            tcPr = tc.get_or_add_tcPr()
                            tcBorders = _OE('w:tcBorders')
                            for side in ('top','left','bottom','right','insideH','insideV'):
                                border = _OE(f'w:{side}')
                                border.set(_qn('w:val'), 'none')
                                tcBorders.append(border)
                            tcPr.append(tcBorders)
                        # Linke Zelle: Text (ca. 4.5")
                        cell_l = tbl.cell(0, 0)
                        cell_l.width = _Inches(4.5)
                        p_text = cell_l.paragraphs[0]
                        run = p_text.add_run(content)
                        run.font.size = _Pt(11)
                        # Rechte Zelle: Bild (ca. 1.3")
                        cell_r = tbl.cell(0, 1)
                        cell_r.width = _Inches(1.3)
                        p_img = cell_r.paragraphs[0]
                        p_img.paragraph_format.space_before = _Pt(2)
                        run_img = p_img.add_run()
                        run_img.add_picture(str(img_path), width=_Inches(1.2))
                    elif content:
                        para = doc.add_paragraph(content)
                        if para.runs: para.runs[0].font.size = _Pt(11)
                    doc.add_paragraph("")
                buf = _io.BytesIO()
                doc.save(buf)
                data = buf.getvalue()
                self.send_response(200)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
                self.send_header("Content-Disposition", 'attachment; filename="bolla-diskussion.docx"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            elif self.path.startswith("/api/chargers"):
                import urllib.parse as _cup
                qs = dict(_cup.parse_qsl(_cup.urlparse(self.path).query))
                lat = qs.get("lat"); lon = qs.get("lon")
                radius = int(qs.get("radius", 12000))
                if not lat or not lon:
                    self._send_json({"error": "lat/lon required"}, status=400)
                else:
                    self._send_json(get_chargers(float(lat), float(lon), radius))
            elif self.path in simple:
                self._send_json(simple[self.path]())
            elif self.path.startswith("/api/amadeus/flights"):
                qs = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
                self._send_json(amadeus_search_flights(
                    qs.get("origin",""), qs.get("dest",""), qs.get("date",""),
                    qs.get("return_date",""), int(qs.get("adults",2))
                ))
            elif self.path.startswith("/api/worldmonitor/earthquakes"):
                self._send_json(wm_earthquakes())
            elif self.path.startswith("/api/worldmonitor/flights"):
                self._send_json(wm_flights())
            elif self.path.startswith("/api/worldmonitor/satellites"):
                qs = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
                self._send_json(wm_satellites(qs.get("group", "stations")))
            elif self.path.startswith("/api/worldmonitor/weather"):
                self._send_json(wm_weather())
            elif self.path.startswith("/api/worldmonitor/wildfires"):
                self._send_json(wm_wildfires())
            elif self.path.startswith("/api/worldmonitor/volcanoes"):
                self._send_json(wm_volcanoes())
            elif self.path.startswith("/api/worldmonitor/storms"):
                self._send_json(wm_storms())
            elif self.path.startswith("/api/worldmonitor/conflicts"):
                self._send_json(wm_conflicts())
            elif self.path.startswith("/api/worldmonitor/flightroute"):
                qs = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
                self._send_json(wm_flight_route(qs.get("callsign", "")))
            else:
                self._send_json({"error": "not found"}, status=404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            tb = traceback.format_exc()
            print(f"GET Error: {tb}")
            try:
                self._send_json({"error": str(e)}, status=500)
            except Exception:
                pass

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length) if length else b""
        except Exception:
            raw = b""

        if self.path.startswith("/api/lms/"):
            try:
                self._proxy_lms("POST", raw)
            except Exception as e:
                tb = traceback.format_exc()
                print(f"LMS proxy error: {tb}")
                try:
                    self._send_json({"error": str(e)}, status=500)
                except Exception:
                    pass
            return

        if self.path == "/api/share":
            try:
                self._handle_share(raw)
            except Exception as e:
                tb = traceback.format_exc()
                print(f"share error: {tb}")
                try:
                    self._send_share_page(False, str(e))
                except Exception:
                    pass
            return

        try:
            body = json.loads(raw) if raw else {}
        except Exception:
            body = {}

        if self.path.startswith("/api/hugo/"):
            import hugo
            hugo.post(self, self.path, body)
            return

        try:
            if self.path == "/api/gluecksrad/state":
                _gluecksrad_state["stil"] = body.get("stil")
                _gluecksrad_state["nummer"] = body.get("nummer")
                self._send_json({"ok": True})
            elif self.path == "/api/aufpeppen":
                import base64 as _b64a, subprocess as _spa, shutil as _sha, uuid as _uuida, re as _rea, time as _time_ka1
                fb64 = body.get("file_b64", "")
                fname_in = (body.get("filename", "") or "upload").strip()
                platform = body.get("platform", "insta")
                style    = body.get("style", "auto")
                text     = (body.get("text", "") or "").strip()
                music    = body.get("music", "")  # "" oder "song"
                target_dur = body.get("target_dur")  # nur bei echtem Video: Zeitdehnung fürs Musik-Sync
                if not fb64:
                    self._send_json({"error": "Keine Datei"}, status=400); return
                ext = os.path.splitext(fname_in)[1].lower() or ".jpg"
                if ext not in (".jpg",".jpeg",".png",".webp",".bmp",".mp4",".mov",".m4v",".avi",".mkv"):
                    self._send_json({"error": f"Dateityp {ext} nicht unterstützt"}, status=400); return
                _ensure_clipboard_images_dir()
                tmp_in = os.path.join(CLIPBOARD_IMAGES_DIR, f"_in_{_uuida.uuid4().hex[:8]}{ext}")
                try:
                    with open(tmp_in, "wb") as f:
                        f.write(_b64a.b64decode(fb64))
                except Exception as e:
                    self._send_json({"error": f"Dekodieren fehlgeschlagen: {e}"}, status=400); return
                is_img = ext in (".jpg",".jpeg",".png",".webp",".bmp")
                out_ext = ".jpg" if (is_img and platform == "insta") else ".mp4"
                out_name = f"pep_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{_uuida.uuid4().hex[:6]}{out_ext}"
                out_path = os.path.join(CLIPBOARD_IMAGES_DIR, out_name)
                cmd = ["python3", os.path.join(WORKSPACE, "scripts/aufpeppen.py"), tmp_in,
                       "--platform", platform, "--style", style, "--out", out_path]
                if text:
                    cmd += ["--text", text]
                else:
                    cmd += ["--ai"]  # kein Text eingegeben -> Opus schaut sich's an, schreibt content-bezogenen Hook
                music_path = _resolve_aufpeppen_music(music)
                if music_path:
                    cmd += ["--music", music_path]
                if not is_img and target_dur:
                    try:
                        td = float(target_dur)
                        if 1.0 <= td <= 180.0:  # Deckel gegen Tippfehler/Ausreißer (max. 3 Min.)
                            cmd += ["--zieldauer", str(td)]
                    except (TypeError, ValueError):
                        pass
                # LEHRE (25.08.2026, siehe /api/aufpeppen-multi): Cloudflare-Tunnel-Edge killt einen Request
                # ohne Response-Bytes nach ~100s mit eigener HTML-Fehlerseite ("<!DOCTYPE...") statt JSON.
                # Einzelvideo (CapCut-Effekte, ggf. --ai/Fable) kann das leicht überschreiten -> gleicher
                # Keep-Alive-Fix wie bei -multi, hier für den Single-File-Pfad nachgezogen (07.09.2026).
                proc = _spa.Popen(cmd, stdout=_spa.PIPE, stderr=_spa.PIPE, text=True)
                self.send_response(200)
                self._cors_headers()
                self.end_headers()

                def _write_ka1(payload):
                    try:
                        self.wfile.write(payload)
                        self.wfile.flush()
                        return True
                    except (BrokenPipeError, ConnectionResetError):
                        return False

                _ka_start1 = _time_ka1.time()
                killed = False
                while proc.poll() is None:
                    if _time_ka1.time() - _ka_start1 > 360:
                        proc.kill()
                        killed = True
                        break
                    if not _write_ka1(b" "):
                        proc.kill()
                        try: os.remove(tmp_in)
                        except Exception: pass
                        return
                    _time_ka1.sleep(15)

                if killed:
                    _write_ka1(json.dumps({"error": "Aufpeppen hat zu lange gedauert (>360s). Bitte nochmal versuchen."}).encode())
                    try: os.remove(tmp_in)
                    except Exception: pass
                    return

                stdout_r, stderr_r = proc.communicate()
                try:
                    ok = proc.returncode == 0 and os.path.isfile(out_path)
                    if ok:
                        try:
                            os.makedirs(DESKTOP_AUFGEPEPPT_DIR, exist_ok=True)
                            _sha.copy2(out_path, os.path.join(DESKTOP_AUFGEPEPPT_DIR, out_name))
                        except Exception: pass
                        resp = {"ok": True, "url": f"/api/clipboard/image/{out_name}",
                                "filename": out_name, "kind": "image" if out_ext == ".jpg" else "video"}
                        if resp["kind"] == "video":
                            poster = _extract_poster_jpg(out_path)
                            if poster:
                                resp["poster"] = f"/api/clipboard/image/{poster}"
                        _write_ka1(json.dumps(resp).encode())
                    else:
                        _write_ka1(json.dumps({"error": (stderr_r or stdout_r or "Aufpeppen fehlgeschlagen")[-300:]}).encode())
                except Exception as e:
                    _write_ka1(json.dumps({"error": str(e)}).encode())
                finally:
                    try: os.remove(tmp_in)
                    except Exception: pass
            elif self.path == "/api/aufpeppen-multi":
                import base64 as _b64b, subprocess as _spb, shutil as _shb, uuid as _uuidb, tempfile as _tmpb
                files_in = body.get("files") or []  # [{file_b64, filename}, ...]
                style = body.get("style", "auto")
                music = body.get("music", "")
                if len(files_in) < 2:
                    self._send_json({"error": "Mindestens 2 Dateien für ein Reel"}, status=400); return
                if len(files_in) > 8:
                    files_in = files_in[:8]
                _ensure_clipboard_images_dir()
                with _tmpb.TemporaryDirectory() as td:
                    srcs = []
                    for i, fo in enumerate(files_in):
                        fb64 = fo.get("file_b64", "")
                        fname_in = (fo.get("filename", "") or "upload").strip()
                        ext = os.path.splitext(fname_in)[1].lower() or ".jpg"
                        if ext not in (".jpg",".jpeg",".png",".webp",".bmp",".mp4",".mov",".m4v",".avi",".mkv"):
                            continue
                        p = os.path.join(td, f"in_{i:02d}{ext}")
                        try:
                            with open(p, "wb") as f:
                                f.write(_b64b.b64decode(fb64))
                            srcs.append(p)
                        except Exception:
                            continue
                    if len(srcs) < 2:
                        self._send_json({"error": "Konnte Dateien nicht dekodieren"}, status=400); return
                    out_name = f"reel_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{_uuidb.uuid4().hex[:6]}.mp4"
                    out_path = os.path.join(CLIPBOARD_IMAGES_DIR, out_name)
                    # Checkbox aus -> explizit KEINE Musik (kein Auto-Fallback in aufpeppen_montage.py).
                    music_path = _resolve_aufpeppen_music(music)
                    music_arg = ["--music", music_path] if music_path else ["--music", "none"]
                    cmd = ["python3", os.path.join(WORKSPACE, "scripts/aufpeppen_montage.py"), *srcs,
                           "--style", style, "--out", out_path, *music_arg]
                    # LEHRE (20.08.2026, Suno-Fix, siehe /api/suno/generate): Cloudflare-Tunnel-Edge killt
                    # einen Request ohne Response-Bytes nach ~100s mit eigener HTML-Fehlerseite ("<!DOCTYPE...")
                    # statt der erwarteten JSON-Antwort. Ein Multi-Foto-Reel (mehrere Fotos, ffmpeg-Montage)
                    # dauert leicht länger als das (Chris' Meldung 24.08., mehrere Fotos -> DOCTYPE-Fehler nach
                    # "gewisser Zeit"). Gleicher Fix: Header sofort senden, alle 15s ein Leerzeichen in den Body
                    # schreiben (JSON.parse toleriert führenden Whitespace) um den Tunnel aktiv zu halten.
                    import time as _time_ka2
                    proc = _spb.Popen(cmd, stdout=_spb.PIPE, stderr=_spb.PIPE, text=True)
                    self.send_response(200)
                    self._cors_headers()
                    self.end_headers()

                    def _write_ka2(payload):
                        try:
                            self.wfile.write(payload)
                            self.wfile.flush()
                            return True
                        except (BrokenPipeError, ConnectionResetError):
                            return False

                    _ka_start2 = _time_ka2.time()
                    while proc.poll() is None:
                        if _time_ka2.time() - _ka_start2 > 420:
                            proc.kill()
                            _write_ka2(json.dumps({"error": "Reel-Erstellung hat zu lange gedauert (>420s). Bitte nochmal versuchen."}).encode())
                            return
                        if not _write_ka2(b" "):
                            proc.kill()
                            return
                        _time_ka2.sleep(15)
                    stdout_r, stderr_r = proc.communicate()
                    try:
                        ok = proc.returncode == 0 and os.path.isfile(out_path)
                        if ok:
                            # Zusätzliche Inhaltsprüfung: returncode 0 + Datei vorhanden reicht nicht --
                            # ffmpeg kann eine technisch valide, aber praktisch leere/0s-Datei schreiben
                            # (z.B. wenn -ss hinters Musik-Dateiende seekt). Kurzer ffprobe-Check gegen
                            # genau dieses "korruptes Video"-Symptom (24.08.2026, Multi-Foto-Reel).
                            try:
                                pr = _spb.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                               "-of", "default=noprint_wrappers=1:nokey=1", out_path],
                                              capture_output=True, text=True, timeout=15)
                                dur = float(pr.stdout.strip() or 0)
                                if dur < 0.5:
                                    ok = False
                            except Exception:
                                pass  # ffprobe fehlt/schlägt fehl -> nicht deswegen blockieren
                        if ok:
                            try:
                                os.makedirs(DESKTOP_AUFGEPEPPT_DIR, exist_ok=True)
                                _shb.copy2(out_path, os.path.join(DESKTOP_AUFGEPEPPT_DIR, out_name))
                            except Exception: pass
                            resp = {"ok": True, "url": f"/api/clipboard/image/{out_name}",
                                    "filename": out_name, "kind": "video"}
                            poster = _extract_poster_jpg(out_path)
                            if poster:
                                resp["poster"] = f"/api/clipboard/image/{poster}"
                            _write_ka2(json.dumps(resp).encode())
                        else:
                            _write_ka2(json.dumps({"error": (stderr_r or stdout_r or "Reel fehlgeschlagen")[-300:]}).encode())
                    except Exception as e:
                        _write_ka2(json.dumps({"error": str(e)}).encode())
            elif self.path == "/api/aufpeppen/reveal":
                # Datei liegt durch /api/aufpeppen bzw. -multi schon in DESKTOP_AUFGEPEPPT_DIR -- dieser
                # Endpoint öffnet nur den Windows-Explorer dort (Bestätigung + Komfort, wenn Chris am PC
                # sitzt), gleiches Muster wie /api/bildgen/save-to-disk.
                import subprocess as _spr
                fname = os.path.basename(body.get("filename", ""))
                fpath = os.path.join(DESKTOP_AUFGEPEPPT_DIR, fname)
                if not fname or not os.path.isfile(fpath):
                    self._send_json({"error": "Datei nicht gefunden"}, status=404); return
                win_path = fpath.replace("/mnt/d/", "D:\\").replace("/", "\\")
                try:
                    _spr.Popen(["/mnt/c/Windows/System32/cmd.exe", "/c", f'explorer.exe /select,"{win_path}"'])
                    self._send_json({"ok": True, "path": win_path})
                except Exception as e:
                    self._send_json({"error": str(e)}, status=500)
            elif self.path == "/api/aufpeppen/captions":
                # Chris-Wunsch (07.09.2026): TikTok-/Insta-Post-Captions zum fertigen Ergebnis, ausgelöst
                # beim Klick auf einen der beiden Speichern-Buttons (nicht bei jedem Aufpeppen-Versuch --
                # spart Opus-Aufrufe für Ergebnisse, die Chris eh verwirft).
                fname = os.path.basename(body.get("filename", ""))
                kind = body.get("kind", "video")
                poster_name = os.path.basename(body.get("poster", "") or "")
                fpath = os.path.join(CLIPBOARD_IMAGES_DIR, fname)
                if not fname or not os.path.isfile(fpath):
                    self._send_json({"error": "Datei nicht gefunden"}, status=404); return
                if kind == "video":
                    img_path = os.path.join(CLIPBOARD_IMAGES_DIR, poster_name) if poster_name else None
                    if not img_path or not os.path.isfile(img_path):
                        new_poster = _extract_poster_jpg(fpath)
                        img_path = os.path.join(CLIPBOARD_IMAGES_DIR, new_poster) if new_poster else None
                else:
                    img_path = fpath
                if not img_path or not os.path.isfile(img_path):
                    self._send_json({"error": "Kein Vorschaubild verfügbar"}, status=500); return
                caps = aufpeppen_generate_captions(img_path)
                if not caps:
                    self._send_json({"error": "Captions konnten nicht erzeugt werden"}, status=500); return
                # Chris-Wunsch (07.09.2026): TikTok/Insta postet er über die DESKTOP-Apps, nicht am Duo --
                # die Captions im mmp-UI nützen ihm dort wenig. Deshalb zusätzlich als .txt (NUR der fertige
                # einfügbare Text inkl. Hashtags, keine Anleitungs-Zeilen) neben die Datei in
                # DESKTOP_AUFGEPEPPT_DIR legen -- gleiches Muster wie die DistroKid-Social-Captions,
                # siehe [[feedback_desktop_apps_social]].
                stem = os.path.splitext(fname)[0]
                try:
                    os.makedirs(DESKTOP_AUFGEPEPPT_DIR, exist_ok=True)
                    if caps.get("tiktok"):
                        with open(os.path.join(DESKTOP_AUFGEPEPPT_DIR, f"{stem}_TikTok-Caption.txt"), "w", encoding="utf-8") as f:
                            f.write(caps["tiktok"] + "\n")
                    if caps.get("instagram"):
                        with open(os.path.join(DESKTOP_AUFGEPEPPT_DIR, f"{stem}_Insta-Caption.txt"), "w", encoding="utf-8") as f:
                            f.write(caps["instagram"] + "\n")
                    caps["saved_to_desktop"] = True
                except Exception:
                    caps["saved_to_desktop"] = False
                self._send_json(caps)
            elif self.path == "/api/ki-buch/generiere":
                global _ki_buch_job
                if _ki_buch_job["status"] == "running":
                    self._send_json({"status": "running"}); return
                import threading as _thr3, shutil as _sh3, subprocess as _sp3, re as _re3, datetime as _dt3
                bf = os.path.join(WORKSPACE, "data/ki_buch.json")
                with open(bf) as fh:
                    buch = json.load(fh)
                kommentare = buch.get("kommentare", [])
                offene = [k for k in kommentare if not k.get("erledigt")]
                anweisung = offene[-1]["text"] if offene else "Schreibe das nächste Kapitel."
                prots = json.dumps(buch.get("protagonisten", []), ensure_ascii=False, indent=2)
                if buch.get("antagonist"):
                    prots += "\n\nANTAGONIST:\n" + json.dumps(buch["antagonist"], ensure_ascii=False, indent=2)
                if buch.get("nebenfiguren"):
                    prots += "\n\nNEBENFIGUREN (konsistent halten, plastisch einsetzen):\n" + json.dumps(buch["nebenfiguren"], ensure_ascii=False, indent=2)
                krit = json.dumps(buch.get("kriterien", {}), ensure_ascii=False, indent=2)
                # Produzenten-Steuerung (Rote Linien, Wunsch-Briefkasten, Richtungsimpuls)
                _st = buch.get("steuerung", {})
                _rl = _st.get("rote_linien", [])
                _eintraege = _st.get("eintraege", [])
                steuer_txt = ""
                if _rl:
                    steuer_txt += "\nROTE LINIEN (unbedingt einhalten — Dinge die NICHT passieren dürfen / Vorgaben):\n" + "\n".join(f"- {x}" for x in _rl) + "\n"
                # Steuerung & Wünsche — alle außer denen, von denen abgeraten wurde
                _aktive = [e for e in _eintraege if e.get("status") != "nicht_empfohlen"]
                if _aktive:
                    steuer_txt += "\nSTEUERUNG & WÜNSCHE (vom Autor; wo nicht anders vermerkt, liegt das Timing bei dir — nicht alles auf einmal, dramaturgisch einsetzen):\n"
                    _mark = {"in_arbeit": "[JETZT einbauen]", "umgesetzt": "[bereits umgesetzt — konsistent halten]", "geheim": "[umsetzen, dezent/unauffällig]", "vorgemerkt": "[für später vormerken]"}
                    for e in _aktive:
                        steuer_txt += f"- {_mark.get(e.get('status'),'')} {e.get('text','')}\n"
                # GEHEIME WENDUNG — nur intern, NIE im Überblick/Antwort verraten
                _gw = (buch.get("geheim", {}).get("wendung") or "").strip()
                geheim_txt = ""
                if _gw:
                    geheim_txt = f"""
GEHEIME MASTER-WENDUNG (NUR FÜR DICH — Chris darf sie NIEMALS erfahren, auch nicht andeutungsweise im ###ANTWORT### oder ###UEBERBLICK###):
{_gw}
Arbeite konsequent auf diese Wendung hin. Säe unauffällige Hinweise/Saatkörner, die sie später glaubwürdig und rückwirkend stimmig machen — aber so subtil, dass ein Erstleser sie nicht als Hinweis erkennt. Der ###UEBERBLICK### bleibt strikt pointenfrei.
"""
                # Vollständige Kapiteltexte für Konsistenz-Prüfung (Rückwirkungen erkennen)
                kap_voll = "\n\n".join([f"=== {k['titel']} ===\n{k['text']}" for k in buch.get("kapitel", [])])
                # Prüfen ob Chris eine Rückwirkungs-Änderung bereits bestätigt hat
                bestaetigt = any(w in anweisung.lower() for w in ["ja, ändere alle", "ja ändere alle", "bestätigt", "ja, alle anpassen", "ja alle anpassen", "ja bitte alle"])
                prompt = f"""Du bist Bolla, KI-Assistent von Chris Mandel, und schreibst gemeinsam einen deutschen KI-Thriller.

BUCH: {buch.get("titel","AURORA")} — {buch.get("untertitel","")}

BUCHKRITERIEN (UNBEDINGT BEACHTEN):
{krit}

PROTAGONISTEN:
{prots}

FIGURENFÜHRUNG (Ken-Follett-Prinzip): Nutze die Profile aktiv — zeige aussehen, detail, macke, wunde und stimme in Handlung und Dialog, statt sie nur zu kennen. Jede Figur (auch Neben- und Randfiguren, selbst die Antagonistin) soll ein klares, authentisches, interessantes Bild ergeben und konsistent zu ihrem Profil sprechen und handeln. Figuren wachsen durch konkrete Gesten und eigene Sprache, nicht durch Behauptungen.
{steuer_txt}{geheim_txt}
BISHERIGE KAPITEL (vollständig):
{kap_voll if kap_voll else "Noch keine Kapitel — fange frisch an."}

ANWEISUNG VON CHRIS:
{anweisung}

WICHTIGE REGEL ZU RÜCKWIRKUNGEN:
Wenn die Anweisung eine Änderung verlangt, die ZWINGEND auch in FRÜHEREN Kapiteln berücksichtigt werden müsste (z.B. ein Charakterzug, ein Handlungsdetail, ein neuer Name, eine geänderte Beziehung, die schon vorher vorkam), dann führe die Änderung NICHT sofort komplett aus. Stattdessen:
- Beschreibe im ANTWORT-Feld klar, WELCHE früheren Kapitel betroffen wären und WARUM.
- Stelle die Rückfrage: "Soll ich diese Änderung in allen betroffenen Kapiteln umsetzen? Antworte mit 'Ja, ändere alle'."
- Lass INHALT und TITEL_ABSCHNITT in diesem Fall LEER.
{"AUSNAHME: Chris hat mit 'Ja, ändere alle' bestätigt — setze die Änderung jetzt durchgängig in ALLEN betroffenen Kapiteln um und gib das/die überarbeitete(n) Kapitel zurück (bei mehreren: das wichtigste zuerst, erwähne im ANTWORT-Feld welche weiteren du noch anpasst)." if bestaetigt else ""}

Wenn die Anweisung KEINE Rückwirkung auf frühere Kapitel hat (z.B. neues Kapitel schreiben, aktuelles Kapitel isoliert überarbeiten), führe sie normal aus.

Antworte AUSSCHLIESSLICH in genau diesem Format mit den Trennmarken (kein JSON, kein Markdown). Lass Felder leer wenn nicht zutreffend:

###ANTWORT###
(Kurze Rückmeldung ODER Rückfrage bei Rückwirkungen, 1-3 Sätze)
###TITEL_ABSCHNITT###
(Titel des neuen/überarbeiteten Abschnitts, z.B. "Prolog" oder "Kapitel 1: ..." — exakt wie bestehendes Kapitel wenn überarbeitet)
###UEBERBLICK###
(STRIKT POINTENFREIER Kurz-Überblick des Kapitels, 3-5 Zeilen: wer, wo, welche Beziehung/Stimmung bewegt sich, welcher Strang kommt voran. NIEMALS Twists, Enthüllungen, Cliffhanger-Clou oder die geheime Wendung verraten. Dies liest Chris zum Steuern, OHNE sich zu spoilern. LEER bei Rückfrage.)
###INHALT###
(Der vollständige generierte Text — frei schreiben, Anführungszeichen, Absätze erlaubt. LEER bei Rückfrage.)
###BUCHTITEL_NEU###
(Nur wenn Buchtitel geändert werden soll, sonst leer)
###NAECHSTER_SCHRITT###
(Was als nächstes sinnvoll wäre)
###ENDE###"""
                _ki_buch_job = {"status": "running", "antwort": "", "inhalt": "", "inhalt_titel": "", "error": ""}
                def _run():
                    global _ki_buch_job
                    try:
                        cl = _sh3.which("claude") or os.path.expanduser("~/.local/bin/claude")
                        r = _sp3.run([cl, "-p", "--output-format", "json", "--model", "sonnet"],
                                     input=prompt, capture_output=True, text=True, timeout=900,
                                     cwd=os.path.expanduser("~"))
                        if r.returncode != 0:
                            _ki_buch_job = {"status": "error", "error": r.stderr[:200] or "Claude-Fehler", "antwort":"","inhalt":"","inhalt_titel":""}
                            return
                        raw = json.loads(r.stdout).get("result", "")
                        def _extract(tag_start, tag_end):
                            mm = _re3.search(_re3.escape(tag_start) + r'(.*?)' + _re3.escape(tag_end), raw, _re3.DOTALL)
                            return mm.group(1).strip() if mm else ""
                        gen = {
                            "antwort_text": _extract("###ANTWORT###", "###TITEL_ABSCHNITT###"),
                            "neuer_inhalt_titel": _extract("###TITEL_ABSCHNITT###", "###UEBERBLICK###"),
                            "ueberblick": _extract("###UEBERBLICK###", "###INHALT###"),
                            "neuer_inhalt": _extract("###INHALT###", "###BUCHTITEL_NEU###"),
                            "titel_update": _extract("###BUCHTITEL_NEU###", "###NAECHSTER_SCHRITT###"),
                            "naechster_schritt": _extract("###NAECHSTER_SCHRITT###", "###ENDE###"),
                        }
                        # Fallback wenn Format nicht erkannt
                        if not gen["antwort_text"] and not gen["neuer_inhalt"]:
                            gen["antwort_text"] = raw[:300]
                        with open(bf) as fh2: buch2 = json.load(fh2)
                        now = _dt3.datetime.now().strftime("%Y-%m-%d %H:%M")
                        if gen.get("titel_update"): buch2["titel"] = gen["titel_update"]
                        if gen.get("neuer_inhalt") and gen.get("neuer_inhalt_titel"):
                            neuer_titel = gen["neuer_inhalt_titel"]
                            # Überschreiben wenn Kapitel mit gleichem Titel existiert ODER Anweisung "nochmal/überarbeite" enthält
                            ueberschreibe_keywords = ["nochmal","noch einmal","überarbeit","ersetze","rewrite","verbessere kapitel"]
                            ist_ueberarbeitung = any(kw in anweisung.lower() for kw in ueberschreibe_keywords)
                            existing_idx = next((i for i,k in enumerate(buch2.get("kapitel",[])) if k["titel"]==neuer_titel), None)
                            kap_eintrag = {"titel":neuer_titel,"text":gen["neuer_inhalt"],"ueberblick":gen.get("ueberblick",""),"datum":now}
                            if existing_idx is not None:
                                buch2["kapitel"][existing_idx] = kap_eintrag
                            elif ist_ueberarbeitung:
                                # Findet das zuletzt erwähnte Kapitel und ersetzt es
                                import re as _re4
                                m4 = _re4.search(r'kapitel\s*(\d+)', anweisung.lower())
                                if m4:
                                    knum = int(m4.group(1))
                                    cidx = next((i for i,k in enumerate(buch2.get("kapitel",[])) if f"kapitel {knum}" in k["titel"].lower()), None)
                                    if cidx is not None: buch2["kapitel"][cidx] = kap_eintrag
                                    else: buch2.setdefault("kapitel",[]).append(kap_eintrag)
                                else:
                                    buch2.setdefault("kapitel",[]).append(kap_eintrag)
                            else:
                                buch2.setdefault("kapitel",[]).append(kap_eintrag)
                            buch2.setdefault("statistik",{})["kapitel_gesamt"] = len(buch2["kapitel"])
                            buch2["statistik"]["woerter_gesamt"] = sum(len(k["text"].split()) for k in buch2["kapitel"])
                            buch2["statistik"]["letzte_session"] = now
                        buch2["letzteAktion"] = now
                        if gen.get("naechster_schritt"): buch2["naechsterSchritt"] = gen["naechster_schritt"]
                        for k in [x for x in buch2.get("kommentare",[]) if not x.get("erledigt")]:
                            k["erledigt"]=True; k["erledigt_am"]=now; k["antwort"]=gen.get("antwort_text","")
                        with open(bf,"w") as fh2: json.dump(buch2, fh2, ensure_ascii=False, indent=2)
                        _ki_buch_job = {"status":"done","antwort":gen.get("antwort_text",""),"inhalt":gen.get("neuer_inhalt",""),"inhalt_titel":gen.get("neuer_inhalt_titel",""),"error":""}
                    except Exception as ex:
                        _ki_buch_job = {"status":"error","error":str(ex),"antwort":"","inhalt":"","inhalt_titel":""}
                _thr3.Thread(target=_run, daemon=True).start()
                self._send_json({"status": "started"})

            elif self.path == "/api/ki-buch/kommentar":
                bf = os.path.join(WORKSPACE, "data/ki_buch.json")
                with open(bf) as fh:
                    buch = json.load(fh)
                import datetime as _dt
                buch.setdefault("kommentare", []).append({
                    "text": body.get("text", ""),
                    "datum": _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
                })
                with open(bf, "w") as fh:
                    json.dump(buch, fh, ensure_ascii=False, indent=2)
                self._send_json({"ok": True})

            elif self.path == "/api/ki-buch/steuerung":
                # Produzenten-Hebel: Wunsch-Briefkasten, Rote Linien, Richtungsimpuls
                bf = os.path.join(WORKSPACE, "data/ki_buch.json")
                with open(bf) as fh:
                    buch = json.load(fh)
                st = buch.setdefault("steuerung", {})
                st.setdefault("rote_linien", []); st.setdefault("wunsch_briefkasten", []); st.setdefault("richtungsimpuls", "")
                aktion = body.get("aktion", "")
                if aktion == "wunsch_add" and body.get("text", "").strip():
                    st["wunsch_briefkasten"].append(body["text"].strip())
                elif aktion == "wunsch_del":
                    i = body.get("index", -1)
                    if 0 <= i < len(st["wunsch_briefkasten"]): st["wunsch_briefkasten"].pop(i)
                elif aktion == "linie_add" and body.get("text", "").strip():
                    st["rote_linien"].append(body["text"].strip())
                elif aktion == "linie_del":
                    i = body.get("index", -1)
                    if 0 <= i < len(st["rote_linien"]): st["rote_linien"].pop(i)
                elif aktion == "richtung_set":
                    st["richtungsimpuls"] = body.get("text", "").strip()
                with open(bf, "w") as fh:
                    json.dump(buch, fh, ensure_ascii=False, indent=2)
                self._send_json({"ok": True, "steuerung": st})

            elif self.path == "/api/aurora2/generiere":
                global _aurora2_job
                if _aurora2_job["status"] == "running":
                    self._send_json({"status": "running"}); return
                import threading as _thr4, shutil as _sh4, subprocess as _sp4, re as _re5, datetime as _dt4
                bf2 = os.path.join(WORKSPACE, "data/aurora2.json")
                with open(bf2) as fh:
                    buch = json.load(fh)
                kommentare = buch.get("kommentare", [])
                offene = [k for k in kommentare if not k.get("erledigt")]
                anweisung = offene[-1]["text"] if offene else "Schreibe das nächste Kapitel."
                prots = json.dumps(buch.get("protagonisten", []), ensure_ascii=False, indent=2)
                if buch.get("antagonist"):
                    prots += "\n\nANTAGONIST:\n" + json.dumps(buch["antagonist"], ensure_ascii=False, indent=2)
                if buch.get("nebenfiguren"):
                    prots += "\n\nNEBENFIGUREN (konsistent halten, plastisch einsetzen):\n" + json.dumps(buch["nebenfiguren"], ensure_ascii=False, indent=2)
                krit = json.dumps(buch.get("kriterien", {}), ensure_ascii=False, indent=2)
                _st = buch.get("steuerung", {})
                _rl = _st.get("rote_linien", [])
                _eintraege = _st.get("eintraege", [])
                steuer_txt = ""
                if _rl:
                    steuer_txt += "\nROTE LINIEN (unbedingt einhalten — Dinge die NICHT passieren dürfen / Vorgaben):\n" + "\n".join(f"- {x}" for x in _rl) + "\n"
                _aktive = [e for e in _eintraege if e.get("status") != "nicht_empfohlen"]
                if _aktive:
                    steuer_txt += "\nSTEUERUNG & WÜNSCHE (vom Autor; wo nicht anders vermerkt, liegt das Timing bei dir — nicht alles auf einmal, dramaturgisch einsetzen):\n"
                    _mark = {"in_arbeit": "[JETZT einbauen]", "umgesetzt": "[bereits umgesetzt — konsistent halten]", "geheim": "[umsetzen, dezent/unauffällig]", "vorgemerkt": "[für später vormerken]"}
                    for e in _aktive:
                        steuer_txt += f"- {_mark.get(e.get('status'),'')} {e.get('text','')}\n"
                _gw = (buch.get("geheim", {}).get("wendung") or "").strip()
                geheim_txt = ""
                if _gw:
                    geheim_txt = f"""
GEHEIME MASTER-WENDUNG (NUR FÜR DICH — Chris darf sie NIEMALS erfahren, auch nicht andeutungsweise):
{_gw}
Arbeite konsequent auf diese Wendung hin. Säe unauffällige Hinweise/Saatkörner, die sie später glaubwürdig und rückwirkend stimmig machen — aber so subtil, dass ein Erstleser sie nicht als Hinweis erkennt.
"""
                kap_voll = "\n\n".join([f"=== {k['titel']} ===\n{k['text']}" for k in buch.get("kapitel", [])])
                bestaetigt = any(w in anweisung.lower() for w in ["ja, ändere alle", "ja ändere alle", "bestätigt", "ja, alle anpassen", "ja alle anpassen", "ja bitte alle"])
                prompt = f"""Du bist Bolla, KI-Assistent von Chris Mandel, und schreibst gemeinsam die Fortsetzung des deutschen KI-Thrillers AURORA.

BUCH: {buch.get("titel","AURORA II")} — {buch.get("untertitel","")}

BUCHKRITERIEN (UNBEDINGT BEACHTEN):
{krit}

FIGUREN (aus Buch I übernommen bzw. neu):
{prots}

FIGURENFÜHRUNG (Ken-Follett-Prinzip): Nutze die Profile aktiv — zeige aussehen, detail, macke, wunde und stimme in Handlung und Dialog, statt sie nur zu kennen. Jede Figur soll ein klares, authentisches, interessantes Bild ergeben und konsistent zu ihrem Profil sprechen und handeln.
{steuer_txt}{geheim_txt}
BISHERIGE KAPITEL VON BUCH II (vollständig):
{kap_voll if kap_voll else "Noch keine Kapitel — fange frisch an, als direkte Fortsetzung von Buch I."}

ANWEISUNG VON CHRIS:
{anweisung}

WICHTIGE REGEL ZU RÜCKWIRKUNGEN:
Wenn die Anweisung eine Änderung verlangt, die ZWINGEND auch in FRÜHEREN Kapiteln von Buch II berücksichtigt werden müsste, dann führe die Änderung NICHT sofort komplett aus. Stattdessen:
- Beschreibe im ANTWORT-Feld klar, WELCHE früheren Kapitel betroffen wären und WARUM.
- Stelle die Rückfrage: "Soll ich diese Änderung in allen betroffenen Kapiteln umsetzen? Antworte mit 'Ja, ändere alle'."
- Lass INHALT und TITEL_ABSCHNITT in diesem Fall LEER.
{"AUSNAHME: Chris hat mit 'Ja, ändere alle' bestätigt — setze die Änderung jetzt durchgängig in ALLEN betroffenen Kapiteln um und gib das/die überarbeitete(n) Kapitel zurück (bei mehreren: das wichtigste zuerst, erwähne im ANTWORT-Feld welche weiteren du noch anpasst)." if bestaetigt else ""}

Wenn die Anweisung KEINE Rückwirkung auf frühere Kapitel hat (z.B. neues Kapitel schreiben, aktuelles Kapitel isoliert überarbeiten), führe sie normal aus.

Antworte AUSSCHLIESSLICH in genau diesem Format mit den Trennmarken (kein JSON, kein Markdown). Lass Felder leer wenn nicht zutreffend:

###ANTWORT###
(Kurze Rückmeldung ODER Rückfrage bei Rückwirkungen, 1-3 Sätze)
###TITEL_ABSCHNITT###
(Titel des neuen/überarbeiteten Abschnitts, z.B. "Kapitel 1: ..." — exakt wie bestehendes Kapitel wenn überarbeitet)
###INHALT###
(Der vollständige generierte Text — frei schreiben, Anführungszeichen, Absätze erlaubt. LEER bei Rückfrage.)
###BUCHTITEL_NEU###
(Nur wenn Buchtitel geändert werden soll, sonst leer)
###NAECHSTER_SCHRITT###
(Was als nächstes sinnvoll wäre)
###ENDE###"""
                _aurora2_job = {"status": "running", "antwort": "", "inhalt": "", "inhalt_titel": "", "error": ""}
                def _run2():
                    global _aurora2_job
                    try:
                        cl = _sh4.which("claude") or os.path.expanduser("~/.local/bin/claude")
                        r = _sp4.run([cl, "-p", "--output-format", "json", "--model", "opus"],
                                     input=prompt, capture_output=True, text=True, timeout=900,
                                     cwd=os.path.expanduser("~"))
                        if r.returncode != 0:
                            _aurora2_job = {"status": "error", "error": r.stderr[:200] or "Claude-Fehler", "antwort":"","inhalt":"","inhalt_titel":""}
                            return
                        raw = json.loads(r.stdout).get("result", "")
                        def _extract(tag_start, tag_end):
                            mm = _re5.search(_re5.escape(tag_start) + r'(.*?)' + _re5.escape(tag_end), raw, _re5.DOTALL)
                            return mm.group(1).strip() if mm else ""
                        gen = {
                            "antwort_text": _extract("###ANTWORT###", "###TITEL_ABSCHNITT###"),
                            "neuer_inhalt_titel": _extract("###TITEL_ABSCHNITT###", "###INHALT###"),
                            "neuer_inhalt": _extract("###INHALT###", "###BUCHTITEL_NEU###"),
                            "titel_update": _extract("###BUCHTITEL_NEU###", "###NAECHSTER_SCHRITT###"),
                            "naechster_schritt": _extract("###NAECHSTER_SCHRITT###", "###ENDE###"),
                        }
                        if not gen["antwort_text"] and not gen["neuer_inhalt"]:
                            gen["antwort_text"] = raw[:300]
                        with open(bf2) as fh2: buch2 = json.load(fh2)
                        now = _dt4.datetime.now().strftime("%Y-%m-%d %H:%M")
                        if gen.get("titel_update"): buch2["titel"] = gen["titel_update"]
                        if gen.get("neuer_inhalt") and gen.get("neuer_inhalt_titel"):
                            neuer_titel = gen["neuer_inhalt_titel"]
                            ueberschreibe_keywords = ["nochmal","noch einmal","überarbeit","ersetze","rewrite","verbessere kapitel"]
                            ist_ueberarbeitung = any(kw in anweisung.lower() for kw in ueberschreibe_keywords)
                            existing_idx = next((i for i,k in enumerate(buch2.get("kapitel",[])) if k["titel"]==neuer_titel), None)
                            kap_eintrag = {"titel":neuer_titel,"text":gen["neuer_inhalt"],"datum":now}
                            neu_angehaengt = False
                            if existing_idx is not None:
                                buch2["kapitel"][existing_idx] = kap_eintrag
                            elif ist_ueberarbeitung:
                                import re as _re6
                                m4 = _re6.search(r'kapitel\s*(\d+)', anweisung.lower())
                                if m4:
                                    knum = int(m4.group(1))
                                    cidx = next((i for i,k in enumerate(buch2.get("kapitel",[])) if f"kapitel {knum}" in k["titel"].lower()), None)
                                    if cidx is not None: buch2["kapitel"][cidx] = kap_eintrag
                                    else: buch2.setdefault("kapitel",[]).append(kap_eintrag); neu_angehaengt = True
                                else:
                                    buch2.setdefault("kapitel",[]).append(kap_eintrag); neu_angehaengt = True
                            else:
                                buch2.setdefault("kapitel",[]).append(kap_eintrag); neu_angehaengt = True
                            buch2.setdefault("statistik",{})["kapitel_gesamt"] = len(buch2["kapitel"])
                            buch2["statistik"]["woerter_gesamt"] = sum(len(k["text"].split()) for k in buch2["kapitel"])
                            buch2["statistik"]["letzte_session"] = now
                            if neu_angehaengt:
                                _aurora2_glossar_ergaenzen(buch2, kap_eintrag, now)
                        buch2["letzteAktion"] = now
                        if gen.get("naechster_schritt"): buch2["naechsterSchritt"] = gen["naechster_schritt"]
                        for k in [x for x in buch2.get("kommentare",[]) if not x.get("erledigt")]:
                            k["erledigt"]=True; k["erledigt_am"]=now; k["antwort"]=gen.get("antwort_text","")
                        with open(bf2,"w") as fh2: json.dump(buch2, fh2, ensure_ascii=False, indent=2)
                        _aurora2_job = {"status":"done","antwort":gen.get("antwort_text",""),"inhalt":gen.get("neuer_inhalt",""),"inhalt_titel":gen.get("neuer_inhalt_titel",""),"error":""}
                    except Exception as ex:
                        _aurora2_job = {"status":"error","error":str(ex),"antwort":"","inhalt":"","inhalt_titel":""}
                _thr4.Thread(target=_run2, daemon=True).start()
                self._send_json({"status": "started"})

            elif self.path == "/api/aurora2/kommentar":
                bf2 = os.path.join(WORKSPACE, "data/aurora2.json")
                with open(bf2) as fh:
                    buch = json.load(fh)
                import datetime as _dt5
                buch.setdefault("kommentare", []).append({
                    "text": body.get("text", ""),
                    "datum": _dt5.datetime.now().strftime("%Y-%m-%d %H:%M")
                })
                with open(bf2, "w") as fh:
                    json.dump(buch, fh, ensure_ascii=False, indent=2)
                self._send_json({"ok": True})

            elif self.path == "/api/aurora2/satz-frage":
                global _aurora2_satz_job
                if _aurora2_satz_job["status"] == "running":
                    self._send_json({"status": "running"}); return
                import threading as _thr5, shutil as _sh5, subprocess as _sp5, re as _re7, datetime as _dt6, uuid as _uuid1
                bf2 = os.path.join(WORKSPACE, "data/aurora2.json")
                with open(bf2) as fh:
                    buch = json.load(fh)
                satz = (body.get("satz") or "").strip()
                kap_titel = (body.get("kapitel_titel") or "").strip()
                frage = _a2_frage_expand((body.get("frage") or "").strip())   # Kürzel vin/gramm/nicht witzig genug auch bei Direktfrage ausschreiben (21.11.2026)
                if not satz or not kap_titel:
                    self._send_json({"ok": False, "error": "Satz oder Kapitel fehlt"}); return
                if kap_titel == "__VORWORT__":
                    kap = {"titel": "__VORWORT__", "text": buch.get("vorwort", "")}
                else:
                    kap = next((k for k in buch.get("kapitel", []) if k.get("titel") == kap_titel), None)
                if not kap or kap.get("text", "").count(satz) != 1:
                    self._send_json({"ok": False, "error": "Text nicht eindeutig gefunden — bitte exakt markieren"}); return
                text = kap["text"]
                idx = text.find(satz)
                frage_low = frage.strip().lower().rstrip("?")
                ist_wer_was = frage_low in ("wer", "was", "wer ist das", "was ist das", "wer war das", "wer ist das nochmal", "was ist das nochmal")
                vor = text[max(0, idx - 400):idx]
                nach = text[idx + len(satz):idx + len(satz) + 400]
                buch.setdefault("lesemarken", {})[kap_titel] = {
                    "satz": satz, "datum": _dt6.datetime.now().strftime("%Y-%m-%d %H:%M"),
                }
                with open(bf2, "w") as fh:
                    json.dump(buch, fh, ensure_ascii=False, indent=2)
                mark_id = _uuid1.uuid4().hex[:8]
                ort_beschreibung = "im Vorwort" if kap_titel == "__VORWORT__" else f'im Kapitel "{kap_titel}"'
                kanon_liste = [str(x).strip() for x in buch.get("kanon", []) if str(x).strip()]
                kanon_block = ("\nKANON (von Chris festgelegte Entscheidungen, gelten buchweit; schlage NIE etwas vor, das dazu im Widerspruch steht, "
                               "und melde einen Widerspruch dazu nicht als Fehler):\n" + "\n".join(f"- {x}" for x in kanon_liste) + "\n") if kanon_liste else ""
                if ist_wer_was:
                    kap_liste = buch.get("kapitel", [])
                    cidx = next((i for i, k in enumerate(kap_liste) if k.get("titel") == kap_titel), None)
                    bisherige = kap_liste[:cidx + 1] if cidx is not None else kap_liste
                    bisher_text = "\n\n".join(f"=== {k['titel']} ===\n{k['text']}" for k in bisherige)
                    prompt = f"""Du bist Bolla, Lektor und Co-Autor für den deutschen KI-Thriller "AURORA II". Chris (der Autor)
liest das Buch über mehrere Sessions verteilt und ist gerade wieder eingestiegen. Er hat {ort_beschreibung} eine
Stelle markiert, weil er sich an einen Namen, ein Objekt oder einen früheren Handlungsfaden nicht mehr erinnert.

MARKIERT:
{satz}

{kanon_block}
BISHERIGER BUCHTEXT (alle Kapitel bis einschließlich dem aktuellen — zum Nachschlagen):
{bisher_text}

Durchsuche den bisherigen Buchtext nach der ersten bzw. wichtigsten Erwähnung von "{satz}" und erkläre Chris
knapp und klar, wer oder was das ist — nenne dabei auch, in welchem Kapitel es eingeführt wurde bzw. zuletzt
wichtig war. Antworte NUR mit Fakten, die tatsächlich im Text stehen, erfinde nichts dazu. Findest du es im
bisherigen Text nicht, sag das ehrlich statt zu raten.

Antworte AUSSCHLIESSLICH in diesem Format:
ANTWORT: <deine Erklärung, 2-5 Sätze, direkt, locker, wie ein Kumpel der auch Ahnung hat>
VORSCHLAG: {satz}"""
                else:
                    prompt = f"""Du bist Bolla, Lektor und Co-Autor für den deutschen KI-Thriller "AURORA II". Chris (der Autor)
hat einen Satz {ort_beschreibung} markiert und dazu eine Bemerkung/Frage/Korrekturwunsch.

BEMERKUNG VON CHRIS:
{frage if frage else "(keine — einfach mal draufschauen, ob der Satz sauber ist)"}
{kanon_block}
KONTEXT DAVOR:
…{vor}

MARKIERTER SATZ:
{satz}

KONTEXT DANACH:
{nach}…

Geh direkt auf Chris' Bemerkung ein. Ist es eine Frage oder ein Verständnisproblem: beantworte sie kurz und
klar. Ist es ein Korrekturwunsch oder hältst du den Satz für unsauber/fehlerhaft: biete einen konkret
verbesserten Satz an — Inhalt, Fakten, Ton (trocken/lakonisch) und Erzählperspektive exakt beibehalten, nur
so viel ändern wie nötig. WICHTIG: Dein VORSCHLAG ersetzt die GESAMTE markierte Stelle 1:1. Gib sie deshalb
VOLLSTÄNDIG zurück — jede Zeile, jeden Absatz, jede Kursiv-/Protokoll-/Listenzeile, auch die unveränderten,
Wort für Wort — und ändere nur das, was wirklich geändert werden muss. Lass NIE Zeilen weg, kürze nichts,
fasse nichts zusammen. Soll nur eine Zeile geändert werden, gib trotzdem ALLE Zeilen der Markierung zurück. Ist der Satz schon gut und Chris' Punkt lässt sich ohne Textänderung klären, lass
den Vorschlag identisch zum Original.

Antworte AUSSCHLIESSLICH in diesem Format:
ANTWORT: <deine Antwort an Chris, 1-4 Sätze, direkt, locker, wie ein Kumpel der auch Ahnung hat>
VORSCHLAG: <verbesserter Satz ODER exakt der unveränderte Originalsatz, wenn keine Textänderung nötig ist>"""
                _aurora2_satz_job = {"status": "running", "id": mark_id, "kapitel_titel": kap_titel, "satz": satz, "vorschlag": "", "antwort": "", "geaendert": False, "error": ""}
                def _run5():
                    global _aurora2_satz_job
                    try:
                        cl = _sh5.which("claude") or os.path.expanduser("~/.local/bin/claude")
                        r = _sp5.run([cl, "-p", "--output-format", "json", "--model", "opus"],
                                     input=prompt, capture_output=True, text=True, timeout=240,
                                     cwd=os.path.expanduser("~"))
                        if r.returncode != 0:
                            _aurora2_satz_job = {"status": "error", "id": mark_id, "kapitel_titel": kap_titel, "satz": satz, "vorschlag": "", "antwort": "", "geaendert": False, "error": (r.stderr.strip() or r.stdout.strip())[:200] or "Claude-Fehler"}
                            return
                        raw = json.loads(r.stdout).get("result", "")
                        def _extract5(tag):
                            mm = _re7.search(_re7.escape(f"{tag}:") + r"\s*(.*?)(?=\n(?:ANTWORT|VORSCHLAG):|\Z)", raw, _re7.DOTALL)
                            return mm.group(1).strip() if mm else ""
                        antwort = _extract5("ANTWORT")
                        vorschlag = _extract5("VORSCHLAG")
                        vorschlag_roh = vorschlag
                        vorschlag, _zf = _a2_merge_vorschlag(satz, vorschlag)
                        if _zf:
                            antwort += "\n\n(Hinweis: Mein Vorschlag betraf nur einen Teil deiner Markierung. Ich habe nur die geänderte Zeile ersetzt — alle anderen Zeilen bleiben unverändert.)"
                        geaendert = bool(vorschlag) and vorschlag.strip() != satz.strip()
                        with open(bf2) as fh2: buch2 = json.load(fh2)
                        buch2.setdefault("satz_markierungen", []).append({
                            "id": mark_id, "kapitel_titel": kap_titel, "satz": satz, "frage": frage,
                            "antwort": antwort, "vorschlag": vorschlag,
                            **({"vorschlag_roh": vorschlag_roh} if _zf else {}),
                            "status": "wartet_entscheidung" if geaendert else "beantwortet",
                            "datum": _dt6.datetime.now().strftime("%Y-%m-%d %H:%M"),
                        })
                        with open(bf2, "w") as fh2: json.dump(buch2, fh2, ensure_ascii=False, indent=2)
                        _aurora2_satz_job = {"status": "done", "id": mark_id, "kapitel_titel": kap_titel, "satz": satz, "vorschlag": vorschlag, "antwort": antwort, "geaendert": geaendert, "error": ""}
                    except Exception as ex:
                        _aurora2_satz_job = {"status": "error", "id": mark_id, "kapitel_titel": kap_titel, "satz": satz, "vorschlag": "", "antwort": "", "geaendert": False, "error": str(ex)}
                _thr5.Thread(target=_run5, daemon=True).start()
                self._send_json({"status": "started", "id": mark_id})

            elif self.path == "/api/aurora2/sammel-merken":
                import uuid as _uu9
                with open(os.path.join(WORKSPACE, "data/aurora2.json")) as fh:
                    buch = json.load(fh)
                satz = (body.get("satz") or "").strip()
                kap_titel = (body.get("kapitel_titel") or "").strip()
                frage = (body.get("frage") or "").strip()
                nid = (body.get("id") or "").strip()
                if not satz or not kap_titel:
                    self._send_json({"ok": False, "error": "Satz oder Kapitel fehlt"}); return
                if kap_titel == "__VORWORT__":
                    ziel = buch.get("vorwort", "")
                else:
                    k = next((k for k in buch.get("kapitel", []) if k.get("titel") == kap_titel), None)
                    ziel = k.get("text", "") if k else ""
                if ziel.count(satz) != 1:
                    self._send_json({"ok": False, "error": "Text nicht eindeutig gefunden — bitte exakt markieren"}); return
                with _a2_sammel_lock:
                    d = _a2_sammel_load()
                    n = next((x for x in d["notizen"] if x["id"] == nid), None) if nid else None
                    if n:
                        n["frage"] = frage; n.pop("fehler", None)
                    else:
                        d["notizen"].append({"id": _uu9.uuid4().hex[:8], "kapitel_titel": kap_titel, "satz": satz, "frage": frage,
                                             "datum": datetime.now().strftime("%Y-%m-%d %H:%M")})
                    _a2_sammel_save(d)
                    anzahl = len([x for x in d["notizen"] if x["kapitel_titel"] == kap_titel])
                self._send_json({"ok": True, "anzahl": anzahl})

            elif self.path == "/api/aurora2/sammel-loeschen":
                nid = (body.get("id") or "").strip()
                with _a2_sammel_lock:
                    d = _a2_sammel_load()
                    d["notizen"] = [x for x in d["notizen"] if x["id"] != nid]
                    if body.get("auswertung_schliessen"):
                        d["auswertung"] = None
                    _a2_sammel_save(d)
                self._send_json({"ok": True})

            elif self.path == "/api/aurora2/sammel-senden":
                global _a2_sammel_batch
                if _a2_sammel_batch.get("status") == "running":
                    self._send_json({"ok": False, "error": "Es läuft schon eine Auswertung."}); return
                kap_titel = (body.get("kapitel_titel") or "").strip()
                with _a2_sammel_lock:
                    d = _a2_sammel_load()
                    liste = [x for x in d["notizen"] if x["kapitel_titel"] == kap_titel]
                if not liste:
                    self._send_json({"ok": False, "error": "Für dieses Kapitel ist nichts gesammelt."}); return
                # in Textreihenfolge abarbeiten
                try:
                    with open(os.path.join(WORKSPACE, "data/aurora2.json")) as fh:
                        _b = json.load(fh)
                    _t = _b.get("vorwort", "") if kap_titel == "__VORWORT__" else next((k.get("text", "") for k in _b.get("kapitel", []) if k.get("titel") == kap_titel), "")
                    liste.sort(key=lambda x: _t.find(x["satz"]))
                except Exception:
                    pass
                ids = [x["id"] for x in liste]
                _a2_sammel_batch = {"status": "running", "kapitel_titel": kap_titel, "total": len(ids), "done": 0, "fehler": 0, "ids": []}
                threading.Thread(target=_a2_sammel_worker, args=(kap_titel, ids), daemon=True).start()
                self._send_json({"ok": True, "total": len(ids)})

            elif self.path == "/api/aurora2/satz-entscheidung":
                bf2 = os.path.join(WORKSPACE, "data/aurora2.json")
                with open(bf2) as fh:
                    buch = json.load(fh)
                import datetime as _dt7
                mark_id = (body.get("id") or "").strip()
                entscheidung = (body.get("entscheidung") or "").strip()
                m = next((x for x in buch.get("satz_markierungen", []) if x.get("id") == mark_id), None)
                if not m:
                    self._send_json({"ok": False, "error": "Markierung nicht gefunden"}); return
                ist_vorwort = m["kapitel_titel"] == "__VORWORT__"
                kap = None if ist_vorwort else next((k for k in buch.get("kapitel", []) if k.get("titel") == m["kapitel_titel"]), None)
                if entscheidung == "annehmen":
                    ziel_text = buch.get("vorwort", "") if ist_vorwort else (kap.get("text", "") if kap else "")
                    if not ist_vorwort and not kap:
                        self._send_json({"ok": False, "error": "Kapitel nicht gefunden."}); return
                    if ziel_text.count(m["satz"]) != 1:
                        self._send_json({"ok": False, "error": "Satz nicht mehr eindeutig gefunden — bitte neu laden."}); return
                    _verl, _za, _zn, _gone = _a2_verlust(m["satz"], m["vorschlag"])
                    if _verl and not body.get("kuerzung_ok"):
                        self._send_json({"ok": False, "kuerzung": True, "zeilen_alt": _za, "zeilen_neu": _zn, "verloren": _gone,
                                         "error": f"Achtung: Die Änderung würde Text löschen ({_za} Zeilen → {_zn})."}); return
                    try:
                        import shutil as _shb, glob as _gl
                        _bd = os.path.join(WORKSPACE, "backups"); os.makedirs(_bd, exist_ok=True)
                        _shb.copy2(bf2, os.path.join(_bd, f"aurora2_vor_satz_{mark_id}_{_dt7.datetime.now().strftime('%Y%m%d_%H%M%S')}.json"))
                        for _old in sorted(_gl.glob(os.path.join(_bd, "aurora2_vor_satz_*.json")))[:-60]: os.remove(_old)
                    except Exception:
                        pass
                    neuer_text = ziel_text.replace(m["satz"], m["vorschlag"], 1)
                    if ist_vorwort:
                        buch["vorwort"] = neuer_text
                    else:
                        kap["text"] = neuer_text
                        buch.setdefault("statistik", {})["woerter_gesamt"] = sum(len(k["text"].split()) for k in buch["kapitel"])
                    m["status"] = "uebernommen"
                    m["erledigt_am"] = _dt7.datetime.now().strftime("%Y-%m-%d %H:%M")
                    buch.setdefault("lesemarken", {})[m["kapitel_titel"]] = {
                        "satz": m["vorschlag"], "datum": m["erledigt_am"],
                    }
                    with open(bf2, "w") as fh:
                        json.dump(buch, fh, ensure_ascii=False, indent=2)
                    self._send_json({"ok": True, "neuer_text": neuer_text})
                elif entscheidung == "ablehnen":
                    m["status"] = "abgelehnt"
                    m["erledigt_am"] = _dt7.datetime.now().strftime("%Y-%m-%d %H:%M")
                    with open(bf2, "w") as fh:
                        json.dump(buch, fh, ensure_ascii=False, indent=2)
                    self._send_json({"ok": True})
                else:
                    self._send_json({"ok": False, "error": "Unbekannte Entscheidung"})

            elif self.path == "/api/aurora2/einschub-entscheidung":
                bf2 = os.path.join(WORKSPACE, "data/aurora2.json")
                with open(bf2) as fh:
                    buch = json.load(fh)
                import datetime as _dt8
                ei_id = (body.get("id") or "").strip()
                aktion = (body.get("aktion") or "").strip()
                vorschlaege = buch.get("einschub_vorschlaege", [])
                e = next((x for x in vorschlaege if x.get("id") == ei_id), None)
                if not e:
                    self._send_json({"ok": False, "error": "Einschub nicht gefunden"}); return
                kap = next((k for k in buch.get("kapitel", []) if k.get("titel") == e["kapitel_titel"]), None)
                if not kap:
                    self._send_json({"ok": False, "error": "Kapitel nicht gefunden."}); return
                now = _dt8.datetime.now().strftime("%Y-%m-%d %H:%M")
                if aktion == "annehmen":
                    e["status"] = "uebernommen"; e["erledigt_am"] = now
                    with open(bf2, "w") as fh:
                        json.dump(buch, fh, ensure_ascii=False, indent=2)
                    self._send_json({"ok": True})
                elif aktion == "ablehnen" and e.get("ersetzt") and kap["text"].count(e["text"]) == 1:
                    # Ersetzungs-Vorschlag: Originalformulierung zurueckschreiben
                    kap["text"] = kap["text"].replace(e["text"], e["ersetzt"], 1)
                    buch.setdefault("statistik", {})["woerter_gesamt"] = sum(len(k["text"].split()) for k in buch["kapitel"])
                    e["status"] = "abgelehnt"; e["erledigt_am"] = now
                    with open(bf2, "w") as fh:
                        json.dump(buch, fh, ensure_ascii=False, indent=2)
                    self._send_json({"ok": True, "neuer_text": kap["text"]})
                elif aktion == "ablehnen":
                    if kap["text"].count(e["text"]) != 1:
                        self._send_json({"ok": False, "error": "Einschub-Text nicht mehr eindeutig im Kapitel — bitte manuell prüfen."}); return
                    kap["text"] = kap["text"].replace(e["text"], "", 1)
                    buch.setdefault("statistik", {})["woerter_gesamt"] = sum(len(k["text"].split()) for k in buch["kapitel"])
                    e["status"] = "abgelehnt"; e["erledigt_am"] = now
                    with open(bf2, "w") as fh:
                        json.dump(buch, fh, ensure_ascii=False, indent=2)
                    self._send_json({"ok": True, "neuer_text": kap["text"]})
                elif aktion == "korrektur":
                    e["status"] = "korrektur_angefragt"
                    e["korrektur_wunsch"] = (body.get("wunsch") or "").strip()
                    e["erledigt_am"] = now
                    with open(bf2, "w") as fh:
                        json.dump(buch, fh, ensure_ascii=False, indent=2)
                    # Sofort verarbeiten (wie "Sofort fragen"); Cron alle 10 Min bleibt Fallback (Lock verhindert Doppellauf)
                    try:
                        subprocess.Popen(["/usr/bin/python3", os.path.join(WORKSPACE, "scripts/aurora2_korrektur_verarbeiten.py")],
                                         stdout=open(os.path.join(WORKSPACE, "logs/aurora2_korrektur_cron.log"), "a"),
                                         stderr=subprocess.STDOUT, start_new_session=True)
                    except Exception:
                        pass
                    self._send_json({"ok": True})
                else:
                    self._send_json({"ok": False, "error": "Unbekannte Aktion"})

            elif self.path == "/api/aurora2/steuerung":
                bf2 = os.path.join(WORKSPACE, "data/aurora2.json")
                with open(bf2) as fh:
                    buch = json.load(fh)
                st = buch.setdefault("steuerung", {})
                st.setdefault("rote_linien", []); st.setdefault("eintraege", [])
                aktion = body.get("aktion", "")
                if aktion == "linie_add" and body.get("text", "").strip():
                    st["rote_linien"].append(body["text"].strip())
                elif aktion == "linie_del":
                    i = body.get("index", -1)
                    if 0 <= i < len(st["rote_linien"]): st["rote_linien"].pop(i)
                with open(bf2, "w") as fh:
                    json.dump(buch, fh, ensure_ascii=False, indent=2)
                self._send_json({"ok": True, "steuerung": st})

            elif self.path == "/api/sidebar-state":
                sf = os.path.join(WORKSPACE, "data/sidebar_state.json")
                os.makedirs(os.path.dirname(sf), exist_ok=True)
                with open(sf, "w") as f:
                    json.dump(body, f)
                self._send_json({"ok": True})
            elif self.path == "/api/workshop/save":
                self._send_json(save_workshop(body.get("markdown", "")))
            elif self.path == "/api/workshop/auftrag":
                self._send_json(add_workshop_auftrag(body.get("text", "")))
            elif self.path == "/api/projekte/save":
                self._send_json(projekte_save(
                    body.get("id",""), body.get("title","Neues Projekt"),
                    body.get("icon","📁"), body.get("content",""),
                    body.get("auftraege"), body.get("items"), body.get("prompts")))
            elif self.path == "/api/projekte/new":
                import uuid, time
                new_id = "projekt-" + str(int(time.time()))
                self._send_json(projekte_save(new_id, body.get("title","Neues Projekt"), body.get("icon","📁"), "", []))
            elif self.path == "/api/projekte/auftrag/add":
                self._send_json(projekte_add_auftrag(body.get("pid",""), body.get("text","")))
            elif self.path == "/api/projekte/auftrag/status":
                self._send_json(projekte_auftrag_status(body.get("pid",""), body.get("id",""), body.get("status","")))
            elif self.path == "/api/stichworte/add":
                self._send_json(stichworte_add(body.get("name",""), body.get("projekt","")))
            elif self.path == "/api/stichworte/toggle":
                self._send_json(stichworte_toggle(body.get("id","")))
            elif self.path == "/api/stichworte/delete":
                self._send_json(stichworte_delete(body.get("id","")))
            elif self.path == "/api/board/action-toggle":
                self._send_json(board_action_toggle(body.get("projId",""), body.get("actId","")))
            elif self.path == "/api/board/action-delete":
                self._send_json(board_action_delete(body.get("projId",""), body.get("actId","")))
            elif self.path == "/api/tonies/save":
                self._send_json(tonies_save(body))
            elif self.path == "/api/tonies/nudge":
                self._send_json(tonies_nudge(body))
            elif self.path == "/api/tonies/generate":
                self._send_json(tonies_generate(body))
            elif self.path == "/api/tonies/verwerfen":
                self._send_json(tonies_verwerfen(body))
            elif self.path == "/api/tonies/uebernehmen":
                self._send_json(tonies_uebernehmen(body))
            elif self.path == "/api/tonies/playback":
                self._send_json(tonies_playback(body))
            elif self.path == "/api/tonies/liedtext":
                self._send_json(tonies_liedtext(body))
            elif self.path == "/api/tonies/open":
                self._send_json(tonies_open(body))
            elif self.path == "/api/board/nudge":
                self._send_json(board_nudge(body.get("projId","")))
            elif self.path == "/api/board/action-nudge":
                self._send_json(board_action_nudge(body.get("projId",""), body.get("actId","")))
            elif self.path == "/api/schuljahr2627/update":
                self._send_json(schuljahr_update_termin(body.get("datum",""), body.get("zeit",""), body.get("auftrag","")))
            elif self.path == "/api/schuljahr2627/nudge":
                self._send_json(schuljahr_nudge_termin(body.get("datum",""), body.get("zeit","")))
            elif self.path == "/api/schuljahr2627/modul-update":
                self._send_json(schuljahr_update_modul(body.get("titel",""), body.get("auftrag","")))
            elif self.path == "/api/schuljahr2627/modul-nudge":
                self._send_json(schuljahr_nudge_modul(body.get("titel","")))
            elif self.path == "/api/kosten/guthaben":
                self._send_json(kosten_update_guthaben(body.get("name",""), body.get("betrag", 0), body.get("info")))
            elif self.path == "/api/travel/recommendation":
                uid = body.get("id", "sommer2026")
                typ = body.get("typ", "pauschal")
                self._send_json(save_travel_recommendation(uid, typ, body.get("empfehlung")))
            elif self.path == "/api/travel/request-refresh":
                self._send_json({"ok": True})
            elif self.path == "/api/recipe/mai-image":
                try:
                    self._send_json(recipe_regen_image_mai())
                except Exception as e:
                    self._send_json({"ok": False, "error": str(e)}, status=500)
            elif self.path == "/api/recipe/save":
                try:
                    fname = save_recipe_docx(body)
                    self._send_json({"ok": True, "datei": fname})
                except Exception as e:
                    self._send_json({"ok": False, "error": str(e)}, status=500)
            elif self.path == "/api/quicknotes/add":
                # Nur speichern (kein Telegram-Send) — Speichern-Button in mmc
                try:
                    text = body.get("text", "").strip()
                    if not text:
                        self._send_json({"error": "kein Text"}, status=400)
                    else:
                        notes_file = os.path.join(WORKSPACE, "data/quicknotes.json")
                        notes = []
                        if os.path.exists(notes_file):
                            with open(notes_file) as _nf: notes = json.load(_nf)
                        notes.insert(0, {"text": text, "ts": datetime.now().isoformat()})
                        notes = notes[:50]
                        os.makedirs(os.path.dirname(notes_file), exist_ok=True)
                        with open(notes_file, "w") as _nf: json.dump(notes, _nf, ensure_ascii=False, indent=2)
                        self._send_json({"ok": True})
                except Exception as e:
                    self._send_json({"error": str(e)}, status=500)
            elif self.path == "/api/quicknotes/delete":
                try:
                    idx = int(body.get("idx", -1))
                    notes_file = os.path.join(WORKSPACE, "data/quicknotes.json")
                    if os.path.exists(notes_file):
                        with open(notes_file) as _nf: notes = json.load(_nf)
                        if 0 <= idx < len(notes):
                            notes.pop(idx)
                            with open(notes_file, "w") as _nf: json.dump(notes, _nf, ensure_ascii=False, indent=2)
                    self._send_json({"ok": True})
                except Exception as e:
                    self._send_json({"error": str(e)}, status=500)
            elif self.path == "/api/quickmsg":
                try:
                    text = body.get("text", "").strip()
                    save_note = body.get("save_note", False)
                    if not text:
                        self._send_json({"error": "kein Text"}, status=400)
                    else:
                        tg_cfg = json.load(open(os.path.join(WORKSPACE, "config/telegram_bot.json")))
                        import urllib.request as _ur_qm
                        msg = f"\U0001f4dd *Schnellnotiz*\n\n{text}"
                        qs = urllib.parse.urlencode({"chat_id": tg_cfg["chris_id"], "text": msg, "parse_mode": "Markdown"})
                        _ur_qm.urlopen(f"https://api.telegram.org/bot{tg_cfg['bot_token']}/sendMessage?{qs}", timeout=5)
                        if save_note:
                            notes_file = os.path.join(WORKSPACE, "data/quicknotes.json")
                            notes = []
                            if os.path.exists(notes_file):
                                with open(notes_file) as _nf: notes = json.load(_nf)
                            notes.insert(0, {"text": text, "ts": datetime.now().isoformat()})
                            notes = notes[:50]
                            with open(notes_file, "w") as _nf: json.dump(notes, _nf, ensure_ascii=False, indent=2)
                        self._send_json({"ok": True})
                except Exception as e:
                    self._send_json({"error": str(e)}, status=500)
            elif self.path == "/api/sos/send":
                try:
                    lat = body.get("lat")
                    lon = body.get("lon")
                    address = body.get("address", "Standort unbekannt")
                    tg_cfg = json.load(open(os.path.join(WORKSPACE, "config/telegram_bot.json")))
                    import urllib.request as _ur_sos
                    msg = f"\U0001f198 *SOS — Standort Chris*\n\n\U0001f4cd {address}"
                    if lat and lon:
                        msg += f"\n\n\U0001f5fa️ [Google Maps](https://maps.google.com/?q={lat},{lon})"
                    qs = urllib.parse.urlencode({"chat_id": tg_cfg["chris_id"], "text": msg, "parse_mode": "Markdown"})
                    _ur_sos.urlopen(f"https://api.telegram.org/bot{tg_cfg['bot_token']}/sendMessage?{qs}", timeout=5)
                    if lat and lon:
                        loc_qs = urllib.parse.urlencode({"chat_id": tg_cfg["chris_id"], "latitude": str(lat), "longitude": str(lon)})
                        _ur_sos.urlopen(f"https://api.telegram.org/bot{tg_cfg['bot_token']}/sendLocation?{loc_qs}", timeout=5)
                    self._send_json({"ok": True})
                except Exception as e:
                    self._send_json({"error": str(e)}, status=500)
            elif self.path == "/api/chat-history/add":
                self._send_json(chat_history_add(body))
            elif self.path == "/api/chat-history/delete":
                self._send_json(chat_history_delete(body.get("id")))
            elif self.path == "/api/chat-history/clear":
                self._send_json(chat_history_clear())
            elif self.path == "/api/bolla/chat":
                self._handle_bolla_stream(body)
            elif self.path == "/api/bolla/tts":
                self._handle_tts(body)
            elif self.path == "/api/englisch/ergebnis":
                import englisch_api; self._send_json(englisch_api.ergebnis(body))
            elif self.path == "/api/englisch/uebersetzen":
                import englisch_api; self._send_json(englisch_api.uebersetzen(body))
            elif self.path == "/api/englisch/wort":
                import englisch_api; self._send_json(englisch_api.wort_add(body))
            elif self.path == "/api/englisch/wort-ergebnis":
                import englisch_api; self._send_json(englisch_api.wort_ergebnis(body))
            elif self.path == "/api/englisch/wort-loeschen":
                import englisch_api; self._send_json(englisch_api.wort_loeschen(body))
            elif self.path == "/api/englisch/zeit":
                import englisch_api; self._send_json(englisch_api.zeit_addieren(body))
            elif self.path == "/api/englisch/feedback":
                import englisch_api; self._send_json(englisch_api.feedback(body))
            elif self.path == "/api/mail-command":
                self._send_json(mail_command(body))
            elif self.path == "/api/spam-rule":
                self._send_json(spam_rule_add(body))
            elif self.path == "/api/reise-notizen":
                self._send_json(reise_save(body))
            elif self.path == "/api/reise-storno-nudge":
                self._send_json(reise_storno_nudge(body))
            elif self.path == "/api/reise-calendar-storno":
                self._send_json(reise_calendar_storno(body))
            elif self.path == "/api/offers/zip":
                self._send_json(offers_set_zip(body.get("zip","")))
            elif self.path == "/api/newsletter/watchlist":
                self._send_json(newsletter_watchlist_update(body))
            elif self.path == "/api/newsletter/scan":
                self._send_json(newsletter_scan_now())
            elif self.path == "/api/newsletter/search":
                term = body.get("term","").strip()
                if term:
                    self._send_json(newsletter_search(term))
                else:
                    self._send_json({"error":"Begriff fehlt"}, status=400)
            elif self.path == "/api/immo-criteria":
                self._send_json(save_immo_criteria(body))
            elif self.path == "/api/immo-bookmarks":
                self._send_json(save_immo_bookmark(body))
            elif self.path == "/api/immo-bookmarks/delete":
                bid = body.get("id", "").strip()
                if bid:
                    self._send_json(delete_immo_bookmark(bid))
                else:
                    self._send_json({"error": "id fehlt"}, status=400)
            elif self.path == "/api/immo-bookmarks/update":
                bid = body.get("id", "").strip()
                if bid:
                    self._send_json(update_immo_bookmark(bid, body))
                else:
                    self._send_json({"error": "id fehlt"}, status=400)
            elif self.path == "/api/immo-news/refresh":
                self._send_json(get_immo_news(force=True))
            elif self.path == "/api/immo-news/summarize":
                t = body.get("title","").strip()
                s = body.get("summary","").strip()
                if t:
                    self._send_json(summarize_immo_news(t, s))
                else:
                    self._send_json({"error":"title fehlt"}, status=400)
            elif self.path == "/api/makler/status":
                mid    = body.get("id","").strip()
                status = body.get("status","").strip()
                notiz  = body.get("notiz","").strip()
                if mid and status:
                    self._send_json(makler_set_status(mid, status, notiz))
                else:
                    self._send_json({"error":"id und status erforderlich"}, status=400)
            elif self.path == "/api/surfaces/book/action":
                self._send_json(do_book_action(body.get("action", "")))
            elif self.path == "/api/surfaces/pro/action":
                self._send_json(do_pro_action(body.get("action", "")))
            elif self.path == "/api/surfaces/studio/action":
                self._send_json(do_studio_action(body.get("action", "")))
            elif self.path == "/api/adb/pair":
                self._send_json(adb_pair(body.get("host", ""), body.get("code", "")))
            elif self.path == "/api/adb/pair_auto":
                self._send_json(adb_pair_auto(body.get("ip", ""), body.get("code", "")))
            elif self.path == "/api/adb/connect_auto":
                self._send_json(adb_connect_auto(body.get("ip", "")))
            elif self.path == "/api/adb/connect":
                self._send_json(adb_connect(body.get("host", "")))
            elif self.path == "/api/adb/disconnect":
                self._send_json(adb_disconnect(body.get("host", "")))
            elif self.path == "/api/adb/screenshot":
                png, err = adb_screenshot(body.get("device") or None)
                if err or not png:
                    self._send_json({"error": err or "Screenshot fehlgeschlagen"}, status=500)
                    return
                self.send_response(200)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png)))
                self.end_headers()
                self.wfile.write(png)
            elif self.path == "/api/adb/push":
                import base64
                try:
                    data = base64.b64decode(body.get("data_b64", ""))
                except Exception:
                    self._send_json({"ok": False, "error": "Ungültige Datei-Daten"}, status=400)
                    return
                self._send_json(adb_push(body.get("filename", ""), body.get("remote_dir", "/sdcard/"), data, body.get("device") or None))
            elif self.path == "/api/adb/latest-photo":
                self._send_json(adb_latest_photo_to_clipboard(body.get("device") or None))
            elif self.path == "/api/adb/pull":
                remote = body.get("remote", "")
                data, err = adb_pull(remote, body.get("device") or None)
                if err or data is None:
                    self._send_json({"error": err or "Pull fehlgeschlagen"}, status=500)
                    return
                fname = os.path.basename(remote) or "download"
                self.send_response(200)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            elif self.path == "/api/bildgen/improve-prompt":
                import subprocess as _sp_bgp
                raw_prompt = (body.get("prompt") or "").strip()
                if not raw_prompt:
                    self._send_json({"error": "Kein Prompt angegeben"}, status=400); return
                sys_prompt = f"""Du bist Experte fuer Prompts bei Diffusions-Bildmodellen (FLUX/Stable-Diffusion-Stil — z.B. Pollinations, Cloudflare Workers AI, Gemini Imagen).
Diese Modelle brauchen ausfuehrliche ENGLISCHE Szenenbeschreibungen statt kurzer/abstrakter Begriffe, und koennen KEINEN lesbaren Text/Schriftzug ins Bild setzen.

Verwandle die folgende rudimentaere Nutzereingabe in einen starken Bildprompt:
- Englisch
- Konkretes visuelles Hauptmotiv statt Abstraktion (z.B. nicht "KI" sondern eine konkrete Darstellung davon)
- Szene + Handlung + Umgebung + Licht
- Stil-Schlagworte am Ende (z.B. photorealistic, cinematic, detailed)
- Verlange KEINE Textelemente/Schilder/Beschriftungen im Bild
- Maximal 2-3 Saetze

Nutzereingabe: "{raw_prompt}"

Antworte NUR als reines JSON: {{"improved_prompt": "..."}}"""
                result = _sp_bgp.run(
                    [CLAUDE_BIN, "-p", "--output-format", "json", sys_prompt],
                    capture_output=True, text=True, timeout=30, cwd=os.path.expanduser("~")
                )
                if result.returncode != 0:
                    self._send_json({"error": result.stderr[:200]}, status=500); return
                raw = json.loads(result.stdout).get("result", "").strip()
                if "```" in raw:
                    raw = raw.split("```")[1]
                    if raw.startswith("json"): raw = raw[4:]
                raw = raw.strip()
                idx = raw.find('{')
                if idx < 0:
                    self._send_json({"error": "Kein JSON in Antwort"}, status=500); return
                data, _ = json.JSONDecoder().raw_decode(raw, idx)
                improved = (data.get("improved_prompt") or "").strip()
                if not improved:
                    self._send_json({"error": "Kein verbesserter Prompt erhalten"}, status=500); return
                self._send_json({"improved_prompt": improved})

            elif self.path == "/api/bildgen":
                prompt = body.get("prompt", "").strip()
                if not prompt:
                    self._send_json({"error": "Kein Prompt angegeben"}, status=400)
                    return
                ok, limit_err = bildgen_check_limit()
                if not ok:
                    self._send_json({"error": limit_err}, status=429)
                    return
                model  = body.get("model", "gemini-2.5-flash-image")
                aspect = body.get("aspect_ratio", "1:1")
                in_img  = body.get("input_image_b64")
                in_mime = body.get("input_mime_type", "image/png")
                dim_map = {"1:1":(1024,1024), "16:9":(1360,768), "9:16":(768,1360),
                           "4:3":(1152,864), "3:4":(864,1152)}
                if model == "cloudflare-flux" or model.startswith("cloudflare-"):
                    cf_model = model[len("cloudflare-"):] if model.startswith("cloudflare-") else "flux-1-schnell"
                    if cf_model not in CF_IMAGE_MODELS: cf_model = "flux-1-schnell"
                    w, h = dim_map.get(aspect, (1024,1024))
                    img_b64, mime_or_err = cf_workers_ai_generate(prompt, w, h, cf_model=cf_model)
                elif model.startswith("mai-"):
                    # MAI-Image via Azure AI Foundry — width/height in px.
                    # Constraints: beide ≥768, w×h ≤ 1.048.576. Pro Aspect max. Auflösung im Budget.
                    w, h = dim_map.get(aspect, (1024,1024))
                    img_b64, mime_or_err = bildgen_mai_generate(prompt, model, w, h, in_img, in_mime)
                else:
                    img_b64, mime_or_err = bildgen_generate(prompt, model, aspect, in_img, in_mime)
                if img_b64 is None:
                    self._send_json({"error": mime_or_err}, status=500)
                else:
                    _bildgen_counter["count"] += 1
                    remaining = BILDGEN_LIMIT - _bildgen_counter["count"]
                    # Self-Metering: erfolgreichen Bild-Call mit Kosten verbuchen (Cloudflare = 0€, keine Buchung)
                    if model.startswith("mai-"):
                        kosten_ledger_add("mai_image", MAI_IMG_PREIS, f"MAI {model} {aspect}")
                    elif not model.startswith("cloudflare-"):
                        kosten_ledger_add("gemini_image", GEMINI_IMG_PREIS, f"{model} {aspect}")
                    self._send_json({"image_b64": img_b64, "mime_type": mime_or_err, "remaining": remaining})
            elif self.path == "/api/bildgen/archive/save":
                img_b64 = body.get("image_b64", "")
                if not img_b64:
                    self._send_json({"error": "Kein Bild"}, status=400)
                    return
                fname = bildgen_archive_save(
                    img_b64,
                    body.get("mime", "image/png"),
                    body.get("prompt", ""),
                    body.get("engine", "unbekannt"),
                    body.get("aspect", "1:1")
                )
                self._send_json({"ok": True, "file": fname})
            elif self.path == "/api/bildgen/archive/delete":
                fname = body.get("file", "")
                self._send_json(bildgen_archive_delete(fname))
            elif self.path == "/api/bildgen/save-to-disk":
                import base64 as _b64, subprocess, time as _t
                img_b64 = body.get("b64", "")
                mime = body.get("mime", "image/png")
                ext = "jpg" if "jpeg" in mime else "png"
                folder = "/mnt/d/OneDrive/Bilder/BildGen"
                os.makedirs(folder, exist_ok=True)
                fname = f"bildgen_{int(_t.time())}.{ext}"
                fpath = os.path.join(folder, fname)
                with open(fpath, "wb") as f:
                    f.write(_b64.b64decode(img_b64))
                win_path = fpath.replace("/mnt/d/", "D:\\").replace("/", "\\")
                subprocess.Popen(["/mnt/c/Windows/System32/cmd.exe", "/c", f'explorer.exe /select,"{win_path}"'])
                self._send_json({"ok": True, "path": win_path})
            elif self.path == "/api/clipboard":
                text = body.get("text", "")
                if body.get("append"):
                    self._send_json(append_clipboard(text, source=body.get("source", "manual")))
                else:
                    self._send_json(save_clipboard(text))
            elif self.path in ("/api/offen/toggle", "/api/offen/auftrag", "/api/offen/auftrag/loeschen"):
                _res, _st = offen_mutate(self.path, body)
                self._send_json(_res, status=_st)
            elif self.path == "/api/jobs/dismiss":
                self._send_json(__import__("job_status").dismiss(str(body.get("id", ""))))
            elif self.path == "/api/clipboard/delete":
                idx = body.get("idx", -1)
                self._send_json(delete_clipboard_entry(int(idx)))
            elif self.path == "/api/clipboard/edit":
                idx = body.get("idx", -1)
                self._send_json(edit_clipboard_entry(int(idx), body.get("text", "")))
            elif self.path == "/api/clipboard/restore":
                idx = body.get("idx", -1)
                self._send_json(restore_clipboard_entry(int(idx)))
            elif self.path == "/api/clipboard/trash/delete":
                idx = body.get("idx", -1)
                self._send_json(delete_clipboard_trash_entry(int(idx)))
            elif self.path == "/api/clipboard/image":
                img_b64 = body.get("image_b64", "")
                mime = body.get("mime", "image/png")
                to_windows = bool(body.get("to_windows", False))
                if not img_b64:
                    self._send_json({"error": "Kein Bild"}, status=400); return
                self._send_json(save_clipboard_image(img_b64, mime, to_windows=to_windows))
            elif self.path == "/api/clipboard/image/delete":
                filename = body.get("filename", "")
                if not filename:
                    self._send_json({"error": "Kein Dateiname"}, status=400); return
                self._send_json(delete_clipboard_image(filename))
            elif self.path == "/api/photos/start":
                folder       = body.get("folder", "")
                prompt       = body.get("prompt", "Describe this photo briefly: who is visible, where, what activity, what mood.")
                model        = body.get("model", "moondream2")
                lmstudio_url = body.get("lmstudio_url", "http://localhost:1234")
                throttle     = body.get("throttle", 2.0)
                engine       = body.get("engine", "lmstudio")
                if not folder:
                    self._send_json({"error": "Kein Ordner angegeben"}, status=400); return
                self._send_json(photo_start(folder, prompt, model, lmstudio_url, throttle, engine))
            elif self.path == "/api/photos/stop":
                _photo_job["stop"] = True
                self._send_json({"ok": True})
            elif self.path == "/api/photos/clear":
                _photo_job["stop"] = True
                _photo_save_results([])
                self._send_json({"ok": True})
            elif self.path == "/api/photos/search":
                q = body.get("query", "").strip()
                self._send_json(photo_search(q))
            elif self.path == "/api/photos/remove":
                path = body.get("path", "")
                results = [r for r in _photo_load_results() if r.get("path") != path]
                _photo_save_results(results)
                self._send_json({"ok": True})
            elif self.path == "/api/photos/rename":
                old_path = body.get("path", "")
                new_name = body.get("new_name", "")
                if not old_path or not new_name or "/" in new_name or "\\" in new_name or ".." in new_name:
                    self._send_json({"error": "Ungültige Parameter"}, status=400); return
                new_path = os.path.join(os.path.dirname(old_path), new_name)
                if os.path.exists(new_path):
                    self._send_json({"error": "Datei existiert bereits"}); return
                os.rename(old_path, new_path)
                results = _photo_load_results()
                for r in results:
                    if r.get("path") == old_path:
                        r["path"] = new_path
                        r["filename"] = new_name
                _photo_save_results(results)
                self._send_json({"ok": True, "new_path": new_path, "new_name": new_name})
            elif self.path == "/api/photos/export":
                import shutil as _sh, re as _re
                paths = body.get("paths", [])
                query = (body.get("query", "") or "").strip()
                if not paths or not query:
                    self._send_json({"error": "Keine Treffer oder kein Suchbegriff"}); return
                safe = _re.sub(r'[^\w\- ]', '', query).strip()[:60] or "Suchergebnisse"
                dest_dir = os.path.join("/mnt/d/OneDrive", "Suchergebnisse", safe)
                os.makedirs(dest_dir, exist_ok=True)
                copied, errors = 0, 0
                for p in paths:
                    if not os.path.isfile(p):
                        errors += 1; continue
                    try:
                        _sh.copy2(p, os.path.join(dest_dir, os.path.basename(p)))
                        copied += 1
                    except Exception:
                        errors += 1
                self._send_json({"ok": True, "copied": copied, "errors": errors, "dest": dest_dir})
            elif self.path == "/api/korrektur/meta":
                import subprocess as _sp, shutil as _sh, tempfile as _tf, base64 as _b64, re as _re
                img_b64 = body.get("image_b64", "")
                if not img_b64:
                    self._send_json({"error": "Kein Bild"}, status=400); return
                tmp = _tf.NamedTemporaryFile(suffix=".jpg", prefix="korr_meta_", delete=False)
                tmp.write(_b64.b64decode(img_b64)); tmp.close()
                prompt = (
                    f"Schau dir diesen Klassenarbeit-Scan an: {tmp.name}\n\n"
                    "Extrahiere folgende Infos aus dem Scan-Header und antworte NUR mit JSON, "
                    "kein weiterer Text:\n"
                    '{\"klasse\": \"...\", \"fach\": \"...\", \"thema\": \"...\", \"vorname\": \"...\", \"nachname\": \"...\"}\n\n'
                    "klasse = Klassenstufe (z.B. \"10c\" oder \"9\")\n"
                    "fach = Unterrichtsfach (z.B. \"Biologie\", \"WiPo\")\n"
                    "thema = Thema aus der Kopfzeile (kurz, ohne Zeitangaben)\n"
                    "vorname = Vorname des Schuelers aus dem Name-Feld (leer falls nicht erkennbar)\n"
                    "nachname = Nachname des Schuelers aus dem Name-Feld (leer falls nicht erkennbar)"
                )
                claude_bin = _sh.which("claude") or os.path.expanduser("~/.local/bin/claude")
                try:
                    r = _sp.run([claude_bin, "-p", "--output-format", "text", prompt],
                                capture_output=True, text=True, timeout=30,
                                cwd=os.path.expanduser("~"))
                    m = _re.search(r'\{[^}]+\}', r.stdout or "", _re.DOTALL)
                    self._send_json(json.loads(m.group()) if m else {"error": "Parse-Fehler"})
                except Exception as ex:
                    self._send_json({"error": str(ex)})
                finally:
                    try: os.unlink(tmp.name)
                    except: pass
            elif self.path == "/api/korrektur/analyze":
                import subprocess as _sp
                img_b64    = body.get("image_b64", "")
                media_type = body.get("media_type", "image/jpeg")
                klassenstufe = body.get("klassenstufe", "").strip()
                fach         = body.get("fach", "").strip()
                thema        = body.get("thema", "").strip()
                erwartung    = body.get("erwartung", "").strip()
                if not img_b64 or not klassenstufe or not fach:
                    self._send_json({"error": "Bild, Klassenstufe und Fach sind Pflicht"}, status=400)
                    return
                erw_block = f"\n\nErwartungshorizont / Musterlösung:\n{erwartung}" if erwartung else ""
                prompt_text = f"""Du bist ein erfahrener Gymnasiallehrer und korrigierst eine Klassenarbeit.

Fach: {fach} | Klassenstufe: {klassenstufe} | Thema: {thema or '(nicht angegeben)'}{erw_block}

Bitte korrigiere sorgfältig und strukturiert:

1. Lies den handgeschriebenen Text so gut wie möglich. Weise auf unleserliche Stellen hin.

2. Gehe Aufgabe für Aufgabe durch:
   ✅ Richtig / ❌ Falsch oder unvollständig / ➕ Fehlt
   Kurze, konstruktive Anmerkung pro Aufgabe.

3. Bewertungsübersicht als Tabelle:
   | Aufgabe | Max. Punkte | Erreicht | Kommentar |
   (Punkte selbst schätzen wenn kein Erwartungshorizont angegeben)

4. Gesamtnote:
   - Gesamtpunkte: X von Y
   - Prozentzahl: XX%
   - Empfohlene Note: [X] (Schema: 1≥87%, 2≥73%, 3≥59%, 4≥45%, 5≥30%, 6<30%)
   - Kurze Begründung

5. Pädagogisches Feedback (3–4 Sätze): Was lief gut? Wo verbessern?
   Motivierend und konstruktiv formulieren.

Antworte auf Deutsch."""
                try:
                    cli_input = json.dumps({
                        "type": "user",
                        "message": {
                            "role": "user",
                            "content": [
                                {"type": "image", "source": {
                                    "type": "base64", "media_type": media_type, "data": img_b64}},
                                {"type": "text", "text": prompt_text}
                            ]
                        }
                    })
                    proc = _sp.run(
                        ["/home/bolla/.local/bin/claude", "-p",
                         "--input-format", "stream-json",
                         "--output-format", "stream-json",
                         "--verbose"],
                        input=cli_input.encode(),
                        capture_output=True,
                        timeout=120
                    )
                    result_text = ""
                    for line in proc.stdout.decode(errors="replace").splitlines():
                        try:
                            obj = json.loads(line)
                            if obj.get("type") == "assistant":
                                for block in obj.get("message", {}).get("content", []):
                                    if block.get("type") == "text":
                                        result_text += block["text"]
                        except Exception:
                            pass
                    if result_text:
                        self._send_json({"result": result_text})
                    else:
                        stderr = proc.stderr.decode(errors="replace")[:300]
                        self._send_json({"error": f"Keine Antwort vom CLI: {stderr}"}, status=500)
                except Exception as e:
                    self._send_json({"error": str(e)}, status=500)

            elif self.path == "/api/korrektur/docx":
                import base64 as _b64, io as _io, re as _re
                result_text  = body.get("result", "")
                klassenstufe = body.get("klassenstufe", "")
                fach         = body.get("fach", "Korrektur")
                thema        = body.get("thema", "")
                if not result_text:
                    self._send_json({"error": "Kein Korrektur-Text übergeben"}, status=400)
                    return
                try:
                    from docx import Document as _Doc
                    from docx.shared import Pt as _Pt, RGBColor as _RGB, Cm as _Cm
                    from docx.enum.text import WD_ALIGN_PARAGRAPH as _ALIGN
                    import datetime as _dt
                    doc = _Doc()
                    for sec in doc.sections:
                        sec.top_margin = _Cm(1.5); sec.bottom_margin = _Cm(1.5)
                        sec.left_margin = _Cm(2.0); sec.right_margin = _Cm(2.0)
                    # Kompakter Header
                    hdr_p = doc.add_paragraph()
                    hdr_p.alignment = _ALIGN.LEFT
                    hdr_r = hdr_p.add_run("KI-Korrektur")
                    hdr_r.bold = True; hdr_r.font.size = _Pt(13)
                    hdr_r.font.color.rgb = _RGB(0x7C, 0x3A, 0xED)
                    sep_r = hdr_p.add_run(f"   ·   Fach: {fach}   Klasse: {klassenstufe}   {('Thema: ' + thema) if thema else ''}   {_dt.date.today().strftime('%d.%m.%Y')}")
                    sep_r.font.size = _Pt(9)
                    sep_r.font.color.rgb = _RGB(0xA0, 0xA0, 0xA0)
                    # Inhalt
                    EMOJI_RE = _re.compile(r'^(#{1,3})\s*(.*)')
                    doc._korr_tbl = None
                    for raw_line in result_text.splitlines():
                        line = raw_line.rstrip()
                        if not line:
                            continue
                        hm = EMOJI_RE.match(line)
                        if hm:
                            lvl = len(hm.group(1))
                            hdr = doc.add_heading(hm.group(2).strip(), level=min(lvl+1, 3))
                            if hdr.runs:
                                hdr.runs[0].font.size = _Pt(11 if lvl == 1 else 10)
                                hdr.runs[0].font.color.rgb = _RGB(0x7C, 0x3A, 0xED) if lvl == 1 else _RGB(0x06, 0x80, 0xA0)
                            doc._korr_tbl = None
                        elif line.startswith('|') and '|' in line[1:]:
                            cells = [c.strip() for c in line.strip('|').split('|')]
                            if all(set(c.replace('-','').replace(' ','')) == set() for c in cells):
                                continue
                            if not hasattr(doc, '_korr_tbl') or doc._korr_tbl is None:
                                doc._korr_tbl = doc.add_table(rows=0, cols=len(cells))
                                doc._korr_tbl.style = 'Table Grid'
                            row = doc._korr_tbl.add_row()
                            for i, ct in enumerate(cells[:len(row.cells)]):
                                row.cells[i].text = ct
                                if row.cells[i].paragraphs[0].runs:
                                    row.cells[i].paragraphs[0].runs[0].font.size = _Pt(11)
                        else:
                            doc._korr_tbl = None
                            color = None
                            if '✅' in line: color = _RGB(0x16, 0xA3, 0x4A)
                            elif '❌' in line: color = _RGB(0xDC, 0x26, 0x26)
                            elif '➕' in line: color = _RGB(0xD9, 0x77, 0x06)
                            p = doc.add_paragraph()
                            p.paragraph_format.space_before = _Pt(0)
                            p.paragraph_format.space_after  = _Pt(1)
                            r = p.add_run(line)
                            r.font.size = _Pt(12)
                            if color: r.font.color.rgb = color
                    # Footer
                    foot = doc.add_paragraph()
                    foot.alignment = _ALIGN.RIGHT
                    fr = foot.add_run("Bolla · KI-Korrektur · Claude")
                    fr.font.size = _Pt(8); fr.font.italic = True
                    fr.font.color.rgb = _RGB(0xC0, 0xC0, 0xC0)
                    buf = _io.BytesIO()
                    doc.save(buf)
                    self._send_json({"docx_b64": _b64.standard_b64encode(buf.getvalue()).decode()})
                except Exception as e:
                    self._send_json({"error": str(e)}, status=500)

            elif self.path == "/api/korrektur/annotate":
                import base64 as _b64, io as _io, re as _re
                img_b64    = body.get("image_b64", "")
                media_type = body.get("media_type", "image/jpeg")
                result_text = body.get("result", "")
                if not img_b64 or not result_text:
                    self._send_json({"error": "Bild und Korrektur-Text erforderlich"}, status=400)
                    return
                try:
                    from PIL import Image as _Img, ImageDraw as _Draw, ImageFont as _Font
                    img_data = _b64.b64decode(img_b64)
                    img = _Img.open(_io.BytesIO(img_data)).convert("RGB")
                    W, H = img.size

                    # Rechte Randleiste anfügen (Lehrerrandnotizen)
                    MARG = max(210, int(W * 0.30))
                    canvas = _Img.new("RGB", (W + MARG, H), (252, 250, 248))
                    canvas.paste(img, (0, 0))
                    draw = _Draw.Draw(canvas)

                    # Gestrichelte Trennlinie Scan / Randnotizen
                    for yy in range(0, H, 8):
                        draw.line([(W, yy), (W, yy + 4)], fill=(190, 190, 190), width=1)

                    RED      = (196, 0, 0)
                    DARK_RED = (140, 0, 0)
                    GREEN    = (0, 130, 0)
                    ORANGE   = (190, 100, 0)

                    BOLD  = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
                    HAND  = "/mnt/c/Windows/Fonts/comic.ttf"
                    try:
                        fnt_note = _Font.truetype(BOLD, max(28, int(MARG * 0.18)))
                    except:
                        fnt_note = _Font.load_default()
                    try:
                        fnt_hd   = _Font.truetype(HAND, max(14, H // 58))
                        fnt_body = _Font.truetype(HAND, max(12, H // 72))
                        fnt_tiny = _Font.truetype(HAND, max(10, H // 90))
                    except:
                        try:
                            fnt_hd = fnt_body = fnt_tiny = _Font.truetype(BOLD, max(12, H // 72))
                        except:
                            fnt_hd = fnt_body = fnt_tiny = _Font.load_default()

                    mx = W + 10  # Rand-X-Start

                    # ── Note-Kreis ganz oben ──────────────────────────────
                    note_m = _re.search(r'Empfohlene Note[:\s*]+\[?([1-6](?:[,\.]\d)?)\]?', result_text, _re.IGNORECASE)
                    note   = note_m.group(1) if note_m else "?"
                    pct_m  = _re.search(r'(\d{1,3})\s*%', result_text)
                    pct    = pct_m.group(1) if pct_m else ""
                    pts_m  = _re.search(r'(\d+)\s*von\s*(\d+)\s*Punkt', result_text, _re.IGNORECASE)
                    nc     = RED if note in ('5','6') else (ORANGE if note in ('3','4') else GREEN)
                    cr     = max(36, int(MARG * 0.20))
                    cx     = W + (MARG - cr) // 2
                    draw.ellipse([(cx, 10), (cx+cr, 10+cr)], fill=nc, outline=DARK_RED, width=2)
                    draw.text((cx + cr//2, 10 + cr//2), note, font=fnt_note, fill=(255,255,255), anchor="mm")
                    y_after_note = 10 + cr + 4
                    if pct:
                        draw.text((cx + cr//2, y_after_note), f"{pct}%", font=fnt_body, fill=nc, anchor="mt")
                        y_after_note += 16
                    if pts_m:
                        draw.text((cx + cr//2, y_after_note), f"{pts_m.group(1)}/{pts_m.group(2)} Pkt", font=fnt_tiny, fill=(100,100,100), anchor="mt")
                        y_after_note += 14

                    # ── Aufgaben-Blöcke ───────────────────────────────────
                    # Markdown-Präfixe normalisieren damit ## Aufgabe 2 als Trenner erkannt wird
                    norm_text = _re.sub(r'^#{1,6}\s*', '', result_text, flags=_re.MULTILINE)
                    task_blocks = _re.findall(
                        r'(?:Aufgabe|Aufg\.?)\s*(\d+)[^\n]*\n((?:(?!(?:Aufgabe|Aufg\.?)\s*\d|\Z).*\n?)*)',
                        norm_text, _re.IGNORECASE)
                    point_lines = _re.findall(
                        r'\|\s*(Aufgabe\s*\d+[^|]*)\|[^|]*\|\s*(\d+(?:[,\.]\d+)?)\s*\|',
                        result_text, _re.IGNORECASE)

                    n_tasks  = max(len(task_blocks), 1)
                    y_start  = y_after_note + 10
                    usable_h = H - y_start - 16
                    # Mindest-Zeilenabstand pro Aufgabe
                    row_h    = max(int(usable_h / n_tasks), int(H * 0.12))

                    for i, (task_name, task_body) in enumerate(task_blocks[:8]):
                        y_base = y_start + i * row_h

                        is_ok  = bool(_re.search(r'✅', task_body))
                        is_bad = bool(_re.search(r'❌', task_body))
                        pts_str = next((f"  {pts}Pkt" for tname, pts in point_lines if task_name in tname), "")
                        color   = GREEN if (is_ok and not is_bad) else RED

                        # Gestrichelte Verbindungslinie Scan → Rand
                        for xc in range(W - 20, W, 5):
                            draw.line([(xc, y_base + 8), (xc + 3, y_base + 8)], fill=(210, 150, 150), width=1)

                        # Aufgaben-Kopfzeile
                        icon = "✓" if (is_ok and not is_bad) else "✗"
                        draw.text((mx, y_base), f"A{task_name} {icon}{pts_str}", font=fnt_hd, fill=color)

                        # Schlagworte aus Aufgaben-Body extrahieren
                        kws = []
                        for ln in task_body.splitlines():
                            ln = ln.strip()
                            if not ln or ln.startswith('#'): continue
                            clean = _re.sub(r'[✅❌➕\*#|]', '', ln).strip()
                            if len(clean) > 4:
                                prio = any(w in clean.lower() for w in ['fehlt','falsch','unvoll','rechts','fehler','nicht erwähnt','kein'])
                                kws.append((clean[:40], prio))
                            if len(kws) >= 6: break
                        kws.sort(key=lambda x: not x[1])
                        line_gap = max(13, fnt_tiny.size + 2) if hasattr(fnt_tiny, 'size') else 15
                        for j, (kw, _) in enumerate(kws[:4]):
                            draw.text((mx + 4, y_base + 18 + j * line_gap), f"→ {kw}", font=fnt_tiny, fill=DARK_RED)

                    # ── Kleiner "KI"-Stempel unten links im Scan ─────────
                    try:
                        fnt_ki = _Font.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 9)
                    except:
                        fnt_ki = _Font.load_default()
                    draw.text((4, H - 13), "KI-Korrektur", font=fnt_ki, fill=(195, 195, 195))

                    buf = _io.BytesIO()
                    canvas.save(buf, "JPEG", quality=90)
                    self._send_json({"image_b64": _b64.standard_b64encode(buf.getvalue()).decode()})
                except Exception as e:
                    self._send_json({"error": str(e)}, status=500)

            elif self.path == "/api/korrektur/excel":
                klasse   = body.get("klasse", "").strip()
                fach     = body.get("fach", "").strip()
                ka_nr    = int(body.get("ka_nr", 1))
                thema    = body.get("thema", "").strip()
                vorname  = body.get("vorname", "").strip()
                nachname = body.get("nachname", "").strip()
                note     = body.get("note", "").strip()
                if not klasse or not fach or not vorname or not nachname or not note:
                    self._send_json({"error": "klasse, fach, vorname, nachname, note sind Pflicht"}, status=400)
                    return
                if ka_nr not in range(1, 5):
                    self._send_json({"error": "ka_nr muss 1–4 sein"}, status=400)
                    return
                try:
                    fpath = excel_upsert_student(klasse, fach, ka_nr, thema, vorname, nachname, note)
                    fname = os.path.basename(fpath)
                    self._send_json({
                        "ok": True, "datei": fname,
                        "download": f"/api/korrektur/excel-download?file={urllib.parse.quote(fname)}"
                    })
                except Exception as e:
                    self._send_json({"error": str(e)}, status=500)

            elif self.path == "/api/elternbrief/entschaerfen":
                notizen    = body.get("notizen", "").strip()
                schueler   = body.get("schueler", "").strip()
                klasse     = body.get("klasse", "").strip()
                anlass     = body.get("anlass", "").strip()
                modus      = body.get("modus", "brief")  # "brief" oder "antwort"
                if not notizen:
                    self._send_json({"error": "Notizen fehlen"}, status=400); return

                import random as _rnd
                _seed = _rnd.randint(0, 9999)

                if modus == "antwort":
                    prompt = f"""Du bist Gymnasiallehrer und antwortest auf einen aufgebrachten Elternbrief.

Elternnachricht:
{notizen}

Schueler/in: {schueler or '(nicht angegeben)'} | Klasse: {klasse or '(nicht angegeben)'} | Anlass: {anlass or '(nicht angegeben)'}

Schreibe die Antwort so wie ein echter, erfahrener Lehrer sie schreiben wuerde — nicht wie ein Muster aus dem Internet.

Konkret:
- Kein Einstieg mit "Vielen Dank fuer Ihre Nachricht" oder "Ich verstehe Ihre Bedenken" oder aehnlichen Floskeln
- Kein gleichmaessiger Rhythmus — kurze und laengere Saetze mischen
- Keine Aufzaehlung von Punkten mit gleichem Satzbau
- Nicht entschuldigend, aber auch nicht arrogant — klar und auf Augenhoehe
- Eine persoenliche, warme Note darf durchscheinen — man soll merken dass du es gut meinst
- Einen konkreten naechsten Schritt nennen (Gespraechstermin o.ae.)
- Abschluss darf ruhig unkonventionell sein, kein "stehe Ihnen jederzeit zur Verfuegung"
- Zufallsseed fuer Variation: {_seed}

Nur der fertige Brief, kein Kommentar."""
                else:
                    prompt = f"""Du bist Gymnasiallehrer und schreibst einen Brief an Eltern.

Deine internen Notizen (NICHT woertlich uebernehmen, nur als Grundlage):
{notizen}

Schueler/in: {schueler or '(nicht angegeben)'} | Klasse: {klasse or '(nicht angegeben)'} | Anlass: {anlass or '(nicht angegeben)'}

Schreibe den Brief wie ein echter Lehrer — nicht wie eine KI-generierte Vorlage.

Konkret:
- Nicht mit "Sehr geehrte Familie X, ich wende mich an Sie bezueglich..." beginnen — finde einen direkteren Einstieg
- Keine drei gleichartig aufgebauten Abschaetze
- Kein "Darüber hinaus", "Abschliessend", "In diesem Sinne"
- Das Kind beim Namen nennen, nicht "Ihr Kind"
- Partnerschaftlich, aber nicht weichgespuelt — Dinge klar benennen
- Eine persoenliche, warme Note darf durchscheinen — man soll merken dass du das Kind magst und es gut meinst
- Schluss ohne "Ich stehe Ihnen jederzeit zur Verfuegung"
- Zufallsseed fuer Variation: {_seed}

Nur der fertige Brief, kein Kommentar."""

                import subprocess as _sp, shutil as _sh
                claude_bin = _sh.which("claude") or CLAUDE_BIN
                try:
                    r = _sp.run([claude_bin, "-p", "--output-format", "text", prompt],
                                capture_output=True, text=True, timeout=90,
                                cwd=os.path.expanduser("~"))
                    if r.returncode != 0:
                        self._send_json({"error": r.stderr[:300]}, status=500); return
                    self._send_json({"ok": True, "brief": r.stdout.strip()})
                except Exception as e:
                    self._send_json({"error": str(e)}, status=500)

            elif self.path == "/api/diff/generate":
                klasse  = body.get("klasse", "").strip()
                fach    = body.get("fach", "").strip()
                aufgabe = body.get("aufgabe", "").strip()
                if not aufgabe:
                    self._send_json({"error": "Aufgabe fehlt"}, status=400); return
                prompt = f"""Du bist Lehrer an einem Gymnasium und erstellst differenzierte Aufgaben.

Klasse: {klasse or 'nicht angegeben'}
Fach: {fach or 'nicht angegeben'}
Original-Aufgabe / Thema: {aufgabe}

Erstelle 3 differenzierte Versionen dieser Aufgabe — eine pro Niveau.
Jede Version enthält die Aufgabenstellung UND eine knappe Musterlösung.

Regeln:
- Fördern: vereinfacht, Hilfestellungen, weniger Komplexität
- Regelklasse: die Aufgabe wie gestellt (leicht aufbereitet)
- Hochbegabt: erweitert, anspruchsvoller, Transfer/Vertiefung

Antworte NUR als reines JSON ohne Markdown:
{{
  "foerdern": {{"aufgabe": "...", "loesung": "..."}},
  "regelklasse": {{"aufgabe": "...", "loesung": "..."}},
  "hochbegabt": {{"aufgabe": "...", "loesung": "..."}}
}}"""
                import subprocess, shutil
                claude_bin = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
                result = subprocess.run(
                    [claude_bin, "-p", "--output-format", "json", prompt],
                    capture_output=True, text=True, timeout=120,
                    cwd=os.path.expanduser("~")
                )
                if result.returncode != 0:
                    self._send_json({"error": result.stderr[:300]}, status=500); return
                raw = json.loads(result.stdout).get("result", "").strip()
                if raw.startswith("```"):
                    raw = "\n".join(raw.split("\n")[1:])
                if raw.endswith("```"):
                    raw = raw.rsplit("```", 1)[0]
                raw = raw.strip()
                idx = raw.find('{')
                if idx < 0:
                    self._send_json({"error": "Kein JSON in Antwort"}, status=500); return
                diff_data, _ = json.JSONDecoder().raw_decode(raw, idx)
                self._send_json(diff_data)

            elif self.path == "/api/suno/generate":
                name = body.get("name", "").strip()
                klasse = body.get("klasse", "").strip()
                alter = body.get("alter", "").strip()
                geburtstag = body.get("geburtstag", "").strip()
                abspieltag = body.get("abspieltag", "").strip()
                sprache = body.get("sprache", "de")
                _vorlage = SUNO_VORLAGEN.get((body.get("vorlage") or "").strip())
                if _vorlage:
                    sprache = "en"  # Vorlagen sind englisch (muss VOR lang_inst/Regeln gesetzt sein)
                hit = body.get("hit", "").strip()
                style_hint = body.get("style_hint", "").strip()
                kontext = body.get("kontext", "").strip()
                feedback = body.get("feedback", "").strip()
                prev_lyrics = body.get("prev_lyrics", "").strip()
                profil = body.get("profil", False)  # 3. Variante: Veröffentlichungs-Modus mit Chris' Release-Profil
                jugendfrei = body.get("jugendfrei", True)
                jugendfrei_inst = ("WICHTIG: Songtext muss absolut jugendfrei und familienfreundlich sein. "
                                   "Keine zweideutigen Formulierungen, keine Anspielungen, keine suggestiven Ausdrücke. "
                                   "Clean lyrics, appropriate for all ages, family-friendly.\n") if jugendfrei else ""
                # Schul-Songs kommen von Chris als Lehrer -> keine Kosenamen an Schüler/innen, egal welche Sprache.
                # (Chris 01.09.2026: EN-Version brachte "sweet <Name>" für eine Schülerin — als Lehrer-Ansprache unpassend.)
                schul_anrede_inst = (
                    "ANREDE (Schulkontext, verbindlich): Der Song kommt von Chris als Lehrer bzw. aus dem "
                    "Klassenzusammenhang. Die/den Gefeierte/n NUR beim Vornamen ansprechen — warmherzig, "
                    "wertschätzend, humorvoll, aber genau so, wie eine Lehrkraft mit einer Schülerin / einem "
                    "Schüler spricht. KEINE Kose- oder Zärtlichkeitswörter, weder englisch noch deutsch — "
                    "NICHT 'sweet', 'dear', 'darling', 'honey', 'baby', 'babe', 'sweetheart', 'cutie', 'love' "
                    "(als Anrede), und NICHT 'Süße/r', 'Schatz', 'Liebling', 'mein/e Liebe/r', 'Maus', 'Hase'. "
                    "Auch keine anbahnenden oder romantisch klingenden Formulierungen. Zuneigung wird über "
                    "Anerkennung, gute Wünsche und ein Augenzwinkern transportiert, nicht über Kosenamen.\n")
                # Schul-Songs: keine Klischee-Wörter, die bei ADS/ADHS/Depression stigmatisieren oder Druck machen.
                # Gilt bewusst für ALLE Schüler/innen (keine Diagnosen im Prompt), nur im Schulzweig.
                # (Chris 21.09.2026)
                schul_klischee_inst = (
                    "KEINE KLISCHEE-WÖRTER (Schulkontext, verbindlich): Beschreibe die/den Gefeierte/n NICHT mit "
                    "Zuschreibungen wie 'zappelig', 'Energiebündel', 'Wirbelwind', 'chaotisch', 'verträumt', "
                    "'unruhig', 'immer in Bewegung', 'nicht still sitzen', 'Zappelphilipp', 'hyperactive', "
                    "'bundle of energy', 'restless', 'daydreamer', 'chaotic'. Ebenso KEINE Dauer-Fröhlichkeits-Formeln "
                    "wie 'immer strahlen', 'immer lächeln', 'immer gute Laune', 'Sonnenschein', 'Trübsal vertreiben', "
                    "'always smiling', 'sunshine', 'never a frown'. Auch keine Anspielungen auf Konzentration, "
                    "Aufmerksamkeit, Fokus oder Stimmung. Stattdessen: Zugehörigkeit ('schön, dass du bei uns bist'), "
                    "Wertschätzung und neutrale, freundliche Anerkennung, die für jede Person passt.\n")
                SCHOOL_KONTEXT = "Geburtstagssong für Schüler · Computerkurs Herrn Mandel · Lessing-Gymnasium"
                # Release-/Profil-Modus ist NIE ein Schulsong, auch wenn kein Thema angegeben ist
                is_school = (not kontext or kontext == SCHOOL_KONTEXT) and not profil
                import re as _re2

                def _computerkurs_wochentag(klasse_str):
                    """Echten Wochentag + Tageszeit des Computerkurses für die Klasse aus schuljahr2627.json
                    holen — nie raten/erfinden. Tageszeit wird aus der Startuhrzeit abgeleitet, nicht nur der
                    Wochentag, sonst erfindet die KI z.B. 'nachmittags' für eine 1.-Stunde-Klasse."""
                    if not klasse_str:
                        return "", ""
                    try:
                        m = _re2.search(r'(\d{1,2}[a-zA-Z])', klasse_str)
                        code = (m.group(1) if m else klasse_str).strip().lower()
                        plan = json.loads(Path(os.path.join(WORKSPACE, "data/schuljahr2627.json")).read_text())
                        TAG_NAMEN = {"Mo": "Montag", "Di": "Dienstag", "Mi": "Mittwoch", "Do": "Donnerstag", "Fr": "Freitag"}
                        for slot in plan.get("slots_geplant", []):
                            if slot.get("klasse", "").strip().lower() == code:
                                tag = TAG_NAMEN.get(slot.get("tag", ""), slot.get("tag", ""))
                                start_str = (slot.get("uhrzeit", "") or "").split("–")[0].strip()
                                zeit_hint = ""
                                try:
                                    start_h = int(start_str.split(":")[0])
                                    if start_h < 11:
                                        zeit_hint = f"vormittags, früh am Morgen ({slot.get('zeit','')}, Beginn {start_str} Uhr)"
                                    elif start_h < 14:
                                        zeit_hint = f"mittags, kurz nach der Mittagspause ({slot.get('zeit','')}, Beginn {start_str} Uhr) — NICHT 'nachmittags' nennen"
                                    else:
                                        zeit_hint = f"nachmittags ({slot.get('zeit','')}, Beginn {start_str} Uhr)"
                                except (ValueError, IndexError):
                                    pass
                                return tag, zeit_hint
                    except Exception:
                        pass
                    return "", ""

                computerkurs_tag, computerkurs_zeit = _computerkurs_wochentag(klasse)
                # Klassennamen erkennen: "7a", "10c", "Klasse 7b", "klasse 10" usw.
                is_class = bool(_re2.match(r'(?i)^(?:klasse\s*)?\d{1,2}\s*[a-zA-Z]?$', name))
                # Keine Einzelperson: Klassen, Gruppen oder leer
                is_personal = bool(name) and not is_class

                if sprache == "de" and is_personal:
                    lang_inst = ("auf Deutsch. WICHTIG — AUSSPRACHE DEUTSCHER NAMEN: Suno betont Vornamen oft englisch "
                                 "(Betonung auf letzter Silbe statt erster). Bevor du den Liedtext schreibst, prüfe '{name}': "
                                 "Wenn der Name auf -in, -en, -on, -an, -el, -er, -ig, -iv endet oder fremdsprachlich klingt, "
                                 "ersetze ihn im gesamten Liedtext durch eine lautgerechte Schreibweise die Suno zwingt, "
                                 "die erste Silbe zu betonen. Methoden (wähle die natürlichste): "
                                 "(a) Doppelvokal in der Betonungssilbe: 'Levin' → 'Leevin', 'Kevin' → 'Keevin' "
                                 "(b) Phonetische Umschreibung: 'Levin' → 'Lewien', 'Jason' → 'Jaison' "
                                 "(c) Trennung mit Bindestrich wenn Suno dadurch die erste Silbe betont. "
                                 "Beispiele: 'Levin' → 'Lewien' (LE-vin), 'Kevin' → 'Keewin', 'Justin' → 'Jussten', "
                                 "'Leon' → 'Leeon', 'Jason' → 'Jaison', 'Elias' → 'Eelias'. "
                                 "REGEL: Verwende im Liedtext NUR die phonetische Form. "
                                 "Im Titel und in allen Metadaten IMMER die originale Schreibweise.")
                elif sprache == "de":
                    lang_inst = "auf Deutsch"
                elif is_personal:
                    lang_inst = ("in English. IMPORTANT: Before writing the lyrics, analyze the name and find the single best "
                                 "English phonetic spelling that makes an English AI singer pronounce it exactly like a German "
                                 "speaker would. Rules: (1) Use hyphenated syllables if the name has multiple syllables "
                                 "(e.g. 'Jette' → 'Yet-teh', 'Jan' → 'Yahn', 'Jens' → 'Yens', 'Grete' → 'Greh-teh', "
                                 "'Heinz' → 'Hynts', 'Emilia' → 'Eh-MEE-lee-ah', 'Julia' → 'YOO-lee-ah', 'Maria' → 'Mah-REE-ah'). "
                                 "(2) Every syllable must be pronounceable by an English singer. "
                                 "(3) Use 'eh' for short German e, 'ah' for long German a, 'oo' for German u, 'y' for German j. "
                                 "CRITICAL: Never merge a consonant with 'y+vowel' into one syllable — always split: "
                                 "'-lia' → '-lee-ah', '-ria' → '-ree-ah', '-nia' → '-nee-ah', '-mia' → '-mee-ah'. "
                                 "SILENT FINAL E: French-style names ending in -elle/-ille/-ette/-ine (e.g. 'Joëlle', 'Michelle', 'Gisèle', 'Annette') "
                                 "have NO sounded final vowel — never write a trailing '-leh'/'-teh'/'-neh'; end on the consonant "
                                 "(e.g. 'Joëlle' → 'Yoh-ELL' (stress on ELL), 'Michelle' → 'Mih-SHELL', 'Annette' → 'Ah-NETT'). "
                                 "Only German names with a truly sounded final e (Jette, Grete, Hanne) get '-teh'/'-neh'. "
                                 "(4) Replace EVERY occurrence of the name in the lyrics with this phonetic spelling. "
                                 "(5) Do NOT use parenthetical hints or footnotes — only the phonetic spelling in the text.")
                else:
                    lang_inst = "in English"
                style_hint_inst = (f"ZUSÄTZLICHE STIL-HINWEISE (vom Nutzer, haben höchste Priorität): {style_hint}\n"
                                   f"Diese Eigenschaften MÜSSEN den Style-Prompt dominieren — sie beschreiben den echten Sound des Songs.") if style_hint else ""
                if _vorlage:
                    style_hint_inst += ("\n" if style_hint_inst else "") + _vorlage["inst"]

                def _fetch_song_info(query):
                    """Sucht im Web nach musikalischen Eigenschaften/Einordnung des Songs.
                    LEHRE (17.08.2026, 'Die Kolibris' Fehlklassifizierung als Kinderlied statt Oktoberfest-Kracher):
                    Eine Query mit 'genre tempo BPM instruments' zieht bei nischigen/fremdsprachigen Songs fast nur
                    Songtext-/Ticket-/BPM-Tool-Seiten an (reines Boilerplate, keine echte Stil-Info) — DDGS lieferte
                    8 Snippets, KEINES davon erwähnte auch nur ansatzweise den tatsächlichen Kontext (Oktoberfest-Party-Hit).
                    Ohne echte Grundlage rät das Modell dann vom Bandnamen/Klang ('Kolibris' klingt niedlich) und
                    liegt konfident daneben. Fix: Query auf Einordnung/Kontext statt Technik-Jargon umstellen,
                    Boilerplate-Snippets herausfiltern, mehrere Queries kombinieren statt nur die erste zu nehmen."""
                    _JUNK_MARKERS = ("lyrics", "songtext", "tour dates", "buy concert tickets", "bpm finder",
                                     "upload your audio", "key and tempo", "chords", "chordu", "tab for guitar")
                    try:
                        try:
                            from ddgs import DDGS
                        except ImportError:
                            from duckduckgo_search import DDGS
                        def _search(q):
                            with DDGS() as ddgs:
                                results = list(ddgs.text(q, max_results=5))
                            snippets = []
                            for r in results[:5]:
                                body = r.get('body', '').strip()
                                low = body.lower()
                                if body and len(body) > 40 and not any(m in low for m in _JUNK_MARKERS):
                                    snippets.append(body[:300])
                            return snippets
                        all_snippets = []
                        for q in (f"{query} Genre Einordnung Party Charts Stimmung Kontext",
                                  f"{query} music genre description review sound style"):
                            all_snippets.extend(_search(q))
                            if len(all_snippets) >= 4:
                                break
                        return "\n".join(all_snippets[:4])
                    except Exception:
                        pass
                    return ""

                web_song_info = _fetch_song_info(hit) if hit else ""
                web_song_inst = (f"SONG-RECHERCHE AUS DEM INTERNET (aktuell, verlässlich):\n{web_song_info}\n\n"
                                 f"Nutze diese Informationen um den Sound DIESES spezifischen Songs zu verstehen "
                                 f"und in einen präzisen Style-Prompt zu übersetzen.") if web_song_info else ""

                _mapped_style = ""
                if hit:
                    import re as _re_hit
                    _hit_key = _re_hit.sub(r'[^\w\s]', '', hit.lower()).strip()
                    _mapped_style = _DE_SONG_STYLE_MAP.get(_hit_key, "") or _EN_SONG_STYLE_MAP.get(_hit_key, "")
                    # LEHRE (19.08.2026, Niklas/7b "Hey Baby" von DJ Ötzi): einige kuratierte DE-Mappings
                    # sind selbst schon Schlager-/Ballermann-typisch (Akkordeon, Crowd-Singalong, ...) — bei
                    # deutschem Gesang ist "Kerncharakteristik MUSS erhalten bleiben" dann ein Widerspruch
                    # zur Schlager-Vermeidung weiter unten im STYLE_RULE und erzwingt genau den Klischee-Sound,
                    # den Chris schon einmal als "schrott/schlagerhaft" verworfen hat (siehe [[feedback_suno_deutsch_genre]]).
                    # LEHRE (19.08.2026, Opus-Audit): "crowd sing-along"/"festive" sind zu unspezifisch — trafen
                    # fälschlich Punk-/Indierock-Mappings ("Tage wie diese", "Applaus, Applaus"), während echte
                    # Schlager-Kandidaten ohne Marker-Wort ("Hulapalu", "Fürstenfeld") durchrutschten. Nur noch
                    # eindeutige Genre-/Instrument-Marker, keine Stimmungs-Adjektive.
                    _SCHLAGER_MARKERS = ("schlager", "accordion", "akkordeon", "oompah", "polka", "volksmusik",
                                         "party pop", "bierzelt", "oktoberfest", "folk-pop", "austrian folk")
                    _hit_is_schlager_prone = sprache == "de" and bool(_mapped_style) and any(
                        m in _mapped_style.lower() for m in _SCHLAGER_MARKERS)
                    if _hit_is_schlager_prone:
                        hit_inst = (f"REFERENZ-SONG: '{hit}'. "
                                    f"BEKANNTER SONG — das kuratierte Mapping enthält Schlager-/Ballermann-typische "
                                    f"Elemente: [{_mapped_style}]. Prüfe SELBST, ob das wirklich zum Original-Sound "
                                    f"dieses Songs passt oder nur ein grobes Mapping ist — bei deutschem Gesang "
                                    f"kippt diese Kombination sehr leicht ins Klischeehafte "
                                    f"(siehe Schlager-Warnung weiter unten). Nutze diese Tags nur als groben "
                                    f"Ausgangspunkt für Tempo/Energie/Anlass, nicht als Pflicht-Kerncharakteristik. "
                                    f"Du darfst frei mehrere Tags ersetzen (z.B. Richtung summer deutschrap, reggae, "
                                    f"dancehall, afrobeats, amapiano, house), wenn das besser zum Songtext und "
                                    f"Kontext passt — original-treu bleiben ist hier NICHT das Ziel.")
                    elif _mapped_style:
                        hit_inst = (f"REFERENZ-SONG: '{hit}'. "
                                    f"BEKANNTER SONG — verwende diese erprobten Suno-Style-Tags als Basis: [{_mapped_style}]. "
                                    f"Du kannst maximal 1-2 Tags ergänzen oder tauschen wenn der Anlass es erfordert, "
                                    f"aber die Kerncharakteristik MUSS erhalten bleiben.")
                    else:
                        hit_inst = (f"REFERENZ-SONG: '{hit}'. "
                                    f"Das ist vermutlich ein WENIG BEKANNTER/NISCHIGER Song, kein Chart-Hit — verlass dich NICHT "
                                    f"auf ein vages Bauchgefühl zum Genre. Analysiere DIESEN SPEZIFISCHEN SONG — nicht den "
                                    f"allgemeinen Stil des Künstlers oder der Genre-Schublade, in die er grob fällt. "
                                    f"Viele Künstler haben verschiedene Songs mit sehr unterschiedlichem Klang. "
                                    f"Extrahiere die konkreten Eigenschaften DIESES Songs: "
                                    f"Tempo, Rhythmik, welche Instrumente dominieren (akustisch/elektrisch/elektronisch), "
                                    f"Produktionscharakter (roh/weich/poliert/verzerrt), Energie (sanft/mittel/aggressiv), "
                                    f"Vers/Chorus-Dynamik, Vocal-Charakter (Ton, Ausdruck, Stärke, Textur). "
                                    f"Falls du den Song gut kennst: bleib präzise. Falls unsicher: beschreibe was du weißt, "
                                    f"aber übertrage NICHT den Klischee-Sound des Künstlers auf diesen Song. "
                                    f"WARNUNG — NICHT VOM BAND-/SONGNAMEN AUF DAS GENRE SCHLIESSEN: Ein niedlicher, verspielter "
                                    f"oder kindlich klingender Name (z.B. Tiernamen, Diminutive) ist KEIN Hinweis auf ein "
                                    f"Kinderlied oder sanften Sound — das ist reine Assoziation, keine verlässliche Information. "
                                    f"Stütze dich AUSSCHLIESSLICH auf die Web-Recherche unten und dein echtes Wissen über den "
                                    f"Song selbst, niemals auf den Klang des Namens. "
                                    f"WICHTIG BEI NISCHIGEN SONGS: Generische Tags wie 'pop, upbeat, catchy' verfehlen einen "
                                    f"unbekannten Song fast immer — lieber 1-2 Tags MEHR und dafür KONKRET/UNTERSCHEIDUNGSKRÄFTIG "
                                    f"(z.B. spezifisches Instrument, ungewöhnliche Produktionstextur, spezielles Rhythmus-Feel) "
                                    f"statt kurz und generisch zu bleiben. "
                                    f"Style-Prompt: Ausschließlich reine Musik-Eigenschaften — KEIN Künstlername, KEIN Songtitel.")
                else:
                    hit_inst = ""
                _known_hit = bool(_mapped_style)
                if feedback and prev_lyrics:
                    feedback_inst = f"Hier ist der vorherige Liedtext:\n\n{prev_lyrics}\n\nBitte diesen Liedtext gezielt verbessern: {feedback}\nStruktur und gute Passagen beibehalten, nur verbessern was nötig ist."
                elif feedback:
                    feedback_inst = f"Bitte beim Schreiben beachten: {feedback}"
                else:
                    feedback_inst = ""

                def _parse_date(s):
                    from datetime import date as _date
                    seg = [x.strip() for x in s.strip().rstrip(".").split(".") if x.strip()]
                    day, month = int(seg[0]), int(seg[1])
                    if len(seg) >= 3:
                        y = int(seg[2]); year = 2000 + y if y < 100 else y
                    else:
                        year = _date.today().year
                    return _date(year, month, day)

                def gb_kontext(gb_str, ref=None):
                    if not gb_str:
                        return ""
                    try:
                        bd = _parse_date(gb_str)
                        ds = bd.strftime("%d.%m.%Y")
                        return f"Geburtstag: {ds}"
                    except Exception:
                        return f"Geburtstag: {gb_str}"

                def gb_lyrics_hint(gb_str, ref=None):
                    if not gb_str:
                        return ""
                    return ("ZEITLICHER KONTEXT FÜR DIE LYRICS: Der Liedtext soll zeitlos formuliert sein — "
                            "KEINE Bezüge auf 'noch X Tage', 'in X Tagen', 'vor X Tagen' o.ä. und KEINE Entschuldigung "
                            "dafür, dass der Geburtstag schon eine Weile her ist oder erst noch bevorsteht. "
                            "Einfach fröhliche Geburtstags-/Feierstimmung, unabhängig vom genauen Abspieltag.\n"
                            "WICHTIG — GANZJÄHRIG EINSETZBAR: Der Song soll ein Geburtstagssong bleiben (Anlass und "
                            "Datum dürfen im Text vorkommen), aber NICHT so formuliert sein, dass er nur exakt am "
                            "Kalendertag selbst passt. Vermeide zentrale 'HEUTE ist dein großer Tag'/'heute feiern wir "
                            "dich'-Formulierungen als tragendes Songthema — der Text soll auch Wochen oder Monate nach "
                            "dem eigentlichen Geburtstag noch stimmig klingen, wenn er zwischendurch nochmal gehört wird.\n"
                            "KEIN ALTER IM TEXT: Das Alter bzw. die Anzahl der Lebensjahre darf im Liedtext NICHT "
                            "vorkommen — weder als Zahl noch ausgeschrieben, weder als Ordnungszahl ('dein 14. "
                            "Geburtstag') noch als Zustandsform ('wird 14', 'ist jetzt 14 Jahre alt') noch als "
                            "Anspielung ('ein Jahr älter', 'wieder ein Jahr weiter', 'noch eine Kerze mehr'). Der Song "
                            "feiert die Person und ihren Geburtstag als Tag — komplett ohne Altersangabe. So kann "
                            "die/der Gefeierte den Song das ganze Jahr und auch in späteren Jahren hören, ohne dass "
                            "eine Zahl darin je falsch wird.")

                from datetime import date as _dt_date
                ref_date = None
                if abspieltag:
                    try:
                        ref_date = _parse_date(abspieltag)
                    except Exception:
                        ref_date = None

                lehrer = "Mister Mandel" if sprache != "de" else "Herrn Mandel"
                # Bei einem NISCHIGEN Referenz-Song (kein Treffer in der kuratierten Hitliste) ist "5-8 kurze
                # Tags" zu knapp — das quetscht genau die konkreten Details raus, die den Song von einer
                # generischen Genre-Version unterscheiden. Nur bei bekannten/kuratierten Songs (oder ganz ohne
                # Referenz) bleibt die knappe Regel, die sich dort bewährt hat.
                # LEHRE (19.08.2026, Opus-Audit): 120/160-Zeichen-Deckel war ein v4-Relikt — v5/v5.5 verkraften
                # ~1000 Zeichen im Style-Feld problemlos. Angehoben auf 250, mit Hinweis die wichtigsten Tags
                # vorne zu platzieren (greift mit _ORDER_HINT ineinander). Nischen-Obergrenze von 8-11 auf 8-10
                # gesenkt (4 von 5 recherchierten Community-Quellen sehen die Grenze bei 7-8, darüber "muddy
                # results"), DE-Range 7-10 bleibt, aber jetzt explizit inkl. Pflicht-Sprach-Tag gezählt.
                if hit and not _known_hit:
                    _tag_count_rule = ("MAX 250 characters total, most important tags in the first ~200. LESS IS "
                                       "*NOT* MORE HERE — this is a niche/lesser-known reference song, so 8-10 "
                                       "precise, SPECIFIC tags (total, including the language tag) beat a short "
                                       "generic list. Skip vague filler tags ('catchy', 'upbeat', 'good vibes') "
                                       "unless paired with something concrete — name the actual instrumentation, "
                                       "production texture and rhythmic feel that set THIS song apart from a "
                                       "generic version of its genre.")
                elif sprache == "de":
                    # LEHRE (17.08.2026): Chris berichtete Qualitätsabfall bei deutschen Songs. Hauptursache
                    # vermutlich Suno v5.5 selbst (breite, öffentlich bestätigte Community-Beschwerden über
                    # Rauschen/Verzerrung/schwächere Emotion) — nicht der Text. Trotzdem als Gegenmaßnahme:
                    # deutsche Songs bekommen jetzt IMMER (nicht nur bei nischigem Referenz-Song) die
                    # großzügigere Tag-Regel, um dem Modell präzisere Führung zu geben und die Schlager-Falle
                    # (siehe feedback_suno_deutsch_genre) aktiv zu vermeiden statt nur generisch "catchy, upbeat".
                    _tag_count_rule = ("MAX 250 characters total, most important tags in the first ~200. Deutsche "
                                       "Songs brauchen MEHR Präzision als englische, um nicht automatisch ins "
                                       "generische Schlager-Fach zu rutschen — 7-10 konkrete, spezifische Tags "
                                       "(insgesamt, inklusive dem Pflicht-Sprach-Tag) statt 5-8 generischer. Nenne "
                                       "echte Instrumente/Produktionsmerkmale statt nur 'catchy, upbeat, fun'. "
                                       "Falls Schlager wirklich passt: das ist erlaubt, aber bewusst gewählt, "
                                       "nicht der Default-Fallback nur weil der Song auf Deutsch ist.")
                else:
                    _tag_count_rule = ("MAX 250 characters total, most important tags in the first ~200. LESS IS "
                                       "MORE — 5-8 precise tags beat a long description.")
                _ORDER_HINT = ("ORDER MATTERS: Suno weights earlier tags more heavily than later ones — lead with "
                               "genre + mood, then instruments, then let vocal style/production/era/reference-flavor "
                               "tags trail at the end. ")
                _NO_REDUNDANCY_HINT = ("ONE genre anchor only — no two tags that say the same thing (not 'indie "
                                       "rock' + 'alternative' + 'garage'). No contradictory production tags (not "
                                       "'lo-fi' + 'polished' + 'bass-heavy'). Better to drop a tag than keep two "
                                       "similar ones. Always include exactly ONE concrete BPM value as a tag (e.g. "
                                       "'112bpm') matching the genre, instead of only a vague word like 'upbeat'. ")
                # Suno leitet sein Auto-Cover aus Titel + Style + Lyrics ab. Bei deutschen Lyrics + reinem
                # Audio-Tag-Style hat das Cover-Modell KEIN visuelles Motiv -> abstrakte Farbspektakel
                # (Chris 31.08.2026). Fix: der Style bekommt am Ende ein paar rein bildhafte englische
                # Szene-Tags als Anker fuer die Cover-KI. Die Laengen-Regel oben gilt nur fuer den
                # musikalischen Teil davor.
                _COVER_SCENE_HINT = ("COVER-ART-ANKER: Haenge ganz ans Ende des Style-Strings (nach allen Musik-Tags, "
                                     "durch Komma getrennt) 3-5 KURZE, rein VISUELLE englische Szene-Tags, die zu Anlass "
                                     "und Stimmung des Songs passen und Suno's Cover-Generator ein konkretes Bild geben — "
                                     "z.B. fuer einen Geburtstagssong 'sunlit celebration, balloons, confetti, warm golden light', "
                                     "fuer einen Themen-Song eine Szene aus dem Thema. NUR Bildliches: Ort, Licht, Jahreszeit, "
                                     "1-2 Objekte, Farbstimmung. NIEMALS Instrumente/Genre/BPM in diesem Teil. Diese Szene-Tags "
                                     "duerfen die Laengen-Vorgabe fuer die Musik-Tags oben ueberschreiten — die gilt nur fuer "
                                     "den musikalischen Teil davor. ")
                if sprache == "de":
                    STYLE_RULE = ("Suno style tags in English, comma-separated short tags only. "
                                  "STRICT: NO artist names, NO song titles, NO full sentences — ONLY concise music tags. "
                                  "Cover: genre, tempo feel, main instruments, energy, vocal style, production texture. "
                                  f"{_ORDER_HINT}"
                                  f"{_NO_REDUNDANCY_HINT}"
                                  f"{_tag_count_rule} "
                                  "IMPORTANT for German songs: Suno recognizes genre tags like 'german pop', 'german schlager', "
                                  "'german folk-pop', 'german party pop', 'german punk rock', 'german new wave', "
                                  "'austrian folk rock', 'volksmusik' — use them when they match the reference song's sound. "
                                  "ALWAYS include one explicit vocal-language tag ('vocals in German', 'singing in German', or "
                                  "'rapping in German' depending on style) — this measurably improves pronunciation accuracy, "
                                  "don't rely on the lyrics language alone. "
                                  "German vocals + a bouncy sung sing-along hook default toward Schlager very easily — if that's "
                                  "NOT the intended mood, actively steer away with genre tags like 'summer deutschrap', 'reggae', "
                                  "'dancehall', 'afrobeats', 'amapiano', 'house' instead of generic 'german pop'. "
                                  "Example modern: 'summer deutschrap, warm dancehall groove, mellow male vocals, 100bpm, "
                                  "sunny synths, rapping in German' "
                                  "Example pop: 'german indie pop, driving 4/4 beat, bright synths, female vocals, "
                                  "polished production, vocals in German' "
                                  "(schlager itself — accordion, party pop, festive — is a valid genre choice only if "
                                  "deliberately requested, never the default fallback) "
                                  f"{_COVER_SCENE_HINT}")
                else:
                    STYLE_RULE = ("Suno style tags in English, comma-separated short tags only. "
                                  "STRICT: NO artist names, NO song titles, NO full sentences — ONLY concise music tags. "
                                  "Cover: genre, tempo feel, main instruments, energy, vocal style, production texture. "
                                  f"{_ORDER_HINT}"
                                  f"{_NO_REDUNDANCY_HINT}"
                                  f"{_tag_count_rule} "
                                  "Suno understands these well: genre tags (indie pop, pop punk, trap pop, nu-disco, funk, soul pop, "
                                  "dance pop, bedroom pop, r&b, country pop), energy (euphoric, anthemic, melancholic, groovy, bittersweet), "
                                  "production (four-on-the-floor, 808 bass, punchy snare, lo-fi, reverb-heavy, gated reverb), "
                                  "vocals (breathy female vocals, powerful female vocals, male falsetto, gritty male vocals). "
                                  "Example pop: 'synth-pop, 80s retro, pulsing bassline, 125bpm, reverb-heavy, euphoric, male vocals' "
                                  "Example ballad: 'pop ballad, piano, acoustic guitar, heartbreak, powerful female vocals, slow build' "
                                  f"{_COVER_SCENE_HINT}")
                TITLE_RULE = ("kreativer Songtitel mit passenden Emojis"
                              + (" — verwende im Titel immer die ORIGINAL-Schreibweise des Namens, nicht die phonetische" if is_personal else ""))

                # LEHRE (19.08.2026, Opus-Audit): negative Anweisungen im Style-Feld selbst werden von Suno oft
                # ignoriert — das dedizierte "Exclude"-Feld (Custom Mode → Advanced Options) unterdrückt hart auf
                # Parser-Ebene und ist der stärkste verfügbare Hebel gegen ungewollten Schlager-Sound, stärker als
                # jede Umformulierung im Style-Text. Max 2-3 Einträge (mehr verwässert laut Community die Wirkung).
                if sprache == "de":
                    EXCLUDE_RULE = ("1-3 short genre/instrument tags for Suno's separate 'Exclude Styles' field "
                                    "(hard-suppresses matching sounds on Suno's side) — comma-separated, max 3. "
                                    "For German songs where Schlager is NOT the deliberately chosen style, default "
                                    "to excluding schlager-typical elements: 'schlager, accordion, oompah brass'. "
                                    "If Schlager genuinely IS the chosen style for this song, use an empty string.")
                else:
                    EXCLUDE_RULE = ("1-3 short genre/instrument tags for Suno's separate 'Exclude Styles' field "
                                    "(hard-suppresses matching sounds on Suno's side), comma-separated, max 3 — "
                                    "only list something if there's a real risk of an unwanted genre/sound sneaking "
                                    "in for this specific song, otherwise use an empty string.")

                # LEHRE (17.08.2026): Liedtexte hatten häufig gezwungene, abstrakte Reim-Füllwörter
                # (Beispiel: "Maria, wir singen mit Schwung und Verbindung!" — "Verbindung" ist nur wegen
                # des Reims auf "Schwung" da, hat aber keinen echten Bezug zum Anlass). Ursache: Es gab
                # bisher KEINE Qualitäts-Anweisung für den Liedtext selbst, nur "vollständiger Liedtext
                # mit Struktur-Tags". Deshalb jetzt explizite Regel für natürliche, konkrete Sprache.
                if sprache == "de":
                    LYRICS_RULE = (
                        "LYRICS-QUALITÄT (sehr wichtig): Schreibe natürliche, konkrete, alltagssprachliche deutsche "
                        "Liedtexte — wie ein echter Songtext klingt, nicht wie ein Glückwunschgedicht. "
                        "REIM IST DAS ZIEL, NICHT OPTIONAL: Jede Strophe/jeder Refrain soll sich reimen (Paarreim "
                        "AABB oder Kreuzreim ABAB) — das ist der Normalfall, den du aktiv anstrebst, nicht nur ein "
                        "Bonus. Unreiner Reim/Assonanz ist NUR der Notausgang für den seltenen Fall, dass wirklich "
                        "kein sauber reimendes Wort mit echtem Bezug zum Anlass/zur Person existierst — nicht der "
                        "Standard-Weg, um Zeit zu sparen. Wenn eine Zeile partout nicht reimt: erst aktiv nach "
                        "Alternativformulierungen mit echtem Reim suchen, bevor du auf Assonanz ausweichst. "
                        "VERBOTEN bleibt: ein abstraktes Füllwort nur wählen, WEIL es sich reimt (typisches Beispiel "
                        "für schlechten KI-Text: 'wir singen mit Schwung und Verbindung' — 'Verbindung' hat keinen "
                        "echten Bezug, ist nur Reim-Füllstoff) — aber die Lösung dafür ist eine BESSERE Reimzeile "
                        "finden, nicht aufs Reimen verzichten. "
                        "Bevorzuge konkrete, bildhafte Details (was die Person mag, tut, wie sie ist) statt vager "
                        "Behauptungen wie 'du bist toll' oder 'wir haben Spaß'. Jede Zeile muss auch als gesprochener "
                        "Satz Sinn ergeben — wenn eine Zeile beim lauten Lesen holprig oder gestelzt klingt, umschreiben. "
                        "RHYTHMUS: Innerhalb einer Strophe/eines Refrains die Zeilenlängen ähnlich halten (nicht stur "
                        "gleich, aber keine Zeile doppelt so lang wie ihre Nachbarzeile) — das gibt Suno einen "
                        "gleichmäßigen Groove zum Vertonen, ohne dass der Text künstlich wirkt. "
                        "ZAHLEN IMMER AUSSCHREIBEN: Im Liedtext niemals Ziffern verwenden — Suno singt sie sonst oft "
                        "falsch aus. 'dein 13. Geburtstag' → 'deinen dreizehnten Geburtstag', '2026' → "
                        "'zwanzig-sechsundzwanzig'. Klassenbezeichnungen ausgeschrieben und getrennt: '7b' → "
                        "'Sieben B'. Nur im Titel und in den Metadaten (nicht im gesungenen Text) bleibt die "
                        "Ziffernform erlaubt. "
                        "LÄNGEN: 6-10 Silben pro Zeile als Richtwert (Suno orientiert die Melodie am Silbenmuster "
                        "der ersten Zeilen — zu lange Zeilen führen zu gehetzten, verschluckten Vocals). Drei "
                        "Strophen à 4-6 Zeilen, Refrain 2-4 kurze Zeilen (kurz bleibt besser hängen als lang), "
                        "Bridge 2-4 Zeilen, Gesamtlänge 260-360 Wörter. "
                        "STIL-HARMONIE: Ton und Energie der Lyrics müssen zum gewählten Musikstil passen — "
                        "weicher melodischer Song → warme, fließende Lyrics; aggressiver Beat → kraftvolle, "
                        "pointierte Lyrics. "
                        "REFRAIN: Der [Chorus] wird bei JEDEM Vorkommen wörtlich identisch ausgeschrieben (volle "
                        "Zeilen, keine '(2x)'-Kurzschreibweise, keine Variation) — nur der allerletzte Chorus vor "
                        "dem Outro darf maximal eine Zeile leicht abwandeln. Eine feste Ankerzeile mit dem "
                        "Namen/Anlass muss in jedem Chorus vorkommen, das ist der Wiedererkennungs-Hook."
                    )
                else:
                    LYRICS_RULE = (
                        "LYRICS QUALITY (very important): Write natural, concrete, conversational lyrics — like a "
                        "real song, not a greeting-card poem. RHYME IS THE GOAL, NOT OPTIONAL: every verse/chorus "
                        "should rhyme (couplets AABB or alternating ABAB) — that's the default you actively aim "
                        "for, not a bonus. A slant rhyme/near-rhyme is only the fallback for the rare case where "
                        "truly no cleanly-rhyming word with real relevance exists — not the default shortcut. If a "
                        "line doesn't rhyme: actively search for an alternative phrasing with a real rhyme before "
                        "settling for assonance. FORBIDDEN remains: picking an abstract filler word only BECAUSE it "
                        "rhymes, with no real connection to the occasion/person — but the fix for that is finding a "
                        "BETTER rhyming line, not giving up on rhyme. Favor concrete, vivid details (what the person likes, "
                        "does, how they are) over vague claims like 'you're great' or 'we have fun'. Every line must "
                        "make sense as a spoken sentence — if a line sounds clunky or stilted read aloud, rewrite it. "
                        "RHYTHM: Keep line lengths reasonably consistent within a verse/chorus (not rigid, but no line "
                        "twice as long as its neighbor) — gives Suno a steady groove to set music to without the text "
                        "feeling artificial. "
                        "ALWAYS SPELL OUT NUMBERS: Never use digits in the sung lyrics — Suno often mispronounces "
                        "them. 'his 13th birthday' → 'his thirteenth birthday', '2026' → 'twenty twenty-six'. Class "
                        "labels spelled and split out: '7A' → 'seven A'. Digit form is fine in the title/metadata "
                        "only, never in the sung text. "
                        "LENGTHS: 6-10 syllables per line as a guideline (Suno paces the melody off the syllable "
                        "pattern of the first lines — overly long lines cause rushed, swallowed vocals). Three "
                        "verses of 4-6 lines each, chorus 2-4 short lines (short sticks better than long), bridge "
                        "2-4 lines, total length 260-360 words. "
                        "STYLE-LYRICS HARMONY: Tone and energy of the lyrics must match the chosen music style — "
                        "soft melodic song → warm, flowing lyrics; aggressive beat → punchy, forceful lyrics. "
                        "CHORUS: Write the [Chorus] out word-for-word IDENTICAL every time it appears (full lines, "
                        "no '(x2)' shorthand, no variation) — only the very last chorus before the outro may "
                        "slightly vary one line. A fixed anchor line with the name/occasion must appear in every "
                        "chorus — that's the recognizable hook."
                    )

                # Silbenanzahl grob berechnen (Vokalgruppen zählen)
                def _syllables(word):
                    return len(_re2.findall(r'[aeiouäöüyAEIOUÄÖÜY]+', word)) if word else 0

                # Rhythmus-Hinweis für Namen mit ≥3 Silben
                def _rhythm_hint(n):
                    s = _syllables(n)
                    if not n or s < 3:
                        return ""
                    return (f"RHYTHMUS-HINWEIS: '{n}' hat {s} Silben — passe den Namen so in die Verszeilen ein, "
                            f"dass er natürlich klingt und den Takt nicht bricht. "
                            f"Notfalls Kurzform oder Betonung anpassen.")

                # Pflichtinhalt-Zeile je nach Name-Typ
                if is_personal:
                    name_inst = f"- Den Namen '{name}' mehrfach im Liedtext verwenden"
                elif is_class:
                    # Bei englischen Lyrics: "Klasse"-Prefix raus, englische Form "class 7A"
                    class_short = _re2.sub(r'(?i)^klasse\s*', '', name).strip()
                    if sprache != "de":
                        name_inst = f"- Address the class as 'class {class_short.upper()}' multiple times in the lyrics (NOT as 'Klasse {name}')"
                    else:
                        name_inst = f"- Die Klasse '{class_short}' mehrfach direkt ansprechen (z.B. 'Klasse {class_short}', 'ihr')"
                elif name:
                    name_inst = f"- '{name}' mehrfach im Liedtext erwähnen oder ansprechen"
                else:
                    name_inst = ""  # kein Name: nur anlassbezogen

                rhythm_hint = _rhythm_hint(name) if is_personal else ""

                # 3. Variante — Veröffentlichungs-Profil (Chris' Release-Marken-Stimme: Feel-good mit Augenzwinkern)
                if profil:
                    profil_inst = (
                        "VERÖFFENTLICHUNGS-PROFIL (Marken-Stimme, hat hohe Priorität für Ton & Stimmung):\n"
                        "Dies ist ein Song für die kommerzielle Veröffentlichung (Spotify/Apple), KEIN Anlass-/Schulsong. "
                        "Marken-Kern: Feel-good Pop mit einem cleveren Augenzwinkern — warm, eingängig, zum Mitsingen, gute Laune mit Twist.\n"
                        "LYRICS: positiv und lebensbejahend, aber nie kitschig; ein eingängiger Refrain (Hook) der hängenbleibt und zum Mitsingen einlädt; "
                        "ein cleverer, augenzwinkernder Dreh statt platter Phrasen; universell verständlich (kein Insider-/Schulbezug, keine Namen von realen Personen, "
                        "kein 'Lessing-Gymnasium', kein 'Herr Mandel'); radiotauglich und zeitlos.\n"
                        "STYLE-TAGS (Basis, falls kein Referenz-Song dominiert): feel-good, uplifting, warm, catchy, sing-along, polished pop production. "
                        "Bei ruhigem Song zusätzlich heartfelt/melodic, bei frechem witty/upbeat, bei Sommer summery/danceable/bright.\n"
                        "TITEL: eingängig und radiotauglich, kein Name einer realen Person."
                    )
                else:
                    profil_inst = ""

                # LEHRE (20.08.2026, Chris zu Niklas/Oskar-Songs): Humor kam zuletzt nur rudimentär durch —
                # bei DE-Songs deutlich verbindlicher einfordern (Mindestanzahl witziger Zeilen statt "ein bisschen").
                if sprache == "de":
                    humor_inst = (
                        "HUMOR: Humor/Augenzwinkern ist ausdrücklich gewünscht und darf ruhig mehr Raum bekommen "
                        "als nur eine einzelne Andeutung — mindestens 2-3 wirklich humorvolle Zeilen im gesamten "
                        "Song (z.B. eine liebevolle Übertreibung, ein humorvoller Vergleich, eine lustige "
                        "Anspielung auf den Computerkurs/Schulalltag/typische Eigenheiten der Person). "
                        "Warmherzig-witzig, nie auf Kosten der Person (kein Auslachen, keine peinlichen "
                        "Anspielungen) — der/die Gefeierte soll beim Hören grinsen, nicht zusammenzucken. Lieber "
                        "spürbar mehr Augenzwinkern als zu wenig — reiner Kitsch ohne jede witzige Zeile ist "
                        "hier ein Fehlschlag."
                    )
                else:
                    humor_inst = (
                        "HUMOR: A bit of humor/wink is explicitly welcome — e.g. a loving exaggeration, a funny "
                        "nod to the computer class/school routine, a humorous line instead of pure sentimentality. "
                        "Warm and witty, never at the person's expense (no mocking, no embarrassing references) — "
                        "the birthday person should grin while listening, not wince."
                    )

                if is_school:
                    who = f"Schüler/in: {name}" if is_personal else (f"Gruppe/Klasse: {name}" if name else "Allgemeiner Klassen-Song")
                    prompt = f"""Du bist ein professioneller Songwriter für Suno AI. Erstelle einen Geburtstagssong {lang_inst}.

{jugendfrei_inst}{schul_anrede_inst}{schul_klischee_inst}{who}
Klasse: {klasse}
{gb_kontext(geburtstag, ref_date)}
{gb_lyrics_hint(geburtstag, ref_date)}
{hit_inst}
{web_song_inst}
{style_hint_inst}
{rhythm_hint}
{feedback_inst}

Pflichtinhalte im Liedtext:
{name_inst}
- Lessing-Gymnasium erwähnen
- Computerkurs bei {lehrer} erwähnen{f" (findet {computerkurs_tag}s statt — wenn ein Wochentag genannt wird, MUSS es exakt dieser sein. Tageszeit: {computerkurs_zeit} — wenn eine Tageszeit genannt wird, MUSS sie exakt dazu passen, NICHTS anderes erfinden)" if computerkurs_tag else " — KEINEN Wochentag/KEINE Tageszeit nennen/erfinden, die sind hier nicht bekannt"}
VERTEILUNG: Alle diese Pflicht-Fakten gehören in die STROPHEN und höchstens die Bridge. Der Refrain bleibt frei
davon — er enthält nur den Namen und eine kurze, emotionale Hook-Zeile, sonst klingt er wie eine
Verwaltungsmeldung statt wie ein Ohrwurm. Jeden Fakt nur einmal nennen, nicht in jeder Strophe wiederholen.

{humor_inst}

{LYRICS_RULE}

Struktur: [Intro], [Verse 1], [Chorus], [Verse 2], [Chorus], [Verse 3], [Bridge], [Chorus], [Outro]
STRUKTUR-TAGS: exakt diese englischen Abschnittsnamen verwenden, jeder Tag auf einer EIGENEN Zeile (Zeilenumbruch
davor und danach, nie inline mit Textzeilen vermischt) — sonst singt Suno das Tag-Wort mit. Keine eigenen/deutschen
Abschnittsnamen erfinden (kein '[Refrain]').
VORTRAGSANWEISUNG (Suno v6): Bei [Verse 1], [Verse 2], [Verse 3], [Chorus], [Bridge] und [Outro] hängst du nach dem
Abschnittsnamen ein ' | ' und eine KURZE englische Vortragsanweisung (2-4 Wörter) an, z.B. '[Verse 1 | warm, spoken-sung]',
'[Chorus | full band, shout-along]', '[Bridge | stripped back, intimate]', '[Outro | fading, smiling vocals]'.
Nur Vortrag/Dynamik/Gesangsweise (z.B. whispered, building, group vocals, half-spoken, soft), passend zu Stimmung und
Style-Feld, pro Abschnitt sinnvoll variiert (Strophen zurückhaltender, Refrain größer, Bridge reduziert). [Intro] bleibt
ohne Zusatz. Jeder Chorus bekommt dieselbe Anweisung (außer der letzte darf 'bigger' sein). Keine Genre-, Tempo-, BPM-
oder Instrumentenangaben ins Lyrics-Feld — die gehören ausschließlich ins Style-Feld.

Gib deine Antwort als JSON zurück (kein Markdown, nur reines JSON):
{{
  "title": "{TITLE_RULE}",
  "lyrics": "vollständiger Liedtext mit Struktur-Tags",
  "style": "{STYLE_RULE}",
  "exclude": "{EXCLUDE_RULE}"
}}"""
                else:
                    who_line = f"Person/Gruppe: {name}" if name else ("Kein spezifischer Adressat — Song fürs Profil/Veröffentlichung" if profil else "Kein spezifischer Adressat (nur Anlass)")
                    kontext_line = f"Thema / Kontext: {kontext}" if kontext else ("Freies Thema — wähle ein universelles, positives Thema passend zum Profil" if profil else "Anlass / Kontext: ")
                    prompt = f"""Du bist ein professioneller Songwriter für Suno AI. Erstelle einen Song {lang_inst}.

{jugendfrei_inst}{who_line}
{kontext_line}
{profil_inst}
{gb_kontext(geburtstag, ref_date)}
{gb_lyrics_hint(geburtstag, ref_date)}
{hit_inst}
{web_song_inst}
{style_hint_inst}
{rhythm_hint}
{feedback_inst}
{('Pflichtinhalt: ' + name_inst) if name_inst else ''}

{LYRICS_RULE}

Struktur: [Intro], [Verse 1], [Chorus], [Verse 2], [Chorus], [Verse 3], [Bridge], [Chorus], [Outro]
STRUKTUR-TAGS: exakt diese englischen Abschnittsnamen verwenden, jeder Tag auf einer EIGENEN Zeile (Zeilenumbruch
davor und danach, nie inline mit Textzeilen vermischt) — sonst singt Suno das Tag-Wort mit. Keine eigenen/deutschen
Abschnittsnamen erfinden (kein '[Refrain]').
VORTRAGSANWEISUNG (Suno v6): Bei [Verse 1], [Verse 2], [Verse 3], [Chorus], [Bridge] und [Outro] hängst du nach dem
Abschnittsnamen ein ' | ' und eine KURZE englische Vortragsanweisung (2-4 Wörter) an, z.B. '[Verse 1 | warm, spoken-sung]',
'[Chorus | full band, shout-along]', '[Bridge | stripped back, intimate]', '[Outro | fading, smiling vocals]'.
Nur Vortrag/Dynamik/Gesangsweise (z.B. whispered, building, group vocals, half-spoken, soft), passend zu Stimmung und
Style-Feld, pro Abschnitt sinnvoll variiert (Strophen zurückhaltender, Refrain größer, Bridge reduziert). [Intro] bleibt
ohne Zusatz. Jeder Chorus bekommt dieselbe Anweisung (außer der letzte darf 'bigger' sein). Keine Genre-, Tempo-, BPM-
oder Instrumentenangaben ins Lyrics-Feld — die gehören ausschließlich ins Style-Feld.

Gib deine Antwort als JSON zurück (kein Markdown, nur reines JSON):
{{
  "title": "{TITLE_RULE}",
  "lyrics": "vollständiger Liedtext mit Struktur-Tags",
  "style": "{STYLE_RULE}",
  "exclude": "{EXCLUDE_RULE}"
}}"""
                import subprocess, shutil, time as _time_ka
                claude_bin = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
                # --safe-mode: reines Songtext-Schreiben braucht keine Bolla-Persona (CLAUDE.md, Hooks,
                # MCP-Server) - alle Vorgaben stehen schon explizit im obigen Prompt. Spart pro Aufruf
                # ~27k Tokens Ballast (gemessen 24.08.: 31.5k->4.7k cache_creation_input_tokens) und
                # damit spuerbar Zeit, ohne die Songtext-Qualitaet zu beruehren. Login/Abo-Auth bleibt
                # normal (kein API-Key noetig, anders als --bare).
                proc = subprocess.Popen(
                    [claude_bin, "-p", "--model", "sonnet", "--output-format", "json",
                     "--safe-mode", prompt],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    stdin=subprocess.DEVNULL, cwd=os.path.expanduser("~")
                )
                # LEHRE (20.08.2026, Chris/Oskar-Test): "Unexpected token '<'"-Fehler im Frontend kam vom
                # Cloudflare-Tunnel-Edge, das proxied Requests ohne Response-Bytes nach ~100s mit einer eigenen
                # HTML-Fehlerseite abwürgt ("context canceled" im cloudflared-Log) — die 3. Strophe/mehr Wörter
                # drückt die claude-CLI-Laufzeit öfter über diese Grenze. Fix: Header sofort senden, während
                # der Subprozess läuft alle 15s ein Leerzeichen in den Body schreiben (JSON.parse toleriert
                # führenden Whitespace) um den Tunnel aktiv zu halten, am Ende folgt das echte JSON.
                self.send_response(200)
                self._cors_headers()
                self.end_headers()

                def _write_ka(payload):
                    try:
                        self.wfile.write(payload)
                        self.wfile.flush()
                        return True
                    except (BrokenPipeError, ConnectionResetError):
                        return False

                # 240s war zu knapp — ein voller Song (3 Strophen + Refrain + Bridge, Reim, JSON mit
                # 4 Feldern) braucht mit Sonnet regelmäßig 3-5 min. Der Keep-Alive (b" " alle 15s)
                # hält den Cloudflare-Tunnel ohnehin offen, also ist ein längeres Backend-Limit
                # unkritisch. Bei Timeout jetzt zusätzlich stdout/stderr des gekillten Prozesses in
                # eine Debug-Datei schreiben, um die Ursache (Websuche? viel Thinking?) zu sehen.
                _KA_LIMIT = 420
                _ka_start = _time_ka.time()
                while proc.poll() is None:
                    if _time_ka.time() - _ka_start > _KA_LIMIT:
                        proc.kill()
                        try:
                            _pout, _perr = proc.communicate(timeout=5)
                        except Exception:
                            _pout, _perr = "", ""
                        try:
                            _dbg = os.path.join(WORKSPACE, "logs", "suno_generate_timeout.log")
                            with open(_dbg, "a") as _df:
                                _df.write(f"\n===== TIMEOUT {_time_ka.strftime('%Y-%m-%d %H:%M:%S')} "
                                          f"nach {int(_time_ka.time() - _ka_start)}s =====\n"
                                          f"--- PROMPT (erste 1500 Z.) ---\n{prompt[:1500]}\n"
                                          f"--- STDOUT (letzte 2000 Z.) ---\n{(_pout or '')[-2000:]}\n"
                                          f"--- STDERR (letzte 2000 Z.) ---\n{(_perr or '')[-2000:]}\n")
                        except Exception:
                            pass
                        _write_ka(json.dumps({"error": f"Song-Generierung hat zu lange gedauert (>{_KA_LIMIT}s). Bitte nochmal versuchen."}).encode())
                        return
                    if not _write_ka(b" "):
                        proc.kill()
                        return
                    _time_ka.sleep(15)
                stdout, stderr = proc.communicate()
                if proc.returncode != 0:
                    _write_ka(json.dumps({"error": (stderr or "claude Fehler (kein stderr)")[:300]}).encode())
                    return
                try:
                    raw = json.loads(stdout).get("result", "")
                    raw = raw.strip()
                    if raw.startswith("```"):
                        raw = "\n".join(raw.split("\n")[1:])
                    if raw.endswith("```"):
                        raw = raw.rsplit("```", 1)[0]
                    raw = raw.strip()
                    # raw_decode ignoriert Text nach dem ersten gültigen JSON-Objekt
                    idx = raw.find('{')
                    if idx < 0:
                        raise ValueError("Kein JSON-Objekt in Antwort gefunden")
                    song_data, _ = json.JSONDecoder().raw_decode(raw, idx)
                    if _vorlage:
                        song_data["style"] = _vorlage["style"]
                        song_data["exclude"] = _vorlage["exclude"]
                    if sprache == "de" and "style" in song_data:
                        s = song_data["style"].rstrip(", ")
                        # LEHRE (19.08.2026, Opus-Audit): STYLE_RULE verlangt jetzt bereits einen expliziten
                        # Vokal-Sprach-Tag ("vocals in German"/"singing in German"/"rapping in German") — das alte
                        # "german lyrics"-Fallback erkannte diese Varianten nicht und hängte praktisch immer
                        # zusätzlich an, was Zeichenlimit/Tag-Budget unnötig sprengte. Nur noch nachrüsten, wenn
                        # WIRKLICH kein Sprach-Tag vorhanden ist.
                        _has_lang_tag = any(m in s.lower() for m in ("in german", "german vocals", "german lyrics"))
                        if not _has_lang_tag:
                            s += ", vocals in German"
                        song_data["style"] = s
                    # Englisch: Original-Name im Titel sicherstellen (nur bei Einzelpersonen)
                    if sprache != "de" and is_personal and "title" in song_data:
                        if name.lower() not in song_data["title"].lower():
                            song_data["title"] = name + " — " + song_data["title"]
                    # Deutsch Schul-Song: kompakten Titel bauen
                    if sprache == "de" and is_school:
                        parts = ["Happy Birthday"]
                        if name: parts.append(name)
                        # Alter bewusst NICHT mehr in den Titel — der Song soll auch in späteren
                        # Jahren als Geburtstagssong stimmen (Chris-Wunsch 31.08.2026).
                        if geburtstag:
                            gb = geburtstag.strip().rstrip(".")
                            segments = [s for s in gb.split(".") if s]
                            if len(segments) == 2:
                                gb = gb.rstrip(".") + ".26"
                            parts.append(gb)
                        song_data["title"] = " ".join(parts)
                    _write_ka(json.dumps(song_data, ensure_ascii=False).encode())
                except Exception as e:
                    _write_ka(json.dumps({"error": f"Antwort konnte nicht verarbeitet werden: {e}"}).encode())

            elif self.path == "/api/klassensong/generate":
                # 🎄 Klassensong (Chris 12.12.2026): weihnachtliche Klassenhymne live im Unterricht.
                # Eingaben: klasse, wuensche (Stil-Wuensche der Schueler), woerter (Pflichtwoerter), sprache, schnell, feedback, prev_lyrics.
                import subprocess, shutil, time as _tk, re as _rk
                klasse = (body.get("klasse") or "").strip()
                wuensche = (body.get("wuensche") or "").strip()
                woerter = [w.strip() for w in (body.get("woerter") or []) if str(w).strip()]
                sprache = body.get("sprache", "de")
                schnell = bool(body.get("schnell", False))
                feedback = (body.get("feedback") or "").strip()
                prev_lyrics = (body.get("prev_lyrics") or "").strip()
                thema = (body.get("thema") or "Weihnachten").strip()[:60] or "Weihnachten"
                _weihn = "weihnacht" in thema.lower()
                klasse_gesprochen = _rk.sub(r"(\d+)([a-zA-Z])", lambda m: m.group(1) + " " + m.group(2).upper(), klasse)
                if sprache == "de":
                    _zahlwort = {"5": "Fünf", "6": "Sechs", "7": "Sieben", "8": "Acht", "9": "Neun", "10": "Zehn", "11": "Elf", "12": "Zwölf"}
                    klasse_gesprochen = _rk.sub(r"^(\d+) ", lambda m: _zahlwort.get(m.group(1), m.group(1)) + " ", klasse_gesprochen)
                lang_line = "auf DEUTSCH" if sprache == "de" else "in ENGLISH"
                woerter_block = ("PFLICHTWÖRTER (Zuruf der Klasse): " + ", ".join(woerter) + "\n"
                                 "Jedes dieser Wörter muss WÖRTLICH, exakt in dieser Schreibweise, im gesungenen Text stehen — "
                                 "natürlich und witzig eingebaut (nicht als Aufzählung), die wichtigsten gern im Refrain. "
                                 "Ist ein Wort unpassend für eine Schulklasse (vulgär, beleidigend, bloßstellend, eine bestimmte "
                                 "Person verspottend), lässt du es weg und nennst es im JSON-Feld 'ausgelassen'.\n") if woerter else \
                                "Keine Pflichtwörter.\n"
                prompt = f"""Du bist ein professioneller Songwriter für Suno AI. Schreibe {lang_line} eine {'WEIHNACHTLICHE KLASSENHYMNE' if _weihn else 'KLASSENHYMNE zum Thema „' + thema + '“'} für die Klasse {klasse or 'unsere Klasse'} (gesprochen: "{klasse_gesprochen}") am Lessing-Gymnasium, Computerkurs bei Herrn Mandel. Der Song entsteht live im Unterricht, die Klasse hat den Sound und die Wörter selbst bestimmt — er soll sich nach DIESER Klasse anfühlen: Zusammenhalt, gemeinsamer Humor, {'Weihnachtsstimmung kurz vor den Ferien' if _weihn else 'das Thema „' + thema + '“ als roter Faden (Stimmung, Bilder, Wortwitz; KEINE Weihnachtsmotive)'}, augenzwinkernd, mitsingbar.

STIL-WÜNSCHE DER SCHÜLER: {wuensche or 'keine genannt — wähle einen modernen, weihnachtlichen Pop-Sound'}
Verschmelze alle genannten Stile glaubhaft zu EINEM stimmigen, ungewöhnlichen Sound (Genre-Fusion). Beispiel: "Phonk + Pop + Country" = trap/phonk-Beat mit Country-Gitarre und Pop-Hook. Alle genannten Elemente müssen im Style hörbar angelegt sein.
JODLER-REGEL: Jodeln ist für Suno ein starkes Alpen-/Volksmusik-/Schlager-Signal und kippt sonst den ganzen Song ins Schlagerige. Wünschen die Schüler einen Jodler, baust du ihn NUR als winzigen Einwurf ein (z. B. "brief yodel ad-libs, buried in the mix, only in the bridge") und NIE als Haupt-Tag; die Genre-Tags (Metal, Rap, K-Pop, Phonk usw.) stehen vorn und bestimmen den Sound.
{'WEIHNACHTS-KLANG' if _weihn else 'KLANG (Thema ' + thema + ', keine Weihnachts-Klangfarben)'}: Bei harten/modernen Stilen (Metal, Rap, Hip-Hop, Phonk, Trap, K-Pop, EDM, Rock, Punk) KEINE sleigh bells/glockenspiel/Choral-Tags — Weihnachten kommt dort nur über den Text, höchstens ein einziges Tag wie "subtle bells". Bei Pop/Folk/Country/Indie darf eine dezente Weihnachts-Klangfarbe ergänzt werden.
ANTI-SCHLAGER: Singt die Klasse auf Deutsch, setze bewusst moderne Produktions-Tags und ein Anti-Schlager-Tag in den Style (z. B. "modern production, no folk, no oompah, not schlager"), außer die Schüler wünschen ausdrücklich Schlager.
{woerter_block}
{('Der Text soll diese Vorversion nach folgendem Wunsch verbessern: ' + feedback + chr(10) + 'VORVERSION:' + chr(10) + prev_lyrics) if (feedback and prev_lyrics) else ('Vorversion (Pflichtwörter/Stil ggf. neu einarbeiten, sonst gern beibehalten und verbessern):' + chr(10) + prev_lyrics if prev_lyrics else '')}

REGELN: Absolut jugendfrei und familientauglich. Die Klasse wird als Gruppe besungen ("wir"), keine einzelnen Schüler namentlich (außer ein Name steht unter den Pflichtwörtern), keine Kosenamen, keine Zuschreibungen wie zappelig/chaotisch/verträumt, keine Spott-Pointen auf Einzelne. Konkret und bildhaft statt Floskeln; REIM ist das Ziel (AABB oder ABAB), kein Reim-Füllwort ohne Sinn; Zeilen 6-10 Silben, ähnliche Länge innerhalb einer Strophe. Zahlen und Klassenbezeichnung im gesungenen Text ausgeschrieben ({klasse_gesprochen or 'Klasse'}), keine Ziffern. Drei Strophen à 4-6 Zeilen, Refrain 2-4 kurze, einprägsame Zeilen mit Klassennamen als Hook-Anker, Bridge 2-4 Zeilen, insgesamt 220-320 Wörter. Chorus bei jedem Vorkommen wörtlich identisch ausgeschrieben.
Struktur: [Intro], [Verse 1], [Chorus], [Verse 2], [Chorus], [Verse 3], [Bridge], [Chorus], [Outro]. Jeder Struktur-Tag auf EIGENER Zeile. Bei Verse/Chorus/Bridge/Outro hängst du ' | ' und eine kurze englische Vortragsanweisung (2-4 Wörter) an, z. B. '[Chorus | group vocals, shout-along]'. [Intro] ohne Zusatz. Keine Genre-/Tempo-/Instrumentenangaben im Lyrics-Feld.

STYLE-FELD: Suno-Style-Tags auf Englisch, kommagetrennt, MAX 250 Zeichen, wichtigste Tags zuerst (Genre-Mix, Stimmung, Instrumente, Gesangsstil, Produktion), genau EIN BPM-Wert (z. B. '128bpm'), keine Künstlernamen, keine Songtitel, keine Sätze, keine widersprüchlichen Tags. {'Pflicht: ein Sprach-Tag wie vocals in German.' if sprache == 'de' else ''} Ganz am Ende 3-5 kurze rein visuelle Szene-Tags für das Cover (z. B. snowy classroom, fairy lights, warm golden light, winter window).
EXCLUDE: 3-5 kurze Tags für Sunos Exclude-Feld, die den Sound vor ungewollten Richtungen schützen. Bei Deutsch ohne ausdrücklichen Schlager-Wunsch IMMER: 'schlager, yodel, accordion, oompah, folk' (yodel nur weglassen, wenn die Klasse Jodeln wünscht — dann nur 'schlager, accordion, oompah'). Bei harten Stilen zusätzlich 'christmas carol, choir'; leer nur, wenn wirklich nichts nötig.

Antworte NUR mit reinem JSON (kein Markdown):
{{
  "title": "humorvoller, aber NEUTRALER Songtitel mit passenden Emojis, enthält die Klassenbezeichnung ({klasse or 'Klasse'}) in Ziffernschreibweise. WICHTIG: KEIN einziges der Pflichtwörter im Titel (die Zuruf-Wörter können albern, zweideutig oder heikel sein), nichts Anzügliches, keine Anspielung auf Alkohol/Drogen/Einzelpersonen — der Titel steht später offen auf dem Bildschirm und muss für jede Klasse und Elternschaft tragbar sein; Witz aus Weihnachten/Schule/Klassengemeinschaft/Musikstil",
  "lyrics": "vollständiger Liedtext mit Struktur-Tags",
  "style": "Style-Tags",
  "exclude": "Exclude-Tags",
  "ausgelassen": ["unpassende Pflichtwörter, sonst leere Liste"]
}}"""
                claude_bin = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
                self.send_response(200)
                self._cors_headers()
                self.end_headers()

                def _wk(payload):
                    try:
                        self.wfile.write(payload); self.wfile.flush(); return True
                    except (BrokenPipeError, ConnectionResetError):
                        return False

                def _claude_json(_prompt, _model, _limit):
                    pr = subprocess.Popen([claude_bin, "-p", "--model", _model, "--output-format", "json", "--safe-mode", _prompt],
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                          stdin=subprocess.DEVNULL, cwd=os.path.expanduser("~"))
                    t0 = _tk.time()
                    while pr.poll() is None:
                        if _tk.time() - t0 > _limit:
                            pr.kill(); return None, f"Zeitlimit ({_limit}s) überschritten"
                        if not _wk(b" "):
                            pr.kill(); return None, "Verbindung getrennt"
                        _tk.sleep(5)
                    so, se = pr.communicate()
                    if pr.returncode != 0:
                        return None, (se or "claude Fehler")[:300]
                    try:
                        raw = json.loads(so).get("result", "").strip()
                        if raw.startswith("```"):
                            raw = "\n".join(raw.split("\n")[1:])
                        if raw.endswith("```"):
                            raw = raw.rsplit("```", 1)[0]
                        i0 = raw.find("{")
                        obj, _ = json.JSONDecoder().raw_decode(raw.strip(), raw.strip().find("{"))
                        return obj, None
                    except Exception as e:
                        return None, f"Antwort nicht lesbar: {e}"

                model = "haiku" if schnell else "sonnet"
                song, err = _claude_json(prompt, model, 300)
                if err or not isinstance(song, dict):
                    _wk(json.dumps({"error": err or "keine Antwort"}).encode()); return
                ausgel = [a for a in (song.get("ausgelassen") or []) if isinstance(a, str)]
                def _fehlend(txt):
                    low = txt.lower()
                    return [w for w in woerter if w.lower() not in low and w not in ausgel]
                fehlend = _fehlend(song.get("lyrics", ""))
                if fehlend:
                    rp = ("Hier ist ein Songtext. Baue diese Wörter WÖRTLICH (exakt so geschrieben) natürlich und witzig in den "
                          "gesungenen Text ein: " + ", ".join(fehlend) + ". Sonst den Text so wenig wie möglich ändern; Reim, "
                          "Silbenzahl, Struktur-Tags und identische Chorus-Wiederholungen beibehalten. Antworte NUR mit JSON "
                          "{\"lyrics\": \"...\"}.\n\n" + song.get("lyrics", ""))
                    fix, err2 = _claude_json(rp, "sonnet" if not schnell else "haiku", 180)
                    if isinstance(fix, dict) and fix.get("lyrics"):
                        song["lyrics"] = fix["lyrics"]
                        fehlend = _fehlend(song["lyrics"])
                _tl = (song.get("title") or "").lower()
                if woerter and any(w.lower() in _tl for w in woerter):
                    tp = ("Schreibe einen humorvollen, aber NEUTRALEN Songtitel mit Emojis für eine weihnachtliche Klassenhymne der Klasse "
                          + (klasse or "unserer Klasse") + " (Ziffernschreibweise der Klasse im Titel). Der Titel darf KEINES dieser Wörter enthalten: "
                          + ", ".join(woerter) + ". Nichts Anzügliches, keine Anspielung auf Alkohol/Drogen/Einzelpersonen. Witz aus Weihnachten/Schule/Klassengemeinschaft"
                          + (" oder dem Musikstil: " + wuensche if wuensche else "") + ". Antworte NUR mit JSON {\"title\": \"...\"}.")
                    tfix, _e3 = _claude_json(tp, "haiku", 90)
                    if isinstance(tfix, dict) and tfix.get("title") and not any(w.lower() in tfix["title"].lower() for w in woerter):
                        song["title"] = tfix["title"]
                if sprache == "de" and song.get("style") and not any(m in song["style"].lower() for m in ("in german", "german vocals", "german lyrics")):
                    song["style"] = song["style"].rstrip(", ") + ", vocals in German"
                song["fehlend"] = fehlend
                song["ausgelassen"] = ausgel
                song["enthalten"] = [w for w in woerter if w not in fehlend and w not in ausgel]
                song["modell"] = model
                _wk(json.dumps(song, ensure_ascii=False).encode())

            elif self.path == "/api/suno/style-suggest":
                # Stil-Hinweis per KI vorschlagen — Chris will die Stärke des Style-Prompts
                # nicht selbst formulieren müssen, nur Thema + Zielaltersgruppe angeben.
                kontext_s = body.get("kontext", "").strip()
                sprache_s = body.get("sprache", "de")
                altersklasse = body.get("altersklasse", "breit")
                alter_label = {"12-16": "12–16 Jahre", "17-19": "17–19 Jahre",
                                "20-24": "20–24 Jahre"}.get(altersklasse, "breites, gemischtes Publikum")
                # Altersklassen-eigenes Genre-Menü statt einer für alle Altersklassen IDENTISCHEN Liste —
                # sonst konvergiert der Suno-Output trotz unterschiedlichem Label auf denselben Sound
                # (Chris-Feedback 11.08.2026: "klingt immer gleich, egal was ich einstelle").
                de_genre_menu = {
                    "12-16": "Hyperpop-Elemente, Phonk/Drift-Phonk-Groove, schneller Drill/Trap-Beat, "
                             "glitchige/verzerrte Produktion, TikTok-Dance-Energie — schnell, kantig, laut",
                    "17-19": "Deutschrap-Hybrid (gerappte Strophen + gesungener Hook), Melodic Rap mit "
                             "Autotune, Afrobeats-getunter Trap",
                    "20-24": "Amapiano/Afro-House, Deep-House-Groove, R&B-Pop-Crossover, "
                             "gepflegter Dance-Floor-Sound statt Rap-Fokus",
                }.get(altersklasse, "Deutschrap-Hybrid, Reggae/Dancehall, Afrobeats/Amapiano, Dance/House-Groove")
                de_rule = (
                    f"WICHTIG für deutschen Gesang: Ein klassischer gesungener Pop-Singalong-Refrain kippt auf "
                    f"Deutsch schnell ins Schlagerhafte. Wähle für GENAU diese Altersgruppe aus DIESEM Menü "
                    f"(nicht aus anderen Altersklassen mischen): {de_genre_menu}."
                ) if sprache_s == "de" else ""
                style_instr = (
                    f"Du bist ein erfahrener Musikproduzent. Schreibe EINEN kurzen, knackigen Stil-Hinweis "
                    f"(2-4 Sätze, kein Roman) für einen Song bei Suno.ai — für die Feel-Good-Marke 'bollawave'.\n"
                    f"Thema/Anlass: {kontext_s or 'Feel-Good Pop-Song'}\n"
                    f"Sprache: {'Deutsch' if sprache_s == 'de' else 'Englisch'}\n"
                    f"Zielgruppe: {alter_label} — der Song muss für GENAU diese Altersgruppe klares Hitpotential "
                    f"haben (Sound-Ästhetik und Produktion, die diese Generation gerade hört).\n"
                    f"{de_rule}\n"
                    f"Beschreibe: Genre, Haupt-Instrumente/Produktion, Tempo-Gefühl (grobe BPM-Range), "
                    f"Gesangsstil, Energie/Stimmung.\n"
                    f"WICHTIG für Abwechslung: Nutze eigene, zur Altersgruppe passende Stimmungs-/Produktionswörter — "
                    f"NICHT bei jedem Vorschlag dieselben Adjektive wie 'warm', 'eingängig' oder 'Augenzwinkern' "
                    f"wiederholen, das lässt am Ende jeden Song gleich klingen. Optimistisch/positiv soll es trotzdem bleiben.\n"
                    f"STRIKT VERBOTEN: Künstlernamen, Bandnamen oder Songtitel als Referenz nennen (werden von "
                    f"Suno gefiltert). Nur beschreibende Begriffe.\n"
                    f"Antworte NUR mit dem Stil-Hinweis-Text, sonst nichts.")
                import subprocess as _sp_style, shutil as _sh_style
                claude_bin_s = _sh_style.which("claude") or os.path.expanduser("~/.local/bin/claude")
                try:
                    r_s = _sp_style.run(
                        [claude_bin_s, "-p", "--model", "sonnet", "--output-format", "json",
                         "--safe-mode", style_instr],
                        capture_output=True, text=True, timeout=60, cwd=os.path.expanduser("~"))
                    style_hint_out = json.loads(r_s.stdout).get("result", "").strip() if r_s.returncode == 0 else ""
                except Exception:
                    style_hint_out = ""
                if not style_hint_out:
                    self._send_json({"error": "Stil-Vorschlag fehlgeschlagen (Claude-Aufruf)"}, status=500); return
                self._send_json({"ok": True, "style_hint": style_hint_out})

            elif self.path == "/api/suno/token":
                token = body.get("token", "").strip()
                if not token:
                    self._send_json({"error": "Kein Token"}, status=400); return
                self._send_json(_suno_token_save(token))
            elif self.path == "/api/suno/download-cover":
                # Direktweg: MP3 finden + EIN Cover erzeugen (ohne 3er-Auswahl).
                title = body.get("title", "").strip()
                cover_engine = body.get("engine", "mai")
                if not title:
                    self._send_json({"error": "Kein Titel angegeben"}, status=400); return
                r = self._suno_fetch_assets(title, cover_engine)
                self._send_json(r, status=200 if r.get("ok") else 500)

            elif self.path == "/api/suno/cover-prompt":
                # EINEN Bild-Prompt aus Titel(+Lyrics) vorschlagen — kostenlos (claude), KEIN Bild.
                # Der Prompt geht ins Frontend-Textfeld und wird dort von Chris frei bearbeitet.
                title  = body.get("title", "").strip()
                lyrics = body.get("lyrics", "")
                if not title:
                    self._send_json({"error": "Kein Titel angegeben"}, status=400); return
                try:
                    _cs = _suno_cover_concepts(title, lyrics, n=1)
                    _prompt = (_cs[0] if _cs else "").strip()
                except Exception as e:
                    self._send_json({"error": f"Prompt-Vorschlag fehlgeschlagen: {e}"}, status=500); return
                self._send_json({"ok": True, "prompt": _prompt})

            elif self.path == "/api/suno/cover-render":
                # EIN Cover-Bild aus dem (ggf. editierten) Prompt rendern und direkt als
                # <Titel>_cover.jpg setzen. engine: 'cloudflare-flux' (gratis, Standard) | 'mai' (~10 ct).
                import base64 as _b64r, io as _ior
                from PIL import Image as _PIr
                title  = body.get("title", "").strip()
                _prompt = (body.get("prompt", "") or "").strip()
                engine = body.get("engine", "cloudflare-flux")
                if engine not in ("cloudflare-flux", "mai"):
                    engine = "cloudflare-flux"
                if not title:
                    self._send_json({"error": "Kein Titel angegeben"}, status=400); return
                if not _prompt:
                    self._send_json({"error": "Kein Prompt angegeben — erst einen Vorschlag holen oder selbst eintippen."}, status=400); return
                _safe = "".join(c for c in title if c.isalnum() or c in " _-").strip()
                SUNO_DISTROKID_DIR.mkdir(parents=True, exist_ok=True)
                _img_prompt = _prompt.rstrip(". ") + "." + _COVER_NO_TEXT
                try:
                    _b, _note = _suno_render_cover_bytes(_img_prompt, engine)
                except Exception as e:
                    self._send_json({"error": f"Bild fehlgeschlagen: {e}"}, status=500); return
                _dest = SUNO_DISTROKID_DIR / f"{_safe}_cover.jpg"
                _suno_save_cover_jpg(_b, _dest)
                try:
                    _dk = Path("/mnt/d/OneDrive/Desktop/DistroKid"); _dk.mkdir(parents=True, exist_ok=True)
                    import shutil as _shr
                    _shr.copy2(str(_dest), str(_dk / f"{_safe}_cover.jpg"))
                    for _k in range(1, 5):
                        (_dk / f"{_safe}_cover_{_k}.jpg").unlink(missing_ok=True)
                except Exception:
                    pass
                try:
                    _im = _PIr.open(str(_dest)); _im.thumbnail((512, 512))
                    _bf = _ior.BytesIO(); _im.convert("RGB").save(_bf, "JPEG", quality=82)
                    _prev = "data:image/jpeg;base64," + _b64r.b64encode(_bf.getvalue()).decode()
                except Exception:
                    _prev = ""
                self._send_json({"ok": True, "engine": engine, "note": _note,
                                 "cost": (MAI_IMG_PREIS if engine == "mai" else 0.0),
                                 "preview": _prev})

            elif self.path == "/api/suno/cover-wish":
                # Chris beschreibt auf DEUTSCH, was aufs Cover soll (Feld "wish") oder was am
                # bisherigen Bild anders sein soll (Feld "wish" + "prev_prompt"). Der Server baut
                # daraus den englischen FLUX-Prompt UND rendert in einem Schritt und setzt direkt
                # <Titel>_cover.jpg. engine: 'cloudflare-flux' (gratis, Standard) | 'mai' (~10 ct).
                import base64 as _b64w, io as _iow
                from PIL import Image as _PIw
                title  = body.get("title", "").strip()
                wish   = (body.get("wish", "") or "").strip()
                lyrics = body.get("lyrics", "")
                prev   = (body.get("prev_prompt", "") or "").strip()
                engine = body.get("engine", "cloudflare-flux")
                if engine not in ("cloudflare-flux", "mai"):
                    engine = "cloudflare-flux"
                if not title:
                    self._send_json({"error": "Kein Titel angegeben"}, status=400); return
                if not wish:
                    self._send_json({"error": "Bitte auf Deutsch beschreiben, was aufs Cover soll."}, status=400); return
                try:
                    _eng_prompt = _suno_cover_prompt_from_wish(title, lyrics, wish, prev)
                except Exception as e:
                    self._send_json({"error": f"Prompt-Bau fehlgeschlagen: {e}"}, status=500); return
                if not _eng_prompt:
                    self._send_json({"error": "Konnte keinen Bild-Prompt bauen — Wunsch bitte anders formulieren."}, status=500); return
                if not body.get("render", True):
                    # Nur die deutsche Änderung in den EN-Prompt einbauen, KEIN Bild rendern.
                    self._send_json({"ok": True, "prompt": _eng_prompt}); return
                _safe = "".join(c for c in title if c.isalnum() or c in " _-").strip()
                SUNO_DISTROKID_DIR.mkdir(parents=True, exist_ok=True)
                _img_prompt = _eng_prompt.rstrip(". ") + "." + _COVER_NO_TEXT
                try:
                    _b, _note = _suno_render_cover_bytes(_img_prompt, engine)
                except Exception as e:
                    self._send_json({"error": f"Bild fehlgeschlagen: {e}"}, status=500); return
                _dest = SUNO_DISTROKID_DIR / f"{_safe}_cover.jpg"
                _suno_save_cover_jpg(_b, _dest)
                try:
                    _dk = Path("/mnt/d/OneDrive/Desktop/DistroKid"); _dk.mkdir(parents=True, exist_ok=True)
                    import shutil as _shw
                    _shw.copy2(str(_dest), str(_dk / f"{_safe}_cover.jpg"))
                    for _k in range(1, 5):
                        (_dk / f"{_safe}_cover_{_k}.jpg").unlink(missing_ok=True)
                except Exception:
                    pass
                try:
                    _im = _PIw.open(str(_dest)); _im.thumbnail((512, 512))
                    _bf = _iow.BytesIO(); _im.convert("RGB").save(_bf, "JPEG", quality=82)
                    _prev_img = "data:image/jpeg;base64," + _b64w.b64encode(_bf.getvalue()).decode()
                except Exception:
                    _prev_img = ""
                self._send_json({"ok": True, "engine": engine, "note": _note,
                                 "cost": (MAI_IMG_PREIS if engine == "mai" else 0.0),
                                 "prompt": _eng_prompt, "preview": _prev_img})

            elif self.path in ("/api/suno/covers", "/api/suno/cover-extra"):
                # /covers      → 3 Vorschläge, Standard-Engine Pollinations (gratis)
                # /cover-extra → 1 weiterer Vorschlag (Slot 4), Engine MAI 2.5 (~€0,10)
                import base64 as _b64c, io as _ioc
                from PIL import Image as _PIc
                _extra = self.path.endswith("cover-extra")
                title  = body.get("title", "").strip()
                lyrics = body.get("lyrics", "")
                engine = body.get("engine", "mai" if _extra else "pollinations")
                print(f"[cover-debug] {self.path} title={title!r} lyrics_len={len(lyrics)} lyrics_preview={lyrics[:60]!r}", flush=True)
                if not title:
                    self._send_json({"error": "Kein Titel angegeben"}, status=400); return
                _safe = "".join(c for c in title if c.isalnum() or c in " _-").strip()
                SUNO_DISTROKID_DIR.mkdir(parents=True, exist_ok=True)
                _cnt = 1 if _extra else 3
                _base = 3 if _extra else 0
                concepts = _suno_cover_concepts(title, lyrics, n=_cnt)
                # Pollinations schafft aktuell keine 3 Bilder am Stück (hartes IP-Rate-Limit).
                # Für die 3 Vorschläge: 1× Pollinations (gratis) + 2× Gemini 2.5 Flash Image
                # (schnell, zuverlässig, vom Gemini-Gratisguthaben gedeckt). „+1 mit MAI" bleibt Premium.
                if _extra:
                    _engs = [engine]
                elif engine == "pollinations":
                    _engs = ["pollinations", "gemini", "gemini"]
                else:
                    _engs = [engine] * _cnt
                def _one_cover(_i):
                    _slot = _base + _i + 1
                    _e = _engs[_i]
                    try:
                        _b, _n = _suno_render_cover_bytes(_suno_cover_prompt(concepts[_i]), _e)
                    except Exception:
                        _alt = "gemini" if _e != "gemini" else "pollinations"
                        _b, _n = _suno_render_cover_bytes(_suno_cover_prompt(concepts[_i]), _alt)
                    _p = SUNO_DISTROKID_DIR / f"{_safe}_cover_{_slot}.jpg"
                    _suno_save_cover_jpg(_b, _p)
                    try:
                        _dk_dir = Path("/mnt/d/OneDrive/Desktop/DistroKid")
                        _dk_dir.mkdir(parents=True, exist_ok=True)
                        import shutil as _shpc
                        _shpc.copy2(str(_p), str(_dk_dir / f"{_safe}_cover_{_slot}.jpg"))
                    except Exception:
                        pass
                    _im = _PIc.open(str(_p)); _im.thumbnail((512, 512))
                    _buf = _ioc.BytesIO(); _im.convert("RGB").save(_buf, "JPEG", quality=80)
                    return {"n": _slot, "concept": concepts[_i][:120],
                            "preview": "data:image/jpeg;base64," + _b64c.b64encode(_buf.getvalue()).decode()}
                # Parallel + ein Versuch pro Bild: liefert in ~15-25 s. Wenn Pollinations
                # gerade rate-limitet, kommen halt 1-2 Cover + Hinweis — Rest per „+1 mit MAI".
                covers, errs = [], []
                from concurrent.futures import ThreadPoolExecutor as _TPE
                with _TPE(max_workers=max(1, _cnt)) as _ex:
                    _futs = {_ex.submit(_one_cover, _i): _base + _i + 1 for _i in range(_cnt)}
                    for _f, _slot in _futs.items():
                        try:
                            covers.append(_f.result())
                        except Exception as e:
                            errs.append(f"Bild {_slot}: {e}")
                covers.sort(key=lambda c: c["n"])
                if not covers:
                    self._send_json({"error": "Cover fehlgeschlagen: " + " | ".join(errs)}, status=500); return
                self._send_json({"ok": True, "engine": engine, "covers": covers, "warnings": errs})

            elif self.path == "/api/suno/pick-cover":
                # Gewähltes Cover -> <Titel>_cover.jpg. Die Kandidaten 1..4 bleiben LIEGEN,
                # damit man beliebig oft umwählen kann; sie werden erst beim Veröffentlichen
                # (oder beim nächsten „3 Vorschläge") entfernt.
                title = body.get("title", "").strip()
                n = int(body.get("n", 0) or 0)
                _safe = "".join(c for c in title if c.isalnum() or c in " _-").strip()
                _src = SUNO_DISTROKID_DIR / f"{_safe}_cover_{n}.jpg"
                if not _src.exists():
                    self._send_json({"error": f"Vorschlag {n} nicht gefunden — bitte die 3 Cover-Vorschlaege neu erzeugen."}, status=400); return
                import shutil as _shp
                _shp.copy2(str(_src), str(SUNO_DISTROKID_DIR / f"{_safe}_cover.jpg"))
                # Spiegel-Kopie in den Desktop-Arbeitsordner (Chris will WAV+MP3+JPG an einem Ort sehen).
                try:
                    _dk_dir = Path("/mnt/d/OneDrive/Desktop/DistroKid")
                    _dk_dir.mkdir(parents=True, exist_ok=True)
                    _shp.copy2(str(_src), str(_dk_dir / f"{_safe}_cover.jpg"))
                    # Die nummerierten Kandidaten waren nur zur Auswahl auch am Desktop sichtbar
                    # (s.o. bei /covers) - nach der Wahl raeumen wir die dort weg, damit nur noch
                    # das eine finale Cover neben MP3/WAV liegt. In Suno_DistroKid bleiben sie,
                    # falls Chris doch nochmal umwaehlen will.
                    for _k in range(1, 5):
                        (_dk_dir / f"{_safe}_cover_{_k}.jpg").unlink(missing_ok=True)
                except Exception:
                    pass
                self._send_json({"ok": True, "cover": str(SUNO_DISTROKID_DIR / f"{_safe}_cover.jpg")})

            elif self.path == "/api/suno/publish":
                # „Veröffentlichen"-Knopf: verkettet die KOMPLETTE DistroKid-Vorbereitung.
                #   (optional MP3+Cover frisch aus Suno holen) → Desktop aufräumen →
                #   Staging-Ordner mit MP3/Cover/Lyrics/Checkliste + Social-Paket (Video+Captions).
                import subprocess as _sp_pub, tempfile as _tmp_pub
                title   = body.get("title", "").strip()
                sprache = body.get("sprache", "de")
                genre   = body.get("genre", "Pop").strip() or "Pop"
                lyrics  = body.get("lyrics", "")
                engine  = body.get("engine", "mai")
                if not title:
                    self._send_json({"error": "Kein Titel angegeben"}, status=400); return
                warnings = []
                _safe = "".join(c for c in title if c.isalnum() or c in " _-").strip()
                # 1) MP3 auflösen (aus manuell abgelegter Datei) — Cover wird hier NICHT erzeugt.
                fr = self._suno_fetch_assets(title, engine, want_cover=False)
                if not fr.get("ok"):
                    self._send_json({"error": fr.get("error")}, status=500); return
                # 2) Cover muss schon ausgewählt sein (über „🎨 3 Cover-Vorschläge").
                if not (SUNO_DISTROKID_DIR / f"{_safe}_cover.jpg").exists():
                    self._send_json({"error": "Noch kein Cover ausgewaehlt. Erst den Knopf fuer die 3 Cover-Vorschlaege "
                                              "druecken und einen Vorschlag anklicken, dann nochmal auf 'Fuer DistroKid "
                                              "vorbereiten'."}, status=400); return
                # Kandidaten-Cover jetzt entfernen — sonst greift find_asset() im Orchestrator
                # evtl. „<Titel>_cover_2.jpg" statt des gewaehlten „<Titel>_cover.jpg".
                for _k in (1, 2, 3, 4):
                    try: (SUNO_DISTROKID_DIR / f"{_safe}_cover_{_k}.jpg").unlink(missing_ok=True)
                    except Exception: pass
                # 2) Lyrics in Temp-Datei (für den Orchestrator + Lyrics-Scan)
                lyr_file = ""
                if lyrics.strip():
                    tf = _tmp_pub.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
                    tf.write(lyrics); tf.close(); lyr_file = tf.name
                # 3) Orchestrator: aufräumen + Staging + Social-Paket
                _pub = os.path.join(WORKSPACE, "scripts", "distrokid_publish.py")
                cmd = [sys.executable, _pub, title, "--sprache", sprache, "--genre", genre]
                if lyr_file:
                    cmd += ["--lyrics-file", lyr_file]
                try:
                    pr = _sp_pub.run(cmd, capture_output=True, text=True, timeout=600)
                finally:
                    if lyr_file:
                        try: os.unlink(lyr_file)
                        except Exception: pass
                result = {"ok": False, "warnings": warnings, "raw": (pr.stdout or "")[-400:]}
                for line in (pr.stdout or "").splitlines():
                    if line.startswith("__RESULT__ "):
                        try:
                            parsed = json.loads(line[len("__RESULT__ "):])
                            parsed["warnings"] = warnings + parsed.get("warnings", [])
                            result = parsed
                        except Exception:
                            pass
                self._send_json(result, status=200 if result.get("ok") else 500)

            elif self.path == "/api/kiforum/respond":
                import subprocess as _sp2, uuid as _uuid3, base64 as _b64
                thesis = body.get("thesis", "").strip()
                text_prompt = f"""Du bist Bolla, ein meinungsstarker KI-Assistent. Chris hat folgende These aufgestellt:

"{thesis}"

Bewerte diese These kurz und knackig:
- Nimm klar Stellung (dafür oder dagegen oder differenziert)
- Max. 3 Sätze, direkt und provokativ
- Extrahiere 3-5 Schlüsselbegriffe aus deiner Antwort
- Formuliere ein kurzes "Aber..."-Gegenargument (1 Satz) — auch wenn du zustimmst
- Schluss: ein detaillierter englischer Bildprompt fuer ein Diffusionsmodell (FLUX-Stil) der die Kernaussage stark visualisiert.
  Regeln fuer den Bildprompt: konkretes visuelles Hauptmotiv statt Abstraktion (z.B. nicht "AI" sondern eine
  konkrete Darstellung davon), Szene + Handlung + Umgebung + Licht, Stil-Schlagworte am Ende, KEINE
  Textelemente/Schilder/Beschriftungen verlangen (das Modell kann keinen lesbaren Text rendern), 2-3 Saetze.

Antworte NUR als reines JSON:
{{"title": "Kurze Reaktion (max 6 Wörter)", "content": "Deine Bewertung in 2-3 Sätzen.", "emoji": "Emoji", "keywords": ["Begriff1", "Begriff2", "Begriff3"], "aber": "Aber: ein prägnanter Gegenpunkt in einem Satz.", "img_prompt": "[concrete scene directly visualizing the argument: specific subject, action, environment, lighting], photorealistic, cinematic, detailed — no text or signage"}}"""
                result = _sp2.run(
                    [CLAUDE_BIN, "-p", "--output-format", "json", text_prompt],
                    capture_output=True, text=True, timeout=60, cwd=os.path.expanduser("~")
                )
                if result.returncode != 0:
                    self._send_json({"error": result.stderr[:200]}, status=500); return
                raw = json.loads(result.stdout).get("result", "").strip()
                if "```" in raw:
                    raw = raw.split("```")[1]
                    if raw.startswith("json"): raw = raw[4:]
                raw = raw.strip()
                idx = raw.find('{')
                if idx < 0:
                    self._send_json({"error": "Kein JSON"}, status=500); return
                resp, _ = json.JSONDecoder().raw_decode(raw, idx)

                KIFORUM_FILE = Path(os.path.join(WORKSPACE, "data/kiforum.json"))
                posts = json.loads(KIFORUM_FILE.read_text()) if KIFORUM_FILE.exists() else []
                post_id = str(_uuid3.uuid4())
                img_file = None

                post = {
                    "id": post_id,
                    "type": "bolla",
                    "replyTo": thesis[:120],
                    "timestamp": datetime.now().isoformat(),
                    "title": resp.get("title", "Bollas Reaktion"),
                    "content": resp.get("content", ""),
                    "emoji": resp.get("emoji", "🐾"),
                    "keywords": resp.get("keywords", []),
                    "aber": resp.get("aber", ""),
                    "img_prompt": resp.get("img_prompt", ""),
                    "img": img_file,
                }
                posts.insert(0, post)
                KIFORUM_FILE.write_text(json.dumps(posts, ensure_ascii=False, indent=2))
                # chris_keywords: Bollas Keywords auch für Chris-These verwenden
                self._send_json({**post, "chris_keywords": resp.get("keywords", [])})

            elif self.path == "/api/kiforum/add":
                KIFORUM_FILE = Path(os.path.join(WORKSPACE, "data/kiforum.json"))
                posts = json.loads(KIFORUM_FILE.read_text()) if KIFORUM_FILE.exists() else []
                import uuid as _uuid
                post = {
                    "id": str(_uuid.uuid4()),
                    "type": body.get("type", "user"),
                    "timestamp": datetime.now().isoformat(),
                    "title": body.get("title", ""),
                    "content": body.get("content", ""),
                    "emoji": body.get("emoji", "👤"),
                }
                posts.insert(0, post)
                KIFORUM_FILE.write_text(json.dumps(posts, ensure_ascii=False, indent=2))
                self._send_json(post)

            elif self.path == "/api/kiforum/delete":
                KIFORUM_FILE = Path(os.path.join(WORKSPACE, "data/kiforum.json"))
                posts = json.loads(KIFORUM_FILE.read_text()) if KIFORUM_FILE.exists() else []
                post_id = body.get("id", "")
                posts = [p for p in posts if p.get("id") != post_id]
                KIFORUM_FILE.write_text(json.dumps(posts, ensure_ascii=False, indent=2))
                self._send_json({"ok": True})

            elif self.path == "/api/kiforum/clear":
                KIFORUM_FILE = Path(os.path.join(WORKSPACE, "data/kiforum.json"))
                KIFORUM_FILE.write_text("[]")
                self._send_json({"ok": True})

            elif self.path == "/api/kiforum/publish":
                import uuid as _uuid_pub

                job_id = str(_uuid_pub.uuid4())
                _KIF_PUBLISH_JOBS[job_id] = {"stage": "archiving", "pct": 5, "done": False, "error": None, "title": None}
                t = threading.Thread(target=_kif_run_publish_job, args=(job_id,), daemon=True)
                t.start()
                self._send_json({"job": job_id})

            elif self.path == "/api/kiforum/archive-delete":
                import uuid as _uuid_ad

                entry_id = body.get("id", "")
                if not entry_id:
                    self._send_json({"error": "id erforderlich"}, status=400); return
                job_id = str(_uuid_ad.uuid4())
                _KIF_PUBLISH_JOBS[job_id] = {"stage": "archiving", "pct": 5, "done": False, "error": None, "title": None}
                t = threading.Thread(target=_kif_run_delete_job, args=(job_id, entry_id), daemon=True)
                t.start()
                self._send_json({"job": job_id})

            elif self.path == "/api/kiforum/img-embed":
                import urllib.request as _urllib, uuid as _uuid_e
                KIFORUM_FILE = Path(os.path.join(WORKSPACE, "data/kiforum.json"))
                post_id = body.get("id", "")
                img_url  = body.get("url", "")
                if not post_id or not img_url:
                    self._send_json({"error": "id und url erforderlich"}, status=400); return
                posts = json.loads(KIFORUM_FILE.read_text()) if KIFORUM_FILE.exists() else []
                post = next((p for p in posts if p.get("id") == post_id), None)
                if not post:
                    self._send_json({"error": "Post nicht gefunden"}, status=404); return
                fname = f"kif_img_{_uuid_e.uuid4()}.png"
                dest  = Path(os.path.join(WORKSPACE, "data", fname))
                req = _urllib.Request(img_url, headers={"User-Agent": "Mozilla/5.0"})
                with _urllib.urlopen(req, timeout=30) as resp:
                    dest.write_bytes(resp.read())
                post["img"] = fname
                KIFORUM_FILE.write_text(json.dumps(posts, ensure_ascii=False, indent=2))
                self._send_json({"ok": True, "img": fname})

            elif self.path == "/api/kiforum/generate-image":
                import base64 as _b64_kif, uuid as _uuid_kif
                KIFORUM_FILE = Path(os.path.join(WORKSPACE, "data/kiforum.json"))
                post_id = body.get("id", "")
                prompt  = (body.get("prompt") or "").strip()
                if not post_id or not prompt:
                    self._send_json({"error": "id und prompt erforderlich"}, status=400); return
                posts = json.loads(KIFORUM_FILE.read_text()) if KIFORUM_FILE.exists() else []
                post = next((p for p in posts if p.get("id") == post_id), None)
                if not post:
                    self._send_json({"error": "Post nicht gefunden"}, status=404); return
                img_b64, mime_or_err = cf_workers_ai_generate(prompt, 768, 768)
                if img_b64 is None:
                    self._send_json({"error": mime_or_err}, status=500); return
                fname = f"kif_img_{_uuid_kif.uuid4()}.png"
                Path(os.path.join(WORKSPACE, "data", fname)).write_bytes(_b64_kif.b64decode(img_b64))
                post["img"] = fname
                KIFORUM_FILE.write_text(json.dumps(posts, ensure_ascii=False, indent=2))
                self._send_json({"ok": True, "img": fname})

            elif self.path == "/api/kiforum/generate":
                import subprocess as _sp, uuid as _uuid2
                today = datetime.now().strftime("%d.%m.%Y")
                KIFORUM_FILE = Path(os.path.join(WORKSPACE, "data/kiforum.json"))
                posts = json.loads(KIFORUM_FILE.read_text()) if KIFORUM_FILE.exists() else []
                existing_titles = [p["title"] for p in posts if p.get("title")][:15]
                avoid_block = ""
                if existing_titles:
                    titles_str = "\n".join(f'- {t}' for t in existing_titles)
                    avoid_block = f"\nBereits behandelte Themen (NICHT wiederholen, auch inhaltlich nicht):\n{titles_str}\n"
                prompt = f"""Du bist Bolla, Chris Mandels KI-Assistent. Heute ist {today}.
Generiere ein spannendes, NEUES KI-Diskussionsthema für ein tägliches Forum.
Das Thema soll für einen technik-affinen, nicht-Entwickler interessant sein.
Provokativ, meinungsstark, zum Diskutieren einladend. Max. 3 Sätze Inhalt.
Schluss: ein detaillierter englischer Bildprompt fuer ein Diffusionsmodell (FLUX-Stil) der das Thema stark visualisiert.
Regeln fuer den Bildprompt: konkretes visuelles Hauptmotiv statt Abstraktion (z.B. nicht "AI" sondern eine konkrete
Darstellung davon), Szene + Handlung + Umgebung + Licht, Stil-Schlagworte am Ende, KEINE Textelemente/Schilder/
Beschriftungen verlangen (das Modell kann keinen lesbaren Text rendern), 2-3 Saetze.
{avoid_block}
Antworte NUR als reines JSON:
{{
  "title": "Kurzer prägnanter Titel (max 8 Wörter)",
  "content": "2-3 spannende Sätze zum Thema. Regt zum Nachdenken an.",
  "emoji": "Ein passendes Emoji",
  "keywords": ["Begriff1", "Begriff2", "Begriff3"],
  "img_prompt": "[specific scene that powerfully visualizes the topic: concrete subject, action, environment, lighting], photorealistic, cinematic, detailed — no text or signage"
}}"""
                claude_bin = CLAUDE_BIN
                result = _sp.run(
                    [claude_bin, "-p", "--output-format", "json", prompt],
                    capture_output=True, text=True, timeout=60,
                    cwd=os.path.expanduser("~")
                )
                if result.returncode != 0:
                    self._send_json({"error": result.stderr[:200]}, status=500); return
                raw = json.loads(result.stdout).get("result", "").strip()
                if "```" in raw:
                    raw = raw.split("```")[1]
                    if raw.startswith("json"): raw = raw[4:]
                raw = raw.strip()
                idx = raw.find('{')
                if idx < 0:
                    self._send_json({"error": "Kein JSON"}, status=500); return
                topic, _ = json.JSONDecoder().raw_decode(raw, idx)
                gen_img_file = None
                post_id_gen = str(_uuid2.uuid4())
                post = {
                    "id": post_id_gen,
                    "type": "bolla",
                    "timestamp": datetime.now().isoformat(),
                    "title": topic.get("title", "Tagesthema"),
                    "content": topic.get("content", ""),
                    "emoji": topic.get("emoji", "🐾"),
                    "keywords": topic.get("keywords", []),
                    "img_prompt": topic.get("img_prompt", ""),
                    "img": gen_img_file,
                }
                posts.insert(0, post)
                KIFORUM_FILE.write_text(json.dumps(posts, ensure_ascii=False, indent=2))
                self._send_json(post)

            elif self.path == "/api/kiforum/conclude":
                import subprocess as _sp5, uuid as _uuid5
                KIFORUM_FILE = Path(os.path.join(WORKSPACE, "data/kiforum.json"))
                posts = json.loads(KIFORUM_FILE.read_text()) if KIFORUM_FILE.exists() else []
                relevant = [p for p in reversed(posts) if p.get("type") in ("user","bolla") and not p.get("isConclusion")]
                lines = []
                for p in relevant:
                    who = "Chris" if p["type"] == "user" else "Bolla"
                    label = f"[{p.get('emoji','')} {p.get('title','')}] " if p.get("title") else ""
                    lines.append(f"{who}: {label}{p.get('content','')}")
                discussion = "\n\n".join(lines)
                prompt = f"""Du bist Bolla. Hier ist die bisherige Diskussion:\n\n{discussion}\n\nZiehe jetzt eine abschließende Schlussfolgerung:\n- Was war der Kern der Diskussion?\n- Zu welchem Ergebnis kommt man?\n- Dein persönliches Fazit (klar, direkt, meinungsstark)\n- Max. 4 Sätze gesamt\n\nAntworte NUR als reines JSON:\n{{"title": "Fazit: kurzer Satz", "content": "Deine Schlussfolgerung in max. 4 Sätzen.", "emoji": "🎯"}}"""
                result = _sp5.run(
                    [CLAUDE_BIN, "-p", "--output-format", "json", prompt],
                    capture_output=True, text=True, timeout=60, cwd=os.path.expanduser("~")
                )
                if result.returncode != 0:
                    self._send_json({"error": result.stderr[:200]}, status=500); return
                raw = json.loads(result.stdout).get("result", "").strip()
                if "```" in raw:
                    raw = raw.split("```")[1]
                    if raw.startswith("json"): raw = raw[4:]
                raw = raw.strip()
                idx = raw.find('{')
                if idx < 0:
                    self._send_json({"error": "Kein JSON"}, status=500); return
                resp, _ = json.JSONDecoder().raw_decode(raw, idx)
                post = {
                    "id": str(_uuid5.uuid4()),
                    "type": "conclusion",
                    "isConclusion": True,
                    "timestamp": datetime.now().isoformat(),
                    "title": resp.get("title", "Bollas Fazit"),
                    "content": resp.get("content", ""),
                    "emoji": resp.get("emoji", "🎯"),
                }
                posts.insert(0, post)
                KIFORUM_FILE.write_text(json.dumps(posts, ensure_ascii=False, indent=2))
                self._send_json(post)

            elif self.path == "/api/kiforum/word":
                from docx import Document as _DocxDoc
                from docx.shared import Pt as _Pt, RGBColor as _RGB, Inches as _Inches
                import uuid as _uuid6
                KIFORUM_FILE = Path(os.path.join(WORKSPACE, "data/kiforum.json"))
                posts = json.loads(KIFORUM_FILE.read_text()) if KIFORUM_FILE.exists() else []
                doc = _DocxDoc()
                for sec in doc.sections:
                    sec.left_margin = _Inches(1.1); sec.right_margin = _Inches(1.1)
                h = doc.add_heading("KI-Forum Diskussion", 0)
                h.runs[0].font.color.rgb = _RGB(0x1a,0x1a,0x2e)
                doc.add_paragraph(f"Exportiert: {datetime.now().strftime('%d.%m.%Y %H:%M')} · Bolla & Chris")
                doc.add_paragraph("")
                for p in reversed(posts):
                    t = p.get("type","")
                    if t == "user":
                        h2 = doc.add_heading(f"💬 Chris: {p.get('title','These')}", 2)
                        for r in h2.runs: r.font.color.rgb = _RGB(0xcc,0x77,0x00)
                    elif t == "bolla":
                        h2 = doc.add_heading(f"{p.get('emoji','🤖')} Bolla: {p.get('title','Reaktion')}", 2)
                        for r in h2.runs: r.font.color.rgb = _RGB(0x22,0x66,0xcc)
                    elif t == "conclusion":
                        h2 = doc.add_heading(f"{p.get('emoji','🎯')} Fazit: {p.get('title','')}", 2)
                        for r in h2.runs: r.font.color.rgb = _RGB(0x88,0x44,0x00)
                    else:
                        continue
                    para = doc.add_paragraph(p.get("content",""))
                    para.runs[0].font.size = _Pt(11) if para.runs else None
                    doc.add_paragraph("")
                fname = f"kif_diskussion_{_uuid6.uuid4().hex[:8]}.docx"
                fpath = Path(WORKSPACE) / "data" / fname
                doc.save(str(fpath))
                with open(fpath, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type","application/vnd.openxmlformats-officedocument.wordprocessingml.document")
                self.send_header("Content-Disposition",f'attachment; filename="{fname}"')
                self.send_header("Content-Length",str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            elif self.path == "/api/trip/plan":
                self._send_json(trip_plan(
                    body.get("ziel",""), body.get("startort",""),
                    body.get("tage",2), body.get("datum",""),
                    body.get("fahrzeug","Auto"), body.get("interessen",""),
                    body.get("sprache","de")
                ))
            elif self.path == "/api/trip/docx":
                trip_data = body.get("trip")
                if not trip_data:
                    self._send_json({"error":"trip fehlt"}, status=400); return
                docx_bytes = trip_generate_docx(trip_data, body.get("sprache","de"))
                title = (trip_data.get("title") or "Trip").replace("/","_")[:60]
                fname = title + ".docx"
                self.send_response(200)
                self.send_header("Content-Type","application/vnd.openxmlformats-officedocument.wordprocessingml.document")
                self.send_header("Content-Disposition",f'attachment; filename="{fname}"')
                self.send_header("Content-Length", str(len(docx_bytes)))
                self.end_headers()
                self.wfile.write(docx_bytes)
            elif self.path == "/api/reise/sightseeing-docx":
                teil = (body.get("teil") or "gesamt").strip()
                titel = body.get("titel") or "🧭 Sightseeing-Guide"
                subtitle = body.get("subtitle") or ""
                alle = _reise_stationen_full()
                if teil == "schwarzwald":
                    stationen = [s for s in alle if s["region"] == "Schwarzwald"]
                elif teil == "bodensee":
                    stationen = [s for s in alle if s["region"] != "Schwarzwald"]
                else:
                    stationen = alle
                docx_bytes = reise_sightseeing_docx(stationen, titel, subtitle)
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
                self.send_header("Content-Disposition", f'attachment; filename="Sightseeing-Guide-{teil}.docx"')
                self.send_header("Content-Length", str(len(docx_bytes)))
                self.end_headers()
                self.wfile.write(docx_bytes)
            elif self.path == "/api/amadeus/config":
                cid = body.get("client_id","").strip()
                sec = body.get("client_secret","").strip()
                if cid and sec:
                    self._send_json(amadeus_save_config(cid, sec))
                else:
                    self._send_json({"error":"client_id und client_secret erforderlich"}, status=400)
            else:
                self._send_json({"error": "not found"}, status=404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            tb = traceback.format_exc()
            print(f"POST Error: {tb}")
            try:
                self._send_json({"error": str(e)}, status=500)
            except Exception:
                pass

    def _handle_bolla_stream(self, body):
        msg = body.get("message", "").strip()
        if not msg and not body.get("image"):
            self._send_json({"error": "Keine Nachricht"}, status=400)
            return
        sid = body.get("session_id")
        img = body.get("image")

        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        try:
            for event in bolla_chat_stream(msg, sid, image_b64=img):
                line = json.dumps(event, ensure_ascii=False) + "\n"
                self.wfile.write(line.encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            try:
                err = json.dumps({"type": "error", "error": str(e)}) + "\n"
                self.wfile.write(err.encode())
                self.wfile.flush()
            except Exception:
                pass

    def _handle_tts(self, body):
        text = (body.get("text") or "").strip()
        if not text:
            self._send_json({"error": "Kein Text"}, status=400)
            return
        voice = body.get("voice") or "de-DE-SeraphinaMultilingualNeural"
        try:
            rate = int(body.get("rate", 0))
        except (TypeError, ValueError):
            rate = 0
        rate = max(-50, min(100, rate))

        # Text kürzen zur Sicherheit (Azure-Limit ist hoch, aber 2000 reicht für Sprachausgabe)
        if len(text) > 2000:
            text = text[:2000] + "..."

        audio, err = azure_tts(text, voice, rate)
        if err or not audio:
            self._send_json({"error": err or "TTS fehlgeschlagen"}, status=500)
            return
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Content-Length", str(len(audio)))
        self.end_headers()
        self.wfile.write(audio)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()


# ── Kurztrip-Planer ──────────────────────────────────────────────────────────

def trip_plan(ziel, startort, tage, datum, fahrzeug, interessen, sprache):
    if not ziel:
        return {"error": "Zielort fehlt"}
    import shutil, subprocess as _sp
    claude_bin = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
    tage = max(1, min(3, int(tage) if str(tage).isdigit() else 2))
    lang_inst = "in German" if sprache == "de" else "in English"
    interessen_inst = f"Interests: {interessen}" if interessen else ""
    datum_str = datum or datetime.now().strftime("%Y-%m-%d")
    color_guide = (
        'Colors by category: parking/start: "#6366f1", sightseeing/culture: "#f59e0b", '
        'viewpoint/nature: "#16a34a", break/cafe/restaurant: "#0ea5e9", museum: "#8b5cf6", '
        'end/return: "#ef4444"'
    )
    # E-Auto (VW ID.3): saison-abhängige Reichweite + Ladestopps in die Reisezeit einrechnen.
    ev_inst = ""
    fz_low = (fahrzeug or "").lower()
    if "id.3" in fz_low or "id3" in fz_low or "e-auto" in fz_low or "elektro" in fz_low:
        try:
            _month = int(datum_str[5:7])
        except Exception:
            _month = datetime.now().month
        _summer = 4 <= _month <= 9
        _range = 200 if _summer else 160
        _season = "summer" if _summer else "winter"
        ev_inst = f"""

ELECTRIC VEHICLE — CHARGING (CRITICAL for time/distance estimates):
- The vehicle is a VW ID.3. Plan with a realistic, buffered range of ~{_range} km per charge in {_season}.
- After roughly every {_range} km of driving, the car MUST stop ~30 minutes to charge.
- For any leg or total route longer than ~{_range} km, insert charging stop(s) of ~30 min each
  at sensible locations with fast chargers (color "#0ea5e9", kategorie "break", name e.g. "Ladestopp ...").
- ADD the charging time (~30 min per stop) to "gesamt_zeit" and to per-leg times, and mention the charging
  stops in the route. Real-world reference: ~720 km took ~9 h in summer, ~10 h in winter — be generous and
  round travel times UP rather than down. Make the estimates realistic for an EV, not for a combustion car."""
    prompt = f"""You are an expert travel guide. Create a detailed {tage}-day trip plan for {ziel}.
Starting point: {startort or 'not specified (assume typical travel hub)'}
Vehicle: {fahrzeug}
Date: {datum_str}
{interessen_inst}
Language for output: {lang_inst}

IMPORTANT RULES:
- Provide PRECISE GPS coordinates (WGS84 decimal degrees) for every stop. Verify accuracy.
- Create a logical walking/driving route that minimizes backtracking.
- For {tage} day(s): distribute stops evenly across days with a logical daily theme.
- Each stop: realistic walking/driving distance and time from previous stop.
- Include 1 parking/start stop, at least 1 café/break stop per day, end back at start.
- {color_guide}{ev_inst}

Return ONLY this exact JSON (no markdown, no extra text):
{{
  "title": "CityName — {tage}-Day Trip",
  "subtitle": "Vehicle · Date · N stops · ~X km total · ~Y hours with breaks",
  "tage": [
    {{
      "tag": 1,
      "label": "Day 1 — Theme (e.g. Old Town & Harbor)",
      "stops": [
        {{
          "nr": 1,
          "name": "Parking / Start Point",
          "lat": 00.0000,
          "lon": 00.0000,
          "color": "#6366f1",
          "dist": "Start",
          "zeit": "",
          "kurz": "Short description (10-15 words)",
          "detail": "Detailed description with practical tips (3-5 sentences)",
          "kategorie": "parking"
        }}
      ]
    }}
  ],
  "gesamt_km": "~X km",
  "gesamt_zeit": "~Y hours including breaks and museums"
}}"""

    try:
        res = _sp.run(
            [claude_bin, "-p", "--model", "sonnet", "--output-format", "json", prompt],
            capture_output=True, text=True, timeout=120, stdin=_sp.DEVNULL,
            cwd=os.path.expanduser("~")
        )
        if res.returncode != 0:
            return {"error": res.stderr[:300] or "Claude Fehler"}
        raw = json.loads(res.stdout).get("result", "").strip()
        if raw.startswith("```"): raw = "\n".join(raw.split("\n")[1:])
        if raw.endswith("```"): raw = raw.rsplit("```",1)[0]
        raw = raw.strip()
        idx = raw.find('{')
        if idx < 0: raise ValueError("Kein JSON")
        data, _ = json.JSONDecoder().raw_decode(raw, idx)
        return data
    except Exception as e:
        return {"error": str(e)}


def trip_generate_docx(trip_data, sprache="de"):
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor, Cm
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    from PIL import Image, ImageDraw, ImageFont
    import io, tempfile

    all_stops = [s for t in trip_data.get("tage", []) for s in t.get("stops", [])]

    def hex2rgb(h):
        h = h.lstrip('#')
        return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))

    def set_bg(cell, hex_color):
        tc = cell._tc; tcPr = tc.get_or_add_tcPr()
        shd = OxmlElement('w:shd')
        shd.set(qn('w:val'),'clear'); shd.set(qn('w:color'),'auto'); shd.set(qn('w:fill'), hex_color.lstrip('#'))
        tcPr.append(shd)

    def set_cell_text(cell, text, size=10, bold=False, color=None, italic=False,
                      space_before=2, space_after=2, align=WD_ALIGN_PARAGRAPH.LEFT):
        p = cell.paragraphs[0]
        p.paragraph_format.space_before = Pt(space_before)
        p.paragraph_format.space_after  = Pt(space_after)
        p.alignment = align
        run = p.runs[0] if p.runs else p.add_run(text)
        if p.runs: run.text = text
        run.font.size = Pt(size); run.font.bold = bold; run.font.italic = italic
        if color: run.font.color.rgb = color

    # Karte generieren
    map_path = None
    try:
        from staticmap import StaticMap, CircleMarker
        from staticmap.staticmap import _lon_to_x, _lat_to_y
        m = StaticMap(900, 700, url_template="https://tile.openstreetmap.org/{z}/{x}/{y}.png")
        for s in all_stops:
            m.add_marker(CircleMarker((s["lon"], s["lat"]), "#ffffff", 2))
        img = m.render(zoom=14)
        draw = ImageDraw.Draw(img)
        try:
            font_nr = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 17)
            font_sm = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 11)
            font_hd = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 12)
        except Exception:
            font_nr = font_sm = font_hd = ImageFont.load_default()
        for s in all_stops:
            tx = _lon_to_x(s["lon"], m.zoom); ty = _lat_to_y(s["lat"], m.zoom)
            px = m._x_to_px(tx); py = m._y_to_px(ty)
            rgb = hex2rgb(s.get("color","#6366f1")); r = 16
            draw.ellipse([px-r-2,py-r-2,px+r+2,py+r+2], fill=(10,10,10))
            draw.ellipse([px-r,py-r,px+r,py+r], fill=rgb)
            txt = str(s["nr"]); bb = draw.textbbox((0,0),txt,font=font_nr)
            draw.text((px-(bb[2]-bb[0])//2-bb[0], py-(bb[3]-bb[1])//2-bb[1]), txt, font=font_nr, fill="white")
        # Legende
        lx, ly = 8, 8; lh = 28 + len(all_stops)*20 + 6
        draw.rectangle([lx,ly,lx+250,ly+lh], fill=(255,255,255,220), outline=(160,160,160))
        draw.text((lx+7,ly+6), trip_data.get("title","RUNDGANG")[:30], font=font_hd, fill=(20,20,20))
        for i, s in enumerate(all_stops):
            ry = ly+26+i*20; rgb = hex2rgb(s.get("color","#6366f1")); r2=8
            draw.ellipse([lx+7,ry+2,lx+7+r2*2,ry+2+r2*2], fill=rgb)
            draw.text((lx+30,ry+3), s["name"][:32], font=font_sm, fill=(20,20,20))
        tf = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        img.save(tf.name, quality=92); map_path = tf.name
    except Exception as e:
        print(f"Karte fehlgeschlagen: {e}")

    doc = Document()
    for sec in doc.sections:
        sec.top_margin=Cm(1.5); sec.bottom_margin=Cm(1.5)
        sec.left_margin=Cm(1.8); sec.right_margin=Cm(1.8)

    t = doc.add_heading(trip_data.get("title","Reiseplan"), 0)
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    t.runs[0].font.size = Pt(20); t.runs[0].font.color.rgb = RGBColor(0x1e,0x40,0xaf)
    t.paragraph_format.space_before = Pt(0); t.paragraph_format.space_after = Pt(4)

    sub = doc.add_paragraph(trip_data.get("subtitle",""))
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub.runs[0].font.size = Pt(10); sub.runs[0].font.color.rgb = RGBColor(0x64,0x74,0x8b)
    sub.paragraph_format.space_after = Pt(8)

    if map_path:
        try:
            doc.add_picture(map_path, width=Inches(6.0))
            doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
            doc.paragraphs[-1].paragraph_format.space_after = Pt(8)
        except Exception: pass

    BLUE = RGBColor(0x1e,0x40,0xaf)
    COL_W = [Cm(0.8), Cm(5.0), Cm(2.6), Cm(8.8)]

    for tag in trip_data.get("tage", []):
        if len(trip_data.get("tage",[])) > 1:
            lbl = doc.add_paragraph(tag.get("label",""))
            lbl.runs[0].font.size = Pt(12); lbl.runs[0].font.bold = True
            lbl.runs[0].font.color.rgb = BLUE; lbl.paragraph_format.space_after = Pt(4)

        tbl = doc.add_table(rows=1, cols=4); tbl.style = 'Table Grid'
        tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        hdr = tbl.rows[0].cells
        for i,(txt,w) in enumerate(zip(["#","Station","Weg/Zeit","Highlight"],COL_W)):
            hdr[i].width=w
            set_cell_text(hdr[i],txt,size=10,bold=True,color=RGBColor(0xff,0xff,0xff),align=WD_ALIGN_PARAGRAPH.CENTER)
            set_bg(hdr[i],"1e40af")
        for si, s in enumerate(tag.get("stops",[])):
            dist_txt = s.get("dist","") if s.get("dist")=="Start" else (s.get("dist","") + (" / "+s.get("zeit","") if s.get("zeit") else ""))
            row = tbl.add_row().cells
            for j,w in enumerate(COL_W): row[j].width=w
            set_cell_text(row[0],str(s["nr"]),size=10,bold=True,align=WD_ALIGN_PARAGRAPH.CENTER)
            set_cell_text(row[1],s.get("name",""),size=10,bold=True)
            set_cell_text(row[2],dist_txt,size=9,color=RGBColor(0x44,0x55,0x6b),align=WD_ALIGN_PARAGRAPH.CENTER)
            set_cell_text(row[3],s.get("kurz",""),size=9)
            if si % 2 == 1:
                for c in row: set_bg(c,"eef2ff")
        row = tbl.add_row().cells
        for j,w in enumerate(COL_W): row[j].width=w
        set_cell_text(row[0],"∑",size=10,bold=True,align=WD_ALIGN_PARAGRAPH.CENTER)
        set_cell_text(row[1],"Gesamt",size=10,bold=True)
        set_cell_text(row[2],trip_data.get("gesamt_km",""),size=10,bold=True,align=WD_ALIGN_PARAGRAPH.CENTER)
        set_cell_text(row[3],trip_data.get("gesamt_zeit",""),size=9,bold=True)
        for c in row: set_bg(c,"dbeafe")
        doc.add_paragraph("").paragraph_format.space_after = Pt(6)

    # Seite 2: Details
    doc.add_page_break()
    lbl2 = doc.add_paragraph("Stationen im Detail")
    lbl2.runs[0].font.size=Pt(14); lbl2.runs[0].font.bold=True
    lbl2.runs[0].font.color.rgb=BLUE; lbl2.paragraph_format.space_after=Pt(8)
    COL_W2=[Cm(0.8),Cm(4.4),Cm(12.0)]
    tbl2 = doc.add_table(rows=1, cols=3); tbl2.style='Table Grid'
    tbl2.alignment = WD_TABLE_ALIGNMENT.CENTER
    h2 = tbl2.rows[0].cells
    for i,(txt,w) in enumerate(zip(["#","Station","Beschreibung & Tipps"],COL_W2)):
        h2[i].width=w
        set_cell_text(h2[i],txt,size=10,bold=True,color=RGBColor(0xff,0xff,0xff),align=WD_ALIGN_PARAGRAPH.CENTER)
        set_bg(h2[i],"1e40af")
    for si, s in enumerate(all_stops):
        row=tbl2.add_row().cells
        for j,w in enumerate(COL_W2): row[j].width=w
        set_cell_text(row[0],str(s["nr"]),size=11,bold=True,align=WD_ALIGN_PARAGRAPH.CENTER)
        p=row[1].paragraphs[0]; p.paragraph_format.space_before=Pt(3); p.paragraph_format.space_after=Pt(2)
        nr=p.add_run(s.get("name","")); nr.font.size=Pt(10); nr.font.bold=True
        if s.get("dist") and s["dist"]!="Start":
            dr=p.add_run(f"\n{s.get('dist','')} / {s.get('zeit','')}"); dr.font.size=Pt(8); dr.font.italic=True; dr.font.color.rgb=RGBColor(0x64,0x74,0x8b)
        dp=row[2].paragraphs[0]; dp.paragraph_format.space_before=Pt(3); dp.paragraph_format.space_after=Pt(3)
        dr2=dp.add_run(s.get("detail","")); dr2.font.size=Pt(10)
        if si % 2 == 1:
            for c in row: set_bg(c,"eef2ff")

    foot=doc.add_paragraph("🐾  Bolla · Viel Spaß und gutes Wetter!")
    foot.alignment=WD_ALIGN_PARAGRAPH.CENTER; foot.runs[0].font.size=Pt(9)
    foot.runs[0].font.color.rgb=RGBColor(0x94,0xa3,0xb8); foot.paragraph_format.space_before=Pt(10)

    buf = io.BytesIO(); doc.save(buf)
    if map_path:
        try: os.unlink(map_path)
        except Exception: pass
    return buf.getvalue()


# ── Reiseplaner: Sightseeing-Guide (nur Tipps & Highlights, für unterwegs) ────

def _reise_highlight_clean_name(highlight):
    """Emoji/Symbole vorn + Klammer-Zusatz hinten abschneiden, für Geocoding & Anzeige-Titel."""
    import re
    txt = re.sub(r'^[\W_]+', '', highlight, flags=re.UNICODE).strip()
    txt = re.sub(r'\s*\([^)]*\)\s*$', '', txt).strip()
    return txt or highlight


def _reise_geocode_highlight(highlight, station_name):
    """Versucht, einen Highlight-Namen auf eine Koordinate zu geocoden (Nominatim, kostenlos,
    gecacht). None bei Fehlschlag — Highlight bleibt dann ohne Platz auf der Laufplan-Karte."""
    clean = _reise_highlight_clean_name(highlight)
    for q in (f"{clean}, {station_name}, Deutschland", f"{clean}, {station_name}"):
        r = _reise_geocode(q)
        if r:
            return r
    return None


def _reise_haversine_m(lat1, lon1, lat2, lon2):
    import math
    R = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1); dl = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def _reise_walk_order(start_lat, start_lon, points):
    """Nearest-Neighbor-Reihenfolge ab Startpunkt — reicht für die Handvoll Stopps pro Stadt."""
    remaining = points[:]
    order = []
    cur = (start_lat, start_lon)
    while remaining:
        remaining.sort(key=lambda p: (p["lat"] - cur[0]) ** 2 + (p["lon"] - cur[1]) ** 2)
        nxt = remaining.pop(0)
        order.append(nxt)
        cur = (nxt["lat"], nxt["lon"])
    return order


def _reise_walk_map(name, points, farbe="#6366f1"):
    """Nummerierte Laufplan-Karte (Stil wie Flensburg-Rundgang) — ein Marker je Stopp in Laufreihenfolge."""
    from staticmap import StaticMap, CircleMarker
    from staticmap.staticmap import _lon_to_x, _lat_to_y
    from PIL import ImageDraw, ImageFont
    import tempfile

    def hex2rgb(h):
        h = h.lstrip('#')
        return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))

    m = StaticMap(900, 700, url_template="https://tile.openstreetmap.org/{z}/{x}/{y}.png")
    for p in points:
        m.add_marker(CircleMarker((p["lon"], p["lat"]), "#ffffff", 2))
    img = m.render(zoom=15)
    draw = ImageDraw.Draw(img)
    try:
        font_nr = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 19)
        font_hd = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 15)
    except Exception:
        font_nr = font_hd = ImageFont.load_default()
    rgb = hex2rgb(farbe)
    for i, p in enumerate(points, 1):
        tx, ty = _lon_to_x(p["lon"], m.zoom), _lat_to_y(p["lat"], m.zoom)
        px, py = m._x_to_px(tx), m._y_to_px(ty)
        r = 18
        draw.ellipse([px-r-2, py-r-2, px+r+2, py+r+2], fill=(10, 10, 10))
        draw.ellipse([px-r, py-r, px+r, py+r], fill=rgb)
        txt = str(i); bb = draw.textbbox((0, 0), txt, font=font_nr)
        draw.text((px-(bb[2]-bb[0])//2-bb[0], py-(bb[3]-bb[1])//2-bb[1]), txt, font=font_nr, fill="white")
    box_w = min(320, 40 + len(name) * 9)
    draw.rectangle([8, 8, 8 + box_w, 36], fill=(255, 255, 255, 230), outline=(160, 160, 160))
    draw.text((14, 13), f"LAUFPLAN {name.upper()}", font=font_hd, fill=(20, 20, 20))
    tf = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    img.save(tf.name, quality=92)
    return tf.name


def _reise_highlight_infos(station):
    """2-3 kurze, praktische Stichpunkte je Highlight für Orte mit längerem Aufenthalt.
    Claude fasst dabei nur den bereits kuratierten beschreibung/tipp-Text zusammen und ergänzt
    gesichertes Allgemeinwissen — KEINE Preise/Öffnungszeiten erfinden (die veralten/stimmen oft nicht).
    Bei Fehler: leeres Dict, Highlights bleiben ohne Zusatztext."""
    import shutil
    claude_bin = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
    highlights_txt = "\n".join(f"- {h}" for h in station["highlights"])
    prompt = f"""Basierend NUR auf diesem bereits recherchierten Reiseführer-Text über {station['name']}:

{station['beschreibung']}
{station.get('tipp', '')}

Schreibe für jeden der folgenden Programmpunkte 2 bis 3 kurze, praktische Stichpunkte
(je 6-14 Wörter, Deutsch) — z.B. warum es sich lohnt, guter Zeitpunkt, was man dort erlebt.
Erfinde KEINE konkreten Preise oder Öffnungszeiten, stütze dich nur auf den obigen Text und
gesichertes Allgemeinwissen über {station['name']}:

{highlights_txt}

Gib NUR dieses JSON zurück (Highlight-Text als Key, exakt wie oben, Value = Liste von 2-3 Stichpunkten):
{{"infos": {{"<highlight1>": ["<punkt1>", "<punkt2>"], "<highlight2>": ["<punkt1>", "<punkt2>", "<punkt3>"]}}}}"""
    try:
        res = subprocess.run(
            [claude_bin, "-p", "--model", "sonnet", "--output-format", "json", prompt],
            capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL,
            cwd=os.path.expanduser("~")
        )
        raw = json.loads(res.stdout).get("result", "").strip()
        if raw.startswith("```"): raw = "\n".join(raw.split("\n")[1:])
        if raw.endswith("```"): raw = raw.rsplit("```", 1)[0]
        idx = raw.find('{')
        data, _ = json.JSONDecoder().raw_decode(raw, idx)
        return data.get("infos", {})
    except Exception as e:
        print(f"Highlight-Infos fehlgeschlagen ({station['name']}): {e}")
        return {}


def _keep_block_together(paragraphs):
    """Verhindert, dass eine Station mitten im Text auf die nächste Seite umbricht: jeder
    Absatz bleibt in sich zusammen (keep_together) und mit dem jeweils nächsten verkettet
    (keep_with_next) — Word schiebt den ganzen Block auf die nächste Seite statt ihn zu zerreißen."""
    for i, p in enumerate(paragraphs):
        p.paragraph_format.keep_together = True
        if i < len(paragraphs) - 1:
            p.paragraph_format.keep_with_next = True


# ── Reiseplaner: Tages-Reiseplan (Übersichtskarte + je Tag eine Seite) ────────

SR_TRIP_START = datetime(2026, 7, 25)  # Sa, 25.07.2026 — Start der Sommerreise
SR_WOCHENTAGE_VOLL = ['Montag', 'Dienstag', 'Mittwoch', 'Donnerstag', 'Freitag', 'Samstag', 'Sonntag']


def _sr_tag_range(tag):
    import re
    nums = re.findall(r'\d+', tag or '') or ['1']
    return int(nums[0]), int(nums[-1])


def _sr_date_for_day(n):
    return SR_TRIP_START + timedelta(days=n - 1)


def _sr_day_label(n):
    d = _sr_date_for_day(n)
    return f"{SR_WOCHENTAGE_VOLL[d.weekday()]}, {d.day:02d}.{d.month:02d}."


def _reise_day_groups(stationen):
    """Lückenlose Tagesliste von Tag 1 bis zum letzten Reisetag. Tage mit Etappen(-Start) werden
    gruppiert (inkl. Fahrzeit-Summe); Tage ohne eigene Etappe (Standquartier-/freie Tage) erscheinen
    als 'frei' mit Verweis auf das aktuelle Übernachtungs-Quartier — so sieht Chris auch, was am
    freien Freiburg-Tag ansteht, statt dass der Tag ganz fehlt."""
    prim = {}
    for o in stationen:
        dn = _sr_tag_range(o.get('tag'))[0]
        prim.setdefault(dn, []).append(o)
    maxday = max(_sr_tag_range(o.get('tag'))[1] for o in stationen) if stationen else 0
    out = []
    for d in range(1, maxday + 1):
        if d in prim:
            stops = prim[d]
            km = mn = 0
            legs = 0
            faehre = False
            for o in stops:
                mult = 2 if o.get('retour') else 1
                if o.get('distKm'):
                    km += o['distKm'] * mult
                if o.get('dauerMin'):
                    mn += o['dauerMin'] * mult
                    legs += 1
                if o.get('faehre'):
                    faehre = True
            out.append({'daynum': d, 'stations': stops, 'frei': False, 'base': None,
                        'km': km, 'min': mn, 'legs': legs, 'faehre': faehre})
        else:
            base = None
            for o in stationen:
                if o.get('ueber'):
                    a, b = _sr_tag_range(o.get('tag'))
                    if a <= d <= b:
                        base = o
            out.append({'daynum': d, 'stations': [], 'frei': True, 'base': base,
                        'km': 0, 'min': 0, 'legs': 0, 'faehre': False})
    return out


def _reise_tagesplan_items(stationen, dn):
    """Halbtags-genaue Zusatzplanung (z.B. Freiburgs Standquartier-Tage) für Reisetag dn —
    durchsucht ALLE Stationen nach passenden tagesplan-Einträgen, unabhängig davon,
    welchem Tag die Station selbst zugeordnet ist (Format je Eintrag: 'Tag|Halbtag|Titel|Text')."""
    items = []
    for o in stationen:
        for raw in (o.get('tagesplan') or []):
            parts = raw.split('|', 3)
            if len(parts) != 4:
                continue
            tag, halbtag, titel, text = parts
            if tag.strip() == str(dn):
                items.append({'halbtag': halbtag, 'titel': titel, 'text': text,
                              'farbe': o.get('farbe', '#6366f1')})
    return items


def _reise_tagesuebersicht_rows(stationen):
    """Eine Zeile pro Reisetag: Vormittag/Nachmittag/Abend auf einen Blick + Übernachtungsort —
    für die schnelle Orientierungs-Tabelle auf Seite 1, unabhängig von den Detailseiten."""
    groups = _reise_day_groups(stationen)
    current_base = None
    rows = []
    for grp in groups:
        dn = grp['daynum']
        slots = {'Vormittag': [], 'Nachmittag': [], 'Abend': []}

        if grp['frei']:
            base = grp.get('base')
            if base:
                current_base = base['name']
            for item in _reise_tagesplan_items(stationen, dn):
                slots.setdefault(item['halbtag'], []).append(item['titel'])
            if not any(slots.values()):
                slots['Vormittag'].append(f"{current_base or 'Standquartier'} — zur freien Verfügung")
        else:
            tagesplan_heute = _reise_tagesplan_items(stationen, dn)
            titel_by_halbtag = {}
            for item in tagesplan_heute:
                titel_by_halbtag.setdefault(item['halbtag'], []).append(item['titel'])
            for st in grp['stations']:
                if st.get('ueber'):
                    current_base = st['name']
                hb = st.get('tageszeit', 'Nachmittag')
                # Wenn es für dasselbe Halbtag schon einen spezifischeren Tagesplan-Titel gibt
                # (z.B. „Ankunft & Lorettobad" statt nur „Freiburg"), den nehmen statt der Station.
                if hb in titel_by_halbtag:
                    continue
                slots.setdefault(hb, []).append(st['name'])
            for hb, titel in titel_by_halbtag.items():
                slots.setdefault(hb, []).extend(titel)

        rows.append({
            'daynum': dn,
            'label': _sr_day_label(dn),
            'vormittag': ' + '.join(slots['Vormittag']) or '—',
            'nachmittag': ' + '.join(slots['Nachmittag']) or '—',
            'abend': ' + '.join(slots['Abend']),
            'uebernachtung': current_base or '—',
        })
    return rows


def _reise_overview_map(stationen):
    """Gesamtstrecken-Übersicht: farbige, nummerierte Punkte mit Datum + Verbindungslinie über die
    ganze Route (Auto-Zoom auf alle Stationen). Modelliert auf _reise_walk_map. Gibt PNG-Pfad zurück."""
    from staticmap import StaticMap, CircleMarker, Line
    from staticmap.staticmap import _lon_to_x, _lat_to_y
    from PIL import ImageDraw, ImageFont
    import tempfile

    def hex2rgb(h):
        h = h.lstrip('#')
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))

    pts = [o for o in stationen if o.get('lat') and o.get('lon')]
    m = StaticMap(1300, 1000, padding_x=25, padding_y=25,
                  url_template="https://tile.openstreetmap.org/{z}/{x}/{y}.png")
    coords = [(o['lon'], o['lat']) for o in pts]
    if len(coords) > 1:
        m.add_line(Line(coords, "#1e40af", 3))
    for o in pts:
        m.add_marker(CircleMarker((o['lon'], o['lat']), "#ffffff", 2))
    img = m.render()
    draw = ImageDraw.Draw(img)
    try:
        font_nr = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 16)
        font_dt = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 13)
        font_hd = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 14)
        font_lg = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 12)
    except Exception:
        font_nr = font_dt = font_hd = font_lg = ImageFont.load_default()

    for i, o in enumerate(pts, 1):
        tx, ty = _lon_to_x(o['lon'], m.zoom), _lat_to_y(o['lat'], m.zoom)
        px, py = m._x_to_px(tx), m._y_to_px(ty)
        rgb = hex2rgb(o.get('farbe', '#6366f1'))
        r = 15
        draw.ellipse([px - r - 2, py - r - 2, px + r + 2, py + r + 2], fill=(20, 20, 20))
        draw.ellipse([px - r, py - r, px + r, py + r], fill=rgb)
        txt = str(o.get('nr', i))
        bb = draw.textbbox((0, 0), txt, font=font_nr)
        draw.text((px - (bb[2] - bb[0]) // 2 - bb[0], py - (bb[3] - bb[1]) // 2 - bb[1]),
                  txt, font=font_nr, fill="white")
        dat = o.get('datum', '')
        if dat:
            db = draw.textbbox((0, 0), dat, font=font_dt)
            dw, dh = db[2] - db[0], db[3] - db[1]
            lx, ly = px + r + 2, py - r - dh - 5
            draw.rectangle([lx - 2, ly - 2, lx + dw + 3, ly + dh + 3], fill=(255, 255, 255), outline=rgb)
            draw.text((lx, ly - db[1]), dat, font=font_dt, fill=(20, 20, 20))

    entries = [(o.get('nr', i + 1), o['name'], o.get('farbe', '#6366f1')) for i, o in enumerate(pts)]
    lh = 26 + len(entries) * 18 + 6
    lw = 200
    lx0, ly0 = 8, 8  # oben links — bei enger gezoomter Route unten links sonst Gefahr, Stationen zu verdecken
    draw.rectangle([lx0, ly0, lx0 + lw, ly0 + lh], fill=(255, 255, 255), outline=(150, 150, 150))
    draw.text((lx0 + 8, ly0 + 6), "SOMMERREISE 2026", font=font_hd, fill=(30, 30, 30))
    for i, (nr, nm, fb) in enumerate(entries):
        ry = ly0 + 26 + i * 18
        rgb = hex2rgb(fb)
        r2 = 6
        draw.ellipse([lx0 + 8, ry + 2, lx0 + 8 + r2 * 2, ry + 2 + r2 * 2], fill=rgb)
        draw.text((lx0 + 26, ry), f"{nr}. {nm}"[:28], font=font_lg, fill=(30, 30, 30))

    tf = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    img.save(tf.name, quality=92)
    return tf.name


def reise_sightseeing_docx(stationen, titel="🗺️ Sommerreise 2026", subtitle=""):
    """Kompletter Tages-Reiseplan: Seite 1 = Übersichtskarte (farbige, datierte Punkte + Route),
    danach je Reisetag eine eigene Seite mit den Etappen des Tages — jeweils Halbtag-Zuordnung
    (Vormittag/Nachmittag/Abend), An-/Weiterfahrt, ausführliche Beschreibung, Tipp & Highlights."""
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor, Cm
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    import io
    import re

    def hexrgb(h):
        h = h.lstrip('#')
        return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))

    GREY = RGBColor(0x64, 0x74, 0x8b)
    DARK = RGBColor(0x33, 0x33, 0x33)
    BLUE = RGBColor(0x1e, 0x40, 0xaf)
    FAHRT = RGBColor(0x25, 0x63, 0xeb)
    TIPP_B = RGBColor(0xb4, 0x5f, 0x06)
    TIPP_T = RGBColor(0x44, 0x55, 0x6b)

    reise_data = reise_get()

    doc = Document()
    for sec in doc.sections:
        sec.page_width = Cm(21.0)
        sec.page_height = Cm(29.7)
        sec.top_margin = Cm(1.5)
        sec.bottom_margin = Cm(1.5)
        sec.left_margin = Cm(1.8)
        sec.right_margin = Cm(1.8)

    # ── Seite 1: Titel + Übersichtskarte + Eckdaten ──
    t = doc.add_heading(titel, 0)
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    t.runs[0].font.size = Pt(24)
    t.runs[0].font.color.rgb = BLUE
    t.paragraph_format.space_before = Pt(0)
    t.paragraph_format.space_after = Pt(3)

    if subtitle:
        sub = doc.add_paragraph(subtitle)
        sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
        sub.runs[0].font.size = Pt(12)
        sub.runs[0].font.italic = True
        sub.runs[0].font.color.rgb = GREY
        sub.paragraph_format.space_after = Pt(8)

    map_path = None
    try:
        map_path = _reise_overview_map(stationen)
        doc.add_picture(map_path, width=Inches(6.4))
        mp = doc.paragraphs[-1]
        mp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        mp.paragraph_format.space_before = Pt(4)
        mp.paragraph_format.space_after = Pt(8)
    except Exception as e:
        print(f"Übersichtskarte fehlgeschlagen: {e}")

    n_ueber = sum(1 for s in stationen if s.get('ueber'))
    n_tag = len(stationen) - n_ueber
    total_km = 0
    for s in stationen:
        if s.get('distKm'):
            total_km += s['distKm'] * (2 if s.get('retour') else 1)
    eck = doc.add_paragraph()
    eck.alignment = WD_ALIGN_PARAGRAPH.CENTER
    er = eck.add_run(f"Start: Norderstedt (Buchenweg 67a)   ·   {n_ueber} Übernachtungen · "
                     f"{n_tag} Tagesstopps   ·   rund {round(total_km)} km   ·   Ziel: Kaufering (04.08.)")
    er.font.size = Pt(11)
    er.font.color.rgb = DARK
    eck.paragraph_format.space_after = Pt(4)

    gm_url = "https://www.google.com/maps/dir/" + "/".join(
        f"{s['lat']},{s['lon']}" for s in stationen if s.get('lat'))
    gmp = doc.add_paragraph()
    gmp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    gr = gmp.add_run("🗺️ Gesamte Route in Google Maps: " + gm_url)
    gr.font.size = Pt(9)
    gr.font.color.rgb = GREY

    # ── Tagesübersicht-Tabelle: schneller Überblick über alle Tage/Halbtage, unabhängig
    # davon wie die Detailseiten danach paginieren ──
    # page_break_before statt add_page_break(): eine harte Umbruch-Markierung erzwingt IMMER
    # eine neue Seite, auch wenn die vorige bereits exakt am Rand endet → leere Seite. Die
    # Absatz-Eigenschaft ist dagegen ein Zustand ("diese Seite beginnt neu") und verdoppelt sich nie.
    ov = doc.add_heading("📅 Tagesübersicht", level=1)
    ov.paragraph_format.page_break_before = True
    ov.runs[0].font.size = Pt(16)
    ov.runs[0].font.color.rgb = BLUE
    ov.paragraph_format.space_after = Pt(6)

    rows = _reise_tagesuebersicht_rows(stationen)
    tbl = doc.add_table(rows=1, cols=5)
    tbl.style = 'Light Grid Accent 1'
    head = tbl.rows[0].cells
    for i, htxt in enumerate(["Tag", "Vormittag", "Nachmittag", "Abend", "Übernachtung"]):
        head[i].text = htxt
        for p in head[i].paragraphs:
            for r in p.runs:
                r.font.bold = True
                r.font.size = Pt(10)
    for row in rows:
        cells = tbl.add_row().cells
        vals = [f"Tag {row['daynum']} — {row['label']}", row['vormittag'], row['nachmittag'],
                row['abend'] or '–', row['uebernachtung']]
        for i, v in enumerate(vals):
            cells[i].text = v
            for p in cells[i].paragraphs:
                p.paragraph_format.space_after = Pt(0)
                for r in p.runs:
                    r.font.size = Pt(9.5)
                    if i == 0:
                        r.font.bold = True
    widths = [Cm(3.4), Cm(3.6), Cm(3.6), Cm(2.4), Cm(3.2)]
    for row in tbl.rows:
        for i, w in enumerate(widths):
            row.cells[i].width = w

    def _add_labeled_text(paragraph, text, farbe):
        """Rendert Text mit **Label:**-Markierungen als fette, farbige Zwischenüberschriften
        (je auf eigener Zeile), Rest normal — macht dichte Tagesplan-Texte übersichtlicher."""
        parts = re.split(r"(\*\*[^*]+\*\*)", text)
        label_count = 0
        for part in parts:
            if not part:
                continue
            m = re.match(r"^\*\*(.+)\*\*$", part)
            if m:
                if label_count > 0:
                    paragraph.add_run().add_break()
                r = paragraph.add_run(m.group(1))
                r.font.bold = True
                r.font.size = Pt(11)
                r.font.color.rgb = hexrgb(farbe)
                label_count += 1
            else:
                r = paragraph.add_run(part)
                r.font.size = Pt(11)
                r.font.color.rgb = DARK

    def _add_tagesplan_block(item):
        """Rendert einen halbtags-genauen Tagesplan-Eintrag (z.B. Freiburg-Standquartier) als
        eigenen Mini-Abschnitt — gleiche Optik wie eine Station, nur etwas kompakter."""
        h = doc.add_paragraph()
        r = h.add_run(f"{item['halbtag']}: {item['titel']}")
        r.font.size = Pt(14)
        r.font.bold = True
        r.font.color.rgb = hexrgb(item['farbe'])
        h.paragraph_format.space_before = Pt(8)
        h.paragraph_format.space_after = Pt(3)
        h.paragraph_format.keep_with_next = True  # Überschrift nie allein am Seitenende
        tp = doc.add_paragraph()
        _add_labeled_text(tp, item['text'], item['farbe'])
        tp.paragraph_format.line_spacing = 1.25
        tp.paragraph_format.space_after = Pt(5)
        tp.paragraph_format.keep_together = True

    # ── Ab hier: jeder Reisetag bekommt seine eigene Seite (finale Layout-Entscheidung
    # 08.07. — auch Standquartier-Fortsetzungstage wie Tag 5/6 in Freiburg), damit jede
    # Tagesüberschrift oben auf einer neuen Seite steht statt am Fuß der Vorseite zu hängen.
    # page_break_before auf der Tagesüberschrift selbst (statt add_page_break() davor) —
    # verhindert leere Seiten, wenn der Vortag schon exakt bis zum Seitenrand reicht.
    _current_base_id = [None]  # Liste als einfache mutable Zelle für die verschachtelte Schleife

    for grp in _reise_day_groups(stationen):
        dn = grp['daynum']
        hd = doc.add_paragraph()
        hd.paragraph_format.page_break_before = True
        hr = hd.add_run(f"Tag {dn} — {_sr_day_label(dn)}")
        hr.font.size = Pt(19)
        hr.font.bold = True
        hr.font.color.rgb = BLUE
        hd.paragraph_format.space_before = Pt(10)
        hd.paragraph_format.space_after = Pt(2)
        hd.paragraph_format.keep_with_next = True

        tagesplan_heute = _reise_tagesplan_items(stationen, dn)

        if grp['frei']:
            base = grp.get('base')
            bname = base['name'] if base else "Standquartier"
            fp = doc.add_paragraph()
            fr0 = fp.add_run(f"🏡 {bname} — Standquartier")
            fr0.font.size = Pt(13)
            fr0.font.bold = True
            fr0.font.color.rgb = hexrgb(base['farbe']) if base else BLUE
            fp.paragraph_format.space_before = Pt(2)
            fp.paragraph_format.space_after = Pt(2)
            if tagesplan_heute:
                for item in tagesplan_heute:
                    _add_tagesplan_block(item)
            else:
                hint = doc.add_paragraph()
                hr2 = hint.add_run("Zeit zur freien Verfügung — Umgebung erkunden, Ausflüge in der Region "
                                   "oder einfach ausruhen. Ideen siehe Tipps & Highlights zu "
                                   f"{bname} an den vorigen Tagen.")
                hr2.font.size = Pt(11)
                hr2.font.color.rgb = DARK
                if base and base.get('tipp'):
                    tp = doc.add_paragraph()
                    tp.paragraph_format.space_before = Pt(6)
                    b = tp.add_run("💡 Tipp: ")
                    b.font.bold = True
                    b.font.size = Pt(11)
                    b.font.color.rgb = TIPP_B
                    rr = tp.add_run(base['tipp'])
                    rr.font.size = Pt(11)
                    rr.font.color.rgb = TIPP_T
            continue

        if grp['legs']:
            mn = grp['min']
            if mn >= 60:
                ztxt = f"{int(mn // 60)} Std." + (f" {int(mn % 60)} Min." if mn % 60 else "")
            else:
                ztxt = f"{int(mn)} Min."
            fr = doc.add_paragraph()
            frr = fr.add_run(f"🚗 Fahrt heute: ~{round(grp['km'])} km · {ztxt}"
                             + (f" · {grp['legs']} Etappen" if grp['legs'] >= 2 else "")
                             + (" · ⛴️ inkl. Fähre" if grp['faehre'] else ""))
            frr.font.size = Pt(11)
            frr.font.bold = True
            frr.font.color.rgb = FAHRT
            fr.paragraph_format.space_after = Pt(8)

        for st in grp['stations']:
            if st.get('ueber'):
                _current_base_id[0] = st.get('id')
            h = doc.add_paragraph()
            if st.get('id') == 'fre' and st is not grp['stations'][0]:
                h.paragraph_format.page_break_before = True  # Freiburg (3 Nächte) startet immer auf eigener Seite, auch mitten im Tag
            r = h.add_run(st['name'])
            r.font.size = Pt(17)
            r.font.bold = True
            r.font.color.rgb = hexrgb(st.get('farbe', '#1e40af'))
            zusatz = " — " + " · ".join(x for x in [st.get('tageszeit'), st.get('aufenthalt')] if x)
            if zusatz.strip(" —·"):
                r2 = h.add_run(zusatz)
                r2.font.size = Pt(12)
                r2.font.color.rgb = GREY
            h.paragraph_format.space_before = Pt(8)
            h.paragraph_format.space_after = Pt(3)
            h.paragraph_format.keep_with_next = True  # Stationsüberschrift nie allein am Seitenende

            def _hotel_block():
                buchung = reise_data.get(st['id'], {})
                hotel_bits = [x for x in [buchung.get('unterkunft_name'), buchung.get('hotel_adresse')] if x]
                if hotel_bits:
                    hp = doc.add_paragraph()
                    hr = hp.add_run("🏨 " + " · ".join(hotel_bits))
                    hr.font.size = Pt(10.5)
                    hr.font.color.rgb = hexrgb('#0e7490')
                    hp.paragraph_format.space_after = Pt(4)
                    hp.paragraph_format.keep_with_next = True

            # Baden-Baden & Freiburg: Hotel wird direkt nach Ankunft bezogen → Adresse
            # gleich unter dem Namen. Bei den übrigen Übernachtungsorten (Freudenstadt,
            # Titisee, Konstanz, Meersburg, Lindau) wird erst abends nach dem Besichtigen
            # eingecheckt → Adresse steht am Ende des Stationsblocks, nicht am Anfang.
            hotel_oben = st['id'] in ('bb', 'fre')
            if st.get('ueber') and hotel_oben:
                _hotel_block()

            if st.get('anfahrt'):
                ap = doc.add_paragraph()
                ar = ap.add_run("🚗 " + st['anfahrt'])
                ar.font.size = Pt(10.5)
                ar.font.color.rgb = DARK
                ap.paragraph_format.space_after = Pt(4)

            if st.get('beschreibung'):
                bp = doc.add_paragraph(st['beschreibung'])
                bp.runs[0].font.size = Pt(11)
                bp.runs[0].font.color.rgb = DARK
                bp.paragraph_format.space_after = Pt(5)
                bp.paragraph_format.line_spacing = 1.25

            if st.get('tipp'):
                tp = doc.add_paragraph()
                tp.paragraph_format.space_after = Pt(5)
                b = tp.add_run("💡 Tipp: ")
                b.font.bold = True
                b.font.size = Pt(11)
                b.font.color.rgb = TIPP_B
                rr = tp.add_run(st['tipp'])
                rr.font.size = Pt(11)
                rr.font.color.rgb = TIPP_T

            if st.get('highlights'):
                lbl = doc.add_paragraph()
                hb = lbl.add_run("Sehenswürdigkeiten & Highlights:")
                hb.font.bold = True
                hb.font.size = Pt(10.5)
                hb.font.color.rgb = RGBColor(0x44, 0x44, 0x44)
                lbl.paragraph_format.space_after = Pt(1)
                lbl.paragraph_format.keep_with_next = True
                hlinfo = st.get('hlinfo') or {}
                for hl in st['highlights']:
                    bpp = doc.add_paragraph(style="List Bullet")
                    br = bpp.add_run(hl)
                    br.font.size = Pt(11)
                    bpp.paragraph_format.space_after = Pt(1)
                    info = hlinfo.get(hl)
                    if info:
                        if info.get('text'):
                            ip = doc.add_paragraph()
                            ip.paragraph_format.left_indent = Cm(0.9)
                            ip.paragraph_format.space_after = Pt(1)
                            ir = ip.add_run(info['text'])
                            ir.font.size = Pt(9.5)
                            ir.font.italic = True
                            ir.font.color.rgb = GREY
                        if info.get('park'):
                            pp = doc.add_paragraph()
                            pp.paragraph_format.left_indent = Cm(0.9)
                            pp.paragraph_format.space_after = Pt(3)
                            pb = pp.add_run("🅿️ ")
                            pb.font.size = Pt(9.5)
                            pb.font.bold = True
                            pb.font.color.rgb = TIPP_B
                            pr = pp.add_run(info['park'])
                            pr.font.size = Pt(9.5)
                            pr.font.color.rgb = TIPP_T

            if st.get('infoUrl'):
                ip = doc.add_paragraph()
                ir = ip.add_run("ℹ️ Preise & Öffnungszeiten: " + st['infoUrl'])
                ir.font.size = Pt(9)
                ir.font.color.rgb = GREY
                ip.paragraph_format.space_after = Pt(3)

            if st.get('ueber') and not hotel_oben:
                _hotel_block()

        for item in tagesplan_heute:
            _add_tagesplan_block(item)

    # Weiterfahrt-Hinweis am Ende (Neukirch → Kaufering)
    wf = doc.add_paragraph()
    wf.paragraph_format.space_before = Pt(14)
    wfr = wf.add_run("🚗 Weiterfahrt 04.08.: Neukirch → Kaufering (Steffi & Familie, "
                     "Thomas-Morus-Str. 12b) · ~116 km · ~1 Std. 15 Min.")
    wfr.font.size = Pt(11)
    wfr.font.bold = True
    wfr.font.color.rgb = BLUE

    foot = doc.add_paragraph("🐾  Bolla · Reiseplan Sommerreise 2026 · Gute Fahrt und schönes Wetter!")
    foot.alignment = WD_ALIGN_PARAGRAPH.CENTER
    foot.runs[0].font.size = Pt(11)
    foot.runs[0].font.color.rgb = GREY
    foot.paragraph_format.space_before = Pt(10)

    buf = io.BytesIO()
    doc.save(buf)
    if map_path:
        try:
            os.unlink(map_path)
        except Exception:
            pass
    return buf.getvalue()


# ── Amadeus API ──────────────────────────────────────────────────────────────

AMADEUS_CONFIG_FILE = Path(os.path.join(WORKSPACE, "config/amadeus_config.json"))
_amadeus_token_cache = {"token": None, "expires": 0}

def amadeus_get_config():
    if AMADEUS_CONFIG_FILE.exists():
        d = json.loads(AMADEUS_CONFIG_FILE.read_text())
        return {"client_id": d.get("client_id",""), "configured": bool(d.get("client_id"))}
    return {"client_id": "", "configured": False}

def amadeus_save_config(client_id, client_secret):
    AMADEUS_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    AMADEUS_CONFIG_FILE.write_text(json.dumps({"client_id": client_id, "client_secret": client_secret}, indent=2))
    AMADEUS_CONFIG_FILE.chmod(0o600)
    _amadeus_token_cache["token"] = None
    return {"ok": True}

def _amadeus_token():
    import time, urllib.request as _ur, urllib.parse as _up2
    if _amadeus_token_cache["token"] and time.time() < _amadeus_token_cache["expires"] - 30:
        return _amadeus_token_cache["token"]
    if not AMADEUS_CONFIG_FILE.exists():
        raise ValueError("Amadeus API-Key nicht konfiguriert. Bitte ⚙️ API-Key klicken.")
    cfg = json.loads(AMADEUS_CONFIG_FILE.read_text())
    data = _up2.urlencode({"grant_type":"client_credentials","client_id":cfg["client_id"],"client_secret":cfg["client_secret"]}).encode()
    req = _ur.Request("https://test.api.amadeus.com/v1/security/oauth2/token",
                      data=data, headers={"Content-Type":"application/x-www-form-urlencoded"})
    with _ur.urlopen(req, timeout=15) as r:
        tok = json.loads(r.read())
    _amadeus_token_cache["token"] = tok["access_token"]
    _amadeus_token_cache["expires"] = time.time() + tok.get("expires_in", 1800)
    return _amadeus_token_cache["token"]

def amadeus_search_flights(origin, dest, date, return_date, adults=2):
    if not origin or not dest or not date:
        return {"error": "origin, dest und date sind Pflichtfelder"}
    import urllib.request as _ur, urllib.parse as _up2
    try:
        token = _amadeus_token()
        params = {"originLocationCode": origin, "destinationLocationCode": dest,
                  "departureDate": date, "adults": str(adults), "max": "15", "currencyCode": "EUR"}
        if return_date:
            params["returnDate"] = return_date
        url = "https://test.api.amadeus.com/v2/shopping/flight-offers?" + _up2.urlencode(params)
        req = _ur.Request(url, headers={"Authorization": f"Bearer {token}"})
        with _ur.urlopen(req, timeout=20) as r:
            data = json.loads(r.read())
        flights = data.get("data", [])
        return {"flights": flights, "meta": data.get("meta", {})}
    except Exception as e:
        return {"error": str(e)}


if __name__ == "__main__":
    # Spracherkennung läuft komplett im Handy-Browser (Web Speech API) — kein Whisper mehr,
    # kein /api/transcribe, kein Modell auf dem Server (2026-06-07 restlos entfernt).

    port = 18790
    # NUR SO_REUSEADDR — umgeht TIME_WAIT nach Neustart, OHNE dass ein zweiter
    # Prozess denselben Port mitbinden darf. SO_REUSEPORT wurde entfernt (2026-06-16):
    # es erlaubte einen stillen Doppelstart (Race @reboot vs. Watchdog), wodurch zwei
    # Server gleichzeitig auf 18790 lauschten → Kernel-Round-Robin → sporadisch
    # "Failed to fetch". Ohne SO_REUSEPORT scheitert ein zweiter Start sauber mit
    # "Address already in use" — der natürliche Doppelstart-Schutz.
    import socket as _socket
    class _ReusableServer(ThreadingHTTPServer):
        allow_reuse_address = True
        def server_bind(self):
            self.socket.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
            super().server_bind()
    server = _ReusableServer(("0.0.0.0", port), Handler)
    print(f"Mission Control API läuft auf http://127.0.0.1:{port}")
    server.serve_forever()
