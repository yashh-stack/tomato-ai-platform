# Daily Autonomous Build Check & Log (09:00 AM IST, 22-26 Dec 2026)
$ErrorActionPreference = "Stop"
$RepoDir = "C:\Users\yashs\.gemini\antigravity\scratch\tomato-ai-platform"
Set-Location $RepoDir

$Timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss zzz"
$LogFile = Join-Path $RepoDir "DAILY_LOG.md"

Add-Content -Path $LogFile -Value "`n## Daily Run — $Timestamp`n"

try {
    & "$RepoDir\.venv\Scripts\python.exe" -m ruff check services/ scripts/ tests/ 2>&1 | Out-String | Add-Content -Path $LogFile
    & "$RepoDir\.venv\Scripts\python.exe" -m pytest -v tests/ 2>&1 | Out-String | Add-Content -Path $LogFile
    & "$RepoDir\.venv\Scripts\python.exe" "$RepoDir\scripts\secret_scan.py" 2>&1 | Out-String | Add-Content -Path $LogFile
    Add-Content -Path $LogFile -Value "Status: PASS`n"
} catch {
    Add-Content -Path $LogFile -Value "Status: FAIL — $_`n"
    exit 1
}
