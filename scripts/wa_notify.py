#!/usr/bin/env python3
"""WhatsApp-Hinweis an Chris (Chat 'Du') ueber WhatsApp Desktop am Studio.
Aufruf: wa_notify.py "Text"  |  wa_notify.py --flush (Cron, alle 10 Min)
Umbau 25.12.2026: Cron-Prozesse laufen in Windows-Sitzung 0 und sehen den Desktop nicht. Deshalb sendet
die Windows-Aufgabe "Bolla WhatsApp" (interaktive Sitzung); hier nur Warteschlange, Anstoss, Ergebnis.
Doppelte Texte nur einmal; Aufgabe nach MAX_VERSUCHE Fehlern oder MAX_STUNDEN, dann Meldung in MP-Jobs."""
import sys, subprocess, urllib.parse, json, time, uuid, fcntl, contextlib
from pathlib import Path
NR = "491786801513"
Q = Path("/home/bolla/workspace/config/wa_queue.json")
WIN = Path("/mnt/c/Users/ernst/AppData/Local/BollaWA")
TASK = "Bolla WhatsApp"
MAX_VERSUCHE, MAX_STUNDEN, WARTEN = 5, 24, 45
PS = r'''
# Von wa_notify.py erzeugt (25.12.2026). Laeuft als Windows-Aufgabe "Bolla WhatsApp" in Chris' Desktop-Sitzung.
$dir=Split-Path -Parent $MyInvocation.MyCommand.Path
$req=Get-Content -Raw -Encoding UTF8 "$dir\req.json" | ConvertFrom-Json
function Fertig($t){ [IO.File]::WriteAllText("$dir\result.txt","$($req.id) $t"); exit }
$sid=(Get-Process -Id $PID).SessionId
if($sid -eq 0){ Fertig 'falsche-sitzung' }   # sonst entsteht wieder ein unsichtbares WhatsApp
if(Get-Process LogonUI -EA SilentlyContinue | ? {$_.SessionId -eq $sid}){ Fertig 'gesperrt' }
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
Start-Process $req.url
Start-Sleep -Seconds 3
$A=[System.Windows.Automation.AutomationElement]
$c=New-Object System.Windows.Automation.PropertyCondition($A::NameProperty,'WhatsApp')
$done='kein Senden-Button'
for($i=0;$i -lt 15 -and $done -ne 'gesendet';$i++){
foreach($w in $A::RootElement.FindAll('Children',$c)){
 if($w.Current.ClassName -ne 'Chrome_WidgetWin_1'){continue}
 $bc=New-Object System.Windows.Automation.AndCondition((New-Object System.Windows.Automation.PropertyCondition($A::NameProperty,'Senden')),(New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty,[System.Windows.Automation.ControlType]::Button)))
 $b=$w.FindFirst('Descendants',$bc)
 if($b){ $b.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke(); $done='gesendet' }
}
if($done -ne 'gesendet'){Start-Sleep -Seconds 1}
}
if($done -eq 'gesendet'){
 Start-Sleep -Seconds 2
 # Chat 'Du' als ungelesen markieren (gruener Punkt auf allen Geraeten), Rechtsklick auf die Zeile
 try{
  Add-Type -TypeDefinition 'using System.Runtime.InteropServices; public class M{[DllImport("user32.dll")]public static extern bool SetCursorPos(int x,int y); [DllImport("user32.dll")]public static extern void mouse_event(int f,int x,int y,int d,int e);}'
  foreach($w in $A::RootElement.FindAll('Children',$c)){
   if($w.Current.ClassName -ne 'Chrome_WidgetWin_1'){continue}
   $g=$w.FindFirst('Descendants',(New-Object System.Windows.Automation.PropertyCondition($A::NameProperty,'Chatliste')))
   foreach($r in $g.FindAll('Children',[System.Windows.Automation.Condition]::TrueCondition)){
    if($r.Current.Name -like '*6801513 (du)*'){
     $bb=$r.Current.BoundingRectangle
     [M]::SetCursorPos([int]($bb.X+$bb.Width/2),[int]($bb.Y+$bb.Height/2)); Start-Sleep -Milliseconds 400
     [M]::mouse_event(8,0,0,0,0);[M]::mouse_event(16,0,0,0,0); Start-Sleep -Seconds 1
     $mi=$A::RootElement.FindFirst('Descendants',(New-Object System.Windows.Automation.PropertyCondition($A::NameProperty,'Als ungelesen markieren')))
     if($mi){ $mi.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke(); $done='gesendet+ungelesen' }
     break
    }
   }
  }
 }catch{}
 Start-Sleep -Seconds 1
 foreach($w in $A::RootElement.FindAll('Children',$c)){
  try{ $w.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close() }catch{}
 }
}
Fertig $done
'''

