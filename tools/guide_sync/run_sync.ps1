# Daily guide check/sync with a 30 minute hard timeout.
# Starts Ollama only when guides changed, then unloads the model.

param(
	[switch]$Hibernate
)

$ErrorActionPreference = "Stop"
$timeoutMinutes = 30
$idleHibernateMinutes = 15
$scriptDir = $PSScriptRoot
$repoRoot = (Resolve-Path (Join-Path $scriptDir "..\..")).Path
$dataDir = Join-Path ([Environment]::GetFolderPath("MyDocuments")) "Path of Building (PoE2)\Guides"
New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
$logPath = Join-Path $dataDir "sync.log"
$configPath = Join-Path $dataDir "config.json"
if (-not (Test-Path $configPath)) {
	$legacyConfig = Join-Path $scriptDir "config.json"
	$exampleConfig = Join-Path $scriptDir "config.example.json"
	if (Test-Path $legacyConfig) { $configPath = $legacyConfig }
	elseif (Test-Path $exampleConfig) { $configPath = $exampleConfig }
}
$startedAt = Get-Date
$deadline = $startedAt.AddMinutes($timeoutMinutes)
$startedOllama = $false
$ollamaProcess = $null
$exitCode = 0

function Write-SyncLog([string]$Message) {
	$line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
	Add-Content -Path $logPath -Value $line -Encoding UTF8
	Write-Host $line
}

function Get-RemainingMs {
	$left = [int]($deadline - (Get-Date)).TotalMilliseconds
	if ($left -le 0) {
		throw "Guide sync exceeded the $timeoutMinutes minute timeout"
	}
	return $left
}

function Get-TranslatorModel {
	if (Test-Path $configPath) {
		$cfg = Get-Content -Raw -Path $configPath | ConvertFrom-Json
		if ($cfg.model) { return [string]$cfg.model }
	}
	return "qwen2.5:14b"
}

function Find-GuideSync {
	$exe = Join-Path $scriptDir "guide_sync.exe"
	if (Test-Path $exe) {
		return @{ File = $exe; Prefix = @() }
	}
	$py = Get-Command python -ErrorAction SilentlyContinue
	if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
	if (-not $py) { throw "Python or guide_sync.exe not found" }
	$main = Join-Path $scriptDir "__main__.py"
	return @{ File = $py.Source; Prefix = @($main) }
}

function Invoke-GuideSync([string[]]$CliArgs) {
	$cli = Find-GuideSync
	$stdout = Join-Path $env:TEMP ("guide_sync_out_{0}.txt" -f [guid]::NewGuid())
	$stderr = Join-Path $env:TEMP ("guide_sync_err_{0}.txt" -f [guid]::NewGuid())
	$argList = @($cli.Prefix + @("--root", $repoRoot, "--data-dir", $dataDir) + $CliArgs)
	try {
		$proc = Start-Process -FilePath $cli.File -ArgumentList $argList -WorkingDirectory $scriptDir -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru -NoNewWindow
		$waited = $proc.WaitForExit((Get-RemainingMs))
		if (-not $waited) {
			Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
			throw "Guide sync exceeded the $timeoutMinutes minute timeout"
		}
		$outText = ""
		$errText = ""
		if (Test-Path $stdout) { $outText = Get-Content -Raw -Path $stdout }
		if (Test-Path $stderr) { $errText = Get-Content -Raw -Path $stderr }
		if ($outText) { Write-SyncLog $outText.TrimEnd() }
		if ($errText) { Write-SyncLog $errText.TrimEnd() }
		return @{
			ExitCode = $proc.ExitCode
			Output = (($outText, $errText) -join "`n")
		}
	}
	finally {
		Remove-Item -Force -ErrorAction SilentlyContinue $stdout, $stderr
	}
}

function Get-LastJson([string]$Text) {
	$lines = $Text -split "`r?`n"
	for ($i = $lines.Length - 1; $i -ge 0; $i--) {
		$line = $lines[$i].Trim()
		if ($line.StartsWith("{")) {
			return $line | ConvertFrom-Json
		}
	}
	return $null
}

