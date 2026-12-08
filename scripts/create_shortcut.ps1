# Creates (or updates) the desktop shortcut that starts the app without a console window.
# Prerequisite: `uv sync --extra native` (creates .venv).
# Usage: powershell -ExecutionPolicy Bypass -File scripts\create_shortcut.ps1

$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pythonw)) {
    Write-Error "Not found: $pythonw. Run 'uv sync --extra native' first."
    exit 1
}
# App icon; redraw it with: .venv\Scripts\python.exe scripts\make_icon.py
$icon = Join-Path $root "src\newsagg\ui\assets\newsagg.ico"

$desktop = [Environment]::GetFolderPath("Desktop")
$path = Join-Path $desktop "News Aggregator.lnk"
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($path)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = "-m newsagg"
$shortcut.WorkingDirectory = $root
$shortcut.Description = "News Aggregator: Telegram feed processed by a local LLM"
if (Test-Path $icon) {
    $shortcut.IconLocation = "$icon,0"
} else {
    $shortcut.IconLocation = "$env:SystemRoot\System32\shell32.dll,13"
}
$shortcut.Save()
Write-Output "Shortcut saved: $path"
