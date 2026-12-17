#!/usr/bin/env python3
"""Klassenhymne-Download per itslearning (Video mp4 + Audio mp3) in beide Kurse (I + II) einer Klasse.

Aufruf:  itslearning_post_klassensong.py <7d|7b|7a|7c> [--dry]
  --dry  : nur Datei suchen, mp3 extrahieren/Namen zeigen, Texte ausgeben - KEIN Login, KEIN Senden.

Ablauf: mp4 der Klasse in D:\\OneDrive\\Dokumente\\Office\\KI\\Schüler Projekte\\Songs suchen
(Dateiname enthaelt Klasse; sonst die einzige/neueste mp4 von HEUTE, wenn eindeutig), mp3 daneben
extrahieren (ffmpeg 192k, ID3-Titel), beide in Staging-Kopien mit eindeutigen Namen
("Klassenhymne 7d Video" / "Klassenhymne 7d Audio" - die Namen duerfen kein Teilstring voneinander
sein, sonst greift der Ressource-Dialog falsch), in Kurs I + II hochladen und je Kurs posten.
Mechanik (Login/Upload/Post/Verifikation) = itslearning_post_kurstag.py (importiert).
Ergebnis -> MP-Jobs (job_status), kein Telegram. Bei Mehrdeutigkeit/fehlender Datei: NICHT posten.
"""
import datetime
import glob
import os
import shutil
import subprocess
import sys

sys.path.insert(0, "/home/bolla/workspace/scripts")
from job_status import report

SONGS = "/mnt/d/OneDrive/Dokumente/Office/KI/Schüler Projekte/Songs"
STAGE = "/tmp/klassensong_stage"
# Kurs-IDs (Schuljahr 26/27): 7a I=190735 7a II=190738 7b I=190741 7b II=190743 7d I=190860 7d II=190877
KURSE = {
    "7d": [(190860, "7d I"), (190877, "7d II")],
    "7b": [(190741, "7b I"), (190743, "7b II")],
    "7a": [(190735, "7a I"), (190738, "7a II")],
    "7c": [(190861, "7c I"), (190878, "7c II")],
}
SIGNATUR = "\n\nLiebe Grüße\nChris Mandel"
TEXTE = {
    "7d": ("🎄🎶 Liebe 7d, wir haben es geschafft: Eure ganz eigene Klassenhymne ist fertig! 🎉 "
           "Ihr habt sie heute mit euren Ideen und Zurufen selbst mitgebaut – und sie klingt richtig gut. "
           "Ihr findet sie hier gleich zweimal: 📹 als Video (mp4) und 🎧 als reinen Song (mp3) zum Anhören auf dem Handy oder Laptop. "
           "So geht's: Datei anklicken → herunterladen → Boxen an und genießen! 🔊 "
           "Spielt sie ruhig euren Eltern und Freunden vor – und denkt dran: Das ist euer Song! ✨"),
    "7b": ("🎶🎄 Hallo liebe 7b! Eure Klassenhymne ist fertig – und ihr habt sie live mitgebaut! 🎉 "
           "Mit euren Stil-Wünschen und Zurufwörtern ist daraus euer ganz eigener Weihnachtssong geworden. "
           "Hier könnt ihr ihn gleich doppelt herunterladen: 📹 als Video (mp4) und 🎧 als Audio (mp3) zum Hören unterwegs. "
           "So geht's: Datei anklicken → herunterladen → Lautstärke hoch! 🔊 "
           "Viel Spaß mit eurer Hymne – ihr könnt stolz drauf sein! 🌟"),
    "7c": ("🎶😎 Liebe 7c, heute fällt der Unterricht aus – aber ganz ohne Geschenk lassen wir euch nicht zurück! 🎁 "
           "Weil wir keine Hymne live mit euch bauen konnten, haben Bolla (mein KI-Assistent 🤖🐾) und ich euch kurzerhand eure ganz eigene Klassenhymne geschrieben – mit einem ordentlichen Schuss Phonk, Cowbell und Weihnachtsstimmung. 🔔🔥 "
           "Ihr bekommt sie zweimal: 📹 als Video (mp4) und 🎧 als reinen Song (mp3). "
           "So geht's: Datei anklicken → herunterladen → Boxen an und Kopf wippen! 🔊 "
           "Falls ihr euch darin wiedererkennt: Das ist Absicht. 😄 Ein frohes Fest und bis bald! ✨"),
    "7a": ("🎄🎤 Liebe 7a, jetzt gibt's was auf die Ohren: Eure Klassenhymne ist fertig! 🎉 "
           "Ihr habt sie heute selbst mitentwickelt, und herausgekommen ist euer ganz persönlicher Weihnachtssong. "
           "Ihr bekommt ihn zweimal: 📹 als Video (mp4) und 🎧 als Audio (mp3), damit ihr ihn überall anhören könnt. "
           "So geht's: Datei anklicken → herunterladen → Boxen an und mitsingen! 🔊 "
           "Viel Freude damit – ein frohes Fest schon mal vorab! ✨"),
}


