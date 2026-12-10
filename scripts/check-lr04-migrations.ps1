[CmdletBinding()]
param(
    [switch]$All,
    [switch]$Offline
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$database = 'rental_migrations_test'
$image = 'postgres:17.12-alpine3.24'
$container = $null
$previousDsn = $env:MIGRATIONS_TEST_DATABASE_URL
$dockerPull = 'missing'
$uvOptions = @('--locked')
if ($Offline) {
    $dockerPull = 'never'
    $uvOptions += '--offline'
}

Push-Location (Join-Path $PSScriptRoot '..')
try {
    $container = docker run --detach --rm --pull $dockerPull --publish '127.0.0.1::5432' `
        --env "POSTGRES_DB=$database" --env 'POSTGRES_USER=rental' `
        --env 'POSTGRES_PASSWORD=rental_demo' `
        --health-cmd "pg_isready -h 127.0.0.1 -U rental -d $database" `
        --health-interval 1s --health-timeout 2s --health-retries 60 $image
    if ($LASTEXITCODE -ne 0) { throw 'Could not start the temporary PostgreSQL container.' }

    $deadline = (Get-Date).AddSeconds(60)
    do {
        $health = docker inspect --format '{{.State.Health.Status}}' $container
        if ($LASTEXITCODE -ne 0) { throw 'Could not inspect the PostgreSQL container.' }
        if ($health -eq 'healthy') { break }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $deadline)
    if ($health -ne 'healthy') {
        docker logs $container
        throw 'PostgreSQL was not ready within 60 seconds.'
    }

    $endpoint = docker port $container '5432/tcp'
    if ($LASTEXITCODE -ne 0 -or $endpoint -notmatch '^127\.0\.0\.1:[0-9]+$') {
        throw 'Could not determine the mapped PostgreSQL port.'
    }
    docker exec $container psql -X -U rental -d $database -v ON_ERROR_STOP=1 -c 'SHOW server_version;'
    if ($LASTEXITCODE -ne 0) { throw 'Could not read the PostgreSQL version.' }

    $env:MIGRATIONS_TEST_DATABASE_URL = "postgresql://rental:rental_demo@$endpoint/$database"
    if ($All) {
        uv run @uvOptions --with tzdata pytest -v --cov=src --cov-report=term-missing --cov-fail-under=70
    }
    else {
        uv run @uvOptions pytest -v tests/test_migrations.py
    }
    if ($LASTEXITCODE -ne 0) { throw "pytest exited with code $LASTEXITCODE." }
}
finally {
    $env:MIGRATIONS_TEST_DATABASE_URL = $previousDsn
    Pop-Location
    if ($container) {
        docker rm --force --volumes $container | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Could not remove the temporary PostgreSQL container.' }
    }
}
