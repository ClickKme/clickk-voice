# ClickK Voice uninstaller: removes the app, and (if you say Yes) every bit of your data too.
$ErrorActionPreference = 'SilentlyContinue'
$AppName    = 'ClickK Voice'
$AppId      = 'ClickKVoice'
$InstallDir = Join-Path $env:LOCALAPPDATA $AppId
$DataDir    = Join-Path $env:APPDATA $AppId
$PythonMark = Join-Path $InstallDir 'python-installed-by-clickk.txt'

Add-Type -AssemblyName System.Windows.Forms
$Owner = New-Object System.Windows.Forms.Form
$Owner.TopMost = $true

function Ask($text) {
    $r = [System.Windows.Forms.MessageBox]::Show($Owner, $text, "Uninstall $AppName",
        [System.Windows.Forms.MessageBoxButtons]::YesNo, [System.Windows.Forms.MessageBoxIcon]::Question,
        [System.Windows.Forms.MessageBoxDefaultButton]::Button1)
    return ($r -eq [System.Windows.Forms.DialogResult]::Yes)
}

function Tell($text) {
    [System.Windows.Forms.MessageBox]::Show($Owner, $text, "Uninstall $AppName",
        [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Information) | Out-Null
}

if (-not (Ask "Remove $AppName from this computer?")) { exit 0 }

$DeleteData = Ask ("Also delete ALL your $AppName data on this computer?`n`n" +
    "- Your Groq API key (encrypted)`n- Settings`n- Dictionary and shortcuts`n- Dictation history`n- Logs`n`n" +
    "Yes = remove everything (recommended if you're done with it).`n" +
    "No = keep it, so a reinstall picks up where you left off.")

$PythonInstalledByUs = Test-Path $PythonMark
$RemovePython = $false
if ($PythonInstalledByUs) {
    $RemovePython = Ask ("$AppName installed Python 3.12 for you when it was set up.`n`n" +
        "Remove Python too? Choose No if you use Python for anything else.")
}

Write-Host ""
Write-Host "  Removing $AppName..." -ForegroundColor White

# 1. Stop the app
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
    Where-Object { $_.CommandLine -and $_.CommandLine -like '*clickk_voice.py*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep -Milliseconds 700

# 2. Startup entry, Apps & features entry, shortcuts
Remove-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name $AppName
Remove-Item -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$AppId" -Recurse -Force
Remove-Item -Path (Join-Path ([Environment]::GetFolderPath('Programs')) "$AppName.lnk") -Force
Remove-Item -Path (Join-Path ([Environment]::GetFolderPath('Desktop')) "$AppName.lnk") -Force

# 3. Program files (app + its private Python environment)
Remove-Item -Path $InstallDir -Recurse -Force

# 4. Leftover update downloads
Get-ChildItem -Path $env:TEMP -Directory -Filter 'ClickKVoice-update-*' |
    ForEach-Object { Remove-Item -Path $_.FullName -Recurse -Force }

# 5. Your data
if ($DeleteData) {
    Remove-Item -Path $DataDir -Recurse -Force
}

# 6. Python, only if ClickK Voice installed it
$PythonNote = ''
if ($RemovePython) {
    Write-Host "  Removing Python 3.12 (this can take a minute)..."
    if (Get-Command winget.exe -ErrorAction SilentlyContinue) {
        & winget.exe uninstall --id Python.Python.3.12 -e --silent --accept-source-agreements | Out-Null
        Remove-Item -Path (Join-Path $env:LOCALAPPDATA 'pip\cache') -Recurse -Force
    } else {
        $PythonNote = "`n`nPython couldn't be removed automatically. You can remove 'Python 3.12' in Settings > Apps."
    }
}

$Summary = "$AppName has been removed."
if ($DeleteData) {
    $Summary += "`n`nAll your data was deleted too. To fully retire the Groq key, you can also delete it at console.groq.com/keys."
} elseif (Test-Path $DataDir) {
    $Summary += "`n`nYour settings were kept in $DataDir."
}
Tell ($Summary + $PythonNote)