function Test-OllamaUp {
	try {
		Invoke-WebRequest -Uri "http://127.0.0.1:11434/api/tags" -UseBasicParsing -TimeoutSec 3 | Out-Null
		return $true
	}
	catch {
		return $false
	}
}

function Start-OllamaIfNeeded {
	if (Test-OllamaUp) {
		Write-SyncLog "Ollama already running"
		return
	}
	$ollama = Get-Command ollama -ErrorAction SilentlyContinue
	if (-not $ollama) { throw "ollama not found in PATH" }
	Write-SyncLog "Starting ollama serve"
	$script:ollamaProcess = Start-Process -FilePath $ollama.Source -ArgumentList "serve" -PassThru -WindowStyle Hidden
	$script:startedOllama = $true
	$until = (Get-Date).AddSeconds(30)
	while ((Get-Date) -lt $until) {
		if (Test-OllamaUp) { return }
		Start-Sleep -Milliseconds 500
		[void](Get-RemainingMs)
	}
	throw "Ollama did not start"
}

function Stop-OwnedOllama([string]$Model) {
	$ollama = Get-Command ollama -ErrorAction SilentlyContinue
	if ($ollama -and $Model) {
		try {
			& $ollama.Source stop $Model | Out-Null
			Write-SyncLog "ollama stop $Model"
		}
		catch {
			Write-SyncLog "ollama stop failed: $($_.Exception.Message)"
		}
	}
	if ($startedOllama) {
		if ($ollamaProcess -and -not $ollamaProcess.HasExited) {
			Stop-Process -Id $ollamaProcess.Id -Force -ErrorAction SilentlyContinue
		}
		Get-Process -Name "ollama" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
		Write-SyncLog "Stopped Ollama processes started by this script"
	}
}

function Get-UserIdleMinutes {
	Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class GuideSyncIdle {
	[StructLayout(LayoutKind.Sequential)]
	struct LASTINPUTINFO {
		public uint cbSize;
		public uint dwTime;
	}
	[DllImport("user32.dll")]
	static extern bool GetLastInputInfo(ref LASTINPUTINFO plii);
	public static uint GetIdleMilliseconds() {
		LASTINPUTINFO info = new LASTINPUTINFO();
		info.cbSize = (uint)Marshal.SizeOf(info);
		if (!GetLastInputInfo(ref info)) { return 0; }
		return unchecked((uint)Environment.TickCount - info.dwTime);
	}
}
"@
	return [GuideSyncIdle]::GetIdleMilliseconds() / 60000.0
}

$model = Get-TranslatorModel

try {
	Write-SyncLog "check start"
	$check = Invoke-GuideSync @("check")
	if ($check.ExitCode -ne 0) {
		throw "guide_sync check failed with exit $($check.ExitCode)"
	}
	$payload = Get-LastJson $check.Output
	$changed = $false
	if ($payload -and $payload.results) {
		foreach ($item in $payload.results) {
			if ($item.changed) { $changed = $true }
		}
	}
	if (-not $changed) {
		Write-SyncLog "no guide updates"
	}
	else {
		Write-SyncLog "updates found, starting sync"
		Start-OllamaIfNeeded
		$sync = Invoke-GuideSync @("sync")
		if ($sync.ExitCode -ne 0) {
			throw "guide_sync sync failed with exit $($sync.ExitCode)"
		}
		Write-SyncLog "sync finished"
	}
}
catch {
	$exitCode = 1
	Write-SyncLog ("ERROR: " + $_.Exception.Message)
}
finally {
	try {
		Stop-OwnedOllama $model
	}
	catch {
		Write-SyncLog ("Ollama cleanup failed: " + $_.Exception.Message)
	}
	if ($Hibernate) {
		try {
			$idle = Get-UserIdleMinutes
			Write-SyncLog ("user idle minutes: {0:N1}" -f $idle)
			if ($idle -ge $idleHibernateMinutes) {
				Write-SyncLog "hibernating"
				shutdown /h
			}
			else {
				Write-SyncLog "user active, skip hibernate"
			}
		}
		catch {
			Write-SyncLog ("hibernate check failed: " + $_.Exception.Message)
		}
	}
}

exit $exitCode
