#requires -Version 7.0
. "$PSScriptRoot/connection.ps1"
$rev = Get-CatRevision
$nonce = [guid]::NewGuid().ToString('N')
$bundle = "build/$nonce.bundle"
Push-Location $ProjectRoot
try {
    [void][IO.Directory]::CreateDirectory("$ProjectRoot/build")
    git bundle create $bundle HEAD
    if ($LASTEXITCODE) { throw '生成 Git bundle 失败' }
    $digest = (Get-FileHash -Algorithm SHA256 $bundle).Hash.ToLowerInvariant()
    Invoke-CatRemote 'mkdir -p incoming snapshots output build third_party'
    Invoke-CatTransport scp @($bundle, "${Server}:$RemoteRoot/incoming/$nonce.bundle")
    $install = @'
set -eu
test "$(sha256sum incoming/<id>.bundle | cut -d" " -f1)" = <sha>
snap=snapshots/<rev>
if test ! -e "$snap"; then
    tmp="incoming/<id>.tree"
    git clone --quiet --no-checkout incoming/<id>.bundle "$tmp"
    git -C "$tmp" checkout -q --detach <rev>
    git -C "$tmp" remote remove origin
    mv -Tn "$tmp" "$snap"
fi
test "$(git -C "$snap" rev-parse HEAD)" = <rev>
test -z "$(git -C "$snap" status --porcelain --ignored)"
echo "snapshot OK <rev>"
'@
    Invoke-CatRemote ($install.Replace('<id>',$nonce).Replace('<sha>',$digest).Replace('<rev>',$rev).Replace("`r",''))
} finally {
    if (Test-Path -LiteralPath $bundle) { Remove-Item -LiteralPath $bundle }
    Pop-Location
}
