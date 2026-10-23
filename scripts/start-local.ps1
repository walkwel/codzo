param(
    [ValidateRange(1024, 65535)] [int] $Port = 8078,
    [switch] $SkipBuild
)

$ErrorActionPreference = 'Stop'
$projectDirectory = Split-Path -Parent $PSScriptRoot
$pythonExecutable = Join-Path $projectDirectory '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonExecutable)) {
    throw 'Create the virtual environment and install requirements first. See docs/deployment.md.'
}

Push-Location $projectDirectory
try {
    if (-not $SkipBuild) {
        Push-Location (Join-Path $projectDirectory 'frontend')
        try {
            if (-not (Test-Path -LiteralPath 'node_modules')) {
                & npm.cmd ci
                if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
            }
            & npm.cmd run build
            if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
        } finally { Pop-Location }
    }

    if (-not $env:CODZO_ADMIN_USERNAME) { $env:CODZO_ADMIN_USERNAME = 'admin' }
    $providedPassword = $false
    if (-not $env:CODZO_ADMIN_PASSWORD) {
        $securePassword = Read-Host 'Initial administrator password (12+ characters; existing accounts keep their password)' -AsSecureString
        $passwordPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($securePassword)
        try { $env:CODZO_ADMIN_PASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($passwordPointer) }
        finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($passwordPointer) }
        $providedPassword = $true
    }
    if ($env:CODZO_ADMIN_PASSWORD.Length -lt 12) { throw 'The initial administrator password must contain at least 12 characters.' }
    if (-not $env:CODZO_DATABASE_URL) { $env:CODZO_DATABASE_URL = 'sqlite:///./data/walkwel.db' }
    if (-not $env:CODZO_PUBLIC_ORIGIN) { $env:CODZO_PUBLIC_ORIGIN = "http://127.0.0.1:$Port" }
    if (-not $env:CODZO_COOKIE_SECURE) { $env:CODZO_COOKIE_SECURE = 'false' }

    Write-Host "Walkwel Assess: http://127.0.0.1:$Port"
    Write-Host "Administrator username: $env:CODZO_ADMIN_USERNAME"
    Write-Host 'Code evaluation uses the configured go-judge sandbox. Press Ctrl+C to stop.'
    try {
        & $pythonExecutable -m uvicorn codzo.api:app --host 127.0.0.1 --port $Port --timeout-keep-alive 60
        if ($LASTEXITCODE -ne 0) { throw 'The application server exited with an error.' }
    } finally {
        if ($providedPassword) { Remove-Item Env:CODZO_ADMIN_PASSWORD -ErrorAction SilentlyContinue }
    }
} finally { Pop-Location }
