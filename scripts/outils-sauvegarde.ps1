# Outils de sauvegarde et de restauration de Ragsco (stories 8.9 et 8.10), à lancer sur le POSTE DU PORTEUR (Windows, Docker Desktop).
#   .\scripts\outils-sauvegarde.ps1 construire                                   construit l'image `ragsco-outils` (pg_dump 17, age, rclone)
#   .\scripts\outils-sauvegarde.ps1 sauvegarde                                   sauvegarde chiffrée vers la destination externe (tâche planifiée quotidienne)
#   .\scripts\outils-sauvegarde.ps1 restauration -Archive <archive.tar.age> -Identite <cle-privee.txt>
#                                                                                test de restauration dans un Postgres JETABLE local (jamais Supabase)
#   .\scripts\outils-sauvegarde.ps1 outil <commande> [arguments...]              autre commande du paquet (verifier-restauration, sante...)
# Configuration : backend\.env.sauvegarde.local (ignoré par Git, jamais commité ; modèle dans docs/exploitation/sauvegarde.md). Le script ne l'affiche jamais.
# Code de sortie : celui de la commande (0 réussie ; non nul = échec visible dans le Planificateur de tâches).
param(
    [Parameter(Mandatory = $true, Position = 0)][ValidateSet('construire', 'sauvegarde', 'restauration', 'outil')][string]$Mode,
    [string]$Archive,
    [string]$Identite,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Reste
)
$ErrorActionPreference = 'Stop'
$racine = Split-Path -Parent $PSScriptRoot
$image = 'ragsco-outils'
$fichierEnv = Join-Path $racine 'backend\.env.sauvegarde.local'

function Lire-Variable([string]$nom) {
    # Lit UNE variable du fichier d'environnement (sans l'afficher) : sert aux seuls chemins de l'hôte à monter.
    if (-not (Test-Path $fichierEnv)) { return $null }
    $ligne = Get-Content $fichierEnv | Where-Object { $_ -match "^\s*$nom\s*=" } | Select-Object -First 1
    if ($ligne) { return ($ligne -replace "^\s*$nom\s*=\s*", '').Trim().Trim('"') }
    return $null
}

if ($Mode -eq 'construire') {
    docker build -f (Join-Path $racine 'backend\outils\Dockerfile') -t $image (Join-Path $racine 'backend')
    exit $LASTEXITCODE
}

$dossiersLocaux = @('sauvegardes', 'docs\exploitation', 'docs\lancement\preuves')
foreach ($d in $dossiersLocaux) { New-Item -ItemType Directory -Force -Path (Join-Path $racine $d) | Out-Null }
$montages = @(
    '-v', "$(Join-Path $racine 'sauvegardes'):/sauvegardes",
    '-v', "$(Join-Path $racine 'docs\exploitation'):/docs/exploitation",
    '-v', "$(Join-Path $racine 'docs\lancement\preuves'):/docs/lancement/preuves"
)

if ($Mode -eq 'sauvegarde') {
    if (-not (Test-Path $fichierEnv)) { Write-Error "Fichier absent : backend\.env.sauvegarde.local (voir docs/exploitation/sauvegarde.md)"; exit 2 }
    $options = @('--rm', '--env-file', $fichierEnv)
    $hote = Lire-Variable 'SAUVEGARDE_DESTINATION_DOSSIER_HOTE'
    if ($hote) {
        # Disque externe ou dossier de l'hôte : monté dans le conteneur ; le dossier doit exister (disque branché).
        if (-not (Test-Path $hote)) { Write-Error "Le dossier de destination n'existe pas (disque externe branché ?)"; exit 2 }
        $options += @('-v', "${hote}:/destination", '-e', 'SAUVEGARDE_DESTINATION=dossier:/destination')
    } else {
        # Stockage d'objets par rclone : sa configuration (clés d'accès du fournisseur) reste dans le profil du porteur.
        $rclone = Join-Path $env:APPDATA 'rclone'
        if (Test-Path $rclone) { $options += @('-v', "${rclone}:/root/.config/rclone:ro") }
    }
    docker run @options @montages $image sauvegarde @Reste
    exit $LASTEXITCODE
}

if ($Mode -eq 'restauration') {
    if (-not $Archive -or -not $Identite) { Write-Error "Usage : restauration -Archive <archive.tar.age> -Identite <cle-privee.txt>"; exit 2 }
    $archiveComplete = (Resolve-Path $Archive).Path
    $dossierArchive = Split-Path -Parent $archiveComplete
    $nomArchive = Split-Path -Leaf $archiveComplete
    $cle = (Resolve-Path $Identite).Path
    # Postgres jetable : réseau, mot de passe et conteneur éphémères, tous supprimés à la fin quoi qu'il arrive.
    $suffixe = [guid]::NewGuid().ToString('N').Substring(0, 8)
    $reseau = "ragsco-restauration-$suffixe"
    $base = "ragsco-bd-jetable-$suffixe"
    $mdp = [guid]::NewGuid().ToString('N')
    $code = 1
    try {
        docker network create $reseau | Out-Null
        docker run -d --rm --name $base --network $reseau -e "POSTGRES_PASSWORD=$mdp" --tmpfs /var/lib/postgresql/data pgvector/pgvector:pg17 | Out-Null
        for ($i = 0; $i -lt 60; $i++) { docker exec $base pg_isready -U postgres 2>$null | Out-Null; if ($LASTEXITCODE -eq 0) { break }; Start-Sleep -Seconds 1 }
        docker run --rm --network $reseau @montages `
            -v "${dossierArchive}:/archives:ro" -v "${cle}:/cle/identite.txt:ro" `
            -e "RESTAURATION_BASE_JETABLE=postgresql://postgres:$mdp@${base}:5432/postgres" `
            $image restauration --archive "/archives/$nomArchive" --identite /cle/identite.txt --dossier-travail /sauvegardes/restauration @Reste
        $code = $LASTEXITCODE
    } finally {
        docker rm -f $base 2>$null | Out-Null
        docker network rm $reseau 2>$null | Out-Null
    }
    exit $code
}

# Mode « outil » : commande quelconque du paquet, avec le fichier d'environnement s'il existe.
$options = @('--rm')
if (Test-Path $fichierEnv) { $options += @('--env-file', $fichierEnv) }
docker run @options @montages $image @Reste
exit $LASTEXITCODE
