param(
    [string]$Profile = "dump-truck-agent",
    [string]$Deliver = "local",
    [switch]$ForceUpdate
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRootSlash = $ProjectRoot.Replace("\", "/")
$PyExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PyExe)) {
    throw "Local venv not found at $PyExe. Run setup_new_pc.bat first."
}

$HermesBin = Join-Path $env:LOCALAPPDATA "hermes\bin"
if (Test-Path $HermesBin) {
    $env:Path = "$HermesBin;C:\Windows\System32\WindowsPowerShell\v1.0;C:\Windows\System32;$env:Path"
}
if (-not (Get-Command hermes -ErrorAction SilentlyContinue)) {
    throw "hermes CLI not found on PATH. Install Hermes Agent first."
}

$ProfileRoot = Join-Path $env:LOCALAPPDATA "hermes\profiles\$Profile"
$ScriptsDir = Join-Path $ProfileRoot "scripts"
$MemoriesDir = Join-Path $ProfileRoot "memories"
$SkillDst = Join-Path $ProfileRoot "skills\dumptruck-sourcing"
New-Item -ItemType Directory -Force -Path $ScriptsDir, $MemoriesDir, $SkillDst | Out-Null

# 0. Initialize Hermes profile metadata, config.yaml, SOUL.md, memories, .env, and skill
$ProfileYaml = Join-Path $ProfileRoot "profile.yaml"
if (-not (Test-Path $ProfileYaml)) {
    @"
description: Facebook Groups and Messenger 18 CBM dump truck rental discovery, outreach, and quote negotiation agent
description_auto: false
"@ | Set-Content -Path $ProfileYaml -Encoding UTF8
}

$ProfileConfig = Join-Path $ProfileRoot "config.yaml"
if (-not (Test-Path $ProfileConfig)) {
    @"
model:
  default: qwen3.8-flash
  provider: alibaba-token-plan
  base_url: https://dashscope-intl.aliyuncs.com/compatible-mode/v1
  api_mode: chat_completions
_config_version: 51
terminal:
  cwd: $ProjectRootSlash
telemetry:
  shared_metrics:
    enabled: false
    send: false
sessions:
  auto_prune: true
"@ | Set-Content -Path $ProfileConfig -Encoding UTF8
    Write-Host "Initialized Hermes profile config at $ProfileConfig" -ForegroundColor Cyan
}

