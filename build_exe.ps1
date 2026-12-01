# 打包千机链控制台为单个 exe：dist\千机链控制台.exe
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
.venv\Scripts\python.exe tools\make_icon.py | Out-Null
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name '千机链控制台' `
    --icon console\icon.ico `
    --add-data 'console\icon.ico;console' `
    --exclude-module tkinter `
    --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets `
    --exclude-module PySide6.QtQml --exclude-module PySide6.QtQuick --exclude-module PySide6.Qt3DCore `
    --exclude-module PySide6.QtMultimedia --exclude-module PySide6.QtCharts --exclude-module PySide6.QtPdf `
    console_app.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Get-Item 'dist\千机链控制台.exe' | Select-Object FullName, @{n='MB';e={[math]::Round($_.Length/1MB,1)}}
