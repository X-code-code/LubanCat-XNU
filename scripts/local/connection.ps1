#requires -Version 7.0
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProjectRoot = (Resolve-Path "$PSScriptRoot/../..").Path
$RemoteRoot = $env:CAT_REMOTE_ROOT
$Server = $env:CAT_SSH_SERVER
$WslServer = $env:CAT_WSL_SERVER
$WslDistro = if ($env:CAT_WSL_DISTRO) { $env:CAT_WSL_DISTRO } else { 'Ubuntu-22.04' }
$ExpectedHost = $env:CAT_EXPECTED_HOST
$ExpectedUser = $env:CAT_EXPECTED_USER
$ExpectedUid = $env:CAT_EXPECTED_UID
$ExpectedGid = $env:CAT_EXPECTED_GID
$ExpectedHome = $env:CAT_EXPECTED_HOME

$LocalConfig = Join-Path $PSScriptRoot 'connection.local.ps1'
if (Test-Path -LiteralPath $LocalConfig) {
    . $LocalConfig
}

if (-not $RemoteRoot -or -not $Server) {
    throw '请先复制 scripts/local/connection.local.ps1.example 为 connection.local.ps1，或设置 CAT_REMOTE_ROOT 与 CAT_SSH_SERVER'
}
if ($RemoteRoot -notmatch '^/[\w./-]+$') { throw '无效的远端根目录路径' }

$SshOptions = @('-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=10')
$UseWsl = [bool]$env:CATINTOSH_CONTROL_PATH
if ($UseWsl) {
    # 仅复用指定套接字。主连接结束后禁止自动退回其他认证方式。
    if ($env:CATINTOSH_CONTROL_PATH -notmatch '^/[\w./-]+$') { throw '无效的 WSL 套接字路径' }
    if (-not $WslServer) { throw '启用 CATINTOSH_CONTROL_PATH 时请设置 $WslServer 或 CAT_WSL_SERVER' }
    $Server = $WslServer
    $SshOptions += @('-o','BatchMode=yes','-o','ProxyCommand=false','-o',"ControlPath=$env:CATINTOSH_CONTROL_PATH")
}

function Invoke-CatTransport {
    param([ValidateSet('ssh','scp')] [string]$Program, [string[]]$Arguments)
    if ($UseWsl) {
        & wsl.exe -d $WslDistro --exec $Program @SshOptions @Arguments
    } else {
        & "$env:WINDIR\System32\OpenSSH\$Program.exe" @SshOptions @Arguments
    }
    if ($LASTEXITCODE -ne 0) { throw "$Program 退出码 $LASTEXITCODE" }
}

function Invoke-CatRemote([string]$Command) {
    $guard = 'set -eu; umask 077; '
    if ($ExpectedHost) {
        if ($ExpectedHost -notmatch '^[A-Za-z0-9._-]+$') { throw '无效的 ExpectedHost' }
        $guard += "test `"`$(hostname -s)`" = '$ExpectedHost'; "
    }
    if ($ExpectedUser -or $ExpectedUid -or $ExpectedGid) {
        if ($ExpectedUser -notmatch '^[A-Za-z0-9._-]+$' -or $ExpectedUid -notmatch '^[0-9]+$' -or $ExpectedGid -notmatch '^[0-9]+$') {
            throw 'ExpectedUser/ExpectedUid/ExpectedGid 需同时有效配置'
        }
        $guard += "test `"`$(id -un):`$(id -u):`$(id -g)`" = '${ExpectedUser}:${ExpectedUid}:${ExpectedGid}'; "
    }
    if ($ExpectedHome) {
        if ($ExpectedHome -notmatch '^/[\w./-]+$') { throw '无效的 ExpectedHome' }
        $guard += "test `"`$HOME`" = '$ExpectedHome'; "
    }
    Invoke-CatTransport ssh @($Server, ($guard + "cd '$RemoteRoot'; " + $Command))
}

function Get-CatRevision {
    $rev = git -C $ProjectRoot rev-parse --verify HEAD
    if ($LASTEXITCODE -or $rev -notmatch '^[0-9a-f]{40}$') { throw '无有效 Git 提交' }
    if ((git -C $ProjectRoot branch --show-current) -ne 'main') { throw '仅同步或构建 main' }
    if (git -C $ProjectRoot status --porcelain) { throw '工作区有未提交内容，拒绝继续' }
    if ($LASTEXITCODE) { throw '无法检查 Git 工作区' }
    return $rev
}
