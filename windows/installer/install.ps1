# ClickK Voice installer (runs per-user, no admin needed)
# -Quiet is used by the app's "Check for updates": no prompts, no console, errors shown in a message box.
param([switch]$Quiet)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$AppName    = 'ClickK Voice'
$AppId      = 'ClickKVoice'
$Version    = '1.1.0'
$Here       = Split-Path -Parent $MyInvocation.MyCommand.Path
$SourceApp  = Join-Path (Split-Path -Parent $Here) 'app'
$InstallDir = Join-Path $env:LOCALAPPDATA $AppId
$AppDir     = Join-Path $InstallDir 'app'
$VenvDir    = Join-Path $InstallDir 'venv'
$Script     = Join-Path $AppDir 'clickk_voice.py'
$Icon       = Join-Path $AppDir 'icon.ico'
$PythonMark = Join-Path $InstallDir 'python-installed-by-clickk.txt'

if ($Quiet) {
    $LogDir = Join-Path $env:APPDATA $AppId
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    try { Start-Transcript -Path (Join-Path $LogDir 'update.log') -Force | Out-Null } catch {}
}

function Step($msg) { Write-Host ""; Write-Host "==> $msg" -ForegroundColor Cyan }
function Fail($msg) {
    Write-Host ""
    Write-Host "Install stopped: $msg" -ForegroundColor Red
    if ($Quiet) {
        try {
            Add-Type -AssemblyName System.Windows.Forms
            [System.Windows.Forms.MessageBox]::Show("The ClickK Voice update stopped: $msg", $AppName) | Out-Null
        } catch {}
        try { Stop-Transcript | Out-Null } catch {}
    }
    exit 1
}

