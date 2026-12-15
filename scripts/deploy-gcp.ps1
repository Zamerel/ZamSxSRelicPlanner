# Deploys cloud_server.py to Cloud Run, stores the callback URL as a secret,
# and rebuilds the Pages page with the new API address.
param(
    [Parameter(Mandatory = $true)]
    [string]$ProjectId,
    [string]$Region = "europe-central2",
    [string]$ServiceName = "relic-cloud-api",
    [string]$ServiceAccountName = "relic-cloud-api",
    [string]$PagesOrigin = "https://zamerel.github.io",
    [switch]$SkipBuild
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

# A missing secret is an expected NOT_FOUND on stderr, not a terminating error.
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

$serviceAccount = "$ServiceAccountName@$ProjectId.iam.gserviceaccount.com"
$secretNames = @(
    "relic-discord-client-id",
    "relic-discord-client-secret",
    "relic-discord-redirect-uri"
)

& $gcloudCommand config set project $ProjectId | Out-Null
if ($LASTEXITCODE -ne 0) { throw "gcloud config set project failed." }

foreach ($secretName in $secretNames) {
    if (-not (Test-GcloudCommand @('secrets', 'describe', $secretName, "--project=$ProjectId"))) {
        throw "Secret $secretName is missing. Run scripts/setup-gcp.ps1 first."
    }
}

$envVars = "PUBLIC_ORIGIN=https://placeholder.invalid,ALLOWED_ORIGINS=$PagesOrigin,COOKIE_SECURE=1,SESSION_TTL_SECONDS=2592000,IMPORT_TIMEOUT_SECONDS=300,RELIC_PRESCREEN_SCALE=0.5,RELIC_PRESCREEN_SHORTLIST=32,REQUIRE_SCREENSHOT_AUTH=1,SCREENSHOT_RATE_LIMIT=10,SCREENSHOT_RATE_WINDOW_SECONDS=60,HOST=0.0.0.0"
$secrets = "DISCORD_CLIENT_ID=relic-discord-client-id:latest,DISCORD_CLIENT_SECRET=relic-discord-client-secret:latest,DISCORD_REDIRECT_URI=relic-discord-redirect-uri:latest"

Write-Host "Deploying $ServiceName to Cloud Run (first pass)..." -ForegroundColor Cyan
& $gcloudCommand run deploy $ServiceName `
    --source=. `
    --region=$Region `
    --allow-unauthenticated `
    --service-account=$serviceAccount `
    --execution-environment=gen1 `
    --min-instances=0 `
    --max-instances=5 `
    --concurrency=4 `
    --cpu=1 `
    --memory=1Gi `
    --cpu-boost `
    --timeout=600 `
    --set-env-vars=$envVars `
    --set-secrets=$secrets `
    --project=$ProjectId
if ($LASTEXITCODE -ne 0) { throw "Cloud Run deployment failed." }

$apiOrigin = Get-GcloudOutput @('run', 'services', 'describe', $ServiceName, "--region=$Region", '--format=value(status.url)', "--project=$ProjectId")
if (-not $apiOrigin) { throw "Could not read the deployed Cloud Run URL." }

$redirectUri = "$apiOrigin/api/auth/callback"
$tempFile = Join-Path ([IO.Path]::GetTempPath()) "relic-redirect-$([guid]::NewGuid().ToString('N')).txt"
try {
    [IO.File]::WriteAllText($tempFile, $redirectUri)
    & $gcloudCommand secrets versions add relic-discord-redirect-uri --data-file=$tempFile --project=$ProjectId | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Updating the redirect URI secret failed." }
} finally {
    if (Test-Path $tempFile) { Remove-Item $tempFile -Force }
}

Write-Host "Updating PUBLIC_ORIGIN to $apiOrigin..." -ForegroundColor Cyan
& $gcloudCommand run services update $ServiceName `
    --region=$Region `
    --update-env-vars="PUBLIC_ORIGIN=$apiOrigin" `
    --project=$ProjectId
if ($LASTEXITCODE -ne 0) { throw "Cloud Run service update failed." }

if (-not $SkipBuild) {
    Write-Host "Rebuilding docs/index.html with the new API origin..." -ForegroundColor Cyan
    $previousOrigin = $env:PUBLIC_API_ORIGIN
    $hadOrigin = Test-Path Env:\PUBLIC_API_ORIGIN
    try {
        $env:PUBLIC_API_ORIGIN = $apiOrigin
        & python build_relics_app.py
        if ($LASTEXITCODE -ne 0) { throw "Rebuilding docs/index.html failed." }
    } finally {
        if ($hadOrigin) {
            $env:PUBLIC_API_ORIGIN = $previousOrigin
        } else {
            Remove-Item Env:\PUBLIC_API_ORIGIN -ErrorAction SilentlyContinue
        }
    }
}

Write-Host ""
Write-Host "Deployment finished." -ForegroundColor Green
Write-Host "Cloud Run API:      $apiOrigin"
Write-Host "Discord redirect:   $redirectUri"
Write-Host "Health check:       $apiOrigin/api/health"
Write-Host ""
Write-Host "Next steps:"
Write-Host "  1. Register '$redirectUri' in the Discord Developer Portal if it is not there yet."
Write-Host "  2. Push to main; GitHub Actions rebuilds docs/index.html and deploys GitHub Pages."
Write-Host "  3. Open the Pages URL and test login + screenshot recognition."
