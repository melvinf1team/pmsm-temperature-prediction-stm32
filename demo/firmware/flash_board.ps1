# Programme la carte moteur du banc avec le firmware de la démo.
# Flashes the bench motor board with the demo firmware.
#
#   B-G473E-ZEST1S <- firmware_validation_motor_board.hex
#   (ST-LINK intégré, câble USB de la carte)
#   -Language auto|fr|en : messages en français si Windows est en français,
#                          en anglais sinon (auto, par défaut).
#
# Lancé par "1 - Flash the motor board.bat". Utilise STM32_Programmer_CLI
# (STM32CubeProgrammer, ou celui fourni avec STM32CubeIDE).
#
# Avant d'écrire, le script lit l'identifiant du microcontrôleur connecté :
# il refuse de programmer une autre carte.

param(
    [ValidateSet('auto', 'fr', 'en')]
    [string]$Language = 'auto'
)

$ErrorActionPreference = 'Continue'
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path

if ($Language -eq 'auto') {
    $Language = if ((Get-UICulture).TwoLetterISOLanguageName -eq 'fr') { 'fr' } else { 'en' }
}

# Texte dans la langue choisie / text in the selected language.
function L([string]$Fr, [string]$En) { if ($script:Language -eq 'fr') { $Fr } else { $En } }

# Identifiant STM32 (registre DBGMCU_IDCODE, affiché "Device ID" par le CLI).
$STM32G473_ID = '0x469'   # B-G473E-ZEST1S (STM32G473QE)

$Target = @{
    Name     = (L 'carte moteur (B-G473E-ZEST1S)' 'motor board (B-G473E-ZEST1S)')
    Hex      = Join-Path $Here 'firmware_validation_motor_board.hex'
    DeviceId = $STM32G473_ID
}

function Write-Title([string]$Text) {
    Write-Host ''
    Write-Host "  $Text" -ForegroundColor Yellow
    Write-Host ('  ' + ('-' * $Text.Length)) -ForegroundColor DarkYellow
}

function Write-Ok([string]$Text) { Write-Host "  [OK] $Text" -ForegroundColor Green }
function Write-Problem([string]$Text) { Write-Host "  [!]  $Text" -ForegroundColor Red }
function Write-Info([string]$Text) { Write-Host "       $Text" }

function Find-ProgrammerCli {
    $candidates = @()
    foreach ($root in @($env:ProgramFiles, ${env:ProgramFiles(x86)})) {
        if ($root) {
            $candidates += Join-Path $root 'STMicroelectronics\STM32Cube\STM32CubeProgrammer\bin\STM32_Programmer_CLI.exe'
        }
    }
    $onPath = Get-Command 'STM32_Programmer_CLI.exe' -ErrorAction SilentlyContinue
    if ($onPath) { $candidates += $onPath.Source }
    # Copie livrée avec STM32CubeIDE (C:\ST\STM32CubeIDE_x.y.z\...).
    foreach ($ide in (Get-ChildItem 'C:\ST' -Directory -Filter 'STM32CubeIDE*' -ErrorAction SilentlyContinue)) {
        $plugins = Join-Path $ide.FullName 'STM32CubeIDE\plugins'
        Get-ChildItem $plugins -Directory -Filter '*cubeprogrammer*' -ErrorAction SilentlyContinue |
            Sort-Object Name -Descending |
            ForEach-Object { $candidates += Join-Path $_.FullName 'tools\bin\STM32_Programmer_CLI.exe' }
    }
    foreach ($path in $candidates) {
        if ($path -and (Test-Path $path)) { return $path }
    }
    return $null
}

function Invoke-Cli([string[]]$Arguments) {
    $lines = & $script:Cli @Arguments 2>&1 | ForEach-Object { "$_" }
    return @{ Text = ($lines -join "`n"); ExitCode = $LASTEXITCODE }
}

# Se connecte sans rien écrire et renvoie le "Device ID" lu, ou $null.
function Get-ConnectedDevice([string[]]$Connection) {
    $result = Invoke-Cli $Connection
    if ($result.Text -match 'Device ID\s*:\s*(0x[0-9A-Fa-f]+)') {
        return $Matches[1].ToLower()
    }
    return $null
}

