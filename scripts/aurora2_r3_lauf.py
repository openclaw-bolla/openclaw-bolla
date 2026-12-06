#!/usr/bin/env python3
"""AURORA II — R3 (Kontinuitaet nach Ueberarbeitung) Kap. 37 -> 25 (Chris-Go 07.12.2026, nachdem er bis Kap. 37 gelesen hat).
Baut auf aurora2_qualitaet_lauf auf (Gate/Policy, Manifest, blaue Einschuebe, Backup je Kapitel). Ergebnisse: ei-qr3-<kap>-*.
Stopp: touch /tmp/aurora_r3_stop. Status: MP Jobs 'aurora2-r3' + logs/aurora2_r3.log. Hinweise: scratch/r3_20261207/BERICHT_hinweise.md"""
import datetime as dt, fcntl, os, sys
sys.path.insert(0, "/home/bolla/workspace/scripts")
import aurora2_qualitaet_lauf as q

W = q.W
q.OUT = f"{W}/scratch/r3_20261207"; os.makedirs(f"{q.OUT}/leer", exist_ok=True)
q.LOG = f"{W}/logs/aurora2_r3.log"
q.STOP = "/tmp/aurora_r3_stop"
q.LOCK = "/tmp/aurora_r3.lock"
q.DAY0 = dt.date(2000, 1, 1)                      # kein Gate-Override: Policy-Standard
q.JOB = ("aurora2-r3", "AURORA II R3 Kontinuität Kap. 25–37")
q.PHASEN = [("r3", range(37, 24, -1), "opus", 8, False, "R3 Kontinuität", None)]
q.hinweis_phase = lambda: None

ZEIT = """ZUSAETZLICH — BEREITS ENTSCHIEDENE ZEITLEISTE (nicht als Fehler melden, nicht aendern):
- Letzte Mittelung eingestellt 27.11. (Kopf-Zaehlungen 'seit drei/sechs/elf/achtzehn/zwanzig Tagen' in Kap. 25-29 sind danach gerechnet).
- Kap. 28: Anhoerung Dienstag 15.12.; Wessel ist seit Dienstag 15.12. Verfahrenspfleger (Beschluss vom Dienstag).
- AURORA springt in der Nacht auf den 17.12. gegen 03:06 auf neun Jahre (Kap. 29 steht am 17.12.; Kap. 30 laeuft 17.12. 10:24 bis 18.12. 05:59; Kap. 31 beginnt 18.12. 06:01; Kap. 32: 23.12. 'seit sechs Tagen', 27.12. 'zehn Tage minus 26 Minuten').
- Halle B, 18.12. 23:40 (Kap. 31): 'Wenn man mich ließe, würde ich hier nie wieder weggehen.' Puffer 23:44.
- Gueruelyuez hat 23 Dienstjahre, die neunzehn gehoeren Herrn Pohl. Das Kaestchen am Pruefkoffer steckt seit 16.12.
ZIEL DIESES LAUFS (R3): Der Autor hat dieses Kapitel gerade gelesen und freigegeben. Suche NUR noch echte Restfehler nach der Ueberarbeitung: Zahlen, Daten, Uhrzeiten, Namen, wer-weiss-was, Zeitformen, Bezuege zwischen eingefuegten Saetzen und Umgebung, Wortwiederholungen in eingefuegten Stellen. Kleinstmoegliche Eingriffe; im Zweifel kein Fund."""
_orig = q.aufgabe
q.aufgabe = lambda ph, d, i, n, maxf: _orig("kont", d, i, n, maxf).replace("Antworte NUR als JSON", ZEIT + "\n\nAntworte NUR als JSON", 1)

_anw = q.anwenden
def anwenden_lock(*a, **k):
    with open("/tmp/aurora_korrektur.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        return _anw(*a, **k)
q.anwenden = anwenden_lock

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--prompt":
        n = int(sys.argv[2]); d = q.load()
        i = next(x for x, k in enumerate(d["kapitel"]) if k["titel"].startswith(f"Kapitel {n}:"))
        p = q.aufgabe("r3", d, i, n, 8); print(len(p), "Zeichen"); print(p[:1800]); print("....."); print(p[p.index("ZUSAETZLICH"):][:2600]); sys.exit()
    q.main()
