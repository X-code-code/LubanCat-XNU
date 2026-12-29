#requires -Version 7.0
param([Parameter(Mandatory)] [ValidatePattern('^[a-f0-9]{32}$')] [string]$Run)
. "$PSScriptRoot/connection.ps1"
$rev = Get-CatRevision
$folder = "output/$rev/$Run"
Push-Location $ProjectRoot
try {
    if (Test-Path -LiteralPath $folder) { throw '结果已存在，拒绝覆盖' }
    [void][IO.Directory]::CreateDirectory("$ProjectRoot/$folder")
    $files = @('check.log','CatintoshProbe.efi','console.dtb','profile.json','lubancat4-profile.json')
    foreach ($name in (@('check.sha256') + $files)) {
        Invoke-CatTransport scp @("${Server}:$RemoteRoot/$folder/$name", "$folder/$name")
    }
    $sums = Get-Content "$folder/check.sha256"
    foreach ($name in $files) {
        $hash = (Get-FileHash "$folder/$name" -Algorithm SHA256).Hash
        if ($sums -notcontains "$hash  $name") { throw "$name 校验失败" }
        Write-Output "$name SHA256 $hash"
    }
    Write-Output "$ProjectRoot/$folder"
} finally { Pop-Location }
