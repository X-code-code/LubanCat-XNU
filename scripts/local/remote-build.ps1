#requires -Version 7.0
. "$PSScriptRoot/connection.ps1"
$rev = Get-CatRevision
$run = [guid]::NewGuid().ToString('N')
$command = @'
set -euo pipefail
base=$PWD
cd "snapshots/<rev>"
test "$(git rev-parse HEAD)" = <rev>
test -z "$(git status --porcelain --ignored)"
mkdir -p "$base/output/<rev>"
mkdir "$base/output/<rev>/<run>"
export CAT_ROOT="$base" OUT="$base/output/<rev>/<run>"
export CUDA_VISIBLE_DEVICES="" MAKEFLAGS=-j6 CMAKE_BUILD_PARALLEL_LEVEL=6
export OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 MKL_NUM_THREADS=4 WORKSPACE="$HOME/workspace"
export PATH="$base/toolchain/local/usr/lib/llvm-18/bin:$base/toolchain/local/usr/bin:$HOME/.local/bin:$PATH"
export LD_LIBRARY_PATH="$base/toolchain/local/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
make -j6 check 2>&1 | tee "$OUT/check.log"
cd "$OUT"
sha256sum check.log CatintoshProbe.efi console.dtb profile.json lubancat4-profile.json > check.sha256
echo "run <run>"
'@
$script = $command.Replace('<rev>',$rev).Replace('<run>',$run).Replace("`r",'')
Invoke-CatRemote ("bash -c '" + $script + "'")
