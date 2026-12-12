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
# I pacchetti firmati non si cancellano mai (le firme minisign non si rifanno senza la chiave): con
# anche un solo .minisig in release\, dist\ o build\ la build si ferma PRIMA di toccare qualunque file
$signed = @("release", "dist", "build") | ForEach-Object { Join-Path $root $_ } | Where-Object { Test-Path $_ } |
    ForEach-Object { Get-ChildItem $_ -Recurse -File -Filter *.minisig }
if ($signed) {
    $signed | ForEach-Object { Write-Host "  firmato: $($_.FullName)" }
    throw "Ci sono pacchetti firmati in release\: spostali fuori dal progetto prima di ricostruire"
}
$python = Join-Path $root ".venv\Scripts\python.exe"
# Versione da pyproject.toml tramite version.py: mostrata (nomi dei file, installer) e dei file
# Windows. Una versione scritta male ferma la build qui, con il messaggio di version.py.
$version = & $python -m camera_oscura.version display
if ($LASTEXITCODE -ne 0) { throw "Versione non valida: correggi pyproject.toml e reinstalla (pip install -e .)" }
$fileVersion = & $python -m camera_oscura.version file
if ($LASTEXITCODE -ne 0) { throw "Versione non valida: correggi pyproject.toml e reinstalla (pip install -e .)" }
$release = Join-Path $root "release"
$app = Join-Path $root "dist\Camera Oscura"

Write-Host "Camera Oscura $version (file $fileVersion)"
Remove-Item -Recurse -Force (Join-Path $root "build"), (Join-Path $root "dist"), $release -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $release | Out-Null

# 0. Motore in Rust (rust/): compilato e installato nel .venv; se manca Rust o la compilazione
#    non riesce la build si ferma (un pacchetto senza il motore Rust non deve uscire per sbaglio)
& $python scripts\build_rust.py
if ($LASTEXITCODE -ne 0) { throw "Motore Rust non compilato: vedi il messaggio di build_rust.py" }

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
    & $iscc "/DAppVersion=$version" "/DFileVersion=$fileVersion" "/DSourceDir=$app" "/DOutputDir=$release" packaging\installer.iss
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
