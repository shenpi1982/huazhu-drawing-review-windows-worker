param([string]$Python = "python")
$ErrorActionPreference = "Stop"
$packageRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$wheelDir = Join-Path $packageRoot "wheelhouse"
$lockFile = Join-Path $packageRoot "requirements-win-py312.lock"
if (-not (Test-Path -LiteralPath $lockFile) -or -not (Test-Path -LiteralPath $wheelDir)) { throw "请从完整 Windows 上线包解压后运行" }
& $Python -c "import sys,struct; sys.exit(0 if sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8 else 1)"
if ($LASTEXITCODE) {throw "离线依赖适用于 Windows x64 Python 3.12"}
$envDir = Join-Path $packageRoot ".worker-env"
if (-not (Test-Path -LiteralPath (Join-Path $envDir "Scripts\python.exe"))) {
    & $Python -m venv $envDir
    if ($LASTEXITCODE) {throw "工作机专用 Python 环境创建失败"}
}
$taskPython = Join-Path $envDir "Scripts\python.exe"
& $taskPython -m pip --disable-pip-version-check install --no-index --find-links $wheelDir -r $lockFile
if ($LASTEXITCODE) {throw "离线依赖安装失败"}
& $taskPython -X utf8 -B (Join-Path $PSScriptRoot "worker.py") --help
if ($LASTEXITCODE) {throw "工作机入口自检失败"}
Write-Output "工作机专用解释器已就绪 $taskPython"
