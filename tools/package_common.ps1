Set-StrictMode -Version Latest

function Invoke-ReleaseCommand {
    param(
        [Parameter(Mandatory = $true)]
        [string]$PythonExecutable,

        [Parameter(Mandatory = $true)]
        [string[]]$Arguments,

        [switch]$DryRun
    )

    Write-Host "[package] $PythonExecutable $($Arguments -join ' ')"
    if ($DryRun) {
        return
    }

    & $PythonExecutable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Packaging command failed with exit code ${LASTEXITCODE}: $PythonExecutable $($Arguments -join ' ')"
    }
}

function Invoke-LocalHighlightStudioPackage {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [ValidateSet("directory", "portable", "installer")]
        [string]$Mode,

        [ValidateSet("offline", "standard")]
        [string]$Channel = "offline",

        [switch]$ReuseComponents,

        [switch]$CleanBuild,

        [switch]$RefreshEnvironments,

        [string]$PythonExecutable = "python",

        [switch]$DryRun
    )

    if ($ReuseComponents -and $CleanBuild) {
        throw "-ReuseComponents and -CleanBuild cannot be used together."
    }
    if ($ReuseComponents -and $RefreshEnvironments) {
        throw "-ReuseComponents and -RefreshEnvironments cannot be used together."
    }

    $projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
    $builder = Join-Path $projectRoot "tools\build_release.py"
    $metadataPath = Join-Path $projectRoot "packaging\release.json"
    if (-not (Test-Path -LiteralPath $builder -PathType Leaf)) {
        throw "Release builder not found: $builder"
    }
    if (-not (Test-Path -LiteralPath $metadataPath -PathType Leaf)) {
        throw "Release metadata not found: $metadataPath"
    }
    if (-not $DryRun) {
        $null = Get-Command $PythonExecutable -ErrorAction Stop
    }

    $metadata = Get-Content -LiteralPath $metadataPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $version = [string]$metadata.product_version
    if ([string]::IsNullOrWhiteSpace($version)) {
        throw "product_version is missing from $metadataPath"
    }

    $lockStream = $null
    $locationPushed = $false
    try {
        if (-not $DryRun) {
            $buildDirectory = Join-Path $projectRoot "build"
            $null = New-Item -ItemType Directory -Path $buildDirectory -Force
            $lockPath = Join-Path $buildDirectory "package.lock"
            try {
                $lockStream = [System.IO.File]::Open(
                    $lockPath,
                    [System.IO.FileMode]::OpenOrCreate,
                    [System.IO.FileAccess]::ReadWrite,
                    [System.IO.FileShare]::None
                )
                $lockStream.SetLength(0)
                $lockText = [System.Text.Encoding]::UTF8.GetBytes("PID=$PID`nStarted=$([DateTime]::UtcNow.ToString('O'))`n")
                $lockStream.Write($lockText, 0, $lockText.Length)
                $lockStream.Flush()
            }
            catch [System.IO.IOException] {
                throw "Another packaging process is using $lockPath. Wait for it to finish and retry."
            }
        }

        Push-Location $projectRoot
        $locationPushed = $true

        if (-not $ReuseComponents) {
            $components = @("desktop", "sidecar", "updater")
            if ($RefreshEnvironments) {
                Invoke-ReleaseCommand -PythonExecutable $PythonExecutable -Arguments @(
                    $builder, "prepare-envs", "--component", "all"
                ) -DryRun:$DryRun
            }
            else {
                foreach ($component in $components) {
                    $environmentPython = Join-Path $projectRoot ".build_envs\$component\Scripts\python.exe"
                    if (-not (Test-Path -LiteralPath $environmentPython -PathType Leaf)) {
                        Invoke-ReleaseCommand -PythonExecutable $PythonExecutable -Arguments @(
                            $builder, "prepare-envs", "--component", $component
                        ) -DryRun:$DryRun
                    }
                }
            }

            foreach ($component in $components) {
                $arguments = @($builder, "build-$component")
                if ($CleanBuild) {
                    $arguments += "--clean-build"
                }
                Invoke-ReleaseCommand -PythonExecutable $PythonExecutable -Arguments $arguments -DryRun:$DryRun
            }
        }
        else {
            Write-Host "[package] Reusing existing desktop, sidecar, and updater build outputs."
        }

        Invoke-ReleaseCommand -PythonExecutable $PythonExecutable -Arguments @(
            $builder, "assemble", "--channel", $Channel
        ) -DryRun:$DryRun

        switch ($Mode) {
            "directory" {
                Invoke-ReleaseCommand -PythonExecutable $PythonExecutable -Arguments @(
                    $builder, "publish", "--channel", $Channel
                ) -DryRun:$DryRun
                $outputName = if ($Channel -eq "offline") {
                    "LocalHighlightStudio"
                }
                else {
                    "LocalHighlightStudio-Standard"
                }
            }
            "portable" {
                Invoke-ReleaseCommand -PythonExecutable $PythonExecutable -Arguments @(
                    $builder, "archive", "--channel", $Channel
                ) -DryRun:$DryRun
                $outputName = "LocalHighlightStudio-$Channel-$version-windows-x64.zip"
            }
            "installer" {
                Invoke-ReleaseCommand -PythonExecutable $PythonExecutable -Arguments @(
                    $builder, "installer", "--channel", $Channel
                ) -DryRun:$DryRun
                $outputName = "LocalHighlightStudio-$Channel-Setup-$version-windows-x64.exe"
            }
        }

        $output = Join-Path (Join-Path $projectRoot "dist") $outputName
        if ($DryRun) {
            Write-Host "[package] Dry run complete. Expected output: $output"
            return
        }
        if (-not (Test-Path -LiteralPath $output)) {
            throw "Packaging finished without the expected output: $output"
        }

        Write-Host "[package] Complete: $output"
        Get-Item -LiteralPath $output
    }
    finally {
        if ($locationPushed) {
            Pop-Location
        }
        if ($null -ne $lockStream) {
            $lockPath = $lockStream.Name
            $lockStream.Dispose()
            Remove-Item -LiteralPath $lockPath -Force -ErrorAction SilentlyContinue
        }
    }
}
