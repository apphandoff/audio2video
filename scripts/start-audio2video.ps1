param(
    [switch]$NoBrowser,
    [switch]$SkipInstall,
    [switch]$SmokeTest
)

$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$dashboardRoot = Join-Path $projectRoot 'dashboard'
$runtimeRoot = Join-Path $projectRoot '.audio2video\launcher'
$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
$vite = Join-Path $dashboardRoot 'node_modules\vite\bin\vite.js'
$backendProcess = $null
$frontendProcess = $null
$runningFile = Join-Path $runtimeRoot 'running.json'
$exitCode = 0
$createdVenv = $false

function Fail([string]$message) { throw $message }

function Require-Command([string]$name, [string]$help) {
    $command = Get-Command $name -ErrorAction SilentlyContinue
    if (-not $command) { Fail $help }
    return $command.Source
}

function Run-Checked([string]$label, [scriptblock]$operation) {
    Write-Host $label -ForegroundColor Cyan
    & $operation
    if ($LASTEXITCODE -ne 0) { Fail "$label failed (exit code $LASTEXITCODE)." }
}

function Test-FreePort([int]$port) {
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $port)
    try { $listener.Start(); return $true }
    catch [System.Net.Sockets.SocketException] { return $false }
    finally { $listener.Stop() }
}

function Find-FreePort([int]$first, [int]$last) {
    for ($port = $first; $port -le $last; $port++) {
        if (Test-FreePort $port) { return $port }
    }
    Fail "No free local port between $first and $last. Close an unused local server and try again."
}

function Test-Backend([int]$port) {
    try {
        $result = Invoke-RestMethod -Uri "http://127.0.0.1:$port/live" -TimeoutSec 2
        return $result.ok -eq $true -and $result.service -eq 'audio2video'
    } catch { return $false }
}

function Test-Dashboard([int]$port) {
    try {
        $result = Invoke-WebRequest -Uri "http://127.0.0.1:$port/" -UseBasicParsing -TimeoutSec 2
        return $result.StatusCode -eq 200 -and $result.Content.Contains('<div id="root"></div>')
    } catch { return $false }
}

function Wait-Ready([string]$label, [scriptblock]$check, [System.Diagnostics.Process]$process) {
    $deadline = (Get-Date).AddSeconds(90)
    while ((Get-Date) -lt $deadline) {
        if ($process.HasExited) { Fail "$label exited during startup. See the launcher logs in $runtimeRoot." }
        if (& $check) { return }
        Start-Sleep -Seconds 1
    }
    Fail "$label did not become ready within 90 seconds. See the launcher logs in $runtimeRoot."
}

function Stop-OwnedProcess([System.Diagnostics.Process]$process) {
    if ($null -ne $process -and -not $process.HasExited) {
        Stop-Process -Id $process.Id -ErrorAction SilentlyContinue
    }
}

