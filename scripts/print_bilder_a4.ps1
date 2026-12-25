# Druckt Bilder (z. B. Scans) je auf eine A4-Seite, einseitig, Hauptfach. Aufruf: -Ordner <Pfad mit seite_*.jpg> -Name <Jobname>
param([Parameter(Mandatory)][string]$Ordner,[string]$Name='Scan')
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Drawing
$script:f=@(Get-ChildItem -LiteralPath $Ordner -Filter 'seite_*.jpg' | Sort-Object Name); if(!$f.Count){throw 'keine Bilder'}
$script:i=0
$d=New-Object Drawing.Printing.PrintDocument
$d.PrinterSettings.PrinterName='HPCE59BF (HP ENVY Inspire 7900 series)'
if(!$d.PrinterSettings.IsValid){throw 'Drucker fehlt'}
$d.PrinterSettings.Duplex='Simplex'; $d.PrinterSettings.Copies=1; $d.DocumentName=$Name
$a4=$d.PrinterSettings.PaperSizes | ? {$_.Kind -eq 'A4'} | select -First 1; if($a4){$d.DefaultPageSettings.PaperSize=$a4}
$d.DefaultPageSettings.Landscape=$false
$d.PrintController=New-Object Drawing.Printing.StandardPrintController
$d.add_PrintPage({param($s,$e)
  $b=[Drawing.Image]::FromFile($script:f[$script:i].FullName); $a=$e.PageSettings.PrintableArea
  $k=[Math]::Min($a.Width/$b.Width,$a.Height/$b.Height); $w=$b.Width*$k; $h=$b.Height*$k
  $e.Graphics.DrawImage($b,[single](($a.Width-$w)/2),[single](($a.Height-$h)/2),[single]$w,[single]$h); $b.Dispose()
  $script:i++; $e.HasMorePages=$script:i -lt $script:f.Count })
$d.Print(); "gesendet: $script:i Seiten, Papier $($d.DefaultPageSettings.PaperSize.PaperName)"
