param([switch] $Reprendre)
$ErrorActionPreference = 'Stop'

function Invoke-Checked {
    param([string] $Program, [string[]] $Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Program a échoué (code $LASTEXITCODE)."
    }
}

$cluster = 'fibre-maroc'
$clusterArgs = @('--context', "kind-$cluster")
$namespaceArgs = $clusterArgs + @('-n', 'fibre-maroc')

function Invoke-FibreKube {
    Invoke-Checked kubectl ($namespaceArgs + $args)
}

function Wait-FibreJob {
    param([string] $Name)
    $deadline = (Get-Date).AddMinutes(7)
    while ((Get-Date) -lt $deadline) {
        $job = Invoke-FibreKube get job $Name -o json | ConvertFrom-Json
        $completed = @($job.status.conditions | Where-Object { $_.status -eq 'True' })
        if ($completed.type -contains 'Complete') {
            Invoke-FibreKube logs "job/$Name"
            return
        }
        if ($completed.type -contains 'Failed') {
            Invoke-FibreKube logs "job/$Name"
            throw "Le job $Name a échoué."
        }
        Start-Sleep -Seconds 4
    }
    Invoke-FibreKube describe job $Name
    throw "Délai dépassé pour le job $Name."
}

$registryProbe = @'
from mlflow import MlflowClient, set_tracking_uri
from mlflow.exceptions import MlflowException
set_tracking_uri("http://mlflow:5000")
try:
    version = MlflowClient().get_model_version_by_alias("fibre-maroc", "champion")
except MlflowException as error:
    if error.error_code != "RESOURCE_DOES_NOT_EXIST":
        raise
    print("ABSENT")
else:
    print(version.version)
'@

function Get-RegistryVersion {
    $version = $registryProbe | & kubectl @namespaceArgs exec -i deployment/mlflow -- python -
    if ($LASTEXITCODE -ne 0) {
        throw "Le registre MLflow est inaccessible."
    }
    return "$version".Trim()
}