try {
    Set-Location -LiteralPath $projectRoot
    New-Item -ItemType Directory -Path $runtimeRoot -Force | Out-Null
    Write-Host 'Audio2Video setup' -ForegroundColor Green

    # A scheduled channel run can own the API independently of this launcher.
    if ((Test-Backend 8001) -and (Test-Dashboard 5189)) {
        try {
            $probe = Invoke-RestMethod 'http://127.0.0.1:5189/api/youtube' -TimeoutSec 10
            if ($probe.root -eq (Join-Path $projectRoot 'youtube')) {
                Write-Host 'Already running: http://127.0.0.1:5189/' -ForegroundColor Green
                if (-not $NoBrowser) { Start-Process 'http://127.0.0.1:5189/' }
                return
            }
        } catch { Write-Host 'Existing dashboard connection could not be verified.' }
    }

    if (Test-Path -LiteralPath $runningFile) {
        try {
            $previous = Get-Content -LiteralPath $runningFile -Raw | ConvertFrom-Json
            if ($previous.projectRoot -eq $projectRoot -and
                [int]$previous.frontendPort -eq 5189 -and
                (Get-Process -Id $previous.backendPid -ErrorAction SilentlyContinue) -and
                (Get-Process -Id $previous.frontendPid -ErrorAction SilentlyContinue) -and
                (Test-Backend ([int]$previous.backendPort)) -and
                (Test-Dashboard ([int]$previous.frontendPort))) {
                $url = "http://127.0.0.1:$($previous.frontendPort)/"
                Write-Host "Already running: $url" -ForegroundColor Green
                if (-not $NoBrowser) { Start-Process $url }
                return
            }
        } catch { Write-Host 'Previous launcher state is stale; starting a new instance.' }
    }

    $node = Require-Command 'node.exe' 'Install Node.js 22.12 or newer, then double-click Start Audio2Video.cmd again.'
    $npm = Require-Command 'npm.cmd' 'Node.js is installed without npm. Reinstall Node.js, then try again.'
    $nodeVersion = [version]((& $node --version).TrimStart('v'))
    if ($nodeVersion.Major -lt 22 -or ($nodeVersion.Major -eq 22 -and $nodeVersion.Minor -lt 12)) {
        Fail "Node.js $nodeVersion is too old. Install Node.js 22.12 or newer."
    }

    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        if (Test-Path -LiteralPath (Join-Path $projectRoot '.venv')) {
            Fail 'The .venv folder exists but its Python is missing. Repair that environment before starting; existing files were not removed.'
        }
        $py = Require-Command 'py.exe' 'Install Python 3.11 with the Windows Python launcher, then double-click Start Audio2Video.cmd again.'
        & $py -3.11 --version 2>$null | Out-Null
        if ($LASTEXITCODE -ne 0) { Fail 'Python 3.11 is required. Install it, then double-click Start Audio2Video.cmd again.' }
        Run-Checked 'Creating a local Python environment...' { & $py -3.11 -m venv (Join-Path $projectRoot '.venv') }
        $createdVenv = $true
    }
    $pythonVersion = (& $python -c 'import sys; print(sys.version_info.major * 100 + sys.version_info.minor)').Trim()
    if ($pythonVersion -ne '311') { Fail "The local Python environment uses $pythonVersion; this project requires Python 3.11." }

    if (-not (Test-Path -LiteralPath (Join-Path $projectRoot '.env'))) {
        Copy-Item -LiteralPath (Join-Path $projectRoot '.env.example') -Destination (Join-Path $projectRoot '.env')
        Write-Host 'Created .env from the safe example. Existing .env files are never overwritten.'
    }

    $requirementsHash = (Get-FileHash -LiteralPath (Join-Path $projectRoot 'backend\requirements.txt') -Algorithm SHA256).Hash
    $requirementsMarker = Join-Path $runtimeRoot 'requirements.sha256'
    if (-not $SkipInstall -and
        ($createdVenv -or
         -not (Test-Path -LiteralPath $requirementsMarker) -or
         (Get-Content -LiteralPath $requirementsMarker -Raw).Trim() -ne $requirementsHash)) {
        Run-Checked 'Installing Python packages (first launch can take several minutes)...' {
            & $python -m pip install -r (Join-Path $projectRoot 'backend\requirements.txt')
        }
        Set-Content -LiteralPath $requirementsMarker -Value $requirementsHash -Encoding ascii
    }

    $lockHash = (Get-FileHash -LiteralPath (Join-Path $dashboardRoot 'package-lock.json') -Algorithm SHA256).Hash
    $lockMarker = Join-Path $runtimeRoot 'package-lock.sha256'
    if (-not $SkipInstall -and
        (-not (Test-Path -LiteralPath $vite -PathType Leaf) -or
         -not (Test-Path -LiteralPath $lockMarker) -or
         (Get-Content -LiteralPath $lockMarker -Raw).Trim() -ne $lockHash)) {
        Push-Location -LiteralPath $dashboardRoot
        try { Run-Checked 'Installing dashboard packages...' { & $npm ci } }
        finally { Pop-Location }
        Set-Content -LiteralPath $lockMarker -Value $lockHash -Encoding ascii
    }
    if (-not (Test-Path -LiteralPath $vite -PathType Leaf)) { Fail 'Dashboard packages are missing. Run the launcher without -SkipInstall.' }

    $ffmpeg = Get-Command 'ffmpeg.exe' -ErrorAction SilentlyContinue
    $ffprobe = Get-Command 'ffprobe.exe' -ErrorAction SilentlyContinue
    if (-not $ffmpeg -or -not $ffprobe) {
        $bundles = @(Get-ChildItem -Path (Join-Path $projectRoot '.tools\ffmpeg-extract\*\bin') -Directory -ErrorAction SilentlyContinue)
        foreach ($bundle in $bundles) {
            if ((Test-Path -LiteralPath (Join-Path $bundle.FullName 'ffmpeg.exe')) -and
                (Test-Path -LiteralPath (Join-Path $bundle.FullName 'ffprobe.exe'))) {
                $env:PATH = "$($bundle.FullName);$env:PATH"
                break
            }
        }
    }
    $ffmpeg = Get-Command 'ffmpeg.exe' -ErrorAction SilentlyContinue
    $ffprobe = Get-Command 'ffprobe.exe' -ErrorAction SilentlyContinue
    if (-not $ffmpeg -or -not $ffprobe) {
        Fail 'Install FFmpeg with ffprobe and add both to PATH, then start Audio2Video again. Video rendering needs both programs.'
    }

    $reuseBackend = Test-Backend 8001
    $backendPort = if ($reuseBackend) { 8001 } else { Find-FreePort 8001 8020 }
    $frontendPort = Find-FreePort 5189 5189
    $env:AUDIO2VIDEO_HOST = '127.0.0.1'
    $env:AUDIO2VIDEO_PORT = "$backendPort"
    $env:AUDIO2VIDEO_FRONTEND_ORIGINS = "http://127.0.0.1:$frontendPort,http://localhost:$frontendPort"
    $env:VITE_PROXY_TARGET = "http://127.0.0.1:$backendPort"
    $env:VITE_DEV_HOST = '127.0.0.1'
    $env:VITE_DEV_PORT = "$frontendPort"

    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    if (-not $reuseBackend) {
        $backendProcess = Start-Process -FilePath $python -ArgumentList @('-m', 'backend') `
            -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput (Join-Path $runtimeRoot "backend-$stamp.out.log") `
            -RedirectStandardError (Join-Path $runtimeRoot "backend-$stamp.err.log")
        Wait-Ready 'Backend' { Test-Backend $backendPort } $backendProcess
    } else { Write-Host 'Using the running channel backend; it will not be stopped by this launcher.' }

    $frontendProcess = Start-Process -FilePath $node `
        -ArgumentList @(('"' + $vite + '"'), '--host', '127.0.0.1', '--port', "$frontendPort", '--strictPort') `
        -WorkingDirectory $dashboardRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $runtimeRoot "dashboard-$stamp.out.log") `
        -RedirectStandardError (Join-Path $runtimeRoot "dashboard-$stamp.err.log")
    Wait-Ready 'Dashboard' { Test-Dashboard $frontendPort } $frontendProcess
    try {
        $probe = Invoke-RestMethod -Uri "http://127.0.0.1:$frontendPort/api/onboarding" -TimeoutSec 10
        if ($null -eq $probe.required) { Fail 'The dashboard is not connected to the Audio2Video API.' }
    } catch { Fail "The dashboard is not connected to the Audio2Video API: $($_.Exception.Message)" }

    $backendPid = if ($reuseBackend) { (Get-NetTCPConnection -State Listen -LocalPort $backendPort | Select-Object -First 1).OwningProcess } else { $backendProcess.Id }
    @{ projectRoot = $projectRoot; backendPid = $backendPid; frontendPid = $frontendProcess.Id;
       backendPort = $backendPort; frontendPort = $frontendPort } |
        ConvertTo-Json | Set-Content -LiteralPath $runningFile -Encoding utf8
    $url = "http://127.0.0.1:$frontendPort/"
    Write-Host "Ready: $url" -ForegroundColor Green
    Write-Host 'Complete the setup window in your browser. Keep this window open while using Audio2Video.'
    Write-Host 'Press Ctrl+C in this window to stop the local app.'
    if (-not $NoBrowser) { Start-Process $url }
    if ($SmokeTest) { return }

    # A failed health request is not evidence that an independently owned API exited.
    $backendWatchProcess = Get-Process -Id $backendPid -ErrorAction Stop
    while ($true) {
        $backendWatchProcess.Refresh()
        if ($backendWatchProcess.HasExited) { Fail "Backend stopped. See logs in $runtimeRoot." }
        if ($frontendProcess.HasExited) { Fail "Dashboard stopped. See logs in $runtimeRoot." }
        Start-Sleep -Seconds 2
    }
} catch {
    Write-Host "Audio2Video could not start: $($_.Exception.Message)" -ForegroundColor Red
    $exitCode = 1
} finally {
    if ($null -ne $frontendProcess -or $null -ne $backendProcess) {
        Stop-OwnedProcess $frontendProcess
        Stop-OwnedProcess $backendProcess
        Remove-Item -LiteralPath $runningFile -ErrorAction SilentlyContinue
    }
}
exit $exitCode
