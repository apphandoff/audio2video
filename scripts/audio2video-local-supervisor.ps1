$ErrorActionPreference = 'Stop'

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$mutexCreated = $false
$supervisorMutex = [System.Threading.Mutex]::new(
    $false,
    'Local\Audio2VideoLocalSupervisor',
    [ref]$mutexCreated
)
if (-not $supervisorMutex.WaitOne(0)) {
    exit 0
}

$RuntimeRoot = Join-Path $ProjectRoot '.audio2video\local-runtime'
$LogRoot = Join-Path $RuntimeRoot 'logs'
$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$DashboardRoot = Join-Path $ProjectRoot 'dashboard'
$ViteEntry = Join-Path $DashboardRoot 'node_modules\vite\bin\vite.js'
$Node = (Get-Command node.exe -ErrorAction Stop).Source
$BackendUrl = 'http://127.0.0.1:8001/live'
$FrontendUrl = 'http://127.0.0.1:5189/'
$BackendPort = 8001
$FrontendPort = 5189
$CheckEverySeconds = 5
$RestartCooldownSeconds = 15
$PortWarningIntervalSeconds = 60

New-Item -ItemType Directory -Path $LogRoot -Force | Out-Null
$SupervisorLog = Join-Path $LogRoot 'supervisor.log'

function Write-SupervisorLog {
    param([Parameter(Mandatory)][string]$Message)
    $line = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Add-Content -LiteralPath $SupervisorLog -Value $line -Encoding UTF8
}

function Test-HttpReady {
    param([Parameter(Mandatory)][string]$Url)
    $status = Get-HttpStatus -Url $Url
    return $status -ge 200 -and $status -lt 400
}

function Get-HttpStatus {
    param([Parameter(Mandatory)][string]$Url)
    try {
        $response = Invoke-WebRequest -Uri $Url -TimeoutSec 5 -UseBasicParsing
        return [int]$response.StatusCode
    }
    catch {
        $response = $_.Exception.Response
        if ($null -ne $response -and $null -ne $response.StatusCode) {
            return [int]$response.StatusCode
        }
        return 0
    }
}

function Get-PortListeners {
    param([Parameter(Mandatory)][int]$Port)
    try {
        return @(Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction Stop |
            Select-Object -ExpandProperty OwningProcess -Unique)
    }
    catch {
        return @()
    }
}

function Get-ProjectBackendRootIds {
    param([Parameter(Mandatory)][int[]]$ListenerIds)

    $processes = @{}
    Get-CimInstance Win32_Process | ForEach-Object {
        $processes[[int]$_.ProcessId] = $_
    }
    $expectedPython = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
    $roots = [System.Collections.Generic.List[int]]::new()

    foreach ($listenerId in $ListenerIds) {
        $currentId = [int]$listenerId
        while ($currentId -gt 0 -and $processes.ContainsKey($currentId)) {
            $process = $processes[$currentId]
            $commandLine = [string]$process.CommandLine
            if ($process.Name -ieq 'python.exe' -and
                $commandLine.IndexOf($expectedPython, [System.StringComparison]::OrdinalIgnoreCase) -ge 0 -and
                $commandLine -match '(?i)(^|\s)-m\s+backend(?:\s|$)') {
                $roots.Add([int]$process.ProcessId)
                break
            }
            $currentId = [int]$process.ParentProcessId
        }
    }

    return @($roots | Sort-Object -Unique)
}

function Stop-ProjectBackendTree {
    param([Parameter(Mandatory)][int]$RootProcessId)

    $taskkill = Join-Path $env:WINDIR 'System32\taskkill.exe'
    $result = & $taskkill /PID $RootProcessId /T /F 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "Could not stop verified Audio2Video backend process tree $RootProcessId. $($result -join ' ')"
    }
}

