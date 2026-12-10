#requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet('Start', 'Stop', 'Status', 'Logs')]
    [string]$Action = 'Start',
    [switch]$Pull,
    [ValidateRange(30, 3600)]
    [int]$TimeoutSeconds = 300,
    [switch]$NoBrowser
)

# Windows PowerShell 5.1: keep this source as UTF-8 with BOM.
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$script:RootPath = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$script:EnvPath = Join-Path $script:RootPath '.env'
$script:ComposePath = Join-Path $script:RootPath 'compose.yaml'
$script:OfflineDirectory = Join-Path $script:RootPath 'offline'
$script:ManifestPath = Join-Path $script:OfflineDirectory 'manifest.json'
$script:OfflineMode = $false
$script:OfflineManifest = $null
$script:OfflineImageRefs = @('fieldnotes-offline/backend:20261106', 'fieldnotes-offline/web:20261106', 'fieldnotes-offline/db:20261106')
$script:ProjectName = 'fieldnotes'
$script:Secrets = New-Object 'System.Collections.Generic.List[string]'
$script:LogPath = $null
$script:DockerPath = $null
$script:EnvValues = @{}
$savedEnvironment = @{}
$exitCode = 0

function Protect-Output([string]$Text) {
    foreach ($secret in $script:Secrets) {
        if (-not [string]::IsNullOrEmpty($secret)) { $Text = $Text.Replace($secret, '[REDACTED]') }
    }
    # Also hide credentials if a dependency prints a database connection string.
    return [regex]::Replace($Text, '(?i)(postgres(?:ql)?(?:\+\w+)?://[^:\s/]+:)[^@\s]+@', '$1[REDACTED]@')
}

