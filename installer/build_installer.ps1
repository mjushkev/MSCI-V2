param(
    [ValidatePattern('^\d+\.\d+\.\d+\.\d+$|^\d+\.\d+\.\d+$')]
    [string]$Version = "2.0.2",
    [string]$DatabasePath = ""
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$definitionPath = Join-Path $PSScriptRoot "MSCI_V2.iss"
if (-not $DatabasePath) {
    $DatabasePath = Join-Path $PSScriptRoot "assets\msci_index.db"
}
$DatabasePath = (Resolve-Path -LiteralPath $DatabasePath).Path
$requiredPaths = @(
    (Join-Path $projectRoot "run.py"),
    (Join-Path $projectRoot "app\resources\msci_icon.ico"),
    (Join-Path $projectRoot "vendor\python\pythonw.exe"),
    (Join-Path $projectRoot "vendor\PySide6"),
    (Join-Path $projectRoot "vendor\openpyxl")
)

foreach ($requiredPath in $requiredPaths) {
    if (-not (Test-Path -LiteralPath $requiredPath)) {
        throw "Required installer input is missing: $requiredPath"
    }
}

$assetDirectory = Join-Path $projectRoot "build\installer-assets"
New-Item -ItemType Directory -Path $assetDirectory -Force | Out-Null
$stagedDatabase = Join-Path $assetDirectory "msci_index.db"
& (Join-Path $projectRoot "vendor\python\python.exe") `
    (Join-Path $PSScriptRoot "validate_seed_database.py") $DatabasePath
if ($LASTEXITCODE -ne 0) {
    throw "The seed database failed validation."
}
Copy-Item -LiteralPath $DatabasePath -Destination $stagedDatabase -Force

$buildTools = Join-Path $projectRoot ".build-tools"
$python = Join-Path $projectRoot "vendor\python\python.exe"
$pyInstaller = Join-Path $buildTools "PyInstaller\__main__.py"
if (-not (Test-Path -LiteralPath $pyInstaller)) {
    & $python -m pip install --disable-pip-version-check --target $buildTools -r (Join-Path $projectRoot "requirements-build.txt")
    if ($LASTEXITCODE -ne 0) {
        throw "Unable to install the local installer build dependencies."
    }
}

$previousPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = "$buildTools;$($projectRoot)\vendor;$projectRoot"
try {
    & $python -m PyInstaller `
        --noconfirm `
        --clean `
        --windowed `
        --name MSCI_V2 `
        --icon (Join-Path $projectRoot "app\resources\msci_icon.ico") `
        --add-data "$($projectRoot)\app\resources;app\resources" `
        --paths (Join-Path $projectRoot "vendor") `
        --distpath (Join-Path $projectRoot "build\pyinstaller-dist") `
        --workpath (Join-Path $projectRoot "build\pyinstaller-work") `
        --specpath (Join-Path $projectRoot "build") `
        (Join-Path $projectRoot "run.py")
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller compilation failed with exit code $LASTEXITCODE."
    }
}
finally {
    $env:PYTHONPATH = $previousPythonPath
}

$compilerCandidates = @(
    (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe"
)
$compiler = $compilerCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $compiler) {
    throw "Inno Setup 6 was not found. Install JRSoftware.InnoSetup, then run this script again."
}

Push-Location $PSScriptRoot
try {
    & $compiler "/DMyAppVersion=$Version" $definitionPath
    if ($LASTEXITCODE -ne 0) {
        throw "Inno Setup compilation failed with exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}

$installerPath = Join-Path $projectRoot "dist\installer\MSCI_V2_Setup_$Version.exe"
if (-not (Test-Path -LiteralPath $installerPath)) {
    throw "Compilation completed but the installer was not found: $installerPath"
}

$installer = Get-Item -LiteralPath $installerPath
$hash = Get-FileHash -LiteralPath $installer.FullName -Algorithm SHA256
Write-Output "Installer: $($installer.FullName)"
Write-Output "Size: $($installer.Length) bytes"
Write-Output "SHA256: $($hash.Hash)"
