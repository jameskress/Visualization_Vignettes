# Record one tagged run of both suites on a Windows workstation, the way the
# history expects: every gate, REPEAT records per vignette. The Windows
# counterpart of record_local_run.sh (render-01, 30 Nov 2026).
#
#   . Testing\sites\render01\site.ps1        # PARAVIEW_PATH, VISIT_PATH, PYTHON
#   Testing\record_local_run.ps1 render01-gpu-A6000-2026-11-30 render01-gpu-A6000
#   $env:REPEAT = 5; Testing\record_local_run.ps1 ...   runs per vignette (default 3)
#
# Differences from the bash script:
#   * no Xvfb wrapper for VisIt ex11: Windows renders without an X server,
#     over SSH too (pvbatch gets the GPU with no desktop session);
#   * the load average does not exist on Windows; the CPU's current load is
#     printed instead, for the same purpose (is the machine idle?).
# Run it on an otherwise idle machine. A record with the same run id is
# removed first, so re-running replaces it.
param(
    [Parameter(Mandatory = $true)][string]$RunId,
    [Parameter(Mandatory = $true)][string]$Machine
)
$ErrorActionPreference = 'Stop'
$repeat = if ($env:REPEAT) { $env:REPEAT } else { '3' }
if ($repeat -notmatch '^[0-9]+$' -or [int]$repeat -lt 1) {
    Write-Error "REPEAT must be a positive integer, got '$repeat'"; exit 2
}
foreach ($v in 'PARAVIEW_PATH', 'VISIT_PATH') {
    if (-not (Test-Path env:$v)) { Write-Error "set $v (see Testing\sites\<site>\site.ps1)"; exit 2 }
}
$python = if ($env:PYTHON) { $env:PYTHON } else { 'python' }
$pvVersion = ((& "$env:PARAVIEW_PATH\pvbatch.exe" --version 2>$null) -split '\s+')[-1]
$visitVersion = ([regex]::Match(((& "$env:VISIT_PATH\visit.exe" -version 2>&1) -join ' '), '\d+\.\d+\.\d+')).Value
Set-Location $PSScriptRoot
$load = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average
"machine=$Machine run_id=$RunId repeat=$repeat paraview=$pvVersion visit=$visitVersion cpu_load=$load%"
& $python manage_metrics.py --remove-run $RunId -y *> $null
if ($LASTEXITCODE -eq 0) { 'removed an earlier record with this id' }
$ErrorActionPreference = 'Continue'
"=== ParaView $(Get-Date)"
& $python test_suite.py ..\ --test_type ParaView --paraview_version $pvVersion --machine_name $Machine --run-id $RunId --repeat $repeat --timeout 1800 *> "record_${RunId}_paraview.log"
"ParaView exit=$LASTEXITCODE"
"=== VisIt $(Get-Date)"
& $python test_suite.py ..\ --test_type VisIt --visit_version $visitVersion --machine_name $Machine --run-id $RunId --repeat $repeat --timeout 1800 *> "record_${RunId}_visit.log"
"VisIt exit=$LASTEXITCODE"
foreach ($t in 'ParaView', 'VisIt') {
    $d = Get-Content "${t}_${Machine}_summary_report.json" | ConvertFrom-Json
    $bad = @($d.test_results.PSObject.Properties | Where-Object {
        $v = $_.Value
        -not ($v.run_succeeded -and $v.image_comparison_passed -and $v.text_comparison_passed -and $v.numeric_comparison_passed)
    } | ForEach-Object Name)
    "{0}: {1} vignettes, gates failing on {2}" -f $t, @($d.test_results.PSObject.Properties).Count, $(if ($bad) { $bad -join ', ' } else { 'none' })
}
"=== done $(Get-Date). Review the lines above, then commit the performance_metrics_${Machine}.json files."
