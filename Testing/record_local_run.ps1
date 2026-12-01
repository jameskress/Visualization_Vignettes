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
# Under 'Stop' a plain Write-Error ends the script before the exit 2 after
# it, so every validation message below continues and exits 2 itself.
$repeat = if ($env:REPEAT) { $env:REPEAT } else { '3' }
if ($repeat -notmatch '^[0-9]+$' -or [int]$repeat -lt 1) {
    Write-Error -ErrorAction Continue "REPEAT must be a positive integer, got '$repeat'"; exit 2
}
foreach ($v in 'PARAVIEW_PATH', 'VISIT_PATH') {
    if (-not (Test-Path env:$v)) { Write-Error -ErrorAction Continue "set $v (see Testing\sites\<site>\site.ps1)"; exit 2 }
}
$python = if ($env:PYTHON) { $env:PYTHON } else { 'python' }
$pvVersion = if (Test-Path -LiteralPath "$env:PARAVIEW_PATH\pvbatch.exe") {
    ((& "$env:PARAVIEW_PATH\pvbatch.exe" --version 2>$null) -split '\s+')[-1]
} else { $null }
# visit.exe -version prints nothing on Windows (render-01, 30 Nov 2026: the
# first recorded run read an empty version and the VisIt suite refused to
# start); the executable's file version is 3.5.0, so read that first.
$visitVersion = (Get-Item -ErrorAction SilentlyContinue -LiteralPath "$env:VISIT_PATH\visit.exe").VersionInfo.ProductVersion
if (-not $visitVersion -and (Test-Path -LiteralPath "$env:VISIT_PATH\visit.exe")) {
    $visitVersion = ([regex]::Match(((& "$env:VISIT_PATH\visit.exe" -version 2>&1) -join ' '), '\d+\.\d+\.\d+')).Value
}
if (-not $pvVersion -or -not $visitVersion) {
    Write-Error -ErrorAction Continue "could not read the tool versions (paraview='$pvVersion' visit='$visitVersion')"; exit 2
}
Set-Location $PSScriptRoot
$load = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average
"machine=$Machine run_id=$RunId repeat=$repeat paraview=$pvVersion visit=$visitVersion cpu_load=$load%"
& $python manage_metrics.py --remove-run $RunId -y *> $null
if ($LASTEXITCODE -eq 0) { 'removed an earlier record with this id' }
$ErrorActionPreference = 'Continue'
# A suite that stops before writing its summary must not leave the previous
# run's summary to be read below as this run's.
foreach ($t in 'ParaView', 'VisIt') { Remove-Item -ErrorAction SilentlyContinue "${t}_${Machine}_summary_report.json" }
"=== ParaView $(Get-Date)"
& $python test_suite.py ..\ --test_type ParaView --paraview_version $pvVersion --machine_name $Machine --run-id $RunId --repeat $repeat --timeout 1800 *> "record_${RunId}_paraview.log"
$pvExit = $LASTEXITCODE  # read at once: the next native command replaces it
"ParaView exit=$pvExit"
"=== VisIt $(Get-Date)"
& $python test_suite.py ..\ --test_type VisIt --visit_version $visitVersion --machine_name $Machine --run-id $RunId --repeat $repeat --timeout 1800 *> "record_${RunId}_visit.log"
$visitExit = $LASTEXITCODE
"VisIt exit=$visitExit"
foreach ($t in 'ParaView', 'VisIt') {
    $report = "${t}_${Machine}_summary_report.json"
    if (-not (Test-Path $report)) { "${t}: no summary report: the suite stopped before writing one (see record_${RunId}_$($t.ToLower()).log)"; continue }
    $d = Get-Content $report | ConvertFrom-Json
    $bad = @($d.test_results.PSObject.Properties | Where-Object {
        $v = $_.Value
        -not ($v.run_succeeded -and $v.image_comparison_passed -and $v.text_comparison_passed -and $v.numeric_comparison_passed -and $v.csv_comparison_passed)
    } | ForEach-Object Name)
    $flags = @($d.significant_performance_changes | ForEach-Object {
        $p = $_.PSObject.Properties | Select-Object -First 1
        "({0}, {1:N0}%)" -f $p.Name, $p.Value.percent_change
    })
    $slow = @($d.slow_storage | ForEach-Object { ($_.PSObject.Properties | Select-Object -First 1).Name })
    $unprobed = @($d.storage_probe_unavailable).Count
    "{0}: {1} vignettes, gates failing on {2}, performance flags {3}, slow storage before {4}, storage not probed for {5}" -f $t, @($d.test_results.PSObject.Properties).Count, $(if ($bad) { $bad -join ', ' } else { 'none' }), $(if ($flags) { $flags -join ' ' } else { 'none' }), $(if ($slow) { $slow -join ', ' } else { 'none' }), $unprobed
}
"=== done $(Get-Date). Review the lines above, then commit the performance_metrics_${Machine}.json files."
# Non-zero when either suite failed, so a caller (a scheduled task) sees it.
if ($pvExit -ne 0) { exit $pvExit }
exit $visitExit
