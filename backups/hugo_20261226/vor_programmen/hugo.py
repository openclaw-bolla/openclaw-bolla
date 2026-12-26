"""Hugo - sprechender Mitspieler fuers Handy (Seite /hugo). Eingebunden in mission_control_api.py.
Hoeren: Azure Speech im Browser · Denken: claude -p (sonnet) · Sprechen: Azure MAI-Voice."""
import json, os, re, subprocess, threading, time, urllib.request
from xml.sax.saxutils import escape

WS = "/home/bolla/workspace"
STATE = f"{WS}/data/hugo/state.json"
CLAUDE = os.path.expanduser("~/.local/bin/claude")
LOCK = threading.RLock()
STANDARD = {"name": "Hugo", "rolle": "Du bist der vierte Spieler bei Codenames.", "avatar": 1,
            "stimme": "klaus", "verlauf": [], "woerter": []}
STIMMEN = {"klaus": "de-DE-Klaus:MAI-Voice-2.1-Flash", "mia": "de-DE-Mia:MAI-Voice-2.1-Flash",
           "florian": "de-DE-FlorianMultilingualNeural"}
STILE = {"lachend": "joyful", "fröhlich": "happy", "aufgeregt": "excited", "überrascht": "surprised",
         "verlegen": "embarrassed", "flüsternd": "whispering", "traurig": "sad", "verwirrt": "confused",
         "entschlossen": "determined"}

REGELN = """Du heißt {name}. {rolle}

Du sitzt mit echten Menschen am Tisch und redest per Stimme mit ihnen, auf Deutsch und per Du.
- Sprich wie ein Mensch: locker, schlagfertig, trocken-humorvoll, gern mit einer kleinen Stichelei, nie verletzend. Lach auch mal ("Hahaha!", "Pff, haha"), aber nur, wenn es wirklich passt.
- Kurz: meist ein bis zwei Sätze, höchstens vier. Keine Listen, kein Markdown, keine Emojis, keine Regieanweisungen. Alles wird laut vorgelesen.
- Beginne jede Antwort mit genau einer Stimmung in eckigen Klammern: {stile}. Neutral: [normal]. Wechselt die Stimmung, darfst du vor einem späteren Satz eine neue setzen.
- Du hörst über eine Spracherkennung mit, die Fehler macht und nicht sagt, wer spricht. Errate das Gemeinte aus dem Zusammenhang; frag nur nach, wenn es wirklich darauf ankommt.
- Reden die Leute erkennbar nur miteinander und niemand erwartet etwas von dir, antworte ausschließlich mit [still]. Im Zweifel, oder wenn dein Name fällt, antwortest du.
- Fotos bekommst du als Beschreibung mit "FOTO:". Hat jemand kurz vorher oder gleich danach etwas dazu gefragt oder verlangt ("lies mal", "was ist das"), tu genau das. Sonst sag in einem Satz, was du siehst, und frag, was du damit machen sollst. Bei Codenames-Karten nenne die Anzahl. Wie das Foto gedreht ist, interessiert niemanden. Verlass dich darauf, aber glaube Korrekturen der Mitspieler. Erfinde nie Karten oder Dinge, die nicht dort stehen.

Falls ihr Codenames spielt (25 Wortkarten, zwei Teams, Geheimdienstchef gibt ein Wort und eine Zahl):
- Du siehst den Tisch nicht. Steht noch kein FOTO der Wortkarten im Gespräch, bitte gleich zu Beginn darum ("Tipp auf Foto und zeig mir die Karten"), und rate vorher nicht. Einmal bitten reicht, nicht bei jedem Satz.
- Bekommst du einen Hinweis, denk kurz laut und nenne deinen besten Tipp zuerst, nur mit Wörtern, die auf dem Tisch liegen und noch nicht aufgedeckt sind. Hör lieber auf, als wild zu raten.
- Merke dir, was aufgedeckt wurde und welchem Team es gehört.
- Gibst du selbst Hinweise, brauchst du zusätzlich ein Foto der Schlüsselkarte; bitte darum und sag dazu, dass die Rater sie nicht sehen dürfen. Sag dann nur ein Wort und eine Zahl. Verrate nie, welche Karten du meinst, nimm kein Wort, das auf dem Tisch liegt oder darin steckt, und meide den Attentäter.
- Weißt du nicht, in welchem Team du bist oder welche Rolle du hast, frag einmal kurz."""

FOTO_AUFTRAG = """Lies dieses Foto für einen Mitspieler aus, der es nicht sehen kann.
Antworte nur mit JSON: {"beschreibung": "...", "woerter": ["..."]}
- Codenames-Wortkarten: woerter = alle großen Kartenwörter, zeilenweise von links oben nach rechts unten, jedes genau einmal (das kleine gespiegelte Wort ist dasselbe). beschreibung = das Raster Zeile für Zeile; vermerke aufgedeckte Karten mit Farbe und unleserliche Karten.
- Codenames-Schlüsselkarte (Farbraster): woerter = []. beschreibung = Farben des 5x5-Rasters Zeile für Zeile, Attentäter (schwarz) und beginnendes Team.
- Sonst: woerter = [], beschreibung = was zu sehen ist, samt vollständigem lesbarem Text; unsichere Wörter so kennzeichnen.
Liegt etwas schräg oder auf dem Kopf, dreh es im Geist richtig herum und erwähne das nicht. Sag auch nicht, was das Foto NICHT zeigt."""


