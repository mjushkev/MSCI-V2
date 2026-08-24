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
    $InstallerPath = Join-Path $projectRoot "dist\installer\MSCI_V2_Setup_2.0.2.exe"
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

function Stop-SmokeApplication {
    param([string]$ExecutablePath)

    for ($attempt = 0; $attempt -lt 20; $attempt++) {
        $processes = Get-CimInstance Win32_Process | Where-Object {
            $_.ExecutablePath -and
            $_.ExecutablePath.Equals($ExecutablePath, [System.StringComparison]::OrdinalIgnoreCase)
        }
        if (-not $processes) {
            return
        }
        foreach ($process in $processes) {
            Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
        }
        Start-Sleep -Milliseconds 250
    }

    throw "The smoke-test application did not stop cleanly."
}

function Get-StableFileHash {
    param([string]$Path)

    for ($attempt = 0; $attempt -lt 20; $attempt++) {
        try {
            return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
        }
        catch [System.IO.IOException] {
            Start-Sleep -Milliseconds 250
        }
    }

    throw "The file remained unavailable after the application stopped: $Path"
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

    $configPath = Join-Path $installDir "config.json"
    $databasePath = Join-Path $installDir "data\msci_index.db"
    $stagedDatabase = Join-Path $projectRoot "build\installer-assets\msci_index.db"
    if ((Get-FileHash -LiteralPath $databasePath -Algorithm SHA256).Hash -ne
        (Get-FileHash -LiteralPath $stagedDatabase -Algorithm SHA256).Hash) {
        throw "The fresh installation does not contain the validated seed database."
    }

    $installedConfig = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
    if ($installedConfig.scan_paths.Count -ne 2 -or
        $installedConfig.scan_paths[0] -ne
        "M:/02. Business Development & Engineering/02. 3. Engineering/Public/Current Release Math and GD&T/OEM" -or
        $installedConfig.scan_paths[1] -ne
        "M:/02. Business Development & Engineering/02. 3. Engineering/Public/Current Release Math and GD&T/TIER 2" -or
        $installedConfig.packaging_instructions_path -ne
        "M:/LeanMfg/ME Packaging/Packaging Instructions" -or
        $installedConfig.ipn_setup_folder_roots[0] -ne
        "M:/02. Business Development & Engineering/02. 3. Engineering/Public/Eng Common/Maple IPN Setup Sheets" -or
        $installedConfig.workbook_path -ne
        "M:/02. Business Development & Engineering/02. 3. Engineering/Public/Manufacturing Process Audit IATF fixes/Maple/WIP (Master Workbooks)") {
        throw "The fresh installation does not contain the approved preconfigured paths."
    }

    $previousQtPlatform = $env:QT_QPA_PLATFORM
    $env:QT_QPA_PLATFORM = "offscreen"
    try {
        $application = Start-Process -FilePath $executable -WorkingDirectory $installDir -PassThru
        Start-Sleep -Seconds 3
        if ($application.HasExited) {
            throw "The installed application exited during startup with code $($application.ExitCode)."
        }
        Stop-SmokeApplication -ExecutablePath $executable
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

    $configHashBefore = Get-StableFileHash -Path $configPath
    $databaseHashBefore = Get-StableFileHash -Path $databasePath
    $upgrade = Start-Process -FilePath $InstallerPath -ArgumentList $installArguments -Wait -PassThru
    if ($upgrade.ExitCode -ne 0) {
        throw "Silent upgrade failed with exit code $($upgrade.ExitCode)."
    }
    $configHashAfter = Get-StableFileHash -Path $configPath
    $databaseHashAfter = Get-StableFileHash -Path $databasePath
    if ($configHashBefore -ne $configHashAfter) {
        throw "The upgrade changed the existing config.json file."
    }
    if ($databaseHashBefore -ne $databaseHashAfter) {
        throw "The upgrade changed the existing database file."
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
    foreach ($relativePath in $runtimeFiles) {
        if (-not (Test-Path -LiteralPath (Join-Path $installDir $relativePath))) {
            throw "Uninstall unexpectedly removed preserved data: $relativePath"
        }
    }

    Write-Output "Installer smoke test passed."
    Write-Output "Install and upgrade exit code: 0"
    Write-Output "Installed executable launched successfully."
    Write-Output "Preconfigured paths and seed database verified."
    Write-Output "Config, database, and log creation verified."
    Write-Output "Existing configuration and database survived an upgrade."
    Write-Output "Config, database, and logs survived uninstall."
    Write-Output "Uninstall exit code: 0"
}
finally {
    $installedExecutable = Join-Path $installDir "MSCI_V2.exe"
    Stop-SmokeApplication -ExecutablePath $installedExecutable
    Remove-VerifiedSmokeDirectory
}
