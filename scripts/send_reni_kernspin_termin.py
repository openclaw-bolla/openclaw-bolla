#!/usr/bin/env python3
"""Einmal-Versand: Terminanfrage MRT Kopf Sept. 2027 an Kernspinzentrum Hamburg am UKE, von Renis Konto."""
import imaplib, json, smtplib, ssl, time
from email.message import EmailMessage
from pathlib import Path

d = json.loads(Path("/home/bolla/workspace/config/reni_smtp.json").read_text())
d = {"smtp": "mail.wtnet.de", "port": 465, "imap": "mail.wtnet.de", "imap_port": 993, "sent_folder": "Gesendet"} | d

BODY = """Sehr geehrte Damen und Herren,

bei Ihnen wurde am 18.09.2026 ein MRT von Kopf und HWS bei mir durchgeführt (Befund vom 22.09.2026, Ihre Nr. 9129206). Frau Dr. Findeisen möchte, dass die im Befund empfohlene Verlaufskontrolle des Kopfes ebenfalls bei Ihnen stattfindet.

Ich bitte Sie daher um einen Termin für ein MRT des Kopfes im September 2027. Ich bin gesetzlich versichert (Kassenpatientin). Mein Terminwunsch ist ein Freitag, ganztägig. Falls Sie Termine so weit im Voraus noch nicht vergeben, bitte ich um eine Vormerkung.

Über eine kurze Rückmeldung per E-Mail an renatemandel@outlook.de freue ich mich.

Mit freundlichen Grüßen
Renate Mandel
geb. 24.10.1965
"""

msg = EmailMessage()
msg["From"] = d["email"]
msg["To"] = "info@kernspinzentrum-hamburg-am-uke.de"
msg["Reply-To"] = "renatemandel@outlook.de"
msg["Subject"] = "Terminanfrage MRT Kopf (Verlaufskontrolle) im September 2027 – Renate Mandel, geb. 24.10.1965"
msg.set_content(BODY)

with smtplib.SMTP_SSL(d["smtp"], d["port"], context=ssl.create_default_context()) as s:
    s.login(d["email"], d["password"])
    s.send_message(msg)
print("✓ gesendet von", d["email"])
try:
    with imaplib.IMAP4_SSL(d["imap"], d["imap_port"]) as m:
        m.login(d["email"], d["password"])
        m.append(d["sent_folder"], "\\Seen", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
    print("✓ Kopie in", d["sent_folder"])
except Exception as e:
    print("⚠ Kopie nicht abgelegt:", e)
