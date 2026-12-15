# One-time Google Cloud setup: enable APIs, create Firestore and a service
# account, and store the Discord secrets. Safe to re-run.
param(
    [Parameter(Mandatory = $true)]
    [string]$ProjectId,
    [string]$Region = "europe-central2",
    [string]$ServiceAccountName = "relic-cloud-api",
    # Optional: "owner/repo". When set, also creates a deployer service account and
    # a Workload Identity Pool provider for .github/workflows/deploy-cloud-run.yml.
    [string]$GitHubRepo = ""
)

$ErrorActionPreference = "Stop"

$gcloudCommand = Get-Command gcloud -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $gcloudCommand) {
    $candidates = @(
        "$env:LOCALAPPDATA\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd",
        "$env:ProgramFiles\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd",
        "${env:ProgramFiles(x86)}\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd"
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) {
            $gcloudCommand = $candidate
            break
        }
    }
}
if (-not $gcloudCommand) {
    throw "gcloud was not found. Install Google Cloud CLI or add it to PATH."
}

# Some gcloud "describe" calls return a normal NOT_FOUND on stderr when a
# resource does not exist yet. Windows PowerShell turns native stderr into an
# ErrorRecord, which would abort the whole script under ErrorActionPreference
# Stop. Run only those probes with a relaxed preference and discard stderr.
function Test-GcloudCommand {
    param([string[]]$Arguments)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $gcloudCommand @Arguments 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } finally {
        $ErrorActionPreference = $previous
    }
}

function Get-GcloudOutput {
    param([string[]]$Arguments)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        return (& $gcloudCommand @Arguments 2>$null | Out-String).Trim()
    } finally {
        $ErrorActionPreference = $previous
    }
}