@contextlib.contextmanager
def sperre(name, warten=True):
    with open(f"/tmp/{name}.lock", "w") as f:
        try: fcntl.flock(f, fcntl.LOCK_EX | (0 if warten else fcntl.LOCK_NB))
        except BlockingIOError: yield False; return
        yield True

def q_load(): return json.loads(Q.read_text() or "[]") if Q.exists() else []
def q_save(x):
    t = Q.with_suffix(".tmp"); t.write_text(json.dumps(x, ensure_ascii=False)); t.replace(Q)

def einreihen(text):
    with sperre("wa_queue"):
        q = q_load()
        if not any(e["text"] == text for e in q):
            q.append({"text": text, "seit": time.time(), "versuche": 0}); q_save(q)

def _senden(text):
    '''Ergebnis: gesendet... | gesperrt | sonstiger Fehlertext'''
    try:
        WIN.mkdir(exist_ok=True)
        (WIN / "wa_send.ps1").write_text(PS, encoding="utf-8-sig")
        rid, res = uuid.uuid4().hex, WIN / "result.txt"
        url = "whatsapp://send?phone=%s&text=%s" % (NR, urllib.parse.quote(text))
        (WIN / "req.json").write_text(json.dumps({"id": rid, "url": url}))
        r = subprocess.run(["/mnt/c/Windows/System32/schtasks.exe", "/run", "/tn", TASK], cwd="/mnt/c", capture_output=True, timeout=20)
        if r.returncode: return "Aufgabe startet nicht"
        ende = time.time() + WARTEN
        while time.time() < ende:
            time.sleep(1)
            if res.exists():
                t = res.read_text(errors="replace").strip()
                if t.startswith(rid): return t[len(rid):].strip()
        return "keine Rueckmeldung"
    except Exception as e:
        return f"{type(e).__name__}: {e}"

def melden(e, grund):
    try:
        sys.path.insert(0, "/home/bolla/workspace/scripts")
        import job_status   # report() statt mc_meldung(): loest keine neue WhatsApp aus
        job_status.report("wa_notify", "WhatsApp-Hinweis nicht zugestellt", "fehler", f"{e['text'][:400]} (Grund: {grund})")
    except Exception as x: print("MP-Meldung fehlgeschlagen:", x)

def flush():
    with sperre("wa_notify", warten=False) as frei:
        if not frei: print("Versand laeuft schon"); return
        for e in q_load():
            grund = _senden(e["text"]); ok = grund.startswith("gesendet")
            alt = time.time() - e["seit"] > MAX_STUNDEN * 3600
            if not ok and grund != "gesperrt": e["versuche"] += 1
            weg = ok or alt or e["versuche"] >= MAX_VERSUCHE
            with sperre("wa_queue"):
                q = [x for x in q_load() if not (weg and x["text"] == e["text"])]
                for x in q:
                    if x["text"] == e["text"]: x["versuche"] = e["versuche"]
                q_save(q)
            print(time.strftime("%d.%m. %H:%M"), grund, "| Versuch", e["versuche"], "|", e["text"][:50].replace("\n", " "))
            if weg and not ok: melden(e, grund)
            if not ok and not weg: break   # Rest im naechsten Lauf, WhatsApp nicht mehrfach oeffnen

if __name__ == "__main__":
    if sys.argv[1:] == ["--flush"]: flush(); sys.exit(0)
    text = " ".join(sys.argv[1:]).strip()
    if not text: sys.exit("kein Text")
    einreihen(text); flush()
    offen = any(e["text"] == text for e in q_load())
    print("in Warteschlange (Retry per Cron)" if offen else "erledigt"); sys.exit(1 if offen else 0)
