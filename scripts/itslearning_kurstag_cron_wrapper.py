#!/usr/bin/env python3
"""Cron-Wrapper: startet itslearning_post_kurstag.py und meldet das Ergebnis per Telegram
(Regel: Cron-Jobs melden immer, ob vollzogen - siehe [[feedback_cron_nur_nach_freigabe_mit_rueckmeldung]])."""
import datetime, glob, json, os, subprocess, sys, urllib.request

# Nur am freigegebenen Tag posten (Cron-Zeile kaeme sonst jedes Jahr wieder). Von Hand nachholen: --jetzt
VERSANDTAG = "2027-01-05"
if datetime.date.today().isoformat() != VERSANDTAG and "--jetzt" not in sys.argv:
    raise SystemExit(f"Heute ist nicht der Versandtag {VERSANDTAG}, nichts gepostet.")

SCRIPT = "/home/bolla/workspace/scripts/itslearning_post_kurstag.py"
CFG = json.load(open("/home/bolla/workspace/config/telegram_bot.json"))


def tg(text):
    import sys; sys.path.insert(0, "/home/bolla/workspace/scripts"); from job_status import mc_meldung  # Chris 03.11.2026: kein Telegram mehr
    return mc_meldung('itsl-kurstag-post', 'itslearning: Kurstag-Mitteilungen posten', text)
    urllib.request.urlopen(urllib.request.Request(
        f"https://api.telegram.org/bot{CFG['bot_token']}/sendMessage",
        data=json.dumps({"chat_id": CFG["chris_id"], "text": text}).encode(),
        headers={"Content-Type": "application/json"}), timeout=20)


try:
    r = subprocess.run([sys.executable, SCRIPT], capture_output=True, text=True, timeout=3000)
    out = r.stdout + r.stderr
    print(out)
    summ = out.split("=== ZUSAMMENFASSUNG ===")[-1].strip() if "=== ZUSAMMENFASSUNG ===" in out else out[-600:]
    lines = [l for l in summ.splitlines() if ":" in l]
    ok = r.returncode == 0 and len(lines) >= 4 and all(l.strip().endswith(": OK") for l in lines)
    h = "/mnt/d/OneDrive/Dokumente/Office/7. Klassen/Handouts/"
    px, pdf = glob.glob(h + "09-*.pptx"), glob.glob(h + "Praktikum/09-*.pdf")
    if px and pdf and os.path.getmtime(px[0]) > os.path.getmtime(pdf[0]) + 60:
        summ += "\nHinweis: Die PPTX ist neuer als das gepostete PDF."
    tg(("✅ itslearning Kurstag 9 (I-Kurse): PDF + Praktikum + Mitteilung in allen 4 Kursen gepostet 🐾\n" if ok else
        "⚠️ itslearning Kurstag 9 (I-Kurse) NICHT sauber durch:\n") + summ[:900])
except Exception as e:
    tg(f"⚠️ itslearning Kurstag 9 Cron: Abbruch {e!r}"[:900])
