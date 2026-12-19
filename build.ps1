# Builds the Windows app into dist\Jiraiya\:
#   Jiraiya.exe          the Tauri window (React interface)
#   jiraiya-backend.exe  the Python story backend, started and stopped by the window
# Requirements: Python 3.10+ with PyInstaller, Node.js (npm), Rust (cargo).
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root

Write-Host "1/3 Backend (PyInstaller)"
python -m PyInstaller --noconfirm --clean --onefile --console --name jiraiya-backend `
    --paths backend --distpath build\backend --workpath build\pyinstaller --specpath build `
    --add-data "$root\backend\jiraiya_backend\schema.sql;." --add-data "$root\backend\jiraiya_backend\sample.json;." `
    --exclude-module tkinter --exclude-module unittest --exclude-module pydoc --exclude-module doctest `
    --exclude-module lib2to3 --exclude-module xmlrpc --exclude-module pdb `
    backend\jiraiya-backend.py
if ($LASTEXITCODE -ne 0) { throw "Backend build failed" }

Write-Host "2/3 Window (Vite + Tauri)"
Push-Location frontend
if (-not (Test-Path node_modules)) { npm.cmd install --no-audit --no-fund; if ($LASTEXITCODE -ne 0) { throw "npm install failed" } }
npm.cmd run tauri -- build --no-bundle
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "Tauri build failed" }
Pop-Location

Write-Host "3/3 Assemble dist\Jiraiya"
$out = Join-Path $root "dist\Jiraiya"
New-Item -ItemType Directory -Force $out | Out-Null
Copy-Item frontend\src-tauri\target\release\jiraiya.exe (Join-Path $out "Jiraiya.exe") -Force
Copy-Item build\backend\jiraiya-backend.exe (Join-Path $out "jiraiya-backend.exe") -Force
Write-Host "Built $out\Jiraiya.exe"
