param(
    [string]$Profile = "dump-truck-agent"
)

$ErrorActionPreference = "Stop"
$HermesBin = Join-Path $env:LOCALAPPDATA "hermes\bin"
if (Test-Path $HermesBin) {
    $env:Path = "$HermesBin;$env:Path"
}

$JobsJsonPath = Join-Path $env:LOCALAPPDATA "hermes\profiles\$Profile\cron\jobs.json"
if (-not (Test-Path $JobsJsonPath)) {
    Write-Host "No cron jobs file found for profile '$Profile'." -ForegroundColor Yellow
    exit 0
}

$Parsed = Get-Content -Path $JobsJsonPath -Raw -Encoding UTF8 | ConvertFrom-Json
$TargetNames = @(
    "dumptruck-autopilot",
    "dumptruck-inbox-watch",
    "dumptruck-health-watchdog",
    "dumptruck-daily-learning"
)

foreach ($j in ($Parsed.jobs)) {
    if ($TargetNames -contains $j.name) {
        Write-Host "Removing $($j.name) ($($j.id))..." -ForegroundColor Cyan
        & hermes -p $Profile cron remove $j.id
    }
}

Write-Host "Remaining crons for '$Profile':" -ForegroundColor Cyan
& hermes -p $Profile cron list