function Invoke-Flash([string[]]$Connection) {
    $arguments = $Connection + @('-w', $Target.Hex, '-v', '-rst')
    Write-Info (L 'Écriture en cours, ne débranchez rien (environ 10 à 30 secondes)...' 'Writing, do not unplug anything (about 10 to 30 seconds)...')
    $result = Invoke-Cli $arguments
    # -v relit la mémoire : en cas d'écart, le CLI affiche "Error:" et sort en erreur.
    if ($result.ExitCode -eq 0 -and $result.Text -notmatch 'Error:') { return $true }
    Write-Host ''
    Write-Host $result.Text -ForegroundColor DarkGray
    return $false
}

function Try-FlashMotorBoard {
    # Connexion sous reset, comme la configuration de debug du projet.
    $swd = @('-c', 'port=SWD', 'mode=UR')
    $found = Get-ConnectedDevice $swd
    if ($found) {
        if ($found -ne $Target.DeviceId) {
            Write-Problem (L "Carte inconnue (identifiant $found) : ce n'est pas la carte moteur de la démo." "Unknown board (ID $found): this is not the demo motor board.")
            Write-Info (L 'Débranchez les autres cartes ST, puis réessayez.' 'Unplug the other ST boards, then try again.')
            return $false
        }
        Write-Ok (L 'Carte moteur trouvée.' 'Motor board found.')
        if (Invoke-Flash $swd) {
            Write-Ok (L "Carte moteur programmée. Elle a redémarré, moteur à l'arrêt." 'Motor board flashed. It has restarted, motor stopped.')
            return $true
        }
        Write-Problem (L "L'écriture a échoué (détails ci-dessus)." 'Writing failed (details above).')
        return $false
    }
    Write-Problem (L 'Carte moteur introuvable.' 'Motor board not found.')
    Write-Info (L '1. Branchez la carte moteur au PC avec son câble USB (connecteur ST-LINK).' '1. Connect the motor board to the PC with its USB cable (ST-LINK connector).')
    Write-Info (L "2. Allumez l'alimentation du banc." '2. Switch on the bench power supply.')
    Write-Info (L '3. Fermez la démo et tout autre logiciel ST ouvert (STM32CubeIDE, CubeProgrammer...).' '3. Close the demo and any other ST software (STM32CubeIDE, CubeProgrammer...).')
    return $false
}

Write-Title ((L 'Programmation : ' 'Flashing: ') + $Target.Name)

if (-not (Test-Path $Target.Hex)) {
    Write-Problem ((L 'Fichier firmware absent : ' 'Firmware file missing: ') + $Target.Hex)
    Write-Info (L "Le dossier demo\firmware est incomplet. Demandez-le à l'équipe projet." 'The demo\firmware folder is incomplete. Ask the project team for it.')
    exit 2
}

$script:Cli = Find-ProgrammerCli
if (-not $script:Cli) {
    Write-Problem (L "STM32CubeProgrammer n'est pas installé sur ce PC." 'STM32CubeProgrammer is not installed on this PC.')
    Write-Info ((L 'Installez-le (gratuit) depuis ' 'Install it (free) from ') + 'https://www.st.com/en/development-tools/stm32cubeprog.html')
    Write-Info (L 'puis relancez ce programme. Voir le tutoriel, étape "Préparer le PC".' 'then run this program again. See the tutorial, "Prepare the PC".')
    exit 3
}
Write-Ok (L 'STM32CubeProgrammer trouvé.' 'STM32CubeProgrammer found.')
Write-Info (L 'Recherche de la carte...' 'Looking for the board...')

while ($true) {
    if (Try-FlashMotorBoard) {
        Write-Host ''
        Write-Host (L '  Terminé. Vous pouvez fermer cette fenêtre.' '  Done. You can close this window.') -ForegroundColor Green
        exit 0
    }
    Write-Host ''
    $answer = Read-Host (L '  Appuyez sur Entrée pour réessayer, ou tapez Q puis Entrée pour quitter' '  Press Enter to try again, or type Q then Enter to quit')
    if ($answer -match '^[qQ]') { exit 1 }
    Write-Host ''
    Write-Info (L 'Nouvelle tentative...' 'Trying again...')
}
