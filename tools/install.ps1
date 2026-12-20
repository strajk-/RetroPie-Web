<#
.SYNOPSIS
  Installs or updates the arcade web panel on a RetroPie or Batocera (44 or later) arcade, from Windows.
  Started by install.cmd.

.DESCRIPTION
  Asks which system the arcade runs (1 RetroPie, 2 Batocera), finds the arcade in your network (retropie.local
  or batocera.local, or asks for its address), asks for its password once, sends the panel there over SSH and
  installs it.
  RetroPie: the password is raspberry unless it was changed, and SSH must be on in the arcade, once: RetroPie
  menu > RASPI-CONFIG > Interface Options > SSH.
  Batocera: it signs in as root, whose password is linux unless Batocera's security is on; SSH is on unless it
  was turned off in Batocera's settings. batocera/install.sh does the work there.
  Needs nothing but what Windows 10 and 11 include: ssh.exe (OpenSSH Client) and tar.exe.

  Or without SSH: put the arcade's SD card (Batocera: its boot drive, an SD card or USB stick) in this PC first.
  It offers to put the panel on the card, and the arcade installs it by itself when it next starts (it needs the
  internet then). See tools\sd-card.sh and batocera\bin\sd-card.sh. Say no, and it asks which system the arcade
  runs and goes on over the network.

  -RetroPie or -Batocera gives the system instead of the question. -Yes without either: RetroPie.