function Write-Log([string]$Text) {
    $safe = Protect-Output $Text
    Write-Host $safe
    if ($script:LogPath) {
        [IO.File]::AppendAllText($script:LogPath, ('[{0}] {1}{2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $safe, [Environment]::NewLine), (New-Object Text.UTF8Encoding($false)))
    }
}

function Invoke-Docker {
    param([string[]]$Arguments, [switch]$Display)
    $lines = New-Object 'System.Collections.Generic.List[string]'
    $nativeCode = -1
    $previousPreference = $ErrorActionPreference
    try {
        # PS 5.1 turns native stderr into ErrorRecord objects. Judge success by
        # LASTEXITCODE, not by the presence of progress output on stderr.
        $ErrorActionPreference = 'Continue'
        & $script:DockerPath @Arguments 2>&1 | ForEach-Object {
            $line = $_.ToString()
            if ($Display) { Write-Log $line }
            $lines.Add($line)
            if ($Display -and $lines.Count -gt 40) { $lines.RemoveAt(0) }
        }
        $nativeCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousPreference
    }
    if ($nativeCode -ne 0) {
        # Never echo `compose config` output, which may contain expanded secrets.
        if (-not $Display -and -not ($Arguments -contains 'config')) {
            foreach ($line in ($lines | Select-Object -Last 8)) { Write-Log $line }
        }
        throw "Docker 命令失败（退出码 $nativeCode）。请查看上方提示和日志。"
    }
    return ($lines -join [Environment]::NewLine)
}

function Invoke-Compose {
    param([string[]]$Arguments, [switch]$Display)
    $composeArguments = @('compose', '--project-directory', $script:RootPath, '--env-file', $script:EnvPath, '--project-name', $script:ProjectName, '-f', $script:ComposePath) + $Arguments
    return Invoke-Docker -Arguments $composeArguments -Display:$Display
}

function Assert-RegularOfflineFile([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { throw '离线包文件不完整，请完整解压后重试。' }
    $item = Get-Item -LiteralPath $Path -Force
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw '离线包不能通过链接或重解析点读取清单、镜像归档。请使用完整解压的本地文件。'
    }
}

function Read-OfflineManifest {
    Assert-RegularOfflineFile $script:ManifestPath
    $manifestFile = Get-Item -LiteralPath $script:ManifestPath -Force
    if ($manifestFile.Length -gt 65536) { throw '离线清单超过允许大小，请重新获取完整发布包。' }
    $raw = [IO.File]::ReadAllText($script:ManifestPath, [Text.Encoding]::UTF8).Trim()
    if (-not $raw.StartsWith('{') -or -not $raw.EndsWith('}')) { throw '离线清单必须是 JSON 对象。' }
    try { $manifest = ConvertFrom-Json -InputObject $raw -ErrorAction Stop }
    catch { throw '离线清单不是有效 JSON，请重新获取完整发布包。' }
    if ($null -eq $manifest -or $manifest -isnot [PSCustomObject]) { throw '离线清单格式不正确。' }
    foreach ($key in @('format', 'platform', 'archive', 'archive_sha256', 'images')) {
        if (-not $manifest.PSObject.Properties[$key]) { throw "离线清单缺少 $key 字段。" }
    }
    if (($manifest.format -isnot [int] -and $manifest.format -isnot [long]) -or $manifest.format -ne 1) {
        throw '仅支持 format=1 的离线清单。'
    }
    if ($manifest.platform -isnot [string] -or $manifest.platform -cne 'linux/amd64') {
        throw '此离线包仅支持 linux/amd64 镜像。'
    }
    # Never join an arbitrary archive path or pass arbitrary manifest refs to Docker.
    if ($manifest.archive -isnot [string] -or $manifest.archive -cne 'images.tar') { throw '离线归档名称必须是 images.tar，不允许其他路径。' }
    if ($manifest.archive_sha256 -isnot [string] -or $manifest.archive_sha256 -cnotmatch '\A[0-9a-f]{64}\z') {
        throw '离线归档 SHA256 格式不正确。'
    }
    if ($manifest.images -isnot [Array] -or $manifest.images.Count -ne $script:OfflineImageRefs.Count) {
        throw '离线清单必须且只能包含本版本的 backend、web、db 三个镜像。'
    }
    $seen = @{}
    foreach ($entry in $manifest.images) {
        if ($null -eq $entry -or $entry -isnot [PSCustomObject] -or -not $entry.PSObject.Properties['ref'] -or -not $entry.PSObject.Properties['id'] -or -not $entry.PSObject.Properties['manifest_id']) {
            throw '离线镜像项缺少有效 ref、id 或 manifest_id。'
        }
        if ($entry.ref -isnot [string] -or $script:OfflineImageRefs -cnotcontains $entry.ref -or $seen.ContainsKey($entry.ref)) {
            throw '离线清单包含非法、重复或非本版本镜像名称。'
        }
        if ($entry.id -isnot [string] -or $entry.id -cnotmatch '\Asha256:[0-9a-f]{64}\z') { throw '离线镜像 ID 格式不正确。' }
        if ($entry.manifest_id -isnot [string] -or $entry.manifest_id -cnotmatch '\Asha256:[0-9a-f]{64}\z') { throw '离线平台镜像 manifest_id 格式不正确。' }
        $seen[$entry.ref] = $true
    }
    return $manifest
}

function Initialize-OfflineMode {
    if (-not (Test-Path -LiteralPath $script:OfflineDirectory)) { return }
    $directory = Get-Item -LiteralPath $script:OfflineDirectory -Force
    if (-not $directory.PSIsContainer -or ($directory.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw 'offline 必须是完整解压的本地目录，不能是链接。'
    }
    # An incomplete offline directory must never fall back to an online build.
    $script:OfflineMode = $true
    $script:ComposePath = Join-Path $script:RootPath 'compose.offline.yaml'
    Write-Log '已识别离线发行包：使用本地 Linux amd64 镜像，不下载或构建镜像。'
    if ($Pull) { throw '离线模式禁止 -Pull。请使用发布包中的镜像，或获取新版离线包。' }
    if ($env:TARGET_PLATFORM -and $env:TARGET_PLATFORM -cne 'linux/amd64') {
        throw '离线模式只支持 linux/amd64，请移除或修正当前终端的 TARGET_PLATFORM。'
    }
    if ($Action -eq 'Start') { $script:OfflineManifest = Read-OfflineManifest }
}

function Test-OfflineImages {
    $allMatched = $true
    foreach ($entry in $script:OfflineManifest.images) {
        # Listing missing tags succeeds without treating an expected absence as
        # a daemon error. Every actual native failure still stops the launcher.
        $existing = (Invoke-Docker -Arguments @('image', 'ls', '--quiet', '--no-trunc', '--filter', ('reference=' + $entry.ref))).Trim()
        if (-not $existing) {
            Write-Log ('需要导入离线镜像：' + $entry.ref)
            $allMatched = $false
            continue
        }
        $identity = (Invoke-Docker -Arguments @('image', 'inspect', '--format', '{{.Id}}|{{.Os}}|{{.Architecture}}', $entry.ref)).Trim()
        # A single-platform archive may load with the legacy config ID or the
        # containerd platform-manifest ID. Unlisted IDs and multi-platform index
        # tags are mismatches; importing the local archive replaces those tags.
        $legacyIdentity = $entry.id + '|linux|amd64'
        $containerdIdentity = $entry.manifest_id + '|linux|amd64'
        if ($identity -cne $legacyIdentity -and $identity -cne $containerdIdentity) {
            Write-Log ('本地镜像版本或平台不符，需要重新导入：' + $entry.ref)
            $allMatched = $false
        }
    }
    return $allMatched
}

function Initialize-OfflineImages {
    $configuredImages = @((Invoke-Compose -Arguments @('config', '--images')) -split '\r?\n' | Where-Object { $_ } | Sort-Object -Unique)
    if ($configuredImages.Count -ne $script:OfflineImageRefs.Count) { throw '离线 Compose 镜像列表与发布清单不一致。' }
    foreach ($reference in $configuredImages) {
        if ($script:OfflineImageRefs -cnotcontains $reference) { throw '离线 Compose 引用了非本版本镜像，已停止启动。' }
    }
    if (Test-OfflineImages) {
        Write-Log '本地三个镜像的 ID 与平台均匹配，跳过归档校验和导入。'
        return
    }
    # The filename is fixed by the launcher, never supplied as a manifest path.
    $archivePath = Join-Path $script:OfflineDirectory 'images.tar'
    Assert-RegularOfflineFile $archivePath
    Write-Log '正在校验 offline/images.tar 的 SHA256。大文件需要一些时间，请保持窗口打开。'
    # Keep the file open without write/delete sharing until docker load finishes.
    $archiveHandle = [IO.File]::Open($archivePath, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    try {
        $actualHash = (Get-FileHash -LiteralPath $archivePath -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
        if ($actualHash -cne $script:OfflineManifest.archive_sha256) {
            throw '离线镜像归档 SHA256 不匹配。文件可能损坏，请重新复制完整发布包；没有导入或启动镜像。'
        }
        Write-Log '归档校验通过，正在导入本地镜像。此步骤不会联网下载。'
        [void](Invoke-Docker -Arguments @('load', '-i', $archivePath) -Display)
    } finally { $archiveHandle.Dispose() }
    if (-not (Test-OfflineImages)) {
        throw '导入后的镜像 ID 或 Linux amd64 平台与清单不一致，已停止启动。请重新获取完整离线包。'
    }
    Write-Log '离线镜像已导入，三个镜像的 ID 和平台均已核验。'
}

function Read-LiteralEnv([string]$Path) {
    $values = @{}
    foreach ($line in [IO.File]::ReadAllLines($Path, [Text.Encoding]::UTF8)) {
        if ($line -notmatch '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') { continue }
        $key = $Matches[1]
        $value = $Matches[2]
        if ($values.ContainsKey($key) -and $key -in @('WEB_PORT', 'SERVICE_TOKEN', 'POSTGRES_PASSWORD', 'TARGET_PLATFORM')) {
            throw ".env 中的 $key 重复定义，请保留一项。"
        }
        if ($value.StartsWith("'")) {
            if ($value -notmatch "^'([^']*)'\s*(?:#.*)?$") {
                if ($key -in @('WEB_PORT', 'SERVICE_TOKEN', 'POSTGRES_PASSWORD', 'TARGET_PLATFORM')) { throw ".env 的 $key 需要使用单行字面值。" }
                continue
            }
            $value = $Matches[1]
        } elseif ($value.StartsWith('"')) {
            if ($value -notmatch '^"([^"\r\n]*)"\s*(?:#.*)?$') {
                if ($key -in @('WEB_PORT', 'SERVICE_TOKEN', 'POSTGRES_PASSWORD', 'TARGET_PLATFORM')) { throw ".env 的 $key 需要使用单行字面值。" }
                continue
            }
            $value = $Matches[1]
            if ($key -in @('WEB_PORT', 'SERVICE_TOKEN', 'POSTGRES_PASSWORD', 'TARGET_PLATFORM') -and $value -match '[$\\]') { throw ".env 的 $key 请填写字面值，不使用变量引用或转义。" }
        } else {
            $value = [regex]::Replace($value, '\s+#.*$', '').Trim()
            if ($key -in @('WEB_PORT', 'SERVICE_TOKEN', 'POSTGRES_PASSWORD', 'TARGET_PLATFORM') -and $value.Contains('$')) { throw ".env 的 $key 请填写字面值，不使用变量引用。" }
        }
        $values[$key] = $value
        if ($key -match '(?i)(KEY|TOKEN|PASSWORD|SECRET|DATABASE_URL)' -and $value) { $script:Secrets.Add($value) }
    }
    return $values
}

function New-DatabasePassword {
    $alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'
    $builder = New-Object Text.StringBuilder
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $buffer = New-Object byte[] 96
        while ($builder.Length -lt 48) {
            $random.GetBytes($buffer)
            foreach ($number in $buffer) {
                if ($number -lt 248) { [void]$builder.Append($alphabet[$number % 62]) }
                if ($builder.Length -eq 48) { break }
            }
        }
    } finally { $random.Dispose() }
    return $builder.ToString()
}

function Initialize-Environment {
    if (Test-Path -LiteralPath $script:EnvPath -PathType Leaf) {
        Write-Log '保留现有 .env，不更改配置或数据库密码。'
        return
    }
    if (Test-Path -LiteralPath $script:EnvPath) { throw '.env 路径已存在但不是文件，请检查后重试。' }
    if ($Action -ne 'Start') { throw '尚未找到 .env。请先双击 START-WINDOWS.cmd；如果已有数据，请恢复原 .env。' }

    # A missing .env is not proof that the database is new. Never rotate the
    # password of an existing PostgreSQL volume, including stopped containers.
    $allVolumes = @( (Invoke-Docker -Arguments @('volume', 'ls', '--format', '{{.Name}}')) -split '\r?\n' )
    $projectVolumes = Invoke-Docker -Arguments @('volume', 'ls', '--filter', "label=com.docker.compose.project=$script:ProjectName", '--format', '{{.Name}}')
    $containers = Invoke-Docker -Arguments @('ps', '-a', '--filter', "label=com.docker.compose.project=$script:ProjectName", '--format', '{{.ID}}')
    if ($projectVolumes.Trim() -or $containers.Trim() -or ($allVolumes -contains 'fieldnotes_postgres_data') -or ($allVolumes -contains 'fieldnotes_research_data')) {
        throw '检测到本项目已有容器或数据卷，但缺少 .env。请恢复原 .env（尤其是原数据库密码）；本工具不会生成新密码或清空数据。'
    }
    $template = Join-Path $script:RootPath '.env.example'
    if (-not (Test-Path -LiteralPath $template -PathType Leaf)) { throw '缺少 .env.example，请完整解压发布包。' }
    $content = [IO.File]::ReadAllText($template, [Text.Encoding]::UTF8)
    $password = New-DatabasePassword
    $script:Secrets.Add($password)
    if ($content -match '(?m)^POSTGRES_PASSWORD=') {
        $content = [regex]::Replace($content, '(?m)^POSTGRES_PASSWORD=[^\r\n]*', "POSTGRES_PASSWORD=$password")
    } else { $content += "`r`nPOSTGRES_PASSWORD=$password`r`n" }
    if ($content -match '(?m)^APP_MODE=') {
        $content = [regex]::Replace($content, '(?m)^APP_MODE=[^\r\n]*', 'APP_MODE=demo')
    } else { $content += "`r`nAPP_MODE=demo`r`n" }
    # CreateNew prevents another launcher from silently overwriting this file.
    $stream = [IO.File]::Open($script:EnvPath, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try {
        $bytes = (New-Object Text.UTF8Encoding($false)).GetBytes($content)
        $stream.Write($bytes, 0, $bytes.Length)
    } finally { $stream.Dispose() }
    Write-Log '已从模板创建 .env，保持 demo 模式，并生成独立数据库密码。请保管此配置文件。'
}

function Get-Readiness {
    $checks = @{ Web = $false; Api = $false; Worker = $false; AuthError = $false }
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri "$script:BaseUrl/" -TimeoutSec 5
        $checks.Web = $response.StatusCode -eq 200
    } catch { }
    try {
        $health = Invoke-RestMethod -Uri "$script:BaseUrl/api/health" -TimeoutSec 5
        $checks.Api = $health.status -eq 'ok'
    } catch { }
    try {
        $headers = @{}
        if ($script:EnvValues.ContainsKey('SERVICE_TOKEN') -and $script:EnvValues['SERVICE_TOKEN']) {
            $headers['Authorization'] = 'Bearer ' + $script:EnvValues['SERVICE_TOKEN']
        }
        $configuration = Invoke-RestMethod -Uri "$script:BaseUrl/api/config" -Headers $headers -TimeoutSec 5
        $checks.Worker = $configuration.worker.online -eq $true
    } catch {
        $responseProperty = $_.Exception.PSObject.Properties['Response']
        if ($responseProperty -and $responseProperty.Value -and [int]$responseProperty.Value.StatusCode -in @(401, 403)) { $checks.AuthError = $true }
    }
    return $checks
}

function Show-Readiness($Checks) {
    $webState = if ($Checks.Web) { '就绪' } else { '等待' }
    $apiState = if ($Checks.Api) { '就绪' } else { '等待' }
    $workerState = if ($Checks.Worker) { '在线' } else { '等待' }
    Write-Log "网页：$webState；API：$apiState；后台任务：$workerState。"
}

function Show-LogHelp {
    Write-Log '查看容器日志：在项目文件夹打开 PowerShell，执行：'
    Write-Log 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\manage.ps1 -Action Logs'
    Write-Log '本工具不会删除数据卷或关闭其他程序。'
}

try {
    if ($env:OS -ne 'Windows_NT') { throw '此入口用于 Windows。请在 Windows 运行 .cmd；后端通过 Docker Linux 容器运行。' }
    [Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
    $OutputEncoding = [Console]::OutputEncoding
    $logDirectory = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Fieldnotes\logs'
    [void][IO.Directory]::CreateDirectory($logDirectory)
    $script:LogPath = Join-Path $logDirectory ('windows-{0}-{1}-{2}.log' -f $Action.ToLowerInvariant(), (Get-Date -Format 'yyyyMMdd-HHmmss'), $PID)
    Write-Log "知域 Windows 工具：$Action"
    Write-Log "项目目录：$script:RootPath"
    Initialize-OfflineMode
    if (-not (Test-Path -LiteralPath $script:ComposePath -PathType Leaf)) { throw '找不到所需 Compose 文件，请完整解压发布包再运行。' }
    $dockerCommand = Get-Command docker.exe -CommandType Application -ErrorAction SilentlyContinue
    if (-not $dockerCommand) { throw '未找到 Docker Desktop。请安装并启动 Docker Desktop，启用 WSL 2 引擎和 Linux containers，然后重试。' }
    $script:DockerPath = $dockerCommand.Source
    Write-Log '检查 Docker Desktop 与 Compose…'
    try { $operatingSystem = (Invoke-Docker -Arguments @('info', '--format', '{{.OSType}}')).Trim() }
    catch { throw 'Docker 引擎没有响应。请启动 Docker Desktop，等待 Engine running，再重试。' }
    if ($operatingSystem -ne 'linux') { throw '当前 Docker 使用 Windows containers。请在 Docker Desktop 切换为 Linux containers，并启用 WSL 2 引擎。' }
    # This launcher is for the local Windows machine, never a remote daemon.
    $endpoint = (Invoke-Docker -Arguments @('context', 'inspect', '--format', '{{.Endpoints.docker.Host}}')).Trim()
    if ($env:DOCKER_HOST -and -not $env:DOCKER_CONTEXT) { $endpoint = $env:DOCKER_HOST }
    if (-not $endpoint.StartsWith('npipe://', [StringComparison]::OrdinalIgnoreCase)) {
        throw '当前 Docker 指向远端或非 Windows 本机引擎。请在 Docker Desktop 选择本机 Linux 引擎，再运行此工具。'
    }
    $composeVersion = (Invoke-Docker -Arguments @('compose', 'version', '--short')).Trim()
    if ($composeVersion -notmatch '^v?(\d+)\.(\d+)\.(\d+)') { throw '无法识别 Docker Compose 版本，请更新 Docker Desktop。' }
    $version = [version]('{0}.{1}.{2}' -f $Matches[1], $Matches[2], $Matches[3])
    if ($version -lt [version]'2.24.0') { throw '需要 Docker Compose 2.24.0 或更新版本（支持 env_file.required）。请更新 Docker Desktop 后重试。' }

    Initialize-Environment
    $script:EnvValues = Read-LiteralEnv $script:EnvPath
    if ($script:OfflineMode -and $script:EnvValues.ContainsKey('TARGET_PLATFORM') -and $script:EnvValues['TARGET_PLATFORM'] -and $script:EnvValues['TARGET_PLATFORM'] -cne 'linux/amd64') {
        throw '.env 的 TARGET_PLATFORM 与离线镜像不一致；离线模式只支持 linux/amd64。'
    }
    $portText = '8080'
    if ($script:EnvValues.ContainsKey('WEB_PORT')) { $portText = $script:EnvValues['WEB_PORT'] }
    if ($portText -notmatch '^\d{1,5}$' -or [int]$portText -lt 1 -or [int]$portText -gt 65535) {
        throw '.env 中 WEB_PORT 必须是 1 到 65535 的整数，不支持变量表达式。'
    }
    $script:BaseUrl = 'http://127.0.0.1:' + [int]$portText
    # Compose gives process variables precedence over --env-file. Isolate the
    # interpolation keys, so all three entry points use this exact .env.
    foreach ($key in @('WEB_PORT', 'POSTGRES_PASSWORD', 'KNOWLEDGE_SPACE_ID', 'KNOWLEDGE_SPACE_NAME', 'TARGET_PLATFORM', 'FIELDNOTES_ENV_FILE')) {
        $savedEnvironment[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
        [Environment]::SetEnvironmentVariable($key, $null, 'Process')
    }
    [Environment]::SetEnvironmentVariable('WEB_PORT', ([int]$portText).ToString(), 'Process')
    [Environment]::SetEnvironmentVariable('FIELDNOTES_ENV_FILE', $script:EnvPath, 'Process')
    if ($script:OfflineMode) { [Environment]::SetEnvironmentVariable('TARGET_PLATFORM', 'linux/amd64', 'Process') }
    try { [void](Invoke-Compose -Arguments @('config', '--quiet')) }
    catch { throw 'Compose 配置校验失败。请检查 .env 与当前发行包的 Compose 文件，确认 Docker Compose 支持 env_file.required；为保护密钥，不输出展开配置。' }
    if ($Pull -and $Action -ne 'Start') { throw '-Pull 仅适用于 Start。' }

    switch ($Action) {
        'Start' {
            if ($script:OfflineMode) {
                Initialize-OfflineImages
                Write-Log '启动离线镜像：禁止构建，禁止拉取镜像。'
                [void](Invoke-Compose -Arguments @('up', '-d', '--no-build', '--pull', 'never') -Display)
            } else {
                Write-Log '开始构建并启动。首次下载镜像、浏览器依赖和编译可能需要较长时间，请保持窗口打开。'
                if ($Pull) {
                    [void](Invoke-Compose -Arguments @('pull', 'db') -Display)
                    [void](Invoke-Compose -Arguments @('build', '--pull') -Display)
                    [void](Invoke-Compose -Arguments @('up', '-d') -Display)
                } else { [void](Invoke-Compose -Arguments @('up', '--build', '-d') -Display) }
            }
            Write-Log "容器已启动，最多等待 $TimeoutSeconds 秒检查实际可用性…"
            $timer = [Diagnostics.Stopwatch]::StartNew()
            $ready = $false
            while ($timer.Elapsed.TotalSeconds -lt $TimeoutSeconds) {
                $checks = Get-Readiness
                Show-Readiness $checks
                if ($checks.Web -and $checks.Api -and $checks.Worker) { $ready = $true; break }
                if ($checks.AuthError) { throw 'API 拒绝就绪检查。请确认 .env 的 SERVICE_TOKEN 与运行容器一致，再重新启动。' }
                Start-Sleep -Seconds 3
            }
            if (-not $ready) {
                Write-Log "就绪检查已超过 $TimeoutSeconds 秒，正在记录容器状态。"
                try { [void](Invoke-Compose -Arguments @('ps', '--all') -Display) }
                catch { Write-Log '暂时无法读取容器状态，请确认 Docker Desktop 仍在运行。' }
                throw "等待就绪超时（$TimeoutSeconds 秒）。容器已保留，便于查看日志；此时不能认为服务已启动成功。"
            }
            Write-Log "启动成功：$script:BaseUrl/"
            if ($script:EnvValues.ContainsKey('SERVICE_TOKEN') -and $script:EnvValues['SERVICE_TOKEN']) {
                Write-Log '当前配置了 SERVICE_TOKEN，默认网页不提供令牌输入；使用网页前需配置代理认证，或在仅本机部署时留空该配置后重启。'
            }
            if (-not $NoBrowser) {
                try { Start-Process "$script:BaseUrl/" }
                catch { Write-Log '浏览器未自动打开，请手动打开上方地址。' }
            }
        }
        'Stop' {
            [void](Invoke-Compose -Arguments @('down') -Display)
            Write-Log '本项目已停止，数据库与原文件数据卷均保留。再次双击 START-WINDOWS.cmd 可恢复运行。'
        }
        'Status' {
            [void](Invoke-Compose -Arguments @('ps', '--all') -Display)
            Write-Log "访问地址：$script:BaseUrl/"
            $checks = Get-Readiness
            Show-Readiness $checks
            if (-not ($checks.Web -and $checks.Api -and $checks.Worker)) { throw '当前服务尚未全部就绪。请启动服务或查看日志。' }
        }
        'Logs' { [void](Invoke-Compose -Arguments @('logs', '--no-color', '--tail', '100', 'api', 'worker', 'web', 'db') -Display) }
    }
} catch {
    $exitCode = 1
    Write-Log ('操作失败：' + $_.Exception.Message)
    Show-LogHelp
} finally {
    foreach ($key in $savedEnvironment.Keys) { [Environment]::SetEnvironmentVariable($key, $savedEnvironment[$key], 'Process') }
    if ($script:LogPath) { Write-Host ('本次日志：' + $script:LogPath) }
}
exit $exitCode
