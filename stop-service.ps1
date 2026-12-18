param([int]$Port = 8765, [switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
$listener = @(Get-NetTCPConnection -State Listen | Where-Object LocalPort -eq $Port)
if (!$listener.Count) {
    Write-Host "Agent Studio is already stopped."
    exit 0
}
if ($listener.Count -ne 1 -or $listener[0].LocalAddress -ne '127.0.0.1') {
    throw "Unexpected listener on port $Port. Nothing stopped."
}
$ownerId = $listener[0].OwningProcess
$process = Get-Process -Id $ownerId
$info = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerId"
if ($info.Name -ne 'python.exe' -or $info.CommandLine -notmatch "\s-m uvicorn app\.main:app (?:--host 127\.0\.0\.1 )?--port $Port --no-access-log\s*$") {
    throw "Another application owns port $Port. Nothing stopped."
}
$api = Invoke-RestMethod "http://127.0.0.1:$Port/openapi.json" -TimeoutSec 5
if ($api.info.title -ne 'Agent Studio' -or !$api.paths.'/api/plan') {
    throw "Could not verify Agent Studio. Nothing stopped."
}
if ($CheckOnly) {
    Write-Host "Agent Studio is running (PID $ownerId)."
    Write-Host "http://127.0.0.1:$Port/"
    exit 0
}
Stop-Process -InputObject $process
if (!$process.WaitForExit(5000)) { throw 'Timed out waiting for Agent Studio to stop.' }
Write-Host "Agent Studio stopped."
