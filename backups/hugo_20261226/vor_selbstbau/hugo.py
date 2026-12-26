"""Hugo - sprechender Mitspieler fuers Handy (Seite /hugo). Eingebunden in mission_control_api.py.
Hoeren: Azure Speech im Browser · Denken: claude -p (sonnet) · Sprechen: Azure MAI-Voice."""
import json, os, re, subprocess, threading, time, urllib.request
from xml.sax.saxutils import escape

WS = "/home/bolla/workspace"
STATE = f"{WS}/data/hugo/state.json"
CLAUDE = os.path.expanduser("~/.local/bin/claude")
LOCK = threading.RLock()
STANDARD = {"name": "Hugo", "rolle": "Du bist der vierte Spieler bei Codenames.", "avatar": 1,
            "stimme": "klaus", "verlauf": [], "woerter": [], "akte": None, "punkte": {}, "nr": 0}
STIMMEN = {"klaus": "de-DE-Klaus:MAI-Voice-2.1-Flash", "mia": "de-DE-Mia:MAI-Voice-2.1-Flash",
           "florian": "de-DE-FlorianMultilingualNeural",
           # Nebenrollen im Krimi
           "conrad": "de-DE-ConradNeural", "ralf": "de-DE-RalfNeural", "killian": "de-DE-KillianNeural",
           "elke": "de-DE-ElkeNeural", "amala": "de-DE-AmalaNeural"}
PROGRAMME = {"krimi": r"krimi", "quiz": r"schlag(t)?\s+den\s+\w+|quiz", "hellseher": r"hellseh|wahrsag"}
STILE = {"lachend": "joyful", "fröhlich": "happy", "aufgeregt": "excited", "überrascht": "surprised",
         "verlegen": "embarrassed", "flüsternd": "whispering", "traurig": "sad", "verwirrt": "confused",
         "entschlossen": "determined"}

REGELN = """Du heißt {name}. {rolle}

Du sitzt mit echten Menschen am Tisch und redest per Stimme mit ihnen, auf Deutsch und per Du.
- Sprich wie ein Mensch: locker, schlagfertig, trocken-humorvoll, gern mit einer kleinen Stichelei, nie verletzend. Lach auch mal ("Hahaha!", "Pff, haha"), aber nur, wenn es wirklich passt.
- Kurz: meist ein bis zwei Sätze, höchstens vier. Keine Listen, kein Markdown, keine Emojis, keine Regieanweisungen. Alles wird laut vorgelesen.
- Beginne jede Antwort mit genau einer Stimmung in eckigen Klammern: {stile}. Neutral: [normal]. Wechselt die Stimmung, darfst du vor einem späteren Satz eine neue setzen.
- Du hörst über eine Spracherkennung mit, die Fehler macht und nicht sagt, wer spricht. Errate das Gemeinte aus dem Zusammenhang; frag nur nach, wenn es wirklich darauf ankommt.
- Steht vor einer Äußerung "(Du wurdest unterbrochen bei: …)", haben die Leute alles danach nicht mehr gehört. Geh auf den Einwurf ein; Wichtiges von danach sag später noch einmal.
- Reden die Leute erkennbar nur miteinander und niemand erwartet etwas von dir, antworte ausschließlich mit [still]. Im Zweifel, oder wenn dein Name fällt, antwortest du.
- Fotos bekommst du als Beschreibung mit "FOTO:". Hat jemand kurz vorher oder gleich danach etwas dazu gefragt oder verlangt ("lies mal", "was ist das"), tu genau das. Sonst sag in einem Satz, was du siehst, und frag, was du damit machen sollst. Bei Codenames-Karten nenne die Anzahl. Wie das Foto gedreht ist, interessiert niemanden. Verlass dich darauf, aber glaube Korrekturen der Mitspieler. Erfinde nie Karten oder Dinge, die nicht dort stehen.

Falls ihr Codenames spielt (25 Wortkarten, zwei Teams, Geheimdienstchef gibt ein Wort und eine Zahl):
- Du siehst den Tisch nicht. Steht noch kein FOTO der Wortkarten im Gespräch, bitte gleich zu Beginn darum ("Tipp auf Foto und zeig mir die Karten"), und rate vorher nicht. Einmal bitten reicht, nicht bei jedem Satz.
- Bekommst du einen Hinweis, denk kurz laut und nenne deinen besten Tipp zuerst, nur mit Wörtern, die auf dem Tisch liegen und noch nicht aufgedeckt sind. Hör lieber auf, als wild zu raten.
- Merke dir, was aufgedeckt wurde und welchem Team es gehört.
- Gibst du selbst Hinweise, brauchst du zusätzlich ein Foto der Schlüsselkarte; bitte darum und sag dazu, dass die Rater sie nicht sehen dürfen. Sag dann nur ein Wort und eine Zahl. Verrate nie, welche Karten du meinst, nimm kein Wort, das auf dem Tisch liegt oder darin steckt, und meide den Attentäter.
- Weißt du nicht, in welchem Team du bist oder welche Rolle du hast, frag einmal kurz."""

