#!/usr/bin/env python3
"""AURORA I / II — Wraparound-Cover (DE/EN) für KDP-Taschenbuch + eBook-Front.
Aufruf: python3 build_cover.py de 460 [outdir] [I|II]   (Band I: 460 DE / 441 EN Seiten; Band II: Seitenzahl nach Fertigstellung!)
Szene wird aus dem Master rekonstruiert (Titel/Autor lagen nur im Verlaufsbereich, Szene y 560..2160 ist textfrei)."""
import sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

LANG, PAGES = sys.argv[1].lower(), int(sys.argv[2])
OUTDIR = Path(sys.argv[3]) if len(sys.argv) > 3 else Path('.')
BAND = sys.argv[4].upper() if len(sys.argv) > 4 else "I"
OUTDIR.mkdir(parents=True, exist_ok=True)
MASTER = "/mnt/d/OneDrive/Dokumente/Bolla/AURORA/4_Cover_Quellen/AURORA_Cover_Master.png"
FB = "/home/bolla/workspace/fonts/ebgaramond"
ORB = "/home/bolla/workspace/fonts/orbitron/Orbitron-var.ttf"
PLATE_II = "/mnt/d/OneDrive/Dokumente/Bolla/AURORA II/4_Cover_Quellen/AURORA2_Cover_ohne_Text_1600x2560.png"
_bf = Path(f"/home/bolla/workspace/data/klappentext_{LANG}.txt" if BAND == "I" else f"/home/bolla/workspace/data/klappentext_ii_{LANG}.txt")
if _bf.exists(): BLURB = _bf.read_text().strip()
else:   # Band II: Klappentext noch nicht geschrieben → Platzhalter nur zur Layoutprüfung
    _p = "Platzhalter für den Klappentext von AURORA II. Hier steht später der Text, der Leser neugierig macht und die Geschichte anreißt, ohne zu viel zu verraten."
    BLURB = "\n\n".join(["Hier steht der Einstiegssatz."] + [_p]*3 + ["AURORA II ist der Platzhalter für den Schlusssatz."])
    print("⚠️ Kein klappentext_ii_%s.txt → Platzhaltertext (nur Layoutprüfung, NICHT veröffentlichen)" % LANG)
TAG = "I" if BAND == "I" else "II"
INLINE = "AURORA " + TAG

DPI = 300
BLEED, TRIM_W, TRIM_H, CREME = 0.125, 5.5, 8.5, 0.0025   # Band II: 5,5x8,5"
SPINE_IN = PAGES * CREME
def px(i): return int(round(i * DPI))
CW, CH = px(BLEED*2 + TRIM_W*2 + SPINE_IN), px(TRIM_H + BLEED*2)
SPX0, SPW = px(BLEED + TRIM_W), px(SPINE_IN)          # Rücken x-Start / Breite
FRONT_X = SPX0 + SPW
FRONT_W = CW - FRONT_X

if BAND == "I":
    BG = np.array((16, 9, 6), np.float32)       # statt (8,5,3): heller Grundton
    GOLD, GOLD2 = (236, 168, 52), (214, 156, 48)
    CREAM = (244, 232, 214)
    SHADOW = (12, 6, 2)
    GLOW_TINT = np.array([150, 62, 18], np.float32)
    LIFT = dict(gamma=0.80, shadow=14.0, gain=1.06, tint=np.array([1.0, 0.62, 0.42]))
else:   # Band II: Nordlicht (Mint auf Nachtblau), Titel mint wie das freigegebene Cover
    BG = np.array((8, 20, 28), np.float32)
    GOLD, GOLD2 = (215, 250, 240), (200, 240, 228)
    CREAM = (226, 242, 238)
    SHADOW = (2, 8, 12)
    GLOW_TINT = np.array([20, 105, 115], np.float32)
    LIFT = dict(gamma=0.90, shadow=8.0, gain=1.03, tint=np.array([0.45, 0.90, 1.0]))

def orb(size, wght="Bold"):
    f = ImageFont.truetype(ORB, size)
    try: f.set_variation_by_name(wght)
    except Exception: pass
    return f


