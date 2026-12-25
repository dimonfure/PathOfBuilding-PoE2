# Merge upstream PoB into ru-mod, refresh localization, rebuild the fork manifest.

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $repoRoot

function Invoke-Git {
	param([Parameter(ValueFromRemainingArguments = $true)][string[]]$GitArgs)
	& git @GitArgs
	if ($LASTEXITCODE -ne 0) {
		throw "git $($GitArgs -join ' ') failed"
	}
}

$branch = (& git rev-parse --abbrev-ref HEAD).Trim()
if ($branch -ne "ru-mod") {
	throw "Run this script on branch ru-mod (now $branch)"
}
if ((& git status --porcelain)) {
	throw "Working tree is not clean"
}

$remotes = & git remote
if ($remotes -notcontains "upstream") {
	Invoke-Git remote add upstream https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2.git
}

Invoke-Git fetch upstream
$upstreamRef = "upstream/dev"
& git rev-parse --verify $upstreamRef 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
	$upstreamRef = "upstream/master"
	& git rev-parse --verify $upstreamRef 2>$null | Out-Null
	if ($LASTEXITCODE -ne 0) {
		throw "Neither upstream/dev nor upstream/master exists"
	}
}

Write-Host "Merging $upstreamRef into ru-mod"
& git merge --no-edit $upstreamRef
if ($LASTEXITCODE -ne 0) {
	Write-Host "Merge conflict. Resolve these files and rerun:"
	& git diff --name-only --diff-filter=U
	exit 1
}

Write-Host "Rebuilding game-data dictionaries"
& (Join-Path $PSScriptRoot "build_ru_data.ps1")
if ($LASTEXITCODE -ne 0) { throw "build_ru_data.ps1 failed" }

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) { $python = Get-Command py -ErrorAction SilentlyContinue }
if (-not $python) { throw "Python not found" }

$uiScript = @'
import json
import re
import urllib.request
from pathlib import Path

root = Path(".").resolve()
ru_path = root / "src" / "L10n" / "ru.lua"
user_cfg = Path.home() / "Documents" / "Path of Building (PoE2)" / "Guides" / "config.json"
example_cfg = root / "tools" / "guide_sync" / "config.example.json"
legacy_cfg = root / "tools" / "guide_sync" / "config.json"
cfg_path = user_cfg if user_cfg.is_file() else (legacy_cfg if legacy_cfg.is_file() else example_cfg)
text = ru_path.read_text(encoding="utf-8")
keys = set(re.findall(r'\["((?:\\.|[^"\\])*)"\]\s*=', text))
tsv = root / "src" / "L10n" / "ru_exact.tsv"
if tsv.is_file():
    for line in tsv.read_text(encoding="utf-8").splitlines():
        if "\t" in line:
            keys.add(line.split("\t", 1)[0])

skip = {"Export", "Data", "L10n", "TreeData"}
found = []
seen = set()
for path in (root / "src").rglob("*.lua"):
    if any(part in skip for part in path.parts):
        continue
    src = path.read_text(encoding="utf-8", errors="ignore")
    for match in re.finditer(r'"((?:\\.|[^"\\])*)"', src):
        value = match.group(1).replace(r"\"", '"').replace(r"\\", "\\")
        if value in seen or value in keys:
            continue
        if len(value) < 3 or len(value) > 180:
            continue
        if not re.search(r"[A-Za-z]", value):
            continue
        if value.startswith(("http://", "https://", "src/", "Data/")):
            continue
        if "/" in value and " " not in value:
            continue
        if not re.search(r"[A-Z ]", value):
            continue
        seen.add(value)
        found.append(value)

if not found:
    print("No new UI strings")
    raise SystemExit(0)

cfg = {"base_url": "http://localhost:11434/v1", "model": "qwen2.5:14b", "api_key": "", "temperature": 0.2}
if cfg_path.is_file():
    cfg.update(json.loads(cfg_path.read_text(encoding="utf-8")))

