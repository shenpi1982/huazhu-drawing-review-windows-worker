param(
    [Parameter(Mandatory=$true)][string]$Site,
    [Parameter(Mandatory=$true)][string]$WorkRoot,
    [string]$Python,
    [string]$CoreConsole,
    [string]$CodexExecutable,
    [switch]$Once
)
$ErrorActionPreference = "Stop"
if (-not $Python) {
    $Python = Join-Path $PSScriptRoot "..\..\.worker-env\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $Python)) {throw "请先运行 setup.ps1，或用 -Python 指定已配好的解释器"}
}
if (-not $env:DRAWING_REVIEW_WORKER_TOKEN) { throw "请为工作机账户设置 DRAWING_REVIEW_WORKER_TOKEN" }
$workerArgs = @("-X","utf8","-B",(Join-Path $PSScriptRoot "worker.py"),"--site",$Site,"--work-root",$WorkRoot)
if ($CoreConsole) { $workerArgs += @("--console",$CoreConsole) }
if ($CodexExecutable) { $workerArgs += @("--codex",$CodexExecutable) }
if ($Once) { $workerArgs += "--once" }
& $Python @workerArgs
exit $LASTEXITCODE
