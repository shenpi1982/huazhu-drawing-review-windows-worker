$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$prefix = $root + [IO.Path]::DirectorySeparatorChar
$count = 0
foreach ($entry in [IO.File]::ReadAllLines((Join-Path $root "SHA256SUMS"), [Text.Encoding]::UTF8)) {
    if ($entry -notmatch '^([0-9a-f]{64})  (.+)$') { throw "校验清单格式错误" }
    $expected, $relative = $Matches[1], $Matches[2]
    $full = [IO.Path]::GetFullPath((Join-Path $root $relative))
    if (-not $full.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) { throw "校验清单路径无效" }
    if ((Get-FileHash -LiteralPath $full -Algorithm SHA256).Hash -ne $expected) { throw "文件校验失败 $relative" }
    $count++
}
if ($count -lt 1) { throw "校验清单为空" }
Write-Output "通过 $count 个文件的 SHA-256 校验"