# ---------- Titel „AURORA I": das römische I bekommt Serifen (Querbalken), damit es nicht wie „|" oder „l" wirkt ----------
SERIF_I = False   # Chris 19.10.: Serifen-I gefällt nicht → schlichtes I wie die übrigen Buchstaben
_dm = ImageDraw.Draw(Image.new("L", (10, 10)))
def tmetrics(font):
    cap = -_dm.textbbox((0, 0), "A", font=font, anchor="ls")[1]
    ib = _dm.textbbox((0, 0), "I", font=font, anchor="ls")
    stem = ib[2] - ib[0]
    return dict(cap=cap, stem=stem, wA=_dm.textlength("AURORA", font=font), gap=int(cap*0.62),
                ser=int(stem*0.62), th=max(2, int(stem*0.72)))
def title_w(font):
    if not SERIF_I: return _dm.textlength(INLINE, font=font)
    m = tmetrics(font); return m["wA"] + m["gap"] + m["stem"] + 2*m["ser"]
def draw_title(dd, x, yb, font, fill, off=0, grow=0, grow_fill=None):
    m = tmetrics(font); x += off; yb += off
    if not SERIF_I:
        kw = dict(stroke_width=grow, stroke_fill=grow_fill) if grow else {}
        dd.text((x, yb), INLINE, font=font, anchor="ls", fill=fill, **kw)
        return
    xi = x + m["wA"] + m["gap"]; top = yb - m["cap"]; wI = m["stem"] + 2*m["ser"]
    rects = [(xi, top, xi+wI, top+m["th"]), (xi, yb-m["th"], xi+wI, yb), (xi+m["ser"], top, xi+m["ser"]+m["stem"], yb)]
    if grow:
        dd.text((x, yb), "AURORA", font=font, anchor="ls", fill=grow_fill, stroke_width=grow, stroke_fill=grow_fill)
        for (a, b, c, e) in rects: dd.rectangle((a-grow, b-grow, c+grow, e+grow), fill=grow_fill)
    dd.text((x, yb), "AURORA", font=font, anchor="ls", fill=fill)
    for (a, b, c, e) in rects: dd.rectangle((a, b, c, e), fill=fill)
def fit_title(target_w, cap_limit=700):
    s = 60
    while s < cap_limit and title_w(orb(s, "Bold")) < target_w: s += 2
    return orb(s, "Bold")

def fit_aurora(target_w):
    sz = 60
    while sz < 900 and _dm.textlength("AURORA", font=orb(sz, "Bold")) < target_w: sz += 2
    return orb(sz, "Bold")
def draw_stacked(dd, cx, y_title_c, y_I_c, font, fill, off=0):
    if BAND == "II": y_I_c = y_title_c + font.size
    """Wie Band II: AURORA groß, die Bandzahl (~55 %) zentriert darunter."""
    cap = -_dm.textbbox((0, 0), "A", font=font, anchor="ls")[1]
    wA = _dm.textlength("AURORA", font=font)
    dd.text((cx - wA/2 + off, y_title_c + cap/2 + off), "AURORA", font=font, anchor="ls", fill=fill)
    fI = orb(int(font.size*(0.64 if BAND == "I" else 0.55)), "Bold")
    capI = -_dm.textbbox((0, 0), TAG, font=fI, anchor="ls")[1]
    wI = _dm.textlength(TAG, font=fI)
    dd.text((cx - wI/2 + off, y_I_c + capI/2 + off), TAG, font=fI, anchor="ls", fill=fill)

# ---------- 1) Szene + Front-Platte (1600x2560) ----------
M = Image.open(MASTER).convert("RGB") if BAND == "I" else None
scene = np.asarray(M.crop((0, 560, 1600, 2160))).astype(np.float32) if BAND == "I" else None
if BAND == "I":
    BG0 = np.array((8, 5, 3), np.float32)
    plate = np.zeros((2560, 1600, 3), np.float32); plate[:] = BG0
    plate[560:2160] = scene
    for y in range(560):
        t = y / 560; plate[y] = BG0*(1-t) + scene[0]*t
    n = 2560 - 2160
    for i in range(n):
        t = i / n; plate[2160+i] = scene[-1]*(1-t) + BG0*t
else:
    plate = np.asarray(Image.open(PLATE_II).convert("RGB")).astype(np.float32)
def lift(a, gamma=0.80, shadow=14.0, gain=1.06, tint=np.array([1.0, 0.62, 0.42])):
    """heller für Druck: Gamma + Schattenanhebung, Orange-Glow bleibt."""
    x = np.clip(a/255.0, 0, 1)
    x = x**gamma
    out = x*255.0*gain
    out = out + shadow*(1 - np.clip(out/255.0, 0, 1))**2 * tint
    return np.clip(out, 0, 255)