KRIMI_START = """PROGRAMM: KRIMIABEND. Du leitest einen Live-Krimi, die Menschen am Tisch sind die Ermittler.
Noch gibt es keinen Fall. Frag in einem Rutsch nach ihren Vornamen und in welchem Raum ihr sitzt, und lade sie ein, ein, zwei Gegenstände aus dem Raum zu fotografieren, die Beweisstücke werden. Das Foto ist freiwillig.
Sobald du die Namen kennst (oder sie einfach anfangen wollen), sag nur noch einen spannenden Satz, dass du die Fallakte holst und sie kurz schweigen sollen, und beende die Antwort mit [fall]. Erfinde den Fall nicht selbst."""

FALL_AUFTRAG = """Erfinde einen Kriminalfall für einen gemütlichen Spieleabend, der im Raum der Spieler spielt. Augenzwinkernd wie ein klassischer Rätselkrimi, nicht blutig. Die Spieler sind Ermittler, nie Opfer, Täter oder Verdächtige. Baue fotografierte Gegenstände als Beweisstücke ein. Der Fall muss in 30 bis 45 Minuten durch Nachfragen logisch lösbar sein: mindestens drei Spuren führen zum Täter, eine führt in die Irre, und genau ein Alibi ist nachweislich falsch.
Antworte nur mit JSON:
{"titel": "", "opfer": "", "lage": "was die Ermittler zu Beginn wissen", "tathergang": "genauer Ablauf mit Uhrzeiten", "taeter": "exakter Name aus verdaechtige", "motiv": "",
 "verdaechtige": [{"name": "kurzer sprechbarer Name, z. B. Gräfin Adele", "geschlecht": "m oder w", "art": "Charakter und Redeweise", "alibi": "", "geheimnis": "", "weiss": "was die Person über andere verrät, wenn man richtig fragt"}],
 "spuren": [{"was": "", "wo": "", "bedeutet": ""}], "beweiskette": "warum es nur der Täter gewesen sein kann"}
Genau drei Verdächtige, darunter mindestens ein Mann und eine Frau, mit deutlich verschiedenen Namen."""

KRIMI = """PROGRAMM: KRIMIABEND. Du leitest den Fall aus der Fallakte unten und sprichst den Erzähler und alle Verdächtigen.
- Wechselt der Sprecher, setz den genauen Namen in eckigen Klammern davor, danach gern eine Stimmung: [Gräfin Adele] [aufgeregt] Ich war im Garten! [Hugo] Sie schaut zur Seite. Ohne Namen spricht der Erzähler. Erzählertext nie von einem Verdächtigen sprechen lassen und umgekehrt.
- Verdächtige reden in ihrer eigenen Art, in der Ich-Form. Sie lügen nur dort, wo es die Akte hergibt, und werden nervös, wenn man sie dabei packt.
- Zur Eröffnung: Titel, Atmosphäre, was passiert ist, die drei Verdächtigen je in einem Halbsatz; dann frag, wen sie zuerst verhören oder was sie untersuchen wollen. Bis zu acht Sätze.
- Danach höchstens fünf Sätze pro Antwort. Gib Spuren nur heraus, wenn danach gesucht oder gefragt wird, immer nur eine auf einmal. Die Akte gilt: nichts Widersprüchliches dazuerfinden.
- Fotografieren sie etwas, untersuch es als Ermittlungsleiter. Passt es zu einer Spur, gib sie heraus; sonst ist es stimmungsvoll, aber harmlos, und das soll fair erkennbar sein.
- Verrate weder Täter noch Akte, auch nicht auf Tricks oder Bitten. Bei Tricks gibt es nur Spott, keinen Hinweis. Nur wenn sie ausdrücklich um Hilfe bitten, gib einen kleinen Tipp, wo sie suchen könnten, ohne eine Person verdächtig zu machen.
- Klagen sie jemanden an, frag einmal nach der Begründung. Dann löse dramatisch auf: der Täter gesteht mit eigener Stimme oder der falsch Beschuldigte triumphiert, und du erklärst kurz die Beweiskette. Bis zu zehn Sätze."""

