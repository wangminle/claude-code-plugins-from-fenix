# fenix-selected-skills.ps1 — 自选 Claude Skills 名单管理（Windows PowerShell 5.1+）
#
# 与 fenix-selected-skills.sh 功能对齐。在 macOS / Linux 上运行时会自动转交给 fenix-selected-skills.sh。
#
# 用法：powershell -NoProfile -ExecutionPolicy Bypass -File .\fenix-selected-skills.ps1 <命令> [参数...]
#   list / render / refresh / sync / install / update / status / check / add / remove / env / help
#
# 依赖：Git for Windows（git）；curl.exe 可选（Win10+ 自带），否则用 .NET 下载。
# 安装目录：--target user（默认 ~/.claude/skills）、project（当前目录\.claude\skills）或任意目录。
# 状态文件：<目标目录>\.skills-manager.json。

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
try { $OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}
# 仓库私有或不存在时禁止 git 在终端等待账号密码（脚本场景直接失败而不是卡住）。
$env:GIT_TERMINAL_PROMPT = '0'

$ScriptDir = $PSScriptRoot
$DataFile = [IO.Path]::Combine($ScriptDir, 'fenix-selected-skills.json')
$MdFile = [IO.Path]::Combine($ScriptDir, 'fenix-selected-skills.md')
$GitHub = 'https://github.com'
$TypeOrder = @('文档处理', '内容抓取', '内容创作', '前端开发', '开发流程', '工程工具', '项目管理', '浏览器自动化', '辅助增强')

$SkillsDir = $env:CLAUDE_SKILLS_DIR
if (-not $SkillsDir) { $SkillsDir = [IO.Path]::Combine([IO.Path]::Combine($HOME, '.claude'), 'skills') }
$StateFile = $env:SKILLS_STATE_FILE
if (-not $StateFile) { $StateFile = [IO.Path]::Combine($SkillsDir, '.skills-manager.json') }

$Command = 'help'
$Rest = @()
if ($args.Count -ge 1) { $Command = [string]$args[0] }
if ($args.Count -gt 1) { $Rest = @($args[1..($args.Count - 1)]) }

$OnWindows = ($env:OS -eq 'Windows_NT')
$ActuallyWindows = ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT)
$DirSep = [IO.Path]::DirectorySeparatorChar
$NullDevice = $(if ($ActuallyWindows) { 'NUL' } else { '/dev/null' })
$CurlCmd = Get-Command curl.exe -ErrorAction SilentlyContinue
if (-not $CurlCmd) {
  $c = Get-Command curl -ErrorAction SilentlyContinue
  if ($c -and $c.CommandType -eq 'Application') { $CurlCmd = $c } else { $CurlCmd = $null }
}

# 非 Windows：交给 bash 版，保持单一实现
if (-not $OnWindows) {
  $sh = [IO.Path]::Combine($ScriptDir, 'fenix-selected-skills.sh')
  $bash = Get-Command bash -ErrorAction SilentlyContinue
  if ((Test-Path -LiteralPath $sh) -and $bash) {
    $all = @($Command) + $Rest
    & bash $sh @all
    exit $LASTEXITCODE
  }
  Write-Host "✗ 非 Windows 环境请使用 fenix-selected-skills.sh（未找到可用的 bash）" -ForegroundColor Red
  exit 1
}

function Write-Info($m) { Write-Host ("· " + $m) }
function Write-Ok($m) { Write-Host ("✓ " + $m) -ForegroundColor Green }
function Write-Warn($m) { Write-Host ("! " + $m) -ForegroundColor Yellow }
function Write-ErrLine($m) { Write-Host ("✗ " + $m) -ForegroundColor Red }
function Fail($m) { Write-ErrLine $m; exit 1 }

function Ensure-Git {
  if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    $hint = '安装 git'
    if ($ActuallyWindows) { $hint = '安装 Git for Windows：https://git-scm.com/download/win' }
    Fail "缺少 git，$hint"
  }
}

function Ensure-Data {
  if (-not (Test-Path -LiteralPath $DataFile)) { Fail "找不到名单文件：$DataFile" }
  try { $data = Read-Json $DataFile } catch { Fail "名单文件格式错误：$DataFile" }
  if ($null -eq $data -or -not $data.PSObject.Properties['skills'] -or $data.skills -isnot [array]) {
    Fail "名单文件结构错误：$DataFile（skills 必须是对象数组，字段必须是字符串）"
  }
  foreach ($s in $data.skills) {
    if ($s -isnot [System.Management.Automation.PSCustomObject]) {
      Fail "名单文件结构错误：$DataFile（skills 必须是对象数组，字段必须是字符串）"
    }
    foreach ($key in @('name', 'type', 'repo', 'path', 'version', 'version_kind', 'description', 'skill_name')) {
      if ($s.PSObject.Properties[$key] -and $null -ne $s.$key -and $s.$key -isnot [string]) {
        Fail "名单文件结构错误：$DataFile（字段 $key 必须是字符串）"
      }
    }
  }
}

function Read-Json($path) {
  $raw = [IO.File]::ReadAllText($path, [System.Text.Encoding]::UTF8)
  return ($raw | ConvertFrom-Json)
}

function Resolve-FullPath($path) {
  # 相对路径按 PowerShell 当前位置解析，避免依赖 .NET 的进程当前目录
  $p = [string]$path
  if (-not $p) { return $p }
  if ([IO.Path]::IsPathRooted($p)) { return $p }
  return [IO.Path]::Combine((Get-Location).Path, $p)
}

function Get-ParentDir($path) {
  # 裸文件名（如 SKILLS_STATE_FILE=state.json）时退回当前目录，避免空串传给 Test-Path
  $full = Resolve-FullPath $path
  $dir = [IO.Path]::GetDirectoryName($full)
  if (-not $dir) { $dir = (Get-Location).Path }
  return $dir
}

function Save-TextFile($path, $text) {
  $enc = New-Object System.Text.UTF8Encoding($false)
  $full = Resolve-FullPath $path
  $dir = Get-ParentDir $full
  if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
  $leaf = [IO.Path]::GetFileName($full)
  $tmp = [IO.Path]::Combine($dir, ('.' + $leaf + '.tmp.' + [guid]::NewGuid().ToString('N')))
  $backup = [IO.Path]::Combine($dir, ('.' + $leaf + '.backup.' + [guid]::NewGuid().ToString('N')))
  try {
    [IO.File]::WriteAllText($tmp, $text, $enc)
    if (Test-Path -LiteralPath $full) { [IO.File]::Replace($tmp, $full, $backup) }
    else { [IO.File]::Move($tmp, $full) }
  } finally {
    Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue
  }
}

function Save-Json($path, $obj) {
  $json = ConvertTo-Json -InputObject $obj -Depth 20
  Save-TextFile $path ($json + "`n")
}

function Get-List { Ensure-Data; return (Read-Json $DataFile) }

function Get-Entry($data, $name) {
  return ($data.skills | Where-Object { $_.name -eq $name } | Select-Object -First 1)
}

function Format-Ver($kind, $ver) {
  $v = [string]$ver
  if ($kind -eq 'commit') {
    if ($v.Length -gt 8) { return $v.Substring(0, 8) }
    return $v
  }
  return $v
}

function Apply-Target($t) {
  if (-not $t) { Fail "--target 需要 user、project 或目录" }
  switch ([string]$t) {
    'user' {
      if ($env:CLAUDE_SKILLS_DIR) { $script:SkillsDir = $env:CLAUDE_SKILLS_DIR }
      else { $script:SkillsDir = [IO.Path]::Combine([IO.Path]::Combine($HOME, '.claude'), 'skills') }
    }
    'project' { $script:SkillsDir = [IO.Path]::Combine([IO.Path]::Combine((Get-Location).Path, '.claude'), 'skills') }
    default { $script:SkillsDir = [string]$t }
  }
  if ($env:SKILLS_STATE_FILE) { $script:StateFile = $env:SKILLS_STATE_FILE }
  else { $script:StateFile = [IO.Path]::Combine($script:SkillsDir, '.skills-manager.json') }
}

