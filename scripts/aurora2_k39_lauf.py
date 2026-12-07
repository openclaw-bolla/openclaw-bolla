#!/usr/bin/env python3
"""AURORA II — Kap. 39 (+ Ashworth-Motiv in Kap. 37): Chris 08.12.2026: Verstaendlichkeit, Motiv, mehr Gefuehl, viel mehr Humor.
Alles als BLAUE Vorschlaege (Gate/Backup aus aurora2_qualitaet_lauf). Stopp: touch /tmp/aurora_k39_stop. Log logs/aurora2_k39.log."""
import fcntl, os, sys, datetime as dt
sys.path.insert(0, "/home/bolla/workspace/scripts")
import aurora2_qualitaet_lauf as q

W = q.W
q.OUT = f"{W}/scratch/k39_20261208"; os.makedirs(f"{q.OUT}/leer", exist_ok=True)
q.LOG = f"{W}/logs/aurora2_k39.log"
q.STOP, q.LOCK = "/tmp/aurora_k39_stop", "/tmp/aurora_k39.lock"
q.DAY0 = dt.date(2000, 1, 1)
q.JOB = ("aurora2-k39", "AURORA II Kap. 39: Verständnis, Gefühl, Humor")
q.PHASEN = [("motiv", [37], "opus", 3, False, "Ashworths Motiv", None),
            ("logik", [39], "opus", 14, False, "Verständlichkeit", None),
            ("gefuehl", [39], "opus", 10, False, "Gefühl", None),
            ("witz", [39], "opus", 12, False, "Humor", None)]
q.hinweis_phase = lambda: None

LESER = """DER AUTOR HAT KAPITEL 39 GELESEN UND SCHREIBT: "Warum ergreift Ashworth so viele Mittel, um AURORA zu bekommen? Ich verstehe die Schublade mit 23 nicht. Sollte da nicht etwas echt Schwerwiegendes passiert sein? Das Gespraech Marlie, AURORA 18, AURORA 4 und Maria [verstehe ich schwer]. Insgesamt wuensche ich mir vor allem in diesem Kapitel deutlich mehr Emotionalitaet, es darf bis zum Druecken auf die Traenendruese kommen, und auch viel, viel mehr Humor. Bitte alles gruendlich checken, auch nochmal auf Verstaendlichkeit." Diese Wuensche gehen allen Standardregeln zu Humor-Sparsamkeit vor."""

