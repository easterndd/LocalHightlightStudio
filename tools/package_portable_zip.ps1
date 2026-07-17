<#
.SYNOPSIS
Builds a verified LocalHighlightStudio portable ZIP.

.DESCRIPTION
The default channel is offline. The ZIP is written through a temporary file,
validated, atomically published, and added to dist/SHA256SUMS.txt.

.EXAMPLE
.\tools\package_portable_zip.ps1

.EXAMPLE
.\tools\package_portable_zip.ps1 -ReuseComponents
#>
[CmdletBinding()]
param(
    [ValidateSet("offline", "standard")]
    [string]$Channel = "offline",
    [switch]$ReuseComponents,
    [switch]$CleanBuild,
    [switch]$RefreshEnvironments,
    [string]$PythonExecutable = "python",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "package_common.ps1")

Invoke-LocalHighlightStudioPackage `
    -Mode portable `
    -Channel $Channel `
    -ReuseComponents:$ReuseComponents `
    -CleanBuild:$CleanBuild `
    -RefreshEnvironments:$RefreshEnvironments `
    -PythonExecutable $PythonExecutable `
    -DryRun:$DryRun
