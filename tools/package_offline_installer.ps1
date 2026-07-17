<#
.SYNOPSIS
Builds the complete offline LocalHighlightStudio Setup EXE.

.DESCRIPTION
The installer always uses the offline channel and includes all local models.
The result is verified and added to dist/SHA256SUMS.txt.

.EXAMPLE
.\tools\package_offline_installer.ps1

.EXAMPLE
.\tools\package_offline_installer.ps1 -ReuseComponents
#>
[CmdletBinding()]
param(
    [switch]$ReuseComponents,
    [switch]$CleanBuild,
    [switch]$RefreshEnvironments,
    [string]$PythonExecutable = "python",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "package_common.ps1")

Invoke-LocalHighlightStudioPackage `
    -Mode installer `
    -Channel offline `
    -ReuseComponents:$ReuseComponents `
    -CleanBuild:$CleanBuild `
    -RefreshEnvironments:$RefreshEnvironments `
    -PythonExecutable $PythonExecutable `
    -DryRun:$DryRun
