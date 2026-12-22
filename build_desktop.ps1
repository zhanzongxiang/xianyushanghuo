param(
    [string]$BackendDir = '',
    [string]$OutputRoot = '',
    [string]$ElectronMirror = '',
    [string]$ElectronCustomDir = ''
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$desktop = Join-Path $root 'desktop'
$python = Join-Path $root '.venv/Scripts/python.exe'
if (-not (Get-Command node -ErrorAction SilentlyContinue) -or
    -not (Get-Command npm.cmd -ErrorAction SilentlyContinue)) {
    throw 'Node.js 22.12+ and npm are required for building.'
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Missing .venv. Create it with Python 3.11+ and install requirements.txt first.'
}
$nodeVersion = & node -p 'process.versions.node'
if ($LASTEXITCODE -ne 0 -or [version]$nodeVersion -lt [version]'22.12.0') {
    throw 'Node.js 22.12+ is required for building.'
}
if ($ElectronMirror) {
    $mirrorUri = [Uri]$ElectronMirror
    if (-not $mirrorUri.IsAbsoluteUri -or $mirrorUri.Scheme -ne 'https') {
        throw 'ElectronMirror must be an absolute HTTPS URL.'
    }
}
if ($BackendDir) { $BackendDir = (Resolve-Path -LiteralPath $BackendDir).Path }
if (-not $OutputRoot) {
    $buildId = (Get-Date -Format 'yyyyMMdd-HHmmss-fff') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 6)
    $OutputRoot = Join-Path $root "outputs/desktop-build-$buildId"
} elseif (-not [IO.Path]::IsPathRooted($OutputRoot)) {
    $OutputRoot = Join-Path $root $OutputRoot
}
$OutputRoot = [IO.Path]::GetFullPath($OutputRoot)
if (Test-Path -LiteralPath $OutputRoot) {
    throw "Build directory already exists. Choose a new -OutputRoot: $OutputRoot"
}
$backendName = 'XianYuMaterialPipeline_v69_product_workflow_backend'
$desktopOutput = Join-Path $OutputRoot 'XianYuMaterialDesktop_v69_installer'
$version = (Get-Content -LiteralPath (Join-Path $desktop 'package.json') -Encoding UTF8 -Raw | ConvertFrom-Json).version
$installer = Join-Path $desktopOutput "XianYuMaterialDesktop-Setup-$version.exe"
if ($BackendDir -and -not (Test-Path -LiteralPath (Join-Path $BackendDir "$backendName.exe") -PathType Leaf)) {
    throw "Missing $backendName.exe in -BackendDir: $BackendDir"
}
$previousMirror = $env:ELECTRON_MIRROR
$previousCustomDir = $env:ELECTRON_CUSTOM_DIR
Push-Location $root
try {
    if ($ElectronMirror) {
        $env:ELECTRON_MIRROR = $ElectronMirror.TrimEnd('/') + '/'
        $env:ELECTRON_CUSTOM_DIR = if ($ElectronCustomDir) { $ElectronCustomDir } else { '{{ version }}' }
    } elseif ($ElectronCustomDir) {
        $env:ELECTRON_CUSTOM_DIR = $ElectronCustomDir
    }
    & $python -c "import sys; assert sys.version_info >= (3, 11), 'Python 3.11+ is required'; import PyInstaller, cryptg, tdjson, h2, hpack, hyperframe"
    if ($LASTEXITCODE -ne 0) { throw 'Build dependencies are missing. Install requirements.txt into .venv first.' }
    Write-Host "Build directory: $OutputRoot"
    Push-Location $desktop
    try {
        Write-Host '[1/4] Installing locked desktop dependencies...'
        & npm.cmd ci --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw 'Desktop dependencies failed to install.' }
        # npm may skip install scripts, so verify the pinned runtime explicitly.
        & node node_modules/electron/install.js
        if ($LASTEXITCODE -ne 0) { throw 'Electron runtime download or checksum validation failed.' }
        Write-Host '[2/4] Running desktop tests...'
        & npm.cmd test
        if ($LASTEXITCODE -ne 0) { throw 'Desktop checks failed.' }
    } finally { Pop-Location }
    New-Item -ItemType Directory -Path $OutputRoot -ErrorAction Stop | Out-Null
    if (-not $BackendDir) {
        Write-Host '[3/4] Building Python backend from the current source...'
        & (Join-Path $root 'build_portable.ps1') -Name $backendName -OutputRoot $OutputRoot
        if ($LASTEXITCODE -ne 0) { throw 'Backend build failed.' }
        $BackendDir = Join-Path $OutputRoot $backendName
    } else {
        Write-Host "[3/4] Using explicitly selected backend: $BackendDir"
    }
    Write-Host '[4/4] Building the installer and checking the desktop EXE...'
    & node (Join-Path $desktop 'build-installer.cjs') $BackendDir $desktopOutput
    if ($LASTEXITCODE -ne 0) { throw "Desktop build or acceptance failed. Files preserved at: $OutputRoot" }
    foreach ($file in @($installer, "$installer.blockmap", (Join-Path $desktopOutput 'latest.yml'))) {
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing installer artifact: $file" }
    }
    Write-Host "Desktop installer: $installer"
    Write-Host "Desktop executable: $(Join-Path $desktopOutput 'win-unpacked/XianYuMaterialDesktop.exe')"
} finally {
    $env:ELECTRON_MIRROR = $previousMirror
    $env:ELECTRON_CUSTOM_DIR = $previousCustomDir
    Pop-Location
}
