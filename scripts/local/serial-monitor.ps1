#requires -Version 7.0
param(
    [Parameter(Mandatory)] [ValidatePattern('^COM[1-9][0-9]*$')] [string]$Port,
    [ValidateRange(1,86400)] [int]$Seconds = 120
)
$ErrorActionPreference = 'Stop'
if ($Port -notin [System.IO.Ports.SerialPort]::GetPortNames()) { throw "$Port 未连接" }
$dir = [IO.Directory]::CreateDirectory("$PSScriptRoot/../../logs")
$file = Join-Path $dir.FullName ("uart-{0}-{1}.log" -f $Port,(Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
$serial = [IO.Ports.SerialPort]::new($Port,1500000,'None',8,'One')
$serial.Handshake = 'None'
$serial.DtrEnable = $false
$serial.RtsEnable = $false
$serial.ReadTimeout = 200
$buffer = [byte[]]::new(16384)
$stream = $null
try {
    $serial.Open()
    $stream = [IO.File]::Open($file,'CreateNew','Write','Read')
    Write-Output "采集 $Seconds 秒，原始字节保存至 $file"
    $watch = [Diagnostics.Stopwatch]::StartNew()
    while ($watch.Elapsed.TotalSeconds -lt $Seconds) {
        try { $n = $serial.Read($buffer,0,$buffer.Length) }
        catch [TimeoutException] { continue }
        $stream.Write($buffer,0,$n)
    }
    Write-Output "收到 $($stream.Length) 字节"
} finally {
    if ($stream) { $stream.Dispose() }
    $serial.Dispose()
}
