# Build the unofficial RedAlert-AIHarness engine in a dedicated Windows checkout.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Source,
    [switch]$ApplyOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$base = 'ecf6c1dad2b9a7dd8435761939ca5fca2ba80e7d'
$baseTree = 'ff12d0ad5428ae09bacf8cc71432cc2d1bce3622'
$expectedTree = 'd97c25007644d6e666e1d61e3d29934f41b58aab'
$expectedPatch = 'e38aecb1a48ba7542997a426e63a1f4fd0a8b55b30494c09305ef3a2b6f9e0fa'
$patch = Join-Path $PSScriptRoot 'ai-harness.patch'

function Invoke-EngineGit {
    & git @args
    if ($LASTEXITCODE -ne 0) { throw "Git failed: $($args[0])" }
}

if ((Get-FileHash -LiteralPath $patch -Algorithm SHA256).Hash -ne $expectedPatch) {
    throw 'Unexpected patch checksum. Check the downloaded file and its line endings.'
}
if ($env:GIT_DIR -or $env:GIT_WORK_TREE -or $env:GIT_INDEX_FILE) {
    throw 'Clear Git directory, working tree and index overrides before running this script.'
}
Push-Location -LiteralPath $Source
try {
    if ((Invoke-EngineGit rev-parse --show-prefix) -or (Invoke-EngineGit rev-parse HEAD) -ne $base) {
        throw "Use a dedicated upstream checkout at $base and pass its root to -Source."
    }
    if ((Invoke-EngineGit diff --name-only) -or (Invoke-EngineGit ls-files --others --exclude-standard)) {
        throw 'Source has unstaged changes or untracked files. Use a clean clone.'
    }
    $tree = Invoke-EngineGit write-tree
    if ($tree -eq $baseTree) {
        Invoke-EngineGit apply --check --index --whitespace=error-all $patch
        Invoke-EngineGit apply --index --whitespace=error-all $patch
        $tree = Invoke-EngineGit write-tree
    }
    if ($tree -ne $expectedTree) {
        throw "Expected source tree $expectedTree but found $tree. Use a clean clone."
    }
    Write-Host "Verified patched source tree $tree"
    if ($ApplyOnly) { return }

    & python -m tools.cargo_run -- build --locked --profile fast --no-default-features --bin vera20k | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'Engine build failed.' }
    $exe = & python -m tools.cargo_run --resolve vera20k --profile fast
    if ($LASTEXITCODE -ne 0 -or !$exe -or !(Test-Path -LiteralPath $exe -PathType Leaf)) {
        throw 'Could not resolve the built executable.'
    }
    (Resolve-Path -LiteralPath $exe).ProviderPath
} finally {
    Pop-Location
}
