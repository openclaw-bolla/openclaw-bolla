#!/usr/bin/env python3
"""Einmal-Versand: Allianz-Direktbetreuung. Aufruf: chris | reni ; ohne --send nur Vorschau."""
import imaplib, json, smtplib, ssl, sys, time
from email.message import EmailMessage
from pathlib import Path
TO = "info@allianz.de"
SUBJECT = "Umstellung meiner Verträge auf Direktbetreuung"
V = {
 "chris": ("alle", "alle Verträge", "Ernst Christoph Mandel", """- Krankenversicherung: AK-0576988791
- Reisekrankenversicherung: AK-9434130738
- Hausratversicherung: AS-6239206327
- Kfz-Versicherung (Segway, ELF921): AS-6245837443
- Privathaftpflichtversicherung: AS-9490230153
- Rechtsschutzversicherung: AS-9490232292
- Wohngebäudeversicherung: AS-9490263388"""),
 "reni": ("beide", "beide Verträge", "Renate Mandel", """- Kfz-Versicherung (Volkswagen, SE-RM 212): AS-9483372039
- RiesterRente Klassik: AL-0801231296"""),
}
who = sys.argv[1]
q, qv, name, lst = V[who]
BODY = f"""Sehr geehrte Damen und Herren,

meine Verträge bei der Allianz werden derzeit von der Agentur Saskia Ellermann betreut. Ich bitte Sie, {q} unten genannten Verträge auf Direktbetreuung durch die Allianz ohne Zuordnung zu einer Agentur umzustellen.

Falls das nicht möglich ist, bitte ich um die Zuordnung zu einer anderen Agentur. Bitte nennen Sie mir dafür vorab Agenturen in der Nähe von Norderstedt, aus denen ich auswählen kann.

Es geht um diese Verträge:
{lst}

Die Verträge selbst sollen unverändert weiterlaufen. Dieses Schreiben ist keine Kündigung.

Nach der Umstellung soll die bisherige Agentur keinen Zugriff mehr auf meine Daten haben, soweit keine gesetzlichen Pflichten entgegenstehen, und mich nicht mehr zu Werbezwecken kontaktieren.

Bitte bestätigen Sie mir die Umstellung für {qv} schriftlich.

Mit freundlichen Grüßen
{name}
Buchenweg 67a, 22846 Norderstedt
"""
if "--send" not in sys.argv:
    print("An:", TO, "\nBetreff:", SUBJECT, "\n\n" + BODY); sys.exit()
if who == "chris":
    from outlook_oauth2 import send_mail
    print("Ergebnis:", send_mail(TO, SUBJECT, BODY))
else:
    d = {"smtp": "mail.wtnet.de", "port": 465, "imap": "mail.wtnet.de", "imap_port": 993, "sent_folder": "Gesendet"} | json.loads(Path("/home/bolla/workspace/config/reni_smtp.json").read_text())
    assert d["email"] == "renatemandel@wtnet.de"
    m = EmailMessage(); m["From"] = d["email"]; m["To"] = TO; m["Reply-To"] = "renatemandel@outlook.de"; m["Subject"] = SUBJECT
    m.set_content(BODY)
    with smtplib.SMTP_SSL(d["smtp"], d["port"], context=ssl.create_default_context()) as s:
        s.login(d["email"], d["password"]); s.send_message(m)
    print("gesendet von", d["email"])
    try:
        with imaplib.IMAP4_SSL(d["imap"], d["imap_port"]) as i:
            i.login(d["email"], d["password"])
            print("Kopie:", i.append(d["sent_folder"], "\\Seen", imaplib.Time2Internaldate(time.time()), m.as_bytes())[0])
    except Exception as e: print("Kopie nicht abgelegt:", e)
