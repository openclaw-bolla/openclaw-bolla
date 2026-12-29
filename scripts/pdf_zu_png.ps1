# Wandelt ein PDF in PNGs (p1.png ...) fuer print_bilder_a4.ps1. Aufruf: -Pdf <Windows-Pfad> -Ziel <Windows-Ordner>
param([Parameter(Mandatory)][string]$Pdf,[Parameter(Mandatory)][string]$Ziel)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime];$null=[Windows.Data.Pdf.PdfDocument,Windows.Data.Pdf,ContentType=WindowsRuntime];$null=[Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$m=[System.WindowsRuntimeSystemExtensions].GetMethods()|?{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1}
$op=($m|?{$_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0];$ac=($m|?{$_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction'})[0]
function A($o,$t){$k=$op.MakeGenericMethod($t).Invoke($null,@($o));$k.Wait();$k.Result}
$f=A ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Pdf)) ([Windows.Storage.StorageFile])
$d=A ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($f)) ([Windows.Data.Pdf.PdfDocument])
for($i=0;$i -lt $d.PageCount;$i++){$p=$d.GetPage($i);$s=New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
$o=[Windows.Data.Pdf.PdfPageRenderOptions,Windows.Data.Pdf,ContentType=WindowsRuntime]::new();$o.DestinationWidth=3508
$ac.Invoke($null,@($p.RenderToStreamAsync($s,$o))).Wait()
$n=[System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($s.GetInputStreamAt(0));$w=[IO.File]::Create((Join-Path $Ziel "p$($i+1).png"));$n.CopyTo($w);$w.Close()}
"Seiten: $($d.PageCount)"
