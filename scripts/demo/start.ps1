#requires -Version 7.3
param([switch]$Check)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Set-Location (Join-Path $PSScriptRoot '../..')
$root = (Get-Location).Path
$npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
if (!$npm) {
    # The standalone Windows Node runtime may not bundle npm.
    $tools = Join-Path $root 'tmp/demo-tools'
    New-Item -ItemType Directory -Force $tools | Out-Null
    $archive = Join-Path $tools 'npm.tgz'
    Invoke-WebRequest 'https://registry.npmjs.org/npm/-/npm-11.6.2.tgz' -OutFile $archive
    $digest = 'EE22B335FCBC95662CDF3AB8A053DAF045D9CF9C6DF6040D28965ABB707512B2C16FA6C5EEC049D34C74F78F390CEBD14F697919EADB97756564D4F9ECCC4954'
    if ((Get-FileHash $archive -Algorithm SHA512).Hash -ne $digest) { throw 'Invalid npm archive' }
    tar -xzf $archive -C $tools
}
function Invoke-DemoNpm {
    if ($npm) { & $npm.Source @args }
    else { node "$tools/package/bin/npm-cli.js" @args }
}
Push-Location frontend
try { Invoke-DemoNpm ci --no-fund --no-audit } finally { Pop-Location }
$env:RENTAL_DEMO_PROJECT = 'rental-demo-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$stack = @('compose', '-f', 'compose.v1.yaml', '-p', $env:RENTAL_DEMO_PROJECT)
Write-Host "Demo project $env:RENTAL_DEMO_PROJECT"
$previousSecret = $env:JWT_SIGNING_SECRET
$env:JWT_SIGNING_SECRET = [Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(48))
try {
    docker @stack build api worker
    docker @stack up -d --wait db
    docker @stack run -T --rm --no-deps api alembic upgrade head
    Get-Content -Raw scripts/seed-lr04-v1-catalog.sql |
        docker @stack exec -T db psql -X -U rental -d rental_lr04_v1 -v ON_ERROR_STOP=1
    docker @stack up -d --wait
    New-Item -ItemType Directory -Force tmp | Out-Null
    Set-Content tmp/demo-project.txt $env:RENTAL_DEMO_PROJECT
    $accounts = docker @stack exec -T api python -m rental_app.demo_seed
    $env:RENTAL_DEMO_PASSWORD = ($accounts[-1] -split ' ')[-1]
    node scripts/demo/seed.mjs
    Set-Location frontend
    if ($Check) {
        $env:BROWSER_CHANNEL = 'msedge'
        Invoke-DemoNpm run lint
        Invoke-DemoNpm test
        Invoke-DemoNpm run build
        Invoke-DemoNpm run e2e '--' catalog.spec.js selection.spec.js journey.spec.js
        # Six login/refresh requests per project. Keep the real ten-per-minute limit.
        foreach ($viewport in 'desktop', 'mobile') {
            Start-Sleep -Seconds 60
            Invoke-DemoNpm run e2e '--' session.spec.js "--project=$viewport"
        }
    } else {
        $accounts
    }
} finally {
    $env:JWT_SIGNING_SECRET = $previousSecret
    $env:RENTAL_DEMO_PASSWORD = $null
}
if (!$Check) { Invoke-DemoNpm run dev }
