<#
.SYNOPSIS
    One-step installer for the Inkscape Sticker Tools on Windows.

.DESCRIPTION
    Installs, into the current user's Inkscape profile (no administrator
    rights needed):

      * Inkscape Sticker Tools  - Trace Image, Equal Size, Sticker Sheet
        (copied to %APPDATA%\inkscape\extensions\sticker_tools)
      * SkyCut D24 [v5 FIXED] + Corner Markers - needed for cutting
        (copied to %APPDATA%\inkscape\extensions)
      * potrace 1.16 - required by Trace Image (installed to
        %LOCALAPPDATA%\Programs\potrace and added to the user PATH)

    Run it from the repository folder to install the files next to it, or
    from anywhere to download the latest main branch from GitHub.
    Inkscape's bundled Python already contains numpy and Pillow; scipy is
    optional (the tools fall back to a pure numpy implementation).

    Examples:
        .\install-windows.ps1
        .\install-windows.ps1 -Uninstall
        powershell -NoProfile -ExecutionPolicy Bypass -File .\install-windows.ps1

.PARAMETER Uninstall
    Remove the Sticker Tools, the SkyCut v5 FIXED files and potrace again.

.PARAMETER NoSkyCut
    Do not install the SkyCut D24 extension.

.PARAMETER NoPotrace
    Do not download/install potrace (install it yourself and put it on PATH).

.PARAMETER ExtensionsDir
    Inkscape's user extensions folder. Default: %APPDATA%\inkscape\extensions

.PARAMETER PotraceDir
    Where potrace.exe goes. Default: %LOCALAPPDATA%\Programs\potrace

.PARAMETER StickerSource
    Local folder holding the Sticker Tools *.py / *.inx files (instead of
    downloading).

.PARAMETER StickerZip
    Local zip (GitHub archive) with the Sticker Tools (instead of downloading).

.PARAMETER SkyCutSource
    Local folder holding skycut_v5_fixed.* and corner_markers.* (instead of
    downloading). May be the repository root or its extensions\ folder.

.PARAMETER SkyCutZip
    Local zip (GitHub archive) with SkyCut D24 (instead of downloading).

.PARAMETER PotraceZip
    Local potrace-1.16.win64.zip (instead of downloading).
#>

[CmdletBinding()]
param(
    [switch]$Uninstall,
    [switch]$NoSkyCut,
    [switch]$NoPotrace,
    [string]$ExtensionsDir,
    [string]$PotraceDir,
    [string]$StickerSource,
    [string]$StickerZip,
    [string]$SkyCutSource,
    [string]$SkyCutZip,
    [string]$PotraceZip
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }

$StickerZipUrl = 'https://github.com/trankata/inkscape-sticker-tools/archive/refs/heads/main.zip'
$SkyCutZipUrl  = 'https://github.com/trankata/inkscape-skycut-d24/archive/refs/heads/main.zip'
$PotraceZipUrl = 'https://potrace.sourceforge.net/download/1.16/potrace-1.16.win64.zip'

if (-not $ExtensionsDir) { $ExtensionsDir = Join-Path $env:APPDATA 'inkscape\extensions' }
if (-not $PotraceDir)    { $PotraceDir    = Join-Path $env:LOCALAPPDATA 'Programs\potrace' }

$script:WorkDir = $null

# ---------------------------------------------------------------- messages

function Write-Step([string]$Text) { Write-Host ''; Write-Host "== $Text" -ForegroundColor Cyan }
function Write-Ok([string]$Text)   { Write-Host "   OK: $Text" -ForegroundColor Green }
function Write-Note([string]$Text) { Write-Host "   $Text" }
function Write-WarnMsg([string]$Text) { Write-Host "   WARNING: $Text" -ForegroundColor Yellow }

# ---------------------------------------------------------------- helpers

