param(
    [string]$BackendDir = '',
    [string]$ElectronMirror = '',
    [string]$ElectronCustomDir = ''
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$desktop = Join-Path $root 'desktop'
if (-not (Get-Command npm.cmd -ErrorAction SilentlyContinue)) { throw 'Node.js and npm are required for building.' }
if (Test-Path -LiteralPath (Join-Path $root 'outputs/XianYuMaterialDesktop_v65_installer')) { throw 'Installer output already exists.' }
if (-not $BackendDir) {
    & (Join-Path $root 'build_portable.ps1') -Name 'XianYuMaterialPipeline_v65_proxy_diagnostics_backend'
    if ($LASTEXITCODE -ne 0) { throw 'Backend build failed.' }
    $BackendDir = Join-Path $root 'outputs/XianYuMaterialPipeline_v65_proxy_diagnostics_backend'
}
$BackendDir = (Resolve-Path -LiteralPath $BackendDir).Path
$previousMirror = $env:ELECTRON_MIRROR
$previousCustomDir = $env:ELECTRON_CUSTOM_DIR
Push-Location $desktop
try {
    if ($ElectronMirror) {
        $mirrorUri = [Uri]$ElectronMirror
        if (-not $mirrorUri.IsAbsoluteUri -or $mirrorUri.Scheme -ne 'https') {
            throw 'ElectronMirror must be an absolute HTTPS URL.'
        }
        $env:ELECTRON_MIRROR = $ElectronMirror.TrimEnd('/') + '/'
        $env:ELECTRON_CUSTOM_DIR = if ($ElectronCustomDir) { $ElectronCustomDir } else { '{{ version }}' }
    } elseif ($ElectronCustomDir) {
        $env:ELECTRON_CUSTOM_DIR = $ElectronCustomDir
    }
    & npm.cmd ci --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw 'Desktop dependencies failed to install.' }
    # Ensure the fixed Electron runtime is present even when npm skips install scripts.
    & node node_modules/electron/install.js
    if ($LASTEXITCODE -ne 0) { throw 'Electron runtime download or checksum validation failed.' }
    & npm.cmd test
    if ($LASTEXITCODE -ne 0) { throw 'Desktop checks failed.' }
    & node build-installer.cjs $BackendDir
    if ($LASTEXITCODE -ne 0) { throw 'Desktop build or acceptance failed.' }
} finally {
    $env:ELECTRON_MIRROR = $previousMirror
    $env:ELECTRON_CUSTOM_DIR = $previousCustomDir
    Pop-Location
}