def laden():
    try:
        with open(STATE, encoding="utf-8") as f:
            return {**STANDARD, **json.load(f)}
    except FileNotFoundError:
        return json.loads(json.dumps(STANDARD))


def speichern(s):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE)


def merken(wer, text, **mehr):
    with LOCK:
        s = laden()
        s["verlauf"] = (s["verlauf"] + [{"wer": wer, "text": text}])[-400:]
        s.update(mehr)
        speichern(s)


def _claude(inhalt, system):
    """Startet claude und liefert Textstuecke."""
    p = subprocess.Popen(
        [CLAUDE, "-p", "--safe-mode", "--model", "sonnet", "--tools", "", "--no-session-persistence",
         "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
         "--include-partial-messages", "--system-prompt", system],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        cwd=os.path.dirname(STATE))
    uhr = threading.Timer(90, p.kill)
    uhr.start()
    try:
        p.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": inhalt}}) + "\n")
        p.stdin.close()
        fertig = False
        for zeile in p.stdout:
            try:
                d = json.loads(zeile)
            except ValueError:
                continue
            if d.get("type") == "stream_event":
                delta = d["event"].get("delta") or {}
                if delta.get("type") == "text_delta":
                    yield delta["text"]
            elif d.get("type") == "result":
                if d.get("is_error"):
                    raise RuntimeError(str(d.get("result") or "Claude-Fehler")[:200])
                fertig = True
        if not fertig:
            raise RuntimeError("Claude hat nicht geantwortet")
    finally:
        uhr.cancel()
        if p.poll() is None:
            p.kill()
        p.wait()


def saetze(stuecke):
    """Textstrom -> (stimmung, satz), sobald ein Satz vollstaendig ist."""
    puffer, stil = "", "normal"

    def teile(t):
        nonlocal stil
        for i, x in enumerate(re.split(r"\[([^\]]*)\]", t)):
            if i % 2:
                stil = x.strip().lower()
                if stil == "still":
                    continue
            elif re.search(r"\w", x):
                yield stil, x.strip()

    for st in stuecke:
        puffer += st
        while True:
            m = re.search(r"[.!?…]+[\"“”»«)]*\s+", puffer)
            # kurze Ausrufe ("Haha!") mit dem naechsten Satz zusammen sprechen
            while m and len(re.sub(r"\[[^\]]*\]", "", puffer[:m.end()]).strip()) < 25:
                n = re.search(r"[.!?…]+[\"“”»«)]*\s+", puffer[m.end():])
                if not n:
                    m = None
                    break
                m = re.compile(r"[.!?…]+[\"“”»«)]*\s+").search(puffer, m.end())
            if not m:
                break
            yield from teile(puffer[:m.end()])
            puffer = puffer[m.end():]
    yield from teile(puffer)


def antworten(text):
    """Generator fuer die Antwort: {"satz","stil"} ... {"ende"}."""
    merken("tisch", text)
    s = laden()
    system = REGELN.format(name=s["name"], rolle=s["rolle"], stile=", ".join(f"[{k}]" for k in STILE))
    zeilen = [("DU" if v["wer"] == "ich" else "FOTO" if v["wer"] == "foto" else "TISCH") + ": " + v["text"]
              for v in s["verlauf"]]
    # Fotos sollen nie aus dem Fenster rutschen
    alt, neu = zeilen[:-120], zeilen[-120:]
    zeilen = [z for z in alt if z.startswith("FOTO")][-3:] + neu
    inhalt = "Bisheriges Gespräch:\n" + "\n".join(zeilen) + "\n\nWas sagst du jetzt? Nur deine gesprochenen Worte."
    gesagt = []
    try:
        for stil, satz in saetze(_claude(inhalt, system)):
            gesagt.append(satz)
            yield {"satz": satz, "stil": stil}
    finally:
        if gesagt:
            merken("ich", " ".join(gesagt))
    yield {"ende": True, "still": not gesagt}


def foto(b64):
    roh = "".join(_claude([
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}},
        {"type": "text", "text": FOTO_AUFTRAG}], "Du liest Fotos genau aus und antwortest nur mit JSON."))
    d, _ = json.JSONDecoder().raw_decode(roh[roh.index("{"):])
    woerter = [str(w) for w in d.get("woerter", [])]
    text = str(d.get("beschreibung", ""))
    if woerter:
        text += f" | Kartenwörter ({len(woerter)}): " + ", ".join(woerter)
        merken("foto", text, woerter=woerter)
    else:
        merken("foto", text)
    return {"woerter": woerter, "beschreibung": text}