function Get-WorkDir {
    if (-not $script:WorkDir) {
        $script:WorkDir = Join-Path ([IO.Path]::GetTempPath()) ('sticker-tools-install-' + [Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Force -Path $script:WorkDir | Out-Null
    }
    return $script:WorkDir
}

function Test-ZipFile([string]$Path) {
    if (-not (Test-Path -Path $Path)) { return $false }
    $stream = [IO.File]::OpenRead($Path)
    try {
        $bytes = New-Object byte[] 2
        [void]$stream.Read($bytes, 0, 2)
        return ($bytes[0] -eq 0x50 -and $bytes[1] -eq 0x4B)
    } finally {
        $stream.Close()
    }
}

function Get-RemoteFile([string]$Url, [string]$OutFile) {
    Write-Note "Downloading $Url"
    if (Test-Path -Path $OutFile) { Remove-Item -Force -Path $OutFile }
    $ok = $false
    try {
        Invoke-WebRequest -Uri $Url -OutFile $OutFile -UseBasicParsing -ErrorAction Stop
        $ok = Test-ZipFile $OutFile
        if (-not $ok) { Write-WarnMsg 'The download is not a zip file, trying curl.exe...' }
    } catch {
        Write-WarnMsg "Invoke-WebRequest failed: $($_.Exception.Message)"
    }
    if (-not $ok) {
        $curl = Get-Command curl.exe -ErrorAction SilentlyContinue
        if ($curl) {
            if (Test-Path -Path $OutFile) { Remove-Item -Force -Path $OutFile }
            & $curl.Source -fsSL --retry 3 -o $OutFile $Url
            $ok = ($LASTEXITCODE -eq 0) -and (Test-ZipFile $OutFile)
        }
    }
    if (-not $ok) {
        throw "Could not download a valid zip from $Url. Download it in a browser, then run this script with the matching -StickerZip / -SkyCutZip / -PotraceZip parameter."
    }
    Write-Ok "Downloaded $([IO.Path]::GetFileName($OutFile))"
}

function Expand-ZipFile([string]$ZipPath, [string]$Target) {
    if (-not (Test-ZipFile $ZipPath)) { throw "Not a zip file: $ZipPath" }
    New-Item -ItemType Directory -Force -Path $Target | Out-Null
    Expand-Archive -Path $ZipPath -DestinationPath $Target -Force
}

function Find-FileRecursive([string]$Dir, [string]$Name) {
    $file = Get-ChildItem -Path $Dir -Filter $Name -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($file) { return $file.FullName }
    return $null
}

function Resolve-StickerSource {
    if ($StickerSource) {
        if (-not (Test-Path -Path $StickerSource)) { throw "Sticker source folder not found: $StickerSource" }
        return (Resolve-Path -Path $StickerSource).Path
    }
    if ($StickerZip) {
        if (-not (Test-Path -Path $StickerZip)) { throw "Sticker zip not found: $StickerZip" }
        $target = Join-Path (Get-WorkDir) 'sticker-source'
        Expand-ZipFile $StickerZip $target
        $marker = Find-FileRecursive $target 'sticker_trace.inx'
        if (-not $marker) { throw "sticker_trace.inx not found inside $StickerZip" }
        return (Split-Path -Path $marker -Parent)
    }
    if ($PSScriptRoot) {
        $local = Join-Path $PSScriptRoot 'sticker_trace.inx'
        if (Test-Path -Path $local) { return $PSScriptRoot }
    }
    $zip = Join-Path (Get-WorkDir) 'sticker-tools.zip'
    Get-RemoteFile $StickerZipUrl $zip
    $target = Join-Path (Get-WorkDir) 'sticker-source'
    Expand-ZipFile $zip $target
    $marker = Find-FileRecursive $target 'sticker_trace.inx'
    if (-not $marker) { throw 'sticker_trace.inx not found in the downloaded archive' }
    return (Split-Path -Path $marker -Parent)
}

function Resolve-SkyCutSource {
    if ($SkyCutSource) {
        if (-not (Test-Path -Path $SkyCutSource)) { throw "SkyCut source folder not found: $SkyCutSource" }
        $root = (Resolve-Path -Path $SkyCutSource).Path
        if (Test-Path -Path (Join-Path $root 'extensions\skycut_v5_fixed.inx')) { return (Join-Path $root 'extensions') }
        return $root
    }
    if ($SkyCutZip) {
        if (-not (Test-Path -Path $SkyCutZip)) { throw "SkyCut zip not found: $SkyCutZip" }
        $target = Join-Path (Get-WorkDir) 'skycut-source'
        Expand-ZipFile $SkyCutZip $target
        $marker = Find-FileRecursive $target 'skycut_v5_fixed.inx'
        if (-not $marker) { throw "skycut_v5_fixed.inx not found inside $SkyCutZip" }
        return (Split-Path -Path $marker -Parent)
    }
    if ($PSScriptRoot) {
        $local = Join-Path $PSScriptRoot 'extensions\skycut_v5_fixed.inx'
        if (Test-Path -Path $local) { return (Join-Path $PSScriptRoot 'extensions') }
    }
    $zip = Join-Path (Get-WorkDir) 'skycut-d24.zip'
    Get-RemoteFile $SkyCutZipUrl $zip
    $target = Join-Path (Get-WorkDir) 'skycut-source'
    Expand-ZipFile $zip $target
    $marker = Find-FileRecursive $target 'skycut_v5_fixed.inx'
    if (-not $marker) { throw 'skycut_v5_fixed.inx not found in the downloaded archive' }
    return (Split-Path -Path $marker -Parent)
}

function Install-StickerFiles([string]$Src, [string]$ExtDir) {
    $dest = Join-Path $ExtDir 'sticker_tools'
    foreach ($name in 'sticker_trace.py', 'sticker_trace.inx', 'sticker_size.py', 'sticker_size.inx', 'sticker_sheet.py', 'sticker_sheet.inx') {
        if (-not (Test-Path -Path (Join-Path $Src $name))) { throw "Missing $name in $Src" }
    }
    if (Test-Path -Path $dest) { Remove-Item -Recurse -Force -Path $dest }
    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    Copy-Item -Path (Join-Path $Src '*.py')  -Destination $dest -Force
    Copy-Item -Path (Join-Path $Src '*.inx') -Destination $dest -Force
    return $dest
}

function Install-SkyCutFiles([string]$Src, [string]$ExtDir) {
    New-Item -ItemType Directory -Force -Path $ExtDir | Out-Null
    foreach ($name in 'skycut_v5_fixed.py', 'skycut_v5_fixed.inx', 'corner_markers.py', 'corner_markers.inx') {
        $file = Join-Path $Src $name
        if (-not (Test-Path -Path $file)) { throw "Missing $name in $Src" }
        Copy-Item -Path $file -Destination (Join-Path $ExtDir $name) -Force
    }
}

# ---------------------------------------------------------------- PATH

function Get-PathEntries {
    $entries = @()
    foreach ($value in @($env:Path,
                          [Environment]::GetEnvironmentVariable('Path', 'User'),
                          [Environment]::GetEnvironmentVariable('Path', 'Machine'))) {
        if ($value) { $entries += ($value -split ';') }
    }
    return $entries
}

function Test-PathContains([string]$Dir) {
    $want = $Dir.TrimEnd('\').ToLowerInvariant()
    foreach ($entry in (Get-PathEntries)) {
        if ($entry -and ($entry.TrimEnd('\').ToLowerInvariant() -eq $want)) { return $true }
    }
    return $false
}

function Add-UserPath([string]$Dir) {
    if (Test-PathContains $Dir) {
        Write-Note "Already on PATH: $Dir"
        return
    }
    $old = [Environment]::GetEnvironmentVariable('Path', 'User')
    if ($old) { $new = $old.TrimEnd(';') + ';' + $Dir } else { $new = $Dir }
    try {
        [Environment]::SetEnvironmentVariable('Path', $new, 'User')
        Write-Ok "Added to your user PATH: $Dir"
        Write-Note 'Open a new terminal (and restart Inkscape) so it is picked up.'
    } catch {
        Write-WarnMsg "Could not add to PATH automatically: $($_.Exception.Message)"
        Write-Note "Add this folder to your PATH manually (System Properties > Environment Variables): $Dir"
    }
}

function Remove-UserPath([string]$Dir) {
    $old = [Environment]::GetEnvironmentVariable('Path', 'User')
    if (-not $old) { return }
    $want = $Dir.TrimEnd('\').ToLowerInvariant()
    $found = $false
    $kept = @($old -split ';' | ForEach-Object {
        if ($_ -and ($_.TrimEnd('\').ToLowerInvariant() -eq $want)) { $found = $true }
        else { $_ }
    })
    if (-not $found) { return }
    try {
        [Environment]::SetEnvironmentVariable('Path', ($kept -join ';'), 'User')
        Write-Ok "Removed from your user PATH: $Dir"
    } catch {
        Write-WarnMsg "Could not remove from PATH automatically: $($_.Exception.Message)"
        Write-Note "Remove this folder from PATH manually: $Dir"
    }
}

# ---------------------------------------------------------------- potrace

function Install-Potrace {
    $exe = Join-Path $PotraceDir 'potrace.exe'
    $onPath = Get-Command potrace -ErrorAction SilentlyContinue
    if ($onPath) {
        Write-Ok "potrace found on PATH: $($onPath.Source)"
        return
    }
    if (Test-Path -Path $exe) {
        Write-Note "potrace already present: $exe"
    } else {
        if ($PotraceZip) {
            if (-not (Test-Path -Path $PotraceZip)) { throw "potrace zip not found: $PotraceZip" }
            $zip = (Resolve-Path -Path $PotraceZip).Path
        } else {
            $zip = Join-Path (Get-WorkDir) 'potrace.zip'
            Get-RemoteFile $PotraceZipUrl $zip
        }
        $target = Join-Path (Get-WorkDir) 'potrace'
        Expand-ZipFile $zip $target
        $found = Find-FileRecursive $target 'potrace.exe'
        if (-not $found) { throw 'potrace.exe not found in the potrace archive' }
        New-Item -ItemType Directory -Force -Path $PotraceDir | Out-Null
        Copy-Item -Path $found -Destination $exe -Force
        $mkbitmap = Find-FileRecursive $target 'mkbitmap.exe'
        if ($mkbitmap) { Copy-Item -Path $mkbitmap -Destination (Join-Path $PotraceDir 'mkbitmap.exe') -Force }
        Write-Ok "potrace installed into $PotraceDir"
    }
    Add-UserPath $PotraceDir
}

# ---------------------------------------------------------------- verification

function Find-InkscapeBin {
    $candidates = @()
    if ($env:ProgramFiles) { $candidates += (Join-Path $env:ProgramFiles 'Inkscape\bin') }
    if (${env:ProgramFiles(x86)}) { $candidates += (Join-Path ${env:ProgramFiles(x86)} 'Inkscape\bin') }
    if ($env:LOCALAPPDATA) { $candidates += (Join-Path $env:LOCALAPPDATA 'Programs\Inkscape\bin') }
    foreach ($dir in $candidates) {
        if ((Test-Path -Path (Join-Path $dir 'inkscape.exe')) -or (Test-Path -Path (Join-Path $dir 'python.exe'))) { return $dir }
    }
    foreach ($root in @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
                        'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
                        'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*')) {
        $items = @(Get-ItemProperty -Path $root -ErrorAction SilentlyContinue)
        foreach ($item in $items) {
            if ($item.DisplayName -like 'Inkscape*' -and $item.InstallLocation) {
                $dir = Join-Path $item.InstallLocation 'bin'
                if (Test-Path -Path (Join-Path $dir 'python.exe')) { return $dir }
            }
        }
    }
    $package = Get-AppxPackage -Name '*Inkscape*' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($package -and $package.InstallLocation) {
        foreach ($relative in 'VFS\ProgramFilesX64\Inkscape\bin', 'VFS\ProgramFilesX86\Inkscape\bin', 'VFS\ProgramFiles\Inkscape\bin', 'bin') {
            $dir = Join-Path $package.InstallLocation $relative
            if (Test-Path -Path (Join-Path $dir 'python.exe')) { return $dir }
        }
    }
    return $null
}

function Invoke-NativeCapture([string]$Exe, [string[]]$Arguments) {
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = & $Exe @Arguments 2>&1 | Out-String
        $code = $LASTEXITCODE
        if ($null -eq $code) { $code = 0 }
        return @{ Ok = ($code -eq 0); Output = ($output.Trim()) }
    } catch {
        return @{ Ok = $false; Output = $_.Exception.Message }
    } finally {
        $ErrorActionPreference = $previousPreference
    }
}

function Invoke-Verify([string]$ExtDir, [bool]$SkyCutInstalled) {
    Write-Step 'Verifying'
    $problems = 0

    foreach ($name in 'sticker_tools\sticker_trace.inx', 'sticker_tools\sticker_sheet.inx', 'sticker_tools\sticker_size.inx') {
        if (Test-Path -Path (Join-Path $ExtDir $name)) { Write-Ok $name }
        else { Write-WarnMsg "missing $name"; $problems++ }
    }
    if ($SkyCutInstalled) {
        foreach ($name in 'skycut_v5_fixed.inx', 'corner_markers.inx') {
            if (Test-Path -Path (Join-Path $ExtDir $name)) { Write-Ok $name }
            else { Write-WarnMsg "missing $name"; $problems++ }
        }
    }

    $potraceExe = Join-Path $PotraceDir 'potrace.exe'
    $potraceCmd = Get-Command potrace -ErrorAction SilentlyContinue
    if ($potraceCmd) { $potraceExe = $potraceCmd.Source }
    if (Test-Path -Path $potraceExe) {
        $result = Invoke-NativeCapture $potraceExe @('-v')
        if ($result.Ok) { Write-Ok "potrace: $(($result.Output -split "`r?`n")[0])" }
        else { Write-WarnMsg "potrace did not run: $($result.Output)"; $problems++ }
    } else {
        Write-WarnMsg 'potrace is missing - Trace Image needs it'
        $problems++
    }

    $bin = Find-InkscapeBin
    if (-not $bin) {
        Write-WarnMsg 'Inkscape not found - cannot test its Python. Start Inkscape and look for Extensions > Sticker Tools.'
        return $problems
    }
    $python = Join-Path $bin 'python.exe'
    if (-not (Test-Path -Path $python)) {
        Write-WarnMsg "Inkscape's python.exe not found in $bin"
        return $problems
    }

    $result = Invoke-NativeCapture $python @('-c', "import numpy, PIL; print('numpy', numpy.__version__, '| Pillow', PIL.__version__)")
    if ($result.Ok) { Write-Ok "Inkscape Python: $($result.Output)" }
    else { Write-WarnMsg "numpy/Pillow check failed: $($result.Output)"; $problems++ }

    $result = Invoke-NativeCapture $python @('-c', "import scipy; print(scipy.__version__)")
    if ($result.Ok) { Write-Ok "scipy $($result.Output)" }
    else { Write-Note 'scipy is not installed - fine: the tools fall back to their numpy implementation (slower on very large pictures).' }

    $inkscapeHome = Split-Path -Path $bin -Parent
    $inkexDir = Join-Path $inkscapeHome 'share\inkscape\extensions'
    $oldPythonPath = $env:PYTHONPATH
    $env:PYTHONPATH = (Join-Path $ExtDir 'sticker_tools') + ';' + $inkexDir
    try {
        $result = Invoke-NativeCapture $python @('-c', "import sticker_trace, sticker_sheet, sticker_size; print('import ok')")
        if ($result.Ok) { Write-Ok "Sticker Tools import correctly with Inkscape's Python" }
        else { Write-WarnMsg "Sticker Tools import test failed: $($result.Output)"; $problems++ }
    } finally {
        if ($null -eq $oldPythonPath) { Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue }
        else { $env:PYTHONPATH = $oldPythonPath }
    }
    return $problems
}

# ---------------------------------------------------------------- main

try {
    if ($Uninstall) {
        Write-Step 'Uninstalling'
        $dest = Join-Path $ExtensionsDir 'sticker_tools'
        if (Test-Path -Path $dest) { Remove-Item -Recurse -Force -Path $dest; Write-Ok "removed $dest" }
        else { Write-Note "not installed: $dest" }

        foreach ($name in 'skycut_v5_fixed.py', 'skycut_v5_fixed.inx', 'corner_markers.py', 'corner_markers.inx') {
            $file = Join-Path $ExtensionsDir $name
            if (Test-Path -Path $file) { Remove-Item -Force -Path $file; Write-Ok "removed $file" }
        }

        if (Test-Path -Path $PotraceDir) {
            Remove-UserPath $PotraceDir
            Remove-Item -Recurse -Force -Path $PotraceDir
            Write-Ok "removed $PotraceDir and its PATH entry"
        } else {
            Remove-UserPath $PotraceDir
        }

        Write-Host ''
        Write-Ok 'Restart Inkscape. Other SkyCut builds (skycut_v5_eng, skycut_v4, ...) were left alone.'
        exit 0
    }

    Write-Host ''
    Write-Host 'Installing Inkscape Sticker Tools for Windows' -ForegroundColor White

    Write-Step 'Inkscape Sticker Tools'
    $stickerSrc = Resolve-StickerSource
    $installedTo = Install-StickerFiles $stickerSrc $ExtensionsDir
    Write-Ok "installed into $installedTo"

    $skycutInstalled = $false
    if (-not $NoSkyCut) {
        Write-Step 'SkyCut D24 [v5 FIXED] + Corner Markers'
        $skycutSrc = Resolve-SkyCutSource
        Install-SkyCutFiles $skycutSrc $ExtensionsDir
        $skycutInstalled = $true
        Write-Ok "installed into $ExtensionsDir"
    }

    if (-not $NoPotrace) {
        Write-Step 'potrace'
        Install-Potrace
    }

    $problems = Invoke-Verify $ExtensionsDir $skycutInstalled

    Write-Host ''
    if ($problems -eq 0) {
        Write-Ok 'Done. Restart Inkscape completely (close it, open it again).'
        Write-Note 'Then use Extensions > Sticker Tools and Extensions > SkyCutD24 Tools.'
        exit 0
    } else {
        Write-WarnMsg "$problems check(s) reported a problem - see the output above."
        Write-Note 'The tools may still work; restart Inkscape and look for Extensions > Sticker Tools.'
        exit 1
    }
} catch {
    Write-Host ''
    Write-Host "INSTALL FAILED: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'Fix the problem above and run the script again - it is safe to repeat.'
    exit 1
} finally {
    if ($script:WorkDir) { Remove-Item -Recurse -Force -Path $script:WorkDir -ErrorAction SilentlyContinue }
}
