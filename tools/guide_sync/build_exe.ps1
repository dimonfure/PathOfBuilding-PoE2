# Build a single guide_sync.exe for fork releases that do not ship Python.

$ErrorActionPreference = "Stop"
$scriptDir = $PSScriptRoot
$main = Join-Path $scriptDir "__main__.py"
$extension = Join-Path $scriptDir "extension"
if (-not (Test-Path (Join-Path $extension "manifest.json"))) { throw "Browser extension template not found: $extension" }
$dist = $scriptDir
$work = Join-Path $env:TEMP "guide_sync_pyinstaller"
$spec = Join-Path $work "spec"

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) { $python = Get-Command py -ErrorAction SilentlyContinue }
if (-not $python) { throw "Python not found" }

& $python.Source -m pip install --upgrade pyinstaller
if ($LASTEXITCODE -ne 0) { throw "pip install pyinstaller failed" }

New-Item -ItemType Directory -Force -Path $work | Out-Null
Push-Location $scriptDir
try {
	# The live-guide overlay template is unpacked to sys._MEIPASS\extension at run time.
	& $python.Source -m PyInstaller --noconfirm --clean --onefile --name guide_sync --distpath $dist --workpath $work --specpath $spec --paths $scriptDir --add-data "$extension;extension" $main
	if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
}
finally {
	Pop-Location
}

$exe = Join-Path $dist "guide_sync.exe"
if (-not (Test-Path $exe)) { throw "guide_sync.exe was not created" }
Write-Host "Built $exe"
