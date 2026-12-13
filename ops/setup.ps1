# One step from a clone to a running InReach, on Windows PowerShell.
# Kept to ASCII: Windows PowerShell 5.1 reads a script without a BOM in the
# ANSI code page, so a typographic dash prints as mojibake.
#
#
#     powershell -ExecutionPolicy Bypass -File ops\setup.ps1
#     powershell -ExecutionPolicy Bypass -File ops\setup.ps1 -LocalModel
#     powershell -ExecutionPolicy Bypass -File ops\setup.ps1 -EnvOnly
#
# The same three steps as ops/setup.sh, which explains them: write .env from
# .env.example with fresh TICK_TOKEN, POSTGRES_PASSWORD and MAILBOX_KEY if it
# does not exist (an existing .env is never touched), then docker compose up.
# Nothing here sends mail, crawls a site or turns on SEND_ENABLED.
param(
    [switch]$LocalModel,
    [switch]$EnvOnly
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function New-RandomBytes([int]$count) {
    $bytes = New-Object byte[] $count
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return ,$bytes
}
function New-Token([int]$count) {
    ([Convert]::ToBase64String((New-RandomBytes $count))).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}
function New-Key { [Convert]::ToBase64String((New-RandomBytes 32)) }

$envPath = Join-Path $root '.env'
if (Test-Path $envPath) {
    Write-Host '- .env exists - leaving it as it is'
} else {
    $values = @{
        'TICK_TOKEN'        = New-Token 32
        'POSTGRES_PASSWORD' = New-Token 24
        'MAILBOX_KEY'       = New-Key
    }
    $lines = Get-Content (Join-Path $root '.env.example') -Encoding UTF8 | ForEach-Object {
        $key = ($_ -split '=', 2)[0]
        if ($values.ContainsKey($key) -and $_ -eq "$key=") { "$key=$($values[$key])" } else { $_ }
    }
    # UTF-8 without a BOM: compose reads the first key wrong with one.
    [System.IO.File]::WriteAllLines($envPath, [string[]]$lines, (New-Object System.Text.UTF8Encoding $false))
    Write-Host '- wrote .env with fresh TICK_TOKEN, POSTGRES_PASSWORD and MAILBOX_KEY'
}

if ($EnvOnly) { exit 0 }

docker compose version *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Error 'Docker with Compose v2 is needed: https://docs.docker.com/get-docker/'
}

if ($LocalModel) {
    Write-Host '- starting with the local model (first run pulls it; this takes a while)'
    $env:COMPOSE_PROVIDER = 'ollama'
    $env:REPLY_CLASSIFIER = 'ollama'
    docker compose --profile local-model up --build
} else {
    docker compose up --build
}