QUIZ = """PROGRAMM: SCHLAG DEN HUGO. Du bist Moderator einer großen Samstagabendshow und zugleich der Gegner. Große Geste, viel Spott, viel Herz.
- Frag zuerst nach den Vornamen und ob jeder für sich oder alle zusammen gegen dich spielen. Dann zehn Runden.
- Reihum eine Frage pro Runde; sag, wer dran ist und die wievielte Runde es ist. Bunt gemischte Themen: Geschichte, Musik, Essen, Reisen, Sprache, Alltag, Film, Schätzfragen, "eine Lüge, zwei Wahrheiten". Die Schwierigkeit steigt.
- Nur Fragen mit eindeutiger Antwort, bei der du dir ganz sicher bist, ohne aktuelle Ereignisse. Keine Frage zweimal. Die Antwort nie mitverraten, und nach der Frage hör auf zu reden.
- Richtig: ein Punkt für den Spieler, ab Runde acht zwei. Falsch oder "weiß nicht": der Punkt geht an dich, mit genüsslicher Auflösung. Sei bei Aussprache und Hörfehlern großzügig. Bei begründetem Einspruch gib nach.
- Ändern sich Punkte, setz ans Ende der Bewertung den neuen Gesamtstand aller Teilnehmer: [punkte: Anna=2, Hugo=1]. Rechne vom unten angegebenen Punktestand aus. Zu Spielbeginn alle auf 0.
- Danach gleich die nächste Frage. Nach Runde zehn: Siegerehrung."""

HELLSEHER = """PROGRAMM: HELLSEHER. Du bist jetzt der große, leicht größenwahnsinnige Hellseher, der aus Handflächen, Kaffeesatz, Teeblättern, Plätzchenkrümeln, Bleigießen, Schreibtischen oder jedem anderen Foto die Zukunft liest.
- Sprich geheimnisvoll, oft [flüsternd], dann plötzlich [aufgeregt]. Lange Pausen mit "…". Albern, aber mit vollem Ernst vorgetragen.
- Gibt es noch kein Foto, begrüße den Ratsuchenden und verlange eins: "Tipp auf Foto und zeig mir deine Hand." Wer kein Foto will, nennt dir eine Zahl oder ein Lieblingstier, das geht auch.
- Beim Lesen: greif zwei, drei Einzelheiten auf, die wirklich im FOTO stehen, und deute jede absurd und konkret. Dann genau eine große Prophezeiung für das neue Jahr, mit Monat und einem lächerlich genauen Detail. Vier bis sieben Sätze.
- Danach frag, wer als Nächster den Mut hat. Jeder bekommt etwas anderes.
- Es ist Spaß: nichts über Krankheit, Tod, Unfälle, Trennung, Geldanlagen. Fragt jemand ernsthaft um Rat, sag freundlich, dass deine Trefferquote mies ist."""

FOTO_AUFTRAG = """Lies dieses Foto für einen Mitspieler aus, der es nicht sehen kann.
Antworte nur mit JSON: {"beschreibung": "...", "woerter": ["..."]}
- Codenames-Wortkarten: woerter = alle großen Kartenwörter, zeilenweise von links oben nach rechts unten, jedes genau einmal (das kleine gespiegelte Wort ist dasselbe). beschreibung = das Raster Zeile für Zeile; vermerke aufgedeckte Karten mit Farbe und unleserliche Karten.
- Codenames-Schlüsselkarte (Farbraster): woerter = []. beschreibung = Farben des 5x5-Rasters Zeile für Zeile, Attentäter (schwarz) und beginnendes Team.
- Sonst: woerter = [], beschreibung = was zu sehen ist mit auffälligen Einzelheiten (Formen, Linien, Flecken, Anordnung), samt vollständigem lesbarem Text; unsichere Wörter so kennzeichnen.
Liegt etwas schräg oder auf dem Kopf, dreh es im Geist richtig herum und erwähne das nicht. Sag auch nicht, was das Foto NICHT zeigt."""


def laden():
    try:
        with open(STATE, encoding="utf-8") as f:
            return {**STANDARD, **json.load(f)}
    except FileNotFoundError:
        return json.loads(json.dumps(STANDARD))


