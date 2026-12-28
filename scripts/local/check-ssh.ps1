#requires -Version 7.0
. "$PSScriptRoot/connection.ps1"
Invoke-CatRemote 'hostname; id; stat -c "%a %n" "$HOME"; pwd; grep Cpus_allowed_list /proc/self/status; git --version'
