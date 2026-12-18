# Windows: deploy from your PC in one line.
#   powershell -File scripts\deploy.ps1 -Branch main
param(
  [string]$Branch = "main",
  [string]$Key = "$HOME\Downloads\ssh-key-2026-05-26.key",
  [string]$HostName = $env:BOT_SERVER   # e.g. ubuntu@<server-ip>; set once: setx BOT_SERVER "ubuntu@..."
)
if (-not $HostName) { Write-Error "Set BOT_SERVER (ubuntu@<server-ip>) or pass -HostName"; exit 1 }
ssh -i $Key $HostName "bash ~/calorie-tracker/scripts/deploy.sh $Branch"
