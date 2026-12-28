#!/usr/bin/env python3
"""'Eure naechsten Termine' fuer alle 8 EDV-Kurse (Block ab Januar 2027, Kurstage 9-12).
Termine kommen aus data/schuljahr2627.json (Filter klasse UND gruppe).
Aufruf: --vorschau  -> PNG in Desktop\\temp;  --post -> veroeffentlicht (NUR nach Chris' Freigabe)."""
import html, json, os, sys
from datetime import date
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

IDS = {"7a_I": 190735, "7a_II": 190738, "7b_I": 190741, "7b_II": 190743,
       "7c_I": 190861, "7c_II": 190878, "7d_I": 190860, "7d_II": 190877}
VARIANTEN = {
    "7a_I": ("Eure nächsten Termine im neuen Jahr 📅:", "Kommt gut ins neue Jahr, ich freue mich sehr auf Euch 😊"),
    "7b_I": ("Hier eure nächsten Termine 📅:", "Guten Rutsch und bis bald, ich freue mich auf Euch 🎆"),
    "7c_I": ("Eure nächsten Termine im Überblick 📅:", "Rutscht gut rein, ich freue mich schon auf Euch 🍀"),
    "7d_I": ("So geht es für euch im neuen Jahr weiter 📅:", "Einen guten Start ins neue Jahr, ich freue mich auf Euch 😊"),
    "7a_II": ("Eure nächsten Termine 📅:", "Guten Rutsch, ich freue mich sehr auf Euch 😊"),
    "7b_II": ("Hier eure nächsten Termine im neuen Jahr 📅:", "Kommt gut ins neue Jahr, ich freue mich auf Euch 🍀"),
    "7c_II": ("Eure nächsten Termine im Überblick 📅:", "Einen guten Rutsch, ich freue mich schon auf Euch 🎆"),
    "7d_II": ("Im neuen Jahr sehen wir uns an diesen Tagen 📅:", "Rutscht gut rein und bis dann, ich freue mich auf Euch 😊"),
}
plan = json.load(open("/home/bolla/workspace/data/schuljahr2627.json"))["termine"]
COURSES = []
for name, cid in IDS.items():
    kl, gr = name.split("_")
    ts = sorted((t for t in plan if t.get("klasse") == kl and t.get("gruppe") == gr
                 and t["datum"] >= "2027-01-01"), key=lambda t: t["datum"])[:4]
    assert [t["thema"].split(" ")[0] for t in ts] == ["9", "10", "11", "12"], (name, ts)
    assert len({(t["zeit"], t["uhrzeit"]) for t in ts}) == 1
    zeilen = []
    for t in ts:
        d = date.fromisoformat(t["datum"])
        assert ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"][d.weekday()] == t["wochentag"]
        zeilen.append(f"{t['wochentag']}. {d:%d.%m.%y}")
    kopf, schluss = VARIANTEN[name]
    std = ts[0]["zeit"].replace("Std", "Stunde")
    COURSES.append((name, cid, f"{kopf}\n\n" + "\n".join(zeilen)
                    + f"\n\nimmer {std} {ts[0]['uhrzeit'][:5]} Uhr\n\n{schluss}"))


def vorschau():
    os.environ["LD_LIBRARY_PATH"] = ("/home/bolla/workspace/scripts/browser_libs/extracted/usr/lib/x86_64-linux-gnu:"
                                     + os.environ.get("LD_LIBRARY_PATH", ""))
    from playwright.sync_api import sync_playwright
    def karten(g):
        return "".join(f'<div class="c"><div class="h">{n.replace("_", " ")}</div><div class="t">'
                       + html.escape(t).replace("\n", "<br>") + "</div></div>"
                       for n, _, t in COURSES if n.endswith("_" + g))
    page = f"""<meta charset=utf-8><body style="font-family:Segoe UI,sans-serif;background:#eef1f5;padding:24px;width:1100px">
<style>.g{{display:grid;grid-template-columns:1fr 1fr;gap:20px}}.c{{background:#fff;border-radius:10px;padding:20px;box-shadow:0 1px 4px #0003}}
.h{{font-weight:700;font-size:22px;color:#1a4d8f;margin-bottom:12px}}.t{{font-size:18px;line-height:1.5}}</style>
<h2>Gruppe I</h2><div class=g>{karten("I")}</div><h2>Gruppe II</h2><div class=g>{karten("II")}</div></body>"""
    out = "/mnt/d/OneDrive/Desktop/temp/Mitteilungen_NaechsteTermine_I_und_II_Vorschau.png"
    with sync_playwright() as p:
        b = p.chromium.launch(); pg = b.new_page(viewport={"width": 1150, "height": 600})
        pg.set_content(page); pg.screenshot(path=out, full_page=True); b.close()
    print(out)


def post():
    from playwright.sync_api import sync_playwright
    from itslearning_post_kurstag import login
    from itslearning_post_erste_termine import post_text
    res = []
    with sync_playwright() as p:
        browser, its = login(p)
        try:
            for name, cid, text in COURSES:
                try:
                    ok = post_text(its, cid, text)
                except Exception as e:
                    ok = False; print(repr(e)[:200])
                res.append(f"{name}: {'OK' if ok else 'FEHLGESCHLAGEN'}"); print(res[-1])
        finally:
            browser.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["--vorschau"]: vorschau()
    elif sys.argv[1:] == ["--post"]: post()
    else: print(__doc__)
