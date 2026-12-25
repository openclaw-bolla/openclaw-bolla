#!/usr/bin/env python3
"""Scannt alle Seiten aus dem Einzug des HP ENVY 7900 (eSCL, nur lokales Netz).
Aufruf: scan_einzug.py ZIELORDNER [--glas]  (--glas = Vorlagenglas, 1 Seite)  -> seite_01.jpg, seite_02.jpg ... + scan.pdf"""
import sys, time, pathlib, urllib.request, urllib.error
from urllib.parse import urlparse
B = "http://192.168.178.51"
GLAS = "--glas" in sys.argv
ziel = pathlib.Path(sys.argv[1]); ziel.mkdir(parents=True, exist_ok=True)
if not GLAS and "ScannerAdfLoaded" not in urllib.request.urlopen(B + "/eSCL/ScannerStatus", timeout=15).read().decode():
    sys.exit("Einzug ist leer")
xml = """<?xml version="1.0" encoding="UTF-8"?>
<scan:ScanSettings xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03" xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm">
<pwg:Version>2.63</pwg:Version><scan:Intent>Document</scan:Intent>
<pwg:ScanRegions><pwg:ScanRegion><pwg:ContentRegionUnits>escl:ThreeHundredthsOfInches</pwg:ContentRegionUnits>
<pwg:XOffset>0</pwg:XOffset><pwg:YOffset>0</pwg:YOffset><pwg:Width>2480</pwg:Width><pwg:Height>3508</pwg:Height></pwg:ScanRegion></pwg:ScanRegions>
<pwg:InputSource>QUELLE</pwg:InputSource><pwg:DocumentFormat>image/jpeg</pwg:DocumentFormat>
<scan:DocumentFormatExt>image/jpeg</scan:DocumentFormatExt>
<scan:XResolution>300</scan:XResolution><scan:YResolution>300</scan:YResolution>
<scan:ColorMode>RGB24</scan:ColorMode><scan:Duplex>false</scan:Duplex></scan:ScanSettings>""".replace("QUELLE", "Platen" if GLAS else "Feeder")
r = urllib.request.urlopen(urllib.request.Request(B + "/eSCL/ScanJobs", xml.encode(), {"Content-Type": "text/xml"}), timeout=30)
job = B + urlparse(r.headers["Location"]).path
seiten, ende = [], time.time() + 300
while time.time() < ende:
    try:
        d = urllib.request.urlopen(job.rstrip("/") + "/NextDocument", timeout=90).read()
    except urllib.error.HTTPError as e:
        if e.code == 503: time.sleep(1); continue
        if e.code == 404: break
        raise
    p = ziel / f"seite_{len(seiten)+1:02d}.jpg"; p.write_bytes(d); seiten.append(p); print(p, len(d), flush=True)
    if GLAS: break
if not seiten: sys.exit("Keine Seite erhalten")
from PIL import Image
im = [Image.open(p).convert("RGB") for p in seiten]
im[0].save(ziel / "scan.pdf", save_all=True, append_images=im[1:], resolution=300, quality=85)
print("fertig:", len(seiten), "Seiten,", [i.size for i in im])
