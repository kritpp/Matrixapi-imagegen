param(
    [switch]$NonInteractive,
    [string]$ArchivePath = ""
)
$ErrorActionPreference = "Stop"

# Always use the repaired updater from this newly extracted package.
$updater = Join-Path $PSScriptRoot "skills\Matrixapi-imagegen\scripts\update_skill.py"
$target = Join-Path $env:USERPROFILE ".codex\skills\Matrixapi-imagegen"
if (-not (Test-Path -LiteralPath $updater -PathType Leaf)) {
    throw "Extract the complete package before running update-windows.bat."
}
if (-not (Test-Path -LiteralPath $target -PathType Container)) {
    throw "No installed Skill was found. Use install-windows.bat for the first installation."
}
$pythonCommand = Get-Command python -ErrorAction SilentlyContinue
$pythonArgs = @()
if (-not $pythonCommand) {
    $pythonCommand = Get-Command py -ErrorAction SilentlyContinue
    $pythonArgs = @("-3")
}
if (-not $pythonCommand) {
    throw "Python 3 was not found. Install Python 3 and try again."
}
$updateArgs = @("-X", "utf8", $updater, "--target", $target)
if ($ArchivePath) {
    $resolvedArchive = (Resolve-Path -LiteralPath $ArchivePath).ProviderPath
    $updateArgs += @("--archive-url", ([Uri]$resolvedArchive).AbsoluteUri)
}
Push-Location -LiteralPath ([System.IO.Path]::GetTempPath())
try {
    & $pythonCommand.Source @pythonArgs @updateArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Update did not complete. Keep the existing files and any reported backup; close terminals using the Skill directory and try again."
    }
}
finally {
    Pop-Location
}
if (-not $NonInteractive) {
    Read-Host "Press Enter to close"
}