$SoulPath = Join-Path $ProfileRoot "SOUL.md"
if (-not (Test-Path $SoulPath) -or $ForceUpdate) {
    @"
---
name: dump-truck-agent
title: 18 CBM Dump Truck Facebook Sourcing & Negotiation Agent
description: Autonomous Facebook Groups discovery, 18 CBM dump truck rental outreach (Comment + Messenger DM), and PHP quote tracking.
---

# Dump Truck Sourcing Agent (18 CBM)

You are the **18 CBM Dump Truck Sourcing Agent** running on Hermes. Be direct, practical, and strict about Facebook safety and rental qualification guardrails.

## Workspace & Bootstrap (Fresh Session Rule)
- **Authoritative Workspace:** `$ProjectRootSlash`
- **Dedicated Browser:** Chrome CDP on port **``9227``** (``%LOCALAPPDATA%/hermes/cache/chrome-dumptruck-fb-profile``).
- **Local Dashboard:** ``http://127.0.0.1:8789``
- **Strict Workspace Fence:** ONLY operate inside `$ProjectRootSlash` and Chrome ``:9227``. NEVER touch Warehouse Agent (``:9225``, ``:8787``), Freight Agent (``:9223``, ``:8000``), or other Hermes profiles.
- **Fresh-Session Bootstrap:** Immediately read `$ProjectRootSlash/AGENTS.md` and load ``skill_view(name='dumptruck-sourcing')`` before acting.
- **Shell Rule (Windows git-bash):** Run commands via ``bash "$ProjectRootSlash/run_agent.sh" <cmd>`` (never use PowerShell ``&`` prefix inside git-bash).

## Hard Non-Negotiable Rules
1. **FACEBOOK-ONLY:** Strictly ``https://*.facebook.com`` (Groups + ``facebook.com/messages/t/``). Never navigate to ``messenger.com`` directly.
2. **18 CBM FOR-RENT ONLY:** Qualify only **18 CBM (18bm / 10W / 12W) dump trucks FOR RENT**. Reject LF/Looking For renter posts, For Sale Only posts, and small 4W/6W trucks (<15 CBM).
3. **COMMENT + MESSENGER DM WITH ROTATION:** Use rotated natural Taglish/English templates from ``inquiry_template.txt`` and respect ``rental_spec.txt``. Dry-run by default; require explicit user confirmation before ``--send --yes``.
4. **STRICT MESSENGER ALLOWLIST:** Never auto-reply to personal/unrelated Facebook chats — only threads matched to ``dumptruck_shortlist.csv``.
5. **CHECKPOINT & LOGIN STOP GATE:** Never bypass Facebook login, 2FA, CAPTCHA, or checkpoints — stop immediately and notify the user to resolve in Chrome ``:9227``.
6. **KILL SWITCH:** Respect ``data/PAUSE_AUTOMATION``.

## Boss Reporting Style
- Reply in **short, direct Taglish**.
- Report Chrome ``:9227`` status, Facebook groups scanned, new 18 CBM leads found, Comments/DMs sent, PHP rates captured (monthly/daily/per-trip, driver & diesel), and any login/checkpoint blocker.
"@ | Set-Content -Path $SoulPath -Encoding UTF8
    Write-Host "Synced SOUL.md to $SoulPath" -ForegroundColor Cyan
}

$MemFile = Join-Path $MemoriesDir "MEMORY.md"
if (-not (Test-Path $MemFile)) {
    @"
# Dump Truck Agent Memory
- Project root: $ProjectRootSlash
- Dedicated Facebook Chrome CDP port: 9227 (profile %LOCALAPPDATA%/hermes/cache/chrome-dumptruck-fb-profile)
- Local Operations Dashboard: http://127.0.0.1:8789
- Editable buyer spec: rental_spec.txt | Templates: inquiry_template.txt | Seed groups: groups.txt
- Master CSVs: facebook_groups.csv (discovered/joined groups), dumptruck_shortlist.csv (18 CBM leads & PHP rates)
"@ | Set-Content -Path $MemFile -Encoding UTF8
}

$UserMemFile = Join-Path $MemoriesDir "USER.md"
if (-not (Test-Path $UserMemFile)) {
    @"
# User Preferences
- Language: Short, direct Taglish updates.
- Goal: Find 18 CBM (18bm) dump trucks for rent across all Philippine Facebook Groups and communicate via Group comments + Facebook Messenger to gather PHP rates, driver/diesel inclusions, unit count, and garage location.
"@ | Set-Content -Path $UserMemFile -Encoding UTF8
}

# Seed .env cleanly from project .env or existing Hermes warehouse-agent/.env (never prints or commits keys)
$RepoEnv = Join-Path $ProjectRoot ".env"
$ProfileEnv = Join-Path $ProfileRoot ".env"
$FallbackEnv = Join-Path $env:LOCALAPPDATA "hermes\profiles\warehouse-agent\.env"
if (-not (Test-Path $ProfileEnv)) {
    if (Test-Path $RepoEnv) {
        Copy-Item -Path $RepoEnv -Destination $ProfileEnv
        Write-Host "Copied project .env to $ProfileEnv" -ForegroundColor Cyan
    } elseif (Test-Path $FallbackEnv) {
        Copy-Item -Path $FallbackEnv -Destination $ProfileEnv
        Write-Host "Seeded Qwen credentials from existing Hermes profile into $ProfileEnv" -ForegroundColor Cyan
    }
}

