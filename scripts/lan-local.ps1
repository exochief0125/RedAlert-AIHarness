#requires -Version 7.0
# Optional LAN integration for the local, staged English 3.3.6 client only.
param([Parameter(Mandatory)][string]$Install, [Parameter(Mandatory)][string]$Cecil)
$ErrorActionPreference = 'Stop'
Add-Type -Path $Cecil
$resources = Join-Path $Install 'Tools/Template/Resources'
if ((Test-Path -LiteralPath (Join-Path $Install 'Client')) -or
    -not (Test-Path -LiteralPath (Join-Path $Install 'Launcher.ini'))) {
    throw 'Expected a fresh build-local.ps1 staging directory.'
}
$known = @{
    'clientdx.exe' = '797F4C150075543D78FD8D07E6DC0ABD2F7C50DDBB74F83BABAF8334F36577F3'
    'clientogl.exe' = '9AEF6FD6838200D5F25AA8D65A16A1475799AD200C46405E89FF957F7867F970'
    'clientxna.exe' = '26F36BC85F3985C5E7788525999534A0FE6693DF564629CEFA773DB760AEC88A'
}
function Get-LocalLobbyPort($Module, $Port) {
    foreach ($type in $Module.GetTypes()) {
        if ($type.Name -notin 'LANGameLobby','LANGameLoadingLobby','LANLobby') { continue }
        foreach ($method in $type.Methods) {
            foreach ($instruction in $method.Body.Instructions) {
                if ($instruction.OpCode.Code -eq 'Ldc_I4' -and $instruction.Operand -eq $Port) {
                    $instruction
                }
            }
        }
    }
}

foreach ($name in $known.Keys) {
    $file = Join-Path $resources $name
    if ((Get-FileHash -LiteralPath $file).Hash -ne $known[$name]) {
        throw "Unsupported client version for LAN mode ($name). Use clean 3.3.6 files or omit -Cecil."
    }
    $module = [Mono.Cecil.ModuleDefinition]::ReadModule($file)
    $tmp = "$file.new"
    try {
        # The offline co-op lobby has its own discovery ports. Game traffic is unchanged.
        foreach ($pair in @{1232=31232;1233=31233}.GetEnumerator()) {
            foreach ($instruction in (Get-LocalLobbyPort $module $pair.Key)) {
                $instruction.Operand = [int]$pair.Value
            }
        }
        $base = $module.GetTypes() | Where-Object Name -eq GameLobbyBase
        $lan = $module.GetTypes() | Where-Object Name -eq LANGameLobby
        $body = ($base.Methods | Where-Object Name -eq Initialize).Body
        $key = $body.Instructions | Where-Object { $_.Operand -is [string] -and $_.Operand -eq 'CheckBoxes' }
        if (@($key).Count -ne 1 -or $key.Previous.Operand.Name -ne '_iniSectionName') {
            throw 'Unexpected lobby settings layout'
        }
        # Keep CnCNet and ordinary skirmish on their existing option lists.
        $il = $body.GetILProcessor()
        $op = [Mono.Cecil.Cil.OpCodes]
        $il.InsertBefore($key,$il.Create($op::Ldarg_0))
        $il.InsertBefore($key,$il.Create($op::Isinst,$lan))
        $il.InsertBefore($key,$il.Create($op::Brfalse_S,$key))
        $il.InsertBefore($key,$il.Create($op::Ldstr,'LANCheckBoxes'))
        $il.InsertBefore($key,$il.Create($op::Br_S,$key.Next))
        $module.Write($tmp)
    } finally { $module.Dispose() }
    $check = [Mono.Cecil.ModuleDefinition]::ReadModule($tmp)
    try {
        $base = $check.GetTypes() | Where-Object Name -eq GameLobbyBase
        $keys = ($base.Methods | Where-Object Name -eq Initialize).Body.Instructions |
            Where-Object { $_.Operand -is [string] -and $_.Operand -eq 'LANCheckBoxes' }
        if (@($keys).Count -ne 1 -or @(Get-LocalLobbyPort $check 31233).Count -ne 7 -or
            @(Get-LocalLobbyPort $check 31232).Count -ne 3) { throw "Invalid LAN options in $name" }
    } finally { $check.Dispose() }
    [IO.File]::Move($tmp,$file,$true)
}
