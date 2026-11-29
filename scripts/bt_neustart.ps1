# Bluetooth-Funk aus/ein (ohne Admin) + Verbindungsstatus. Aufruf: bt_neustart.sh
[Console]::OutputEncoding=[Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime]
$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op,$t){ $x=$asTask.MakeGenericMethod($t).Invoke($null,@($op)); $null=$x.Wait(15000); $x.Result }
$null=Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus])
$bt=(Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])) | Where-Object Kind -eq 'Bluetooth'
"vorher: $($bt.State)"
try { $null=Await ($bt.SetStateAsync('Off')) ([Windows.Devices.Radios.RadioAccessStatus]); Start-Sleep 5 }
finally { $null=Await ($bt.SetStateAsync('On')) ([Windows.Devices.Radios.RadioAccessStatus]) }
Start-Sleep 20
"nachher: $($bt.State)"
Get-PnpDevice -Class Bluetooth | Where-Object { $_.InstanceId -match '^BTH(LE)?\\DEV_' } | ForEach-Object {
  $c=(Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName '{83DA6326-97A6-4088-9453-A1923F573B29} 15').Data
  "{0} | verbunden={1}" -f $_.FriendlyName,$c }