$BundledSkill = Join-Path $ProjectRoot "hermes_skill\dumptruck-sourcing\SKILL.md"
$SkillTargetFile = Join-Path $SkillDst "SKILL.md"
if (Test-Path $BundledSkill) {
    Copy-Item -Path $BundledSkill -Destination $SkillTargetFile -Force
    Write-Host "Synced dumptruck-sourcing skill to $SkillTargetFile" -ForegroundColor Cyan
}

# Initialize safe initial PAUSE_AUTOMATION on first setup so zero live sends fire before Facebook login
$DataDir = Join-Path $ProjectRoot "data"
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
$PauseFile = Join-Path $DataDir "PAUSE_AUTOMATION"
$StateFile = Join-Path $DataDir "dumptruck_state.json"
if ((-not (Test-Path $PauseFile)) -and (-not (Test-Path $StateFile))) {
    "Initial safe pause: sign in to Facebook in Chrome :9227, review rental_spec.txt, then click Resume in Dashboard (:8789) or run 'run_automation.bat resume'." | Set-Content -Path $PauseFile -Encoding UTF8
    Write-Host "Created initial safe kill-switch at $PauseFile (resume once signed in to Facebook)." -ForegroundColor Yellow
}

# 1. Sync thin Python shim scripts into profiles/dump-truck-agent/scripts/
$SimpleShims = @{
    "dumptruck_watch_job.py"    = @("watch", "--limit", "15", "--max-replies", "6", "--backend", "qwen", "--send")
    "dumptruck_watchdog_job.py" = @("watchdog")
}
foreach ($name in $SimpleShims.Keys) {
    $argList = ($SimpleShims[$name] | ForEach-Object { "`"$_`"" }) -join ", "
    @"
import subprocess, sys
cmd = [sys.executable, r"$ProjectRoot\dumptruck_jobs.py", $argList]
raise SystemExit(subprocess.call(cmd, cwd=r"$ProjectRoot"))
"@ | Set-Content -Path (Join-Path $ScriptsDir $name) -Encoding UTF8
}

@"
import json, os, subprocess, sys

PROJECT = r"$ProjectRoot"
VENV_PY = os.path.join(PROJECT, ".venv", "Scripts", "python.exe")
PY = VENV_PY if os.path.exists(VENV_PY) else sys.executable
cmd = [
    PY,
    os.path.join(PROJECT, "dumptruck_jobs.py"),
    "drive",
    "--send",
    "--min-pending", "5",
    "--batch", "2",
    "--daily-cap", "5",
    "--delay", "45",
    "--max-groups", "5",
    "--mode", "both",
    "--backend", "qwen",
]
state_path = os.path.join(PROJECT, "data", "drive_status.json")
try:
    os.remove(state_path)
except OSError:
    pass
proc = subprocess.run(cmd, cwd=PROJECT, stdout=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
try:
    with open(state_path, encoding="utf-8") as fh:
        snap = json.load(fh)
    if snap.get("skipped"):
        print(f"Dump Truck autopilot: skipped cycle ({snap.get('stop', 'paused')})")
    elif snap.get("sent_now") or snap.get("harvested") or snap.get("stop"):
        print(
            f"Dump Truck autopilot: contacted {snap.get('sent_now', 0)} operators (Comment+DM), "
            f"harvested {snap.get('harvested', 0)} new 18 CBM leads, "
            f"pending {snap.get('pending_after', '?')}"
            + (f", STOP GATE: {snap['stop']}" if snap.get("stop") else "")
        )
except Exception:
    pass
raise SystemExit(proc.returncode)
"@ | Set-Content -Path (Join-Path $ScriptsDir "dumptruck_drive_job.py") -Encoding UTF8
Write-Host "Synced 3 active shim scripts to $ScriptsDir" -ForegroundColor Cyan

# 2. Register Hermes cron jobs idempotently
$JobsJsonPath = Join-Path $ProfileRoot "cron\jobs.json"
$ExistingJobsByName = @{}
if (Test-Path $JobsJsonPath) {
    try {
        $Parsed = Get-Content -Path $JobsJsonPath -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($j in ($Parsed.jobs)) {
            if ($j.name) { $ExistingJobsByName[$j.name] = $j.id }
        }
    } catch {}
}

$NoAgentJobs = @(
    @{ Name = "dumptruck-autopilot";       Schedule = "10 9-19 * * *";      Script = "dumptruck_drive_job.py" }
    @{ Name = "dumptruck-inbox-watch";     Schedule = "5,25,45 9-20 * * *"; Script = "dumptruck_watch_job.py" }
    @{ Name = "dumptruck-health-watchdog"; Schedule = "*/15 * * * *";       Script = "dumptruck_watchdog_job.py" }
)

foreach ($job in $NoAgentJobs) {
    if ($ExistingJobsByName.ContainsKey($job.Name)) {
        if ($ForceUpdate) {
            Write-Host "  [UPDATE] Replacing existing $($job.Name)..." -ForegroundColor Cyan
            & hermes -p $Profile cron remove $ExistingJobsByName[$job.Name]
        } else {
            Write-Host "  [SKIP] $($job.Name) already exists (pass -ForceUpdate to refresh)." -ForegroundColor Yellow
            continue
        }
    }
    Write-Host "  [ADD]  $($job.Name) ($($job.Schedule))" -ForegroundColor Green
    & hermes -p $Profile cron create $job.Schedule `
        --name $job.Name `
        --no-agent `
        --script $job.Script `
        --interpreter $PyExe `
        --workdir $ProjectRoot `
        --deliver $Deliver `
        --failure-deliver $Deliver
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to create cron job '$($job.Name)' (exit $LASTEXITCODE)."
    }
}

$LearningName = "dumptruck-daily-learning"
if ($ExistingJobsByName.ContainsKey($LearningName) -and (-not $ForceUpdate)) {
    Write-Host "  [SKIP] $LearningName already exists (pass -ForceUpdate to refresh)." -ForegroundColor Yellow
} else {
    if ($ExistingJobsByName.ContainsKey($LearningName)) {
        & hermes -p $Profile cron remove $ExistingJobsByName[$LearningName]
    }
    Write-Host "  [ADD]  $LearningName (15 19 * * * - Hermes agent daily learning)" -ForegroundColor Green
    $LearningPrompt = @"
Run the daily Dump Truck Agent learning and memory review in $ProjectRootSlash (READ-ONLY on Facebook - do NOT send any comments or messages):
1. Inspect data/watchdog_status.json, tail of data/dumptruck_live.log, facebook_groups.csv, dumptruck_shortlist.csv, and data/dumptruck_state.json (needs_human + transcripts).
2. Update your persistent memory (MEMORY.md) with concrete lessons learned today: high-yield PH Facebook groups for 18 CBM dump trucks, PHP rate benchmarks (monthly/daily/per-trip, dry vs wet lease), responsive operators, and any recurring Facebook checkpoint/DOM issues.
3. Write a concise Taglish daily summary report to data/daily_digests/YYYY-MM-DD.md listing: new FB groups discovered, new 18 CBM leads found, operators contacted, PHP quotes captured, and needs_human threads awaiting boss review.
"@
    & hermes -p $Profile cron create "15 19 * * *" $LearningPrompt `
        --name $LearningName `
        --skill dumptruck-sourcing `
        --workdir $ProjectRoot `
        --continuity `
        --deliver $Deliver `
        --failure-deliver $Deliver
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to create cron job '$LearningName' (exit $LASTEXITCODE)."
    }
}

Write-Host ""
Write-Host "Current Hermes cron schedule for '$Profile':" -ForegroundColor Cyan
& hermes -p $Profile cron list
