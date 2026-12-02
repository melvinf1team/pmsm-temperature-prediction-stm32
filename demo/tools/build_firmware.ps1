# Rebuilds the firmware image flashed by the tutorial:
#   demo\firmware\firmware_validation_motor_board.hex (firmware_validation)
#
# The project is copied to a temporary folder and built there with the
# STM32CubeIDE headless builder (Debug configuration, clean build), so the
# repository gets no Debug\ folder and no workspace metadata.
#
# Usage, from the repository root:
#   powershell -ExecutionPolicy Bypass -File .\demo\tools\build_firmware.ps1
#   ... -CubeIde "D:\ST\STM32CubeIDE_2.1.1\STM32CubeIDE"   (other install folder)

param(
    [string]$CubeIde = ''
)

$ErrorActionPreference = 'Stop'
$Demo = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Repository = Split-Path -Parent $Demo
$Output = Join-Path $Demo 'firmware'

$Projects = @(
    @{ Folder = 'firmware_validation'; Project = 'firmware_validation'; Hex = 'firmware_validation_motor_board.hex' }
)

if (-not $CubeIde) {
    $found = Get-ChildItem 'C:\ST' -Directory -Filter 'STM32CubeIDE*' -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | Select-Object -First 1
    if (-not $found) { throw 'STM32CubeIDE not found under C:\ST: pass -CubeIde <install folder>\STM32CubeIDE.' }
    $CubeIde = Join-Path $found.FullName 'STM32CubeIDE'
}
$Headless = Join-Path $CubeIde 'headless-build.bat'
if (-not (Test-Path $Headless)) { throw "headless-build.bat not found in $CubeIde" }
$Objcopy = Get-ChildItem (Join-Path $CubeIde 'plugins') -Directory -Filter '*gnu-tools-for-stm32*' |
    Sort-Object Name -Descending |
    ForEach-Object { Join-Path $_.FullName 'tools\bin\arm-none-eabi-objcopy.exe' } |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Objcopy) { throw 'arm-none-eabi-objcopy.exe not found in the STM32CubeIDE plugins.' }

$Work = Join-Path ([IO.Path]::GetTempPath()) ('demo_firmware_' + [Guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $Work | Out-Null
try {
    $arguments = @('-data', (Join-Path $Work 'workspace'))
    foreach ($p in $Projects) {
        Write-Host "Copying $($p.Folder)..."
        Copy-Item (Join-Path $Repository $p.Folder) (Join-Path $Work $p.Folder) -Recurse
        $arguments += @('-import', (Join-Path $Work "$($p.Folder)\STM32CubeIDE"))
    }
    foreach ($p in $Projects) { $arguments += @('-cleanBuild', "$($p.Project)/Debug") }

    Write-Host 'Building (STM32CubeIDE headless, Debug)...'
    $log = Join-Path $Work 'build.log'
    & cmd /c "`"$Headless`" $($arguments -join ' ') > `"$log`" 2>&1"
    $summary = Select-String -Path $log -Pattern 'Build Finished\.'
    $summary | ForEach-Object { Write-Host "  $($_.Line.Trim())" }
    if (@($summary | Where-Object { $_.Line -notmatch ' 0 errors' }).Count -gt 0) {
        throw "Build errors: see $log"
    }

    New-Item -ItemType Directory -Path $Output -Force | Out-Null
    foreach ($p in $Projects) {
        $elf = Join-Path $Work "$($p.Folder)\STM32CubeIDE\Debug\$($p.Project).elf"
        if (-not (Test-Path $elf)) { throw "Missing $elf (see $log)" }
        $hex = Join-Path $Output $p.Hex
        & $Objcopy -O ihex $elf $hex
        if ($LASTEXITCODE -ne 0) { throw "objcopy failed for $elf" }
        Write-Host ("  demo\firmware\{0}  ({1:N0} bytes)" -f $p.Hex, (Get-Item $hex).Length)
    }
    Remove-Item $Work -Recurse -Force
    Write-Host 'Done.'
}
catch {
    Write-Host "Build folder kept for inspection: $Work" -ForegroundColor Yellow
    throw
}
