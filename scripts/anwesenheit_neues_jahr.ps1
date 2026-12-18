# Aufruf ueber anwesenheit_neues_jahr.sh. Arbeitet auf a.xlsx (Kopie des Vorjahres) im Skriptordner.
param([int]$Jahr)
$ErrorActionPreference='Stop'
$x=New-Object -ComObject Excel.Application; $x.Visible=$false; $x.DisplayAlerts=$false
try{
$wb=$x.Workbooks.Open("$PSScriptRoot\a.xlsx",0)
if(-not $wb.Date1904){throw 'Arbeitsmappe nutzt nicht das 1904-Datumssystem'}
if($wb.Worksheets.Count -ne 12){throw 'Erwarte 12 Monatsblaetter'}
$epoch=Get-Date '1904-01-01'
$x.CalculateFull()
# Uebertrag = letzte Summenformel in Spalte I im Dezember; Luecken in Vorjahres-Summen melden
$carry=$null
foreach($ws in $wb.Worksheets){
 $lastDate=0;$sumEnd=0
 for($r=2;$r -le 60;$r++){
  if($ws.Cells.Item($r,2).Value2 -is [double]){$lastDate=$r}
  $f=[string]$ws.Cells.Item($r,9).Formula
  if($f -match 'SUM\(G\d+:G(\d+)\)'){$sumEnd=[int]$Matches[1]; if($ws.Index -eq 12){$carry=$ws.Cells.Item($r,9).Value2}}
 }
 for($r=$sumEnd+1;$r -le $lastDate;$r++){ $g=$ws.Cells.Item($r,7).Value2; if($g -is [double] -and [math]::Abs($g) -gt 0.0001){"WARNUNG Vorjahr $($ws.Name): Zeile $r fehlt in der Summe"} }
}
if($carry -eq $null){throw 'Kein Uebertrag im Dezember gefunden'}
# Feiertage Schleswig-Holstein (Ostern nach Gauss)
$a=$Jahr%19;$b=[math]::Floor($Jahr/100);$c=$Jahr%100;$d=[math]::Floor($b/4);$e=$b%4
$f=[math]::Floor(($b+8)/25);$g=[math]::Floor(($b-$f+1)/3);$h=(19*$a+$b-$d-$g+15)%30
$i=[math]::Floor($c/4);$k=$c%4;$l=(32+2*$e+2*$i-$h-$k)%7;$m0=[math]::Floor(($a+11*$h+22*$l)/451)
$ostern=Get-Date -Year $Jahr -Month ([math]::Floor(($h+$l-7*$m0+114)/31)) -Day ((($h+$l-7*$m0+114)%31)+1)
$hol=@('01-01','05-01','10-03','10-31','12-25','12-26') + (-2,1,39,50 | %{$ostern.AddDays($_).ToString('MM-dd')})
$prevName=$null;$prevRow=0
for($m=1;$m -le 12;$m++){
 $ws=$wb.Worksheets.Item($m); $ws.Activate()
 $tage=1..[DateTime]::DaysInMonth($Jahr,$m) | %{Get-Date -Year $Jahr -Month $m -Day $_ -Hour 0 -Minute 0 -Second 0 -Millisecond 0} | ?{$_.DayOfWeek -ne 'Sunday'}
 $last=$tage.Count+1
 # Vorlagen merken: normale Tageszeile, Uebertrag-Beschriftung und -Wert
 $muster=0;$lab=0;$val=0
 for($r=3;$r -le 60;$r++){ $v=$ws.Cells.Item($r,2).Value2; if($muster -eq 0 -and $v -is [double] -and -not $ws.Cells.Item($r,1).Value2 -and $epoch.AddDays($v).DayOfWeek -eq 'Tuesday'){$muster=$r} }
 for($r=2;$r -le 60;$r++){ if($lab -eq 0){if([string]$ws.Cells.Item($r,9).Value2 -like '*bertrag*'){$lab=$r}} elseif($val -eq 0 -and $ws.Cells.Item($r,9).Value2 -ne $null){$val=$r} }
 if(-not($muster -and $lab -and $val)){throw "Vorlage nicht gefunden in $($ws.Name)"}
 $tmp=$wb.Worksheets.Add([Type]::Missing,$wb.Worksheets.Item($wb.Worksheets.Count))
 $ws.Range("A$($muster):H$($muster)").Copy($tmp.Range("A1"))|Out-Null
 $ws.Range("I$lab").Copy($tmp.Range("I2"))|Out-Null
 $ws.Range("I$val").Copy($tmp.Range("I3"))|Out-Null
 $ws.Range("A2:I60").ClearContents()|Out-Null
 $ws.Range("A2:I60").ClearFormats()|Out-Null
 $tmp.Range("A1:H1").Copy()|Out-Null
 $ws.Range("A2:H$last").PasteSpecial(-4122)|Out-Null
 $work=@();$r=1
 foreach($dt in $tage){
  $r++
  $ws.Cells.Item($r,2).Value2=[double][math]::Round(($dt-$epoch).TotalDays)
  # leer, solange das Ende fehlt; Ue-Abbau (Soll ohne Beginn/Ende) zaehlt weiter als Minus
  $ws.Cells.Item($r,6).Formula="=IF(E$r=`"`",`"`",E$r-D$r)"
  $ws.Cells.Item($r,7).Formula="=IF(AND(D$r<>`"`",E$r=`"`"),`"`",N(F$r)-C$r)"
  # Mo-Do ohne Feiertag: Soll 8:00, Beginn 7:00
  if([int]$dt.DayOfWeek -in 1..4 -and $hol -notcontains $dt.ToString('MM-dd')){$ws.Cells.Item($r,3).Value2=8/24; $ws.Cells.Item($r,4).Value2=7/24; $ws.Range("C$($r):D$($r)").NumberFormat='h:mm'}
  if($hol -contains $dt.ToString('MM-dd')){$ws.Cells.Item($r,1).Value2='Feiertag'}
  if($dt.DayOfWeek -ne 'Saturday'){$work+=$r}
 }
 # Uebertrag nur in Mo-Fr-Zeilen (Loeschen von Samstagen bleibt gefahrlos)
 $p1=$work[0];$p2=$work[1];$p3=$work[-2];$p4=$work[-1]
 foreach($p in @(@($p1,'I2'),@($p2,'I3'),@($p3,'I2'),@($p4,'I3'))){$tmp.Range($p[1]).Copy()|Out-Null; $ws.Range("I$($p[0])").PasteSpecial(-4122)|Out-Null}
 $ws.Range("I$p1").Value2='Übertrag'; $ws.Range("I$p3").Value2='Übertrag'
 if($m -eq 1){$ws.Range("I$p2").Value2=$carry}else{$ws.Range("I$p2").Formula="='$prevName'!I$prevRow"}
 $ws.Range("I$p4").Formula="=I$p2+SUM(G2:G$last)"
 $prevName=$ws.Name;$prevRow=$p4
 $ws.Range("B2").FormatConditions.Item(1).ModifyAppliesToRange($ws.Range("B2:B$last"))
 $ws.Range("A2:I$last").RowHeight=15
 $ws.Rows.Item(2).RowHeight=22.5
 $ps=$ws.PageSetup
 foreach($n in 'LeftHeader','CenterHeader','RightHeader','LeftFooter','CenterFooter','RightFooter'){$t=$ps.$n; if($t -match "$($Jahr-1)"){$ps.$n=$t.Replace("$($Jahr-1)","$Jahr")}}
 $ps.PrintArea="A1:I$last"; $ps.PaperSize=9; $ps.Zoom=$false; $ps.FitToPagesWide=1; $ps.FitToPagesTall=1
 $tmp.Delete()
 $ws.Activate(); $ws.Range("C2").Select()|Out-Null
 "{0}: {1} Tage, Seiten={2}" -f $ws.Name,$tage.Count,$ps.Pages.Count
}
$wb.Worksheets.Item(1).Activate()
$x.CalculateFull()
"Uebertrag: " + $wb.Worksheets.Item(12).Cells.Item($prevRow,9).Text + " (Dez-Ende neu, vor Eintraegen = Uebertrag aus Vorjahr)"
$wb.Save(); $wb.ExportAsFixedFormat(0,"$PSScriptRoot\a.pdf"); $wb.Close($false)
}finally{$x.Quit()}