def translate(english: str) -> str:
    prompt = (
        "Translate this Path of Building UI string into Russian.\n"
        "Rules: increased = увеличение; more = больше.\n"
        "Return only the translation.\n\n"
        + english
    )
    payload = {
        "model": cfg["model"],
        "temperature": cfg.get("temperature", 0.2),
        "messages": [
            {"role": "system", "content": "You translate Path of Building interface text."},
            {"role": "user", "content": prompt},
        ],
    }
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if cfg.get("api_key"):
        headers["Authorization"] = "Bearer " + str(cfg["api_key"])
    req = urllib.request.Request(str(cfg["base_url"]).rstrip("/") + "/chat/completions", data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    ru = data["choices"][0]["message"]["content"].strip().strip('"')
    ru = re.sub(r"\bincreased\b", "увеличение", ru, flags=re.I)
    ru = re.sub(r"\bmore\b", "больше", ru, flags=re.I)
    return ru

def lua_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')

entries = []
for english in found:
    russian = translate(english)
    if not russian or russian == english:
        continue
    entries.append('\t["%s"] = "%s",' % (lua_escape(english), lua_escape(russian)))
    print(english, "=>", russian)

if not entries:
    print("Translator returned no new UI strings")
    raise SystemExit(0)

marker = "\n}\n\nlocal function T"
if marker not in text:
    raise SystemExit("Could not find the end of the exact table in ru.lua")
insert = "\n\t-- Auto-translated UI strings\n" + "\n".join(entries) + "\n"
text = text.replace(marker, insert + marker, 1)
ru_path.write_text(text, encoding="utf-8")
print("Added", len(entries), "UI strings")
'@

function Test-OllamaUp {
	try {
		Invoke-WebRequest -Uri "http://127.0.0.1:11434/api/tags" -UseBasicParsing -TimeoutSec 3 | Out-Null
		return $true
	}
	catch { return $false }
}

$startedOllama = $false
$ollamaProc = $null
try {
	if (-not (Test-OllamaUp)) {
		$ollama = Get-Command ollama -ErrorAction SilentlyContinue
		if (-not $ollama) { throw "ollama not found; needed to translate new UI strings" }
		$ollamaProc = Start-Process -FilePath $ollama.Source -ArgumentList "serve" -PassThru -WindowStyle Hidden
		$startedOllama = $true
		$until = (Get-Date).AddSeconds(30)
		while ((Get-Date) -lt $until -and -not (Test-OllamaUp)) {
			Start-Sleep -Milliseconds 500
		}
		if (-not (Test-OllamaUp)) { throw "Ollama did not start" }
	}
	$tmpPy = Join-Path $env:TEMP "pob_translate_ui.py"
	Set-Content -Path $tmpPy -Value $uiScript -Encoding UTF8
	& $python.Source $tmpPy
	if ($LASTEXITCODE -ne 0) { throw "UI translation failed" }
}
finally {
	if ($startedOllama) {
		$cfgCandidates = @(
			(Join-Path ([Environment]::GetFolderPath("MyDocuments")) "Path of Building (PoE2)\Guides\config.json"),
			(Join-Path $repoRoot "tools\guide_sync\config.json"),
			(Join-Path $repoRoot "tools\guide_sync\config.example.json")
		)
		$cfgFile = $cfgCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
		$cfg = Get-Content -Raw $cfgFile | ConvertFrom-Json
		$ollama = Get-Command ollama -ErrorAction SilentlyContinue
		if ($ollama -and $cfg.model) {
			& $ollama.Source stop $cfg.model | Out-Null
		}
		if ($ollamaProc -and -not $ollamaProc.HasExited) {
			Stop-Process -Id $ollamaProc.Id -Force -ErrorAction SilentlyContinue
		}
		Get-Process -Name "ollama" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
	}
}

Write-Host "Updating manifest.xml"
& $python.Source (Join-Path $repoRoot "update_manifest.py") --in-place
if ($LASTEXITCODE -ne 0) { throw "update_manifest.py failed" }

Write-Host "Diff:"
& git diff --stat
& git diff

$answer = Read-Host "Push to ru-mod? [Y/N]"
if ($answer -ne "Y") {
	Write-Host "Push cancelled"
	exit 0
}

Invoke-Git add -A
$status = & git status --porcelain
if ($status) {
	Invoke-Git commit -m "chore: merge upstream and refresh Russian fork data"
}
Invoke-Git push origin ru-mod
Write-Host "Pushed ru-mod"
