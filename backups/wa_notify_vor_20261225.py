#!/usr/bin/env python3
"""WhatsApp-Hinweis an Chris (Chat 'Du', +49 178 6801513) über WhatsApp Desktop am Studio.
Aufruf: wa_notify.py "kurzer Text". Öffnet Chat per Deep-Link, löst 'Senden' per UI Automation aus
(SendKeys/Enter funktioniert in WhatsApp NICHT - getestet 15.12.2026)."""
import sys, subprocess, urllib.parse, tempfile, os
NR = "491786801513"
import json, datetime
from pathlib import Path
Q = Path("/home/bolla/workspace/config/wa_queue.json")
PS = r'''
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
Start-Process 'URLX'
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
Write-Output $done
'''
def q_load(): return json.loads(Q.read_text()) if Q.exists() else []
def q_save(x): Q.write_text(json.dumps(x, ensure_ascii=False))

def senden(text):
    import fcntl
    lk = open('/tmp/wa_notify.lock','w'); fcntl.flock(lk, fcntl.LOCK_EX)
    try:
        return _senden(text)
    finally:
        lk.close()

def _senden(text):
    url = "whatsapp://send?phone=%s&text=%s" % (NR, urllib.parse.quote(text))
    ps = PS.replace("URLX", url)
    f = tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False, encoding="utf-8-sig"); f.write(ps); f.close()
    try:
        wp = subprocess.check_output(["wslpath","-w",f.name]).decode().strip()
        r = subprocess.run(["/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe","-NoProfile","-ExecutionPolicy","Bypass","-File",wp],capture_output=True,text=True,timeout=90)
        return "gesendet" in r.stdout
    except Exception:
        return False
    finally:
        os.unlink(f.name)

if len(sys.argv) > 1 and sys.argv[1] == "--flush":
    rest = [t for t in q_load() if not senden(t)]
    q_save(rest); print("offen:", len(rest)); sys.exit(0)
text = " ".join(sys.argv[1:]).strip()
if not text: sys.exit("kein Text")
if senden(text): print("gesendet")
else:
    q = q_load(); q.append(text); q_save(q); print("nicht gesendet - in Warteschlange (Retry per Cron)"); sys.exit(1)
