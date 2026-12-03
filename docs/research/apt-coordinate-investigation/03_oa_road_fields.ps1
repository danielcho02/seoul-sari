$scriptPath = Join-Path $PSScriptRoot 'investigation_inputs.py'
$backend = Join-Path $PSScriptRoot '../../../backend'
$originalPythonPath = $env:PYTHONPATH

Push-Location -LiteralPath $backend -ErrorAction Stop
try {
    $env:PYTHONPATH = (Get-Location).Path
    uv run --locked --no-sync python $scriptPath
    if ($LASTEXITCODE -ne 0) { throw "OA diagnostic failed ($LASTEXITCODE)" }
} finally {
    $env:PYTHONPATH = $originalPythonPath
    Pop-Location
}