def finde_mp4(klasse):
    alle_roh = sorted(glob.glob(os.path.join(SONGS, "**", "*.mp4"), recursive=True))
    # Sicherheitsnetz (Chris 14.12.2026): Platzhalter-Dateien (alt) werden NIE gepostet -> nur mp4 von heute ab 07:00
    grenze = datetime.datetime.combine(datetime.date.today(), datetime.time(7, 0)).timestamp()
    alle = [f for f in alle_roh if os.path.getmtime(f) >= grenze]
    if not alle and alle_roh:
        return None, "nur alte Platzhalter-mp4 im Ordner (nicht von heute ab 07:00) - nichts gepostet: " + ", ".join(os.path.basename(f) for f in alle_roh)
    mit_klasse = [f for f in alle if klasse.lower() in os.path.basename(f).lower()]
    if len(mit_klasse) == 1:
        return mit_klasse[0], None
    if len(mit_klasse) > 1:
        return None, f"mehrdeutig, {len(mit_klasse)} mp4 mit '{klasse}' im Namen: " + ", ".join(os.path.basename(f) for f in mit_klasse)
    heute = datetime.date.today()
    von_heute = [f for f in alle if datetime.date.fromtimestamp(os.path.getmtime(f)) == heute]
    # Fix 17.12.2026: Dateien, die eindeutig zu einer ANDEREN Klasse gehoeren (7a/7b/7c/7d im Namen), nie als Fallback nehmen
    von_heute = [f for f in von_heute if not any(k in os.path.basename(f).lower() for k in ('7a', '7b', '7c', '7d'))]
    if len(von_heute) == 1:
        return von_heute[0], None
    if not alle:
        return None, "keine mp4 im Songs-Ordner"
    return None, f"keine eindeutige mp4 fuer {klasse} ({len(von_heute)} von heute ohne Klassennamen)"


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry" in sys.argv
    if len(args) != 1 or args[0] not in KURSE:
        raise SystemExit("Aufruf: itslearning_post_klassensong.py <7d|7b|7a|7c> [--dry]")
    klasse = args[0]
    jid, jtitle = f"itsl-klassensong-{klasse}", f"itslearning: Klassenhymne {klasse}"
    if not dry:
        report(jid, jtitle, "laeuft", "sucht Song, extrahiert mp3, postet in Kurs I+II")

    mp4, fehler = finde_mp4(klasse)
    if fehler:
        print("❌", fehler)
        if not dry:
            report(jid, jtitle, "fehler", "NICHT gepostet: " + fehler)
        raise SystemExit(1)

    mp3 = os.path.splitext(mp4)[0] + ".mp3"
    if not os.path.isfile(mp3) or os.path.getmtime(mp3) < os.path.getmtime(mp4):
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp4, "-vn", "-c:a", "libmp3lame", "-b:a", "192k",
                            "-metadata", f"title=Klassenhymne {klasse}", mp3], capture_output=True, text=True)
        if r.returncode != 0 or not os.path.isfile(mp3):
            msg = "mp3-Extraktion fehlgeschlagen: " + r.stderr[-200:]
            print("❌", msg)
            if not dry:
                report(jid, jtitle, "fehler", msg)
            raise SystemExit(1)
    print(f"mp4: {mp4}\nmp3: {mp3}")

    shutil.rmtree(STAGE, ignore_errors=True)
    os.makedirs(STAGE)
    v_name, a_name = f"Klassenhymne {klasse} Video", f"Klassenhymne {klasse} Audio"
    files = []
    for name, ext, src in ((v_name, ".mp4", mp4), (a_name, ".mp3", mp3)):
        dst = os.path.join(STAGE, name + ext)
        shutil.copy2(src, dst)
        files.append({"path": dst, "basename": name, "filename": name + ext})
    text = TEXTE[klasse] + SIGNATUR
    print("Dateien:", [f["filename"] for f in files], "Kurse:", KURSE[klasse])
    print("Text:\n" + text)
    if dry:
        shutil.rmtree(STAGE, ignore_errors=True)
        print("\n--dry: nichts gesendet.")
        return

    import itslearning_post_kurstag as k
    from playwright.sync_api import sync_playwright
    results = []
    try:
        with sync_playwright() as p:
            browser, its = k.login(p)
            try:
                for cid, kuerzel in KURSE[klasse]:
                    ok, pct = k.mem_ok()
                    if not ok:
                        results.append((kuerzel, f"ABGEBROCHEN (Speicher {pct:.0f}%)"))
                        break
                    print(f"\n=== {kuerzel} ({cid}) ===")
                    if not k.upload_files(its, cid, files):
                        results.append((kuerzel, "UPLOAD FEHLGESCHLAGEN"))
                        continue
                    post_ok = k.post_message(its, cid, text, files)
                    for attempt in (2, 3):
                        if post_ok:
                            break
                        its.wait_for_timeout(10000)
                        k.files_present(its, cid, files, tries=3)
                        post_ok = k.post_message(its, cid, text, files)
                    results.append((kuerzel, "OK" if post_ok else "MITTEILUNG FEHLGESCHLAGEN"))
            finally:
                browser.close()
    except BaseException as e:
        report(jid, jtitle, "fehler", f"Abbruch {e!r}"[:300])
        raise
    finally:
        shutil.rmtree(STAGE, ignore_errors=True)
    for kz, st in results:
        print(f"{kz}: {st}")
    if len(results) == len(KURSE[klasse]) and all(s == "OK" for _, s in results):
        report(jid, jtitle, "ok", "gepostet (mp4 + mp3) in " + ", ".join(kz for kz, _ in results))
    else:
        report(jid, jtitle, "fehler", "; ".join(f"{kz}: {st}" for kz, st in results) or "kein Kurs bearbeitet")


if __name__ == "__main__":
    main()