plate = lift(plate, **LIFT)

# ---------- 2) Panorama ----------
# 5,5x8,5": Platte auf Front-Breite skaliert, oben/unten mittig beschnitten
sc = FRONT_W / 1600
_ph = int(round(2560*sc))
P = np.asarray(Image.fromarray(plate.astype(np.uint8)).resize((FRONT_W, _ph), Image.LANCZOS)).astype(np.float32)
_oy = (_ph - CH)//2
front = P[_oy:_oy+CH, :]
pan = np.zeros((CH, CW, 3), np.float32)
pan[:, FRONT_X:] = front
# linke Seite: gespiegelte Fortsetzung der Front, nach außen zunehmend unscharf, gedämpft
need = FRONT_X
mir = front[:, ::-1]
import os
MIRROR_FIX = os.environ.get("MIRROR_FIX") != "0"   # ab 19.10.2026 Standard für beide Bände (Chris); MIRROR_FIX=0 = alter Band-I-Stand
if MIRROR_FIX:   # korrekt: an der Naht liegt der LINKE Rand der Front (Spiegelung um die Naht), nach außen ping-pong
    ext = np.concatenate([front, front[:, ::-1], front, front[:, ::-1]], axis=1)[:, :need][:, ::-1]
else:            # alter Stand Band I (an der Naht lag der RECHTE Frontrand)
    ext = np.concatenate([mir, mir[:, ::-1], mir], axis=1)[:, :need][:, ::-1]
ext_img = Image.fromarray(ext.astype(np.uint8))
b1 = np.asarray(ext_img.filter(ImageFilter.GaussianBlur(14))).astype(np.float32)
b2 = np.asarray(ext_img.filter(ImageFilter.GaussianBlur(55))).astype(np.float32)
xs = np.arange(need)[::-1].astype(np.float32)        # Abstand zur Naht (0 an der Front)
w2 = np.clip((xs - 250) / 450, 0, 1)[None, :, None]  # ab ~0.8" weg von der Naht → stark unscharf
w1 = np.clip(xs / 250, 0, 1)[None, :, None] * (1 - w2)
ext = ext*(1-w1-w2) + b1*w1 + b2*w2
# Dimmen Richtung Rückseite (Text braucht ruhigen Grund), oben Lichteinfall erhalten
yy = np.linspace(0, 1, CH)[:, None, None]
dim_x = np.clip(xs/900, 0, 1)[None, :, None]
dim = 1 - 0.52*dim_x*(0.35 + 0.65*np.clip((yy-0.12)/0.5, 0, 1))
LOWR = 260 if BAND == "I" else 750      # Band II: Ausblenden unten langsam einsetzen → keine harte Kante an der Rücken-Naht
low = np.clip((yy-0.46)/0.20, 0, 1)*np.clip(xs/LOWR, 0, 1)[None, :, None]   # gespiegelte Figur unten ausblenden
ext = ext*dim*(1-0.92*low) + BG*0.9*(0.92*low)
pan[:, :need] = ext
# oberer Lichteinfall über Rücken + Rückseite (warmes Orange von oben, läuft nach unten aus)
glow = np.exp(-((yy)/0.30)**2)
xg = np.clip(1 - np.abs(np.linspace(-1, 1, CW))**2*0.0, 0, 1)[None, :, None]
tint = GLOW_TINT
backmask = np.clip((FRONT_X + 200 - np.arange(CW))/ (FRONT_X+200), 0, 1)[None, :, None]
pan = pan + tint*glow*0.55*backmask
pan = np.clip(pan, 0, 255)

# ---------- 3) Rücken-Panel dunkler (Lesbarkeit aus der Ferne) ----------
sx = np.arange(CW).astype(np.float32)
feather = 90
inside = np.clip((sx - (SPX0 - feather)) / feather, 0, 1) * np.clip(((SPX0 + SPW + feather) - sx) / feather, 0, 1)
spine_dim = 1 - 0.22*inside
if BAND == "II":   # weiche Glocke statt Block: keine scharfe Kante an den Rücken-Rändern (Chris 19.10.)
    _c = SPX0 + SPW/2; _sg = 0.38*SPW
    spine_dim = 1 - 0.42*np.exp(-0.5*((sx - _c)/_sg)**2)
pan = pan * spine_dim[None, :, None]