Push-Location -LiteralPath $PSScriptRoot
$forwarder = $null
$success = $false
try {
    Get-Command kubectl -ErrorAction Stop | Out-Null
    if ($Reprendre) {
        Invoke-FibreKube get nodes -o name
        Write-Host "Reprise dans kind-$cluster avec les images déjà importées"
    } else {
        foreach ($program in @('docker', 'kind')) {
            Get-Command $program -ErrorAction Stop | Out-Null
        }
        $platform = (Invoke-Checked docker @('version', '--format', '{{.Server.Os}}/{{.Server.Arch}}')).Trim()
        if ($platform -notmatch '^linux/(amd64|arm64)$') {
            throw "Plateforme Docker inattendue : $platform. Le cluster utilise des conteneurs Linux."
        }

        Write-Host 'Construction des images et démarrage du cluster local'
        $build = @('buildx', 'build', '--platform', $platform, '--provenance=false', '--sbom=false', '--load')
        Invoke-Checked docker ($build + @('--target', 'serving', '-t', 'fibre-maroc-api:1.0.0', '.'))
        Invoke-Checked docker ($build + @('--target', 'pipeline', '-t', 'fibre-maroc-pipeline:1.0.0', '.'))
        Invoke-Checked docker @('tag', 'fibre-maroc-api:1.0.0', 'fibre-maroc-api:rollback-check')
        Invoke-Checked docker @('pull', '--platform', $platform, 'postgres:17')
        $clusters = @(Invoke-Checked kind @('get', 'clusters'))
        if ($clusters -notcontains $cluster) {
            Invoke-Checked kind @('create', 'cluster', '--name', $cluster, '--wait', '180s')
        }
        Write-Host "Import des images $platform dans kind"
        $imageArchive = Join-Path ([IO.Path]::GetTempPath()) ("fibre-images-{0}.tar" -f [guid]::NewGuid())
        try {
            Invoke-Checked docker @('image', 'save', '--platform', $platform, '--output', $imageArchive,
                'fibre-maroc-api:1.0.0', 'fibre-maroc-api:rollback-check', 'fibre-maroc-pipeline:1.0.0', 'postgres:17')
            Invoke-Checked kind @('load', 'image-archive', $imageArchive, '--name', $cluster)
        } finally {
            if (Test-Path -LiteralPath $imageArchive -PathType Leaf) {
                Remove-Item -LiteralPath $imageArchive
            }
        }
    }

    Invoke-Checked kubectl ($clusterArgs + @('apply', '-f', 'deploy/kubernetes.yaml'))
    $secret = Invoke-FibreKube get secret fibre-mlflow -o name --ignore-not-found
    if (!$secret) {
        $random = [Security.Cryptography.RandomNumberGenerator]::Create()
        $bytes = New-Object byte[] 32
        try { $random.GetBytes($bytes) } finally { $random.Dispose() }
        @{
            apiVersion = 'v1'
            kind = 'Secret'
            metadata = @{ name = 'fibre-mlflow'; namespace = 'fibre-maroc' }
            stringData = @{
                'postgres-password' = [Convert]::ToBase64String($bytes)
                'tracking-uri' = 'http://mlflow:5000'
            }
        } | ConvertTo-Json -Depth 4 | & kubectl @namespaceArgs create -f -
        if ($LASTEXITCODE -ne 0) { throw "Création du Secret PostgreSQL impossible." }
    }

    Invoke-Checked kubectl ($clusterArgs + @('apply', '-f', 'deploy/mlflow-kubernetes.yaml'))
    Invoke-FibreKube rollout status deployment/mlflow-postgres --timeout=240s
    Invoke-FibreKube rollout status deployment/mlflow --timeout=360s
    Invoke-FibreKube rollout status deployment/fibre-api --timeout=180s

    $stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddHHmmss')
    if ((Get-RegistryVersion) -eq 'ABSENT') {
        Write-Host 'Initialisation du registre MLflow avec le classeur fourni'
        $bootstrapName = "fibre-initial-$stamp"
        $job = Invoke-FibreKube create job $bootstrapName --from=cronjob/actualisation-anrt --dry-run=client -o json | ConvertFrom-Json
        $job.spec.template.spec.containers[0].args = @('refresh', '--input', '/app/data/parc_internet.xlsx', '--state', '/state')
        $job.spec.template.spec.volumes = @(@{ name = 'state'; emptyDir = @{} })
        $job | ConvertTo-Json -Depth 60 | & kubectl @namespaceArgs create -f -
        if ($LASTEXITCODE -ne 0) { throw "Création du job d’initialisation impossible." }
        Wait-FibreJob $bootstrapName
    }

    Write-Host 'Vérification du job ANRT'
    $refreshName = "fibre-anrt-$stamp"
    $anrtFailure = $null
    Invoke-FibreKube create job $refreshName --from=cronjob/actualisation-anrt
    try {
        Wait-FibreJob $refreshName
    } catch {
        $anrtFailure = $_
        Write-Warning "Le job ANRT a échoué. Les vérifications du registre et de l’API continuent."
    }

    $registryTest = @'
import mlflow
import pandas as pd
mlflow.set_tracking_uri("http://mlflow:5000")
model = mlflow.pyfunc.load_model("models:/fibre-maroc@champion")
features = pd.DataFrame({"parc_ftth": [1645726.0], "variation_ftth": [59553.0],
                         "croissance_moyenne": [87958.0], "variation_adsl": [-41000.0]})
value = float(model.predict(features).iloc[0])
assert value > 0, value
print(f"MLflow champion operationnel, inference de controle = {value:.0f}")
'@
    $registryTest | & kubectl @namespaceArgs exec -i deployment/mlflow -- python -
    if ($LASTEXITCODE -ne 0) { throw "Le modèle du registre n’a pas passé l’inférence." }

    Write-Host 'Vérification du retour arrière Kubernetes'
    Invoke-FibreKube set image deployment/fibre-api api=fibre-maroc-api:rollback-check
    try {
        Invoke-FibreKube rollout status deployment/fibre-api --timeout=180s
    } finally {
        Invoke-FibreKube rollout undo deployment/fibre-api
        Invoke-FibreKube rollout status deployment/fibre-api --timeout=180s
    }
    $deployment = Invoke-FibreKube get deployment fibre-api -o json | ConvertFrom-Json
    if ($deployment.status.readyReplicas -ne 2 -or $deployment.spec.template.spec.containers[0].image -ne 'fibre-maroc-api:1.0.0') {
        throw "Les deux réplicas et l’image de référence sont attendus après le retour arrière."
    }

    $diagnostics = New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot '.verification')
    $proxyLog = Join-Path $diagnostics.FullName "port-forward-$stamp.log"
    $proxyErr = Join-Path $diagnostics.FullName "port-forward-$stamp.err.log"
    $kubectl = (Get-Command kubectl -CommandType Application).Source
    $forwarder = Start-Process -FilePath $kubectl -ArgumentList ($namespaceArgs + @('port-forward', '--address', '127.0.0.1', 'service/fibre-api', ':80')) -WindowStyle Hidden -PassThru -RedirectStandardOutput $proxyLog -RedirectStandardError $proxyErr
    $port = $null
    foreach ($attempt in 1..30) {
        if ($forwarder.HasExited) { throw (Get-Content -LiteralPath $proxyErr -Raw) }
        $log = Get-Content -LiteralPath $proxyLog -Raw -ErrorAction SilentlyContinue
        if ($log -match '127\.0\.0\.1:(\d+)') {
            $port = [int] $Matches[1]
            break
        }
        Start-Sleep -Seconds 1
    }
    if (!$port) { throw "Le port local du tableau de bord n’a pas été ouvert." }
    $url = "http://127.0.0.1:$port"
    $page = Invoke-WebRequest -UseBasicParsing -Uri "$url/" -TimeoutSec 10
    $ready = Invoke-RestMethod -Uri "$url/ready" -TimeoutSec 10
    $observatoire = Invoke-RestMethod -Uri "$url/api/v1/observatoire" -TimeoutSec 10
    if ($page.Content -notmatch 'Fibre Maroc' -or $ready.status -ne 'ready' -or $observatoire.forecast.value -le 0) {
        throw "Le tableau de bord ou l’API ne répond pas comme attendu."
    }
    Invoke-FibreKube get pods
    $success = $true
    Write-Host "Tableau de bord disponible sur $url"
    Write-Host "Port-forward $($forwarder.Id). Prévision $($observatoire.forecast.quarter) de $($observatoire.forecast.value) abonnements."
    if ($anrtFailure) { throw $anrtFailure }
} finally {
    if (!$success -and $forwarder -and !$forwarder.HasExited) {
        Stop-Process -Id $forwarder.Id
    }
    Pop-Location
}
