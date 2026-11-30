# render-01: dual-socket Xeon Gold 6150 workstation with two RTX A6000s,
# Windows 11 (Testing/machines.json, configuration render01-gpu-A6000).
# Dot-source it before running the suite:
#
#   . C:\vv\Visualization_Vignettes\Testing\sites\render01\site.ps1
#   C:\vv\Visualization_Vignettes\Testing\record_local_run.ps1 <run-id> render01-gpu-A6000
#
# Installed 29 Nov 2026 from the official installers (checksums verified):
# ParaView 6.2.1 MPI build, VisIt 3.5.0, MS-MPI 10.1.3, ffmpeg 8.1.
# An older VisIt 3.4.1 on F:\ is on PATH: the suite uses VISIT_PATH, never it.
$env:PARAVIEW_PATH = 'C:\Program Files\ParaView 6.2.1\bin'
$env:VISIT_PATH = 'C:\Program Files\LLNL\VisIt3.5.0'
# MS-MPI's own mpiexec; HPC Pack 2008 R2's older one is also installed.
$env:MSMPI_BIN = 'C:\Program Files\Microsoft MPI\Bin\'
# ex02 to ex04 encode their frames with ffmpeg.
$env:PATH = 'C:\Program Files\ffmpeg\bin;' + $env:PATH
# The suite's Python packages (pandas, numpy, pillow, matplotlib, psutil).
$env:PYTHON = 'C:\vv\venv\Scripts\python.exe'
