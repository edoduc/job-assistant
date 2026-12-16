# Requires PowerShell 5.1+; run from the dedicated demo worktree.
[CmdletBinding()]
param([switch]$RefreshDocuments)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    $branch = git branch --show-current
    if ($LASTEXITCODE -ne 0 -or $branch -ne 'demo') {
        throw 'Run this script from the dedicated demo branch/worktree.'
    }
    $runtime = Join-Path $PSScriptRoot 'runtime'
    $config = Join-Path $runtime 'config'
    $fixtures = Join-Path $PSScriptRoot 'fixtures/config'
    if (-not (Test-Path $config)) {
        New-Item -ItemType Directory -Path $config -Force | Out-Null
        Copy-Item (Join-Path $fixtures '*') $config -Recurse
    } else {
        # Never overwrite existing demo settings on repeat runs.
        foreach ($file in Get-ChildItem $fixtures -File -Recurse) {
            $relative = $file.FullName.Substring($fixtures.Length).TrimStart([char[]]'\/')
            $target = Join-Path $config $relative
            if (-not (Test-Path $target)) {
                New-Item -ItemType Directory -Path (Split-Path -Parent $target) -Force | Out-Null
                Copy-Item $file.FullName $target
            }
        }
    }
    if ($RefreshDocuments) {
        # Explicit refresh only: never copy from main or touch the selected models.
        $personal = Join-Path $config 'personal.yaml'
        $contents = Get-Content -LiteralPath $personal -Raw -Encoding UTF8
        if ($contents -notmatch '(?m)^name:[ \t]*Camille Martin[ \t]*\r?$' -or
            $contents -notmatch '(?m)^[ \t]+email:[ \t]*camille\.martin@example\.com[ \t]*\r?$') {
            throw 'Refusing document refresh: the runtime identity is not the expected demo fixture.'
        }
        foreach ($relative in @('personal.yaml', 'cv_examples/cv_generaliste_fr.tex',
                                'cv_examples/cv_generaliste_en.tex')) {
            Copy-Item -LiteralPath (Join-Path $fixtures $relative) `
                -Destination (Join-Path $config $relative) -Force
        }
        Write-Host 'Demo contacts and reference CVs refreshed. LLM settings unchanged.'
    }
    New-Item -ItemType Directory -Path (Join-Path $runtime 'data/cv-jobs') -Force | Out-Null
    $envPath = Join-Path $root '.env.demo'
    if (-not (Test-Path $envPath)) {
        $password = [Guid]::NewGuid().ToString('N') + [Guid]::NewGuid().ToString('N')
        @(
            "DEMO_POSTGRES_PASSWORD=$password"
            'DEMO_OPENAI_API_KEY='
            'DEMO_HF_TOKEN='
        ) | Set-Content -Path $envPath -Encoding ascii
    }
    Write-Host 'Demo config ready. No personal config/ or data/ files were modified.'
    Write-Host 'Use .env.demo and compose.demo.yaml exclusively for the demo.'
} finally {
    Pop-Location
}
