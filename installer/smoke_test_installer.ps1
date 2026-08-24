param(
    [string]$InstallerPath = ""
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$buildRoot = Join-Path $projectRoot "build"
$smokeRoot = Join-Path $buildRoot "installer-smoke"
$installDir = Join-Path $smokeRoot "MSCI V2"
$logPath = Join-Path $smokeRoot "install.log"

if (-not $InstallerPath) {
    $InstallerPath = Join-Path $projectRoot "dist\installer\MSCI_V2_Setup_2.0.0.exe"
}
$InstallerPath = (Resolve-Path -LiteralPath $InstallerPath).Path

function Remove-VerifiedSmokeDirectory {
    if (-not (Test-Path -LiteralPath $smokeRoot)) {
        return
    }

    $resolvedBuild = (Resolve-Path -LiteralPath $buildRoot).Path
    $resolvedSmoke = (Resolve-Path -LiteralPath $smokeRoot).Path
    $requiredPrefix = $resolvedBuild.TrimEnd("\") + "\installer-smoke"
    if (-not $resolvedSmoke.Equals($requiredPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to remove unexpected smoke-test path: $resolvedSmoke"
    }
    Remove-Item -LiteralPath $resolvedSmoke -Recurse -Force
}

Remove-VerifiedSmokeDirectory
New-Item -ItemType Directory -Path $smokeRoot | Out-Null

$installArguments = @(
    "/VERYSILENT",
    "/SUPPRESSMSGBOXES",
    "/NORESTART",
    "/SP-",
    "/NOICONS",
    "/DIR=`"$installDir`"",
    "/LOG=`"$logPath`""
)

try {
    $install = Start-Process -FilePath $InstallerPath -ArgumentList $installArguments -Wait -PassThru
    if ($install.ExitCode -ne 0) {
        throw "Silent installation failed with exit code $($install.ExitCode)."
    }

    $executable = Join-Path $installDir "MSCI_V2.exe"
    if (-not (Test-Path -LiteralPath $executable)) {
        throw "The installed application executable is missing."
    }

    $previousQtPlatform = $env:QT_QPA_PLATFORM
    $env:QT_QPA_PLATFORM = "offscreen"
    try {
        $application = Start-Process -FilePath $executable -WorkingDirectory $installDir -PassThru
        Start-Sleep -Seconds 3
        if ($application.HasExited) {
            throw "The installed application exited during startup with code $($application.ExitCode)."
        }
        Stop-Process -Id $application.Id -Force
    }
    finally {
        $env:QT_QPA_PLATFORM = $previousQtPlatform
    }

    $runtimeFiles = @(
        "config.json",
        "data\msci_index.db",
        "logs\msci_cad_index.log"
    )
    foreach ($relativePath in $runtimeFiles) {
        $runtimePath = Join-Path $installDir $relativePath
        if (-not (Test-Path -LiteralPath $runtimePath)) {
            throw "First launch did not create $relativePath."
        }
    }

    $configPath = Join-Path $installDir "config.json"
    $configHashBefore = (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash
    $upgrade = Start-Process -FilePath $InstallerPath -ArgumentList $installArguments -Wait -PassThru
    if ($upgrade.ExitCode -ne 0) {
        throw "Silent upgrade failed with exit code $($upgrade.ExitCode)."
    }
    $configHashAfter = (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash
    if ($configHashBefore -ne $configHashAfter) {
        throw "The upgrade changed the existing config.json file."
    }

    $uninstaller = Join-Path $installDir "unins000.exe"
    $uninstall = Start-Process -FilePath $uninstaller -ArgumentList @(
        "/VERYSILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART"
    ) -Wait -PassThru
    if ($uninstall.ExitCode -ne 0) {
        throw "Silent uninstall failed with exit code $($uninstall.ExitCode)."
    }

    Write-Output "Installer smoke test passed."
    Write-Output "Install and upgrade exit code: 0"
    Write-Output "Installed executable launched successfully."
    Write-Output "Config, database, and log creation verified."
    Write-Output "Existing configuration survived an upgrade."
    Write-Output "Uninstall exit code: 0"
}
finally {
    Remove-VerifiedSmokeDirectory
}
