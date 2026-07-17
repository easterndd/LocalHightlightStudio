<#
.SYNOPSIS
Builds and publishes a complete LocalHighlightStudio release directory.

.DESCRIPTION
The default channel is offline, so models, FFmpeg, the sidecar, updater, and
the manifest-managed .env file are included. Existing PyInstaller outputs can
be reused with -ReuseComponents.

.EXAMPLE
.\tools\package_release_directory.ps1

.EXAMPLE
.\tools\package_release_directory.ps1 -ReuseComponents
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
    -Mode directory `
    -Channel $Channel `
    -ReuseComponents:$ReuseComponents `
    -CleanBuild:$CleanBuild `
    -RefreshEnvironments:$RefreshEnvironments `
    -PythonExecutable $PythonExecutable `
    -DryRun:$DryRun
