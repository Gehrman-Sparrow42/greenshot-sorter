# Replace ShareX's HDR color correction with sharex_hdr\HdrToneMap.cs.
#
#   pwsh -File sharex_hdr\install.ps1            install or reinstall
#   pwsh -File sharex_hdr\install.ps1 -Restore   put the original files back
#
# Changes three files in the ShareX folder and keeps the originals as *.original. A running
# ShareX uses the change after its next start. A ShareX update removes it: run this again.
# Needs PowerShell 7 on the same .NET version as ShareX (7.7 for ShareX 22.5).
param(
    [string]$ShareXDir = "$env:LOCALAPPDATA\Programs\ShareX",
    [switch]$Restore,
    [switch]$Force  # Patch a ShareX version other than the tested one.
)
$ErrorActionPreference = 'Stop'
$testedVersion = '22.5.0'
$library = Join-Path $ShareXDir 'ShareX.ScreenCaptureLib.dll'
$manifest = Join-Path $ShareXDir 'ShareX.deps.json'
$fix = Join-Path $ShareXDir 'ShareX.HdrToneMap.dll'

Add-Type -Path "$PSScriptRoot\MethodRedirect.cs" -ReferencedAssemblies System.Reflection.Metadata,
    System.Collections.Immutable, System.Runtime, System.Linq, System.Memory, System.Collections

function Set-FileContent([string]$Path, [byte[]]$Bytes) {
    # A loaded DLL cannot be overwritten, but it can be renamed.
    Get-ChildItem -LiteralPath $ShareXDir -Filter "$(Split-Path $Path -Leaf).*.old" |
        Remove-Item -ErrorAction SilentlyContinue
    [IO.File]::WriteAllBytes("$Path.new", $Bytes)
    if (Test-Path -LiteralPath $Path) {
        Move-Item -LiteralPath $Path "$Path.$([guid]::NewGuid().ToString('N')).old"
    }
    Move-Item -LiteralPath "$Path.new" $Path
    Get-ChildItem -LiteralPath $ShareXDir -Filter "$(Split-Path $Path -Leaf).*.old" |
        Remove-Item -ErrorAction SilentlyContinue
}

$current = [IO.File]::ReadAllBytes($library)
$patched = [MethodRedirect]::IsPatched($current)

if ($Restore) {
    if (-not $patched) { Write-Output 'The ShareX files are already original.'; return }
    foreach ($path in $library, $manifest) {
        Set-FileContent $path ([IO.File]::ReadAllBytes("$path.original"))
        Remove-Item -LiteralPath "$path.original"
    }
    Write-Output 'Restored the original ShareX files. Restart ShareX to use them.'
    return
}

$version = (Get-Item -LiteralPath $library).VersionInfo.ProductVersion
if ($version -ne $testedVersion -and -not $Force) {
    throw "ShareX $version is not the tested $testedVersion. Check whether its HDR captures are still broken, then use -Force."
}
if (-not $patched) {
    Copy-Item -LiteralPath $library "$library.original" -Force
    Copy-Item -LiteralPath $manifest "$manifest.original" -Force
}

# Build and patch everything before touching the installed files. Add-Type cannot be used for
# the fix: it gives assemblies a random internal name, and .NET would not find this one.
$framework = Get-ChildItem -LiteralPath (Join-Path $PSHOME 'ref') -Filter 'System*.dll' | ForEach-Object FullName
$app = 'SharpGen.Runtime', 'SharpGen.Runtime.COM', 'Vortice.DirectX', 'Vortice.DXGI', 'Vortice.Direct3D11',
    'Vortice.Mathematics', 'SkiaSharp', 'ShareX.HelpersLib' | ForEach-Object { Join-Path $ShareXDir "$_.dll" }
$references = [Collections.Generic.List[Microsoft.CodeAnalysis.MetadataReference]]::new()
foreach ($path in @($framework) + $app) {
    $references.Add([Microsoft.CodeAnalysis.MetadataReference]::CreateFromFile($path))
}
$options = [Microsoft.CodeAnalysis.CSharp.CSharpCompilationOptions]::new([Microsoft.CodeAnalysis.OutputKind]::DynamicallyLinkedLibrary).
    WithAllowUnsafe($true).WithOptimizationLevel([Microsoft.CodeAnalysis.OptimizationLevel]::Release)
$tree = [Microsoft.CodeAnalysis.CSharp.CSharpSyntaxTree]::ParseText([IO.File]::ReadAllText("$PSScriptRoot\HdrToneMap.cs"))
$compilation = [Microsoft.CodeAnalysis.CSharp.CSharpCompilation]::Create('ShareX.HdrToneMap',
    [Microsoft.CodeAnalysis.SyntaxTree[]]@($tree), $references, $options)
$output = [IO.MemoryStream]::new()
$result = $compilation.Emit($output)
if (-not $result.Success) {
    throw "The fix does not compile against this ShareX:`n$(($result.Diagnostics | Where-Object Severity -eq Error) -join "`n")"
}
$fixBytes = $output.ToArray()
$libraryBytes = [MethodRedirect]::Patch([IO.File]::ReadAllBytes("$library.original"), 'HDRScreenCapture',
    'ApplyColorCorrection', 'ShareX.HdrToneMap', [version]'0.0.0.0', 'ShareX.HdrToneMap', 'HdrCapture', 'Apply')

# .NET only loads assemblies that the app's manifest lists.
$entry = '"ShareX.ScreenCaptureLib.dll": {'
$json = [IO.File]::ReadAllText("$manifest.original")
if (($json -split [regex]::Escape($entry)).Count -ne 2) { throw "Unexpected layout in $manifest" }
$json = $json.Replace($entry, "`"ShareX.HdrToneMap.dll`": {},`r`n          $entry")
$null = $json | ConvertFrom-Json -AsHashtable

Set-FileContent $fix $fixBytes
Set-FileContent $manifest ([Text.UTF8Encoding]::new($false).GetBytes($json))
Set-FileContent $library $libraryBytes
Write-Output "Installed the HDR fix in $ShareXDir. Restart ShareX to use it."
