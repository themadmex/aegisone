$ErrorActionPreference = 'Stop'
$root = Join-Path $env:LOCALAPPDATA 'AegisOneOps'
$python = Join-Path (Split-Path (Get-Command python.exe).Source) 'pythonw.exe'
foreach ($file in @('source.dpapi','identity.dpapi','recipient.txt','age.exe','cacert.pem','pgsql\bin\pg_dump.exe','pgsql\bin\pg_restore.exe','pgsql\bin\psql.exe')) {
    if (!(Test-Path -LiteralPath (Join-Path $root $file))) { throw "Missing $file" }
}
if (!(Test-Path -LiteralPath $python)) { throw "Missing pythonw.exe" }
foreach ($file in @('watch.py','vault.py','backup.py','restore.py','dispatch.py')) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $root
}
$action = New-ScheduledTaskAction -Execute $python -WorkingDirectory $root -Argument ('-E -s "' + $root + '\watch.py"')
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 15)
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName 'AegisOne Recovery' -Trigger $trigger -Action $action -Settings $settings -Principal $principal -Force