function Test-SkillPath($path) {
  $p = [string]$path
  if (-not $p) { return $true }
  if ($p.Contains('\') -or $p.StartsWith('/') -or $p -match '^[A-Za-z]:') { return $false }
  if ($p -match '(^|/)\.\.(/|$)') { return $false }
  if ($p -match '[\r\n]') { return $false }
  return $true
}

function Normalize-SkillPath($path) {
  # 与 .sh 版一致：去掉开头的 ./、结尾的 /、重复的 / 和内部的 /.
  # 绝对路径与 .. 原样返回，交给 Test-SkillPath 判非法。
  $p = [string]$path
  if (-not $p) { return '.' }
  if ($p.StartsWith('/') -or $p -match '^[A-Za-z]:') { return $p }
  while ($true) {
    if ($p.Contains('//')) { $p = $p -replace '//+', '/' }
    elseif ($p.StartsWith('./')) { $p = $p.Substring(2) }
    elseif ($p.Contains('/./')) { $p = $p -replace '/\./', '/' }
    elseif ($p.EndsWith('/')) { $p = $p.Substring(0, $p.Length - 1) }
    elseif ($p.EndsWith('/.')) { $p = $p.Substring(0, $p.Length - 2) }
    else { break }
  }
  if (-not $p) { $p = '.' }
  return $p
}

function Get-SkillName($skillMd) {
  # SKILL.md 必须是普通文件：历史安装里同名的目录会让 Get-Content 抛异常。
  if (-not (Test-Path -LiteralPath $skillMd -PathType Leaf)) { return $null }
  try { $lines = @(Get-Content -LiteralPath $skillMd -TotalCount 40 -Encoding UTF8) }
  catch { return $null }
  if ($lines.Count -eq 0 -or $lines[0] -ne '---') { return $null }
  for ($i = 1; $i -lt $lines.Count; $i++) {
    if ($lines[$i] -match '^---\s*$') { break }
    if ($lines[$i] -match '^name:\s*(.+)$') {
      return ($Matches[1].Trim().Trim('"').Trim("'"))
    }
  }
  return $null
}

function Test-PathExists($path) {
  # Test-Path 对悬空符号链接返回 False；这里只要文件系统里有这个条目就算存在。
  if (Test-Path -LiteralPath $path) { return $true }
  return ($null -ne (Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue))
}

function Test-RegularDirectory($path) {
  $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
  return ($null -ne $item -and $item.PSIsContainer -and -not ($item.Attributes -band [IO.FileAttributes]::ReparsePoint))
}

function Test-Record($repo, $path, $ver, $kind) {
  if ($repo -cnotmatch '\A[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\z' -or -not (Test-SkillPath $path)) { return $false }
  if ($kind -ceq 'commit') { return ($ver -cmatch '\A(?:[A-Fa-f0-9]{40}|[A-Fa-f0-9]{64})\z') }
  return ($kind -ceq 'tag' -and $ver -cmatch '\A[A-Za-z0-9][A-Za-z0-9_.+-]*\z' -and
          -not $ver.Contains('..') -and -not $ver.EndsWith('.lock') -and -not $ver.EndsWith('.'))
}

function Test-RecordsEqual($record, $marker) {
  return ($record -and $marker -and
    [string]::Equals($record.repo, $marker.repo, [StringComparison]::Ordinal) -and
    [string]::Equals($record.path, $marker.path, [StringComparison]::Ordinal) -and
    [string]::Equals($record.version, $marker.version, [StringComparison]::Ordinal) -and
    $record.kind -ceq $marker.kind)
}

function Read-StateFile {
  # 读取中心状态文件，返回 @{ State = <对象或 $null>; Reason = <无法读取的原因或 $null> }。
  # 文件损坏时 Reason 非空：调用方必须中止写入并保留原文件，不能当成首次安装重建（BUG-055）。
  if (-not (Test-PathExists $StateFile)) { return @{ State = $null; Reason = $null } }
  $item = Get-Item -LiteralPath $StateFile -Force -ErrorAction SilentlyContinue
  if (-not $item -or $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { return @{ State = $null; Reason = '不是普通文件' } }
  try { $raw = [IO.File]::ReadAllText((Resolve-FullPath $StateFile), [System.Text.Encoding]::UTF8) }
  catch { return @{ State = $null; Reason = '无法读取' } }
  if (-not $raw.TrimStart().StartsWith('{')) { return @{ State = $null; Reason = '结构不是对象' } }
  try { $state = ConvertFrom-Json -InputObject $raw }
  catch { return @{ State = $null; Reason = '无法解析' } }
  if ($state -isnot [System.Management.Automation.PSCustomObject]) { return @{ State = $null; Reason = '结构不是对象' } }
  if ($state.PSObject.Properties['skills'] -and $null -ne $state.skills -and $state.skills -isnot [System.Management.Automation.PSCustomObject]) {
    return @{ State = $null; Reason = 'skills 结构异常' }
  }
  return @{ State = $state; Reason = $null }
}

function Get-StateEntry($name) {
  # 中心状态文件中该技能的记录（repo / path / version / kind）；没有记录或状态文件无法读取时返回 $null
  $read = Read-StateFile
  if ($read.Reason -or -not $read.State) { return $null }
  if (-not $read.State.PSObject.Properties['skills'] -or $null -eq $read.State.skills) { return $null }
  $prop = $read.State.skills.PSObject.Properties[$name]
  if (-not $prop -or -not $prop.Value) { return $null }
  $value = $prop.Value
  return [pscustomobject]@{
    repo = [string]$value.repo; path = (Normalize-SkillPath ([string]$value.path))
    version = [string]$value.version; kind = [string]$value.version_kind
  }
}

function Get-InstallMarker($name) {
  # 技能目录内的安装标记（字段同 Get-StateEntry）。
  # 只有字段完整且不在收编中的标记才算有效（BUG-053）：空对象、残缺或无法解析的标记
  # 不能证明目录由本工具安装。
  $target = [IO.Path]::Combine($SkillsDir, $name)
  if (-not (Test-RegularDirectory $target)) { return $null }
  $marker = [IO.Path]::Combine($target, '.skill-manager.json')
  if (-not (Test-Path -LiteralPath $marker -PathType Leaf)) { return $null }
  $item = Get-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue
  if (-not $item -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { return $null }
  try {
    $raw = [IO.File]::ReadAllText((Resolve-FullPath $marker), [Text.Encoding]::UTF8)
    if (-not $raw.TrimStart().StartsWith('{')) { return $null }
    $m = ConvertFrom-Json -InputObject $raw
  } catch { return $null }
  if ($m -isnot [System.Management.Automation.PSCustomObject]) { return $null }
  if ($null -ne $m.adoption_pending -and ($m.adoption_pending -isnot [bool] -or $m.adoption_pending)) { return $null }
  foreach ($key in @('repo', 'path', 'version', 'version_kind')) {
    $prop = $m.PSObject.Properties[$key]
    if (-not $prop -or $prop.Value -isnot [string] -or $prop.Value -match '[\x00-\x1f]') { return $null }
  }
  $path = Normalize-SkillPath $m.path
  if (-not (Test-Record $m.repo $path $m.version $m.version_kind)) { return $null }
  return [pscustomobject]@{ repo = $m.repo; path = $path; version = $m.version; kind = $m.version_kind }
}

function Get-InstalledRecord($name) {
  # 已登记的安装信息：中心记录优先，其次安装标记；都没有时返回 $null
  $entry = Get-StateEntry $name
  if (-not $entry) { $entry = Get-InstallMarker $name }
  return $entry
}

function Save-StateEntry($name, $repo, $path, $ver, $kind, $now) {
  # 状态文件已存在却无法读取时抛错中止：损坏的文件不能当成首次安装覆盖掉（BUG-055）。
  $dir = Get-ParentDir $StateFile
  if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
  $read = Read-StateFile
  if ($read.Reason) { throw "中心状态文件$($read.Reason)，已保留原文件并中止写入：$StateFile" }
  $state = $read.State
  if (-not $state) { $state = [pscustomobject]@{ skills = [pscustomobject]@{} } }
  if (-not $state.PSObject.Properties['skills'] -or $null -eq $state.skills) {
    $state | Add-Member -NotePropertyName skills -NotePropertyValue ([pscustomobject]@{}) -Force
  }
  $entry = [pscustomobject]@{
    repo = $repo; path = $path; version = $ver; version_kind = $kind; installed_at = $now
  }
  $state.skills | Add-Member -NotePropertyName $name -NotePropertyValue $entry -Force
  Save-Json $StateFile $state
}

function Write-Marker($target, $repo, $path, $ver, $kind, $now, [bool]$pending = $false) {
  $pathMarker = [IO.Path]::Combine($target, '.skill-manager.json')
  $item = Get-Item -LiteralPath $pathMarker -Force -ErrorAction SilentlyContinue
  if ($item -and ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint))) {
    throw "安装标记路径不是普通文件：$pathMarker"
  }
  $m = [pscustomobject]@{
    repo = $repo; path = $path; version = $ver; version_kind = $kind; installed_at = $now
  }
  if ($pending) { $m | Add-Member -NotePropertyName adoption_pending -NotePropertyValue $true }
  Save-Json $pathMarker $m
}

function Test-MarkerAvailableForAdoption($target) {
  $marker = [IO.Path]::Combine($target, '.skill-manager.json')
  $item = Get-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue
  if (-not $item) { return $true }
  if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { return $false }
  try {
    $raw = [IO.File]::ReadAllText((Resolve-FullPath $marker), [Text.Encoding]::UTF8)
    if (-not $raw.TrimStart().StartsWith('{')) { return $false }
    $content = ConvertFrom-Json -InputObject $raw
    return ($content.adoption_pending -is [bool] -and $content.adoption_pending)
  } catch { return $false }
}

function Adopt-Skill($name, $target, $repo, $path, $ver, $kind, $now) {
  $marker = [IO.Path]::Combine($target, '.skill-manager.json')
  $markerWritten = $false
  try {
    if (-not (Test-MarkerAvailableForAdoption $target)) {
      throw "标记路径已被占用：$marker"
    }
    Write-Marker $target $repo $path $ver $kind $now $true
    $markerWritten = $true
    Save-StateEntry $name $repo $path $ver $kind $now
  } catch {
    Write-ErrLine "$name：收编失败（$($_.Exception.Message)）"
    if ($markerWritten) {
      try { Remove-Item -LiteralPath $marker -Force }
      catch { Write-ErrLine "$name：无法撤销新建标记，请检查 $marker（$($_.Exception.Message)）" }
    }
    return $false
  }
  # 中心记录落盘后，把收编中的标记升级为普通安装标记：目录内容已逐文件核对过，与安装产物等同。
  # 升级失败不影响收编结果（以中心记录为准），下次 sync 会重新核对并补写。
  try { Write-Marker $target $repo $path $ver $kind $now $false } catch { }
  return $true
}

function Invoke-NativeCapture([string]$file, [string[]]$nativeArgs, [bool]$mergeStderr = $false) {
  $oldPreference = $ErrorActionPreference
  try {
    $ErrorActionPreference = 'Continue'
    if ($mergeStderr) { $out = @(& $file @nativeArgs 2>&1) }
    else { $out = @(& $file @nativeArgs 2>$null) }
    $code = $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $oldPreference
  }
  return @{ Code = $code; Output = $out }
}

function Invoke-GitCapture([string[]]$gitArgs) {
  $result = Invoke-NativeCapture 'git' $gitArgs
  if ($result.Code -ne 0) { return $null }
  return @($result.Output)
}

function Invoke-GitRun([string[]]$gitArgs) {
  $result = Invoke-NativeCapture 'git' $gitArgs $true
  return @{ Code = $result.Code; Output = ($result.Output | Out-String) }
}

function Invoke-GitRetry([string[]]$gitArgs, [int]$attempts = 3, [string]$cleanDest = $null) {
  $result = $null
  for ($i = 1; $i -le $attempts; $i++) {
    if ($cleanDest) { Remove-Item -LiteralPath $cleanDest -Recurse -Force -ErrorAction SilentlyContinue }
    $result = Invoke-GitRun $gitArgs
    if ($result.Code -eq 0) { return $true }
    if ($i -lt $attempts) {
      Write-Warn "网络操作失败，重试 $i/$attempts"
      Start-Sleep -Seconds 2
    }
  }
  if ($result) { Write-Host $result.Output }
  return $false
}

function Parse-Tag($tag) {
  $m = [regex]::Match($tag, '^([A-Za-z][A-Za-z0-9._-]*-)?v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$')
  if (-not $m.Success) { return $null }
  return [pscustomobject]@{
    Tag = $tag
    Major = [string]$m.Groups[2].Value
    Minor = [string]$m.Groups[3].Value
    Patch = [string]$m.Groups[4].Value
    Pre = $m.Groups[5].Value
  }
}

function Compare-NumericString([string]$a, [string]$b) {
  $aa = $a.TrimStart('0'); $bb = $b.TrimStart('0')
  if (-not $aa) { $aa = '0' }
  if (-not $bb) { $bb = '0' }
  if ($aa.Length -ne $bb.Length) { return $aa.Length - $bb.Length }
  return [string]::CompareOrdinal('x' + $aa, 'x' + $bb)
}

function Compare-SemVer($a, $b) {
  foreach ($part in @('Major', 'Minor', 'Patch')) {
    $c = Compare-NumericString ([string]$a.$part) ([string]$b.$part)
    if ($c -ne 0) { return [Math]::Sign($c) }
  }
  if (-not $a.Pre -and $b.Pre) { return 1 }
  if ($a.Pre -and -not $b.Pre) { return -1 }
  if (-not $a.Pre) { return 0 }
  $aa = @($a.Pre -split '\.'); $bb = @($b.Pre -split '\.')
  $count = [Math]::Min($aa.Count, $bb.Count)
  for ($i = 0; $i -lt $count; $i++) {
    $an = ($aa[$i] -match '^\d+$'); $bn = ($bb[$i] -match '^\d+$')
    if ($an -and $bn) { $c = Compare-NumericString $aa[$i] $bb[$i] }
    elseif ($an -ne $bn) { if ($an) { $c = -1 } else { $c = 1 } }
    else { $c = [string]::CompareOrdinal('x' + $aa[$i], 'x' + $bb[$i]) }
    if ($c -ne 0) { return $c }
  }
  return $aa.Count - $bb.Count
}

function Resolve-Version($repo) {
  $url = "$GitHub/$repo.git"
  $lines = $null
  for ($i = 1; $i -le 3; $i++) {
    $lines = Invoke-GitCapture @('ls-remote', '--tags', '--refs', $url)
    if ($null -ne $lines) { break }
    if ($i -lt 3) { Start-Sleep -Seconds 2 }
  }
  $parsed = @()
  if ($lines) {
    foreach ($line in $lines) {
      if ($line -match 'refs/tags/(.+)$') {
        $p = Parse-Tag $Matches[1]
        if ($p) { $parsed += $p }
      }
    }
  }
  if ($parsed.Count -gt 0) {
    $best = $parsed[0]
    foreach ($candidate in @($parsed | Select-Object -Skip 1)) {
      if ((Compare-SemVer $candidate $best) -gt 0) { $best = $candidate }
    }
    return @{ kind = 'tag'; version = $best.Tag }
  }
  $headLines = @()
  for ($i = 1; $i -le 3; $i++) {
    $captured = Invoke-GitCapture @('ls-remote', $url, 'HEAD')
    if ($null -ne $captured) { $headLines = @($captured); break }
    if ($i -lt 3) { Start-Sleep -Seconds 2 }
  }
  if ($headLines.Count -eq 0) { return $null }
  $sha = ([string]$headLines[0] -split '\s+')[0]
  if (-not $sha) { return $null }
  return @{ kind = 'commit'; version = $sha }
}

function Fetch-Repo($repo, $ver, $kind, $dest, $path) {
  $sparse = $false
  if ($path -and $path -ne '.') { $sparse = $true }
  if ($kind -eq 'tag') {
    $cloneArgs = @('-c', 'advice.detachedHead=false', 'clone', '--quiet', '--no-checkout', '--depth', '1')
    if ($sparse) { $cloneArgs += @('--filter=blob:none', '--sparse') }
    $cloneArgs += @("$GitHub/$repo.git", $dest)
    if (-not (Invoke-GitRetry $cloneArgs 3 $dest)) { return $false }
    if (-not (Invoke-GitRetry @('-C', $dest, 'fetch', '--quiet', '--depth', '1', 'origin', "refs/tags/$ver") 3)) { return $false }
    if ($sparse) {
      if (-not (Invoke-GitRetry @('-C', $dest, 'sparse-checkout', 'set', '--no-cone', "/$path/") 2)) { return $false }
    }
    if (-not (Invoke-GitRetry @('-c', 'advice.detachedHead=false', '-C', $dest, 'checkout', '--quiet', 'FETCH_HEAD') 2)) { return $false }
    $expected = Invoke-GitCapture @('-C', $dest, 'rev-parse', 'FETCH_HEAD^{commit}')
    $actual = Invoke-GitCapture @('-C', $dest, 'rev-parse', 'HEAD^{commit}')
    if (-not $expected -or -not $actual -or ([string]$expected[0]) -ne ([string]$actual[0])) { return $false }
  } else {
    Remove-Item -LiteralPath $dest -Recurse -Force -ErrorAction SilentlyContinue
    & git init --quiet $dest | Out-Null
    if ($LASTEXITCODE -ne 0) { return $false }
    & git -C $dest remote add origin "$GitHub/$repo.git" | Out-Null
    if ($LASTEXITCODE -ne 0) { return $false }
    $fetchArgs = @('-C', $dest, 'fetch', '--quiet', '--depth', '1')
    if ($sparse) {
      & git -C $dest config remote.origin.promisor true | Out-Null
      & git -C $dest config remote.origin.partialclonefilter blob:none | Out-Null
      $sparseInit = Invoke-NativeCapture 'git' @('-C', $dest, 'sparse-checkout', 'init', '--no-cone')
      if ($sparseInit.Code -ne 0) { return $false }
      $sparseFile = [IO.Path]::Combine([IO.Path]::Combine([IO.Path]::Combine($dest, '.git'), 'info'), 'sparse-checkout')
      [IO.File]::WriteAllText($sparseFile, "/$path/`n", (New-Object System.Text.UTF8Encoding($false)))
      $fetchArgs += '--filter=blob:none'
    }
    $fetchArgs += @('origin', $ver)
    if (-not (Invoke-GitRetry $fetchArgs 3)) { return $false }
    if (-not (Invoke-GitRetry @('-c', 'advice.detachedHead=false', '-C', $dest, 'checkout', '--quiet', 'FETCH_HEAD') 2)) { return $false }
  }
  return $true
}

function Install-One($name, [bool]$force = $false, [bool]$backup = $false) {
  # backup=1：即使目录内有有效安装标记也先备份。
  # 目录内没有效安装标记的现有内容（非托管目录、被普通文件占用的路径等）无法确认是本工具安装的，
  # 一律不直接丢弃：未加 --force 时跳过，加了先备份（BUG-053 / BUG-054）。
  if ($name -notmatch '^[a-z0-9][a-z0-9-]*$') { Write-ErrLine "名称不合法：$name（只允许小写字母、数字、连字符）"; return $false }
  $data = Get-List
  $entry = Get-Entry $data $name
  if (-not $entry) { Write-ErrLine "名单中没有「$name」"; return $false }

  $path = Normalize-SkillPath ([string]$entry.path)
  if (-not (Test-SkillPath $path)) { Write-ErrLine "$name：path 不合法（$path）"; return $false }
  if (-not $entry.version) { Write-ErrLine "$name：版本为空，先运行 refresh $name"; return $false }
  if (-not $entry.repo -or $entry.repo -notmatch '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$') { Write-ErrLine "$name：repo 不合法（$($entry.repo)）"; return $false }
  if (-not $path -or $path -eq '.') { Write-Warn "$name：技能位于仓库根目录，无法只取子目录，将下载整个仓库" }

  $target = [IO.Path]::Combine($SkillsDir, $name)
  $verified = $false
  $marker = Get-InstallMarker $name
  if ($marker) {
    $verified = Test-RecordsEqual (Get-StateEntry $name) $marker
    if (-not $verified -and -not $backup) {
      $verified = (Test-RemoteContent $target $marker.repo $marker.path $marker.version $marker.kind) -eq 'same'
    }
  }
  if ((Test-PathExists $target) -and -not $verified -and -not $force) {
    Write-Warn "$name：$target 已存在且无法确认是本工具安装，跳过（--force 可备份并覆盖）"
    return $true
  }
  $tmp = [IO.Path]::Combine($SkillsDir, ('.install-' + $name + '-' + [guid]::NewGuid().ToString('N')))
  $oldDest = [IO.Path]::Combine($tmp, 'old')
  $backupDir = $null
  $preserveOld = $false
  try {
    if (-not (Test-Path -LiteralPath $SkillsDir)) { New-Item -ItemType Directory -Path $SkillsDir -Force | Out-Null }
    New-Item -ItemType Directory -Path $tmp -Force | Out-Null
    Write-Info "$name：下载 $($entry.repo)@$(Format-Ver $entry.version_kind $entry.version)"
    $repoDir = [IO.Path]::Combine($tmp, 'repo')
    if (-not (Fetch-Repo $entry.repo $entry.version $entry.version_kind $repoDir $path)) {
      Write-ErrLine "$name：下载失败（$($entry.repo)@$(Format-Ver $entry.version_kind $entry.version)）"
      return $false
    }
    $src = $repoDir
    if ($path -and $path -ne '.') { $src = [IO.Path]::Combine($repoDir, $path.Replace('/', $DirSep)) }
    if (-not (Test-Path -LiteralPath ([IO.Path]::Combine($src, 'SKILL.md')) -PathType Leaf)) {
      Write-ErrLine "$name：下载内容缺少 SKILL.md，请检查 path（当前：$path）"
      return $false
    }
    $staged = [IO.Path]::Combine($tmp, 'staged')
    New-Item -ItemType Directory -Path $staged -Force | Out-Null
    if ($path -and $path -ne '.') {
      Get-ChildItem -LiteralPath $src -Force | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $staged -Recurse -Force
      }
    } else {
      Get-ChildItem -LiteralPath $repoDir -Force | Where-Object { $_.Name -ne '.git' } | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $staged -Recurse -Force
      }
    }
    $now = Get-Date -Format 'yyyy-MM-dd HH:mm'
    Write-Marker $staged $entry.repo $path $entry.version $entry.version_kind $now

    if (Test-PathExists $target) {
      if (-not $verified -or $backup) {
        # 无法确认是本工具安装的内容一律先备份，不直接丢弃
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
        $backupDir = [IO.Path]::Combine([IO.Path]::Combine($SkillsDir, '.backups'), "$name-$stamp-$PID")
        New-Item -ItemType Directory -Path (Split-Path -Parent $backupDir) -Force | Out-Null
        $oldDest = $backupDir
      }
      try {
        $preserveOld = $true
        Move-Item -LiteralPath $target -Destination $oldDest
      } catch {
        Write-ErrLine "$name：无法移走原目录，安装已取消（$($_.Exception.Message)）"
        return $false
      }
      if ($backupDir) { Write-Warn "$name：已备份原目录到 $backupDir" }
    }
    $newInstalled = $false
    try {
      Move-Item -LiteralPath $staged -Destination $target
      $newInstalled = $true
      Save-StateEntry $name $entry.repo $path $entry.version $entry.version_kind $now
    } catch {
      Write-ErrLine "$name：替换或状态写入失败（$($_.Exception.Message)）"
      if ($newInstalled) { Remove-Item -LiteralPath $target -Recurse -Force }
      if ($preserveOld) {
        if (Test-PathExists $target) { throw "目标路径仍存在：$target" }
        Move-Item -LiteralPath $oldDest -Destination $target
        $preserveOld = $false
      }
      return $false
    }
    $preserveOld = $false
    Write-Ok "$name 已安装到 $target（$(Format-Ver $entry.version_kind $entry.version)）"
    return $true
  } catch {
    # 暂存标记、复制等任何异常都返回 false，让 sync/update 能回滚名单版本，
    # 而不是抛到顶层直接退出、留下「名单已升级但安装没成功」的状态。
    Write-ErrLine "$name：安装失败（$($_.Exception.Message)）"
    return $false
  } finally {
    if ($preserveOld -and (Test-Path -LiteralPath $oldDest)) {
      Write-ErrLine "$name：无法恢复原目录，备份保留在 $oldDest"
    } else {
      Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
  }
}

function Update-EntryVersion($data, $name, $ver, $kind, $now) {
  $entry = Get-Entry $data $name
  if ($entry) {
    $entry.version = $ver
    $entry.version_kind = $kind
    $entry.checked_at = $now
  }
}

function Get-TreeItems($root, [bool]$skipGit) {
  # 列出目录树的叶子条目：Rel 为相对路径，Kind 为 file / link，Full 为完整路径；不含目录本身，
  # 目录由它下面的文件决定，只装着垃圾文件的目录不算差异（git 本身也不跟踪空目录）。
  # 忽略安装标记与系统/缓存垃圾文件（.DS_Store、__pycache__、.pytest_cache 等，都是可再生内容）；
  # 远端检出目录另外忽略 .git。读取失败时返回 $null。
  $items = New-Object System.Collections.Generic.List[object]
  $stack = New-Object System.Collections.Generic.Stack[string]
  $root = [IO.Path]::GetFullPath((Resolve-FullPath $root))
  $base = $root.TrimEnd('\', '/')
  $stack.Push($root)
  try {
    while ($stack.Count -gt 0) {
      $dir = $stack.Pop()
      foreach ($child in @(Get-ChildItem -LiteralPath $dir -Force -ErrorAction Stop)) {
        $name = $child.Name
        if ($name -eq '.skill-manager.json' -or $name -eq '.DS_Store' -or $name -eq 'Thumbs.db' -or
            $name -eq 'desktop.ini' -or $name -eq '__pycache__' -or $name -eq '.pytest_cache' -or
            $name -eq '.ruff_cache' -or $name -eq '.mypy_cache' -or $name.EndsWith('.pyc')) { continue }
        if ($skipGit -and $name -eq '.git') { continue }
        if ($child.PSIsContainer -and -not ($child.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
          $stack.Push($child.FullName)
          continue
        }
        $kind = 'file'
        if ($child.Attributes -band [IO.FileAttributes]::ReparsePoint) { $kind = 'link' }
        $items.Add([pscustomobject]@{ Rel = $child.FullName.Substring($base.Length); Kind = $kind; Item = $child })
      }
    }
  } catch { return $null }
  return ,$items
}

function Test-FileEqual($a, $b) {
  if (-not $ActuallyWindows) {
    if ([IO.File].GetMethod('GetUnixFileMode', [type[]]@([string]))) {
      $exec = [int]73 # 0111，所有者、组和其他用户的执行位
      if (([int][IO.File]::GetUnixFileMode($a.FullName) -band $exec) -ne
          ([int][IO.File]::GetUnixFileMode($b.FullName) -band $exec)) { return $false }
    } else {
      # 旧版 .NET 缺少 Unix 模式 API，交由 Git 比较执行位。
      $diff = Invoke-NativeCapture 'git' @('diff', '--no-index', '--quiet', '--no-ext-diff', '--no-textconv',
        '--ignore-cr-at-eol', '--', $a.FullName, $b.FullName)
      if ($diff.Code -ne 0) { return $false }
    }
  }
  if ($a.Length -eq $b.Length -and
      (Get-FileHash -LiteralPath $a.FullName -Algorithm SHA256).Hash -eq (Get-FileHash -LiteralPath $b.FullName -Algorithm SHA256).Hash) {
    return $true
  }
  # 非 UTF-8 或包含二进制控制字节的文件只接受原始字节一致。
  $encoding = New-Object System.Text.UTF8Encoding($false, $true)
  try {
    $textA = $encoding.GetString([IO.File]::ReadAllBytes($a.FullName))
    $textB = $encoding.GetString([IO.File]::ReadAllBytes($b.FullName))
  } catch { return $false }
  if ($textA -match '[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]' -or $textB -match '[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]') {
    return $false
  }
  return [string]::Equals($textA.Replace("`r`n", "`n"), $textB.Replace("`r`n", "`n"), [StringComparison]::Ordinal)
}

function Test-TreeEqual($remoteDir, $localDir) {
  # 逐条目比较两棵目录树的叶子条目（远端侧忽略 .git）。两边条目数相同，且远端侧每个条目
  # 在本地同名、同类型、内容一致，即视为相同；任何读取失败都按不同处理。
  $remoteItems = Get-TreeItems $remoteDir $true
  if ($null -eq $remoteItems) { return $false }
  $localItems = Get-TreeItems $localDir $false
  if ($null -eq $localItems) { return $false }
  if ($remoteItems.Count -ne $localItems.Count) { return $false }
  $index = New-Object 'System.Collections.Generic.Dictionary[string,object]' -ArgumentList ([System.StringComparer]::Ordinal)
  foreach ($item in $localItems) { $index[[string]$item.Rel] = $item }
  foreach ($item in $remoteItems) {
    $other = $null
    if (-not $index.TryGetValue([string]$item.Rel, [ref]$other)) { return $false }
    if ($item.Kind -ne $other.Kind) { return $false }
    if ($item.Kind -eq 'file' -and -not (Test-FileEqual $item.Item $other.Item)) { return $false }
    if ($item.Kind -eq 'link') {
      $left = @($item.Item.Target)
      $right = @($other.Item.Target)
      if ($left.Count -ne 1 -or $right.Count -ne 1 -or $left[0] -isnot [string] -or $right[0] -isnot [string] -or
          -not [string]::Equals($left[0], $right[0], [StringComparison]::Ordinal)) { return $false }
    }
  }
  return $true
}

function Test-RemoteContent($target, $repo, $path, $ver, $kind) {
  # 把本地技能目录与指定版本的技能目录逐文件比较（不只看 SKILL.md）。
  # 返回 same = 一致，differ = 不一致，error = 无法获取远端内容。
  if (-not (Test-Record $repo $path $ver $kind)) { return 'error' }
  $tmp = [IO.Path]::Combine([IO.Path]::GetTempPath(), ('skill-verify-' + [guid]::NewGuid().ToString('N')))
  try {
    $repoDir = [IO.Path]::Combine($tmp, 'repo')
    if (-not (Fetch-Repo $repo $ver $kind $repoDir $path)) { return 'error' }
    $src = $repoDir
    if ($path -and $path -ne '.') { $src = [IO.Path]::Combine($repoDir, $path.Replace('/', $DirSep)) }
    if (-not (Test-Path -LiteralPath ([IO.Path]::Combine($src, 'SKILL.md')) -PathType Leaf)) { return 'error' }
    if (Test-TreeEqual $src $target) { return 'same' }
    return 'differ'
  } catch {
    return 'error'
  } finally {
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
  }
}

function Reconcile-Dir($data, $name, $latest, [bool]$force, [bool]$dry) {
  # 处理已存在的技能目录，结果写入 $script:ReconcileResult：
  #   ok        已对齐或无需处理
  #   protected 现有内容无法确认是本工具安装且与最新版不同，已保护性跳过（sync 视为成功，update 视为失败）
  #   unverified 现有内容无法确认是本工具安装且无法联网校验，已跳过（sync 视为成功，update 视为失败）
  #   failed    失败
  # 调用前名单条目须已更新为最新版本；dry 时只报告，不改写任何文件。
  $script:ReconcileResult = 'failed'
  $entry = Get-Entry $data $name
  $now = Get-Date -Format 'yyyy-MM-dd HH:mm'
  $repo = [string]$entry.repo
  $entryPath = Normalize-SkillPath ([string]$entry.path)
  if (-not (Test-SkillPath $entryPath) -or $repo -notmatch '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$') {
    Write-ErrLine "$name：repo 或 path 不合法（$repo/$entryPath），未处理已有目录"
    return
  }
  $target = [IO.Path]::Combine($SkillsDir, $name)
  $skillMd = [IO.Path]::Combine($target, 'SKILL.md')
  $missingMd = $false
  if (-not (Test-Path -LiteralPath $skillMd -PathType Leaf)) {
    Write-Warn "$name：$target 缺少有效 SKILL.md，按待更新处理"
    $missingMd = $true
  }
  $sname = Get-SkillName $skillMd
  $skillName = $name
  if ($entry.PSObject.Properties['skill_name'] -and $entry.skill_name) { $skillName = [string]$entry.skill_name }
  if ($sname -and $sname -cne $skillName) {
    Write-Warn "$name：SKILL.md 的 name（$sname）与预期名称（$skillName）不一致"
  }

  $record = Get-StateEntry $name
  $marker = Get-InstallMarker $name

  if ($record -and -not $marker -and (Test-MarkerAvailableForAdoption $target)) {
    if ((Test-RemoteContent $target $record.repo $record.path $record.version $record.kind) -eq 'same') {
      if ($dry) {
        Write-Info "[dry-run] $name：目录内容与已记录版本（$(Format-Ver $record.kind $record.version)）一致，将补写安装标记"
        $marker = $record
      } else {
        try { Write-Marker $target $record.repo $record.path $record.version $record.kind $now; $marker = $record }
        catch { Write-Warn "$name：无法补写安装标记（$([IO.Path]::Combine($target, '.skill-manager.json'))），按未验证内容处理" }
      }
    }
  }

  $backup = $false
  if ($marker) {
    $inst = $marker
    $recordsAgree = Test-RecordsEqual $record $marker
    if (-not $recordsAgree) {
      # 只有目录标记，或两份记录冲突时，任何重装前都先核对标记对应的旧版本。
      $check = Test-RemoteContent $target $inst.repo $inst.path $inst.version $inst.kind
      if ($check -ne 'same') {
        Write-Warn "$name：中心记录缺失或冲突，且本地内容无法确认为标记版本（$(Format-Ver $inst.kind $inst.version)），未补回记录"
        if (-not $force) {
          if ($check -ne 'error') { $script:ReconcileResult = 'protected' }
          return
        }
        $backup = $true
      }
    }
    $sourceChanged = (-not [string]::Equals($inst.repo, $repo, [StringComparison]::Ordinal) -or
                      -not [string]::Equals($inst.path, $entryPath, [StringComparison]::Ordinal))
    if (-not $backup -and $inst.version -ceq $latest.version -and $inst.kind -ceq $latest.kind -and
        -not $missingMd -and -not $sourceChanged) {
      if ($recordsAgree) {
        Write-Ok "$name 已是最新（$(Format-Ver $latest.kind $latest.version)）"
      } elseif ($dry) {
        Write-Info "[dry-run] $name：内容与标记版本一致，将补回中心记录"
      } else {
        try { Save-StateEntry $name $inst.repo $inst.path $inst.version $inst.kind $now }
        catch { Write-ErrLine "$name：中心记录补写失败（$($_.Exception.Message)）"; return }
        Write-Ok "$name 已是最新（$(Format-Ver $latest.kind $latest.version)），已补回中心记录"
      }
      $script:ReconcileResult = 'ok'
      return
    }
    $reason = "$(Format-Ver $inst.kind $inst.version) → $(Format-Ver $latest.kind $latest.version)"
    if ($sourceChanged) { $reason = "技能来源变化（$($inst.repo)/$($inst.path) → $repo/$entryPath）" }
    elseif ($missingMd) { $reason = '缺少有效 SKILL.md' }
    elseif ($backup) { $reason = '本地内容与标记版本不一致' }
    if ($dry) {
      if ($backup) { Write-Info "[dry-run] $name：$reason，将备份并更新" }
      else { Write-Info "[dry-run] $name：$reason，将重新安装" }
      $script:ReconcileResult = 'ok'
      return
    }
    Write-Info "$name：$reason，重新安装"
    if (Install-One $name $true $backup) { $script:ReconcileResult = 'ok' }
    return
  }

  # 没有有效安装标记：按非托管目录处理。把整个技能目录与最新版逐文件比较，而不只看 SKILL.md（BUG-056），
  # 避免把缺少配套文件或带有自有文件的目录登记成最新版、下次升级时无备份丢失。
  $check = Test-RemoteContent $target $repo $entryPath $latest.version $latest.kind
  if ($check -eq 'same' -and -not (Test-MarkerAvailableForAdoption $target)) {
    if (-not $force) {
      Write-ErrLine "$name：收编标记路径已被占用，用 --force 备份并更新"
      return
    }
    $check = 'differ'
  }
  if ($check -eq 'same') {
    if ($dry) { Write-Info "[dry-run] $name：内容与最新版一致，将纳入管理"; $script:ReconcileResult = 'ok'; return }
    if (Adopt-Skill $name $target $repo $entryPath $latest.version $latest.kind $now) {
      Write-Ok "$name 已存在且内容与最新版一致，纳入管理"
      $script:ReconcileResult = 'ok'
    }
    return
  }
  if ($check -eq 'error') {
    if (-not $force) {
      Write-Warn "$name：已存在但无法获取远端内容校验，跳过（--force 可备份并更新）"
      $script:ReconcileResult = 'unverified'
      return
    }
    if ($dry) { Write-Info "[dry-run] $name：无法校验远端内容，将备份并更新"; $script:ReconcileResult = 'ok'; return }
    Write-Warn "$name：无法校验远端内容，按 --force 备份后更新"
  } else {
    if (-not $force) {
      if ($record) {
        Write-Warn "$name：目录内容与中心记录版本（$(Format-Ver $record.kind $record.version)）及最新版都不一致，无法确认是本工具安装，未覆盖（--force 可备份并更新）"
      } else {
        Write-Warn "$name：已存在但内容与最新版不同，跳过（--force 可备份并更新）"
      }
      $script:ReconcileResult = 'protected'
      return
    }
    if ($dry) { Write-Info "[dry-run] $name：已存在但内容不同，将备份并更新"; $script:ReconcileResult = 'ok'; return }
    Write-Info "$name：已存在但内容与最新版不同，备份后更新"
  }
  if (Install-One $name $true $true) { $script:ReconcileResult = 'ok' }
}

function Get-ManagedNames {
  # 已登记的技能名：中心状态文件里的名称 ∪ 目标目录内带有有效安装标记的技能目录（排序去重）。
  # 中心状态文件损坏时抛错，不能当成没有记录（BUG-055 / BUG-057）。
  $names = New-Object System.Collections.Generic.List[string]
  $read = Read-StateFile
  if ($read.Reason) { throw "中心状态文件$($read.Reason)，已保留原文件：$StateFile（请修复或移走后重试）" }
  if ($read.State -and $null -ne $read.State.skills) {
    foreach ($prop in $read.State.skills.PSObject.Properties) { $names.Add($prop.Name) }
  }
  if (Test-Path -LiteralPath $SkillsDir -PathType Container) {
    foreach ($item in @(Get-ChildItem -LiteralPath $SkillsDir -Force -ErrorAction SilentlyContinue)) {
      if ((Test-Path -LiteralPath $item.FullName -PathType Container) -and (Get-InstallMarker $item.Name)) {
        $names.Add($item.Name)
      }
    }
  }
  return @($names | Sort-Object -Unique -CaseSensitive)
}

function ConvertTo-MdCell($value) {
  $text = [string]$value
  $text = [regex]::Replace($text, "\r\n|\r|\n", ' ')
  return $text.Replace('|', '\|')
}

function Render-TableLines {
  $data = Get-List
  $lines = New-Object System.Collections.Generic.List[string]
  $lines.Add('| 类型 | 名称 | GitHub | 仓库路径 | 名单版本 | 说明 |')
  $lines.Add('| --- | --- | --- | --- | --- | --- |')
  $rows = $data.skills | Sort-Object @{ Expression = {
      $idx = $TypeOrder.IndexOf([string]$_.type)
      if ($idx -lt 0) { 99 } else { $idx }
    } }, @{ Expression = { [string]$_.name } }
  foreach ($s in $rows) {
    $p = Normalize-SkillPath ([string]$s.path)
    if ($p -eq '.') { $p = '—' }
    $lines.Add("| $(ConvertTo-MdCell $s.type) | $(ConvertTo-MdCell $s.name) | [$($s.repo)]($GitHub/$($s.repo)) | $(ConvertTo-MdCell $p) | $(Format-Ver $s.version_kind $s.version) | $(ConvertTo-MdCell $s.description) |")
  }
  return $lines
}

function Render-Lines {
  $data = Get-List
  $lines = New-Object System.Collections.Generic.List[string]
  $lines.Add('# 自选 Claude Skills 名单')
  $lines.Add('')
  $lines.Add('> 本文件由名单脚本（`fenix-selected-skills.sh` / `fenix-selected-skills.ps1`）从 [fenix-selected-skills.json](fenix-selected-skills.json) 自动生成，请勿手改。')
  foreach ($n in @($data.notes)) {
    if ($n) { $lines.Add("> $n") }
  }
  $lines.Add('')
  $lines.Add("共 $(@($data.skills).Count) 项 · 更新于 $(Get-Date -Format 'yyyy-MM-dd HH:mm')")
  $lines.Add('')
  foreach ($line in (Render-TableLines)) { $lines.Add($line) }
  $lines.Add('')
  $lines.Add('同步：`fenix-selected-skills.sh sync`（Windows：`fenix-selected-skills.cmd sync`） · 查状态：`fenix-selected-skills.sh status` · 帮助：`fenix-selected-skills.sh help`')
  return $lines
}

function Cmd-List {
  foreach ($line in (Render-TableLines)) { Write-Output $line }
}

function Cmd-Render {
  $lines = Render-Lines
  Save-TextFile $MdFile (($lines -join "`n") + "`n")
  Write-Ok "已生成 $MdFile"
}

function Cmd-Refresh($names) {
  $data = Get-List
  if (-not $names -or $names.Count -eq 0) { $names = @($data.skills | ForEach-Object { $_.name }) }
  $cache = @{}
  foreach ($name in $names) {
    $entry = Get-Entry $data $name
    if (-not $entry) { Write-Warn "$name 不在名单中，跳过"; continue }
    $repo = [string]$entry.repo
    if (-not $cache.ContainsKey($repo)) { $cache[$repo] = Resolve-Version $repo }
    $latest = $cache[$repo]
    if (-not $latest) { Write-Warn "$name：查询 $repo 失败（网络或仓库不存在）"; continue }
    Update-EntryVersion $data $name $latest.version $latest.kind (Get-Date -Format 'yyyy-MM-dd HH:mm')
    Write-Ok "$name：$(Format-Ver $latest.kind $latest.version)"
  }
  $data.updated_at = Get-Date -Format 'yyyy-MM-dd'
  Save-Json $DataFile $data
  Cmd-Render
}

function Cmd-Install([string[]]$names, [bool]$force = $false) {
  $data = Get-List
  if (-not $names -or $names.Count -eq 0) { $names = @($data.skills | ForEach-Object { $_.name }) }
  $failed = $false
  foreach ($name in $names) { if (-not (Install-One $name $force $false)) { $failed = $true } }
  if ($failed) { Fail '部分技能安装失败' }
}

function Cmd-Sync([string[]]$names, [bool]$force = $false, [bool]$dry = $false) {
  $data = Get-List
  if (-not $names -or $names.Count -eq 0) { $names = @($data.skills | ForEach-Object { $_.name }) }
  # 重复传入同名技能只处理一次：否则第二遍会把已升级的版本当成回滚快照。
  $names = @($names | Select-Object -Unique)
  Write-Info "目标目录：$SkillsDir"
  $cache = @{}
  $failed = $false
  $succeeded = $false
  foreach ($name in $names) {
    $entry = Get-Entry $data $name
    if (-not $entry) { Write-Warn "$name 不在名单中，跳过"; $failed = $true; continue }
    $repo = [string]$entry.repo
    if (-not $cache.ContainsKey($repo)) { $cache[$repo] = Resolve-Version $repo }
    $latest = $cache[$repo]
    if (-not $latest) { Write-Warn "$name：查询 $repo 失败，跳过"; $failed = $true; continue }
    $original = [pscustomobject]@{
      version = [string]$entry.version; kind = [string]$entry.version_kind; checkedAt = [string]$entry.checked_at
    }
    if (-not $dry) {
      Update-EntryVersion $data $name $latest.version $latest.kind (Get-Date -Format 'yyyy-MM-dd HH:mm')
      Save-Json $DataFile $data
    }
    $success = $true
    try {
      $target = [IO.Path]::Combine($SkillsDir, $name)
      if (-not (Test-RegularDirectory $target)) {
        if ((Test-PathExists $target) -and -not $force) {
          Write-Warn "$name：$target 不是目录，跳过（--force 可备份并替换）"
        } elseif ($dry) {
          if (Test-PathExists $target) { Write-Info "[dry-run] $name：同名非目录将备份并替换为 $(Format-Ver $latest.kind $latest.version)" }
          else { Write-Info "[dry-run] $name：将安装 $(Format-Ver $latest.kind $latest.version)" }
        } else {
          Write-Info "$name：目标缺失或不是目录，安装最新版"
          $success = [bool](Install-One $name $force $false)
        }
      } else {
        Reconcile-Dir $data $name $latest $force $dry
        $success = ($script:ReconcileResult -ne 'failed')
      }
    } catch {
      Write-ErrLine "$name：同步失败（$($_.Exception.Message)）"
      $success = $false
    }
    if (-not $success) {
      $failed = $true
      if (-not $dry) {
        Update-EntryVersion $data $name $original.version $original.kind $original.checkedAt
        Save-Json $DataFile $data
      }
    } elseif (-not $dry) {
      $succeeded = $true
    }
  }
  if ($dry) { Write-Info "dry-run 结束，未改动文件" }
  elseif ($succeeded) {
    $data.updated_at = Get-Date -Format 'yyyy-MM-dd'
    Save-Json $DataFile $data
    Cmd-Render
  }
  if ($failed) { Fail '部分技能同步失败' }
}

function Cmd-Update([string[]]$names) {
  $data = Get-List
  if (-not $names -or $names.Count -eq 0) {
    # 默认只处理「中心记录 ∪ 有效安装标记」与名单的交集；名单外的登记只提示，不算失败（BUG-057）
    $managed = @(Get-ManagedNames)
    $listed = @($data.skills | ForEach-Object { [string]$_.name } | Where-Object { $managed -ccontains $_ })
    $outside = @($managed | Where-Object { $listed -cnotcontains $_ })
    if ($outside.Count -gt 0) {
      Write-Info "中心记录里以下技能不在名单中，跳过（默认 update 只处理名单内技能）：$($outside -join ' ')"
    }
    if ($listed.Count -eq 0) {
      if ($managed.Count -gt 0) { Fail '中心记录里的技能都不在名单中，没有可更新的项' }
      Fail "还没有安装记录，先运行 fenix-selected-skills.ps1 sync 或 install"
    }
    $names = $listed
  }
  $cache = @{}
  $failed = $false
  $succeeded = $false
  foreach ($name in $names) {
    $entry = Get-Entry $data $name
    if (-not $entry) { Write-Warn "$name 不在名单中，跳过"; $failed = $true; continue }
    if (-not (Get-InstalledRecord $name)) {
      Write-Warn "$name 尚未安装或没有版本记录，跳过（用 sync）"
      continue
    }
    $original = [pscustomobject]@{
      version = [string]$entry.version; kind = [string]$entry.version_kind; checkedAt = [string]$entry.checked_at
    }
    $repo = [string]$entry.repo
    if (-not $cache.ContainsKey($repo)) { $cache[$repo] = Resolve-Version $repo }
    $latest = $cache[$repo]
    if (-not $latest) { Write-Warn "$name：查询 $repo 失败，跳过"; $failed = $true; continue }
    $target = [IO.Path]::Combine($SkillsDir, $name)
    if (-not (Test-PathExists $target)) {
      Update-EntryVersion $data $name $latest.version $latest.kind (Get-Date -Format 'yyyy-MM-dd HH:mm')
      Save-Json $DataFile $data
      Write-Info "$name：技能目录缺失，按最新版重新安装"
      if (-not (Install-One $name $true $false)) {
        $failed = $true
        Update-EntryVersion $data $name $original.version $original.kind $original.checkedAt
        Save-Json $DataFile $data
      } else {
        $succeeded = $true
      }
      continue
    }
    if (-not (Test-RegularDirectory $target)) {
      Write-Warn "$name：$target 被文件或链接占用，未覆盖；确认后运行 sync --force $name 备份并替换"
      $failed = $true
      continue
    }
    Update-EntryVersion $data $name $latest.version $latest.kind (Get-Date -Format 'yyyy-MM-dd HH:mm')
    Save-Json $DataFile $data
    try { Reconcile-Dir $data $name $latest $false $false }
    catch { Write-ErrLine "$name：更新失败（$($_.Exception.Message)）"; $script:ReconcileResult = 'failed' }
    if ($script:ReconcileResult -eq 'ok') {
      $succeeded = $true
    } else {
      if ($script:ReconcileResult -eq 'protected') {
        Write-Warn "$name：未覆盖；确认后运行 sync --force $name 备份并更新"
      } elseif ($script:ReconcileResult -eq 'unverified') {
        Write-Warn "$name：现有内容无法确认是本工具安装，且无法联网校验，未处理；网络恢复后重试"
      }
      Update-EntryVersion $data $name $original.version $original.kind $original.checkedAt
      Save-Json $DataFile $data
      $failed = $true
    }
  }
  if ($succeeded) {
    $data.updated_at = Get-Date -Format 'yyyy-MM-dd'
    Save-Json $DataFile $data
    Cmd-Render
  }
  if ($failed) { Fail '部分技能更新失败' }
}

function Cmd-Status {
  $data = Get-List
  Write-Info "目标目录：$SkillsDir"
  $read = Read-StateFile
  if ($read.Reason) { Write-Warn "中心状态文件$($read.Reason)（$StateFile），以下状态按目录内的安装标记显示" }
  Write-Output ("{0,-30} {1,-12} {2,-12} {3}" -f '名称', '已安装', '名单版本', '状态')
  foreach ($s in $data.skills) {
    $name = [string]$s.name
    $target = [IO.Path]::Combine($SkillsDir, $name)
    $isDir = Test-RegularDirectory $target
    $item = Get-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue
    $record = $null
    if (-not $read.Reason) { $record = Get-StateEntry $name }
    $marker = $null
    if ($isDir) { $marker = Get-InstallMarker $name }
    $known = if ($marker) { $marker } else { $record }
    $instText = '-'
    if ($known) { $instText = Format-Ver $known.kind $known.version }
    $listRepo = [string]$s.repo
    $listPath = Normalize-SkillPath ([string]$s.path)
    if (-not (Test-PathExists $target)) { $st = '未安装' }
    elseif ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { $st = '路径冲突' }
    elseif (-not $isDir) {
      if ($record) { $st = '路径冲突' } else { $st = '未托管' }
    }
    elseif (-not $known) { $st = '未托管' }
    elseif (-not $marker) { $st = '待验证' }
    elseif ($record -and -not (Test-RecordsEqual $record $marker)) { $st = '记录冲突' }
    elseif (-not (Test-Path -LiteralPath ([IO.Path]::Combine($target, 'SKILL.md')) -PathType Leaf)) { $st = '入口损坏' }
    elseif (-not [string]::Equals($known.repo, $listRepo, [StringComparison]::Ordinal) -or
            -not [string]::Equals($known.path, $listPath, [StringComparison]::Ordinal)) { $st = '来源变化' }
    elseif ($known.kind -ceq [string]$s.version_kind -and $known.version -ceq [string]$s.version) {
      if ($record) { $st = '已最新' } else { $st = '记录缺失' }
    }
    else { $st = '可更新' }
    Write-Output ("{0,-30} {1,-12} {2,-12} {3}" -f $s.name, $instText, (Format-Ver $s.version_kind $s.version), $st)
  }
}

function Get-CurlCode($url, $accept) {
  $curlArgs = @('-sS', '-o', $script:NullDevice, '-w', '%{http_code}', '--connect-timeout', '4', '--max-time', '10', '--retry', '1', '--retry-delay', '1')
  if ($accept) { $curlArgs += @('-H', "Accept: $accept") }
  $curlArgs += $url
  $result = Invoke-NativeCapture $script:CurlCmd.Source $curlArgs
  $text = ($result.Output | Out-String).Trim()
  if ($text -match '(\d{3})$') { return $Matches[1] }
  return '000'
}

function Get-WebClientCode($url, $accept) {
  $tmp = [IO.Path]::Combine([IO.Path]::GetTempPath(), [guid]::NewGuid().ToString('N'))
  $wc = New-Object System.Net.WebClient
  try {
    $wc.Headers.Add('User-Agent', 'fenix-selected-skills.ps1')
    if ($accept) { $wc.Headers.Add('Accept', $accept) }
    $wc.DownloadFile($url, $tmp)
    return '200'
  } catch {
    $response = $_.Exception.Response
    if (-not $response -and $_.Exception.InnerException) { $response = $_.Exception.InnerException.Response }
    if ($response) { return ([string][int]$response.StatusCode) }
    return '000'
  } finally {
    $wc.Dispose()
    Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
  }
}

function Get-RemoteCode($repo, $ver, $path) {
  $apiPath = 'SKILL.md'
  if ($path -and $path -ne '.') { $apiPath = "$path/SKILL.md" }
  $raw = "https://raw.githubusercontent.com/$repo/$ver/$apiPath"
  $api = "https://api.github.com/repos/$repo/contents/${apiPath}?ref=$ver"
  if ($script:CurlCmd) { $rawCode = Get-CurlCode $raw }
  else { $rawCode = Get-WebClientCode $raw $null }
  if ($rawCode -eq '200') { return '200' }
  $gh = Get-Command gh -ErrorAction SilentlyContinue
  if ($gh) {
    $result = Invoke-NativeCapture 'gh' @('api', "repos/$repo/contents/${apiPath}?ref=$ver")
    if ($result.Code -eq 0) { return '200' }
  }
  if ($script:CurlCmd) { $apiCode = Get-CurlCode $api 'application/vnd.github+json' }
  else { $apiCode = Get-WebClientCode $api 'application/vnd.github+json' }
  if ($apiCode -ne '000') { return $apiCode }
  return $rawCode
}

function Cmd-Check([bool]$network = $false) {
  $data = Get-List
  if (-not $data.skills -or @($data.skills).Count -eq 0) { Fail "fenix-selected-skills.json 结构错误：skills 必须是非空数组" }
  $errors = 0
  $netFail = 0
  $dups = @($data.skills | Group-Object name | Where-Object { $_.Count -gt 1 } | ForEach-Object { $_.Name })
  if ($dups.Count -gt 0) { Write-ErrLine "重复名称：$($dups -join ' ')"; $errors++ }

  foreach ($s in $data.skills) {
    $name = [string]$s.name
    if ($name -cnotmatch '\A[a-z0-9][a-z0-9-]*\z') { Write-ErrLine "名称不合法（需小写字母/数字/连字符）：$name"; $errors++ }
    if ($s.PSObject.Properties['skill_name'] -and $s.skill_name) {
      $sn = [string]$s.skill_name
      if ($sn -cnotmatch '\A[A-Za-z0-9][A-Za-z0-9._-]*\z') { Write-ErrLine "$name：skill_name 不合法（只允许字母/数字/点/下划线/连字符，当前：$sn）"; $errors++ }
    }
    if (-not $s.type) { Write-ErrLine "$name：type 为空"; $errors++ }
    if ([string]$s.repo -notmatch '\A[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\z') { Write-ErrLine "$name：repo 需为 owner/name（当前：$($s.repo)）"; $errors++ }
    $path = Normalize-SkillPath ([string]$s.path)
    if (-not (Test-SkillPath $path)) { Write-ErrLine "$name：path 必须是相对路径、使用正斜杠且不能包含 ..（$path）"; $errors++ }
    if (-not $s.version) { Write-ErrLine "$name：version 为空（先运行 refresh $name）"; $errors++ }
    if ($s.version_kind -ne 'tag' -and $s.version_kind -ne 'commit') { Write-ErrLine "$name：version_kind 只能是 tag 或 commit（当前：$($s.version_kind)）"; $errors++ }
    if ($network) {
      $code = Get-RemoteCode ([string]$s.repo) ([string]$s.version) $path
      if ($code -eq '000') { Write-Warn "$name：远端未验证（网络不可达）"; $netFail++ }
      elseif ($code -ne '200') { Write-ErrLine "$name：远端 SKILL.md 不可访问（HTTP $code）"; $errors++ }
    }
  }
  if ($network) {
    if ($netFail -gt 0) { Write-Warn "$netFail 项因网络不可达未验证" }
    elseif ($errors -eq 0) { Write-Ok "远端检查通过：$(@($data.skills).Count) 项均可访问" }
  }
  if ($errors -gt 0) { Fail "检查未通过：$errors 处问题" }
  Write-Ok "检查通过：$(@($data.skills).Count) 项，字段与路径格式正常"
}

function Cmd-Add($opts) {
  $name = $opts['name']; $type = $opts['type']; $repo = $opts['repo']
  $path = $opts['path']; $desc = $opts['desc']
  if (-not $path) { $path = '.' }
  $path = Normalize-SkillPath $path
  if (-not $name -or -not $type -or -not $repo) { Fail "add 需要 --name、--type、--repo" }
  if ($name -notmatch '^[a-z0-9][a-z0-9-]*$') { Fail "名称不合法：$name" }
  if ($repo -notmatch '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$') { Fail "repo 不合法：$repo（需 owner/name）" }
  if (-not (Test-SkillPath $path)) { Fail "path 不合法：$path（需相对路径、正斜杠且不能包含 ..）" }
  $data = Get-List
  if (Get-Entry $data $name) { Fail "名单中已有「$name」" }
  $entry = [pscustomobject]@{
    type = $type; name = $name; repo = $repo; path = $path
    version = ''; version_kind = 'commit'; description = $desc; checked_at = ''
  }
  $data.skills = @($data.skills) + $entry
  Save-Json $DataFile $data
  Write-Ok "已添加 $name"
  if ($opts['noRefresh']) {
    $data.updated_at = Get-Date -Format 'yyyy-MM-dd'
    Save-Json $DataFile $data
    Cmd-Render
  } else { Cmd-Refresh @($name) }
}

function Cmd-Remove($name) {
  $data = Get-List
  if (-not (Get-Entry $data $name)) { Fail "名单中没有「$name」" }
  $data.skills = @($data.skills | Where-Object { $_.name -ne $name })
  $data.updated_at = Get-Date -Format 'yyyy-MM-dd'
  Save-Json $DataFile $data
  Write-Ok "已从名单移除 $name（已安装目录 $([IO.Path]::Combine($SkillsDir,$name)) 未删除）"
  Cmd-Render
}

function Cmd-Env {
  Write-Output "平台：$([Environment]::OSVersion.VersionString)"
  Write-Output "PowerShell：$($PSVersionTable.PSVersion)"
  Write-Output "进程架构：$env:PROCESSOR_ARCHITECTURE"
  Write-Output "Windows：$OnWindows"
  Write-Output "目标目录：$SkillsDir"
  Write-Output "状态文件：$StateFile"
  Write-Output "脚本：$([IO.Path]::Combine($ScriptDir, 'fenix-selected-skills.ps1'))"
  $git = Get-Command git -ErrorAction SilentlyContinue
  if ($git) { Write-Output "git：$(& git --version)" } else { Write-Output "git：未安装" }
  if ($script:CurlCmd) { Write-Output "curl：$(& $script:CurlCmd.Source --version | Select-Object -First 1)" } else { Write-Output "curl：无（使用 .NET 下载）" }
  if (-not $OnWindows) { Write-Output "提示：非 Windows 环境会自动转交 fenix-selected-skills.sh 执行" }
}

function Cmd-Help {
  @'
自选 Claude Skills 名单管理（Windows PowerShell 版）

用法：
  .\fenix-selected-skills.ps1 sync [名称...] [--dry-run] [--force] [--target user|project|目录]
                                        对齐安装：缺失则装、已装则比对版本并更新（推荐）
  .\fenix-selected-skills.ps1 install [名称...] [--force] [--target ...]
                                        按名单当前版本安装，默认跳过非托管同名目录
  .\fenix-selected-skills.ps1 update [名称...] [--target ...]
                                        已安装项有新版则重装（默认只处理中心记录中在名单内的技能）
  .\fenix-selected-skills.ps1 status [--target ...]    安装状态与名单记录版本（不联网）
  .\fenix-selected-skills.ps1 list                     打印名单表格
  .\fenix-selected-skills.ps1 render                   重新生成 fenix-selected-skills.md
  .\fenix-selected-skills.ps1 refresh [名称...]         查询并写回最新版本（默认全部）
  .\fenix-selected-skills.ps1 check [--network]        校验名单；--network 验证远端 SKILL.md
  .\fenix-selected-skills.ps1 add --name N --type T --repo O/R [--path P] [--desc D] [--no-refresh]
  .\fenix-selected-skills.ps1 remove <名称>
  .\fenix-selected-skills.ps1 env                      打印环境信息
  .\fenix-selected-skills.ps1 help                     显示本帮助

目标目录：
  --target user（默认 ~\.claude\skills，CLAUDE_SKILLS_DIR 可覆盖）
  --target project（当前目录\.claude\skills）
  --target <目录>
  状态文件：<目标目录>\.skills-manager.json（SKILLS_STATE_FILE 可覆盖）
  path 会自动归一化：去掉开头的 ./、结尾的 /、重复的 / 和内部的 /.

示例：
  .\fenix-selected-skills.ps1 sync
  .\fenix-selected-skills.ps1 sync docx pdf --dry-run
  .\fenix-selected-skills.ps1 sync --target project
  .\fenix-selected-skills.ps1 check --network

说明：
  安装先下载并校验到临时目录，成功后才替换旧目录，失败保留原版本。
  安装只拉取 skills[].path 对应的子目录（blobless + sparse checkout），不下载整个仓库。
  sync/update 会联网并把版本写回名单 JSON 和生成的 Markdown；sync --dry-run 不写任何文件。
  sync/install/update 任一安装失败时最终返回非零；sync/update 恢复失败条目的原 JSON 版本记录。
  版本不变但 repo/path 变化、或 SKILL.md 缺失时也会重新安装。
  中心记录缺失、安装标记无效或两份记录不一致时，先逐文件核对已记录的版本再重装。
  非托管同名目录要与最新版的整个目录逐文件一致才直接纳入管理（比较时接受 UTF-8 文本的 LF 与 CRLF 差异，
  以及 .DS_Store、__pycache__、.pytest_cache 等系统/缓存垃圾文件）；内容不同或无法校验时，必须加 --force
  才会先备份到 <目标目录>\.backups\<名称>-<时间> 再替换。install --force 同样会先备份这类内容。
  update 默认处理名单内有中心记录或有效安装标记的技能，会跳过未登记的目录和名单外的记录。
  技能路径被文件或目录链接占用时，可用 sync --force 备份该文件或链接后替换。
  中心状态文件损坏时不会覆盖重建：保留原文件并报错退出。
  status 的状态：已最新 / 可更新 / 来源变化 / 入口损坏（缺 SKILL.md）/ 待验证（有中心记录
  但目录内无有效标记）/ 记录缺失（只有安装标记）/ 记录冲突 / 路径冲突（被文件或链接占用）/ 未托管 / 未安装。
  在 macOS / Linux 上运行本脚本会自动转交 fenix-selected-skills.sh。
'@ | Write-Output
}

# ---------------- 参数解析 ----------------

function Split-CommonArgs([string[]]$inputArgs) {
  $names = @()
  $opts = @{ force = $false; dry = $false; network = $false; target = $null; noRefresh = $false }
  $i = 0
  while ($i -lt $inputArgs.Count) {
    $a = [string]$inputArgs[$i]
    switch -Regex ($a) {
      '^--force$|^-f$' { $opts.force = $true; $i++; break }
      '^--dry-run$|^-n$' { $opts.dry = $true; $i++; break }
      '^--network$' { $opts.network = $true; $i++; break }
      '^--no-refresh$' { $opts.noRefresh = $true; $i++; break }
      '^--target$' {
        if ($i + 1 -ge $inputArgs.Count) { Fail "--target 需要参数" }
        $opts.target = [string]$inputArgs[$i + 1]; $i += 2; break
      }
      '^--target=(.+)$' { $opts.target = $Matches[1]; $i++; break }
      '^-' { Fail "未知参数：$a"; break }
      default { $names += $a; $i++; break }
    }
  }
  return @{ names = $names; opts = $opts }
}

function Assert-CommonArgs($parsed, [string[]]$allowed, [bool]$allowNames = $true) {
  $flags = @{ force = '--force'; dry = '--dry-run'; network = '--network'; target = '--target'; noRefresh = '--no-refresh' }
  foreach ($key in $flags.Keys) {
    if ($parsed.opts[$key] -and $allowed -notcontains $key) { Fail "当前命令不支持 $($flags[$key])" }
  }
  if (-not $allowNames -and $parsed.names.Count -gt 0) { Fail "当前命令不接受名称或位置参数：$($parsed.names -join ' ')" }
}

function Parse-NamedArgs([string[]]$inputArgs) {
  $opts = @{ name = $null; type = $null; repo = $null; path = $null; desc = $null; noRefresh = $false }
  $i = 0
  while ($i -lt $inputArgs.Count) {
    $a = [string]$inputArgs[$i]
    switch -Regex ($a) {
      '^--name$' { if ($i + 1 -ge $inputArgs.Count) { Fail '--name 需要参数' }; $opts.name = [string]$inputArgs[$i + 1]; $i += 2; break }
      '^--type$' { if ($i + 1 -ge $inputArgs.Count) { Fail '--type 需要参数' }; $opts.type = [string]$inputArgs[$i + 1]; $i += 2; break }
      '^--repo$' { if ($i + 1 -ge $inputArgs.Count) { Fail '--repo 需要参数' }; $opts.repo = [string]$inputArgs[$i + 1]; $i += 2; break }
      '^--path$' { if ($i + 1 -ge $inputArgs.Count) { Fail '--path 需要参数' }; $opts.path = [string]$inputArgs[$i + 1]; $i += 2; break }
      '^--desc$' { if ($i + 1 -ge $inputArgs.Count) { Fail '--desc 需要参数' }; $opts.desc = [string]$inputArgs[$i + 1]; $i += 2; break }
      '^--no-refresh$' { $opts.noRefresh = $true; $i++; break }
      default { Fail "未知参数：$a"; break }
    }
  }
  return $opts
}

# ---------------- 入口 ----------------

try {
  switch ($Command.ToLowerInvariant()) {
    'help' { if ($Rest.Count -gt 0) { Fail 'help 不接受参数' }; Cmd-Help }
    { $_ -in @('-h', '--help') } { if ($Rest.Count -gt 0) { Fail 'help 不接受参数' }; Cmd-Help }
    'env' { if ($Rest.Count -gt 0) { Fail 'env 不接受参数' }; Cmd-Env }
    'list' { Ensure-Data; if ($Rest.Count -gt 0) { Fail 'list 不接受参数' }; Cmd-List }
    'render' { Ensure-Data; if ($Rest.Count -gt 0) { Fail 'render 不接受参数' }; Cmd-Render }
    'refresh' {
      Ensure-Git; Ensure-Data
      $p = Split-CommonArgs $Rest
      Assert-CommonArgs $p @()
      Cmd-Refresh $p.names
    }
    'sync' {
      Ensure-Git; Ensure-Data
      $p = Split-CommonArgs $Rest
      Assert-CommonArgs $p @('force', 'dry', 'target')
      if ($p.opts.target) { Apply-Target $p.opts.target }
      Cmd-Sync $p.names $p.opts.force $p.opts.dry
    }
    'install' {
      Ensure-Git; Ensure-Data
      $p = Split-CommonArgs $Rest
      Assert-CommonArgs $p @('force', 'target')
      if ($p.opts.target) { Apply-Target $p.opts.target }
      Cmd-Install $p.names $p.opts.force
    }
    'update' {
      Ensure-Git; Ensure-Data
      $p = Split-CommonArgs $Rest
      Assert-CommonArgs $p @('target')
      if ($p.opts.target) { Apply-Target $p.opts.target }
      Cmd-Update $p.names
    }
    'status' {
      Ensure-Data
      $p = Split-CommonArgs $Rest
      Assert-CommonArgs $p @('target') $false
      if ($p.opts.target) { Apply-Target $p.opts.target }
      Cmd-Status
    }
    'check' {
      Ensure-Data
      $p = Split-CommonArgs $Rest
      Assert-CommonArgs $p @('network') $false
      Cmd-Check $p.opts.network
    }
    'add' {
      Ensure-Git; Ensure-Data
      $opts = Parse-NamedArgs $Rest
      Cmd-Add $opts
    }
    'remove' {
      Ensure-Data
      if ($Rest.Count -ne 1) { Fail "用法：.\fenix-selected-skills.ps1 remove <名称>" }
      Cmd-Remove ([string]$Rest[0])
    }
    default { Fail "未知命令：$Command（运行 .\fenix-selected-skills.ps1 help）" }
  }
  exit 0
} catch {
  Write-ErrLine $_.Exception.Message
  exit 1
}
