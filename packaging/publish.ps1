<#
.SYNOPSIS
  Publish to GitHub: create the repository if needed, push main and every version tag, and attach
  packaging\output\Folio-Setup-<version>.exe to the GitHub Release of the current version.
.EXAMPLE
  .\packaging\publish.ps1                 # private repository "folio-pdf"
  .\packaging\publish.ps1 -Public
#>
param(
    [string]$Repo = "folio-pdf",
    [switch]$Public
)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot
$gh = (Get-Command gh -ErrorAction SilentlyContinue).Source
if (-not $gh) { $gh = "$env:LOCALAPPDATA\Microsoft\WinGet\Links\gh.exe" }
& $gh auth status *> $null
if ($LASTEXITCODE -ne 0) { throw "Sign in to GitHub first: gh auth login" }

$version = (Select-String -Path "$root\folio\__init__.py" -Pattern '__version__ = "(.+)"').Matches[0].Groups[1].Value
$tag = "v$version"
$setup = Join-Path $PSScriptRoot "output\Folio-Setup-$version.exe"
if (-not (Test-Path $setup)) { throw "Build the installer first: packaging\build.ps1 (missing $setup)" }
git -C $root rev-parse -q --verify "refs/tags/$tag" *> $null
if ($LASTEXITCODE -ne 0) { throw "Tag $tag does not exist - commit and tag the release first" }

git -C $root remote get-url origin *> $null
if ($LASTEXITCODE -ne 0) {
    $vis = if ($Public) { "--public" } else { "--private" }
    & $gh repo create $Repo $vis --source $root --remote origin --description "Folio - fast PDF reader & editor for Windows (OCR, merge/split, convert, edit, protect)"
    if ($LASTEXITCODE -ne 0) { throw "Could not create the repository" }
}
git -C $root push -u origin main
if ($LASTEXITCODE -ne 0) { throw "git push failed" }
git -C $root push origin --tags
if ($LASTEXITCODE -ne 0) { throw "git push --tags failed" }

$notes = Join-Path $env:TEMP "folio-release-notes.md"
(Get-Content "$PSScriptRoot\release-notes.md" -Raw).Replace("{version}", $version) | Set-Content $notes -Encoding utf8
& $gh release view $tag *> $null
if ($LASTEXITCODE -eq 0) {
    & $gh release upload $tag $setup --clobber
} else {
    & $gh release create $tag $setup --title "Folio $version" --notes-file $notes --latest
}
if ($LASTEXITCODE -ne 0) { throw "Creating the GitHub release failed" }
& $gh release view $tag --json url --jq .url