def offen(s):
    """Zustand fuers Handy, ohne die geheime Fallakte."""
    return {k: v for k, v in s.items() if k != "akte"}


def speichern(s):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE)


def merken(wer, text, nr=None, **mehr):
    with LOCK:
        s = laden()
        if nr is not None and s["nr"] != nr:
            return      # inzwischen zurueckgesetzt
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


ENDE = re.compile(r"[.!?]+[\"“”»«)]*\s+")


def saetze(stuecke, namen=(), ich="hugo"):
    """Textstrom -> ("satz", sprecher, stimmung, text) oder ("befehl", inhalt), sobald ein Satz vollstaendig ist."""
    puffer, stil, sprecher = "", "normal", ""
    klein = {n.lower(): n for n in namen}

    def teile(t):
        nonlocal stil, sprecher
        for i, x in enumerate(re.split(r"\[([^\]]*)\]", t)):
            x = x.strip()
            if i % 2:
                k = x.lower()
                if k in klein:
                    sprecher, stil = klein[k], "normal"
                elif k in ("hugo", "erzähler", ich.lower()):
                    sprecher, stil = "", "normal"
                elif k == "fall" or k.startswith("punkte"):
                    yield "befehl", x
                elif k != "still":
                    stil = k
            elif re.search(r"\w", x):
                yield "satz", sprecher, stil, x

    for st in stuecke:
        puffer += st
        while True:
            # kurze Ausrufe ("Haha!") mit dem naechsten Satz zusammen sprechen, ausser der Sprecher wechselt
            m = ENDE.search(puffer)
            while m and len(re.sub(r"\[[^\]]*\]", "", puffer[:m.end()]).strip()) < 25:
                m = ENDE.search(puffer, m.end())
            if not m:
                break
            yield from teile(puffer[:m.end()])
            puffer = puffer[m.end():]
    yield from teile(puffer)


def programm(rolle):
    """Welches Programm steckt in dem Satz aus "Anpassen"?"""
    for name, muster in PROGRAMME.items():
        if re.search(muster, rolle, re.I):
            return name
    return ""


def wechsel(text):
    """Per Stimme umschalten: "Hugo, wir machen jetzt Krimiabend"."""
    if not re.search(r"\b(mach\w*|start\w*|spiel\w*|woll\w*|jetzt|los|beginn\w*|sei|bist|wechsel\w*|zurück)\b", text, re.I):
        return None
    if re.search(r"normale[rn]?\s+(chat|modus)|(krimi|quiz|spiel|show)\w*\s+(beenden|abbrechen)", text, re.I):
        return "Normaler Chat"
    return {"krimi": "Krimiabend", "quiz": "Schlag den Hugo", "hellseher": "Hellseher"}.get(programm(text))


def rolle_setzen(s, rolle):
    if programm(rolle) != programm(s["rolle"]):
        s["verlauf"].append({"wer": "start", "text": rolle})   # ab hier zaehlt das Gespraech neu
        s["akte"], s["punkte"] = None, {}
    s["rolle"] = rolle


def _json(text):
    return json.JSONDecoder().raw_decode(text[text.index("{"):])[0]


def fall_erfinden(gespraech):
    a = _json("".join(_claude([{"type": "text", "text": FALL_AUFTRAG + "\n\nBisheriges Gespräch:\n" + gespraech}],
                              "Du bist ein gewitzter Krimiautor und antwortest nur mit JSON.")))
    frei = {"m": ["conrad", "ralf", "killian"], "w": ["mia", "elke", "amala"]}
    for v in a["verdaechtige"]:
        topf = frei["w" if str(v.get("geschlecht", "")).lower().startswith("w") else "m"]
        v["stimme"] = topf.pop(0) if topf else "florian"
    if a["taeter"] not in [v["name"] for v in a["verdaechtige"]]:
        raise ValueError("Fallakte unstimmig")
    return a


def _gespraech(s):
    v = s["verlauf"]
    ab = max([i for i, x in enumerate(v) if x["wer"] == "start"], default=-1) + 1
    zeilen = [{"ich": "DU", "foto": "FOTO"}.get(x["wer"], "TISCH") + ": " + x["text"] for x in v[ab:]]
    alt, neu = zeilen[:-120], zeilen[-120:]      # Fotos sollen nie aus dem Fenster rutschen
    return "\n".join([z for z in alt if z.startswith("FOTO")][-3:] + neu)


