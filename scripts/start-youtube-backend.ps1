param()
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$api = 'http://127.0.0.1:8001'
try {
    $live = Invoke-RestMethod "$api/live" -TimeoutSec 3
    if ($live.ok -and $live.service -eq 'audio2video') {
        Write-Output $api
        exit 0
    }
} catch { # A missing API needs starting, not a pipeline restart.
}
if (Get-NetTCPConnection -State Listen -LocalPort 8001 -ErrorAction SilentlyContinue) {
    throw 'Port 8001 belongs to another process. No process was stopped.'
}
$runtime = Join-Path $projectRoot '.audio2video\launcher'
New-Item -ItemType Directory -Path $runtime -Force | Out-Null
$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Install the project dependencies first.' }
$env:AUDIO2VIDEO_PORT = '8001'
$env:AUDIO2VIDEO_HOST = '127.0.0.1'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$process = Start-Process -FilePath $python -ArgumentList '-m','backend' -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $runtime "youtube-backend-$stamp.out.log") -RedirectStandardError (Join-Path $runtime "youtube-backend-$stamp.err.log")
for ($attempt = 0; $attempt -lt 30; $attempt++) {
    if ($process.HasExited) { throw "Backend exited; read youtube-backend-$stamp.err.log." }
    try {
        $live = Invoke-RestMethod "$api/live" -TimeoutSec 2
        if ($live.ok -and $live.service -eq 'audio2video') { Write-Output $api; exit 0 }
    } catch { }
    Start-Sleep -Seconds 1
}
throw 'Backend startup has not responded yet. Inspect the same process and its log; do not create another backend.'
