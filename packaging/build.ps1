<#
.SYNOPSIS
  Build the Windows installer: packaging\output\Folio-Setup-<version>.exe

.DESCRIPTION
  1. make_assets.py  - icon, version resource, installer images, bundled OCR models (eng + ell)
  2. PyInstaller     - one folder with Folio.exe (app) and folio-cli.exe (command line)
  3. Inno Setup 6    - the setup program (install with: winget install JRSoftware.InnoSetup)

.EXAMPLE
  .\packaging\build.ps1 -Python .\venv\Scripts\python.exe
  .\packaging\build.ps1 -Python .\venv\Scripts\python.exe -WorkDir C:\fb   # short build path
#>
param(
    [string]$Python = "python",
    [string]$WorkDir = "",          # PyInstaller work/dist folder (keep it short: Windows MAX_PATH)
    [switch]$SkipInstaller
)
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$root = Split-Path $here
if (-not $WorkDir) { $WorkDir = Join-Path $here "build\pyi" }
$dist = Join-Path $WorkDir "dist"
$work = Join-Path $WorkDir "work"

$version = & $Python -c "import sys; sys.path.insert(0, r'$root'); import folio; print(folio.__version__)"
if ($LASTEXITCODE -ne 0) { throw "Python environment not usable: $Python" }
Write-Host "Folio $version"

& $Python "$here\make_assets.py"
if ($LASTEXITCODE -ne 0) { throw "make_assets.py failed" }

# A clean PATH, so PyInstaller cannot pick up DLLs of unrelated programs (Anaconda, Git, ...).
$savedPath = $env:PATH
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot;$env:SystemRoot\System32\Wbem"
try {
    & $Python -m PyInstaller --noconfirm --clean --log-level WARN --distpath $dist --workpath $work "$here\folio.spec"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
} finally {
    $env:PATH = $savedPath
}
$app = Join-Path $dist "Folio"
Write-Host "App folder: $app"

if ($SkipInstaller) { return }
$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
          "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 not found - install it with: winget install JRSoftware.InnoSetup" }
& $iscc /Q "/DAppVersion=$version" "/DSourceDir=$app" "/O$here\output" "$here\folio.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
Get-Item "$here\output\Folio-Setup-$version.exe" | Select-Object FullName, @{n = "MB"; e = { [math]::Round($_.Length / 1MB, 1) } }