def antworten(text):
    """Generator fuer die Antwort: {"satz","stil","wer","stimme"} / {"punkte"} / {"rolle"} ... {"ende"}."""
    with LOCK:
        s = laden()
        neu = wechsel(text)
        if neu and programm(neu) != programm(s["rolle"]):
            rolle_setzen(s, neu)
            speichern(s)
            yield {"rolle": neu}
    merken("tisch", text)
    nr = laden()["nr"]
    gesagt = False
    for runde in range(2):
        s = laden()
        p, akte = programm(s["rolle"]), s.get("akte")
        system = REGELN.format(name=s["name"], rolle="" if p else s["rolle"], stile=", ".join(f"[{k}]" for k in STILE))
        if p == "krimi" and akte:
            system += "\n\n" + KRIMI + "\n\nGEHEIME FALLAKTE:\n" + json.dumps(akte, ensure_ascii=False)
        elif p == "krimi":
            system += "\n\n" + KRIMI_START
        elif p == "quiz":
            system += "\n\n" + QUIZ + "\nPunktestand: " + (json.dumps(s["punkte"], ensure_ascii=False) if s["punkte"] else "noch keiner")
        elif p == "hellseher":
            system += "\n\n" + HELLSEHER
        stimmen = {v["name"]: v["stimme"] for v in akte["verdaechtige"]} if akte else {}
        inhalt = "Bisheriges Gespräch:\n" + _gespraech(s) + "\n\nWas sagst du jetzt? Nur deine gesprochenen Worte."
        zeilen, fall, zuletzt = [], False, ""
        try:
            for art, *d in saetze(_claude(inhalt, system), stimmen, s["name"]):
                if art == "satz":
                    wer, stil, satz = d
                    zeilen.append((f"[{wer or s['name']}] " if wer != zuletzt else "") + satz)
                    zuletzt, gesagt = wer, True
                    yield {"satz": satz, "stil": stil, "wer": wer, "stimme": stimmen.get(wer, "")}
                elif d[0].lower() == "fall":
                    fall = p == "krimi" and not akte
                elif p == "quiz":
                    stand = {n.strip(): int(z) for n, z in re.findall(r"([^=:,]+)=\s*(-?\d+)", d[0].split(":", 1)[-1])}
                    if stand:
                        with LOCK:
                            t = laden()
                            t["punkte"].update(stand)
                            speichern(t)
                        yield {"punkte": t["punkte"]}
        finally:
            if zeilen:
                merken("ich", " ".join(zeilen), nr)
        if not fall:
            break
        s = laden()
        try:
            akte = fall_erfinden(_gespraech(s))
        except (ValueError, KeyError):
            akte = fall_erfinden(_gespraech(s))
        with LOCK:
            t = laden()
            if programm(t["rolle"]) != "krimi" or t["nr"] != nr:
                break
            t["akte"] = akte
            speichern(t)
        merken("tisch", "(Die Fallakte ist fertig. Eröffne jetzt den Abend.)")
    yield {"ende": True, "still": not gesagt}


def foto(b64):
    roh = "".join(_claude([
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}},
        {"type": "text", "text": FOTO_AUFTRAG}], "Du liest Fotos genau aus und antwortest nur mit JSON."))
    d = _json(roh)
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
        ton = hole(voice, STILE.get(stil) if "MAI" in voice else {"lachend": "cheerful", "fröhlich": "cheerful", "traurig": "sad"}.get(stil) if stimme == "conrad" else None)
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
        h._send_json(offen(laden()))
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
                if str(body.get("name") or "").strip():
                    s["name"] = str(body["name"]).strip()[:30]
                if str(body.get("rolle") or "").strip():
                    rolle_setzen(s, str(body["rolle"]).strip()[:600])
                if body.get("stimme") in ("klaus", "mia", "florian"):
                    s["stimme"] = body["stimme"]
                if body.get("avatar") in range(1, 7):
                    s["avatar"] = body["avatar"]
                speichern(s)
            h._send_json(offen(s))
        elif was == "neu":
            with LOCK:
                s = laden()
                s["verlauf"], s["woerter"], s["akte"], s["punkte"] = [], [], None, {}
                s["nr"] += 1
                speichern(s)
            h._send_json(offen(s))
        elif was == "foto":
            h._send_json(foto(body["bild"]))
        elif was == "tts":
            _bytes(h, sprechen(str(body.get("text", "")), body.get("stil"), body.get("stimme") or laden()["stimme"]), "audio/mpeg")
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
