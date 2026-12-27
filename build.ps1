# Builds dist\pocket-gm.zip, the version people download. Run setup.ps1 first.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$name = 'pocket-gm'
$py = '.venv\Scripts\python.exe'
& $py -m pip install --disable-pip-version-check -q pyinstaller==6.22.3
if ($LASTEXITCODE) { throw 'Installing PyInstaller failed.' }

# Files are listed one by one so that chess.com's piece images can never end up in the build.
$data = 'bot\assets\logo.png;bot\assets', 'bot\assets\check.png;bot\assets',
        'bot\assets\chevron_up.png;bot\assets', 'bot\assets\chevron_down.png;bot\assets',
        'bin\stockfish.exe;bin', 'bin\stockfish-license.txt;licenses', 'LICENSE;licenses',
        'THIRD-PARTY.md;licenses' | ForEach-Object { '--add-data'; $_ }
& $py -m PyInstaller --noconfirm --clean --windowed --name $name --icon bot\assets\logo.png @data app.py
if ($LASTEXITCODE) { throw 'The build failed.' }
if (Get-ChildItem "dist\$name" -Recurse -Directory -Filter pieces) { throw 'Piece images found in the build.' }

Remove-Item "dist\$name.zip" -ErrorAction SilentlyContinue
Compress-Archive "dist\$name" "dist\$name.zip"
Write-Host "Built dist\$name.zip"
