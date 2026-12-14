# Makes Seakuda start by itself (minimized, no browser window) every time you sign in to Windows.
# Run:    powershell -ExecutionPolicy Bypass -File install-autostart.ps1
# Undo:   powershell -ExecutionPolicy Bypass -File install-autostart.ps1 -Remove
param([switch]$Remove)

$startup = [Environment]::GetFolderPath('Startup')
$link = Join-Path $startup 'Seakuda Production.lnk'

if ($Remove) {
    if (Test-Path $link) { Remove-Item $link; 'Auto-start removed.' } else { 'Auto-start was not set up.' }
    return
}

$bat = Join-Path $PSScriptRoot 'Start Seakuda.bat'
$sh = New-Object -ComObject WScript.Shell
$s = $sh.CreateShortcut($link)
$s.TargetPath = $env:ComSpec
$s.Arguments = '/c ""' + $bat + '" --no-window"'
$s.WorkingDirectory = $PSScriptRoot
$s.WindowStyle = 7   # minimized
$s.Description = 'Start Seakuda Production'
$s.Save()
"Auto-start set up: $link"