function Test-Python($exe) {
    # Returns $true for Python 3.10+ that has tkinter and venv (skips the Microsoft Store stub).
    if (-not $exe -or -not (Test-Path $exe)) { return $false }
    if ($exe -like '*\WindowsApps\*') { return $false }
    try {
        & $exe -c "import sys, tkinter, venv; sys.exit(0 if sys.version_info >= (3, 10) else 1)" 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

function Find-Python {
    $candidates = New-Object System.Collections.Generic.List[string]
    if (Get-Command py.exe -ErrorAction SilentlyContinue) {
        try {
            $p = & py.exe -3 -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $p) { $candidates.Add(($p | Select-Object -First 1).Trim()) }
        } catch {}
    }
    foreach ($cmd in @(Get-Command python.exe -All -ErrorAction SilentlyContinue)) { $candidates.Add($cmd.Source) }
    $roots = @("$env:LOCALAPPDATA\Programs\Python", "$env:ProgramFiles", "${env:ProgramFiles(x86)}")
    foreach ($root in $roots) {
        if ($root -and (Test-Path $root)) {
            Get-ChildItem -Path $root -Directory -Filter 'Python3*' -ErrorAction SilentlyContinue |
                Sort-Object Name -Descending |
                ForEach-Object { $candidates.Add((Join-Path $_.FullName 'python.exe')) }
        }
    }
    foreach ($c in $candidates) { if (Test-Python $c) { return $c } }
    return $null
}

Write-Host ""
Write-Host "  ClickK Voice $Version - hold Ctrl+Win and talk" -ForegroundColor White
Write-Host "  ------------------------------------------------"

if (-not (Test-Path (Join-Path $SourceApp 'clickk_voice.py'))) {
    Fail "Can't find the app files. Unzip the whole folder first, then run Install.bat from inside it."
}

# 1. Python ---------------------------------------------------------------------
Step "Looking for Python 3.10 or newer"
$Python = Find-Python
if (-not $Python) {
    if (Get-Command winget.exe -ErrorAction SilentlyContinue) {
        Step "Installing Python 3.12 for your user account (one time, about a minute)"
        & winget.exe install --id Python.Python.3.12 -e --scope user --silent `
            --accept-package-agreements --accept-source-agreements
        $Python = Find-Python
        if ($Python) {
            # Remember that we installed it, so the uninstaller can offer to remove it again.
            New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
            Set-Content -Path $PythonMark -Value "Python.Python.3.12" -Encoding ASCII
        }
    }
    if (-not $Python) {
        Start-Process 'https://www.python.org/downloads/windows/'
        Fail ("Python couldn't be installed automatically. Install it from the page that just opened " +
              "(keep 'tcl/tk' ticked), then run Install.bat again.")
    }
}
Write-Host "    Using $Python"

# 2. Stop a running copy (for updates) -------------------------------------------
Step "Closing ClickK Voice if it's running"
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -like '*clickk_voice.py*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Milliseconds 500

# 3. Copy the app ----------------------------------------------------------------
Step "Copying files to $InstallDir"
New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
Copy-Item -Path (Join-Path $SourceApp '*') -Destination $AppDir -Recurse -Force
Copy-Item -Path (Join-Path $Here 'uninstall.ps1') -Destination $InstallDir -Force
Get-ChildItem -Path $InstallDir -Recurse -File | Unblock-File -ErrorAction SilentlyContinue

# 4. Private Python environment + packages --------------------------------------
Step "Setting up the app's own Python environment"
$VenvPython  = Join-Path $VenvDir 'Scripts\python.exe'
$VenvPythonw = Join-Path $VenvDir 'Scripts\pythonw.exe'
if ((Test-Path $VenvPython) -and -not (Test-Python $VenvPython)) {
    Remove-Item -Recurse -Force $VenvDir
}
if (-not (Test-Path $VenvPython)) {
    & $Python -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { Fail "Couldn't create the Python environment." }
}

Step "Installing packages (first time takes a minute or two)"
& $VenvPython -m pip install --upgrade pip --disable-pip-version-check -q
& $VenvPython -m pip install --disable-pip-version-check -q -r (Join-Path $AppDir 'requirements.txt')
if ($LASTEXITCODE -ne 0) { Fail "Package install failed. Check your internet connection and run Install.bat again." }
& $VenvPython -c "import numpy, sounddevice, pynput, pystray, PIL, requests, pyperclip"
if ($LASTEXITCODE -ne 0) { Fail "Packages installed but one of them won't load. See the error above." }

# 5. Shortcuts, startup, Apps & features entry ------------------------------------
Step "Adding Start menu and desktop shortcuts"
$Shell = New-Object -ComObject WScript.Shell
$Targets = @(
    (Join-Path ([Environment]::GetFolderPath('Programs')) "$AppName.lnk"),
    (Join-Path ([Environment]::GetFolderPath('Desktop')) "$AppName.lnk")
)
foreach ($lnkPath in $Targets) {
    $lnk = $Shell.CreateShortcut($lnkPath)
    $lnk.TargetPath       = $VenvPythonw
    $lnk.Arguments        = "`"$Script`""
    $lnk.WorkingDirectory = $AppDir
    $lnk.IconLocation     = "$Icon,0"
    $lnk.Description      = 'Hold Ctrl+Win and talk to type anywhere'
    $lnk.Save()
}

Step "Starting automatically when you sign in to Windows"
$RunKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
Set-ItemProperty -Path $RunKey -Name $AppName -Value "`"$VenvPythonw`" `"$Script`""

$UninstallKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$AppId"
New-Item -Path $UninstallKey -Force | Out-Null
$UninstallCmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$(Join-Path $InstallDir 'uninstall.ps1')`""
Set-ItemProperty -Path $UninstallKey -Name 'DisplayName'     -Value $AppName
Set-ItemProperty -Path $UninstallKey -Name 'DisplayVersion'  -Value $Version
Set-ItemProperty -Path $UninstallKey -Name 'Publisher'       -Value 'ClickK'
Set-ItemProperty -Path $UninstallKey -Name 'DisplayIcon'     -Value $Icon
Set-ItemProperty -Path $UninstallKey -Name 'InstallLocation' -Value $InstallDir
Set-ItemProperty -Path $UninstallKey -Name 'UninstallString' -Value $UninstallCmd
Set-ItemProperty -Path $UninstallKey -Name 'NoModify' -Value 1 -Type DWord
Set-ItemProperty -Path $UninstallKey -Name 'NoRepair' -Value 1 -Type DWord

# 6. Launch ---------------------------------------------------------------------------
Step "Launching ClickK Voice"
Start-Process -FilePath $VenvPythonw -ArgumentList "`"$Script`"" -WorkingDirectory $AppDir

if ($Quiet) {
    try { Stop-Transcript | Out-Null } catch {}
    exit 0
}

Write-Host ""
Write-Host "  Done!" -ForegroundColor Green
Write-Host "  - Paste your Groq API key in the window that pops up (first time only)."
Write-Host "  - Then hold Ctrl+Win anywhere, talk, and let go."
Write-Host "  - Settings live in the microphone icon in your system tray (near the clock)."
Write-Host ""
