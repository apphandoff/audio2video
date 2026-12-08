"""Exercise the launcher's actual watchdog with real process handles."""

from pathlib import Path
import shutil
import subprocess
import sys
import unittest


class LauncherWatchdogTests(unittest.TestCase):
    def test_unavailable_health_probe_is_not_process_exit(self):
        root = Path(__file__).resolve().parents[1]
        shell = shutil.which("pwsh") or shutil.which("powershell")
        self.assertIsNotNone(shell, "PowerShell is required for this launcher check")
        launcher = str(root / "scripts" / "start-audio2video.ps1").replace("'", "''")
        python = sys.executable.replace("'", "''")
        script = rf"""
$ErrorActionPreference = 'Stop'
$taskAst = [System.Management.Automation.Language.Parser]::ParseFile('{launcher}', [ref]$null, [ref]$null)
foreach ($taskName in @('Fail', 'Test-Backend')) {{
    $taskFunction = $taskAst.Find({{ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $taskName }}, $true)
    Invoke-Expression $taskFunction.Extent.Text
}}
$taskLoop = $taskAst.Find({{ param($node) $node -is [System.Management.Automation.Language.WhileStatementAst] -and $node.Condition.Extent.Text -eq '$true' }}, $true)
if (-not $taskLoop) {{ throw 'The production watchdog loop was not found.' }}
$taskBody = $taskLoop.Body.Extent.Text
$taskWatchdog = [scriptblock]::Create($taskBody.Substring(1, $taskBody.Length - 2))
$taskSocket = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
$taskSocket.Start()
$backendPort = $taskSocket.LocalEndpoint.Port
$taskSocket.Stop()
if (Test-Backend $backendPort) {{ throw 'The isolated closed-port probe unexpectedly succeeded.' }}
$runtimeRoot = 'isolated watchdog check'
$reuseBackend = $true
$backendProcess = $null
$backendWatchProcess = [System.Diagnostics.Process]::GetCurrentProcess()
$frontendProcess = [System.Diagnostics.Process]::GetCurrentProcess()
& $taskWatchdog
if ($backendWatchProcess.HasExited -or $frontendProcess.HasExited) {{ throw 'A live process was lost.' }}
Write-Output 'PASS: unavailable health endpoint did not stop live processes.'
$taskChild = Start-Process -FilePath '{python}' -ArgumentList '-c', '"import time; time.sleep(30)"' -WindowStyle Hidden -PassThru
try {{
    $backendWatchProcess = $taskChild
    Stop-Process -Id $taskChild.Id
    if (-not $taskChild.WaitForExit(5000)) {{ throw 'The actual child process did not exit.' }}
    $taskRejected = $false
    try {{ & $taskWatchdog }} catch {{
        if ($_.Exception.Message -notlike 'Backend stopped.*') {{ throw }}
        $taskRejected = $true
    }}
    if (-not $taskRejected) {{ throw 'An actual backend exit was ignored.' }}
    Write-Output 'PASS: an actual backend process exit was detected.'
}} finally {{
    if (-not $taskChild.HasExited) {{ Stop-Process -Id $taskChild.Id }}
}}
"""
        result = subprocess.run(
            [shell, "-NoProfile", "-Command", script],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("unavailable health endpoint did not stop", result.stdout)
        self.assertIn("actual backend process exit was detected", result.stdout)


if __name__ == "__main__":
    unittest.main()
