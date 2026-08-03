<#
.SYNOPSIS
Builds all LocalHighlightStudio offline delivery formats in one pass.

.DESCRIPTION
Builds Desktop, Sidecar, and Updater once, then publishes the verified release
directory, portable ZIP, and Inno Setup installer while reusing those component
outputs for the second and third formats.

.EXAMPLE
.\tools\package_all_formats.ps1 -CleanBuild -RefreshEnvironments
#>
[CmdletBinding()]
param(
    [switch]$CleanBuild,
    [switch]$RefreshEnvironments,
    [string]$PythonExecutable = "python",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "package_common.ps1")

Write-Host "[package-all] Building components and publishing the offline directory."
Invoke-LocalHighlightStudioPackage `
    -Mode directory `
    -Channel offline `
    -CleanBuild:$CleanBuild `
    -RefreshEnvironments:$RefreshEnvironments `
    -PythonExecutable $PythonExecutable `
    -DryRun:$DryRun

Write-Host "[package-all] Reusing components for the portable ZIP."
Invoke-LocalHighlightStudioPackage `
    -Mode portable `
    -Channel offline `
    -ReuseComponents `
    -PythonExecutable $PythonExecutable `
    -DryRun:$DryRun

Write-Host "[package-all] Reusing components for the offline installer."
Invoke-LocalHighlightStudioPackage `
    -Mode installer `
    -Channel offline `
    -ReuseComponents `
    -PythonExecutable $PythonExecutable `
    -DryRun:$DryRun

Write-Host "[package-all] Complete. See the dist directory for all delivery formats."
