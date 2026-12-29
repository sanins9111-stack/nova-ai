$ErrorActionPreference = "Continue"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { $Python = (Get-Command python -ErrorAction SilentlyContinue).Source }
if (-not $Python) { throw "Python not found." }

Write-Host "Python version:"
& $Python --version
Write-Host "Checking PyYAML:"
& $Python -c "import yaml; print('PyYAML', yaml.__version__)"
Write-Host "Checking Ollama API:"
try {
    $response = Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 5
    Write-Host "Ollama reachable. Models installed: $($response.models.Count)" -ForegroundColor Green
    $response.models | ForEach-Object { Write-Host " - $($_.name)" }
} catch {
    Write-Warning "Ollama not reachable at 127.0.0.1:11434. Start Ollama before running NOVA."
}
