# Sets up pocket-gm: Python environment and Stockfish 19. Safe to run again.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$py = '.venv\Scripts\python.exe'
Remove-Item '.venv\ready' -ErrorAction SilentlyContinue
if (-not ((Test-Path $py) -and (Test-Path '.venv\Lib\site-packages\pip'))) {
    if (-not (Get-Command py -ErrorAction SilentlyContinue)) { throw 'Python 3.11 is needed: https://www.python.org/downloads/' }
    Write-Host 'Creating the Python environment...'
    py -3.11 -m venv --clear .venv
    if ($LASTEXITCODE) { throw 'Python 3.11 is needed: https://www.python.org/downloads/' }
}
& $py -m pip install --disable-pip-version-check -q -r requirements.txt
if ($LASTEXITCODE) { throw 'Installing the Python packages failed. Check your internet connection and try again.' }

if (-not ((Test-Path 'bin\stockfish.exe') -and (Test-Path 'bin\stockfish-license.txt'))) {
    Write-Host 'Downloading Stockfish 19 (81 MB)...'
    $url = 'https://github.com/official-stockfish/Stockfish/releases/download/sf_19/stockfish-windows-x86-64-universal.zip'
    $sha = '3c8bf1f9ea66a09350a40df4f632288285ac206d99f33ab5842c408fc30b48a7'
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid())
    New-Item -ItemType Directory $tmp | Out-Null
    try {
        $ProgressPreference = 'SilentlyContinue'
        Invoke-WebRequest $url -OutFile "$tmp\sf.zip" -UseBasicParsing
        if ((Get-FileHash "$tmp\sf.zip" -Algorithm SHA256).Hash -ne $sha) { throw 'The Stockfish download is damaged. Run setup again.' }
        Expand-Archive "$tmp\sf.zip" "$tmp\x"
        $exe = Get-ChildItem "$tmp\x" -Recurse -Filter '*.exe' | Select-Object -First 1
        New-Item -ItemType Directory -Force bin | Out-Null
        Copy-Item (Get-ChildItem "$tmp\x" -Recurse -Filter 'Copying.txt' | Select-Object -First 1).FullName 'bin\stockfish-license.txt'
        Copy-Item $exe.FullName 'bin\stockfish.exe'
    } finally { Remove-Item $tmp -Recurse -Force }
}

New-Item -ItemType File '.venv\ready' -Force | Out-Null      # run.bat starts only a finished setup
Write-Host 'Done. Start the app with run.bat.'