if BAND == "II":   # Rückseite hinter dem Klappentext abdunkeln (Lesbarkeit, Chris 08.12.2026)
    _back = np.clip((SPX0 - sx)/220.0, 0, 1)[None, :, None]
    _yy = np.linspace(0, 1, CH)[:, None, None]
    pan = pan * (1 - _back*(0.60 - 0.30*np.clip((_yy-0.45)/0.35, 0, 1)))
img = Image.fromarray(pan.astype(np.uint8)).convert("RGB")
d = ImageDraw.Draw(img)

# ---------- 4) Front-Text: AURORA I + Autor ----------
def fit(text, target_w, wght, cap=700):
    s = 60
    while s < cap and d.textlength(text, font=orb(s, wght)) < target_w: s += 2
    return orb(s, wght)
def shadow_text(im, xy, text, font, color, soff=6, anchor="mm"):
    dd = ImageDraw.Draw(im)
    dd.text((xy[0]+soff, xy[1]+soff), text, font=font, fill=SHADOW, anchor=anchor)
    dd.text(xy, text, font=font, fill=color, anchor=anchor)
fcx = FRONT_X + (FRONT_W - px(BLEED))//2     # Mitte der sichtbaren Front (Bleed rechts abziehen)
ft = fit_aurora(1080 * sc)
draw_stacked(d, fcx, 300*sc - _oy, 468*sc - _oy, ft, SHADOW, off=7)
draw_stacked(d, fcx, 300*sc - _oy, 468*sc - _oy, ft, GOLD)
fa = fit("Chris Mandel", px(2.1), "SemiBold")
shadow_text(img, (fcx, int(CH*0.938)), "Chris Mandel", fa, GOLD2, soff=4)

# ---------- 5) Rücken-Text (liest von oben nach unten) ----------
SAFE = px(0.42)   # oben/unten Abstand vom Rand inkl. Bleed
avail = CH - 2*SAFE
spine_txt = Image.new("RGBA", (avail, SPW), (0, 0, 0, 0))   # liegend, wird gedreht
sd = ImageDraw.Draw(spine_txt)
cap_target = min(int(SPW * 0.50), 172)     # absolute Obergrenze (≈0,57"): Band I und II wirken im Regal gleich groß, auch bei dickerem Band II                  # Versalhöhe Titel ≈ 46 % der Rückenbreite
s = 40
while tmetrics(orb(s, "Bold"))["cap"] < cap_target: s += 2
f_title = orb(s, "Bold")
f_auth = orb(int(s*0.40), "SemiBold")
ab = sd.textbbox((0, 0), "Chris Mandel", font=f_auth)
gap = px(0.35)
total = title_w(f_title) + gap + (ab[2]-ab[0])
if total > avail:
    k = avail/total
    f_title = orb(int(s*k), "Bold"); f_auth = orb(int(s*0.40*k), "SemiBold")
    ab = sd.textbbox((0, 0), "Chris Mandel", font=f_auth)
cy = SPW//2
def put(txt, font, x, color):
    bb = sd.textbbox((0, 0), txt, font=font); h = bb[3]-bb[1]
    y = cy - h//2 - bb[1]
    sd.text((x - bb[0] + 4, y + 4), txt, font=font, fill=SHADOW+(255,), stroke_width=5, stroke_fill=SHADOW+(255,))
    sd.text((x - bb[0], y), txt, font=font, fill=color+(255,), stroke_width=1, stroke_fill=SHADOW+(255,))
_yb = cy + tmetrics(f_title)["cap"]//2
draw_title(sd, 0, _yb, f_title, SHADOW+(255,), off=4, grow=5, grow_fill=SHADOW+(255,))
draw_title(sd, 0, _yb, f_title, GOLD+(255,), grow=1, grow_fill=SHADOW+(255,))
put("Chris Mandel", f_auth, avail - (ab[2]-ab[0]), CREAM)
rot = spine_txt.rotate(90, expand=True)            # liest von unten nach oben (Titel unten, Autor oben)
img.paste(rot, (SPX0, SAFE), rot)