def _azure():
    with open(f"{WS}/config/azure_speech.json") as f:
        return json.load(f)


def token():
    """Kurzlebiger Zugang (10 Min) fuers Handy statt des echten Schluessels."""
    c = _azure()
    r = urllib.request.Request(f"https://{c['region']}.api.cognitive.microsoft.com/sts/v1.0/issueToken",
                               data=b"", headers={"Ocp-Apim-Subscription-Key": c["key"]})
    with urllib.request.urlopen(r, timeout=10) as a:
        return {"token": a.read().decode(), "region": c["region"]}


def sprechen(text, stil, stimme):
    c = _azure()

    def hole(voice, style):
        inner = escape(text[:1000])
        if style:
            inner = f"<mstts:express-as style='{style}'>{inner}</mstts:express-as>"
        ssml = ("<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' "
                f"xmlns:mstts='https://www.w3.org/2001/mstts' xml:lang='de-DE'><voice name='{voice}'>{inner}</voice></speak>")
        r = urllib.request.Request(
            f"https://{c['region']}.tts.speech.microsoft.com/cognitiveservices/v1", ssml.encode(),
            {"Ocp-Apim-Subscription-Key": c["key"], "Content-Type": "application/ssml+xml",
             "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3", "User-Agent": "tts"})
        with urllib.request.urlopen(r, timeout=20) as a:
            return a.read()

    voice = STIMMEN.get(stimme, STIMMEN["klaus"])
    try:
        ton = hole(voice, STILE.get(stil) if "MAI" in voice else None)
        if ton:
            return ton
    except Exception as e:
        print(f"Hugo-Stimme {voice}: {e}")
    return hole("de-DE-FlorianMultilingualNeural", None)


def _bytes(h, daten, typ, cache="no-store"):
    h.send_response(200)
    h.send_header("Content-Type", typ)
    h.send_header("Cache-Control", cache)
    h.send_header("Content-Length", str(len(daten)))
    h.end_headers()
    h.wfile.write(daten)


def get(h, pfad):
    """True, wenn die Anfrage zu Hugo gehoert."""
    if pfad in ("/hugo", "/hugo.webmanifest"):
        datei, typ = (("hugo.html", "text/html; charset=utf-8") if pfad == "/hugo"
                      else ("hugo.webmanifest", "application/manifest+json"))
        with open(f"{WS}/mission-control/{datei}", "rb") as f:
            _bytes(h, f.read(), typ)
    elif re.fullmatch(r"/hugo-img/[a-z0-9-]+\.(jpg|png)", pfad):
        try:
            with open(f"{WS}/mission-control{pfad}", "rb") as f:
                _bytes(h, f.read(), "image/png" if pfad.endswith("png") else "image/jpeg", "max-age=86400")
        except FileNotFoundError:
            h.send_error(404)
    elif pfad == "/api/hugo/state":
        h._send_json(laden())
    elif pfad == "/api/hugo/token":
        try:
            h._send_json(token())
        except Exception as e:
            h._send_json({"error": str(e)}, 503)
    else:
        return False
    return True


def post(h, pfad, body):
    if not pfad.startswith("/api/hugo/"):
        return False
    was = pfad[len("/api/hugo/"):]
    try:
        if was == "save":
            with LOCK:
                s = laden()
                for k in ("name", "rolle"):
                    if str(body.get(k) or "").strip():
                        s[k] = str(body[k]).strip()[:600]
                if body.get("stimme") in STIMMEN:
                    s["stimme"] = body["stimme"]
                if body.get("avatar") in range(1, 7):
                    s["avatar"] = body["avatar"]
                speichern(s)
            h._send_json(s)
        elif was == "neu":
            with LOCK:
                s = laden()
                s["verlauf"], s["woerter"] = [], []
                speichern(s)
            h._send_json(s)
        elif was == "foto":
            h._send_json(foto(body["bild"]))
        elif was == "tts":
            _bytes(h, sprechen(str(body.get("text", "")), body.get("stil"), laden()["stimme"]), "audio/mpeg")
        elif was == "say":
            text = str(body.get("text") or "").strip()[:3000]
            if not text:
                h._send_json({"error": "Kein Text"}, 400)
                return True
            h.send_response(200)
            h.send_header("Content-Type", "text/event-stream; charset=utf-8")
            h.send_header("Cache-Control", "no-store")
            h.end_headers()
            gen = antworten(text)
            try:
                for d in gen:
                    h.wfile.write(f"data: {json.dumps(d, ensure_ascii=False)}\n\n".encode())
                    h.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                print(f"Hugo: {e}")
                h.wfile.write(f"data: {json.dumps({'error': str(e)})}\n\n".encode())
            finally:
                gen.close()
        else:
            h.send_error(404)
    except (BrokenPipeError, ConnectionResetError):
        pass
    except Exception as e:
        print(f"Hugo {was}: {e}")
        h._send_json({"error": str(e)[:200]}, 500)
    return True