function Convert-SecureStringToPlain {
    param([System.Security.SecureString]$SecureString)
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($SecureString)
    try {
        [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
    }
}

function Secret-Exists {
    param([string]$Name)
    return (Test-GcloudCommand @('secrets', 'describe', $Name, "--project=$ProjectId"))
}

function Set-SecretValue {
    param(
        [string]$Name,
        [string]$Value
    )
    $temporary = [IO.Path]::GetTempFileName()
    try {
        [IO.File]::WriteAllText($temporary, $Value)
        if (Secret-Exists $Name) {
            Write-Host "Updating existing secret $Name..."
            & $gcloudCommand secrets versions add $Name --data-file=$temporary --project=$ProjectId --quiet | Out-Null
        } else {
            Write-Host "Creating secret $Name..."
            & $gcloudCommand secrets create $Name --data-file=$temporary --project=$ProjectId --quiet | Out-Null
        }
        if ($LASTEXITCODE -ne 0) { throw "Writing secret $Name failed." }
    } finally {
        Remove-Item $temporary -Force -ErrorAction SilentlyContinue
    }
}

Write-Host "Configuring Google Cloud project $ProjectId in $Region" -ForegroundColor Cyan
& $gcloudCommand config set project $ProjectId
if ($LASTEXITCODE -ne 0) { throw "gcloud config set project failed." }

& $gcloudCommand services enable `
    run.googleapis.com `
    cloudbuild.googleapis.com `
    firestore.googleapis.com `
    secretmanager.googleapis.com `
    artifactregistry.googleapis.com `
    iam.googleapis.com `
    --project=$ProjectId
if ($LASTEXITCODE -ne 0) { throw "Enabling APIs failed." }

if (-not (Test-GcloudCommand @('firestore', 'databases', 'describe', '--database=(default)', "--project=$ProjectId"))) {
    Write-Host "Creating the default Firestore database in $Region..."
    & $gcloudCommand firestore databases create --location=$Region --type=firestore-native --project=$ProjectId
    if ($LASTEXITCODE -ne 0) { throw "Firestore database creation failed." }
} else {
    Write-Host "Firestore default database already exists."
}

# Session documents expire automatically; cloud_server.py stores only SHA-256
# token hashes as document ids and relies on this TTL policy for cleanup.
Write-Host "Enabling Firestore TTL on sessions.expires_at..."
& $gcloudCommand firestore fields ttls update expires_at `
    --collection-group=sessions `
    --enable-ttl `
    --project=$ProjectId `
    --quiet | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Enabling the sessions.expires_at TTL policy failed." }

$serviceAccount = "$ServiceAccountName@$ProjectId.iam.gserviceaccount.com"
if (-not (Test-GcloudCommand @('iam', 'service-accounts', 'describe', $serviceAccount, "--project=$ProjectId"))) {
    Write-Host "Creating service account $serviceAccount..."
    & $gcloudCommand iam service-accounts create $ServiceAccountName `
        --display-name="ZamSxS Relic Planner Cloud Run API" `
        --project=$ProjectId
    if ($LASTEXITCODE -ne 0) { throw "Service account creation failed." }
} else {
    Write-Host "Service account $serviceAccount already exists."
}

& $gcloudCommand projects add-iam-policy-binding $ProjectId `
    --member="serviceAccount:$serviceAccount" `
    --role="roles/datastore.user" `
    --quiet | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Granting Firestore access failed." }

& $gcloudCommand projects add-iam-policy-binding $ProjectId `
    --member="serviceAccount:$serviceAccount" `
    --role="roles/secretmanager.secretAccessor" `
    --quiet | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Granting Secret Manager access failed." }

# Source deploys use Cloud Build with the Compute Engine default service account.
# Cloud Run documentation requires roles/run.builder on that account; without it
# the upload succeeds but the build cannot read the source object from Cloud Storage.
$projectNumber = Get-GcloudOutput @('projects', 'describe', $ProjectId, '--format=value(projectNumber)', "--project=$ProjectId")
if (-not $projectNumber) { throw "Could not read the project number for $ProjectId." }

$buildServiceAccount = "$projectNumber-compute@developer.gserviceaccount.com"
Write-Host "Granting Cloud Run Builder to $buildServiceAccount (Cloud Build default service account)..."
& $gcloudCommand projects add-iam-policy-binding $ProjectId `
    --member="serviceAccount:$buildServiceAccount" `
    --role="roles/run.builder" `
    --quiet | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Granting Cloud Run Builder failed." }

if ($GitHubRepo) {
    Write-Host "Configuring GitHub Actions Workload Identity Federation for $GitHubRepo..."
    $poolId = "github-actions"
    $providerId = "github"
    $deployerName = "relic-deployer"
    $deployerAccount = "$deployerName@$ProjectId.iam.gserviceaccount.com"

    if (-not (Test-GcloudCommand @('iam', 'service-accounts', 'describe', $deployerAccount, "--project=$ProjectId"))) {
        & $gcloudCommand iam service-accounts create $deployerName `
            --display-name="GitHub Actions Cloud Run deployer" `
            --project=$ProjectId
        if ($LASTEXITCODE -ne 0) { throw "Deployer service account creation failed." }
    }

    if (-not (Test-GcloudCommand @('iam', 'workload-identity-pools', 'describe', $poolId, '--location=global', "--project=$ProjectId"))) {
        & $gcloudCommand iam workload-identity-pools create $poolId `
            --location=global `
            --display-name="GitHub Actions" `
            --project=$ProjectId
        if ($LASTEXITCODE -ne 0) { throw "Workload Identity Pool creation failed." }
    }

    if (-not (Test-GcloudCommand @('iam', 'workload-identity-pools', 'providers', 'describe', $providerId, '--location=global', "--workload-identity-pool=$poolId", "--project=$ProjectId"))) {
        & $gcloudCommand iam workload-identity-pools providers create-oidc $providerId `
            --location=global `
            --workload-identity-pool=$poolId `
            --display-name="GitHub Actions OIDC" `
            --issuer-uri="https://token.actions.githubusercontent.com" `
            --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository" `
            --attribute-condition="assertion.repository=='$GitHubRepo'" `
            --project=$ProjectId
        if ($LASTEXITCODE -ne 0) { throw "Workload Identity Provider creation failed." }
    }

    $providerResource = Get-GcloudOutput @('iam', 'workload-identity-pools', 'providers', 'describe', $providerId, '--location=global', "--workload-identity-pool=$poolId", '--format=value(name)', "--project=$ProjectId")
    $member = "principalSet://iam.googleapis.com/projects/$projectNumber/locations/global/workloadIdentityPools/$poolId/attribute.repository/$GitHubRepo"
    & $gcloudCommand iam service-accounts add-iam-policy-binding $deployerAccount `
        --member=$member `
        --role="roles/iam.workloadIdentityUser" `
        --project=$ProjectId `
        --quiet | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Granting Workload Identity User to GitHub Actions failed." }

    foreach ($deployerRole in @('roles/run.sourceDeveloper', 'roles/serviceusage.serviceUsageConsumer', 'roles/cloudbuild.builds.editor', 'roles/secretmanager.secretAccessor')) {
        & $gcloudCommand projects add-iam-policy-binding $ProjectId `
            --member="serviceAccount:$deployerAccount" `
            --role=$deployerRole `
            --quiet | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Granting $deployerRole to $deployerAccount failed." }
    }
    & $gcloudCommand iam service-accounts add-iam-policy-binding $serviceAccount `
        --member="serviceAccount:$deployerAccount" `
        --role="roles/iam.serviceAccountUser" `
        --project=$ProjectId `
        --quiet | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Granting Service Account User to $deployerAccount failed." }

    Write-Host "GitHub Actions secrets/variables:" -ForegroundColor Cyan
    Write-Host "  variable GCP_PROJECT_ID=$ProjectId"
    Write-Host "  secret   GCP_WORKLOAD_IDENTITY_PROVIDER=$providerResource"
    Write-Host "  secret   GCP_SERVICE_ACCOUNT=$deployerAccount"
}

# Roles required by the deployer account for `gcloud run deploy --source`.
$currentAccount = Get-GcloudOutput @('config', 'get-value', 'account')
if ($currentAccount) {
    $currentMember = if ($currentAccount.EndsWith(".gserviceaccount.com")) { "serviceAccount:$currentAccount" } else { "user:$currentAccount" }
    foreach ($deployerRole in @('roles/run.sourceDeveloper', 'roles/serviceusage.serviceUsageConsumer')) {
        & $gcloudCommand projects add-iam-policy-binding $ProjectId `
            --member=$currentMember `
            --role=$deployerRole `
            --quiet | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Granting $deployerRole to $currentMember failed." }
    }
    & $gcloudCommand iam service-accounts add-iam-policy-binding $serviceAccount `
        --member=$currentMember `
        --role="roles/iam.serviceAccountUser" `
        --project=$ProjectId `
        --quiet | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Granting Service Account User on $serviceAccount failed." }
}

# Reuse the existing Discord application. Its Client ID and Secret were stored
# in Cloudflare and cannot be read back with Wrangler, so take them from the
# Discord Developer Portal (or from $env:DISCORD_CLIENT_ID / $env:DISCORD_CLIENT_SECRET).
$clientIdSecret = "relic-discord-client-id"
$clientSecretSecret = "relic-discord-client-secret"
$redirectSecret = "relic-discord-redirect-uri"

$clientId = $env:DISCORD_CLIENT_ID
if (-not $clientId -and -not (Secret-Exists $clientIdSecret)) {
    $clientId = Read-Host "Discord Client ID (existing application)"
    if (-not $clientId) { throw "A Discord Client ID is required to create $clientIdSecret." }
}
if ($clientId) { Set-SecretValue $clientIdSecret $clientId }

$clientSecret = $env:DISCORD_CLIENT_SECRET
if (-not $clientSecret -and -not (Secret-Exists $clientSecretSecret)) {
    $secureSecret = Read-Host "Discord Client Secret (existing application)" -AsSecureString
    $clientSecret = Convert-SecureStringToPlain $secureSecret
    if (-not $clientSecret) { throw "A Discord Client Secret is required to create $clientSecretSecret." }
}
if ($clientSecret) { Set-SecretValue $clientSecretSecret $clientSecret }

$redirectUri = $env:DISCORD_REDIRECT_URI
if (-not $redirectUri -and -not (Secret-Exists $redirectSecret)) {
    $redirectUri = "https://example.invalid/api/auth/callback"
}
if ($redirectUri) { Set-SecretValue $redirectSecret $redirectUri }

foreach ($name in @($clientIdSecret, $clientSecretSecret, $redirectSecret)) {
    if (-not (Secret-Exists $name)) {
        throw "Secret $name is missing after setup. Re-run with DISCORD_CLIENT_ID and DISCORD_CLIENT_SECRET set in this session."
    }
}

Write-Host "Setup complete. IAM changes can take a few minutes to propagate." -ForegroundColor Green
Write-Host "Next: run scripts/deploy-gcp.ps1 -ProjectId $ProjectId" -ForegroundColor Green