# ---------- 6) Rückseite: Klappentext (größer, breite Ränder) ----------
MARGIN_X = px(0.62)                     # Abstand vom Trim-Rand → schmale Spalte
bx0 = px(BLEED) + MARGIN_X
bx1 = SPX0 - MARGIN_X
text_w = bx1 - bx0
paras = [p.strip() for p in BLURB.split("\n\n") if p.strip()]
barcode_top = CH - px(BLEED + 0.35 + 1.25)    # KDP-Barcode-Zone (≈2"x1.2") nicht belegen
def layout(size):
    fr = ImageFont.truetype(f"{FB}/EBGaramond-Regular.ttf", size)
    fi = ImageFont.truetype(f"{FB}/EBGaramond-Italic.ttf", size)
    fb = ImageFont.truetype(f"{FB}/EBGaramond-Bold.ttf", int(size*1.12))
    out, y = [], px(0.75)
    for i, para in enumerate(paras):
        first = (i == 0)
        last = para.startswith("AURORA ist") or para.startswith("AURORA is")
        fnt = fb if first else (fi if last else fr)
        col = GOLD if (first or last) else CREAM
        words, cur, lines = para.split(), "", []
        for w in words:
            t = (cur + " " + w).strip()
            if d.textlength(t, font=fnt) <= text_w: cur = t
            else: lines.append(cur); cur = w
        if cur: lines.append(cur)
        for ln in lines:
            out.append((bx0, y, ln, fnt, col)); y += int(fnt.size*1.30)
        y += int(size*0.55)
    return out, y
size = 62
while size > 40:
    lines, yend = layout(size)
    if yend <= barcode_top: break
    size -= 1
print("Blurb-Schriftgröße px:", size, "=", round(size/DPI*72, 1), "pt; Textende", round(yend/DPI, 2), "in; Barcode ab", round(barcode_top/DPI, 2))
for x, y, ln, fnt, col in lines:
    d.text((x+2, y+2), ln, font=fnt, fill=SHADOW)
    d.text((x, y), ln, font=fnt, fill=col)

# ---------- 6b) QR-Code Rückseite unten links, nur Band II (Chris 08.12.2026: Mint, ohne weißes Feld) ----------
if BAND == "II":
    import qrcode
    _col = (80, 226, 184)
    _q = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=0, box_size=1)
    _q.add_data("https://chrismandel.de/aurora2" if LANG == "de" else "https://chrismandel.de/en/aurora2"); _q.make(fit=True)
    _m = _q.get_matrix(); _n = len(_m); _s = px(0.9)//_n; _x0 = bx0; _y0 = CH - px(BLEED+0.28) - _s*_n
    for r, row in enumerate(_m):
        for c, v in enumerate(row):
            if v: d.rectangle((_x0+c*_s, _y0+r*_s, _x0+(c+1)*_s-1, _y0+(r+1)*_s-1), fill=_col)
    _f = ImageFont.truetype(f"{FB}/EBGaramond-Regular.ttf", 46)
    for i, t in enumerate(("Song und Video", "zum Buch") if LANG == "de" else ("Song and video", "for the book")):
        d.text((_x0+_s*_n+px(0.13), _y0+_s*_n//2-58+i*60), t, font=_f, fill=_col)

# ---------- 7) Ausgabe ----------
pdf = OUTDIR / f"AURORA_{BAND}_wrap_{LANG}.pdf"
img.save(pdf, "PDF", resolution=DPI)
img.resize((CW//3, CH//3), Image.LANCZOS).save(OUTDIR / f"AURORA_{BAND}_wrap_{LANG}_vorschau.jpg", quality=90)
# eBook-/Web-Front (JPG, 1600x2560) aus der Front-Platte + gleicher Beschriftung
fp = Image.fromarray(plate.astype(np.uint8)); fd = ImageDraw.Draw(fp)
def fit2(text, target_w, wght):
    s = 60
    while s < 700 and fd.textlength(text, font=orb(s, wght)) < target_w: s += 2
    return orb(s, wght)
f1 = fit_aurora(1080); f2 = fit2("Chris Mandel", 560, "SemiBold")
draw_stacked(fd, 800, 300, 468, f1, SHADOW, off=7); draw_stacked(fd, 800, 300, 468, f1, GOLD)
for txt, f, y, c, so in (("Chris Mandel", f2, 2410, GOLD2, 4),):
    fd.text((800+so, y+so), txt, font=f, fill=SHADOW, anchor="mm"); fd.text((800, y), txt, font=f, fill=c, anchor="mm")
fp.save(OUTDIR / f"AURORA_{BAND}_ebook_front_{LANG}.jpg", quality=93)
fp.save(OUTDIR / f"AURORA_{BAND}_ebook_front_{LANG}.png", optimize=True)
print("OK", pdf, f"{CW}x{CH}px", f"Rücken {SPINE_IN:.4f} in")