#>
param(
    [string] $Arcade = '',          # address of the arcade; default retropie.local (Batocera: batocera.local)
    [string] $User = 'pi',          # user on the arcade (Batocera: root)
    [int]    $Port = 22,
    [string] $Key = '',             # SSH key instead of the password
    [string] $SdCard = '',          # the SD card's drive (for example E:\); found by itself otherwise (Batocera: its BATOCERA drive)
    [switch] $WithSound,            # add PulseAudio for sound in the stream (asked otherwise)
    [switch] $NoMenu,               # do not add "Web Panel" to the RetroPie menu
    [switch] $Yes,                  # take the default answer to every question (and RetroPie, without -Batocera)
    [switch] $NoBrowser,            # do not open the panel at the end
    [switch] $RetroPie,             # the arcade runs RetroPie (instead of the question)
    [switch] $Batocera              # the arcade runs Batocera (instead of the question)
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
# added to the SD card's cmdline.txt: runs arcade-panel/sd-card.sh once at the next start. The same as in install.sh.
$CardTrigger = "systemd.run=`"/bin/sh -c 'cd /boot/firmware/arcade-panel 2>/dev/null||cd /boot/arcade-panel&&exec /bin/bash sd-card.sh boot;sed -i s/.systemd.run=.*// /boot/firmware/cmdline.txt /boot/cmdline.txt;true'`" systemd.run_success_action=reboot systemd.unit=kernel-command-line.target"
# Batocera's boot drive: postshare.sh on it, which Batocera runs at every start once /userdata is mounted, runs
# retropie-web/batocera/bin/sd-card.sh (which then takes it out again). The same as in install.sh.
$BatoceraHook = @(
    '#!/bin/bash',
    '# RetroPie-Web: installs the web panel that a PC put on this drive (retropie-web/), then takes itself out again.',
    '[ "$1" = start ] && [ -f /boot/retropie-web/batocera/bin/sd-card.sh ] && bash /boot/retropie-web/batocera/bin/sd-card.sh boot',
    '[ -f /boot/retropie-web/postshare.sh.before ] && bash /boot/retropie-web/postshare.sh.before "$@"',
    'true') -join "`n"

function Say([string] $t)  { Write-Host ''; Write-Host "==> $t" -ForegroundColor Cyan }
function Note([string] $t) { Write-Host "    $t" }
function Fail([string] $t) { Write-Host ''; Write-Host "xx  $t" -ForegroundColor Red; exit 1 }
function Ask([string] $q, [string] $def) {
    $hint = if ($def -eq 'y') { '[Y/n]' } else { '[y/N]' }
    if ($Yes) { Note "$q $hint $def (default)"; return ($def -eq 'y') }
    $a = Read-Host "    $q $hint"
    if (-not $a) { $a = $def }
    return ($a -match '^[Yy]')
}
function Test-Arcade([string] $h, [int] $p) {
    try {
        $c = New-Object Net.Sockets.TcpClient
        $wait = $c.BeginConnect($h, $p, $null, $null)
        $ok = $wait.AsyncWaitHandle.WaitOne(5000) -and $c.Connected
        $c.Close()
        return $ok
    } catch { return $false }
}
# one command-line argument, quoted the way Windows programs (ssh.exe, tar.exe) read them
function Quote-Arg([string] $a) {
    if ($a -and $a -notmatch '[\s"]') { return $a }
    $out = '"'; $bs = 0
    foreach ($ch in $a.ToCharArray()) {
        if ($ch -eq '\') { $bs++; continue }
        if ($ch -eq '"') { $out += ('\' * (2 * $bs + 1)) + '"' } else { $out += ('\' * $bs) + $ch }
        $bs = 0
    }
    return $out + ('\' * (2 * $bs)) + '"'
}

# the options for install.sh on the arcade, after asking about sound
function Get-InstallFlags {
    $sound = [bool] $WithSound
    if (-not $sound) {
        Note 'Sound in the stream needs a sound server on the arcade. RetroPie leaves one out on purpose, as it'
        Note 'costs some performance; without it the stream shows the picture only.'
        $sound = Ask 'Add one (PulseAudio) if the arcade has none?' 'n'
    }
    $f = if ($sound) { '--with-sound' } else { '--no-sound' }
    if ($NoMenu) { $f += ' --no-menu' }
    return $f
}

# a Raspberry Pi SD card's boot partition among this PC's drives
function Find-Card {
    foreach ($d in [IO.DriveInfo]::GetDrives()) {
        if ($d.DriveType -eq 'Network' -or -not $d.IsReady) { continue }
        $r = $d.RootDirectory.FullName
        if (Test-Path -LiteralPath (Join-Path $r 'batocera-boot.conf')) { continue }   # Batocera: over the network
        if ((Test-Path -LiteralPath (Join-Path $r 'cmdline.txt')) -and (Test-Path -LiteralPath (Join-Path $r 'config.txt')) -and
            (Get-ChildItem -LiteralPath $r -Filter '*.dtb' -ErrorAction SilentlyContinue | Select-Object -First 1)) {
            return $r
        }
    }
    return $null
}

# Batocera's boot drive (its partition BATOCERA: an SD card, a USB stick) among this PC's drives
function Find-BatoceraCard {
    foreach ($d in [IO.DriveInfo]::GetDrives()) {
        if ($d.DriveType -eq 'Network' -or -not $d.IsReady) { continue }
        $r = $d.RootDirectory.FullName
        if ((Test-Path -LiteralPath (Join-Path $r 'batocera-boot.conf')) -and (Test-Path -LiteralPath (Join-Path $r 'boot'))) {
            return $r
        }
    }
    return $null
}

# put the panel on Batocera's boot drive; the arcade installs it at its next start (batocera\bin\sd-card.sh)
function Write-BatoceraCard([string] $card) {
    if (-not (Test-Path -LiteralPath (Join-Path $card 'batocera-boot.conf'))) {
        Fail "$card is not Batocera's boot drive (it has no batocera-boot.conf)."
    }
    if (-not (Test-Path -LiteralPath (Join-Path $Root 'batocera\bin\sd-card.sh'))) { Fail 'The batocera folder is missing next to install.cmd.' }
    Note "The arcade's boot drive (Batocera): $card"
    Say 'Putting the web panel on the drive'
    $dst = Join-Path $card 'retropie-web'
    $hook = Join-Path $card 'postshare.sh'
    $lf = New-Object Text.UTF8Encoding $false
    # a postshare.sh of the user's own, kept by an earlier run, stays kept
    $kept = $null
    $before = Join-Path $dst 'postshare.sh.before'
    if (Test-Path -LiteralPath $before) { $kept = [IO.File]::ReadAllBytes($before) }
    elseif ((Test-Path -LiteralPath $hook) -and -not ([IO.File]::ReadAllText($hook)).Contains('# RetroPie-Web: installs the web panel')) {
        $kept = [IO.File]::ReadAllBytes($hook)
    }
    try {
        if (Test-Path -LiteralPath $dst) { Remove-Item -LiteralPath $dst -Recurse -Force }
        New-Item -ItemType Directory -Path $dst | Out-Null
    } catch {
        Fail "Cannot write to the drive at $card (if its side has a lock switch, slide it up, away from LOCK)."
    }
    try {
        Copy-Item -LiteralPath (Join-Path $Root 'pi') -Destination (Join-Path $dst 'pi') -Recurse
        Copy-Item -LiteralPath (Join-Path $Root 'batocera') -Destination (Join-Path $dst 'batocera') -Recurse
        $tools = Join-Path $dst 'batocera\tools'                  # (test tools; not in a release)
        if (Test-Path -LiteralPath $tools) { Remove-Item -LiteralPath $tools -Recurse -Force }
        # what runs straight from the drive, with Unix line endings whatever unpacked them (the arcade fixes the rest)
        foreach ($f in 'install.sh', 'batocera\bin\sd-card.sh') {
            $text = [IO.File]::ReadAllText((Join-Path $Root $f)) -replace "`r`n", "`n"
            [IO.File]::WriteAllText((Join-Path $dst $f), $text, $lf)
        }
        Get-ChildItem -LiteralPath $dst -Recurse -Force |
            Where-Object { $_.Name -eq '__pycache__' -or $_.Extension -eq '.pyc' } |
            Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
        if ($NoMenu) { [IO.File]::WriteAllText((Join-Path $dst 'options'), "--no-menu`n", $lf) }
        if ($null -ne $kept) { [IO.File]::WriteAllBytes($before, $kept) }
        [IO.File]::WriteAllText($hook, "$BatoceraHook`n", $lf)
        $log = Join-Path $card 'retropie-web-install.log'
        if (Test-Path -LiteralPath $log) { Remove-Item -LiteralPath $log -Force }
    } catch {
        Fail "Copying to the drive failed (is it full?): $($_.Exception.Message)"
    }
    Note 'copied the panel to retropie-web\ and added postshare.sh, which Batocera runs at its next start'
    if ($null -ne $kept) { Note "(the drive's own postshare.sh is kept as retropie-web\postshare.sh.before and still runs)" }

    # eject the drive (a removable drive's root only), so it can be taken out safely
    $drive = Split-Path -Qualifier $card -ErrorAction SilentlyContinue
    $isRoot = $drive -and ((Join-Path $card '.') -eq (Join-Path "$drive\" '.'))
    $ejected = $false
    if ($isRoot -and ([IO.DriveInfo] $drive).DriveType -eq 'Removable') {
        try { (New-Object -ComObject Shell.Application).Namespace(17).ParseName("$drive\").InvokeVerb('Eject') } catch { }
        Start-Sleep -Seconds 2
        $ejected = -not (Test-Path -LiteralPath $hook)
    }
    Write-Host ''
    Write-Host 'The web panel is on the drive. Now:' -ForegroundColor Green
    if ($ejected) { Note '1. Take the drive out (Windows has ejected it) and put it back in the arcade.' }
    elseif ($isRoot) { Note "1. Eject the drive (Explorer: right-click $drive > Eject) and put it back in the arcade." }
    else { Note '1. Eject the drive and put it back in the arcade.' }
    Note '2. Switch the arcade on. It must be connected to the internet (a network cable, or Wi-Fi set up in'
    Note "   EmulationStation's Network Settings)."
    Note '3. Once it has started, it installs the panel by itself in a few minutes, with its progress on the screen,'
    Note '   then shows the panel''s address (a number like http://192.168.1.23/) with a QR code. Open that in a'
    Note '   browser and sign in as admin with the password admin; you then choose your own. (Ports > Web Panel'
    Note '   shows the address again.)'
    exit 0
}

# put the panel on the SD card; the arcade installs it at its next start (tools\sd-card.sh)
function Write-Card([string] $card) {
    if (Test-Path -LiteralPath (Join-Path $card 'batocera-boot.conf')) { Write-BatoceraCard $card }
    if (-not (Test-Path -LiteralPath (Join-Path $card 'cmdline.txt'))) {
        Fail "$card is not a Raspberry Pi SD card (it has no cmdline.txt)."
    }
    Note "The arcade's SD card: $card"
    $cardFlags = Get-InstallFlags
    Say 'Putting the web panel on the SD card'
    $dst = Join-Path $card 'arcade-panel'
    try {
        if (Test-Path -LiteralPath $dst) { Remove-Item -LiteralPath $dst -Recurse -Force }
        New-Item -ItemType Directory -Path $dst | Out-Null
    } catch {
        Fail "Cannot write to the card at $card (if its side has a lock switch, slide it up, away from LOCK)."
    }
    $lf = New-Object Text.UTF8Encoding $false
    try {
        foreach ($f in 'install.sh', 'tools\sd-card.sh') {      # with Unix line endings, whatever unpacked them
            $text = [IO.File]::ReadAllText((Join-Path $Root $f)) -replace "`r`n", "`n"
            [IO.File]::WriteAllText((Join-Path $dst (Split-Path -Leaf $f)), $text, $lf)
        }
        Copy-Item -LiteralPath (Join-Path $Root 'pi') -Destination (Join-Path $dst 'pi') -Recurse
        Get-ChildItem -LiteralPath $dst -Recurse -Force |
            Where-Object { $_.Name -eq '__pycache__' -or $_.Extension -eq '.pyc' } |
            Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
        [IO.File]::WriteAllText((Join-Path $dst 'options'), "$cardFlags`n", $lf)
        [IO.File]::WriteAllText((Join-Path $dst 'trigger'), "$CardTrigger`n", $lf)
    } catch {
        Fail "Copying to the card failed (is it full?): $($_.Exception.Message)"
    }
    # cmdline.txt is one line: the start command is added at its end (and was perhaps from an earlier run)
    $cmdline = Join-Path $card 'cmdline.txt'
    $line = ([IO.File]::ReadAllText($cmdline) -split "`r?`n")[0].TrimEnd().Replace(" $CardTrigger", '')
    [IO.File]::WriteAllText((Join-Path $dst 'cmdline.txt.before'), "$line`n", $lf)
    try { [IO.File]::WriteAllText($cmdline, "$line $CardTrigger`n", $lf) } catch { Fail 'Could not change cmdline.txt on the card.' }
    Note 'copied the panel to arcade-panel\ and added a one-time start command to cmdline.txt'
    Note '(the old one is kept as arcade-panel\cmdline.txt.before; the arcade undoes both when it starts)'

    # eject the card (a removable drive's root only), so it can be taken out safely
    $drive = Split-Path -Qualifier $card
    $isRoot = (Join-Path $card '.') -eq (Join-Path "$drive\" '.')
    $ejected = $false
    if ($isRoot -and ([IO.DriveInfo] $drive).DriveType -eq 'Removable') {
        try { (New-Object -ComObject Shell.Application).Namespace(17).ParseName("$drive\").InvokeVerb('Eject') } catch { }
        Start-Sleep -Seconds 2
        $ejected = -not (Test-Path -LiteralPath $cmdline)
    }
    Write-Host ''
    Write-Host 'The web panel is on the SD card. Now:' -ForegroundColor Green
    if ($ejected) { Note '1. Take the card out (Windows has ejected it) and put it back in the arcade.' }
    elseif ($isRoot) { Note "1. Eject the card (Explorer: right-click $drive > Eject) and put it back in the arcade." }
    else { Note '1. Eject the card and put it back in the arcade.' }
    Note '2. Switch the arcade on. It must be connected to the internet (RetroPie menu > WIFI, or a cable).'
    Note '   It installs the panel by itself, showing its progress on the screen for a few minutes, then restarts.'
    Note '3. Open the address it shows at the end (a number like http://192.168.1.23/) in a browser, and sign in'
    Note "   as admin with the password admin; you then choose your own. (The RetroPie menu's Web Panel entry"
    Note '   shows the address too, with a QR code for phones.)'
    exit 0
}

# the system the arcade runs, with its defaults (Batocera: user root, as it has no other user)
$userGiven = $PSBoundParameters.ContainsKey('User')
function Set-Platform([string] $p) {
    $script:Platform = $p
    $script:Batocera = [switch] ($p -eq 'Batocera')
    if (-not $userGiven) { $script:User = if ($p -eq 'Batocera') { 'root' } else { 'pi' } }
}
# the question, when no option and no boot drive in this computer has said which system the arcade runs
# (Enter alone: RetroPie, what the installer did before it asked)
function Read-Platform {
    Write-Host ''
    Note 'Which system does your arcade run?'
    Note '  1  RetroPie'
    Note '  2  Batocera'
    while ($true) {
        $a = "$(Read-Host '    Type 1 or 2 (Enter: 1, RetroPie)')" -replace '\s', ''
        if ($a -match '^(1|retropie)?$') { Write-Host ''; return 'RetroPie' }
        if ($a -match '^(2|batocera)$') { Write-Host ''; return 'Batocera' }
        Note 'Please type 1 for RetroPie or 2 for Batocera.'
    }
}

if ($RetroPie -and $Batocera) { Fail '-RetroPie and -Batocera do not go together.' }
# with -Yes: RetroPie unless -Batocera says otherwise, as before the question
$Platform = if ($Batocera) { 'Batocera' } elseif ($RetroPie -or $Yes) { 'RetroPie' } else { '' }
# a boot drive in this computer says it too, without the question: a Raspberry Pi SD card is RetroPie's, a drive with
# Batocera's partition is Batocera's. A drive found by itself says it only for that drive: if the panel does not go
# on it, the arcade's system is asked ($platformFromDrive)
$platformFromDrive = $false
if (-not $Platform -and $SdCard) {
    if (Test-Path -LiteralPath (Join-Path $SdCard 'batocera-boot.conf')) { $Platform = 'Batocera' }
    elseif (Test-Path -LiteralPath (Join-Path $SdCard 'cmdline.txt')) { $Platform = 'RetroPie' }
} elseif (-not $Platform -and -not $Arcade) {
    if (Find-Card) { $Platform = 'RetroPie' } elseif (Find-BatoceraCard) { $Platform = 'Batocera' }
    $platformFromDrive = [bool] $Platform
}
if ($Platform) { Set-Platform $Platform }
if ($Platform -and -not $platformFromDrive) {
    Write-Host "Install the arcade web panel on your $Platform arcade" -ForegroundColor White
} else {
    Write-Host 'Install the arcade web panel' -ForegroundColor White
}
if (-not (Test-Path (Join-Path $Root 'pi\opt\arcade-panel\control.py'))) {
    Fail "Run this from the unpacked project folder (the pi folder is missing next to install.cmd)."
}
if ($SdCard) { Write-Card $SdCard }
if (-not $Arcade -and -not $Batocera) {
    $card = Find-Card
    if ($card) {
        Note "This computer has a Raspberry Pi SD card in it: $card"
        if (Ask 'Put the web panel on it? (Then the arcade installs it when it starts with the card.)' 'y') { Write-Card $card }
        if ($platformFromDrive) { $Platform = '' }
    }
}
# Batocera's boot drive (an SD card or USB stick). For RetroPie (-RetroPie, -Yes or a RetroPie card in this computer)
# only when asked for: the default answer leaves it alone
if (-not $Arcade) {
    $card = Find-BatoceraCard
    if ($card) {
        Note "This computer has a Batocera boot drive in it: $card"
        if ($Batocera) {
            if (Ask 'Put the web panel on it? (Then the arcade installs it when it starts from that drive.)' 'y') { Write-BatoceraCard $card }
            if ($platformFromDrive) { $Platform = '' }
        } elseif (Ask 'Put the web panel for Batocera on it? (Then the arcade installs it when it starts from that drive.)' 'n') {
            Write-BatoceraCard $card
        }
    }
}
if (-not $Platform) { Set-Platform (Read-Platform) }
foreach ($t in 'ssh.exe', 'tar.exe') {
    if (-not (Get-Command $t -ErrorAction SilentlyContinue)) {
        Fail "Windows' $t is missing. Add it under Settings > Apps > Optional features > Add a feature > OpenSSH Client."
    }
}

# find the arcade
$hostName = if ($Arcade) { $Arcade } elseif ($Batocera) { 'batocera.local' } else { 'retropie.local' }
while ($Batocera -and -not (Test-Arcade $hostName $Port)) {
    # no Batocera arcade by its usual name, but a RetroPie one: offer that (asked only: -Yes stops here as before)
    if (-not $Arcade -and $hostName -eq 'batocera.local' -and -not $Yes -and (Test-Arcade 'retropie.local' $Port)) {
        Note 'There is no Batocera arcade at batocera.local, but a RetroPie one answers at retropie.local.'
        if (Ask 'Install the web panel there (for RetroPie)?' 'y') {
            Set-Platform 'RetroPie'
            $hostName = 'retropie.local'
            break
        }
    }
    Write-Host "!!  Cannot reach the arcade at $hostName." -ForegroundColor Yellow
    Note 'Is it on, and in the same network as this computer? Batocera has SSH on unless it was turned off in'
    Note "its settings. Its address: EmulationStation's Main Menu > Network Settings."
    Note 'Without SSH: switch the arcade off, put its boot drive (its SD card, or USB stick) in this computer, then'
    Note 'press Enter here. (If Windows offers to format a drive then, choose Cancel: it is the arcade''s system.)'
    if ($Yes) { exit 1 }
    $a = "$(Read-Host "    The arcade's address, or its boot drive such as E: (Enter: try $hostName again)")".Trim().Trim('"')
    if ($a -match '^[A-Za-z]:$') { $a += '\' }
    if ($a -and (Test-Path -LiteralPath (Join-Path $a 'batocera-boot.conf'))) { Write-BatoceraCard $a }
    if ($a) { $hostName = $a }
    else { $card = Find-BatoceraCard; if ($card) { Write-BatoceraCard $card } }
}
while (-not (Test-Arcade $hostName $Port)) {
    # no RetroPie arcade by its usual name, but a Batocera one: offer that (asked only: -Yes stops here as before)
    if (-not $Batocera -and -not $Arcade -and $hostName -eq 'retropie.local' -and -not $Yes -and
        (Test-Path (Join-Path $Root 'batocera\install.sh')) -and (Test-Arcade 'batocera.local' $Port)) {
        Note 'There is no RetroPie arcade at retropie.local, but a Batocera one answers at batocera.local.'
        if (Ask 'Install the web panel there (for Batocera)?' 'y') {
            Set-Platform 'Batocera'
            $hostName = 'batocera.local'
            break
        }
    }
    Write-Host "!!  Cannot reach the arcade at $hostName." -ForegroundColor Yellow
    Note 'Is it on, and in the same network as this computer? And SSH must be on in the arcade, once:'
    Note "RetroPie menu > RASPI-CONFIG > Interface Options > SSH. The RetroPie menu's SHOW IP shows its address."
    Note 'Without SSH: switch the arcade off, put its SD card in this computer, then press Enter here.'
    Note '(If Windows offers to format a drive then, choose Cancel: that part of the card is the arcade''s system.)'
    if ($Yes) { exit 1 }
    $a = Read-Host "    The arcade's address, or its SD card's drive such as E: (Enter: try $hostName again)"
    $a = "$a".Trim().Trim('"')
    if ($a -match '^[A-Za-z]:$') { $a += '\' }
    if ($a -and (Test-Path -LiteralPath (Join-Path $a 'cmdline.txt'))) { Write-Card $a }
    if ($a -and (Test-Path -LiteralPath (Join-Path $a 'batocera-boot.conf'))) { Write-BatoceraCard $a }
    if ($a) { $hostName = $a }
    else { $card = Find-Card; if ($card) { Write-Card $card } }
}
Note "Found the arcade: $hostName"

if ($Batocera) {
    $flags = '--here --yes' + $(if ($NoMenu) { ' --no-menu' } else { '' })   # Batocera always has a sound server
} else {
    $flags = '--here --yes ' + (Get-InstallFlags)
}

# on the arcade: unpack what we send, remove Windows line endings (if any) from the text files, install as root.
# An arcade that runs the other system changes nothing: it reads what is sent and drops it (so the sending ends
# without errors), then exit 5 (it runs Batocera) or 6 (it runs RetroPie). Any failure of the unpacking or the
# install itself is exit 1, so that 3 to 6 only ever mean these checks
$remote = @'
if [ -f /usr/share/batocera/batocera.version ]; then cat >/dev/null; exit 5; fi
d=$(mktemp -d) && trap 'rm -rf "$d"' EXIT &&
tar --warning=no-unknown-keyword --warning=no-timestamp -xf - -C "$d" &&
find "$d" -type f -exec env LC_ALL=C grep -Iq . {} \; -exec sed -i 's/\r$//' {} + &&
if sudo -n true 2>/dev/null; then sudo bash "$d/install.sh" FLAGS
else echo "The arcade user needs sudo without a password (RetroPie's pi has it)."; exit 3; fi || exit 1
'@
# Batocera: root already, no sudo
if ($Batocera) { $remote = @'
if [ ! -f /usr/share/batocera/batocera.version ]; then cat >/dev/null; [ -d /opt/retropie/configs/all ] && exit 6; exit 4; fi
d=$(mktemp -d) && trap 'rm -rf "$d"' EXIT &&
tar --warning=no-unknown-keyword --warning=no-timestamp -xf - -C "$d" &&
find "$d" -type f -exec env LC_ALL=C grep -Iq . {} \; -exec sed -i 's/\r$//' {} + &&
bash "$d/batocera/install.sh" FLAGS || exit 1
'@ }
$remote = $remote -replace "`r", '' -replace 'FLAGS', $flags

$sshArgs = @('-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=15', '-p', "$Port")
if ($Key) { $sshArgs += @('-i', $Key) }
if ($env:ARCADE_SSH_OPTS) { $sshArgs += ($env:ARCADE_SSH_OPTS -split '\s+' | Where-Object { $_ }) }   # e.g. for testing
$sshArgs += @("$User@$hostName", $remote)

Say "Installing on the arcade ($User@$hostName)"
$defaultPassword = if ($Batocera) { "Batocera's default: linux" } else { "RetroPie's default: raspberry" }
Note "When asked, type the arcade's password ($defaultPassword). It stays invisible as you type."

# tar.exe's output goes straight into ssh.exe (a PowerShell pipe would damage the binary data);
# ssh shows its password prompt and the arcade's progress in this window.
# .NET puts a byte order mark in front of a redirected input when the console runs in UTF-8 (a fresh console
# here, or Windows' "use Unicode UTF-8" option), which spoils the archive: use UTF-8 without one.
try { [Console]::InputEncoding = New-Object Text.UTF8Encoding $false } catch { }
$tarInfo = New-Object Diagnostics.ProcessStartInfo 'tar.exe'
$tarInfo.Arguments = '-cf - --exclude=__pycache__ --exclude=*.pyc -C ' + (Quote-Arg $Root) + ' install.sh pi' +
    $(if ($Batocera) { ' batocera' } else { '' })
$tarInfo.UseShellExecute = $false
$tarInfo.RedirectStandardOutput = $true
$sshInfo = New-Object Diagnostics.ProcessStartInfo 'ssh.exe'
$sshInfo.Arguments = ($sshArgs | ForEach-Object { Quote-Arg $_ }) -join ' '
$sshInfo.UseShellExecute = $false
$sshInfo.RedirectStandardInput = $true
$ssh = [Diagnostics.Process]::Start($sshInfo)
$tar = [Diagnostics.Process]::Start($tarInfo)
try {
    $tar.StandardOutput.BaseStream.CopyTo($ssh.StandardInput.BaseStream)
} catch {
    # ssh ended early (for example a wrong password): its exit code below says what happened. tar.exe, with no one
    # left to read what it writes, would wait for ever: end it
    try { $tar.Kill() } catch { }
}
try { $ssh.StandardInput.Close() } catch { }
$tar.WaitForExit()
$ssh.WaitForExit()

# signing in as the other system's user fails (Batocera has no pi, RetroPie refuses root): say so
$other = ''
if (-not $userGiven -and $Batocera) {
    $other = "`n    If the arcade runs RetroPie, start the installer again and choose RetroPie."
} elseif (-not $userGiven) {
    $other = "`n    If the arcade runs Batocera, start the installer again and choose Batocera."
}
switch ($ssh.ExitCode) {
    0       { }
    255     { Fail ("Could not sign in to the arcade as $User (wrong password, or SSH refused the connection). " +
                    "If the arcade was set up again from scratch, first run: ssh-keygen -R $hostName" + $other) }
    3       { Fail "Installing needs sudo without a password for $User on the arcade." }
    4       { Fail "The arcade at $hostName does not run Batocera." }
    5       { Fail 'This arcade runs Batocera, not RetroPie. Start the installer again and choose Batocera.' }
    6       { Fail 'This arcade runs RetroPie, not Batocera. Start the installer again and choose RetroPie.' }
    default { Fail 'The installation stopped with an error (see above).' }
}
# by its IPv4 address: browsers that get an IPv6 address for a .local name cannot use the low-latency stream
$ip = $null
try {
    $ip = [Net.Dns]::GetHostAddresses($hostName) | Where-Object { $_.AddressFamily -eq 'InterNetwork' } |
        Select-Object -First 1
} catch { }
$url = if ($ip) { "http://$ip/" } else { "http://$hostName/" }
Write-Host ''
Write-Host "The web panel is installed: open $url in your browser." -ForegroundColor Green
if (-not $NoBrowser) { Start-Process $url }
