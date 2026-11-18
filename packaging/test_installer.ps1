<#
.SYNOPSIS
  Silent install -> checks (files, Start menu, registry, PATH) -> frozen smoke test -> silent
  uninstall -> checks that everything is gone and the user's PATH is exactly as before.
.EXAMPLE
  .\packaging\test_installer.ps1 -Setup .\packaging\output\Folio-Setup-1.0.0.exe -Python .\venv\Scripts\python.exe
#>
param(
    [Parameter(Mandatory)] [string]$Setup,
    [string]$Python = "python",
    [string]$InstallDir = (Join-Path $env:TEMP "FolioInstallTest\Folio")
)
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$fails = 0
function Check($name, [bool]$ok, $info = "") {
    if ($ok) { Write-Host "PASS $name $info" } else { Write-Host "FAIL $name $info"; $script:fails++ }
}
function Get-UserPath { [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey("Environment").GetValue("Path", "", "DoNotExpandEnvironmentNames") }
$appId = "{6C2D3F1E-8B7A-4C59-9E21-5F0A7B3C1D42}_is1"
$pathBefore = Get-UserPath
$log = Join-Path (Split-Path $InstallDir) "install.log"
New-Item -ItemType Directory -Force (Split-Path $InstallDir) | Out-Null

try {
    $t0 = Get-Date
    $p = Start-Process $Setup -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER",
        "/DIR=`"$InstallDir`"", "/TASKS=`"pdfassoc,addtopath`"", "/LOG=`"$log`"" -Wait -PassThru
    Check "silent install" ($p.ExitCode -eq 0) ("exit $($p.ExitCode), {0:N0} s" -f ((Get-Date) - $t0).TotalSeconds)
    Check "Folio.exe and folio-cli.exe installed" ((Test-Path "$InstallDir\Folio.exe") -and (Test-Path "$InstallDir\folio-cli.exe"))
    $lnk = Join-Path ([Environment]::GetFolderPath("Programs")) "Folio PDF.lnk"
    Check "Start menu shortcut" (Test-Path $lnk)
    $cmd = (Get-ItemProperty "HKCU:\Software\Classes\Folio.PDF\shell\open\command" -ErrorAction SilentlyContinue).'(default)'
    Check "PDF open command" ($cmd -like "*Folio.exe*%1*") $cmd
    $owp = Get-ItemProperty "HKCU:\Software\Classes\.pdf\OpenWithProgids" -ErrorAction SilentlyContinue
    Check "listed in Open with" ($null -ne $owp -and $owp.PSObject.Properties.Name -contains "Folio.PDF")
    $reg = (Get-ItemProperty "HKCU:\Software\RegisteredApplications" -ErrorAction SilentlyContinue).'Folio PDF'
    Check "registered for Default apps" ($reg -eq "Software\Folio\Capabilities")
    Check "uninstall entry" (Test-Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$appId")
    Check "folio-cli on user PATH" ((Get-UserPath) -like "*$InstallDir*")
    & $Python "$here\test_frozen.py" $InstallDir
    Check "installed app smoke test" ($LASTEXITCODE -eq 0)
} finally {
    $unins = Join-Path $InstallDir "unins000.exe"
    if (Test-Path $unins) {
        $p = Start-Process $unins -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait -PassThru
        # the uninstaller re-launches itself from %TEMP%: wait until the folder is gone
        for ($i = 0; $i -lt 60 -and (Test-Path "$InstallDir\Folio.exe"); $i++) { Start-Sleep -Milliseconds 500 }
        Check "silent uninstall" (-not (Test-Path "$InstallDir\Folio.exe"))
    }
    $owpAfter = Get-ItemProperty "HKCU:\Software\Classes\.pdf\OpenWithProgids" -ErrorAction SilentlyContinue
    $regAfter = (Get-ItemProperty "HKCU:\Software\RegisteredApplications" -ErrorAction SilentlyContinue).'Folio PDF'
    Check "registry cleaned" (-not (Test-Path "HKCU:\Software\Classes\Folio.PDF") -and
        -not (Test-Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$appId") -and
        -not (Test-Path "HKCU:\Software\Folio") -and
        -not (Test-Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\App Paths\Folio.exe") -and
        -not ($owpAfter -and $owpAfter.PSObject.Properties.Name -contains "Folio.PDF") -and -not $regAfter)
    Check "Start menu shortcut removed" (-not (Test-Path (Join-Path ([Environment]::GetFolderPath("Programs")) "Folio PDF.lnk")))
    $pathAfter = Get-UserPath
    $same = $pathAfter -eq $pathBefore
    Check "user PATH restored exactly" $same
    if (-not $same) {
        [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey("Environment", $true).SetValue("Path", $pathBefore, "ExpandString")
        Write-Host "  (PATH put back to its previous value)"
    }
}
Write-Host ""
if ($fails) { Write-Host "$fails check(s) failed"; exit 1 } else { Write-Host "all installer checks passed" }
