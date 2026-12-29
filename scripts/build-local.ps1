#requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$MentalOmega,
    [Parameter(Mandatory)][string]$Vera,
    [Parameter(Mandatory)][string]$Engine,
    [Parameter(Mandatory)][string]$Destination,
    [string]$Python = 'python.exe',
    [string]$Cecil
)
$ErrorActionPreference = 'Stop'
if (-not $IsWindows) { throw 'Requires Windows x64.' }
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$arguments = @($MentalOmega, $Vera, $Engine, $Destination, $csc)
if ($Cecil) { $arguments += (Resolve-Path -LiteralPath $Cecil).Path }
& $Python -B -X utf8 "$PSScriptRoot/assemble.py" @arguments
if ($LASTEXITCODE -ne 0) { throw 'Assembly failed. Read the error above and retry in a new destination.' }
