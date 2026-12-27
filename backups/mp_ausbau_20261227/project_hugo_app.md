---
name: project-hugo-app
description: Hugo = sprechender Mitspieler fürs Handy (Codenames, 4. Spieler), MP-Seite /hugo, gebaut 26.12.2026 nach Robins ChatGPT-Bot „Bob“
metadata:
  type: project
---

Chris wollte am 26.12.2026 einen eigenen „Bob“ (Robins sprechender ChatGPT-Bot), Name: **Hugo**. Einrichtung soll mit einem Satz gehen, kein langer Prompt.

- Handy: `https://bolla.chrismandel.de/hugo` (Cloudflare-Login wie MP), als App installierbar
- Code: `scripts/hugo.py` (in mission_control_api.py eingehängt), `mission-control/hugo.html`, Bilder `mission-control/hugo-img/`, Gespräch `data/hugo/state.json`
- Technik: Azure-Spracherkennung im Browser, `claude -p` sonnet (~1–2 s), Stimme Azure „Klaus“ MAI-Voice-2.1-Flash mit Stimmungen
- Backup vor Umbau: `backups/hugo_20261226/`
- Programme (Rolle = Umschalter, auch per Stimme): Krimiabend (geheime Fallakte in state.json, eigene Stimmen), Schlag den Hugo (Punktestand), Hellseher; Codenames in REGELN
- Selbstbau: neuer Satz unter „Anpassen“ → bauen() macht daraus ein Programm (Anleitung, Figuren, Punkte, geheime Notizen), gemerkt in data/hugo/programme.json, Knopf mit ✕ zum Löschen
- Lautstärke: eigener Regler (WebAudio-Verstärkung bis 200 %, localStorage.hugoLaut), Handytasten griffen laut Chris nicht
- 27.12.2026 nach Test mit Chris, Reni, Robin umgebaut („sofort unterbrechen ist Müll“): Solange Hugo redet, stoppen ihn nur sein Name, „Stopp“ oder Antippen; anderes Gerede wird verworfen. Er wartet ca. 1,3 s, bis jemand ausgeredet hat; Gerede beim Überlegen ist nur Hintergrund; schweigt bei Tischgespräch und Satzfetzen. Backup `backups/hugo_20261226/vor_zuruf_20261227/`
- Neue Regeln in hugo.py greifen erst nach MP-Neustart (Modul wird zwischengespeichert); hugo.html sofort nach Neuladen
- Offen: Test auf dem echten Handy am Tisch mit mehreren Leuten; Azure-Tarif/Kosten der MAI-Stimme nicht geprüft

**Why:** Claude Duet ist in Deutschland noch nicht verfügbar (Stand 26.12.2026, kein Termin; ausgeschlossen EWR/UK/CH).
**How to apply:** Bei „Hugo“ hier weitermachen. Siehe [[reference-mc]], [[feedback-mic-whisper]].
