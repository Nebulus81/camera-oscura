# Costruisce i file di rilascio di Camera Oscura. Dalla radice del progetto:
#   powershell -ExecutionPolicy Bypass -File packaging\build.ps1
# Risultato in release\:
#   CameraOscura-<versione>-Setup.exe     programma di installazione (serve Inno Setup 6)
#   CameraOscura-<versione>-Portable.zip  versione portatile
#   SHA256SUMS.txt                        impronte SHA256 dei due file
# La firma minisign si fa dopo, a mano, con la chiave segreta dell'autore.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$python = Join-Path $root ".venv\Scripts\python.exe"
$version = & $python -c "from importlib.metadata import version; print(version('camera-oscura'))"
if (-not $version) { throw "Versione non trovata: il pacchetto è installato nel .venv?" }
$release = Join-Path $root "release"
$app = Join-Path $root "dist\Camera Oscura"

Write-Host "Camera Oscura $version"
Remove-Item -Recurse -Force (Join-Path $root "build"), (Join-Path $root "dist"), $release -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $release | Out-Null

# 1. Cartella dell'app (PyInstaller)
& $python -m PyInstaller packaging\camera_oscura.spec --noconfirm --distpath dist --workpath build
if ($LASTEXITCODE -ne 0) { throw "PyInstaller non è riuscito" }

# 2. Zip portatile: dentro, una cartella "Camera Oscura"
$zip = Join-Path $release "CameraOscura-$version-Portable.zip"
Compress-Archive -Path $app -DestinationPath $zip -CompressionLevel Optimal

# 3. Programma di installazione (Inno Setup 6)
$iscc = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($iscc) {
    & $iscc "/DAppVersion=$version" "/DSourceDir=$app" "/DOutputDir=$release" packaging\installer.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup non è riuscito" }
} else {
    Write-Warning "Inno Setup 6 non trovato: niente programma di installazione (solo lo zip)."
}

# 4. Impronte SHA256 (formato di sha256sum: "<impronta>  <file>")
$sums = Get-ChildItem $release -File | Where-Object { $_.Extension -in ".exe", ".zip" } | Sort-Object Name | ForEach-Object {
    "{0}  {1}" -f (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower(), $_.Name
}
# righe LF e niente BOM: così lo controlla anche `sha256sum -c` su Linux e macOS
[IO.File]::WriteAllText((Join-Path $release "SHA256SUMS.txt"), (($sums -join "`n") + "`n"))
Get-Content (Join-Path $release "SHA256SUMS.txt")
Write-Host "Fatto: $release"
