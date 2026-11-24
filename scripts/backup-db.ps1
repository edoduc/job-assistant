# Sauvegarde binaire PostgreSQL, compatible Windows PowerShell 5.1 et PowerShell 7.
# Ne passe pas par la redirection stdout (qui peut corrompre un dump binaire).
param([string]$OutputDirectory = ".\backups")
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$containerFile = "/tmp/jobassistant-$stamp.dump"
$localFile = Join-Path $OutputDirectory "jobassistant-$stamp.dump"

docker compose exec -T db pg_dump -U jobassistant -d jobassistant -Fc -f $containerFile
if ($LASTEXITCODE -ne 0) { throw "pg_dump a échoué ($LASTEXITCODE)" }
docker compose cp "db:$containerFile" $localFile
if ($LASTEXITCODE -ne 0) { throw "Copie du dump impossible ($LASTEXITCODE)" }
docker compose exec -T db rm -f $containerFile
Write-Host "Sauvegarde PostgreSQL créée : $localFile"
