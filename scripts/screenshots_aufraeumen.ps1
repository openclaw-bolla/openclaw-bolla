# Windows-Screenshots (nur Hauptordner, nur Standardname) in den Papierkorb. Chris 29.11.2026
param([int]$Tage = 7)
[Console]::OutputEncoding=[Text.Encoding]::UTF8
Add-Type -AssemblyName Microsoft.VisualBasic
$ordner='D:\OneDrive\Bilder\Screenshots'
$grenze=(Get-Date).AddDays(-$Tage)
$ok=0; $fehler=0
Get-ChildItem -LiteralPath $ordner -File | Where-Object { $_.Name -match '^Screenshot \d{4}-\d{2}-\d{2} .*\.png$' -and $_.LastWriteTime -lt $grenze } | ForEach-Object {
  try { [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($_.FullName,'OnlyErrorDialogs','SendToRecycleBin'); $ok++ } catch { $fehler++ } }
"{0:yyyy-MM-dd HH:mm} aelter als {1} Tage: {2} in Papierkorb, {3} Fehler" -f (Get-Date),$Tage,$ok,$fehler
