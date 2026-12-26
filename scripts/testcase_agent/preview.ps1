param([string]$Python = 'E:\miniforge3\envs\soar_sdlc_py311\python.exe')
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$oldFlag = $env:VITE_TEST_AGENT
$running = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port
if ($running -contains 8011 -or $running -contains 5174) { throw 'Preview port already occupied' }
if ($running -notcontains 8000) { throw 'Start SDLC API on port 8000 first' }
Push-Location "$root\frontend"
try {
    $env:VITE_TEST_AGENT = '1'
    node node_modules/vite/bin/vite.js build --outDir node_modules/.agent-check --logLevel error
    if ($LASTEXITCODE) { throw 'Preview build failed' }
    $api = Start-Process -WindowStyle Hidden -PassThru -WorkingDirectory "$root\backend" -FilePath $Python -ArgumentList '-X utf8 -m uvicorn app.agent_api:app --host 127.0.0.1 --port 8011'
    $web = Start-Process -WindowStyle Hidden -PassThru -WorkingDirectory "$root\frontend" -FilePath 'node.exe' -ArgumentList 'node_modules/vite/bin/vite.js preview --host 127.0.0.1 --port 5174 --strictPort --outDir node_modules/.agent-check'
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 1
        if ($api.HasExited -or $web.HasExited) { throw 'Preview process exited' }
        try {
            $response = Invoke-WebRequest 'http://127.0.0.1:5174/api/v1/automation/projects/1' -UseBasicParsing -TimeoutSec 2
        } catch {
            if ($_.Exception.Response.StatusCode -eq 401) {
                Write-Output "http://127.0.0.1:5174/  web PID $($web.Id)  API PID $($api.Id)"
                return
            }
        }
    }
    throw 'Preview health check failed'
} catch {
    foreach ($process in @($web,$api)) {
        if ($process -and !$process.HasExited) { Stop-Process -InputObject $process }
    }
    throw
} finally {
    $env:VITE_TEST_AGENT = $oldFlag
    Pop-Location
}