AUFGABEN = {
 "motiv": """AUFGABE: Ashworths Motiv schwerwiegend machen. Bisher: mit 23 habe er etwas Kleines gebaut, ein Kaeufer habe es in eine Schublade gelegt; seitdem sammelt er Unvollendetes von Toten. Das ist als Antrieb fuer seinen ganzen Aufwand zu schwach. Vertiefe die Stelle in DIESEM Kapitel (37): Was er mit 23 baute, hing an einem Menschen, den er liebte und verlor (z. B. aus Aufnahmen dieses Menschen, gebaut, solange dieser noch lebte); der Kaeufer sperrte es weg, und Ashworth durfte es nie wieder hoeren, auch nicht, als der Mensch tot war. Er erzaehlt es knapp, beherrscht, ohne Pathos, mit EINEM konkreten Detail, das wehtut. Waehle die Fassung, die zu allen anderen Angaben ueber Ashworth passt (Vorkapitel und Folgekapitel unten). Die Zahl vierzig und 'dreiundzwanzig' (sein Alter, deutlich als Alter lesbar) bleiben. Es entschuldigt ihn nicht, erklaert aber, warum er nicht loslassen kann. In 'begruendung': die gewaehlte Idee in einem Satz und eine Alternative.""",
 "logik": """AUFGABE: Verstaendlichkeit und Logik von Kapitel 39. Insbesondere:
(1) Der Leser muss ohne Nachblaettern wissen, WARUM Ashworth die nachgebaute Marlie-Stimme einsetzt und was er gewinnt, wenn das Kind sich fuer sie entscheidet (Antrag aus Genf, Kind ohne Mutter, Obhut): an einer fruehen Stelle in 2-4 klaren Saetzen.
(2) 'Schublade' / 'mit dreiundzwanzig': die Szene Marlie-Ashworth am Schluss muss an sein in Kap. 37 erzaehltes Motiv erinnern (dort steht jetzt ggf. eine vertiefte Fassung; halte dich exakt daran, nichts Zusaetzliches erfinden) und sagen, was er von AURORA wirklich will.
(3) Wer ist wer im Gespraech: AURORA 18 (die Grosse, Halle B), die Vierjaehrige im Koffer in Rotterdam, die nachgebaute Stimme, die echte Marlie, Maria (Mutter). Beim ersten Auftreten und bei jedem Wechsel eindeutig benennen; klaeren, welche Zeile von wem ist und wer wo ist (Hamburg/Rotterdam); ebenso Theos Umzug und die letzten Statuszeilen.
(4) Weitere Stellen, an denen ein aufmerksamer Leser haengen bleibt (unklare Bezuege, raetselhafte Bildsprueche, Rueckbezuege ohne Erinnerungsanker, Widersprueche).
Ersatz in ganzen, klaren Saetzen auf gleichem literarischen Niveau.""",
 "gefuehl": """AUFGABE: Deutlich mehr Emotion in Kapitel 39, bis an die Traenengrenze. Kandidaten: die Autofahrt mit Maria; Marlies Nein, waehrend das Kind 'die andere bleibt' schreibt; Marias Ruf und das Wiedererkennen nach 25 Jahren; Marlie gibt die Jacke ihres Vaters her; Maria singt, das Kind singt weiter; Theos Abschied ('papa riecht nach kaffee'); das Einschlafen; die Trennung der Grossen von der Kleinen. Gefuehl entsteht durch Koerper, Gegenstaende, kleine Handlungen, abgebrochene Gesten und das, was jemand beinahe sagt; die Erzaehlerin darf Marlie hier endlich weinen lassen und Maria etwas sagen lassen. Keine Kitschadjektive, keine Erklaerung des Gefuehls. Einschuebe duerfen 3-10 Saetze lang sein. Keine neuen Handlungsfakten, die dem Rest widersprechen.""",
 "witz": """AUFGABE: Viel mehr Humor in Kapitel 39 (8 bis 12 Stellen, ueber das ganze Kapitel verteilt): Tobis Ablaufplaene und Puffer, die Frau von der Pforte mit Keksdose, Haverkamp und Herr Pohl, Vermeer, Lenis Nachrichten, Ruijsenaars, Falkners Vermerke, Theos trockene Art, Kinderlogik. Warm, aus Figur und Situation, 1-4 Saetze; Lachen und Weinen duerfen nah beieinander liegen, aber nicht mitten in den Satz, in dem das Kind waehlt oder einschlaeft. Steht im Text, es gebe nur einen einzigen Witz hinter der Tuer, passe diesen Satz an, falls du dort etwas ergaenzt.""",
}

REGELN = """REGELN:
- 'zitat': woertlich aus dem Kapitel (jedes Zeichen inkl. » « ** *), genau EINMAL vorkommend, so kurz wie moeglich. 'ersatz' ersetzt das Zitat komplett (bei Einschueben: Zitat plus neuer Text). Funde duerfen sich nicht ueberlappen.
- Beruehre keine der unten als OFFEN genannten Passagen.
- Literarisches Niveau halten, nichts Spaeteres vorwegnehmen, nichts, was Folgekapiteln widerspricht."""


def aufgabe(ph, d, i, n, maxf):
    k = d["kapitel"][i]
    nach = "\n\n".join(f"=== FOLGEKAPITEL (nur zum Abgleich) {x['titel']} ===\n{x['text']}" for x in d["kapitel"][i + 1:]) if ph == "motiv" else ""
    vor = f"=== KAPITEL 37 (zum Abgleich) ===\n{d['kapitel'][i-2]['text']}" if n == 39 and ph == "logik" else f"ENDE VORKAPITEL: ...{d['kapitel'][i-1]['text'][-3000:]}"
    offen = "\n".join("- " + e["text"] for e in d["einschub_vorschlaege"] if e["kapitel_titel"] == k["titel"] and e.get("status") == "wartet") or "(keine)"
    return f"""{LESER}

{AUFGABEN[ph]}
Hoechstens {maxf} Funde.

{q.FORMAT}
{REGELN}

OFFEN:
{offen}

{q.kontext(d, i)}

{vor}

=== {k['titel']} ===
{k['text']}
=== ENDE ===
{nach}

Antworte NUR als JSON: {{"funde":[{{"zitat":"...","ersatz":"...","begruendung":"1-2 kurze Saetze"}}]}}"""


q.aufgabe = aufgabe
_anw = q.anwenden
def anwenden_lock(*a, **k):
    with open("/tmp/aurora_korrektur.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        return _anw(*a, **k)
q.anwenden = anwenden_lock

if __name__ == "__main__":
    q.main()
