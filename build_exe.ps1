param(
    [switch]$OneFile
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    throw "Virtual environment Python not found at $Py"
}

Write-Host "[1/4] Checking PyInstaller..." -ForegroundColor Cyan
& $Py -m PyInstaller --version

$DistRoot = Join-Path $Root "dist"
$PortableDir = Join-Path $DistRoot "DumpTruckAgent-Portable"
if (Test-Path $PortableDir) {
    Remove-Item -Recurse -Force $PortableDir
}

$ModeFlag = if ($OneFile) { "--onefile" } else { "--onedir" }

Write-Host "[2/4] Compiling DumpTruckAgent.exe ($ModeFlag)..." -ForegroundColor Cyan
& $Py -m PyInstaller `
    --noconfirm `
    --clean `
    $ModeFlag `
    --console `
    --name "DumpTruckAgent" `
    --add-data "ui;ui" `
    --add-data "rental_spec.txt;defaults" `
    --add-data "inquiry_template.txt;defaults" `
    --add-data "groups.txt;defaults" `
    --add-data ".env.example;defaults" `
    --add-data "docs/learned_playbook.md;defaults/docs" `
    --add-data "docs/Qwen Outreach Instructions.md;defaults/docs" `
    --hidden-import "websockets" `
    --hidden-import "websockets.legacy" `
    --hidden-import "websockets.legacy.client" `
    --hidden-import "websockets.asyncio" `
    --hidden-import "websockets.asyncio.client" `
    --hidden-import "dumptruck_hub_client" `
    dumptruck_app.py

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed with exit code $LASTEXITCODE"
}

Write-Host "[3/4] Assembling clean portable folder at $PortableDir..." -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path $PortableDir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $PortableDir "docs") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $PortableDir "data") | Out-Null

if ($OneFile) {
    Copy-Item (Join-Path $DistRoot "DumpTruckAgent.exe") $PortableDir
} else {
    Copy-Item -Recurse (Join-Path $DistRoot "DumpTruckAgent\*") $PortableDir
}

# Editable starter files right beside DumpTruckAgent.exe (NEVER bundles personal .env secrets!)
Copy-Item (Join-Path $Root "rental_spec.txt") $PortableDir
Copy-Item (Join-Path $Root "inquiry_template.txt") $PortableDir
Copy-Item (Join-Path $Root "groups.txt") $PortableDir
Copy-Item (Join-Path $Root ".env.example") $PortableDir
Copy-Item (Join-Path $Root "docs\learned_playbook.md") (Join-Path $PortableDir "docs\learned_playbook.md")
Copy-Item (Join-Path $Root "docs\Qwen Outreach Instructions.md") (Join-Path $PortableDir "docs\Qwen Outreach Instructions.md")

# Clean header-only CSVs so the other PC starts fresh
"Rank,Operator_Name,Group_Name,Group_URL,Post_URL,Author_Profile_URL,Messenger_Thread_ID,Truck_Capacity_CBM,Truck_Type,Unit_Count,Location,Rate_PHP_Per_Month,Rate_PHP_Per_Day,Rate_PHP_Per_Trip,Rate_PHP_Per_CBM,Driver_Included,Fuel_Included,Availability,Phone_Number,Outreach_Status,Comment_Status,DM_Status,Date_Found,Date_Contacted,Post_Snippet,Notes" | Set-Content -Encoding UTF8 (Join-Path $PortableDir "dumptruck_shortlist.csv")
"Group_ID,Group_Name,Group_URL,Source,Member_Count,Privacy,Status,Last_Scanned,Matching_Posts_Found,Notes" | Set-Content -Encoding UTF8 (Join-Path $PortableDir "facebook_groups.csv")

$QuickStart = @"
============================================================
  Dump Truck Agent — Portable Windows App (No Python / No Hermes Needed)
============================================================

SETUP ON A NEW PC (takes 1 minute):
1. Make sure Google Chrome is installed.
2. Copy '.env.example' to '.env' in this folder and paste your Qwen API key:
      ALIBABA_TOKEN_PLAN_API_KEY=your-key-here
      ALIBABA_TOKEN_PLAN_BASE_URL=https://dashscope-intl.aliyuncs.com/compatible-mode/v1
      DUMPTRUCK_QWEN_MODEL=qwen3.8-flash
3. Double-click 'DumpTruckAgent.exe'.
   - Dedicated Facebook Chrome (:9227) will open automatically.
   - Sign in to your Facebook account once in that Chrome window.
   - The Dashboard opens automatically at http://127.0.0.1:8789.
4. Keep the DumpTruckAgent.exe console window open so the built-in
   Safe High-Volume Continuous Loop runs automatically:
   - Unlimited Search   : Continuously scans PH FB Groups, FB Pages & FB Marketplace
   - Paced Cold DMs     : 20/day default (set DUMPTRUCK_DAILY_CAP=0 in .env for unlimited)
   - Human Pacing       : 8 AM - 9 PM Manila, ~90-150s delay + 12 min break every 4 DMs
   - Unlimited Replies  : Checks Messenger inbox every 2 cycles & negotiates <= PHP 15,000

OPTIONAL ONLINE RAILWAY DASHBOARD & CLOUD DATABASE SYNC:
Add these 3 lines to '.env' so all PCs sync leads, groups, live status & errors
automatically to your hosted Railway Control Tower (and never double-DM):
      DUMPTRUCK_HUB_URL=https://your-app.up.railway.app
      DUMPTRUCK_HUB_TOKEN=your-hub-api-token
      DUMPTRUCK_WORKER_NAME=PC-1

EDITABLE FILES IN THIS FOLDER:
- rental_spec.txt        : Truck specs (10W >= 18 CBM, no wing type, <= PHP 15,000)
- inquiry_template.txt   : Taglish Facebook comment & Messenger DM templates
- groups.txt             : Seed Facebook Group URLs & search queries
- dumptruck_shortlist.csv: All found operators & extracted PHP quotes
- facebook_groups.csv    : Discovered PH dump truck Facebook groups
"@
$QuickStart | Set-Content -Encoding UTF8 (Join-Path $PortableDir "README_PORTABLE.txt")

Write-Host "[4/4] Creating ready-to-share ZIP archive..." -ForegroundColor Cyan
$ZipPath = Join-Path $DistRoot "DumpTruckAgent-Portable.zip"
if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
Compress-Archive -Path (Join-Path $PortableDir "*") -DestinationPath $ZipPath

Write-Host ""
Write-Host "[DONE] Portable folder : $PortableDir" -ForegroundColor Green
Write-Host "[DONE] Shareable ZIP   : $ZipPath" -ForegroundColor Green
