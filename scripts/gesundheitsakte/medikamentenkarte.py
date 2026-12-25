#!/usr/bin/env python3
"""Geldbeutelkarte Medikamentenplan Chris (2 Karten auf A4). Aufruf: medikamentenkarte.py ZIEL.pdf
Bei Änderung Listen + STAND anpassen, neue datierte Datei erzeugen, alte liegen lassen."""
import sys
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
STAND = "25.12.2026"
MORGENS = [("ASS","100 mg","Blutverdünner"),("Prasugrel","10 mg","Blutverd. bis 11/27"),("Candesartan","4 mg","Blutdruck"),
           ("Bisoprolol","2,5 mg","Herz / Puls"),("L-Thyroxin","75 µg","Schilddrüse"),("Pantoprazol","20 mg","Magenschutz")]
ABENDS = [("Atorvastatin","40 mg","Cholesterin")]
NOTFALL = [("B","Nimmt Blutverdünner (ASS + Prasugrel)"),("A","Herzinfarkt 20.11.2026, 3 Stents (LAD)"),("A","Rechtsschenkelblock (EKG, bekannt)"),
           ("A","Schilddrüsenunterfunktion"),("A","Prostata-Krebs, operiert 2021"),("A","Hüft-Prothese rechts (2022)"),("B","Blutgruppe A+")]
F = "/mnt/c/Windows/Fonts/"
pdfmetrics.registerFont(TTFont("A", F+"arial.ttf")); pdfmetrics.registerFont(TTFont("B", F+"arialbd.ttf"))
H = 841.89
c = canvas.Canvas(sys.argv[1], pagesize=(595.276, H)); c.setTitle("Medikamentenplan Christoph Mandel"); c.setLineWidth(.6)
def karte(o):
    def t(x, y, f, s, txt): c.setFont(f, s); c.drawString(x, H-o-y, txt)
    def reihen(y, L):
        for n, d, z in L: t(68,y,"A",9.5,n); t(150.2,y,"B",9.5,d); t(195.6,y,"A",8,z); y += 11
        return y
    c.rect(56.7, H-o-223.94, 481.89, 153.07)
    c.setDash(2,2); c.line(297.64,H-o-70.87,297.64,H-o-223.94); c.setDash()
    t(68,87.9,"B",11,"Medikamentenplan"); t(68,100.6,"A",9,"Christoph Mandel, geb. 21.12.1955")
    t(68,115,"B",9,"Morgens"); c.line(68,H-o-118.4,286.3,H-o-118.4)
    y = reihen(129, MORGENS)+2.5
    t(68,y,"B",9,"Abends"); c.line(68,H-o-y-3.4,286.3,H-o-y-3.4); y = reihen(y+14, ABENDS)
    assert y-11 < 218, "zu viele Zeilen"
    t(309,87.9,"B",11,"Wichtig im Notfall")
    for i,(f,s) in enumerate(NOTFALL): t(309,104.9+i*12.47,f,8.5,s)
    t(309,204.1,"A",8,"Klinik: Paracelsus Henstedt-Ulzburg"); t(309,215.4,"A",8,"Stand: "+STAND)
karte(0); karte(181.42)
c.setFont("A",9); c.drawString(56.7,H-442.2,"Außen ausschneiden, an der gestrichelten Linie falten. Beim Drucken „Tatsächliche Größe“ (100 %) wählen.")
c.save()
