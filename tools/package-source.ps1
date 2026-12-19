<#
.SYNOPSIS
  Packs the project into one ZIP: all source and files that cannot be rebuilt,
  none of the build output that only bloats it.

.DESCRIPTION
  Walks the folder itself instead of asking git, so files git ignores on purpose
  but that you still need (secrets\ with the app's signing key, local\ with the
  notes about your own arcade) are included. Build output, caches, the Python
  environment and test output are skipped (list below); all of it is recreated
  by the normal build and test commands.

  The ZIP goes to the backup\ folder inside the project by default (git-ignored,
  and left out of the ZIP itself, so a ZIP never holds earlier ZIPs). The secrets
  folder IS in the ZIP: keep it on your own storage, never share it.

.PARAMETER OutDir     Where to write the ZIP.
.PARAMETER NoGit      Leave out the .git folder (the history).
.PARAMETER NoSecrets  Leave out secrets\ and key files.
#>
param(
    [string]$OutDir,
    [switch]$NoGit,
    [switch]$NoSecrets
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$name = Split-Path $root -Leaf
if (-not $OutDir) { $OutDir = Join-Path $root 'backup' }
New-Item -ItemType Directory -Force $OutDir | Out-Null

# Folder names skipped wherever they appear (all rebuilt by the build tools, pip or Python).
$skipNames = @(
    'build', '.gradle', '.kotlin', '.idea', '.vs', '__pycache__', 'node_modules', 'venv', '.venv'
)
# Folders skipped by their path from the repo root: the test tools' output (screenshots, test
# builds of the app, a test arcade's state), which the tools write again when they run.
# The backup folder itself: always skipped.
$skipPaths = @('backup', 'local/test-tools/out')
# Single files skipped.
$skipFiles = @('.claude/settings.local.json')

if ($NoGit) { $skipNames += '.git' }
if ($NoSecrets) { $skipPaths += 'secrets' }

function Test-Skip([System.IO.FileSystemInfo]$item, [string]$rel) {
    if ($item.PSIsContainer) {
        return ($skipNames -contains $item.Name) -or ($skipPaths -contains $rel)
    }
    if ($skipFiles -contains $rel) { return $true }
    if ($NoSecrets -and $item.Name -match '\.(key|pem|jks|keystore|p12)$') { return $true }
    return $false
}

$stamp = Get-Date -Format 'yyyy-MM-dd-HHmm'
# The versions go into the name so the ZIP says at a glance which state it holds: the panel's
# from git (its last release tag, and how far past it, e.g. v1.3.0-5-g0324cd0) and the app's
# (android\app\build.gradle.kts).
$panel = 'unknown'
try {
    $described = (& git -C $root describe --tags --always 2>$null)
    if ($LASTEXITCODE -eq 0 -and $described) { $panel = "$described".Trim() }
} catch { }
$appLine = Select-String -Path (Join-Path $root 'android/app/build.gradle.kts') -Pattern 'appVersion"\) as String\?\) \?: "([^"]+)"' | Select-Object -First 1
$app = if ($appLine) { $appLine.Matches[0].Groups[1].Value } else { 'unknown' }
$zipPath = Join-Path $OutDir "$name-$panel-app$app-$stamp.zip"
$files = New-Object System.Collections.Generic.List[object]

function Add-Folder([string]$dir) {
    foreach ($item in Get-ChildItem -LiteralPath $dir -Force) {
        $rel = $item.FullName.Substring($root.Length + 1).Replace('\', '/')
        if (Test-Skip $item $rel) { continue }
        if ($item.PSIsContainer) {
            # Links could loop back into the tree; the project has none on purpose.
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
            Add-Folder $item.FullName
        } else {
            $files.Add([pscustomobject]@{ Path = $item.FullName; Rel = "$name/$rel"; Size = $item.Length })
        }
    }
}
Add-Folder $root

$zip = [System.IO.Compression.ZipFile]::Open($zipPath, 'Create')
try {
    foreach ($f in $files) {
        [void][System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $zip, $f.Path, $f.Rel, [System.IO.Compression.CompressionLevel]::Optimal)
    }
} finally { $zip.Dispose() }

$sourceMb = [math]::Round((($files | Measure-Object Size -Sum).Sum) / 1MB, 1)
$zipMb = [math]::Round((Get-Item $zipPath).Length / 1MB, 1)
Write-Host "$($files.Count) files, $sourceMb MB packed into $zipMb MB"
Write-Host $zipPath
if (-not $NoSecrets -and (Test-Path (Join-Path $root 'secrets'))) {
    Write-Host 'This ZIP contains secrets\ (the app signing key): keep it on your own storage only.' -ForegroundColor Yellow
}
