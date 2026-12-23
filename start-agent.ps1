param(
    [ValidateRange(1024, 65535)][int]$Port = 8767,
    [string]$Model = 'my-local-assistant',
    [string]$EmbeddingModel = 'qwen3-embedding:0.6b',
    [switch]$Prepare
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$agentPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$agentOllama = (Get-Command ollama -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source

function Invoke-AgentExecutable {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$([IO.Path]::GetFileName($Executable)) failed with exit code $LASTEXITCODE." }
}

if (-not (Test-Path -LiteralPath $agentPython)) {
    if (-not $Prepare) { throw 'Run start-agent.cmd -Prepare to set up the local environment first.' }
    $systemPython = (Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    Invoke-AgentExecutable $systemPython @('-m', 'venv', '.venv')
}
if ($Prepare) {
    Invoke-AgentExecutable $agentPython @('-m', 'pip', 'install', '-r', 'requirements.txt')
}
Invoke-AgentExecutable $agentPython @('-B', '-c', 'import docx, pypdf')

$ollamaOnline = $false
try {
    $null = Invoke-RestMethod 'http://127.0.0.1:11434/api/version' -TimeoutSec 2
    $ollamaOnline = $true
} catch {
    Start-Process -FilePath $agentOllama -ArgumentList 'serve' -WindowStyle Hidden
    for ($attempt = 0; $attempt -lt 15 -and -not $ollamaOnline; $attempt++) {
        Start-Sleep -Milliseconds 600
        try {
            $null = Invoke-RestMethod 'http://127.0.0.1:11434/api/version' -TimeoutSec 2
            $ollamaOnline = $true
        } catch { continue }
    }
}
if (-not $ollamaOnline) { throw 'Start Ollama and confirm http://127.0.0.1:11434/api/version is reachable.' }

$installedModels = (Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 5).models
$installedNames = @($installedModels | ForEach-Object { $_.name })
if ($EmbeddingModel -notin $installedNames) {
    if (-not $Prepare) { throw "Missing local embedding model. Run: ollama pull $EmbeddingModel" }
    Invoke-AgentExecutable $agentOllama @('pull', $EmbeddingModel)
}
if ($Prepare -and $installedNames -notcontains 'qwen3.5:4b' -and $installedNames -notcontains 'my-local-assistant:latest') {
    Invoke-AgentExecutable $agentOllama @('pull', 'qwen3.5:4b')
}

try {
    $running = Invoke-WebRequest "http://127.0.0.1:$Port/personal.js" -UseBasicParsing -TimeoutSec 2
    if ($running.StatusCode -eq 200) {
        Write-Output "Local assistant is already running at http://127.0.0.1:$Port/"
        return
    }
} catch { }
Invoke-AgentExecutable $agentPython @('-B', '-X', 'utf8', 'web_chat.py', '--port', $Port, '--model', $Model,
    '--embedding-model', $EmbeddingModel)