function Start-LoggedProcess {
    param(
        [Parameter(Mandatory)][string]$Label,
        [Parameter(Mandatory)][string]$Executable,
        [Parameter(Mandatory)][string[]]$Arguments,
        [Parameter(Mandatory)][string]$WorkingDirectory
    )

    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $stdout = Join-Path $LogRoot "$Label-$stamp.stdout.log"
    $stderr = Join-Path $LogRoot "$Label-$stamp.stderr.log"
    $child = Start-Process -FilePath $Executable -ArgumentList $Arguments `
        -WorkingDirectory $WorkingDirectory -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    Write-SupervisorLog ("started {0}; pid={1}; stdout={2}; stderr={3}" -f $Label, $child.Id, $stdout, $stderr)
    return $child
}

if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Audio2Video virtual-environment Python is missing: $Python"
}
if (-not (Test-Path -LiteralPath $ViteEntry -PathType Leaf)) {
    throw "Vite entry point is missing: $ViteEntry"
}

# These historical runs were deliberately left untouched. New and current
# sessions, including the active fresh run, remain eligible for normal recovery.
$env:AUDIO2VIDEO_RECOVERY_EXCLUDE_SESSION_IDS = 'EQYZ6537,ZFFQ8253,WLCE4309,WWIU6166'
$env:AUDIO2VIDEO_IMAGE_WORKERS = '6'
$env:AUDIO2VIDEO_HOST = '127.0.0.1'
$env:AUDIO2VIDEO_PORT = '8001'
$env:VITE_PROXY_TARGET = 'http://127.0.0.1:8001'

$backendProcess = $null
$frontendProcess = $null
$lastBackendStart = [datetime]::MinValue
$lastFrontendStart = [datetime]::MinValue
$lastBackendPortWarning = [datetime]::MinValue
$lastFrontendPortWarning = [datetime]::MinValue
$backendWasReady = $false
$backendFailureCount = 0
$frontendWasReady = $false

Write-SupervisorLog ("supervisor online; root={0}; api={1}; dashboard={2}" -f $ProjectRoot, $BackendUrl, $FrontendUrl)

while ($true) {
    $now = Get-Date

    $backendStatus = Get-HttpStatus -Url $BackendUrl
    $backendReady = $backendStatus -ge 200 -and $backendStatus -lt 400
    if ($backendReady) {
        if (-not $backendWasReady) { Write-SupervisorLog 'backend health check passed' }
        $backendWasReady = $true
        $backendFailureCount = 0
    }
    else {
        if ($backendWasReady) { Write-SupervisorLog 'backend health check failed; inspecting listener before restart' }
        $backendWasReady = $false
        $backendFailureCount++
        $listeners = @(Get-PortListeners -Port $BackendPort)
        if ($listeners.Count -gt 0) {
            $managedRoots = @(Get-ProjectBackendRootIds -ListenerIds $listeners)
            $restartDue = ($backendStatus -eq 404) -or ($backendFailureCount -ge 3)
            $cooldownElapsed = ($now - $lastBackendStart).TotalSeconds -ge $RestartCooldownSeconds
            if ($managedRoots.Count -gt 0 -and $restartDue -and $cooldownElapsed) {
                foreach ($rootId in $managedRoots) {
                    Write-SupervisorLog ("backend liveness returned HTTP {0}; restarting verified project process tree rooted at pid {1}" -f $backendStatus, $rootId)
                    try {
                        Stop-ProjectBackendTree -RootProcessId $rootId
                    }
                    catch {
                        Write-SupervisorLog ("backend restart could not stop pid {0}: {1}" -f $rootId, $_.Exception.Message)
                    }
                }
                Start-Sleep -Seconds 1
                if (@(Get-PortListeners -Port $BackendPort).Count -eq 0) {
                    try {
                        $backendProcess = Start-LoggedProcess -Label 'backend' -Executable $Python `
                            -Arguments @('-m', 'backend') -WorkingDirectory $ProjectRoot
                        $lastBackendStart = $now
                        $backendFailureCount = 0
                    }
                    catch {
                        Write-SupervisorLog ("backend start failed after managed restart: {0}" -f $_.Exception.Message)
                        $lastBackendStart = $now
                    }
                }
                else {
                    Write-SupervisorLog ("backend port {0} remains occupied after stopping the verified project process; not launching a competing server" -f $BackendPort)
                }
            }
            elseif ($managedRoots.Count -eq 0 -and
                    ($now - $lastBackendPortWarning).TotalSeconds -ge $PortWarningIntervalSeconds) {
                Write-SupervisorLog ("backend port {0} is occupied by unrecognized pid(s) {1}; refusing to kill or compete with an unknown listener" -f $BackendPort, ($listeners -join ','))
                $lastBackendPortWarning = $now
            }
            elseif ($managedRoots.Count -gt 0 -and
                    ($now - $lastBackendPortWarning).TotalSeconds -ge $PortWarningIntervalSeconds) {
                Write-SupervisorLog ("verified project backend pid(s) {0} are not live yet; awaiting the restart threshold" -f ($managedRoots -join ','))
                $lastBackendPortWarning = $now
            }
        }
        elseif (($now - $lastBackendStart).TotalSeconds -ge $RestartCooldownSeconds) {
            try {
                $backendProcess = Start-LoggedProcess -Label 'backend' -Executable $Python `
                    -Arguments @('-m', 'backend') -WorkingDirectory $ProjectRoot
                $lastBackendStart = $now
            }
            catch {
                Write-SupervisorLog ("backend start failed: {0}" -f $_.Exception.Message)
                $lastBackendStart = $now
            }
        }
    }

    $frontendReady = Test-HttpReady -Url $FrontendUrl
    if ($frontendReady) {
        if (-not $frontendWasReady) { Write-SupervisorLog 'dashboard HTTP check passed' }
        $frontendWasReady = $true
    }
    else {
        if ($frontendWasReady) { Write-SupervisorLog 'dashboard HTTP check failed; inspecting listener before restart' }
        $frontendWasReady = $false
        $listeners = @(Get-PortListeners -Port $FrontendPort)
        if ($listeners.Count -gt 0) {
            if (($now - $lastFrontendPortWarning).TotalSeconds -ge $PortWarningIntervalSeconds) {
                Write-SupervisorLog ("dashboard port {0} is occupied by pid(s) {1}, but HTTP is not ready; will not kill an unknown listener" -f $FrontendPort, ($listeners -join ','))
                $lastFrontendPortWarning = $now
            }
        }
        elseif (($now - $lastFrontendStart).TotalSeconds -ge $RestartCooldownSeconds) {
            try {
                $frontendProcess = Start-LoggedProcess -Label 'dashboard' -Executable $Node `
                    -Arguments @($ViteEntry, '--host', '127.0.0.1', '--port', '5189') `
                    -WorkingDirectory $DashboardRoot
                $lastFrontendStart = $now
            }
            catch {
                Write-SupervisorLog ("dashboard start failed: {0}" -f $_.Exception.Message)
                $lastFrontendStart = $now
            }
        }
    }

    Start-Sleep -Seconds $CheckEverySeconds
}
