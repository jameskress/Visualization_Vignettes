import math
import mmap
import os
import re
import xml.etree.ElementTree as ET
import argparse
import collections
import hashlib
import json
import shutil
import subprocess
import sys

# =============================================================================
# CONFIGURATION: SYSTEM SPECIFICS (Shaheen III)
# =============================================================================
SYSTEM_CONFIG = {
    "account": "k01",
    "partition": "workq",
    "constraints": "",
    "cores_per_node": 192,
    "mpi_per_node": 64,  # 64 ranks for Simulation
    "omp_threads": 3,  # 3 threads for Simulation
    # CPUs per simulation rank on its srun line (Paper 2): 6 hardware threads,
    # that is 3 whole cores, so each socket's 32 ranks occupy every third
    # core, spread over all 96 cores of the socket (sites/shaheen/README.md,
    # "Simulation rank placement"). Paper 1 keeps omp_threads (3), as it ran.
    "sim_cpus_per_task": 6,
    "time_limit": "2:00:00",
}

# =============================================================================
# GLOBAL SETTINGS
# =============================================================================
GLOBAL_SETTINGS = {
    "init_steps": 65000,
    "init_burn_in": 0,
    "run_steps": 41,  # Paper 2 runs
    "paper1_run_steps": 501,  # Paper 1 (WOIV 2026), unchanged (#71)
    "plotgap": 20,
    "output_type": "adhoc",
    # At INFO every rank writes a line to stderr each step. At 512 nodes srun
    # cannot drain them: a 501-step run took two more minutes to end, and a
    # 2501-step run stalled (30 Dec 2026).
    "logging_level": "WARNING",
}

INIT_NODE_MAP = {1024: 8, 2048: 64, 4096: 1024, 8192: 2048}

# Repeats: every measured run (not Paper 1, not the initialisations) is
# generated REPEATS times as <id>_r01 ... so one abnormal run (a noisy node,
# a busy file system) shows up against the others; corpus_index.py reports
# each configuration's median and flags outliers. --repeats overrides it.
REPEATS = 3
# Shaheen's workq caps a job at 2048 nodes; larger jobs ask for QoS ex
# (up to 4608 nodes). James's standing OK covers about 3500 nodes, and the
# 3536-node 3328 + 208 layout (tested 21 Nov 2026); above that every run
# needs his approval, which orchestrate.py enforces.
WORKQ_MAX_NODES = 2048
LARGE_RUN_QOS = "ex"
# Start-up (MPI wire-up, SST connection, Catalyst/Python import) grows with
# the node count; runs above the workq cap get at least this long.
LARGE_RUN_MIN_TIME = "1:00:00"

# =============================================================================
# DEFINITIONS (Strong/Weak Scaling & New Sweeps)
# =============================================================================
# 2048 and 3072 need --qos=ex (workq caps a job at 2048 nodes); 3072 is
# exactly 12 of Shaheen's 256-node dragonfly groups. Node counts that are not
# a power of two split L unevenly by at most one cell per rank (#12).
STRONG_SCALING_NODES = [256, 1024, 2048, 3072, 3328, 4096]
STRONG_GRID = 4096

WEAK_SCALING_CONFIGS = [(8, 1024), (64, 2048), (512, 4096), (4096, 8192)]

TRANSIT_CONFIGS = [
    ("small", 64, 2048, 4),  # Weak Scaling Start (16:1)
    ("compressed", 512, 4096, 32),  # Strong Scaling Start (16:1)
    ("hero", 4096, 8192, 256),  # Weak/Strong Scaling End (16:1)
    # 8192^3 strong scaling below the hero run, within the ~3500-node limit
    # James allows without asking (21 Nov 2026): 12 dragonfly groups + 192.
    ("hero3072", 3072, 8192, 192),  # 16:1
]

TRANSIT_SWEEP_CONFIGS = [
    ("sweep_64", 4096, 8192, 64),  # 64:1
    ("sweep_128", 4096, 8192, 128),  # 32:1
    # 256 staging nodes is the "hero" run above; the sweep reuses it.
    ("sweep_384", 4096, 8192, 384),  # ~10:1
]

# Ascent volume samples per cell crossed by a ray (a cost/quality knob;
# --volume-samples-per-cell overrides it).
VOLUME_SAMPLES_PER_CELL = 9.0
# How the in transit reader splits the domain among its ranks: "brick" (a 3D
# grid aligned with the simulation's blocks, so each reader reads whole
# writer blocks from far fewer writers; the default since 16 Nov 2026) or
# "slab" (even slabs along the slowest axis, the original layout of every
# earlier run). With the shared planes exchanged, brick was faster at every
# size and pipeline measured, for both backends, and fits the Catalyst
# isosurface at 512 + 32 that runs out of memory with slabs (sites/shaheen/
# README.md, "Reader decomposition"). --reader-decomposition overrides it.
READ_DECOMPOSITION = "brick"
# How each reader piece gets the plane it shares with the next piece:
# "exchange" (read only the owned box, take the plane from the neighbouring
# reader over MPI) or "read" (read it from the writers, as before; on a brick
# ADIOS2 then sends a whole writer block for each strided plane).
# --reader-shared-planes overrides it.
READER_SHARED_PLANES = "exchange"
# Diagnostics for the SST write path (ADIOS2 #5272), both off by default:
# --adios-endstep-barrier puts an MPI_Barrier before each EndStep, timed as
# the writer's endstep_barrier, so its io timer is the engine's own time;
# --adios-queue-full-policy Discard lets the writer drop steps instead of
# blocking on a full queue, to take the readers out of its EndStep.
ADIOS_ENDSTEP_BARRIER = False
QUEUE_FULL_POLICY = "Block"

# #72 step 1: SST transport x reader x launch x fan-in, small and short.
# Fan-in is in tasks (64 simulation and 8 reader ranks per node):
# 8 + 4 nodes is 512:32 = 16:1, 64 + 4 nodes is 4096:32 = 128:1.
XPORT_CONFIGS = [("f016", 8, 1024, 4), ("f128", 64, 2048, 4)]
XPORT_TRANSPORTS = ["RDMA", "MPI"]
XPORT_LAUNCHES = ["mpmd", "steps"]  # one MPMD srun, or two srun steps sharing a job VNI
XPORT_RUN_STEPS = 101  # 6 outputs at plotgap 20
XPORT_TIME_LIMIT = "0:30:00"  # a hang must not hold the nodes for hours

# #72 step 2: scale the step 1 survivor (RDMA) at 4096^3 from the existing
# checkpoint. Fan-in 128:1 in tasks (16 simulation nodes per staging node),
# which ran cleanly in step 1. 1024 + 64 is the largest power-of-two
# simulation that fits the per-user node cap (about 2048) with its readers.
# Extended past the 2048-node per-job cap with --qos=ex (21 Nov 2026).
SCALE_CONFIGS = [
    (256, 16),
    (512, 32),
    (1024, 64),
    (2048, 128),
    (3072, 192),
    # 13 dragonfly groups + 208 readers = 3536 nodes, just over the ~3500
    # James allows; it ran cleanly on 21 Nov 2026 (job 16126972), so he
    # accepts it.
    (3328, 208),
]  # (simulation, staging) nodes
SCALE_GRID = 4096
SCALE_LAUNCHES = ["mpmd", "steps"]
SCALE_RUN_STEPS = 101
SCALE_TIME_LIMIT = "0:45:00"

# ADIOS2 transport at scale (Paper 2, ADIOS2 #5272 follow-up): the readonly
# reader backend, which reads each step and does nothing else, so the times
# are SST's alone. (simulation nodes, staging nodes, SST QueueLimit).
# 1920 + 128 (122880 writers) is the largest real layout within the 2048-node
# per-job cap; the whole machine waits for a maintenance window.
ADIOS_SWEEP_GRID = 4096
ADIOS_SWEEP_CONFIGS = [
    (256, 16, 1),  # scaling at 128 writers per reader
    (512, 32, 1),
    (1024, 64, 1),
    (1920, 128, 1),
    (2048, 128, 1),  # --qos=ex from here (21 Nov 2026)
    (3072, 192, 1),
    (3328, 208, 1),  # 3536 nodes, tested 21 Nov 2026 (job 16126972)
    (1024, 16, 1),  # reader count at 1024 simulation nodes
    (1024, 32, 1),
    (1024, 128, 1),
    (512, 32, 2),  # QueueLimit 2 against 1
    (1920, 128, 2),
]
ADIOS_SWEEP_RUN_STEPS = 101
ADIOS_SWEEP_TIME_LIMIT = "0:45:00"

# Reader cost study: each in transit pipeline (slices, volume, isosurface)
# for Ascent and Catalyst, RDMA, one MPMD srun, at the f128 size and along
# the step 2 scaling ladder (sites/shaheen/README.md, "In transit reader
# costs"). (name, simulation nodes, grid, staging nodes).
PIPE_CONFIGS = [
    ("f128", 64, 2048, 4),
    ("s256", 256, 4096, 16),
    ("s512", 512, 4096, 32),
    ("s1024", 1024, 4096, 64),
    ("s2048", 2048, 4096, 128),  # --qos=ex (21 Nov 2026)
    ("s3072", 3072, 4096, 192),
    ("s3328", 3328, 4096, 208),  # 3536 nodes
]
PIPE_RUN_STEPS = 101  # 6 outputs at plotgap 20
PIPE_TIME_LIMIT = "0:45:00"
# Ascent's per-filter timings (ascent_options.yaml `timings`); off by default
# because Ascent writes one file per rank. --ascent-timings turns it on.
ASCENT_TIMINGS = False

# Run the in transit reader on both hardware threads of its 24 cores (48
# OpenMP threads) instead of one. At f128, Ascent: isosurface -0.54 s/step,
# volume -0.12, slices -0.05; Catalyst: isosurface -0.52, slices -0.05,
# volume -0.03, frames bit-identical (sites/shaheen/README.md, "In transit
# reader costs"). On by default for testing (James, 16 Nov 2026);
# --no-reader-smt turns it off. Paper 1 jobs never get it (reader_smt).
READER_SMT = True

# Ascent 0.9.6 renders in 1024 x 1024 tiles by default. At our 2048^2 images
# that only adds cost: with brick, plane exchange and SMT, the isosurface
# took 10.08 -> 5.59 s/step untiled at 512 + 32 nodes and 5.14 -> 2.90 at
# 1024 + 64, slices 5 to 7% less, volume unchanged; compositing is the same
# and only silhouette-edge pixels differ (sites/shaheen/README.md, "In
# transit reader costs"). So every Paper 2 Ascent render turns it off and the
# run's settings record it (ascent_tiled_rendering); Paper 1's templates stay
# as they ran (#71). --ascent-tiled-rendering turns tiling back on.
ASCENT_TILED_RENDERING = False

# The in transit reader's allocator: never mmap, never trim. The job-wide
# MALLOC_MMAP_THRESHOLD_ (32 MiB) makes every larger block an mmap that is
# unmapped when freed, so each step the reader faulted the same memory in
# again: the Ascent isosurface took 7.8 M minor faults (about 30 GB) and
# 41 s of system CPU per rank per step, the slices about 2 GB. With these the
# heap keeps freed blocks for the next step: isosurface 8.7 -> 6.5 s/step and
# slices 3.8 -> 3.0 s/step at f128, at the cost of a higher RSS
# (sites/shaheen/README.md, "In transit reader costs"). Every backend's
# reader gets it (reader_env), so comparisons stay fair; the simulation does
# not, and neither do Paper 1's jobs, which keep the setup they ran with (#71).
READER_MALLOC_ENV = "MALLOC_MMAP_MAX_=0 MALLOC_TRIM_THRESHOLD_=137438953472"

# Catalyst implementation loaded by every job (catalyst_lib_path, and its
# lib/ on LD_LIBRARY_PATH). --bin-path must be a Gray-Scott build against the
# same ParaView: the jobs load both into one process. Runs written before
# 17 Nov 2026 used the 6.0.1 superbuild (LEGACY_CATALYST_LIB_PATH), runs
# written from 17 to 29 Nov 2026 the stock 6.2.1 superbuild
# (software/paraview-6.2.1-gcc13-build). Since 29 Nov 2026 it is the same
# 6.2.1 superbuild with patches/paraview-6.2.1-blocksort.patch: stock VTK
# orders the ranks for translucent compositing with an O(P^3) sort, about
# 50 s per frame at 4,096 ranks and 40 min at 16,384, so inline Catalyst
# volume runs timed out from 256 nodes (sites/shaheen/README.md, "ParaView").
# The patched sort gives the same order, so the same images.
LEGACY_CATALYST_LIB_PATH = "/scratch/kressjm/Visualization_Vignettes/software/paraview-build/install/lib/catalyst"
CATALYST_LIB_PATH = "/scratch/kressjm/Visualization_Vignettes/software/paraview-6.2.1-gcc13-blocksort-build/install/lib/catalyst"

# The compiler every library of ours in a run must come from (MODULES.sh:
# gcc-native/13.2, GCC 13.3.1). Each job checks its two programs' libraries
# against it (library_provenance.py), and so does the generator for
# --bin-path; sites/shaheen/README.md, "Build provenance".
EXPECTED_COMPILER = "gcc-13"

# --catalyst-stage: copy ParaView's lib/ to node-local disk on the reader
# nodes before the run, and load Catalyst from there. The first Catalyst
# step is mostly Python and VTK paging their .so files in from Lustre: at
# 512 + 32 nodes the slices' step 0 took 23.4 to 26.4 s from Lustre and 2.8
# to 2.9 s staged, the isosurface's 44.7 to 51.7 s and 22.1 to 23.7 s, with
# identical frames (sites/shaheen/README.md, "Catalyst node-local staging").
# catalyst_lib_path stays the Lustre install, which names the build the run
# used; the stage is recorded beside it (catalyst_stage). The reader must be
# built with GS_READER_RUNPATH=ON, or its DT_RPATH keeps loading part of
# ParaView from Lustre. The tarball is made once per ParaView install by
# sites/shaheen/build-catalyst-stage.sh. Methods: "tar" (each reader node
# reads the tarball from Lustre), "sbcast" (Slurm fans it out to the reader
# nodes), "auto" (tar below CATALYST_STAGE_SBCAST_MIN_NODES reader nodes,
# sbcast from there), "off". At 32 reader nodes tar took 1.2 to 3.9 s and
# sbcast 8.3 to 8.8 s; tar reads the tarball once per node from Lustre and
# sbcast fans it out in a tree, so sbcast should win at some larger count.
# The threshold is an estimate until it is timed at 64 to 208 reader nodes.
# Inline runs (CATALYST_STAGE_INLINE) copy to all their nodes, so "auto" takes
# sbcast for them from 128 nodes; "tar" is the method measured on 256.
CATALYST_STAGE = "off"
# --transit-data-overwrite: in transit Catalyst (catalyst_io) and Ascent data
# runs have the reader overwrite its last output instead of writing one per
# step, as the simulation's own writers do with overwrite_last_step. The
# 8192^3 hero data runs write 25 TB or more per run otherwise, more than
# /scratch holds. The simulation's ADIOS2 SST output and the reader's
# adios_writer backend are unchanged: their overwrite closes and reopens the
# engine each step. Off by default.
TRANSIT_DATA_OVERWRITE = False
CATALYST_STAGE_SBCAST_MIN_NODES = 128
# --catalyst-stage-inline: with --catalyst-stage, also stage the inline
# Catalyst runs, on all their nodes. Set-up plus the first output took 62 s
# from Lustre and 4 s staged at 256 nodes, with identical images (28 Dec
# 2026; sites/shaheen/README.md, "Catalyst node-local staging"). gray-scott
# must be built with GS_SIM_RUNPATH=ON.
CATALYST_STAGE_INLINE = False
# --fixed-addresses: start both programs without address space randomization
# (setarch -R). At some stack addresses the stencil's per-cell data collide
# in the L1 cache, and with a random address per rank that is the likely
# reason why one rank of a large run computes about 2.5 times slower for its
# whole life (sites/shaheen/README.md, "One slow rank"). Off by default;
# never Paper 1's jobs (as run, #71).
FIXED_ADDRESSES = False
FIXED_ADDRESSES_LAUNCH = "setarch x86_64 -R"
# One directory per job, so a copy left behind by a job that was killed is
# never taken for this job's.
CATALYST_STAGE_DIR = "/tmp/gs-catalyst-$SLURM_JOB_ID"
# Darshan (I/O characterization) for --telemetry; --darshan-prefix overrides,
# --no-darshan leaves it out. Built by software/build-darshan-3.4.7.sh.
DARSHAN_PREFIX = (
    "/scratch/kressjm/Visualization_Vignettes/software/darshan-3.4.7-install"
)

PIPELINE_FILES = {
    "adios_xml": "configs/adios2_configs/adios2.xml",
    "ascent_opts": "configs/ascent_scripts/ascent_options.yaml",
    "ascent_data": "configs/ascent_scripts/ascent-save-data.yaml",
    "catalyst_data": "configs/catalyst_scripts/catalyst-save-data.py",
    "kombyne_data": "configs/kombyne_scripts/kombyne-save-data.yaml",
}

# =============================================================================
# TEMPLATES (Data, Slices, Volume, Isosurface)
# =============================================================================
ADIOS_XML_TEMPLATE = """<?xml version="1.0"?>
<adios-config>
    <io name="SimulationOutput">
        <engine type="{engine_type}">
            <parameter key="verbose" value="0"/>
            <parameter key="RendezvousReaderCount" value="{rendezvous}"/>
            <parameter key="QueueLimit" value="{queue_limit}"/>
            <parameter key="QueueFullPolicy" value="{queue_full_policy}"/>
            <parameter key="DataTransport" value="{data_transport}"/>
            <parameter key="ControlModule" value="epoll"/>
            <parameter key="OpenTimeoutSecs" value="600.0"/>
            <parameter key="AsyncWrite" value="false"/>
            <parameter key="NumAggregators" value="{sim_aggregators}"/>
        </engine>
    </io>
    <io name="AnalysisInput">
        <!-- The in transit reader's side of SimulationOutput. ControlModule
             must be epoll here too: with select() a reader connected to more
             than 1023 writers hangs (ADIOS2 #5272). -->
        <engine type="{engine_type}">
            <parameter key="verbose" value="0"/>
            <parameter key="ControlModule" value="epoll"/>
            <parameter key="DataTransport" value="{data_transport}"/>
        </engine>
    </io>
    <io name="SimulationCheckpoint">
        <engine type="BP5">
            <parameter key="verbose" value="0"/>
            <parameter key="DataTransport" value="MPI"/>
            <parameter key="NumAggregators" value="1"/>
            <parameter key="AsyncWrite" value="false"/>
        </engine>
    </io>
    <io name="AnalysisOutput">
        <engine type="BP5">
            <parameter key="verbose" value="0"/>
            <parameter key="NumAggregators" value="{stage_aggregators}"/>
            <parameter key="AsyncWrite" value="false"/>
        </engine>
    </io>
</adios-config>
"""

ASCENT_OPTIONS_TEMPLATE = """runtime:
  type: "ascent"
  vtkm:
    backend: "openmp"
actions_file: "{actions_file}"
messages: "info"
timings: "{timings}"
"""

# --- ASCENT TEMPLATES ---
ASCENT_RENDER_TEMPLATE = """
- action: "add_pipelines"
  pipelines:
    pl_x:
      f1:
        type: "slice"
        params:
          point: {{ x: {slice_offset}, y: {slice_offset}, z: {slice_offset} }}
          normal: {{ x: 1.0, y: 0.0, z: 0.0 }}
    pl_y:
      f1:
        type: "slice"
        params:
          point: {{ x: {slice_offset}, y: {slice_offset}, z: {slice_offset} }}
          normal: {{ x: 0.0, y: 1.0, z: 0.0 }}
    pl_z:
      f1:
        type: "slice"
        params:
          point: {{ x: {slice_offset}, y: {slice_offset}, z: {slice_offset} }}
          normal: {{ x: 0.0, y: 0.0, z: 1.0 }}
- action: "add_scenes"
  scenes:
    main_scene:
      plots:
        p1:
          type: "pseudocolor"
          field: "v"
          pipeline: "pl_x"
        p2:
          type: "pseudocolor"
          field: "v"
          pipeline: "pl_y"
          color_table:
            annotation: "false"
        p3:
          type: "pseudocolor"
          field: "v"
          pipeline: "pl_z"
          color_table:
            annotation: "false"
      renders:
        render1:
          image_width: 2048
          image_height: 2048
          tiled_rendering: "{tiled_rendering}"
          annotations: "on"
          image_prefix: "data/ascent_render_slices"
          camera:
            position: [{cam_x}, {cam_y}, {cam_z}]
            look_at: [{center}, {center}, {center}]
            up: [{cam_up_x}, {cam_up_y}, {cam_up_z}]
            zoom: 1.7
"""

ASCENT_VOLUME_TEMPLATE = """
- action: "add_scenes"
  scenes:
    main_scene:
      plots:
        p1:
          type: "volume"
          field: "v"
          samples: {volume_samples}
          # Same colours, opacity ramp and range as CATALYST_VOLUME_TEMPLATE.
          min_value: 0.0
          max_value: 1.0
          color_table:
            control_points:
              - {{type: "rgb", position: 0.0, color: [0.231, 0.298, 0.753]}}
              - {{type: "rgb", position: 0.5, color: [0.865, 0.865, 0.865]}}
              - {{type: "rgb", position: 1.0, color: [0.706, 0.016, 0.150]}}
              - {{type: "alpha", position: 0.0, alpha: 0.0}}
              - {{type: "alpha", position: 1.0, alpha: 1.0}}
      renders:
        render1:
          image_width: 2048
          image_height: 2048
          tiled_rendering: "{tiled_rendering}"
          image_prefix: "data/ascent_render_volume"
          camera:
            position: [{cam_x}, {cam_y}, {cam_z}]
            look_at: [{center}, {center}, {center}]
            up: [{cam_up_x}, {cam_up_y}, {cam_up_z}]
            zoom: 1.7
"""

ASCENT_ISOSURFACE_TEMPLATE = """
- action: "add_pipelines"
  pipelines:
    pl_iso:
      f1:
        type: "contour"
        params:
          field: "v"
          iso_values: [0.1]
- action: "add_scenes"
  scenes:
    main_scene:
      plots:
        p1:
          type: "pseudocolor"
          field: "v"
          pipeline: "pl_iso"
      renders:
        render1:
          image_width: 2048
          image_height: 2048
          tiled_rendering: "{tiled_rendering}"
          image_prefix: "data/ascent_render_iso"
          camera:
            position: [{cam_x}, {cam_y}, {cam_z}]
            look_at: [{center}, {center}, {center}]
            up: [{cam_up_x}, {cam_up_y}, {cam_up_z}]
            zoom: 1.7
"""

# --- CATALYST TEMPLATES ---
# Stage timers for the Paper 2 Catalyst scripts. The reader's Vis_Time is one
# number for all of catalyst_execute; ParaView logs each stage of it (the
# Blueprint check, the filters, the render, IceT's local render and
# composite, the PNG write) as timed scopes. With GS_CATALYST_TIMERS=1 and
# the PARAVIEW_LOG_*_VERBOSITY categories on (CATALYST_READER_ENV and
# CATALYST_TIMER_ENV), each reader rank writes that log to
# catalyst_timers/rank_<r>.log, and catalyst_timers.py reduces it.
# GS_CATALYST_TIMERS_RANKS (comma-separated ranks) limits the logs to those
# ranks: inline Catalyst runs in every simulation rank, and one log each
# would be 32,768+ files; rank 0 alone writes the PNG (#254).
# Prepended to each template, so its braces are doubled for str.format.
CATALYST_TIMERS_PROLOGUE = """
import os as _gs_os
if _gs_os.environ.get("GS_CATALYST_TIMERS") == "1":
    from vtkmodules.vtkCommonCore import vtkLogger as _gs_vtkLogger
    from vtkmodules.vtkParallelCore import vtkMultiProcessController as _gs_mpc
    _gs_rank = _gs_mpc.GetGlobalController().GetLocalProcessId()
    _gs_only = _gs_os.environ.get("GS_CATALYST_TIMERS_RANKS")
    _gs_log = not _gs_only or str(_gs_rank) in _gs_only.split(",")
if _gs_os.environ.get("GS_CATALYST_TIMERS") == "1" and _gs_log:
    _gs_os.makedirs("catalyst_timers", exist_ok=True)
    _gs_vtkLogger.LogToFile(
        f"catalyst_timers/rank_{{_gs_rank:05d}}.log",
        _gs_vtkLogger.TRUNCATE,
        _gs_vtkLogger.VERBOSITY_INFO,
    )
"""

CATALYST_RENDER_TEMPLATE = (
    CATALYST_TIMERS_PROLOGUE
    + """
from paraview import catalyst
from paraview.simple import *

_DisableFirstRenderCameraReset()

renderView1 = CreateView("RenderView")
renderView1.Set(
    ViewSize=[2048, 2048],
    AxesGrid="GridAxes3DActor",
    CenterOfRotation=[{center}, {center}, {center}],
    CameraPosition=[{cam_x}, {cam_y}, {cam_z}],
    CameraFocalPoint=[{center}, {center}, {center}],
    CameraViewUp=[{cam_up_x}, {cam_up_y}, {cam_up_z}],
    CameraFocalDisk=1.0,
    CameraParallelScale={parallel_scale},
    StereoType="Crystal Eyes",
    EnableRayTracing=1,
    BackEnd="OSPRay raycaster"
)
SetActiveView(None)
layout1 = CreateLayout(name="Layout #1")
layout1.AssignView(0, renderView1)
layout1.SetSize(2048, 2048)
SetActiveView(renderView1)

producer = TrivialProducer(registrationName="grid")

sliceX = Slice(registrationName='SliceX', Input=producer)
sliceX.SliceType.Origin = [{slice_offset}, {slice_offset}, {slice_offset}]
sliceX.SliceType.Normal = [1.0, 0.0, 0.0]
sliceX.SliceOffsetValues = [0.0]

sliceY = Slice(registrationName='SliceY', Input=producer)
sliceY.SliceType.Origin = [{slice_offset}, {slice_offset}, {slice_offset}]
sliceY.SliceType.Normal = [0.0, 1.0, 0.0]
sliceY.SliceOffsetValues = [0.0]

sliceZ = Slice(registrationName='SliceZ', Input=producer)
sliceZ.SliceType.Origin = [{slice_offset}, {slice_offset}, {slice_offset}]
sliceZ.SliceType.Normal = [0.0, 0.0, 1.0]
sliceZ.SliceOffsetValues = [0.0]

vLUT = GetColorTransferFunction("v")
vLUT.Set(RGBPoints=[0.0, 0.23, 0.29, 0.75, 0.5, 0.86, 0.86, 0.86, 1.0, 0.7, 0.01, 0.14])

vPWF = GetOpacityTransferFunction("v")
vPWF.Set(Points=[0.0, 0.0, 0.5, 0.0, 1.0, 1.0, 0.5, 0.0])

# Pinned colour range (v runs from 0 to about 0.5). Rescaling to the data
# range each step made each rank colour its own piece with its own range:
# in transit the reader's ranks hold different slabs, so the colours, and
# the image, changed with the rank count (#42; docs/in-situ-backends.md).
vLUT.AutomaticRescaleRangeMode = "Never"
vLUT.RescaleTransferFunction(0.0, 0.5)
vPWF.RescaleTransferFunction(0.0, 0.5)

Show(sliceX, renderView1, 'GeometryRepresentation').Set(Representation='Surface', ColorArrayName=['POINTS', 'v'], LookupTable=vLUT)
Show(sliceY, renderView1, 'GeometryRepresentation').Set(Representation='Surface', ColorArrayName=['POINTS', 'v'], LookupTable=vLUT)
sliceZDisplay = Show(sliceZ, renderView1, 'GeometryRepresentation')
sliceZDisplay.Set(Representation='Surface', ColorArrayName=['POINTS', 'v'], LookupTable=vLUT)
sliceZDisplay.SetScalarBarVisibility(renderView1, True)

pNG1 = CreateExtractor("PNG", renderView1, registrationName="PNG1")
pNG1.Trigger = "TimeStep"
pNG1.Writer.Set(FileName="catalyst_render_{{timestep:06d}}.png", ImageResolution=[2048, 2048], Format="PNG")

options = catalyst.Options()
options.GlobalTrigger = "TimeStep"
options.EnableCatalystLive = 0
options.ExtractsOutputDirectory = 'data'

def catalyst_execute(info):
    pass

if __name__ == "__main__":
    from paraview.simple import SaveExtractsUsingCatalystOptions
    SaveExtractsUsingCatalystOptions(options)
"""
)

CATALYST_VOLUME_TEMPLATE = (
    CATALYST_TIMERS_PROLOGUE
    + """
# Volume of v over the full grid, comparable with ASCENT_VOLUME_TEMPLATE: the
# same data (no resampling), image size and colour range (pinned to 0..1).
# Rendered by VTK's volume ray caster, on the CPU through Mesa, not by OSPRay
# as the slice and isosurface templates are: ParaView 6.2's OSPRay path does
# not draw a volume of the partitioned image data Catalyst hands it, so with
# OSPRay every frame showed only the background, axes and scalar bar
# (sites/shaheen/README.md, "Catalyst volume images"). Drawing it with OSPRay
# would need the data resampled to one image.
# The producer is rendered directly: a GhostCells layer under a volume shows
# as cracks (docs/in-situ-backends.md, Catalyst).
from paraview import catalyst
from paraview.simple import *

_DisableFirstRenderCameraReset()

renderView1 = CreateView("RenderView")
renderView1.Set(
    ViewSize=[2048, 2048],
    CenterOfRotation=[{center}, {center}, {center}],
    CameraPosition=[{cam_x}, {cam_y}, {cam_z}],
    CameraFocalPoint=[{center}, {center}, {center}],
    CameraViewUp=[{cam_up_x}, {cam_up_y}, {cam_up_z}],
    CameraParallelScale={parallel_scale},
    EnableRayTracing=0,
)
SetActiveView(None)
layout1 = CreateLayout(name="Layout #1")
layout1.AssignView(0, renderView1)
layout1.SetSize(2048, 2048)
SetActiveView(renderView1)

producer = TrivialProducer(registrationName="grid")
volDisplay = Show(producer, renderView1)
volDisplay.SetRepresentationType('Volume')
ColorBy(volDisplay, ('POINTS', 'v'))

vLUT = GetColorTransferFunction("v")
vLUT.ApplyPreset("Cool to Warm", True)
vLUT.AutomaticRescaleRangeMode = "Never"
vLUT.RescaleTransferFunction(0.0, 1.0)
vPWF = GetOpacityTransferFunction("v")
vPWF.Points = [0.0, 0.0, 0.5, 0.0, 1.0, 1.0, 0.5, 0.0]
vPWF.RescaleTransferFunction(0.0, 1.0)
volDisplay.Set(ColorArrayName=['POINTS', 'v'], LookupTable=vLUT, ScalarOpacityFunction=vPWF)
volDisplay.SetScalarBarVisibility(renderView1, True)

pNG1 = CreateExtractor("PNG", renderView1, registrationName="PNG1")
pNG1.Trigger = "TimeStep"
pNG1.Writer.Set(FileName="catalyst_volume_{{timestep:06d}}.png", ImageResolution=[2048, 2048], Format="PNG")

options = catalyst.Options()
options.GlobalTrigger = "TimeStep"
options.EnableCatalystLive = 0
options.ExtractsOutputDirectory = 'data'

def catalyst_execute(info):
    pass

if __name__ == "__main__":
    from paraview.simple import SaveExtractsUsingCatalystOptions
    SaveExtractsUsingCatalystOptions(options)
"""
)

CATALYST_ISOSURFACE_TEMPLATE = (
    CATALYST_TIMERS_PROLOGUE
    + """
from paraview import catalyst
from paraview.simple import *

_DisableFirstRenderCameraReset()

renderView1 = CreateView("RenderView")
renderView1.Set(
    ViewSize=[2048, 2048],
    AxesGrid="GridAxes3DActor",
    CenterOfRotation=[{center}, {center}, {center}],
    CameraPosition=[{cam_x}, {cam_y}, {cam_z}],
    CameraFocalPoint=[{center}, {center}, {center}],
    CameraViewUp=[{cam_up_x}, {cam_up_y}, {cam_up_z}],
    CameraFocalDisk=1.0,
    CameraParallelScale={parallel_scale},
    StereoType="Crystal Eyes",
    EnableRayTracing=1,
    BackEnd="OSPRay raycaster"
)
SetActiveView(None)
layout1 = CreateLayout(name="Layout #1")
layout1.AssignView(0, renderView1)
layout1.SetSize(2048, 2048)
SetActiveView(renderView1)

producer = TrivialProducer(registrationName="grid")

# Only v (and the reader's ghost flags) goes on: GhostCells copies every array
# it is given, and u is not drawn. The image is unchanged, bit for bit, and
# the step 6 s faster at 64 + 4 nodes (sites/shaheen/README.md, "Catalyst
# reader performance").
vOnly = PassArrays(registrationName='VOnly', Input=producer)
vOnly.PointDataArrays = ['v', 'vtkGhostType']
vOnly.CellDataArrays = []
# Contour needs ghost cells on every side of a block, or each block's high
# face gets one-sided normals (docs/in-situ-backends.md, Catalyst).
ghostCells = GhostCells(registrationName='GhostCells', Input=vOnly)
# Flying edges, the multithreaded contour that VTK-m (Ascent) also uses.
# ParaView's Contour runs serial synchronized templates on image data: its
# FastMode switch, which would pick flying edges, is not passed on in
# ParaView 6.0 (vtkPVContourFilter::ContourUsingSuperclass). Same normals and
# scalars as Contour; the triangulation of ambiguous cells differs, so about
# 2% of pixels change by a few levels.
# Load the plugin by its path when it is in the install the job's
# CATALYST_LIB_DIR (<install>/lib/catalyst) points at, for this ParaView's
# version. With ParaView 6.2.1, Catalyst does not find the install's plugin
# list, so loading it by name fails (sites/shaheen/README.md, "Catalyst
# reader performance"). PV_PLUGIN_CONFIG_FILE would also fix that, but
# ParaView force-loads every plugin in that list, on every rank. Resolved
# here, at run time, so the script works whichever host generated it.
from paraview import servermanager as _gs_sm
_gs_pv = "paraview-%d.%d" % (
    _gs_sm.vtkSMProxyManager.GetVersionMajor(),
    _gs_sm.vtkSMProxyManager.GetVersionMinor(),
)
_gs_lib = _gs_os.environ.get("CATALYST_LIB_DIR", "").rstrip("/")
_gs_aa_plugin = _gs_os.path.join(
    _gs_os.path.dirname(_gs_lib), _gs_pv, "plugins",
    "AcceleratedAlgorithms", "AcceleratedAlgorithms.so",
) if _gs_lib else ""
if _gs_aa_plugin and _gs_os.path.exists(_gs_aa_plugin):
    LoadPlugin(_gs_aa_plugin, remote=False, ns=globals())
else:
    LoadDistributedPlugin('AcceleratedAlgorithms', remote=False, ns=globals())
contour = FlyingEdges3D(registrationName='Contour', Input=ghostCells)
contour.ContourBy = ['POINTS', 'v']
contour.Isosurfaces = [0.1]
contour.ComputeNormals = 1
contour.ComputeScalars = 1

isoDisplay = Show(contour, renderView1, 'GeometryRepresentation')
isoDisplay.SetRepresentationType('Surface')

# Color by 'u' instead of 'v'
ColorBy(isoDisplay, ('POINTS', 'v'))

uLUT = GetColorTransferFunction("v")
uLUT.Set(RGBPoints=[0.0, 0.23, 0.29, 0.75, 0.5, 0.86, 0.86, 0.86, 1.0, 0.7, 0.01, 0.14])
# Pinned: rescaling to each run's range draws the same data differently per
# rank count (docs/in-situ-backends.md, Catalyst).
uLUT.AutomaticRescaleRangeMode = "Never"
uLUT.RescaleTransferFunction(0.0, 1.0)

isoDisplay.SetScalarBarVisibility(renderView1, True)

pNG1 = CreateExtractor("PNG", renderView1, registrationName="PNG1")
pNG1.Trigger = "TimeStep"
pNG1.Writer.Set(FileName="catalyst_iso_{{timestep:06d}}.png", ImageResolution=[2048, 2048], Format="PNG")

options = catalyst.Options()
options.GlobalTrigger = "TimeStep"
options.EnableCatalystLive = 0
options.ExtractsOutputDirectory = 'data'

def catalyst_execute(info):
    pass

if __name__ == "__main__":
    from paraview.simple import SaveExtractsUsingCatalystOptions
    SaveExtractsUsingCatalystOptions(options)
"""
)

# --- PAPER 1 KOMBYNE TEMPLATES ---
KOMBYNE_RENDER_TEMPLATE = """
pipelines:
  - type: "slice"
    enabled: true
    attributes:
      origin: [{slice_offset}, {slice_offset}, {slice_offset}]
      normal: [1.0, 0.0, 0.0]
    outputs:
      - type: "render"
        enabled: true
        file_pattern: "data/kombyne_slice_x_ts_%ts.png"
        file_format: "png"
        attributes:
          width: 2048
          height: 2048
"""

KOMBYNE_DATA_TEMPLATE = """
pipelines:
  - type: "null"
    enabled: "true"
    frequency: 1
    outputs:
      - type: "export"
        file_pattern: "data/full_grid.%ts"
        file_format: "vtk"
        attributes:
          binary: "true"
"""

# =============================================================================
# PAPER 1 TEMPLATES: exactly as verified for WOIV 2026 on current master (#71).
# Paper 1 jobs use these, so changes for Paper 2 do not alter its images.
# =============================================================================
PAPER1_ASCENT_OPTIONS_TEMPLATE = """runtime:
  type: "ascent"
  vtkm:
    backend: "openmp"
actions_file: "{actions_file}"
messages: "verbose"
timings: "true"
"""

PAPER1_ASCENT_RENDER_TEMPLATE = """
- action: "add_pipelines"
  pipelines:
    pl_x:
      f1:
        type: "slice"
        params:
          point: {{ x: {slice_offset}, y: {slice_offset}, z: {slice_offset} }}
          normal: {{ x: 1.0, y: 0.0, z: 0.0 }}
    pl_y:
      f1:
        type: "slice"
        params:
          point: {{ x: {slice_offset}, y: {slice_offset}, z: {slice_offset} }}
          normal: {{ x: 0.0, y: 1.0, z: 0.0 }}
    pl_z:
      f1:
        type: "slice"
        params:
          point: {{ x: {slice_offset}, y: {slice_offset}, z: {slice_offset} }}
          normal: {{ x: 0.0, y: 0.0, z: 1.0 }}

- action: "add_scenes"
  scenes:
    main_scene:
      plots:
        p1:
          type: "pseudocolor"
          field: "v"
          pipeline: "pl_x"
        p2:
          type: "pseudocolor"
          field: "v"
          pipeline: "pl_y"
          color_table:
            annotation: "false"
        p3:
          type: "pseudocolor"
          field: "v"
          pipeline: "pl_z"
          color_table:
            annotation: "false"
      renders:
        render1:
          image_width: 2048
          image_height: 2048
          annotations: "on"
          world_annotations: "false"
          image_prefix: "data/ascent_render_slices"
          camera:
            position: [{cam_x}, {cam_y}, {cam_z}]
            look_at: [{center}, {center}, {center}]
            up: [{cam_up_x}, {cam_up_y}, {cam_up_z}]
            zoom: 2.0
"""

PAPER1_CATALYST_RENDER_TEMPLATE = """
from paraview import catalyst
from paraview.simple import *

_DisableFirstRenderCameraReset()

renderView1 = CreateView("RenderView")
renderView1.Set(
    ViewSize=[2048, 2048],
    AxesGrid="GridAxes3DActor",
    CenterOfRotation=[{center}, {center}, {center}],
    CameraPosition=[{cam_x}, {cam_y}, {cam_z}],
    CameraFocalPoint=[{center}, {center}, {center}],
    CameraViewUp=[{cam_up_x}, {cam_up_y}, {cam_up_z}],
    CameraFocalDisk=1.0,
    CameraParallelScale={parallel_scale},
    StereoType="Crystal Eyes"
)
SetActiveView(None)
layout1 = CreateLayout(name="Layout #1")
layout1.AssignView(0, renderView1)
layout1.SetSize(2048, 2048)
SetActiveView(renderView1)

producer = TrivialProducer(registrationName="grid")

sliceX = Slice(registrationName='SliceX', Input=producer)
sliceX.SliceType.Origin = [{slice_offset}, {slice_offset}, {slice_offset}]
sliceX.SliceType.Normal = [1.0, 0.0, 0.0]
sliceX.SliceOffsetValues = [0.0]

sliceY = Slice(registrationName='SliceY', Input=producer)
sliceY.SliceType.Origin = [{slice_offset}, {slice_offset}, {slice_offset}]
sliceY.SliceType.Normal = [0.0, 1.0, 0.0]
sliceY.SliceOffsetValues = [0.0]

sliceZ = Slice(registrationName='SliceZ', Input=producer)
sliceZ.SliceType.Origin = [{slice_offset}, {slice_offset}, {slice_offset}]
sliceZ.SliceType.Normal = [0.0, 0.0, 1.0]
sliceZ.SliceOffsetValues = [0.0]

vLUT = GetColorTransferFunction("v")
vLUT.Set(RGBPoints=[0.0, 0.23, 0.29, 0.75, 0.5, 0.86, 0.86, 0.86, 1.0, 0.7, 0.01, 0.14])

vPWF = GetOpacityTransferFunction("v")
vPWF.Set(Points=[0.0, 0.0, 0.5, 0.0, 1.0, 1.0, 0.5, 0.0])

Show(sliceX, renderView1, 'GeometryRepresentation').Set(Representation='Surface', ColorArrayName=['POINTS', 'v'], LookupTable=vLUT)
Show(sliceY, renderView1, 'GeometryRepresentation').Set(Representation='Surface', ColorArrayName=['POINTS', 'v'], LookupTable=vLUT)
sliceZDisplay = Show(sliceZ, renderView1, 'GeometryRepresentation')
sliceZDisplay.Set(Representation='Surface', ColorArrayName=['POINTS', 'v'], LookupTable=vLUT)
sliceZDisplay.SetScalarBarVisibility(renderView1, True)

# Note the double braces for {{timestep}} to escape .format() call in generator script
pNG1 = CreateExtractor("PNG", renderView1, registrationName="PNG1")
pNG1.Trigger = "TimeStep"
pNG1.Writer.Set(FileName="catalyst_render_{{timestep:06d}}.png", ImageResolution=[2048, 2048], Format="PNG")

options = catalyst.Options()
options.GlobalTrigger = "TimeStep"
options.EnableCatalystLive = 0
options.ExtractsOutputDirectory = 'data'

def catalyst_execute(info):
    grid = FindSource("grid")
    grid.UpdatePipeline()
    data_info = grid.GetDataInformation()
    v_array_info = data_info.GetPointDataInformation().GetArrayInformation("v")
    if v_array_info:
        v_min, v_max = v_array_info.GetComponentRange(0)
        vLUT = GetColorTransferFunction("v")
        vLUT.RescaleTransferFunction(v_min, v_max)
        vPWF = GetOpacityTransferFunction("v")
        vPWF.RescaleTransferFunction(v_min, v_max)

if __name__ == "__main__":
    from paraview.simple import SaveExtractsUsingCatalystOptions
    SaveExtractsUsingCatalystOptions(options)
"""

PAPER1_KOMBYNE_RENDER_TEMPLATE = """
pipelines:
  # -------------------------------------------------------------------------
  # Pipeline 1: X-Normal Slice (YZ Plane)
  # -------------------------------------------------------------------------
  - type: "slice"
    enabled: true
    attributes:
      origin: [{slice_offset}, {slice_offset}, {slice_offset}]
      normal: [1.0, 0.0, 0.0]
    outputs:
      - type: "render"
        enabled: true
        file_pattern: "data/kombyne_slice_x_ts_%ts.png"
        file_format: "png"
        attributes:
          width: 2048
          height: 2048
          scene:
            colors:
              background: [0.0, 0.0, 0.0]
            camera:
              # Looking straight down the X axis
              position: [{cam_dist}, {center}, {center}]
              focus: [{slice_offset}, {center}, {center}]
              up: [0.0, 0.0, 1.0]
              fov: 30.0
            pseudocolor:
              variable: "V"
              color_table: "hot_desaturated"

  # -------------------------------------------------------------------------
  # Pipeline 2: Y-Normal Slice (XZ Plane)
  # -------------------------------------------------------------------------
  - type: "slice"
    enabled: true
    attributes:
      origin: [{slice_offset}, {slice_offset}, {slice_offset}]
      normal: [0.0, 1.0, 0.0]
    outputs:
      - type: "render"
        enabled: true
        file_pattern: "data/kombyne_slice_y_ts_%ts.png"
        file_format: "png"
        attributes:
          width: 2048
          height: 2048
          scene:
            colors:
              background: [0.0, 0.0, 0.0]
            camera:
              # Looking straight down the Y axis
              position: [{center}, {cam_dist}, {center}]
              focus: [{center}, {slice_offset}, {center}]
              up: [0.0, 0.0, 1.0]
              fov: 30.0
            pseudocolor:
              variable: "V"
              color_table: "hot_desaturated"

  # -------------------------------------------------------------------------
  # Pipeline 3: Z-Normal Slice (XY Plane)
  # -------------------------------------------------------------------------
  - type: "slice"
    enabled: true
    attributes:
      origin: [{slice_offset}, {slice_offset}, {slice_offset}]
      normal: [0.0, 0.0, 1.0]
    outputs:
      - type: "render"
        enabled: true
        file_pattern: "data/kombyne_slice_z_ts_%ts.png"
        file_format: "png"
        attributes:
          width: 2048
          height: 2048
          scene:
            colors:
              background: [0.0, 0.0, 0.0]
            camera:
              # Looking straight down the Z axis
              position: [{center}, {center}, {cam_dist}]
              focus: [{center}, {center}, {slice_offset}]
              up: [0.0, 1.0, 0.0]
              fov: 30.0
            pseudocolor:
              variable: "V"
              color_table: "hot_desaturated"
"""

PAPER1_KOMBYNE_DATA_TEMPLATE = """
pipelines:
  - type: "null"
    enabled: "true"
    frequency: 1 # Process every step the simulation sends
    outputs:
      - type: "export"
        file_pattern: "data/full_grid.%ts"
        file_format: "vtk"
        attributes:
          binary: "true"
"""

# =============================================================================
# EXCLUSIVE / DEDICATED TEMPLATES
# =============================================================================
SBATCH_TEMPLATE = """#!/bin/bash
#SBATCH --job-name={id}
#SBATCH --account={account}
#SBATCH --partition={partition}
{qos_line}
#SBATCH --nodes={total_nodes}
#SBATCH --ntasks={total_ranks}
{cpus_per_task_line}
{network_line}
#SBATCH --time={time_limit}
{hint_line}
#SBATCH --exclusive
# Never requeued: its reduction is already queued (afterany, below) and would
# delete the output of the requeued run. Shaheen sets JobRequeue=0 anyway.
#SBATCH --no-requeue
#SBATCH --output={output_dir}/slurm-%j.out
#SBATCH --error={output_dir}/slurm-%j.err

source {repo_path}/Miniapps/gray-scott/sites/shaheen/MODULES.sh


# =============================================================================
# PRE-FLIGHT CHECK: Lustre Inode & Disk Space Quota
# =============================================================================
echo "Checking Lustre quota (Inodes and Disk Space)..."

# Run lfs quota (without -h for raw numbers in KB and counts)
# Columns: $2=Used_KB, $4=Limit_KB, $6=Used_Inodes, $8=Limit_Inodes
QUOTA_INFO=$(lfs quota -u $USER /scratch | awk '/\\/scratch/ {{print $2, $4, $6, $8}}')

# lfs marks an exceeded quota with '*' (e.g. 123456*): keep digits only.
USED_KB=$(echo $QUOTA_INFO | awk '{{print $1}}' | tr -cd '0-9')
LIMIT_KB=$(echo $QUOTA_INFO | awk '{{print $2}}' | tr -cd '0-9')
USED_INODES=$(echo $QUOTA_INFO | awk '{{print $3}}' | tr -cd '0-9')
LIMIT_INODES=$(echo $QUOTA_INFO | awk '{{print $4}}' | tr -cd '0-9')
if [ -z "$USED_KB" ] || [ -z "$LIMIT_KB" ] || [ -z "$USED_INODES" ] || [ -z "$LIMIT_INODES" ]; then
    echo "JOB ABORTED: could not read the Lustre quota ('$QUOTA_INFO')."
    exit 1
fi

# --- Thresholds ---
# A limit of 0 means no quota: skip that check.
REQUIRED_INODES=150000

# Require at least 500 GB of free space (500 * 1024 * 1024 KB)
REQUIRED_KB=524288000

AVAILABLE_INODES=$((LIMIT_INODES - USED_INODES))
AVAILABLE_KB=$((LIMIT_KB - USED_KB))

# Convert KB to GB for human-readable console output
AVAILABLE_GB=$((AVAILABLE_KB / 1024 / 1024))
REQUIRED_GB=$((REQUIRED_KB / 1024 / 1024))

FAIL=0

if [ "$LIMIT_INODES" -gt 0 ] && [ "$AVAILABLE_INODES" -lt "$REQUIRED_INODES" ]; then
    echo " -> CRITICAL: Insufficient inodes! Available: $AVAILABLE_INODES (Requires $REQUIRED_INODES)"
    FAIL=1
fi

if [ "$LIMIT_KB" -gt 0 ] && [ "$AVAILABLE_KB" -lt "$REQUIRED_KB" ]; then
    echo " -> CRITICAL: Insufficient disk space! Available: ${{AVAILABLE_GB}}GB (Requires ${{REQUIRED_GB}}GB)"
    FAIL=1
fi

if [ "$FAIL" -eq 1 ]; then
    echo "====================================================================="
    echo "JOB ABORTED: Storage quotas exceeded."
    echo "Action: Clean up your /scratch directory before submitting."
    echo "This prevents silent I/O failures, 0-byte files, and MPI deadlocks."
    echo "====================================================================="
    exit 1
else
    echo "Pre-flight checks passed."
    echo " -> Available Inodes: $AVAILABLE_INODES"
    echo " -> Available Space:  ${{AVAILABLE_GB}}GB"
fi
# =============================================================================


# --- Rendering: offscreen OSMesa (sites/shaheen/README.md, top) ---
export CATALYST_LIB_DIR="{catalyst_lib_path}"
# ParaView's lib must be on the library path: OSPRay loads its modules
# (Embree, OpenVKL) from there at run time, and without them every reader
# rank segfaults in OpenGL setup (#72).
export LD_LIBRARY_PATH="{paraview_lib_path}${{LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}}"

unset DISPLAY
export VTK_DEFAULT_OPENGL_WINDOW=vtkOSOpenGLRenderWindow
export GS_CATALYST_BACKEND=osmesa
# Mesa's rasteriser for everything OpenGL still draws around OSPRay: the
# image blit, IceT's buffers, the scalar bar and orientation axes. llvmpipe
# is Mesa's JIT rasteriser; softpipe, its reference rasteriser, took 6 s per
# 2048x2048 frame on top of OSPRay (sites/shaheen/README.md, "Catalyst reader
# performance"). Paper 1 jobs keep softpipe, as they were run. One thread
# here, where 64 simulation ranks share a node; the reader sets its own.
export GALLIUM_DRIVER={gallium_driver}
export LP_NUM_THREADS=1
{mesa_cache_line}

# --- Exascale Slingshot-11 OFI Tuning ---
export FI_CXI_RX_MATCH_MODE=software
export FI_CXI_DEFAULT_CQ_SIZE=1310720
export FI_CXI_OFLOW_BUF_SIZE=8388608
export FI_CXI_CQ_FILL_PERCENT=20
export FI_TCP_IFACE=hsn0
export CM_NETWORK_INTERFACE=hsn0
export CM_DISABLE_SHM=1
# Fix glibc's mmap threshold at its 32 MiB maximum instead of letting it move
# with the allocation pattern. With ADIOS2 2.13.0-rc1 the reader's SST RDMA
# step took 9.0 s instead of 7.2 s until this was set; 2.12.0, and rc1
# without the commit that caused it, run the same with or without it
# (sites/shaheen/README.md, "glibc mmap threshold").
export MALLOC_MMAP_THRESHOLD_=33554432
ulimit -n $(ulimit -Hn)
ulimit -l unlimited

# --- Silencing ADIOS2 Logs ---
export Sst_Verbose=0
export ADIOS2_LOG_LEVEL=OFF

export MPICH_MAX_THREAD_SAFETY=multiple
export OMP_NUM_THREADS={omp_threads}
# No OSPRAY_THREADS: OSPRay 2 does not read it (OSPRAY_NUM_THREADS is its
# name), and its TBB pool sizes itself from the thread's CPU mask anyway.
export OMP_PLACES=threads
export OMP_PROC_BIND=spread
{inline_viz_env}export PYTHONDONTWRITEBYTECODE=1

EXE_SIM="{bin_path}/gray-scott"
EXE_STAGE="{bin_path}/analysis-reader"
OUTPUT_DIR="{output_dir}"

mkdir -p $OUTPUT_DIR
cd $OUTPUT_DIR
# A stuck shutdown no longer needs a watchdog: both programs write their
# results and timings first, then give teardown teardown_timeout_s seconds
# (default 300) before exiting with status 0 (#75).

echo "Starting Run: {id}"
# Phase timestamps (seconds since the epoch) for #72: job start to run start
# is setup, run start to run end is launch, startup, steps and shutdown.
echo "PHASE job_start $SLURM_JOB_START_TIME"
# Keep this job's script and the job-wide settings it exported beside the
# results, so runs made with different settings (MALLOC_MMAP_THRESHOLD_, the
# OFI tuning) can be told apart afterwards. Thread settings are left out:
# each srun command sets its own (the reader's differ from the shell's), and
# the saved script shows them.
# A results directory that cannot be written would lose the run's numbers
# too, so stop here rather than after the run.
mkdir -p "{results_dir}" || exit 1
cp "$0" "{results_dir}/{id}_job.sbat" || exit 1
# pipefail in a subshell, so a failure anywhere in the pipeline stops the job.
(set -o pipefail; env | grep -E '^(MALLOC_|FI_|CM_|MPICH_|Sst_|ADIOS2_|GALLIUM_|LP_)' | sort) > "{results_dir}/{id}_env.txt" || exit 1
# This run directory is now this job's (run_job.txt): a reduction still queued
# for an earlier, killed job of this run finds another job here and does
# nothing (REDUCE_TEMPLATE). One already running holds reduce.lock; wait for
# it, so its data cleanup cannot delete this run's output. A lock whose job
# has left the queue was left by a killed reduction and is ignored.
echo "$SLURM_JOB_ID" > $OUTPUT_DIR/run_job.txt || exit 1
for i in $(seq 121); do
    [ -d $OUTPUT_DIR/reduce.lock ] || break
    LOCK_JOB=$(cat $OUTPUT_DIR/reduce.lock/job 2>/dev/null)
    # The lock directory is made just before its job file is written.
    [ -n "$LOCK_JOB" ] || {{ sleep 5; LOCK_JOB=$(cat $OUTPUT_DIR/reduce.lock/job 2>/dev/null); }}
    if [ -z "$LOCK_JOB" ] || [ -z "$(squeue -h -j "$LOCK_JOB" -o %i 2>/dev/null)" ]; then break; fi
    if [ "$i" -eq 121 ]; then
        echo "Reduction job $LOCK_JOB of an earlier run still holds $OUTPUT_DIR/reduce.lock after an hour; not running."
        exit 1
    fi
    echo "Waiting for reduction job $LOCK_JOB of an earlier run to finish ($i)"
    sleep 30
done
# After the wait: the reduction of an earlier data run deletes data/.
# Ensure a clean slate for SST contact files.
rm -f $OUTPUT_DIR/data/*.sst
mkdir -p $OUTPUT_DIR/data
lfs setstripe -c -1 $OUTPUT_DIR/data
# Timer directories an earlier job left unreduced (its reduction failed or
# never ran) are set aside, so this job's reduction never takes them for this
# job's: the Catalyst timers carry no run record to check. Only after the wait
# above: a reduction still running reads, archives and deletes these
# directories.
for d in reader_timers catalyst_timers; do
    if [ -d $OUTPUT_DIR/$d ]; then
        # Unique, so a requeued job (same ID) never moves it inside an
        # earlier set-aside directory.
        aside=$OUTPUT_DIR/$d.before$SLURM_JOB_ID.$(date +%s)
        if ! mv $OUTPUT_DIR/$d $aside; then
            echo "JOB ABORTED: could not set an earlier job's $d/ aside."
            exit 1
        fi
        echo "Set aside an earlier job's $d/ as $(basename $aside)"
    fi
done
{ascent_image_times}
# Which build made every library the two programs load (written only now, once
# this job owns the run directory, so the report and the measurements beside
# it always belong to the same job; the report also names its job): per program, each
# library's compiler (its ELF .comment) and its build's build-provenance.json,
# the OpenMP runtimes and the MPI libraries, beside the results. A process
# that mixes them is announced here, loudly: the CCE-built Ascent of
# 23 Nov 2026 put libcraymp beside libgomp, and libmpi_cray beside
# libmpi_gnu_123, in every Ascent rank for six days, and only ldd showed it
# (sites/shaheen/README.md, "Build provenance"). The node's system python3,
# never the venv, which breaks Catalyst in a run. The run goes on either way.
rm -f "{results_dir}/{id}_libraries.json"
if command -v python3 >/dev/null 2>&1; then
    python3 -I {repo_path}/Miniapps/gray-scott/sites/shaheen/2026-WOIV-scripts/library_provenance.py \\
        --binaries "$EXE_SIM" "$EXE_STAGE" --expect-compiler {expect_compiler} \\
        --json "{results_dir}/{id}_libraries.json" \\
        || echo "WARNING: BUILD PROVENANCE: the library check failed (rc $?); the run goes on unchecked"
else
    echo "WARNING: BUILD PROVENANCE: no python3 on $(hostname); the libraries are not checked"
fi
# Submit the reduction now, held until this job ends however it ends
# (afterany), so the run's output is recorded and deleted even when the job
# is killed: a node failure, the time limit or a cancel used to leave it on
# disk, since the job submitted the reduction as its last step (a 3072-node
# ADIOS2 data run lost a node and left 3 TB, 24 Nov 2026). If this cannot be
# submitted, the end of the job tries again.
REDUCE_JOB=""
for attempt in 1 2 3; do
    if REDUCE_JOB=$(sbatch --parsable --dependency=afterany:$SLURM_JOB_ID --export=ALL,RUN_JOB_ID=$SLURM_JOB_ID {output_dir}/reduce.sbat); then
        REDUCE_JOB=${{REDUCE_JOB%%;*}}
        echo "Reduction job $REDUCE_JOB submitted; it starts when this job ends."
        break
    fi
    REDUCE_JOB=""
    echo "Early sbatch of the reduction job failed (attempt $attempt of 3)"
    if [ "$attempt" -lt 3 ]; then sleep 10; fi
done
{stage_setup}{telemetry_start}echo "PHASE run_start $(date +%s.%N)"

{command}
RUN_RC=$?
echo "PHASE run_end $(date +%s.%N)"
{stage_cleanup}{telemetry_stop}echo "Run exit status: $RUN_RC"

# =============================================================================
# POST-PROCESSING in its own one-node job (#72)
# =============================================================================
# Reducing tens of thousands of per-rank timing files took minutes (once over
# half an hour) while every node of this job sat idle. Submit the reduction
# as a one-node job and end this one, so its nodes are released now. It was
# submitted before the run (above) and starts once this job ends; only if
# that failed is it submitted here.
if [ -n "$REDUCE_JOB" ]; then
    echo "Run complete. Reduction job $REDUCE_JOB starts when this job ends."
else
echo "Run complete. Submitting the reduction job ({output_dir}/reduce.sbat)..."
# Retry a transient controller error or submit limit; if it still fails,
# print a marker that can be grepped for, since the job's state stays the run's.
for attempt in 1 2 3; do
    if sbatch --export=ALL,RUN_JOB_ID=$SLURM_JOB_ID {output_dir}/reduce.sbat; then
        break
    fi
    echo "sbatch of the reduction job failed (attempt $attempt of 3)"
    if [ "$attempt" -eq 3 ]; then
        echo "REDUCE_SUBMIT_FAILED: run it later with: sbatch --export=ALL,RUN_JOB_ID=$SLURM_JOB_ID {output_dir}/reduce.sbat"
    else
        sleep 10
    fi
done
fi
echo "PHASE post_end $(date +%s.%N)"
# The job's status is the run's.
exit $RUN_RC
"""

# Backends that write one file per simulation rank (Catalyst's .vtpd, Ascent's
# Blueprint domains, the baseline's .pvti) leave about 64 files per node: a
# 3328-node Catalyst data run left 213,025, and the sweep's data runs would
# fill the 2M-inode /scratch quota on their own (22 Nov 2026). The timings
# are in the timers; the output is not read afterwards. The reduction job
# records how many files and bytes the run wrote in <id>_data_output.json,
# then deletes data/. ADIOS2 data runs too: few files but full fields, 12 TB
# for one 3072 + 192 in transit run, which nearly filled the 31 TiB quota
# (23 Nov 2026). Render images and the initialisations' checkpoints are kept.
DATA_CLEANUP = """
# 1a. Record and delete the run's per-rank output (DATA_CLEANUP). The record is
#     written to a temporary file and renamed before anything is deleted; a
#     retry for the same job keeps the first, complete record.
DATA_RECORD="{results_dir}/{id}_data_output.json"
# data/, and Ascent's data output: its relay extract writes
# ascent_data.cycle_* and their .root files in the run directory itself,
# outside data/. A record that covers both says so ("scope"); one written
# before Ascent's output was included lacks it.
ASCENT_TARGETS=()
for f in $OUTPUT_DIR/ascent_data.cycle_*; do
    if [ -e "$f" ]; then ASCENT_TARGETS+=("$f"); fi
done
DATA_TARGETS=("${{ASCENT_TARGETS[@]}}")
if [ -d $OUTPUT_DIR/data ]; then DATA_TARGETS+=("$OUTPUT_DIR/data"); fi
SCOPE='"scope": "data+ascent"'
if [ ${{#DATA_TARGETS[@]}} -gt 0 ]; then
    RECORDED=0
    # An existing record is read first; one that cannot be read, or that
    # cannot be matched to a job (RUN_JOB_ID unset), is never replaced, and
    # the output is kept.
    REC=""
    REC_OK=1
    if [ -e "$DATA_RECORD" ]; then
        REC=$(cat "$DATA_RECORD") || REC_OK=0
    fi
    if [ "$REC_OK" = 0 ]; then
        echo "Cannot read $DATA_RECORD; keeping it and the run's output."
    elif [ -e "$DATA_RECORD" ] && [ -z "${{RUN_JOB_ID:-}}" ]; then
        echo "$DATA_RECORD exists and RUN_JOB_ID is unset; keeping it and the run's output."
        echo "Resubmit with: sbatch --export=ALL,RUN_JOB_ID=<run job> $OUTPUT_DIR/reduce.sbat"
    elif [ -n "${{RUN_JOB_ID:-}}" ] && printf '%s' "$REC" | grep -q "\\"job\\": \\"${{RUN_JOB_ID}}\\""; then
        if printf '%s' "$REC" | grep -q "$SCOPE" || [ ${{#ASCENT_TARGETS[@]}} -eq 0 ]; then
            echo "Output of job $RUN_JOB_ID already recorded; finishing its deletion."
            RECORDED=1
        else
            # Recorded before Ascent's output was counted: add it now.
            echo "Adding Ascent's output to job $RUN_JOB_ID's record..."
            if printf '%s' "$REC" | grep -q '"files": [0-9]*.*"bytes": [0-9]' \\
                && find "${{ASCENT_TARGETS[@]}}" -type f -printf '%s\\n' > $OUTPUT_DIR/data_sizes.txt \\
                && awk -v rec="$REC" '{{n++; b+=$1}} END {{
                    match(rec, /"files": [0-9]+/); f = substr(rec, RSTART + 9, RLENGTH - 9) + n
                    match(rec, /"bytes": [0-9]+/); by = substr(rec, RSTART + 9, RLENGTH - 9) + b
                    sub(/"files": [0-9]+/, "\\"files\\": " f, rec); sub(/"bytes": [0-9]+/, sprintf("\\"bytes\\": %.0f", by), rec)
                    sub(/}}$/, ", \\"scope\\": \\"data+ascent\\"}}", rec); print rec }}' \\
                    $OUTPUT_DIR/data_sizes.txt > "$DATA_RECORD.tmp" \\
                && mv "$DATA_RECORD.tmp" "$DATA_RECORD"; then
                RECORDED=1
                cat "$DATA_RECORD"
            else
                echo "Could not add Ascent's output to the record; keeping it."
                rm -f "$DATA_RECORD.tmp"
            fi
            rm -f $OUTPUT_DIR/data_sizes.txt
        fi
    else
        echo "Counting the run's output: ${{DATA_TARGETS[*]}}..."
        if find "${{DATA_TARGETS[@]}}" -type f -printf '%s\\n' > $OUTPUT_DIR/data_sizes.txt \\
            && awk -v job="${{RUN_JOB_ID:-}}" -v when="$(date +%FT%T)" \\
                '{{n++; b+=$1}} END {{printf "{{\\"job\\": \\"%s\\", \\"files\\": %d, \\"bytes\\": %.0f, \\"deleted\\": \\"%s\\", \\"scope\\": \\"data+ascent\\"}}\\n", job, n, b, when}}' \\
                $OUTPUT_DIR/data_sizes.txt > "$DATA_RECORD.tmp" \\
            && mv "$DATA_RECORD.tmp" "$DATA_RECORD"; then
            RECORDED=1
            cat "$DATA_RECORD"
        else
            echo "Could not record the run's output; keeping it."
            rm -f "$DATA_RECORD.tmp"
        fi
        rm -f $OUTPUT_DIR/data_sizes.txt
    fi
    if [ "$RECORDED" = 1 ]; then
        echo "Deleting ${{DATA_TARGETS[*]}}..."
        find "${{DATA_TARGETS[@]}}" -type f -print0 | xargs -0 -r -n 2000 -P 16 rm -f
        rm -rf "${{DATA_TARGETS[@]}}"
    fi
fi
"""


def drops_data_output(exp):
    """True for runs whose data/ output is deleted after the reduction (see
    DATA_CLEANUP): every data run, any backend, inline or in transit, and the
    baselines. Never the initialisations, whose data/ holds the checkpoint."""
    if exp["workload"] == "initialization":
        return False
    return exp["backend"] == "baseline" or exp["workload"] == "data_save"


# =============================================================================
# DISK SIZING (#198)
# =============================================================================
# Every run's disk need (bytes and files) is computed from its generated
# settings, the way the programs write: grid L, output steps (steps,
# plotgap, restart step, overwrite_last_step), backend and rank layout.
# The generator warns about runs that cannot fit the quota at all, refuses
# them with --quota-tib/--quota-files, records the estimate in each run's
# settings.json ("expected_output") and writes every run's need to
# <output-dir>/run_sizes.tsv, which the sweep's feeder reads
# (large-runs/feed_sizes.sh) instead of a table of name patterns. A flat
# 20 TiB for every hero data run let the 24 TiB hero3072 in transit ADIOS2
# data runs start beside the 8.1 TiB 8192^3 checkpoint, and both died at
# the quota after 21.85 TB (investigations/fullscale-failures-
# investigation-2026-11-29.md, section 3).
#
# The coefficients were checked against the sweep's data_output.json
# records (sites/shaheen/README.md, "Disk sizing"): within 0.1% for ADIOS2
# and Catalyst data and the checkpoints, 0.3 to 1.3% above for Ascent data.
SCRATCH_QUOTA_TIB = 31.0  # lfs quota -u kressjm /scratch, 29 Nov 2026
SCRATCH_QUOTA_FILES = 2000000
TIB = 1024**4
# u and v, both doubles (simulation/gray-scott.h); every backend writes both.
FIELD_BYTES = 2 * 8
# BP5 writes data.0 .. data.<aggregators-1> plus md.0, md.idx, mmd.0 and
# profiling.json, once for all steps. Metadata measured 0.8 to 1.9 kB per
# writer rank per step; 2 kB keeps the estimate on the safe side.
BP5_FIXED_FILES = 4
BP5_META_BYTES_PER_WRITER_STEP = 2048
# The checkpoint's NumAggregators in ADIOS_XML_TEMPLATE (SimulationCheckpoint).
# The checkpoints on Shaheen were written with one subfile per node by an
# older adios2.xml; only their file count differs.
CHECKPOINT_AGGREGATORS = 1
# Catalyst (.vti per rank in a .vtpd) and PVTI: raw appended arrays plus an
# XML header of about 1.2 kB per file; the per-step .vtpd/.pvti is one more.
VTK_FILE_OVERHEAD_BYTES = 2048
# Ascent's relay extract (blueprint/mesh/hdf5) goes through Conduit's HDF5
# writer, which compresses large arrays: 0.652 to 0.658 of the raw u, v and
# int32 ascent_ghosts at 1024^3 to 4096^3. Data dependent; 0.66 errs high.
ASCENT_HDF5_RATIO = 0.66
# One PNG per output step for every render (2 to 5 MB measured at 2048^2).
IMAGE_BYTES = 8 * 1024**2
# Logs, per-node timings and telemetry, at their largest (before the
# reduction tars them): 1.6 MB and 2 files per node at 4096 nodes, plus
# slurm logs (up to 160 MB) and Darshan logs.
RUN_BYTES_PER_NODE = 2 * 1024**2
RUN_FILES_PER_NODE = 2
# The simulation's step log grows with the steps. RUN_BYTES_PER_NODE was
# measured on 41-step runs: 508 to 510 bytes per rank and step (6 Dec 2026).
# A node with more than STEP_LOG_NODE_BUDGET writes one file per rank
# (kNodeBudget, common/perf_logger.cpp).
STEP_LOG_BYTES = 550
STEP_LOG_STEPS = 41
STEP_LOG_NODE_BUDGET = 256 * 1024**2
RUN_FIXED_BYTES = 512 * 1024**2
RUN_FIXED_FILES = 200
# The in transit reader runs 8 ranks per staging node (CMD_INTRANSIT).
READER_RANKS_PER_NODE = 8


def mpi_dims_create(n):
    """MPI_Dims_create(n, 3, {0, 0, 0}): the most balanced three factors,
    largest first. Both programs split their ranks with it
    (simulation/gray-scott.cpp, analysis/adios_reader.cpp)."""
    best = None
    c = 1
    while c * c * c <= n:
        if n % c == 0:
            rest = n // c
            b = c
            while b * b <= rest:
                if rest % b == 0:
                    a = rest // b
                    if best is None or (a - c, a) < (best[0] - best[2], best[0]):
                        best = (a, b, c)
                b += 1
        c += 1
    return best


def output_steps(config, restart_step):
    """How many times the simulation calls its writer: every step `it` in
    [restart_step, steps) with it >= burn_in_steps and it % plotgap == 0
    (simulation/main.cpp). The in transit reader handles each step sent."""
    start = max(restart_step, config.get("burn_in_steps", 0))
    end = config["steps"]
    gap = config["plotgap"]
    first = -(-start // gap) * gap
    if first >= end:
        return 0
    return (end - 1 - first) // gap + 1


def _bp5(L, steps, writers, aggregators):
    """Bytes and files of one BP5 output holding `steps` steps."""
    if steps <= 0:
        return 0, 0
    return (
        steps * (FIELD_BYTES * L**3 + BP5_META_BYTES_PER_WRITER_STEP * writers),
        aggregators + BP5_FIXED_FILES,
    )


def _sim_geometry(L, ranks):
    """Points and cells over all simulation blocks, ghost layers included:
    each block is its share of L plus one halo point on each side, so the
    sum along an axis split in p is L + 2p points and L + p cells."""
    points = cells = 1
    for p in mpi_dims_create(ranks):
        points *= L + 2 * p
        cells *= L + p
    return points, cells


def _reader_geometry(L, ranks, decomposition):
    """Points and cells over all in transit reader pieces: every piece but
    the last along an axis holds one extra plane (adios_reader.cpp), so an
    axis split in p sums to L + p - 1 points and L - 1 cells."""
    parts = mpi_dims_create(ranks) if decomposition == "brick" else (ranks, 1, 1)
    points = 1
    for p in parts:
        points *= L + min(p, L) - 1
    return points, (L - 1) ** 3


def _per_rank_files(geometry, point_bytes, cell_bytes, ranks, steps, ratio=1.0):
    """One file per rank per step plus one index file per step (Catalyst's
    .vtpd, PVTI's .pvti, Ascent's .root)."""
    if steps <= 0:
        return 0, 0
    points, cells = geometry
    per_step = ratio * (points * point_bytes + cells * cell_bytes)
    per_step += (ranks + 1) * VTK_FILE_OVERHEAD_BYTES
    return int(steps * per_step), steps * (ranks + 1)


def images_per_step(exp):
    """Images a render writes per output step: one for every template,
    except Paper 1's Kombyne render, which writes an x, a y and a z slice
    (copy_pipeline_files picks that template for it). Counted from the
    template, so a view added there is counted here."""
    if exp.get("paper") == "paper1" and exp["backend"] == "kombyne":
        return PAPER1_KOMBYNE_RENDER_TEMPLATE.count("file_pattern:")
    return 1


def run_output_estimate(exp, config, config_stage, restart_step):
    """Bytes and files a run leaves on /scratch at most, from the settings
    it is generated with (run_settings) and the step it restarts from.

    data_bytes/data_files are the backend output (for an initialisation, the
    checkpoint it keeps); bytes/files add images, logs, timings and
    telemetry. With overwrite_last_step only the last step is kept."""
    L = config["L"]
    nodes = exp["sim_nodes"] + exp.get("stage_nodes", 0)
    sim_ranks = exp["sim_nodes"] * SYSTEM_CONFIG["mpi_per_node"]
    renders = exp["workload"] in ("rendering", "volume", "isosurface")
    steps = 0
    data = (0, 0)
    images = 0
    if exp["workload"] == "initialization":
        if config.get("checkpoint"):
            data = _bp5(L, 1, sim_ranks, CHECKPOINT_AGGREGATORS)
        basis = "checkpoint"
    else:
        steps = output_steps(config, restart_step)
        if config_stage is None:
            out, settings = config["output_type"], config
            ranks = sim_ranks
            aggregators = exp["sim_nodes"]
        else:
            # The simulation's SST output stays in memory; the reader writes.
            out, settings = config_stage["output_type"], config_stage
            ranks = exp.get("stage_nodes", 0) * READER_RANKS_PER_NODE
            aggregators = exp.get("stage_nodes", 1)
        kept = min(steps, 1) if settings.get("overwrite_last_step") else steps

        def geom():
            if config_stage is None:
                return _sim_geometry(L, ranks)
            # A reader settings file from before the option holds the
            # slab layout (check_settings_unchanged).
            return _reader_geometry(
                L, ranks, config_stage.get("read_decomposition", "slab")
            )

        basis = out
        if out in ("adios", "adios_writer"):
            data = _bp5(L, kept, ranks, aggregators)
        elif out == "catalyst_io":
            # u, v (vertex) and vtkGhostType (cell, uint8).
            data = _per_rank_files(geom(), FIELD_BYTES, 1, ranks, kept)
        elif out == "pvti" or (out == "kombyne" and not renders):
            # Kombyne's data export: u, v and a ghost mask on the ghosted
            # block (not measured: Shaheen has no Kombyne build). PVTI has
            # written u and v on owned cells only, no ghost arrays, since
            # #181; sizing it as the ghosted block errs high, which is safe.
            data = _per_rank_files(geom(), FIELD_BYTES + 1, 1, ranks, kept)
        elif out == "ascent" and not renders:
            # u, v (vertex) and ascent_ghosts (cell, int32), compressed.
            data = _per_rank_files(
                geom(), FIELD_BYTES, 4, ranks, kept, ASCENT_HDF5_RATIO
            )
        if renders:
            images = steps * images_per_step(exp)
    data_bytes, data_files = data
    log_bytes = log_files = 0
    if exp["workload"] != "initialization":
        run_steps = config["steps"] - restart_step
        per_step = STEP_LOG_BYTES * sim_ranks
        log_bytes = max(0, run_steps - STEP_LOG_STEPS) * per_step
        if run_steps * per_step > STEP_LOG_NODE_BUDGET * exp["sim_nodes"]:
            log_files = sim_ranks
    return {
        "bytes": data_bytes
        + images * IMAGE_BYTES
        + nodes * RUN_BYTES_PER_NODE
        + log_bytes
        + RUN_FIXED_BYTES,
        "files": data_files
        + images
        + nodes * RUN_FILES_PER_NODE
        + log_files
        + RUN_FIXED_FILES,
        "data_bytes": data_bytes,
        "data_files": data_files,
        "output_steps": steps,
        "images": images,
        "basis": basis,
    }


def checkpoint_on_disk(path):
    """Bytes and files of an existing checkpoint directory, or None. The
    checkpoints on Shaheen hold one subfile per node (an older adios2.xml),
    over 3,000 files that the template's estimate would miss."""
    if not os.path.isdir(path):
        return None
    total = files = 0
    for root, _, names in os.walk(path):
        for name in names:
            total += os.lstat(os.path.join(root, name)).st_size
            files += 1
    return total, files


# Keys a recorded settings file needs to be sized from (run_output_estimate).
SIZING_KEYS = ("L", "steps", "plotgap", "output_type")


def recorded_settings(output_dir, exp):
    """A run's settings as an earlier generation wrote them (settings.json,
    and settings-stage.json in transit), or None when they are missing or
    lack what the sizing reads."""

    def load(name):
        try:
            with open(os.path.join(output_dir, name)) as f:
                settings = json.load(f)
        except (OSError, ValueError):
            return None
        if not isinstance(settings, dict) or any(
            k not in settings for k in SIZING_KEYS
        ):
            return None
        return settings

    config = load("settings.json")
    if config is None:
        return None
    config_stage = None
    if exp["type"] == "intransit":
        config_stage = load("settings-stage.json")
        if config_stage is None:
            return None
    return config, config_stage


def size_runs(experiments, args, written=None):
    """Estimate every run (run_output_estimate) and check it against the
    quota less what is held for good: the checkpoints the runs restart from.
    Returns {id: estimate}, each with held_bytes, held_files, quota_bytes,
    quota_files, fits and sized_from added.

    A run is sized from the settings it will run with: this generation's for
    the runs in `written` (None: all of them), and for every other run the
    settings recorded in its directory, since a sweep's finished runs may
    have been generated with other flags (--only-runs, --sizes-only; a run
    with no usable recorded settings falls back to this generation's). An
    initialisation that already holds a checkpoint is never rewritten, so
    its checkpoint is measured on disk."""
    total_steps = {e["id"]: e["total_steps"] for e in experiments}
    quota_tib = getattr(args, "quota_tib", None)
    quota_files = getattr(args, "quota_files", None)
    quota_bytes = int((SCRATCH_QUOTA_TIB if quota_tib is None else quota_tib) * TIB)
    quota_files = SCRATCH_QUOTA_FILES if quota_files is None else quota_files
    sizes = {}
    for exp in experiments:
        is_init = exp["workload"] == "initialization"
        restart = 0 if is_init else total_steps.get(exp.get("parent_id"), 0)
        output_dir = f"{args.results_dir}/{exp['id']}"
        settings = None
        sized_from = "generated settings"
        if written is not None and exp["id"] not in written:
            settings = recorded_settings(output_dir, exp)
            if settings is not None:
                sized_from = "recorded settings"
        if settings is None:
            # Paths do not change the size; the pipeline file names are
            # unknown until copy_pipeline_files writes them.
            settings = run_settings(
                exp,
                output_dir,
                collections.defaultdict(str),
                args,
                stage_preflight=False,
            )
        s = run_output_estimate(exp, settings[0], settings[1], restart)
        on_disk = (
            checkpoint_on_disk(f"{output_dir}/data/checkpoint.bp") if is_init else None
        )
        if on_disk is not None:
            # Replace the estimated checkpoint by the measured one.
            s["bytes"] += on_disk[0] - s["data_bytes"]
            s["files"] += on_disk[1] - s["data_files"]
            s["data_bytes"], s["data_files"] = on_disk
            sized_from = "checkpoint on disk"
        s["sized_from"] = sized_from
        sizes[exp["id"]] = s
    held = [sizes[e["id"]] for e in experiments if e["workload"] == "initialization"]
    held_bytes = sum(s["data_bytes"] for s in held)
    held_files = sum(s["data_files"] for s in held)
    for exp in experiments:
        s = sizes[exp["id"]]
        # An initialisation's own checkpoint is part of what is held.
        own = (
            (s["data_bytes"], s["data_files"])
            if exp["workload"] == "initialization"
            else (0, 0)
        )
        s.update(
            held_bytes=held_bytes - own[0],
            held_files=held_files - own[1],
            quota_bytes=quota_bytes,
            quota_files=quota_files,
        )
        s["fits"] = (
            s["bytes"] <= quota_bytes - s["held_bytes"]
            and s["files"] <= quota_files - s["held_files"]
        )
    return sizes


def remove_unfit_scripts(experiments, sizes, wanted, args):
    """With --quota-tib/--quota-files: remove every script in the output
    directory whose run cannot fit, since orchestrate.py submits every
    *.sbat there. That includes scripts of other repeat layouts (<id>.sbat
    from --repeats 1, <id>_rNN.sbat from any repeat count), and each is
    judged by its own size (CodeRabbit on #209):

    * a run this generation writes, from this generation's settings (they
      replace the old script);
    * any other run, from the settings recorded in its run directory, as
      size_runs sizes them;
    * a script with no usable recorded settings, from this generation's
      sizing of its configuration, and the line says so.

    Only scripts are removed: a run directory an earlier generation made,
    and anything in it, stays."""
    configs = {}
    for e in experiments:
        configs.setdefault(e.get("repeat_of", e["id"]), e)
    refused_configs = {
        e.get("repeat_of", e["id"]) for e in experiments if not sizes[e["id"]]["fits"]
    }
    writes = set(sizes) if wanted is None else set(wanted)
    total_steps = {e["id"]: e["total_steps"] for e in experiments}
    for name in sorted(os.listdir(args.output_dir)):
        # _rNN, or _rNNN: --repeats 99 --counters makes _r100.
        match = re.fullmatch(r"(.+?)(_r\d{2,})?\.sbat", name)
        if not match or match.group(1) not in configs:
            continue
        run_id = name[: -len(".sbat")]
        config = configs[match.group(1)]
        if run_id in sizes:
            s = sizes[run_id]
            fits = s["fits"]
            how = "this generation's settings" if run_id in writes else s["sized_from"]
        else:
            # Another repeat layout: size it from its own recorded settings.
            ref = sizes[config["id"]]
            exp = dict(config, id=run_id)
            recorded = recorded_settings(f"{args.results_dir}/{run_id}", exp)
            if recorded is None:
                fits = ref["fits"]
                how = "no recorded settings; this generation's flags"
            else:
                s = run_output_estimate(
                    exp,
                    recorded[0],
                    recorded[1],
                    total_steps.get(exp.get("parent_id"), 0),
                )
                fits = (
                    s["bytes"] <= ref["quota_bytes"] - ref["held_bytes"]
                    and s["files"] <= ref["quota_files"] - ref["held_files"]
                )
                how = "recorded settings"
        stale = os.path.join(args.output_dir, name)
        if not fits:
            os.remove(stale)
            print(f"Removed {stale}: it cannot fit ({how})")
        elif match.group(1) in refused_configs and run_id not in writes:
            print(f"Kept {stale}: its own run fits ({how})")


def report_unfit(experiments, sizes, refuse):
    """One line per configuration (repeats together) that cannot fit."""
    seen = {}
    for exp in experiments:
        s = sizes[exp["id"]]
        if s["fits"]:
            continue
        key = exp.get("repeat_of", exp["id"])
        seen.setdefault(key, [s, 0])[1] += 1
    verb = "Refusing" if refuse else "WARNING: cannot fit"
    for key, (s, count) in seen.items():
        print(
            f"{verb} {key}" + (f" (x{count})" if count > 1 else "") + ": needs "
            f"{s['bytes'] / TIB:.2f} TiB and {s['files']} files; the quota "
            f"({s['quota_bytes'] / TIB:.1f} TiB, {s['quota_files']} files) less "
            f"the checkpoints held ({s['held_bytes'] / TIB:.2f} TiB, "
            f"{s['held_files']} files) leaves "
            f"{(s['quota_bytes'] - s['held_bytes']) / TIB:.2f} TiB and "
            f"{s['quota_files'] - s['held_files']} files"
        )
    if seen and not refuse:
        print(
            "  (generated anyway; --quota-tib/--quota-files leave these runs out; "
            "sites/shaheen/README.md, Disk sizing)"
        )


RUN_SIZES_COLUMNS = (
    "id",
    "nodes",
    "bytes",
    "files",
    "data_bytes",
    "data_files",
    "output_steps",
    "held_bytes",
    "held_files",
    "fits",
    "sized_from",
)


def write_run_sizes(path, experiments, sizes):
    """<output-dir>/run_sizes.tsv: one line per run (refused ones too, with
    fits "no"), written whole and renamed so a feeder never reads half."""
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write("\t".join(RUN_SIZES_COLUMNS) + "\n")
        for exp in experiments:
            s = dict(sizes[exp["id"]])
            s["id"] = exp["id"]
            s["nodes"] = exp["sim_nodes"] + exp.get("stage_nodes", 0)
            s["fits"] = "yes" if s["fits"] else "no"
            f.write("\t".join(str(s[c]) for c in RUN_SIZES_COLUMNS) + "\n")
    os.replace(tmp, path)


# One-node job that reduces a run's per-rank timings (#72). Written next to
# each run as reduce.sbat and submitted by the run's job when it ends.
REDUCE_TEMPLATE = """#!/bin/bash
#SBATCH --job-name=reduce_{id}
#SBATCH --account={account}
#SBATCH --partition={partition}
#SBATCH --nodes=1
# One node, so a long limit costs little: reducing 65536 per-rank timer
# files took over 54 minutes (1024 + 32 node sweep run, 15 Nov 2026).
#SBATCH --time=4:00:00
#SBATCH --output={output_dir}/reduce-%j.out
#SBATCH --error={output_dir}/reduce-%j.err

OUTPUT_DIR="{output_dir}"
echo "PHASE reduce_start $(date +%s.%N)"

# 1. Activate the Python environment only now: inside the run it breaks
#    Catalyst (sites/shaheen/README.md).
echo "Activating Python virtual environment..."
module load python
source {perf_env}/bin/activate

REDUCE={repo_path}/Miniapps/gray-scott/sites/shaheen/2026-WOIV-scripts/reduce_timers.py

# One reduction per run at a time. mkdir is atomic on Lustre, where flock may
# not be. A job killed outright (time limit) leaves the lock behind; remove
# $OUTPUT_DIR/reduce.lock by hand once no reduction of this run is running.
LOCK=$OUTPUT_DIR/reduce.lock
if ! mkdir $LOCK 2>/dev/null; then
    echo "Another reduction holds $LOCK ($(cat $LOCK/job 2>/dev/null)); not reducing."
    exit 1
fi
echo "$SLURM_JOB_ID" > $LOCK/job
trap 'rm -rf $LOCK' EXIT
# A later job of this run owns the directory (run_job.txt, written when a run
# starts): this reduction was queued for an earlier job that was killed, and
# its data cleanup would delete the later run's output. Do nothing.
OWNER_RUN=$(cat $OUTPUT_DIR/run_job.txt 2>/dev/null)
if [ -n "${{RUN_JOB_ID:-}}" ] && [ -n "$OWNER_RUN" ] && [ "$OWNER_RUN" != "$RUN_JOB_ID" ]; then
    echo "Job $OWNER_RUN, a later run, owns $OUTPUT_DIR; this reduction (for job $RUN_JOB_ID) does nothing."
    exit 0
fi
# By hand, the job has to be named: this directory may hold the measurements
# of several, and one job's must not be taken for another's. Only a run from
# before run_job.txt has no job to name.
if [ -z "${{RUN_JOB_ID:-}}" ] && [ -e $OUTPUT_DIR/run_job.txt ]; then
    echo "RUN_JOB_ID is not set; not reducing. The last job here was ${{OWNER_RUN:-unknown}}."
    echo "Once it has ended, and if its log has a 'PHASE run_start' line, use:"
    echo "  sbatch --export=ALL,RUN_JOB_ID=${{OWNER_RUN:-<run job>}} $OUTPUT_DIR/reduce.sbat"
    echo "Without that line it measured nothing, and this would clear an earlier job's"
    echo "results: sites/shaheen/README.md, \"Reducing a run again\", says what to do."
    exit 1
fi
{data_cleanup}
# Archive a directory atomically: write the archive under a temporary name,
# rename it, then remove the directory.
archive() {{
    tar -czf $OUTPUT_DIR/$1.tar.gz.tmp -C $OUTPUT_DIR $1/ \
        && mv $OUTPUT_DIR/$1.tar.gz.tmp $OUTPUT_DIR/$1.tar.gz \
        && rm -rf $OUTPUT_DIR/$1/
}}

# Whose exports are these? <id>_reduced_job.txt names the job whose
# measurements were last reduced here (written just below, for every run;
# older results fall back to the telemetry's <id>_tel_job.txt). If it is
# not this reduction's job, clear every measurement export first, before
# anything can fail or exit, so this job never ends up beside an earlier
# job's summary or CSVs. Without RUN_JOB_ID (a run from before run_job.txt)
# the exports are taken as this job's. The Ascent CSV is always made again
# from its job's own log (5. below), so it is cleared for every reduction.
OWN_EXPORTS=1
rm -f "{results_dir}/{id}_ascent.csv"
if [ -n "${{RUN_JOB_ID:-}}" ]; then
    OWNER=$(cat "{results_dir}/{id}_reduced_job.txt" 2>/dev/null \\
        || cat "{results_dir}/{id}_tel_job.txt" 2>/dev/null)
    if [ "$OWNER" != "$RUN_JOB_ID" ]; then
        OWN_EXPORTS=0
        rm -f "{results_dir}/{id}_summary.json" "{results_dir}/{id}_writer.csv" \\
            "{results_dir}/{id}_reader.csv" "{results_dir}/{id}_catalyst.csv"
        # The earlier job's archives are set aside (kept, under its job ID),
        # so no later reduction of this job can restore them as its own.
        # Nothing reads them afterwards: delete them by hand when no longer
        # wanted (sites/shaheen/README.md, Telemetry).
        for d in perf reader_timers catalyst_timers; do
            if [ -f $OUTPUT_DIR/$d.tar.gz ]; then
                # Stop before the owner marker below moves to this job if the
                # archive cannot be set aside: a retry then tries again
                # instead of taking the earlier job's archive as this job's.
                if ! mv $OUTPUT_DIR/$d.tar.gz $OUTPUT_DIR/$d.job${{OWNER:-unknown}}.tar.gz; then
                    echo "Could not set $d.tar.gz (job ${{OWNER:-unknown}}) aside; not reducing."
                    exit 1
                fi
                echo "$d.tar.gz is job ${{OWNER:-unknown}}'s: kept as $d.job${{OWNER:-unknown}}.tar.gz"
            fi
        done
    fi
    echo "$RUN_JOB_ID" > "{results_dir}/{id}_reduced_job.txt"
fi

# A rerun after a successful reduction finds only the archives: restore them.
# Only for a rerun of the same job (OWN_EXPORTS): another job's archives
# would be reduced as this job's, and the Catalyst timers carry no run record
# to check. Extract into a temporary directory and move it into place only if
# tar succeeds, so a failed extraction never looks like a complete one. The
# archive is kept until the new one replaces it.
for d in perf reader_timers catalyst_timers; do
    if [ "$OWN_EXPORTS" = 1 ] && [ ! -d $OUTPUT_DIR/$d ] && [ -f $OUTPUT_DIR/$d.tar.gz ]; then
        echo "Restoring $d/ from $d.tar.gz..."
        rm -rf $OUTPUT_DIR/$d.restore && mkdir $OUTPUT_DIR/$d.restore
        if tar -xzf $OUTPUT_DIR/$d.tar.gz -C $OUTPUT_DIR/$d.restore \
            && mv $OUTPUT_DIR/$d.restore/$d $OUTPUT_DIR/$d; then
            rm -rf $OUTPUT_DIR/$d.restore
        else
            echo "Could not restore $d/ from $d.tar.gz; not reducing."
            rm -rf $OUTPUT_DIR/$d.restore
            exit 1
        fi
    fi
done

# A rerun of this reduction restores archives (above), so a directory here
# may be an earlier job's when this job wrote none. other_job is true when a
# run record names a job other than this reduction's: that directory is then
# neither reduced nor exported, and the earlier job's exports are removed, so
# this job's results never carry another job's measurements. Without
# RUN_JOB_ID (a run from before run_job.txt), and for records from before
# slurm_job_id, everything is taken as before.
other_job() {{
    [ -n "${{RUN_JOB_ID:-}}" ] && [ -f "$1" ] && grep -q slurm_job_id "$1" \\
        && ! grep -Eq "slurm_job_id.: ?.${{RUN_JOB_ID}}[^0-9]" "$1"
}}

# 2. Simulation timings: the newest run directory under perf/ (README.md,
#    Performance). Keep its metadata.json and summary.json beside the CSV.
SIM_PERF=$(ls -dt $OUTPUT_DIR/perf/*/ 2>/dev/null | head -1)
# An earlier job's run record must not stay beside this job's results (its
# hostnames would be taken for this job's simulation nodes).
rm -f "{results_dir}/{id}_metadata.json"
if [ -n "$SIM_PERF" ] && other_job "$SIM_PERF/metadata.json"; then
    echo "$SIM_PERF is another job's, not $RUN_JOB_ID's: not reduced; its exports removed."
    rm -f "{results_dir}/{id}_summary.json" "{results_dir}/{id}_writer.csv"
elif [ -n "$SIM_PERF" ]; then
    echo "Reducing $SIM_PERF..."
    cp "$SIM_PERF/metadata.json" "{results_dir}/{id}_metadata.json" 2>/dev/null
    cp "$SIM_PERF/summary.json" "{results_dir}/{id}_summary.json" 2>/dev/null
    # Compress only after a successful reduction, so a failure keeps the raw logs.
    if python "$REDUCE" "$SIM_PERF" "{results_dir}/{id}_writer.csv"; then
        echo "Compressing perf/..."
        archive perf
    else
        echo "Reduction of $SIM_PERF failed; perf/ kept."
    fi
fi

# 3. Reader timings (in transit runs).
# A reader record from an earlier job of this experiment must not stay
# beside this job's results, whether or not this job wrote one.
rm -f "{results_dir}/{id}_reader_metadata.json"
if [ -d "$OUTPUT_DIR/reader_timers" ] && other_job "$OUTPUT_DIR/reader_timers/metadata.json"; then
    echo "reader_timers/ is another job's, not $RUN_JOB_ID's: not reduced; its export removed."
    rm -f "{results_dir}/{id}_reader.csv"
elif [ -d "$OUTPUT_DIR/reader_timers" ]; then
    # The reader's own run record (build, commit, platform, libraries), beside
    # the simulation's {id}_metadata.json, before the directory is archived.
    cp "$OUTPUT_DIR/reader_timers/metadata.json" "{results_dir}/{id}_reader_metadata.json" 2>/dev/null
    echo "Reducing reader_timers..."
    if python "$REDUCE" "$OUTPUT_DIR/reader_timers" "{results_dir}/{id}_reader.csv"; then
        echo "Compressing reader_timers..."
        archive reader_timers
    else
        echo "Reduction of reader_timers failed; reader_timers/ kept."
    fi
fi

# 4. Catalyst stage timers (in transit Catalyst runs; catalyst_timers.py).
if [ -d "$OUTPUT_DIR/catalyst_timers" ]; then
    echo "Reducing catalyst_timers..."
    if python "$(dirname "$REDUCE")/catalyst_timers.py" "$OUTPUT_DIR/catalyst_timers" "{results_dir}/{id}_catalyst.csv"; then
        echo "Compressing catalyst_timers..."
        archive catalyst_timers
    else
        echo "Reduction of catalyst_timers failed; catalyst_timers/ kept."
    fi
fi

# 5. Ascent image write times (ascent_timers.py; empty, not 0, from an Ascent
#    without the image-times patch). The log carries its job's ID and stays
#    where the run wrote it: one small file, never archived, so no other
#    job's times can be taken for this one's.
ASCENT_LOG=$OUTPUT_DIR/ascent_images_${{RUN_JOB_ID:-none}}.txt
if [ -f "$ASCENT_LOG" ]; then
    echo "Reducing $ASCENT_LOG..."
    python "$(dirname "$REDUCE")/ascent_timers.py" "$ASCENT_LOG" \\
        "$OUTPUT_DIR/data" "{results_dir}/{id}_ascent.csv" \\
        || echo "Reduction of $ASCENT_LOG failed."
fi

{telemetry_reduce}echo "PHASE reduce_end $(date +%s.%N)"
"""

# --telemetry: per-node power, CPU, memory and NIC counters at 1 Hz, Slurm
# step accounting with energy, and an environment snapshot, for the Paper 2
# telemetry corpus (sites/shaheen/README.md, "Telemetry"). Off by default.
# The sampler is one task per node with --overlap; on 2 nodes beside a step
# using every core it neither delayed that step nor changed its time beyond
# run-to-run noise (15 Nov 2026).
TELEMETRY_START = """# --- Telemetry (--telemetry) ---
# One directory per job, so a resubmitted run never mixes its samples with
# an earlier job's, and each job's reduction reads only its own.
TEL=$OUTPUT_DIR/telemetry/$SLURM_JOB_ID
mkdir -p $TEL/nodes
echo "$SLURM_JOB_ID" > $TEL/job_id
# Slurm samples tasks and energy every 600 s by default on Shaheen, which
# leaves short steps with no memory or energy figures.
export SLURM_ACCTG_FREQ=task=30,energy=30
module list > $TEL/modules.txt 2>&1
env | grep -E '^(SLURM_|OMP_|OSPRAY_|GALLIUM_|VTK_|TBB_|MALLOC_|FI_|CM_|MPICH_|Sst_|ADIOS2_|LD_LIBRARY_PATH=)' | sort > $TEL/env.txt
for b in "$EXE_SIM" "$EXE_STAGE"; do echo "== $b"; ldd "$b" 2>&1; done > $TEL/ldd.txt
(cat "{repo_path}/SOURCE.txt" 2>/dev/null; git -C "{repo_path}" describe --always --dirty 2>/dev/null) > $TEL/source.txt
# What ran, by file identity (#253, #254): each program's and library's real
# path, size, mtime and inode (a swap behind a symlinked install path changes
# them while ldd's path stays), sha256 of the programs, this script, the
# generator and the sampler, each install's build-provenance.json, and a
# stack id. About a second; never stops the job.
GS_SCRIPTS={repo_path}/Miniapps/gray-scott/sites/shaheen/2026-WOIV-scripts
timeout 300 python3 -I $GS_SCRIPTS/run_manifest.py --out $TEL/run.json --run-id {id} \\
    --exe sim="$EXE_SIM" {stage_exe}\\
    --script "{results_dir}/{id}_job.sbat" --generator $GS_SCRIPTS/generate_experiments.py \\
    --sampler $GS_SCRIPTS/node_sampler.sh --settings $OUTPUT_DIR/settings.json \\
    $([ -f $OUTPUT_DIR/settings-stage.json ] && echo --settings $OUTPUT_DIR/settings-stage.json) \\
    {manifest_extra}|| echo "run manifest failed (rc $?); the run goes on"
# How fast /scratch and the software tree answer now (job_storage_probe.py);
# again at the end of the job.
timeout 300 python3 -I $GS_SCRIPTS/job_storage_probe.py --out $TEL/storage_start.json \\
    --repo {repo_path} --write-dir $OUTPUT_DIR --software {software_root} \\
    || echo "storage probe failed (rc $?); the run goes on"
scontrol show job $SLURM_JOB_ID > $TEL/job.txt 2>&1
# Where the nodes sit on the network (Slurm's tree: leaf switch of 16
# nodes, then the 256-node dragonfly group); corpus_index.py turns it and
# the node lists into placement columns.
scontrol show topology > $TEL/topology.txt 2>&1
# The platform before the run: one line per node (kernel, CPU frequency
# driver, governor and boost, memory, NUMA nodes, NIC firmware and link),
# so a node that differs is visible, and the full detail of one node. Each
# probe is limited to 120 s, so a hung tool on a bad node cannot hold the
# allocation; these steps shift Slurm's step numbers (the run is step 3, or
# later when --catalyst-stage adds its copy steps before them).
PLATFORM={repo_path}/Miniapps/gray-scott/sites/shaheen/2026-WOIV-scripts/node_platform.sh
srun --overlap --network=no_vni --mpi=none \\
    --nodes=$SLURM_NNODES --ntasks=$SLURM_NNODES --ntasks-per-node=1 --cpus-per-task=1 --mem=1G \\
    --output=$TEL/platform_nodes.txt --error=$TEL/platform_nodes.err timeout 120 $PLATFORM line \\
    || echo "platform capture failed (rc $?); the run goes on"
srun --overlap --network=no_vni --mpi=none --nodes=1 --ntasks=1 --cpus-per-task=1 --mem=1G \\
    --output=$TEL/platform.txt --error=$TEL/platform.txt timeout 120 $PLATFORM full \\
    || echo "platform capture failed (rc $?); the run goes on"
# No Slingshot VNI and no MPI wire-up for the sampler: it uses neither, and
# with the defaults the step took network resources that MPI_Init in the
# run's step then could not get (fi_getinfo "No data available") on some
# nodes: both 1920 + 128 sweep runs and one 64 + 4 run failed that way.
srun --overlap --network=no_vni --mpi=none \\
    --nodes=$SLURM_NNODES --ntasks=$SLURM_NNODES --ntasks-per-node=1 --cpus-per-task=1 --mem=1G \\
    --output=$TEL/sampler.log --error=$TEL/sampler.log \\
    {repo_path}/Miniapps/gray-scott/sites/shaheen/2026-WOIV-scripts/node_sampler.sh $TEL/nodes 1 &
TEL_PID=$!
# Out of the job table: the sampler is not one of the run's steps, and
# TELEMETRY_STOP ends it by PID.
disown $TEL_PID
{idle_baseline}# Cray MPICH's NIC counters for MPI traffic (the simulation's halos and
# collectives): a summary over the job's NICs (min, mean, max) printed to
# the job's output when MPI finalizes; the reduction saves it.
export MPICH_OFI_CXI_COUNTER_REPORT=2
{darshan_start}"""

# Darshan for --telemetry: every file read and write of the run (POSIX,
# MPI-IO, STDIO, Lustre striping), one log per MPI job. Preloaded only for
# the run's own srun commands: set after the sampler starts, unset after.
DARSHAN_START = """mkdir -p $TEL/darshan
export DARSHAN_LOG_DIR_PATH=$TEL/darshan
export LD_PRELOAD={darshan_prefix}/lib/libdarshan.so${{LD_PRELOAD:+:$LD_PRELOAD}}
"""

# The sampler runs 2 s past the run's end, so every node has a sample after
# PHASE run_end (the run's energy is read between samples around the markers;
# killed at once, the last samples came before it, 8 Dec 2026).
TELEMETRY_STOP = """unset LD_PRELOAD
sleep 2
kill $TEL_PID 2>/dev/null
for i in $(seq 1 10); do kill -0 $TEL_PID 2>/dev/null || break; sleep 1; done
timeout 300 python3 -I $GS_SCRIPTS/job_storage_probe.py --out $TEL/storage_end.json \\
    --repo {repo_path} --write-dir $OUTPUT_DIR --software {software_root} \\
    || echo "storage probe failed (rc $?)"
"""

# The --counters repeat (#254): perf stat per rank (perf_rank_wrap.sh, files
# on node-local /tmp) and Darshan's DXT trace. Never on a timed repeat: DXT
# made the in transit reader step 3.7% longer than without it (8 Dec 2026).
COUNTERS_START = """# --counters repeat: per rank hardware counters and the DXT I/O trace.
export DXT_ENABLE_IO_TRACE=1
"""
COUNTERS_STOP = """# Each node's perf files from /tmp into one tar ($TEL/counters/<node>.tar).
# Only this user's own directory, not a symlink (perf_rank_wrap.sh's check).
# A job killed before this step (cancel, time limit, node failure) leaves
# the directory on its nodes: Shaheen's Slurm epilog empties /tmp at the end
# of every job, so that is the cleanup on kill, as for --catalyst-stage.
mkdir -p $TEL/counters
srun --overlap --network=no_vni --mpi=none \\
    --nodes=$SLURM_NNODES --ntasks=$SLURM_NNODES --ntasks-per-node=1 --cpus-per-task=1 --mem=1G \\
    bash -c "d=/tmp/gs-counters-$SLURM_JOB_ID; [ -d \\$d ] && [ ! -L \\$d ] && [ -O \\$d ] || exit 0; tar -cf $TEL/counters/\\$(hostname -s).tar -C \\$d . && rm -rf \\$d" \\
    || echo "COUNTERS: collection failed on some node (rc $?); its files stay in /tmp/gs-counters-$SLURM_JOB_ID"
"""

# Idle baseline (#254): the nodes' power with only the sampler running, so
# the run's energy splits into what the nodes draw anyway and what the run
# adds. The sampler's cumulative pm_counters at these two markers give it
# (summarize_telemetry.py, "phases"). --idle-baseline-s 0 leaves it out.
# The span starts only once every node's sampler has two samples: srun
# starts the samplers asynchronously, and on 8 Dec 2026 their first samples
# came 0.1-0.4 s after the marker, outside which no energy can be read.
IDLE_SHORT_ABOVE_NODES = 64
# One awk reads at most 3 lines of each node's file per check (thousands of
# files at scale), and the wait ends after 60 s of wall time whatever
# happens; a node still without samples then gets no phase energy.
# The wait is part of every --telemetry job, the idle span only when its
# length is positive: without the wait the samplers can start after
# PHASE run_start, and the run phase has no energy (CodeRabbit on #262).
SAMPLER_READY = """SAMPLER_WAIT_END=$((SECONDS + 60))
while [ $SECONDS -lt $SAMPLER_WAIT_END ]; do
    n=$(awk 'FNR == 3 { n++; nextfile } END { print n + 0 }' $TEL/nodes/*.csv 2>/dev/null)
    [ "${n:-0}" -ge "$SLURM_NNODES" ] && break
    sleep 0.5
done
"""
IDLE_BASELINE = """echo "PHASE idle_start $(date +%s.%N)"
sleep {seconds}
echo "PHASE idle_end $(date +%s.%N)"
"""

TELEMETRY_REDUCE = """# 6. Telemetry (--telemetry): Slurm's step accounting, once the run's steps
#    are final (the database lags about a minute), then a summary and an
#    archive of the per-node samples.
# The run's job passes its ID (RUN_JOB_ID); to rerun by hand, use
# sbatch --export=ALL,RUN_JOB_ID=<run job> reduce.sbat.
TEL=$OUTPUT_DIR/telemetry/${{RUN_JOB_ID:-none}}
if [ -z "$RUN_JOB_ID" ] && [ -d $OUTPUT_DIR/telemetry ]; then
    echo "RUN_JOB_ID not set; telemetry not reduced (see reduce.sbat)."
fi
if [ -f $TEL/job_id ]; then
    RUN_JOB=$(cat $TEL/job_id)
    # The experiment-level exports below hold one job's telemetry. If they
    # belong to another job of this experiment (or to an older reduction
    # that recorded no job), remove them all first, so nothing of that job
    # is ever left beside this one's results, whatever fails below.
    TJ="{results_dir}/{id}_tel_job.txt"
    if [ "$(cat "$TJ" 2>/dev/null)" != "$RUN_JOB" ]; then
        rm -rf "{results_dir}/{id}_sacct.txt" "{results_dir}/{id}_telemetry.json" \\
            "{results_dir}/{id}_darshan" "{results_dir}/{id}_mpich_cxi_summary.txt" \\
            "{results_dir}/{id}_tel_env.txt" "{results_dir}/{id}_tel_modules.txt" \\
            "{results_dir}/{id}_tel_ldd.txt" "{results_dir}/{id}_tel_source.txt" \\
            "{results_dir}/{id}_tel_topology.txt" "{results_dir}/{id}_tel_platform.txt" \\
            "{results_dir}/{id}_tel_platform_nodes.txt" \\
            "{results_dir}/{id}_run.json" "{results_dir}/{id}_storage_start.json" \\
            "{results_dir}/{id}_storage_end.json" "{results_dir}/{id}_counters.json"
        echo "$RUN_JOB" > "$TJ"
    fi
    # Accounting counts only once sacct answers, lists the run's numbered
    # steps, and none of them is still active. A failed or empty answer is
    # asked again; if none is final within 3 minutes there is no sacct.txt
    # and the summary has no Slurm steps, rather than a partial list.
    FIELDS=JobIDRaw,JobName,Start,End,Elapsed,NNodes,NTasks,NodeList,State,ExitCode,TotalCPU,UserCPU,SystemCPU,MaxRSS,MaxRSSNode,AveRSS,TRESUsageInTot,TRESUsageOutTot,ConsumedEnergyRaw,AveCPUFreq
    # A refresh replaces sacct.txt only with an answer that passes; an
    # earlier final answer for this job is kept otherwise.
    for i in $(seq 1 18); do
        if sacct -j $RUN_JOB -P -o $FIELDS > $TEL/sacct.tmp 2>/dev/null \\
            && grep -q -E "^$RUN_JOB\\.[0-9]" $TEL/sacct.tmp \\
            && ! cut -d'|' -f9 $TEL/sacct.tmp | grep -q -E 'RUNNING|PENDING|COMPLETING|REQUEUED'; then
            mv $TEL/sacct.tmp $TEL/sacct.txt
            break
        fi
        sleep 10
    done
    if [ -f $TEL/sacct.tmp ] && [ -f $TEL/sacct.txt ]; then
        echo "sacct gave no final answer this time; the earlier one is kept."
    fi
    rm -f $TEL/sacct.tmp
    if [ -f $TEL/sacct.txt ]; then
        cp $TEL/sacct.txt "{results_dir}/{id}_sacct.txt"
    else
        echo "sacct gave no final answer for job $RUN_JOB; no Slurm step accounting."
    fi
    # Darshan: a text total of every log, then the logs themselves beside
    # the other results (one log per MPI job).
    if [ -d $TEL/darshan ] && [ -x "{darshan_prefix}/bin/darshan-parser" ]; then
        # A log counts as parsed only if darshan-parser succeeds and prints no
        # "Error:" (3.4.7 reports a truncated module record that way and still
        # exits 0); otherwise its output is kept as <log>.parse-failed.txt and
        # the corpus index leaves the run's Darshan totals empty.
        for log in $(find $TEL/darshan -name '*.darshan' 2>/dev/null); do
            out="${{log%.darshan}}"
            rm -f "$out.total.txt" "$out.parse-failed.txt" "$out.by_program.json"
            if "{darshan_prefix}/bin/darshan-parser" --total --perf "$log" > "$out.total.tmp" 2>&1 \\
                && ! grep -q '^Error:' "$out.total.tmp"; then
                mv "$out.total.tmp" "$out.total.txt"
                # One log holds both programs of an MPMD launch: split its
                # I/O by rank, simulation ranks first (#254).
                if (set -o pipefail; "{darshan_prefix}/bin/darshan-parser" "$log" 2>/dev/null \\
                    | python {repo_path}/Miniapps/gray-scott/sites/shaheen/2026-WOIV-scripts/darshan_by_program.py --sim-ranks {sim_ranks} \\
                    > "$out.by_program.tmp"); then
                    mv "$out.by_program.tmp" "$out.by_program.json"
                else
                    rm -f "$out.by_program.tmp"; echo "Darshan split by program failed for $log"
                fi
            else
                mv "$out.total.tmp" "$out.parse-failed.txt"
                echo "darshan-parser could not read $log; see $out.parse-failed.txt"
            fi
        done
        # This job's logs replace an earlier job's of the same experiment,
        # through a fresh directory, so the index never sums two runs. With
        # -exec ... + find fails if cp does, and the old export stays.
        DX="{results_dir}/{id}_darshan"
        rm -rf "$DX.tmp" && mkdir -p "$DX.tmp" \\
            && find $TEL/darshan \\( -name '*.darshan' -o -name '*.total.txt' -o -name '*.by_program.json' -o -name '*.parse-failed.txt' \\) -exec cp -t "$DX.tmp/" {{}} + \\
            && rm -rf "$DX" && mv "$DX.tmp" "$DX"
    fi
    # Cray MPICH's NIC counter summary, from the run's job output, and the
    # job's PHASE markers for the energy per phase (summarize_telemetry.py).
    if [ -f $OUTPUT_DIR/slurm-$RUN_JOB.out ]; then
        grep '^PHASE ' $OUTPUT_DIR/slurm-$RUN_JOB.out > $TEL/phases.txt
        sed -n '/MPICH Slingshot CXI Counter Summary/,/^PHASE run_end/p' $OUTPUT_DIR/slurm-$RUN_JOB.out \\
            | grep -v '^PHASE' > $TEL/mpich_cxi_summary.txt
        [ -s $TEL/mpich_cxi_summary.txt ] && cp $TEL/mpich_cxi_summary.txt "{results_dir}/{id}_mpich_cxi_summary.txt"
    fi
    # A rerun after a successful reduction finds only the archive: restore it.
    if [ ! -d $TEL/nodes ] && [ -f $TEL/nodes.tar.gz ]; then
        tar -xzf $TEL/nodes.tar.gz -C $TEL || {{ echo "Could not restore telemetry/nodes; summary kept."; rm -rf $TEL/nodes; }}
    fi
    # The captures from before the run, whatever the summary below does.
    # Straight to this experiment's names: reductions of other runs share
    # the results directory.
    for f in env modules ldd source topology platform platform_nodes; do
        [ -f $TEL/$f.txt ] && cp $TEL/$f.txt "{results_dir}/{id}_tel_$f.txt"
    done
    # The run's manifest and the storage probes (#254).
    for f in run storage_start storage_end; do
        [ -f $TEL/$f.json ] && cp $TEL/$f.json "{results_dir}/{id}_$f.json"
    done
    # The --counters repeat's perf files, per program (summarize_counters.py).
    if {{ [ -d $TEL/counters ] || [ "{counters_run}" = 1 ]; }} && python {repo_path}/Miniapps/gray-scott/sites/shaheen/2026-WOIV-scripts/summarize_counters.py $TEL/counters $TEL/counters.json {counters_expect}; then
        cp $TEL/counters.json "{results_dir}/{id}_counters.json"
    fi
    SUMMARY="{results_dir}/{id}_telemetry.json"
    if [ -d $TEL/nodes ] && python {repo_path}/Miniapps/gray-scott/sites/shaheen/2026-WOIV-scripts/summarize_telemetry.py $TEL "$SUMMARY.tmp"; then
        mv "$SUMMARY.tmp" "$SUMMARY"
        (cd $TEL && tar -czf nodes.tar.gz.tmp nodes/ && mv nodes.tar.gz.tmp nodes.tar.gz && rm -rf nodes/)
    else
        rm -f "$SUMMARY.tmp"
        echo "Telemetry summary failed; telemetry/nodes and any earlier summary kept."
    fi
fi

"""

CMD_INLINE = """srun --exclusive --propagate=NOFILE --hint=nomultithread \\
    --nodes={sim_nodes} --ntasks={sim_ranks} --ntasks-per-node={mpi_per_node} --cpus-per-task={sim_cpus} --mem-bind=v,local --cpu-bind=threads \\
    $EXE_SIM \\
    --logging-level={logging_level} \\
    --settings-file=$OUTPUT_DIR/settings.json
"""

CMD_INTRANSIT = """srun --exclusive --propagate=NOFILE --hint=nomultithread --kill-on-bad-exit=1 \\
    --nodes={sim_nodes}{sim_nodelist} --ntasks={sim_ranks} --ntasks-per-node={mpi_per_node} --cpus-per-task={sim_cpus} --mem-bind=v,local --cpu-bind=threads \\
    $EXE_SIM \\
    --logging-level={logging_level} \\
    --settings-file=$OUTPUT_DIR/settings.json \\
    : \\
    --exclusive --nodes={stage_nodes}{stage_nodelist} --ntasks={stage_ranks} --ntasks-per-node=8 {reader_cpus} --mem-bind=v,local --cpu-bind=threads \\
    env {reader_env} \\
    $EXE_STAGE \\
    --settings $OUTPUT_DIR/settings-stage.json \\
    --file $OUTPUT_DIR/data/grayScott \\
    --block-mode repartition \\
    --engine SST \\
    --mpi-split-color=1 \\
    --adios-verbose 0
"""

# Two srun steps, one per program, sharing the job's VNI so SST can connect
# across steps (--network=job_vni; #72). Each step gets its own nodes. The
# run's status is the first non-zero of the two.
CMD_INTRANSIT_STEPS = """# Which step ends first? Each srun alone holds the write end of a pipe (7 the
# simulation's, 8 the reader's); when it is gone, however it ended, the Bash
# subshell reading that pipe writes the step's name to fd 9. No polling with
# read -t: Bash can lose its timer and then waits for ever (AGENTS.md). No
# wait -n: Bash 4.4 (Shaheen) and 5.1 miss a step that a signal ended before
# the call. The subshells sleep, and no program starts on a node that runs
# ranks.
exec 9<> <(:)
exec 7> >(read -r _; echo simulation >&9)
exec 8> >(exec 7>&-; read -r _; echo reader >&9)
srun --network=job_vni --exclusive --propagate=NOFILE --hint=nomultithread \\
    --nodes={sim_nodes} --ntasks={sim_ranks} --ntasks-per-node={mpi_per_node} --cpus-per-task={sim_cpus} --mem-bind=v,local --cpu-bind=threads \\
    $EXE_SIM \\
    --logging-level={logging_level} \\
    --settings-file=$OUTPUT_DIR/settings.json 8>&- 9>&- &
SIM_PID=$!
srun --network=job_vni --exclusive --propagate=NOFILE {reader_hint} \\
    --nodes={stage_nodes} --ntasks={stage_ranks} --ntasks-per-node=8 {reader_cpus} --mem-bind=v,local --cpu-bind=threads \\
    env {reader_env} \\
    $EXE_STAGE \\
    --settings $OUTPUT_DIR/settings-stage.json \\
    --file $OUTPUT_DIR/data/grayScott \\
    --block-mode repartition \\
    --engine SST \\
    --mpi-split-color=1 \\
    --adios-verbose 0 7>&- 9>&- &
STAGE_PID=$!
exec 7>&- 8>&-
read -r -u 9 FIRST
exec 9>&-
# Like --kill-on-bad-exit for MPMD: if the first step to end failed, stop the
# other, which would otherwise wait for its peer until the time limit.
stop_other() {{
    [ $1 -eq 0 ] && return
    echo "The $FIRST step failed with status $1; stopping the other step."
    kill $2 2>/dev/null
}}
if [ "$FIRST" = simulation ]; then
    wait $SIM_PID; SIM_RC=$?
    stop_other $SIM_RC $STAGE_PID
    wait $STAGE_PID; STAGE_RC=$?
else
    wait $STAGE_PID; STAGE_RC=$?
    stop_other $STAGE_RC $SIM_PID
    wait $SIM_PID; SIM_RC=$?
fi
echo "Simulation exit status: $SIM_RC, reader exit status: $STAGE_RC"
( exit $(( SIM_RC != 0 ? SIM_RC : STAGE_RC )) )
"""


def _minutes(limit):
    """Slurm time "[D-]H:MM:SS" (or "MM:SS") in minutes."""
    days, _, rest = limit.rpartition("-")
    parts = [int(x) for x in rest.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, sec = parts
    return (int(days) if days else 0) * 1440 + h * 60 + m + sec / 60


def reader_overwrites(exp):
    """True when the in transit reader overwrites its last output
    (--transit-data-overwrite): Catalyst and Ascent data runs only."""
    return (
        TRANSIT_DATA_OVERWRITE
        and exp["type"] == "intransit"
        and exp["workload"] == "data_save"
        and exp.get("stage_pipeline", "").split("_")[0] in ("catalyst", "ascent")
    )


# Per results directory: {configuration: [its repeats' directories]}.
_REPEAT_DIRS = {}


def check_repeats_launched_alike(results_dir, exp):
    """Refuse a run launched unlike its configuration's runs in results_dir.

    corpus_index.py summarises a configuration's runs together, whatever
    --repeats made them. The configuration is found by its rule: repeat_of,
    or the run ID without _rNN.
    """
    config = exp.get("repeat_of") or re.sub(r"_r\d{2,}$", "", exp["id"])
    # One listing for all runs: the directory holds thousands, on Lustre.
    if results_dir not in _REPEAT_DIRS:
        dirs = {}
        if os.path.isdir(results_dir):
            for name in sorted(os.listdir(results_dir)):
                dirs.setdefault(re.sub(r"_r\d{2,}$", "", name), []).append(name)
        _REPEAT_DIRS[results_dir] = dirs
    for name in _REPEAT_DIRS[results_dir].get(config, []):
        path = os.path.join(results_dir, name, "settings.json")
        if not os.path.exists(path):
            continue
        try:
            with open(path) as f:
                settings = json.load(f)
        except ValueError as err:
            raise SystemExit(
                f"{path} cannot be parsed ({err}), so {exp['id']} cannot be "
                "checked against it. Repair or move that run's directory."
            )
        stage = settings.get("catalyst_stage") or {}
        steps = exp["total_steps"]
        for key, then, now in (
            (
                "catalyst_stage",
                stage.get("enabled", False),
                catalyst_stage(exp)["enabled"],
            ),
            (
                "fixed_addresses",
                settings.get("fixed_addresses", False),
                fixed_addresses(exp),
            ),
            ("steps", settings.get("steps", steps), steps),
        ):
            if then != now:
                raise SystemExit(
                    f"{path} has {key} {then}; {exp['id']} would have {now}, and runs "
                    "of one configuration must be launched alike. Use another "
                    "--results-dir."
                )


def check_settings_unchanged(output_dir, exp):
    """Refuse to regenerate a run with different recorded settings.

    The experiment ID includes neither the reader decomposition and
    shared-plane setting (in transit runs), the SST EndStep barrier and
    queue policy (every run), the ParaView build (catalyst_lib_path) nor
    Ascent's tiled rendering, so generations with other values into the same
    --results-dir share directories, and new settings would sit beside the
    old run's numbers. Files written before an option existed hold its old
    behaviour: slab, planes read, no barrier, Block, the 6.0.1 Catalyst,
    Ascent's default tiling. The initialisation runs, often shared between
    results directories, are not checked.
    """
    decomposition, planes = reader_decomposition(exp)
    checks = [
        ("adios_endstep_barrier", False, ADIOS_ENDSTEP_BARRIER),
        ("catalyst_lib_path", LEGACY_CATALYST_LIB_PATH, CATALYST_LIB_PATH),
        ("catalyst_stage", {"enabled": False}, catalyst_stage(exp)),
        ("fixed_addresses", False, fixed_addresses(exp)),
    ]
    if exp["type"] == "intransit":
        checks += [
            ("read_decomposition", "slab", decomposition),
            ("reader_shared_planes", "read", planes),
        ]
    # Ascent's tiled rendering is recorded in the file that holds the Ascent
    # options; a file without it was written for Ascent's default (tiled in
    # 0.9.6).
    tiled_file = (
        "settings-stage.json" if exp["type"] == "intransit" else "settings.json"
    )
    for name in ("settings.json", "settings-stage.json"):
        path = os.path.join(output_dir, name)
        if not os.path.exists(path):
            continue
        with open(path) as f:
            settings = json.load(f)
        file_checks = list(checks)
        # The reader's overwrite_last_step, in settings-stage.json; a file
        # without it was written before the option, without overwrite.
        if name == "settings-stage.json":
            file_checks.append(("overwrite_last_step", False, reader_overwrites(exp)))
        # A --counters repeat holds perf and DXT measurements: regenerating
        # its directory as a timed repeat (or the reverse) would put those
        # measurements in the timed medians (#254, CodeRabbit on #262).
        # Nor do runs of another length belong beside it (--outputs).
        if name == "settings.json":
            steps = exp["total_steps"]
            file_checks.append(("steps", steps, steps))
            file_checks.append(("counters", False, bool(exp.get("counters"))))
        if name == tiled_file and ascent_renders(exp):
            file_checks.append(
                ("ascent_tiled_rendering", "Ascent default", ASCENT_TILED_RENDERING)
            )
        for key, legacy, current in file_checks:
            old = settings.get(key, legacy)
            if old != current:
                raise SystemExit(
                    f"{path} has {key} {old}; generating {current} would put its "
                    f"settings beside that run's results. Use another --results-dir."
                )
    # The SST queue policy lives in the run's adios2.xml; a file without it
    # (or written before the option) counts as Block.
    xml_path = os.path.join(output_dir, "adios2.xml")
    if os.path.exists(xml_path):
        old = "Block"
        try:
            root = ET.parse(xml_path).getroot()
        except ET.ParseError as err:
            raise SystemExit(
                f"{xml_path} cannot be parsed ({err}); not overwriting it."
            )
        io = root.find("./io[@name='SimulationOutput']")
        for param in io.iter("parameter") if io is not None else []:
            if param.get("key") == "QueueFullPolicy":
                old = param.get("value", "Block")
        if old != QUEUE_FULL_POLICY:
            raise SystemExit(
                f"{xml_path} has QueueFullPolicy {old}; generating {QUEUE_FULL_POLICY} would put it "
                f"beside that run's results. Use another --results-dir."
            )


# Threads for the in transit reader: 8 ranks per staging node, 24 cores each.
# Ascent's VTK-m runs on OpenMP and wants its 24 threads bound one per core:
# unbound, its slice render took 0.4 s more per step at 64 + 4 nodes. Paper 1
# jobs keep this binding for every backend, as they were run (#71).
ASCENT_READER_ENV = "OMP_NUM_THREADS=24 OMP_PLACES=cores OMP_PROC_BIND=close"
# Catalyst has no OpenMP threads to bind, and the binding hurts it:
# OMP_PROC_BIND pins the process's main thread to its first place, one core,
# and every thread that is not OpenMP's inherits that mask. OSPRay's and VTK's
# TBB pools and llvmpipe's threads all ran on one core of the rank's 24, and
# the render was single-threaded (sites/shaheen/README.md, "Catalyst reader
# performance"). Unbound, they spread over the rank's 24 cores, which srun's
# --cpu-bind gives the whole process. LP_NUM_THREADS sizes llvmpipe's pool.
CATALYST_READER_ENV = "OMP_NUM_THREADS=24 OMP_PROC_BIND=false LP_NUM_THREADS=24"
# Catalyst stage timers: each reader rank writes ParaView's scoped log of
# these categories to catalyst_timers/ (CATALYST_TIMERS_PROLOGUE), and the
# reduction job turns it into named timers (catalyst_timers.py).
CATALYST_TIMER_ENV = (
    "GS_CATALYST_TIMERS=1 PARAVIEW_LOG_CATALYST_VERBOSITY=INFO "
    "PARAVIEW_LOG_PIPELINE_VERBOSITY=INFO PARAVIEW_LOG_RENDERING_VERBOSITY=INFO"
)

# Inline Catalyst runs in the simulation ranks, whose one thread
# OMP_PROC_BIND=spread pins to the first CPU of the rank's mask; OSPRay's and
# VTK's TBB pools and llvmpipe's threads inherit that one CPU, so inline
# rendering ran on one core per rank (4-6 threads, all on one CPU; 30 Nov
# 2026). Unbound, as in the Catalyst reader above, they use the rank's whole
# mask: 6 CPUs, 3 cores (sim_cpus_per_task). The simulation's thread then is
# not pinned either; its stencil time is unchanged (sites/shaheen/README.md,
# "Inline visualization threads"). Ascent keeps the binding: its rendering is
# OpenMP (Viskores), and unbound it was slower.
INLINE_CATALYST_ENV = "OMP_PROC_BIND=false OMP_NUM_THREADS={cpus} LP_NUM_THREADS={cpus}"


def inline_viz_env(exp, telemetry=False):
    """export lines for an inline run's visualization threads ("" if none)."""
    if exp.get("paper") == "paper1" or exp["type"] != "inline":
        return ""
    if exp["backend"] != "catalyst":
        return ""
    env = INLINE_CATALYST_ENV.format(cpus=SYSTEM_CONFIG["sim_cpus_per_task"])
    # The stage timers the in transit reader has (png_write among them), from
    # rank 0 only (#254): execute holds the PNG write to /scratch otherwise.
    if telemetry:
        env += " " + CATALYST_TIMER_ENV + " GS_CATALYST_TIMERS_RANKS=0"
    return (
        "# Inline Catalyst: its threads may use the rank's whole CPU mask\n"
        "# (INLINE_CATALYST_ENV in the generator), and rank 0 logs the\n"
        "# Catalyst stage timers (CATALYST_TIMER_ENV).\n"
        + "".join(f"export {kv}\n" for kv in env.split())
    )


def reader_decomposition(exp):
    """The reader's decomposition and shared-plane setting for a run.

    Paper 1 jobs keep the slab layout with planes read from the writers,
    as they were run (#71); every other run gets READ_DECOMPOSITION and
    READER_SHARED_PLANES.
    """
    if exp.get("paper") == "paper1":
        return "slab", "read"
    return READ_DECOMPOSITION, READER_SHARED_PLANES


def reader_smt(exp):
    """--reader-smt applies to every in transit run but Paper 1's (as run, #71)."""
    return READER_SMT and exp.get("paper") != "paper1"


def ascent_renders(exp):
    """Whether a run renders with a Paper 2 Ascent template (tiled_rendering set)."""
    if exp.get("paper") == "paper1" or exp["workload"] == "initialization":
        return False
    if exp["type"] == "intransit":
        backend = exp.get("stage_pipeline", "adios_data").split("_")[0]
    else:
        backend = exp["backend"]
    return backend == "ascent" and any(
        w in exp["workload"] for w in ("rendering", "volume", "isosurface")
    )


# Ascent renders and saves an image in one filter, so its own timings cannot
# tell the two apart. An Ascent with patches/ascent-0.9.6-image-times.patch
# appends each image's encode and write time to this file (#255); any other
# ignores the variable. Only the rank that saves the images writes (rank 0).
# One file per job, emptied first: a requeued job keeps its ID, and Ascent
# appends. The times are optional: if the file cannot be emptied or made (no
# inodes left), the run renders without it, and has no <id>_ascent.csv. Only
# an earlier attempt's file that cannot be removed either stops the job: its
# times would be taken for this one's.
ASCENT_IMAGE_TIMES = """export ASCENT_IMAGE_TIMES=$OUTPUT_DIR/ascent_images_$SLURM_JOB_ID.txt
if ! : > $ASCENT_IMAGE_TIMES; then
    if ! rm -f $ASCENT_IMAGE_TIMES; then
        echo "JOB ABORTED: could not empty or remove $ASCENT_IMAGE_TIMES."
        exit 1
    fi
    echo "WARNING: could not write $ASCENT_IMAGE_TIMES; this run's image write times are not recorded."
    unset ASCENT_IMAGE_TIMES
fi
"""


def reader_env(exp):
    """Environment for an in transit run's reader srun (see above).

    Paper 1 jobs keep the environment they were run with (#71). Every other
    reader gets READER_MALLOC_ENV, and with --reader-smt 48 threads on the
    rank's 24 cores instead of 24.
    """
    if exp.get("paper") == "paper1":
        return ASCENT_READER_ENV
    if exp.get("stage_pipeline", "").startswith("catalyst_"):
        env = CATALYST_READER_ENV + " " + CATALYST_TIMER_ENV
        if reader_smt(exp):
            env = env.replace("OMP_NUM_THREADS=24", "OMP_NUM_THREADS=48")
            env = env.replace("LP_NUM_THREADS=24", "LP_NUM_THREADS=48")
    else:
        env = ASCENT_READER_ENV
        if reader_smt(exp):
            env = env.replace(
                "OMP_NUM_THREADS=24 OMP_PLACES=cores",
                "OMP_NUM_THREADS=48 OMP_PLACES=threads",
            )
    env = env + " " + READER_MALLOC_ENV
    if catalyst_stage(exp)["enabled"]:
        env += " " + stage_env()
    return env


def stage_env():
    """Environment that makes a program load ParaView from the staged copy."""
    # PREFER_ENV puts CATALYST_IMPLEMENTATION_PATHS before the program's
    # catalyst_load/search_paths (catalyst_lib_path, the Lustre install);
    # CATALYST_LIB_DIR is where the Catalyst scripts find ParaView's
    # plugins; LD_LIBRARY_PATH (with GS_READER_RUNPATH or GS_SIM_RUNPATH)
    # the libraries.
    lib = CATALYST_STAGE_DIR + "/lib"
    return (
        f"CATALYST_IMPLEMENTATION_PREFER_ENV=1 CATALYST_IMPLEMENTATION_PATHS={lib}/catalyst"
        f" CATALYST_LIB_DIR={lib}/catalyst LD_LIBRARY_PATH={lib}${{LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}}"
    )


def catalyst_stage_tarball():
    """The staging tarball for CATALYST_LIB_PATH's install and its sha256.

    build-catalyst-stage.sh writes <build dir>-lib.tar and .sha256 beside the
    build directory holding <install>/lib/catalyst. The checksum is checked
    against the tarball once per generation, so a tarball changed after it
    was recorded is never staged under the old checksum.
    """
    if "tarball" not in _STAGE_CACHE:
        install = os.path.dirname(os.path.dirname(CATALYST_LIB_PATH.rstrip("/")))
        tarball = os.path.dirname(install) + "-lib.tar"
        try:
            with open(tarball + ".sha256") as f:
                recorded = f.read().split()[0]
        except (OSError, IndexError):
            raise SystemExit(
                f"--catalyst-stage needs {tarball} and its .sha256: run "
                f"sites/shaheen/build-catalyst-stage.sh {install}"
            )
        digest = hashlib.sha256()
        with open(tarball, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 24), b""):
                digest.update(chunk)
        if digest.hexdigest() != recorded:
            raise SystemExit(
                f"{tarball} does not match its .sha256 ({recorded}); rebuild it "
                "with build-catalyst-stage.sh rather than reuse it"
            )
        _STAGE_CACHE["tarball"] = (tarball, recorded)
    return _STAGE_CACHE["tarball"]


_STAGE_CACHE = {}

# The programs that staged runs use (--bin-path), set in __main__.
STAGED_BIN_PATH = None


def check_bin_path_builds(bin_path, allow_mixed):
    """Refuse a --bin-path whose programs mix builds in one process.

    The same check every job makes (library_provenance.py), made once before
    hundreds of jobs are written: two OpenMP runtimes, two MPI libraries, or
    libraries of ours from more than one compiler or not EXPECTED_COMPILER.
    The 23 Nov 2026 sweep binaries would have been refused (a CCE-built
    Ascent beside the GCC 13 stack). With ParaView's lib/ on the library
    path, as in the jobs. Stub programs (the tests) have no libraries.
    """
    script = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "library_provenance.py"
    )
    programs = [os.path.join(bin_path, b) for b in ("gray-scott", "analysis-reader")]
    env = dict(os.environ)
    pv_lib = os.path.dirname(CATALYST_LIB_PATH.rstrip("/"))
    env["LD_LIBRARY_PATH"] = pv_lib + (
        ":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else ""
    )
    r = subprocess.run(
        [sys.executable, "-I", script, "--binaries"]
        + programs
        + ["--expect-compiler", EXPECTED_COMPILER, "--strict"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        universal_newlines=True,
        env=env,
    )
    print(r.stdout, end="")
    if r.returncode == 0:
        return
    if allow_mixed:
        print(
            "--allow-mixed-builds: generating anyway; every job will warn the same way."
        )
        return
    raise SystemExit(
        f"--bin-path {bin_path}: its programs mix builds (above). Rebuild them with "
        "sites/shaheen/build-gray-scott.sh against a clean stack, or pass "
        "--allow-mixed-builds to generate anyway."
    )


def check_runpath(program, option):
    """Refuse to stage for a program whose library path is a DT_RPATH.

    Its DT_RPATH names the Lustre install and is searched before
    LD_LIBRARY_PATH, so part of ParaView would still load from Lustre while
    the settings say the run was staged. Build it with `option`=ON.
    """
    if ("runpath", program) in _STAGE_CACHE:
        return
    path = os.path.join(STAGED_BIN_PATH or "", program)
    try:
        dynamic = subprocess.run(
            ["readelf", "-d", path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as err:
        raise SystemExit(
            f"--catalyst-stage: cannot read {path}'s dynamic section ({err})"
        )
    if "(RUNPATH)" not in dynamic:
        raise SystemExit(
            f"--catalyst-stage: {path} has no DT_RUNPATH; rebuild it with "
            f"-D{option}=ON, or its DT_RPATH loads ParaView from Lustre"
        )
    _STAGE_CACHE[("runpath", program)] = True


def fixed_addresses(exp):
    """--fixed-addresses applies to every measured run but Paper 1's (as run,
    #71). The initialisations are not timed, and Paper 1 restarts from some."""
    return (
        FIXED_ADDRESSES
        and exp.get("paper") != "paper1"
        and exp["workload"] != "initialization"
    )


def wrap_programs(command, wrapper):
    """The launch command with `wrapper` in front of both programs."""
    return re.sub(r"(?m)^    (?=.*\$EXE_(?:SIM|STAGE) \\$)", f"    {wrapper} ", command)


def staged_nodes(exp):
    """How many nodes a staged run copies ParaView to."""
    return exp["sim_nodes"] if exp["type"] == "inline" else exp["stage_nodes"]


def catalyst_stage(exp):
    """The run's catalyst_stage record: {"enabled": False}, or the stage.

    In transit Catalyst readers are staged, and with --catalyst-stage-inline
    inline Catalyst runs too; never Paper 1's jobs (as run, #71). The copy
    goes to the reader nodes alone, which the MPMD launch places last, or to
    all of an inline run's nodes. The two-step launch does not fix the
    reader's nodes, so its runs are not staged, and their settings say so.
    """
    if CATALYST_STAGE == "off" or exp.get("paper") == "paper1":
        return {"enabled": False}
    inline = exp["type"] == "inline"
    if inline:
        staged = CATALYST_STAGE_INLINE and exp["backend"] == "catalyst"
    else:
        staged = (
            exp["type"] == "intransit"
            and exp.get("stage_pipeline", "").startswith("catalyst_")
            and exp.get("launch") != "steps"
        )
    if not staged:
        return {"enabled": False}
    # By name, ParaView finds the AcceleratedAlgorithms plugin only in the
    # install it was built in; a staged isosurface needs the script to load
    # it by path from CATALYST_LIB_DIR (#126).
    if (
        "isosurface" in exp["workload"]
        if inline
        else exp["stage_pipeline"] == "catalyst_isosurface"
    ) and "CATALYST_LIB_DIR" not in CATALYST_ISOSURFACE_TEMPLATE:
        raise SystemExit(
            f"{exp['id']}: a staged isosurface needs the plugin loaded by path "
            "from CATALYST_LIB_DIR (#126); merge it first"
        )
    method = CATALYST_STAGE
    if method == "auto":
        method = (
            "sbcast" if staged_nodes(exp) >= CATALYST_STAGE_SBCAST_MIN_NODES else "tar"
        )
    if inline:
        check_runpath("gray-scott", "GS_SIM_RUNPATH")
    else:
        check_runpath("analysis-reader", "GS_READER_RUNPATH")
    tarball, sha256 = catalyst_stage_tarball()
    return {
        "enabled": True,
        "method": method,
        "dir": CATALYST_STAGE_DIR,
        "tarball": tarball,
        "sha256": sha256,
    }


# llvmpipe's shader cache off. Mesa keeps it in ~/.cache, which in a Shaheen
# job is /scratch/$USER/.cache on Lustre, and every rank on every node maps
# its index file to write it. When the shaders a pipeline needs were not
# cached yet, the ranks stopped in their first render, asleep on Lustre locks,
# until the time limit: 20 of 21 Paper 2 inline Catalyst render, volume and
# isosurface runs did (sites/shaheen/README.md, "Inline Catalyst hang"). The
# cache only saves the next process its compile; each rank keeps its shaders
# in memory anyway. Paper 1 jobs use softpipe, which compiles nothing, and
# keep their environment as they were run.
MESA_CACHE_LINE = """# llvmpipe's shader cache is on Lustre, where uncached ranks hung (README).
export MESA_SHADER_CACHE_DISABLE=true
"""

# Runs before the run's PHASE run_start, so the copy is timed on its own
# (PHASE stage_start / stage_end) and not as the run's start-up. One task per
# reader node, on the nodes the MPMD launch then names for the readers.
STAGE_SRUN = (
    "srun --overlap --network=no_vni --mpi=none --nodes={stage_nodes} "
    "--nodelist={nodelist} --ntasks={stage_nodes} --ntasks-per-node=1 "
    "--cpus-per-task=1 --mem=4G"
)

# The staged job names each program's nodes: the job's first nodes for the
# simulation, its last for the readers. Without names, Slurm does not put an
# MPMD launch's second program on the job's last nodes: in job 16139690 the
# copy went to nid02813-02816 and the readers ran on nid02811-02812 and
# nid02815-02816, so half of them loaded ParaView from Lustre and could not
# find the staged AcceleratedAlgorithms plugin.
STAGE_NODELISTS = """# --- Catalyst staging: the simulation's and the readers' nodes ---
JOB_HOSTS=$(scontrol show hostnames "$SLURM_JOB_NODELIST")
SIM_NODELIST=$(scontrol show hostlist "$(echo "$JOB_HOSTS" | head -n {sim_nodes} | paste -sd, -)")
STAGE_NODELIST=$(scontrol show hostlist "$(echo "$JOB_HOSTS" | tail -n {stage_nodes} | paste -sd, -)")
STAGE_NODE1=$(echo "$JOB_HOSTS" | tail -n {stage_nodes} | head -n 1)
unset JOB_HOSTS
if [ -z "$SIM_NODELIST" ] || [ -z "$STAGE_NODELIST" ] || [ -z "$STAGE_NODE1" ]; then
    echo "JOB ABORTED: could not split the job's nodes ($SLURM_JOB_NODELIST)."
    exit 1
fi
"""

# A staged inline run copies to every node of the job.
STAGE_NODELISTS_INLINE = """# --- Catalyst staging: every node of this inline run ---
STAGE_NODELIST=$SLURM_JOB_NODELIST
STAGE_NODE1=$(scontrol show hostnames "$SLURM_JOB_NODELIST" | head -n 1)
if [ -z "$STAGE_NODELIST" ] || [ -z "$STAGE_NODE1" ]; then
    echo "JOB ABORTED: could not read the job's nodes ($SLURM_JOB_NODELIST)."
    exit 1
fi
"""

# Run on each staged node once the tarball is in the stage directory: check
# its bytes against the recorded sha256 (the tarball could have changed since
# generation), unpack it, and check the copy holds Catalyst's libraries (a
# copy without them would not fail the run: the loader would quietly take
# them from the Lustre install). The directory is created here with mode 700
# and must not exist yet, so nothing another user left in /tmp is loaded.
STAGE_MKDIR = "mkdir -m 700 $CATALYST_STAGE_DIR"
STAGE_UNPACK = (
    'echo \\"{sha256}  $CATALYST_STAGE_DIR/stage.tar\\" | sha256sum -c --quiet '
    "&& tar -C $CATALYST_STAGE_DIR -xf $CATALYST_STAGE_DIR/stage.tar "
    "&& rm -f $CATALYST_STAGE_DIR/stage.tar "
    "&& test -f $CATALYST_STAGE_DIR/lib/catalyst/libcatalyst-paraview.so "
    "&& test -f $CATALYST_STAGE_DIR/lib/libcatalyst.so.3"
)

STAGE_SETUP_TAR = """# --- Catalyst node-local staging (--catalyst-stage tar) ---
CATALYST_STAGE_DIR={dir}
ST0=$(date +%s.%N); echo "PHASE stage_start $ST0"
# Each staged node copies the tarball from Lustre and unpacks it.
if ! {srun} bash -c "{mkdir} && cp {tarball} $CATALYST_STAGE_DIR/stage.tar && {unpack}"; then
    echo "JOB ABORTED: staging {tarball} to $CATALYST_STAGE_DIR failed."
    {srun} rm -rf -- $CATALYST_STAGE_DIR
    exit 1
fi
"""

STAGE_SETUP_SBCAST = """# --- Catalyst node-local staging (--catalyst-stage sbcast) ---
CATALYST_STAGE_DIR={dir}
ST0=$(date +%s.%N); echo "PHASE stage_start $ST0"
# sbcast copies to a job step's nodes. A step that only sleeps holds the
# staged nodes and writes its step ID, so the tarball reaches those nodes
# alone; then each unpacks its copy.
# sbcast does not create the directory it writes to, so every staged node
# makes it first, in a step of its own that must finish before the copy.
STEP_FILE=$OUTPUT_DIR/stage_step.$SLURM_JOB_ID
rm -f $STEP_FILE
STAGE_OK=0
HOLD_PID=
if {srun} bash -c "{mkdir}"; then
    {srun} bash -c "[ \\$SLURM_PROCID = 0 ] && echo \\$SLURM_STEP_ID > $STEP_FILE; exec sleep 3600" &
    HOLD_PID=$!
    for i in $(seq 1 600); do [ -s $STEP_FILE ] && break; sleep 0.1; done
fi
if [ -s $STEP_FILE ] \\
    && sbcast --jobid=$SLURM_JOB_ID.$(cat $STEP_FILE) -f {tarball} $CATALYST_STAGE_DIR/stage.tar \\
    && {srun} bash -c "{unpack}"; then
    STAGE_OK=1
fi
if [ -n "$HOLD_PID" ]; then kill $HOLD_PID 2>/dev/null; wait $HOLD_PID 2>/dev/null; fi
rm -f $STEP_FILE
if [ $STAGE_OK != 1 ]; then
    echo "JOB ABORTED: staging {tarball} to $CATALYST_STAGE_DIR failed."
    {srun} rm -rf -- $CATALYST_STAGE_DIR
    exit 1
fi
"""

# After either method: the copy's time and what the program resolves from the
# stage, beside the results (the telemetry's ldd.txt and env.txt show the
# job-wide environment, which names the Lustre install).
STAGE_RECORD = """ST1=$(date +%s.%N); echo "PHASE stage_end $ST1"
{{
    echo "catalyst_stage {method}: $CATALYST_STAGE_DIR from {tarball} (sha256 {sha256})"
    echo "stage_start $ST0"
    echo "stage_end $ST1"
    echo "{program} nodes $STAGE_NODELIST"
    echo "== ldd of the {program} on one of its nodes, the stage first on LD_LIBRARY_PATH"
    {srun1} env LD_LIBRARY_PATH=$CATALYST_STAGE_DIR/lib${{LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}} ldd ${exe}
}} > "{results_dir}/{id}_stage.txt" 2>&1
"""

STAGE_CLEANUP = """# Remove the node-local copy, so the next job on these nodes starts clean.
{srun} rm -rf -- $CATALYST_STAGE_DIR || echo "Could not remove $CATALYST_STAGE_DIR on every staged node"
"""


def stage_scripts(exp, results_dir):
    """The job's staging and clean-up blocks ("" when not staged)."""
    stage = catalyst_stage(exp)
    if not stage["enabled"]:
        return "", ""
    inline = exp["type"] == "inline"
    srun = STAGE_SRUN.format(stage_nodes=staged_nodes(exp), nodelist="$STAGE_NODELIST")
    srun1 = STAGE_SRUN.format(stage_nodes=1, nodelist="$STAGE_NODE1")
    template = STAGE_SETUP_SBCAST if stage["method"] == "sbcast" else STAGE_SETUP_TAR
    nodelists = (
        STAGE_NODELISTS_INLINE
        if inline
        else STAGE_NODELISTS.format(
            sim_nodes=exp["sim_nodes"], stage_nodes=exp["stage_nodes"]
        )
    )
    setup = (
        nodelists
        + template.format(
            dir=stage["dir"],
            tarball=stage["tarball"],
            srun=srun,
            mkdir=STAGE_MKDIR,
            unpack=STAGE_UNPACK.format(sha256=stage["sha256"]),
        )
        + STAGE_RECORD.format(
            method=stage["method"],
            tarball=stage["tarball"],
            sha256=stage["sha256"],
            srun1=srun1,
            program="simulation" if inline else "reader",
            exe="EXE_SIM" if inline else "EXE_STAGE",
            results_dir=results_dir,
            id=exp["id"],
        )
    )
    return setup, STAGE_CLEANUP.format(srun=srun)


def generate_settings_json(exp, output_dir, copied_files, args, expected_output=None):
    """Write the run's settings.json (and settings-stage.json in transit).

    expected_output (run_output_estimate) is recorded in settings.json as
    "expected_output"; the programs ignore keys they do not know."""
    config, config_stage = run_settings(exp, output_dir, copied_files, args)
    if config_stage is not None:
        with open(f"{output_dir}/settings-stage.json", "w") as f:
            json.dump(config_stage, f, indent=4)
    if expected_output is not None:
        config["expected_output"] = expected_output
    with open(f"{output_dir}/settings.json", "w") as f:
        json.dump(config, f, indent=4)


def run_settings(exp, output_dir, copied_files, args, stage_preflight=True):
    """The settings of a run, and of its in transit reader (None inline), as
    generate_settings_json writes them. The disk sizing (run_output_estimate)
    reads the same dictionaries, before any file is written."""
    config_stage = None
    is_init = exp["workload"] == "initialization"
    init_noise_level = 0.01
    run_noise_level = 0.00001
    steps = exp["total_steps"]

    # Only Paper 1's inline data runs overwrite the last step, as that paper did
    # (#71). Everything else writes every output step: SST cannot reopen per
    # step, so the in transit simulation never overwrote (its reader can:
    # --transit-data-overwrite, below), and Paper 2's inline data runs now
    # match it. Overwriting replaces the previous step's files, which made the
    # Catalyst write 63% slower per step in a 64+4 A/B (24 Nov 2026), so mixing
    # the two would confound inline against in transit (#72).
    overwrite = (
        exp.get("paper") == "paper1"
        and exp["type"] != "intransit"
        and exp.get("workload") == "data_save"
    )

    config = {
        "L": exp["grid_size"],
        "Du": 0.2,
        "Dv": 0.1,
        "F": 0.03,
        "k": 0.0545,
        "dt": 2.0,
        "noise": init_noise_level if is_init else run_noise_level,
        "steps": steps,
        "burn_in_steps": GLOBAL_SETTINGS["init_burn_in"] if is_init else 0,
        "plotgap": steps + 1
        if is_init
        else exp.get("plotgap", GLOBAL_SETTINGS["plotgap"]),
        "output_file_name": f"{output_dir}/data/grayScott",
        "output_type": "adhoc",
        "mesh_type": "image",
        "checkpoint": True if is_init else False,
        "checkpoint_freq": steps if is_init else 0,
        "checkpoint_output": f"{output_dir}/data/checkpoint.bp" if is_init else "",
        "restart": False if is_init else True,
        "restart_input": f"{os.path.join(args.results_dir, exp.get('parent_id', ''))}/data/checkpoint.bp"
        if not is_init
        else "",
        "overwrite_last_step": overwrite,
        "catalyst_script_path": "",
        "catalyst_lib_path": CATALYST_LIB_PATH,
        # Where the reader loaded ParaView from, when staged (--catalyst-stage).
        # The disk sizing passes stage_preflight=False: staging does not
        # change a run's size, and its checks (reader RUNPATH, tarball) belong
        # to the runs that are generated (CodeRabbit on #209).
        "catalyst_stage": catalyst_stage(exp)
        if stage_preflight
        else {"enabled": False},
        "kombynelite_script_path": "",
        "adios_config": f"{output_dir}/adios2.xml",
        "adios_span": False,
        "adios_memory_selection": True,
        "adios_endstep_barrier": ADIOS_ENDSTEP_BARRIER,
        "read_decomposition": reader_decomposition(exp)[0],
        "reader_shared_planes": reader_decomposition(exp)[1],
        "ascent_options": "",
    }
    # Which configuration this run repeats (REPEATS), for corpus_index.py.
    if "repeat_of" in exp:
        config["repeat_of"] = exp["repeat_of"]
        config["repeat"] = exp["repeat"]
        config["repeats"] = exp["repeats"]
    # The --counters repeat (#254) carries perf and DXT: corpus_index.py
    # keeps it out of the timed repeats' medians.
    if exp.get("counters"):
        config["counters"] = True
    # Started without address randomization (--fixed-addresses): not to be
    # compared with a run that was not. Written only when on.
    if fixed_addresses(exp):
        config["fixed_addresses"] = True

    if is_init:
        config["output_type"] = "none"
    elif exp["type"] == "intransit":
        config["output_type"] = "adios"
        config_stage = config.copy()
        config_stage["output_file_name"] = f"{output_dir}/data/grayScott_staged"
        parts = exp.get("stage_pipeline", "adios_data").split("_")
        stage_backend = parts[0]

        if stage_backend == "catalyst":
            if exp["workload"] == "data_save":
                config_stage["output_type"] = "catalyst_io"
                config_stage[
                    "output_file_name"
                ] = f"{output_dir}/data/grayScott_staged-%04ts.vtpd"
            else:
                config_stage["output_type"] = "catalyst_insitu"
        elif stage_backend == "adios":
            config_stage[
                "output_type"
            ] = "adios_writer"  # Map "adios" to "adios_writer" for the C++ factory
        else:
            config_stage["output_type"] = stage_backend

        # The reader overwrites its last output (reader_overwrites).
        if reader_overwrites(exp):
            config_stage["overwrite_last_step"] = True

        if stage_backend == "ascent":
            config_stage["ascent_options"] = f"{output_dir}/ascent_options.yaml"
            if ascent_renders(exp):
                config_stage["ascent_tiled_rendering"] = ASCENT_TILED_RENDERING
        elif (
            stage_backend == "catalyst"
            and config_stage["output_type"] == "catalyst_insitu"
        ):
            config_stage["catalyst_script_path"] = f"{output_dir}/" + os.path.basename(
                copied_files["pipeline"]
            )
    else:
        if exp["backend"] == "adios":
            config["output_type"] = "adios"
        elif exp["backend"] == "ascent":
            config["output_type"] = "ascent"
            config["ascent_options"] = f"{output_dir}/ascent_options.yaml"
            if ascent_renders(exp):
                config["ascent_tiled_rendering"] = ASCENT_TILED_RENDERING
        elif exp["backend"] == "catalyst":
            if exp["workload"] == "data_save":
                config["output_type"] = "catalyst_io"
                config["output_file_name"] = f"{output_dir}/data/grayScott-%04ts.vtpd"
            else:
                config["output_type"] = "catalyst_insitu"
                config["catalyst_script_path"] = copied_files["pipeline"]
        elif exp["backend"] == "kombyne":
            config["output_type"] = "kombyne"
            config["kombynelite_script_path"] = copied_files["pipeline"]
        elif exp["backend"] == "baseline":
            config["output_type"] = "pvti"
            config["output_file_name"] = f"{output_dir}/data/grayScott-%04ts.vti"
            config["plotgap"] = steps + 2000

    return config, config_stage


def generate_adios_xml(exp, output_dir):
    engine = "SST" if exp["type"] == "intransit" else "BP5"
    rendezvous = 1 if exp["type"] == "intransit" else 0

    # Automatically use RDMA for in-transit to bypass OFI socket limits, MPI for inline
    data_transport = (
        exp.get("transport", "RDMA") if exp["type"] == "intransit" else "MPI"
    )

    # Simulation aggregators (1 per simulation node)
    sim_aggregators = exp["sim_nodes"]

    # Staging aggregators (1 per staging node). Default to 1 for inline runs (unused)
    stage_aggregators = exp.get("stage_nodes", 1)

    xml_content = ADIOS_XML_TEMPLATE.format(
        engine_type=engine,
        rendezvous=rendezvous,
        data_transport=data_transport,
        sim_aggregators=sim_aggregators,
        stage_aggregators=stage_aggregators,
        queue_limit=exp.get("queue_limit", 1),
        queue_full_policy=QUEUE_FULL_POLICY,
    )
    with open(f"{output_dir}/adios2.xml", "w") as f:
        f.write(xml_content)


def copy_pipeline_files(exp, output_dir, repo_root):
    files_to_copy = {}
    mesh_spacing = 0.1
    physical_L = float(exp["grid_size"]) * mesh_spacing
    center_val = physical_L / 2.0
    slice_offset_val = center_val + (mesh_spacing * 6.5)
    cam_up_x, cam_up_y, cam_up_z = 0.206668, 0.933382, -0.293403

    generate_adios_xml(exp, output_dir)

    effective_backend = exp["backend"]
    if exp["backend"] == "baseline":
        return files_to_copy

    if exp["type"] == "intransit" and exp["backend"] == "adios":
        if "stage_pipeline" in exp:
            pipeline_key = exp["stage_pipeline"]
            effective_backend = pipeline_key.split("_")[0]
    else:
        wl_suffix = (
            "data"
            if exp["workload"] == "data_save"
            else ("render" if exp["workload"] == "rendering" else exp["workload"])
        )
        pipeline_key = f"{effective_backend}_{wl_suffix}"

    actions_filename = (
        f"{pipeline_key}.yaml"
        if effective_backend in ["ascent", "kombyne"]
        else f"{pipeline_key}.py"
    )
    dst_action = os.path.join(output_dir, actions_filename)

    # CRITICAL FIX: Separate the camera math so Catalyst zoom doesn't break Ascent
    if effective_backend == "ascent":
        # Original working Ascent camera
        cam_x, cam_y, cam_z = (
            center_val - (physical_L * 1.85),
            center_val + (physical_L * 1.10),
            center_val + (physical_L * 1.85),
        )
        parallel_scale = physical_L * 1.60
    else:
        # Catalyst zoomed out 20%
        cam_x, cam_y, cam_z = (
            center_val - (physical_L * 2.22),
            center_val + (physical_L * 1.32),
            center_val + (physical_L * 2.22),
        )
        parallel_scale = physical_L * 2.21

    # Calculate the voxel diagonal for the raycaster
    ray_step = float(mesh_spacing) * 1.73205

    # Common format dictionary to pass to all templates
    fmt_args = {
        "cam_x": cam_x,
        "cam_y": cam_y,
        "cam_z": cam_z,
        "center": center_val,
        "cam_up_x": cam_up_x,
        "cam_up_y": cam_up_y,
        "cam_up_z": cam_up_z,
        "slice_offset": slice_offset_val,
        "parallel_scale": parallel_scale,
        "ray_step": ray_step,
        # Ascent volume plots take `samples` per ray across the whole grid.
        # About 9 per cell crossed keeps the image free of banding that
        # changes with the rank count (docs/in-situ-backends.md, Ascent);
        # fewer is cheaper. --volume-samples-per-cell sets it.
        "volume_samples": int(
            math.ceil(VOLUME_SAMPLES_PER_CELL * math.sqrt(3) * exp["grid_size"])
        ),
        "tiled_rendering": "true" if ASCENT_TILED_RENDERING else "false",
    }

    if exp["paper"] == "paper1":
        return write_paper1_pipeline(
            exp,
            effective_backend,
            output_dir,
            repo_root,
            files_to_copy,
            physical_L,
            center_val,
            slice_offset_val,
            cam_up_x,
            cam_up_y,
            cam_up_z,
        )

    if effective_backend == "ascent":
        if "rendering" in exp["workload"]:
            with open(dst_action, "w") as f:
                f.write(ASCENT_RENDER_TEMPLATE.format(**fmt_args))
        elif "volume" in exp["workload"]:
            with open(dst_action, "w") as f:
                f.write(ASCENT_VOLUME_TEMPLATE.format(**fmt_args))
        elif "isosurface" in exp["workload"]:
            with open(dst_action, "w") as f:
                f.write(ASCENT_ISOSURFACE_TEMPLATE.format(**fmt_args))
        else:
            shutil.copy2(
                os.path.join(
                    repo_root, "Miniapps/gray-scott", PIPELINE_FILES["ascent_data"]
                ),
                dst_action,
            )

        opts_path = os.path.join(output_dir, "ascent_options.yaml")
        with open(opts_path, "w") as f:
            f.write(
                ASCENT_OPTIONS_TEMPLATE.format(
                    actions_file=actions_filename,
                    timings="true" if ASCENT_TIMINGS else "false",
                )
            )
        files_to_copy["ascent_opts"] = opts_path

    elif effective_backend == "catalyst":
        if "rendering" in exp["workload"]:
            with open(dst_action, "w") as f:
                f.write(CATALYST_RENDER_TEMPLATE.format(**fmt_args))
        elif "volume" in exp["workload"]:
            with open(dst_action, "w") as f:
                f.write(CATALYST_VOLUME_TEMPLATE.format(**fmt_args))
        elif "isosurface" in exp["workload"]:
            with open(dst_action, "w") as f:
                f.write(CATALYST_ISOSURFACE_TEMPLATE.format(**fmt_args))
        else:
            shutil.copy2(
                os.path.join(
                    repo_root, "Miniapps/gray-scott", PIPELINE_FILES["catalyst_data"]
                ),
                dst_action,
            )
        files_to_copy["pipeline"] = dst_action

    elif effective_backend == "kombyne":
        if "rendering" in exp["workload"]:
            with open(dst_action, "w") as f:
                f.write(KOMBYNE_RENDER_TEMPLATE.format(**fmt_args))
        else:
            with open(dst_action, "w") as f:
                f.write(KOMBYNE_DATA_TEMPLATE)
        files_to_copy["pipeline"] = dst_action

    return files_to_copy


def write_paper1_pipeline(
    exp,
    backend,
    output_dir,
    repo_root,
    files_to_copy,
    physical_L,
    center_val,
    slice_offset_val,
    cam_up_x,
    cam_up_y,
    cam_up_z,
):
    """Paper 1's pipeline files, written as on master when Paper 1 was verified (#71)."""
    cam_x, cam_y, cam_z = (
        center_val - (physical_L * 1.85),
        center_val + (physical_L * 1.10),
        center_val + (physical_L * 1.85),
    )
    parallel_scale = physical_L * 1.60
    cam_dist_val = center_val * 4.88
    if backend not in ("ascent", "catalyst", "kombyne"):
        return files_to_copy  # ADIOS2 data: nothing beyond adios2.xml
    render = exp["workload"] == "rendering"
    names = {
        "ascent": ("ascent-extract-png.yaml", PIPELINE_FILES["ascent_data"]),
        "catalyst": ("catalyst-extract-jpg.py", PIPELINE_FILES["catalyst_data"]),
        "kombyne": ("kombyne-extract-png.yaml", PIPELINE_FILES["kombyne_data"]),
    }
    actions_filename = (
        names[backend][0] if render else os.path.basename(names[backend][1])
    )
    dst_action = os.path.join(output_dir, actions_filename)
    if backend == "ascent":
        if render:
            with open(dst_action, "w") as f:
                f.write(
                    PAPER1_ASCENT_RENDER_TEMPLATE.format(
                        cam_x=cam_x,
                        cam_y=cam_y,
                        cam_z=cam_z,
                        center=center_val,
                        cam_up_x=cam_up_x,
                        cam_up_y=cam_up_y,
                        cam_up_z=cam_up_z,
                        slice_offset=slice_offset_val,
                    )
                )
        else:
            shutil.copy2(
                os.path.join(
                    repo_root, "Miniapps/gray-scott", PIPELINE_FILES["ascent_data"]
                ),
                dst_action,
            )
        opts_path = os.path.join(output_dir, "ascent_options.yaml")
        with open(opts_path, "w") as f:
            f.write(
                PAPER1_ASCENT_OPTIONS_TEMPLATE.format(actions_file=actions_filename)
            )
        files_to_copy["ascent_opts"] = opts_path
    elif backend == "catalyst":
        if render:
            with open(dst_action, "w") as f:
                f.write(
                    PAPER1_CATALYST_RENDER_TEMPLATE.format(
                        cam_x=cam_x,
                        cam_y=cam_y,
                        cam_z=cam_z,
                        center=center_val,
                        parallel_scale=parallel_scale,
                        cam_up_x=cam_up_x,
                        cam_up_y=cam_up_y,
                        cam_up_z=cam_up_z,
                        slice_offset=slice_offset_val,
                    )
                )
        else:
            shutil.copy2(
                os.path.join(
                    repo_root, "Miniapps/gray-scott", PIPELINE_FILES["catalyst_data"]
                ),
                dst_action,
            )
        files_to_copy["pipeline"] = dst_action
    elif backend == "kombyne":
        with open(dst_action, "w") as f:
            if render:
                f.write(
                    PAPER1_KOMBYNE_RENDER_TEMPLATE.format(
                        cam_dist=cam_dist_val,
                        center=center_val,
                        slice_offset=slice_offset_val,
                    )
                )
            else:
                f.write(PAPER1_KOMBYNE_DATA_TEMPLATE)
        files_to_copy["pipeline"] = dst_action
    return files_to_copy


def set_outputs(experiments, args):
    """The runs with --outputs, --data-outputs and --transit-gaps applied.

    A Paper 2 run of n outputs, `plotgap` steps apart, ends with the step of
    its last output. A run with another gap is a run of its own, with the gap
    in its ID, beside the usual one.
    """
    # getattr: sites/kw61316/run_generator_locally.py builds its own args.
    outputs = getattr(args, "outputs", None)
    data_outputs = getattr(args, "data_outputs", None)
    usual_gap = GLOBAL_SETTINGS["plotgap"]
    start = {e["id"]: e["total_steps"] for e in experiments}
    out = []
    for exp in experiments:
        out.append(exp)
        if exp.get("paper") != "paper2":
            continue
        n = data_outputs if exp["workload"] == "data_save" else outputs
        first = start[exp["parent_id"]]
        steps = exp["total_steps"] - first
        if n:
            steps = (n - 1) * usual_gap + 1
            exp["total_steps"] = first + steps
        # Only the 16:1 runs, not the staging sweep (_S<nodes>).
        if (
            exp["type"] == "intransit"
            and exp["workload"] == "rendering"
            and not re.search(r"_S\d+_", exp["id"])
        ):
            for gap in getattr(args, "transit_gaps", None) or []:
                run = dict(exp, plotgap=gap)
                run["id"] = re.sub(r"_(N\d+_)", rf"_g{gap}_\1", exp["id"], count=1)
                run["total_steps"] = first + (steps - 1) // usual_gap * gap + 1
                out.append(run)
    return out


def generate_scripts(args):
    os.makedirs(args.output_dir, exist_ok=True)
    EXPERIMENTS = []
    init_info = {}

    def ensure_init(grid_size):
        if grid_size not in init_info:
            init_nodes = INIT_NODE_MAP.get(grid_size, 512)
            init_id = f"init_N{init_nodes:04d}_L{grid_size}"

            # Explicit restart steps based on grid size
            if grid_size == 8192:
                base_steps = 200000
            elif grid_size == 4096:
                base_steps = 130000
            else:
                base_steps = GLOBAL_SETTINGS["init_steps"]  # 65000

            EXPERIMENTS.append(
                {
                    "id": init_id,
                    "paper": "init",
                    "type": "inline",
                    "backend": "adios",
                    "workload": "initialization",
                    "sim_nodes": init_nodes,
                    "grid_size": grid_size,
                    "total_steps": base_steps,
                }
            )
            init_info[grid_size] = (init_id, base_steps)
        return init_info[grid_size]

    # Map the suffix for the directory ID back to the workload logic
    WORKLOAD_MAPPING = [
        ("data", "data_save"),
        ("render", "rendering"),
        ("volume", "volume"),
        ("isosurface", "isosurface"),
    ]

    # --- Paper 1 Generation (Keeping Kombyne) ---
    p1_nodes, p1_grid, p1_stage = 64, 2048, 4
    pid, p1_init_steps = ensure_init(p1_grid)
    p1_target = p1_init_steps + GLOBAL_SETTINGS["paper1_run_steps"]

    EXPERIMENTS.append(
        {
            "id": f"paper1_func_N{p1_nodes:04d}_baseline",
            "paper": "paper1",
            "type": "inline",
            "backend": "baseline",
            "workload": "none",
            "sim_nodes": p1_nodes,
            "grid_size": p1_grid,
            "parent_id": pid,
            "total_steps": p1_target,
        }
    )
    EXPERIMENTS.append(
        {
            "id": f"paper1_func_N{p1_nodes:04d}_inline_adios_data",
            "paper": "paper1",
            "type": "inline",
            "backend": "adios",
            "workload": "data_save",
            "sim_nodes": p1_nodes,
            "grid_size": p1_grid,
            "parent_id": pid,
            "total_steps": p1_target,
        }
    )

    # Kombyne-lite is a prebuilt Open MPI binary and does not link with Cray
    # MPICH, so the Shaheen build has no Kombyne and a Kombyne job would stop
    # at start-up. Paper 1's Kombyne points were run on Ibex. The command line
    # sets with_kombyne from the build's recorded backends (--kombyne auto)
    # or on request (sites/shaheen/README.md, Kombyne).
    p1_backends = ["ascent", "catalyst"]
    stale_kombyne = []
    if getattr(args, "with_kombyne", False):
        p1_backends.append("kombyne")
        print("Paper 1: with its two Kombyne jobs")
    else:
        print("Paper 1: no Kombyne jobs")
        # A script left by an earlier generation would still be found by
        # orchestrate.py (it submits every *.sbat here), so it is removed,
        # once --only-runs has been checked (below): a typo there must stop
        # the generation before anything is removed (CodeRabbit on #209).
        for workload in ("data", "render"):
            stale_kombyne.append(
                os.path.join(
                    args.output_dir,
                    f"paper1_func_N{p1_nodes:04d}_inline_kombyne_{workload}.sbat",
                )
            )
    for backend in p1_backends:
        EXPERIMENTS.append(
            {
                "id": f"paper1_func_N{p1_nodes:04d}_inline_{backend}_data",
                "paper": "paper1",
                "type": "inline",
                "backend": backend,
                "workload": "data_save",
                "sim_nodes": p1_nodes,
                "grid_size": p1_grid,
                "parent_id": pid,
                "total_steps": p1_target,
            }
        )
        EXPERIMENTS.append(
            {
                "id": f"paper1_func_N{p1_nodes:04d}_inline_{backend}_render",
                "paper": "paper1",
                "type": "inline",
                "backend": backend,
                "workload": "rendering",
                "sim_nodes": p1_nodes,
                "grid_size": p1_grid,
                "parent_id": pid,
                "total_steps": p1_target,
            }
        )
        # The analysis reader has no Kombyne backend (only Ascent and Catalyst),
        # so there is no Kombyne in transit run; Paper 1 never had one (#71).
        if backend == "kombyne":
            continue
        EXPERIMENTS.append(
            {
                "id": f"paper1_func_N{p1_nodes:04d}_transit_{backend}_render",
                "paper": "paper1",
                "type": "intransit",
                "backend": "adios",
                "workload": "rendering",
                "sim_nodes": p1_nodes,
                "stage_nodes": p1_stage,
                "grid_size": p1_grid,
                "stage_pipeline": f"{backend}_render",
                "parent_id": pid,
                "total_steps": p1_target,
            }
        )

    # --- Paper 2 Generation (Carte Blanche Matrix + Comm/Compute Bound Stockpiling) ---

    # 1. Strong Scaling Inline
    for nodes in STRONG_SCALING_NODES:
        grid = STRONG_GRID
        pid, p_init_steps = ensure_init(grid)
        target_steps = p_init_steps + GLOBAL_SETTINGS["run_steps"]
        base_id = f"paper2_strong_N{nodes:04d}"

        EXPERIMENTS.append(
            {
                "id": f"{base_id}_baseline",
                "paper": "paper2",
                "type": "inline",
                "backend": "baseline",
                "workload": "none",
                "sim_nodes": nodes,
                "grid_size": grid,
                "parent_id": pid,
                "total_steps": target_steps,
            }
        )
        EXPERIMENTS.append(
            {
                "id": f"{base_id}_adios_data",
                "paper": "paper2",
                "type": "inline",
                "backend": "adios",
                "workload": "data_save",
                "sim_nodes": nodes,
                "grid_size": grid,
                "parent_id": pid,
                "total_steps": target_steps,
            }
        )

        for backend in ["ascent", "catalyst"]:
            for wl_suffix, wl_type in WORKLOAD_MAPPING:
                EXPERIMENTS.append(
                    {
                        "id": f"{base_id}_{backend}_{wl_suffix}",
                        "paper": "paper2",
                        "type": "inline",
                        "backend": backend,
                        "workload": wl_type,
                        "sim_nodes": nodes,
                        "grid_size": grid,
                        "parent_id": pid,
                        "total_steps": target_steps,
                    }
                )

    # 2. Weak Scaling Inline
    for nodes, grid in WEAK_SCALING_CONFIGS:
        pid, p_init_steps = ensure_init(grid)
        target_steps = p_init_steps + GLOBAL_SETTINGS["run_steps"]
        base_id = f"paper2_weak_N{nodes:04d}"

        EXPERIMENTS.append(
            {
                "id": f"{base_id}_baseline",
                "paper": "paper2",
                "type": "inline",
                "backend": "baseline",
                "workload": "none",
                "sim_nodes": nodes,
                "grid_size": grid,
                "parent_id": pid,
                "total_steps": target_steps,
            }
        )
        EXPERIMENTS.append(
            {
                "id": f"{base_id}_adios_data",
                "paper": "paper2",
                "type": "inline",
                "backend": "adios",
                "workload": "data_save",
                "sim_nodes": nodes,
                "grid_size": grid,
                "parent_id": pid,
                "total_steps": target_steps,
            }
        )

        for backend in ["ascent", "catalyst"]:
            for wl_suffix, wl_type in WORKLOAD_MAPPING:
                EXPERIMENTS.append(
                    {
                        "id": f"{base_id}_{backend}_{wl_suffix}",
                        "paper": "paper2",
                        "type": "inline",
                        "backend": backend,
                        "workload": wl_type,
                        "sim_nodes": nodes,
                        "grid_size": grid,
                        "parent_id": pid,
                        "total_steps": target_steps,
                    }
                )

    # 3. Standard Transit Runs (Small, Compressed, Hero)
    for name, nodes, grid, stage_nodes in TRANSIT_CONFIGS:
        pid, p_init_steps = ensure_init(grid)
        target_steps = p_init_steps + GLOBAL_SETTINGS["run_steps"]
        base_id = f"paper2_transit_{name}_N{nodes:04d}"

        # ADIOS Data Save
        EXPERIMENTS.append(
            {
                "id": f"{base_id}_adios_data",
                "paper": "paper2",
                "type": "intransit",
                "backend": "adios",
                "workload": "data_save",
                "sim_nodes": nodes,
                "stage_nodes": stage_nodes,
                "grid_size": grid,
                "stage_pipeline": "adios_data",
                "parent_id": pid,
                "total_steps": target_steps,
            }
        )

        for backend in ["ascent", "catalyst"]:
            for wl_suffix, wl_type in WORKLOAD_MAPPING:
                EXPERIMENTS.append(
                    {
                        "id": f"{base_id}_{backend}_{wl_suffix}",
                        "paper": "paper2",
                        "type": "intransit",
                        "backend": "adios",
                        "workload": wl_type,
                        "sim_nodes": nodes,
                        "stage_nodes": stage_nodes,
                        "grid_size": grid,
                        "stage_pipeline": f"{backend}_{wl_suffix}",
                        "parent_id": pid,
                        "total_steps": target_steps,
                    }
                )

    # 4. Hero Scale Transit Sweep
    for name, nodes, grid, stage_nodes in TRANSIT_SWEEP_CONFIGS:
        pid, p_init_steps = ensure_init(grid)
        target_steps = p_init_steps + GLOBAL_SETTINGS["run_steps"]
        base_id = f"paper2_transit_{name}_N{nodes:04d}_S{stage_nodes:03d}"

        # ADIOS Data Save Transit
        EXPERIMENTS.append(
            {
                "id": f"{base_id}_adios_data",
                "paper": "paper2",
                "type": "intransit",
                "backend": "adios",
                "workload": "data_save",
                "sim_nodes": nodes,
                "stage_nodes": stage_nodes,
                "grid_size": grid,
                "stage_pipeline": "adios_data",
                "parent_id": pid,
                "total_steps": target_steps,
            }
        )

        for backend in ["ascent", "catalyst"]:
            for wl_suffix, wl_type in WORKLOAD_MAPPING:
                EXPERIMENTS.append(
                    {
                        "id": f"{base_id}_{backend}_{wl_suffix}",
                        "paper": "paper2",
                        "type": "intransit",
                        "backend": "adios",
                        "workload": wl_type,
                        "sim_nodes": nodes,
                        "stage_nodes": stage_nodes,
                        "grid_size": grid,
                        "stage_pipeline": f"{backend}_{wl_suffix}",
                        "parent_id": pid,
                        "total_steps": target_steps,
                    }
                )

    # 5. #72 step 1: transport matrix (Catalyst and Ascent slices).
    for name, nodes, grid, stage_nodes in XPORT_CONFIGS:
        pid, p_init_steps = ensure_init(grid)
        for transport in XPORT_TRANSPORTS:
            for launch in XPORT_LAUNCHES:
                for backend in ["ascent", "catalyst"]:
                    EXPERIMENTS.append(
                        {
                            "id": f"xport_transit_{transport.lower()}_{launch}_{name}_N{nodes:04d}_S{stage_nodes:03d}_{backend}_render",
                            "paper": "xport",
                            "type": "intransit",
                            "backend": "adios",
                            "workload": "rendering",
                            "sim_nodes": nodes,
                            "stage_nodes": stage_nodes,
                            "grid_size": grid,
                            "stage_pipeline": f"{backend}_render",
                            "parent_id": pid,
                            "total_steps": p_init_steps + XPORT_RUN_STEPS,
                            "transport": transport,
                            "launch": launch,
                            "time_limit": XPORT_TIME_LIMIT,
                        }
                    )

    # 6. #72 step 2: RDMA scaling at 4096^3 (Ascent and Catalyst slices).
    pid, p_init_steps = ensure_init(SCALE_GRID)
    for nodes, stage_nodes in SCALE_CONFIGS:
        for launch in SCALE_LAUNCHES:
            for backend in ["ascent", "catalyst"]:
                EXPERIMENTS.append(
                    {
                        "id": f"scale_transit_rdma_{launch}_N{nodes:04d}_S{stage_nodes:03d}_{backend}_render",
                        "paper": "scale",
                        "type": "intransit",
                        "backend": "adios",
                        "workload": "rendering",
                        "sim_nodes": nodes,
                        "stage_nodes": stage_nodes,
                        "grid_size": SCALE_GRID,
                        "stage_pipeline": f"{backend}_render",
                        "parent_id": pid,
                        "total_steps": p_init_steps + SCALE_RUN_STEPS,
                        "transport": "RDMA",
                        "launch": launch,
                        "time_limit": SCALE_TIME_LIMIT,
                    }
                )

    pid, p_init_steps = ensure_init(ADIOS_SWEEP_GRID)
    for nodes, stage_nodes, queue_limit in ADIOS_SWEEP_CONFIGS:
        EXPERIMENTS.append(
            {
                # "scale" first and a "transit" component, which orchestrate.py
                # reads as the paper and the in transit type.
                "id": f"scale_transit_adios_sweep_N{nodes:04d}_S{stage_nodes:03d}_q{queue_limit}_readonly",
                "paper": "scale",
                "type": "intransit",
                "backend": "adios",
                "workload": "transport",
                "sim_nodes": nodes,
                "stage_nodes": stage_nodes,
                "grid_size": ADIOS_SWEEP_GRID,
                "stage_pipeline": "readonly_transport",
                "parent_id": pid,
                "total_steps": p_init_steps + ADIOS_SWEEP_RUN_STEPS,
                "transport": "RDMA",
                "launch": "mpmd",
                "queue_limit": queue_limit,
                "time_limit": ADIOS_SWEEP_TIME_LIMIT,
            }
        )

    # 7. Reader cost study: every pipeline, RDMA, MPMD.
    for name, nodes, grid, stage_nodes in PIPE_CONFIGS:
        pid, p_init_steps = ensure_init(grid)
        for backend in ["ascent", "catalyst"]:
            for wl_suffix, wl_type in WORKLOAD_MAPPING:
                if wl_type == "data_save":
                    continue
                # 4.4 GB per field per reader: the isosurface runs out of
                # memory there, before and after the reader fixes
                # (sites/shaheen/README.md, "In transit reader costs").
                if name == "s256" and wl_type == "isosurface":
                    continue
                EXPERIMENTS.append(
                    {
                        "id": f"pipe_transit_rdma_mpmd_{name}_N{nodes:04d}_S{stage_nodes:03d}_{backend}_{wl_suffix}",
                        "paper": "pipe",
                        "type": "intransit",
                        "backend": "adios",
                        "workload": wl_type,
                        "sim_nodes": nodes,
                        "stage_nodes": stage_nodes,
                        "grid_size": grid,
                        "stage_pipeline": f"{backend}_{wl_suffix}",
                        "parent_id": pid,
                        "total_steps": p_init_steps + PIPE_RUN_STEPS,
                        "transport": "RDMA",
                        "launch": "mpmd",
                        "time_limit": PIPE_TIME_LIMIT,
                    }
                )

    EXPERIMENTS = set_outputs(EXPERIMENTS, args)

    # Repeats (REPEATS): every measured run except Paper 1's becomes
    # <id>_r01 ... <id>_rNN, each its own results directory and job; the
    # initialisations stay single (the repeats share their checkpoint).
    repeats = args.repeats
    # --counters (#254) adds one more repeat, r<repeats+1>, carrying perf
    # stat and DXT; the timed repeats r01..r<repeats> stay as they are.
    counters = args.counters
    if repeats > 1 or getattr(args, "repeats_always_suffix", False) or counters:
        expanded = []
        for exp in EXPERIMENTS:
            if exp["workload"] == "initialization" or exp.get("paper") == "paper1":
                expanded.append(exp)
                continue
            for k in range(1, repeats + 1 + (1 if counters else 0)):
                rep_exp = dict(exp)
                rep_exp["id"] = f"{exp['id']}_r{k:02d}"
                rep_exp["repeat_of"] = exp["id"]
                rep_exp["repeat"] = k
                rep_exp["repeats"] = repeats
                if k > repeats:
                    rep_exp["counters"] = True
                expanded.append(rep_exp)
        EXPERIMENTS = expanded

    # --only-runs (29 Nov 2026): the sweep moved to a patched ParaView with
    # most runs finished on the stock one. Those runs' settings must keep
    # naming the build they ran with, so the settings check below refuses a
    # full generation; generating only the runs to be redone (whose old
    # results the caller has moved aside) leaves every other run's files as
    # they are. An unknown ID stops the generation, before anything is
    # written or removed: a typo would otherwise silently generate nothing
    # for that run. IDs are checked against every run, so one the quota
    # refuses below is refused, not reported as unknown (CodeRabbit on #209).
    wanted = None
    if getattr(args, "only_runs", None):
        try:
            with open(args.only_runs) as f:
                wanted = {
                    ln.strip() for ln in f if ln.strip() and not ln.startswith("#")
                }
        except OSError as err:
            raise SystemExit(f"--only-runs: cannot read {args.only_runs}: {err}")
        unknown = sorted(wanted - {exp["id"] for exp in EXPERIMENTS})
        if unknown:
            raise SystemExit(
                f"--only-runs: not runs of this generator: {', '.join(unknown)}"
            )
    if not getattr(args, "sizes_only", False):
        for stale in stale_kombyne:
            if os.path.exists(stale):
                os.remove(stale)
                print(f"Paper 1: removed {stale} from an earlier generation")

    # Disk sizing (#198), before any file is written: every run's need, so
    # run_sizes.tsv lists every run (a feeder reads it), against the quota
    # less the checkpoints held. Runs this generation does not write are
    # sized from their recorded settings (size_runs). Without
    # --quota-tib/--quota-files a run that cannot fit is only reported; with
    # either it is left out, and a script left by an earlier generation is
    # removed, since orchestrate.py submits every *.sbat here.
    sizes_only = getattr(args, "sizes_only", False)
    written = set() if sizes_only else wanted
    sizes = size_runs(EXPERIMENTS, args, written)
    refuse = (
        getattr(args, "quota_tib", None) is not None
        or getattr(args, "quota_files", None) is not None
    )
    report_unfit(EXPERIMENTS, sizes, refuse)
    all_experiments = list(EXPERIMENTS)
    sizes_path = os.path.join(args.output_dir, "run_sizes.tsv")
    if sizes_only:
        # A sweep already generated (and running) gets its manifest without
        # any of its scripts or settings being rewritten.
        write_run_sizes(sizes_path, all_experiments, sizes)
        print(
            f"Wrote the disk need of {len(all_experiments)} runs to {sizes_path}; nothing else written"
        )
        return
    if wanted is not None:
        EXPERIMENTS = [exp for exp in EXPERIMENTS if exp["id"] in wanted]
    if refuse:
        remove_unfit_scripts(all_experiments, sizes, wanted, args)
        EXPERIMENTS = [e for e in EXPERIMENTS if sizes[e["id"]]["fits"]]

    # Preflight, before any file is written: a run whose existing settings
    # differ (check_settings_unchanged) stops the whole generation, so
    # nothing beside that run's results (adios2.xml included) is rewritten.
    for exp in EXPERIMENTS:
        if exp["workload"] != "initialization":
            check_settings_unchanged(f"{args.results_dir}/{exp['id']}", exp)
            check_repeats_launched_alike(args.results_dir, exp)

    # The install the storage probe times (job_storage_probe.py): ParaView's,
    # <install>/lib/catalyst -> <install>, the tree every Catalyst run loads.
    software_root = os.path.dirname(os.path.dirname(CATALYST_LIB_PATH.rstrip("/")))
    for exp in EXPERIMENTS:
        sim_ranks = exp["sim_nodes"] * SYSTEM_CONFIG["mpi_per_node"]
        total_stage_ranks = (
            exp.get("stage_nodes", 0) * 8
        )  # HARDCODED MPMD 8 ranks for staging nodes

        run_output_dir = f"{args.results_dir}/{exp['id']}"
        # Never rewrite a finished initialisation: its settings and adios2.xml
        # belong to the checkpoint they made, and its sbatch would overwrite it.
        if exp["workload"] == "initialization" and os.path.exists(
            f"{run_output_dir}/data/checkpoint.bp"
        ):
            print(f"Keeping {exp['id']}: it already holds a checkpoint")
            continue
        os.makedirs(run_output_dir, exist_ok=True)
        copied_files = copy_pipeline_files(exp, run_output_dir, args.repo_path)
        generate_settings_json(
            exp, run_output_dir, copied_files, args, sizes[exp["id"]]
        )
        total_nodes = exp["sim_nodes"] + exp.get("stage_nodes", 0)
        combined_total_ranks = sim_ranks + total_stage_ranks

        # No job-wide --cpus-per-task or --hint=nomultithread (Paper 1 aside): each
        # srun sets its own. With them (inline jobs until 29 Nov 2026) Slurm
        # allocates one hardware thread per core (192 CPUs per node, not 384),
        # and the simulation's identical srun line then binds each rank to 3
        # whole cores instead of 3 hardware threads; at 1024 nodes that layout
        # spent a third of each step in the kernel and ran the simulation step
        # in 0.088 s against 0.032 s (A/B, both arms at once, sites/shaheen/
        # README.md "Inline and in transit simulation layout"). The in transit
        # jobs never had them, so inline and in transit now run the same layout.
        # Paper 1 jobs keep the header they ran with (#71).
        paper1 = exp.get("paper") == "paper1"
        cpus_line = (
            f"#SBATCH --cpus-per-task={SYSTEM_CONFIG['omp_threads']}"
            if paper1 and exp["type"] == "inline"
            else ""
        )

        if exp["type"] != "intransit":
            cmd_template = CMD_INLINE
        else:
            cmd_template = (
                CMD_INTRANSIT_STEPS if exp.get("launch") == "steps" else CMD_INTRANSIT
            )
        # A staged run names each program's nodes (STAGE_NODELISTS).
        staged = catalyst_stage(exp)["enabled"]
        command = cmd_template.format(
            sim_nodes=exp["sim_nodes"],
            sim_nodelist=" --nodelist=$SIM_NODELIST" if staged else "",
            stage_nodelist=" --nodelist=$STAGE_NODELIST" if staged else "",
            sim_ranks=sim_ranks,
            stage_nodes=exp.get("stage_nodes", 0),
            stage_ranks=total_stage_ranks,
            mpi_per_node=SYSTEM_CONFIG["mpi_per_node"],
            omp_threads=SYSTEM_CONFIG["omp_threads"],
            # The simulation is one thread per rank, and OMP_PROC_BIND pins
            # that thread to the first CPU of its mask, so the mask decides
            # which core each rank runs on. With 3 CPUs (until 30 Nov 2026)
            # each socket's 32 ranks occupied 32 cores within a span of the
            # first 48 of its 96, both modes, and the memory-bound stencil
            # took 98 ms against 78 ms with the same 32 cores spread over all
            # 96 (6 CPUs, 256 nodes; sites/shaheen/README.md,
            # "Simulation rank placement"). Paper 1 keeps 3.
            sim_cpus=SYSTEM_CONFIG["omp_threads"]
            if paper1
            else SYSTEM_CONFIG["sim_cpus_per_task"],
            total_ranks=combined_total_ranks
            if exp["type"] == "intransit"
            else sim_ranks,
            grid_size=exp["grid_size"],
            logging_level=GLOBAL_SETTINGS["logging_level"],
            reader_env=reader_env(exp),
            # --reader-smt: both hardware threads of the reader's 24 cores.
            reader_cpus="--cpus-per-task=48 --threads-per-core=2"
            if reader_smt(exp)
            else "--cpus-per-task=24",
            reader_hint="" if reader_smt(exp) else "--hint=nomultithread",
        )

        if staged and exp["type"] == "inline":
            command = command.replace(
                "    $EXE_SIM \\\n", f"    env {stage_env()} \\\n    $EXE_SIM \\\n"
            )
        if exp.get("counters"):
            # perf stat around each rank of both programs (perf_rank_wrap.sh).
            command = wrap_programs(command, "$GS_SCRIPTS/perf_rank_wrap.sh")
        if fixed_addresses(exp):
            # Outermost: the personality is inherited by what it starts.
            command = wrap_programs(command, FIXED_ADDRESSES_LAUNCH)
        # Idle baseline length (#254): 30 s up to IDLE_SHORT_ABOVE_NODES nodes,
        # 10 s above, unless --idle-baseline-s says otherwise. On 8 Dec 2026
        # (12 nodes, two runs) the first 10 s gave 0.989x and 1.005x the 30 s
        # mean node power; at 4096 nodes 30 s is 34 node-hours a job, 10 s 11.
        idle_s = (
            args.idle_baseline_s
            if args.idle_baseline_s is not None
            else (30 if total_nodes <= IDLE_SHORT_ABOVE_NODES else 10)
        )
        stage_setup, stage_cleanup = stage_scripts(exp, args.results_dir)
        time_limit = exp.get("time_limit", SYSTEM_CONFIG["time_limit"])
        large = total_nodes > WORKQ_MAX_NODES
        if large and _minutes(time_limit) < _minutes(LARGE_RUN_MIN_TIME):
            time_limit = LARGE_RUN_MIN_TIME
        script_content = SBATCH_TEMPLATE.format(
            id=exp["id"],
            account=args.account,
            partition=SYSTEM_CONFIG["partition"],
            qos_line=f"#SBATCH --qos={LARGE_RUN_QOS}" if large else "",
            # Never job-wide but in Paper 1 (see cpus_line above): it changes
            # the simulation's binding, and would refuse the SMT reader's
            # second hardware threads.
            hint_line="#SBATCH --hint=nomultithread" if paper1 else "",
            total_nodes=total_nodes,
            total_ranks=combined_total_ranks
            if exp["type"] == "intransit"
            else sim_ranks,
            cpus_per_task_line=cpus_line,
            network_line="#SBATCH --network=job_vni"
            if exp.get("launch") == "steps"
            else "",
            mpi_per_node=SYSTEM_CONFIG["mpi_per_node"],
            omp_threads=SYSTEM_CONFIG["omp_threads"],
            time_limit=time_limit,
            output_dir=run_output_dir,
            results_dir=args.results_dir,
            perf_env=args.perf_env,
            repo_path=args.repo_path,
            bin_path=args.bin_path,
            command=command,
            stage_setup=stage_setup,
            stage_cleanup=stage_cleanup,
            telemetry_start=TELEMETRY_START.format(
                repo_path=args.repo_path,
                id=exp["id"],
                results_dir=args.results_dir,
                software_root=software_root,
                # Inline scripts set EXE_STAGE too; only a transit run loads it.
                stage_exe='--exe stage="$EXE_STAGE" '
                if exp["type"] == "intransit"
                else "",
                manifest_extra=(
                    ""
                    if args.no_darshan
                    else f"--preload {args.darshan_prefix}/lib/libdarshan.so "
                )
                + ("--extra counters=on " if exp.get("counters") else "")
                + ("--extra fixed_addresses=on " if fixed_addresses(exp) else ""),
                idle_baseline=SAMPLER_READY
                + (IDLE_BASELINE.format(seconds=idle_s) if idle_s > 0 else ""),
                darshan_start=(
                    ""
                    if args.no_darshan
                    else DARSHAN_START.format(darshan_prefix=args.darshan_prefix)
                )
                + (COUNTERS_START if exp.get("counters") else ""),
            )
            if args.telemetry
            else "",
            # The counter files are collected after Darshan's preload is gone.
            telemetry_stop=TELEMETRY_STOP.format(
                repo_path=args.repo_path, software_root=software_root
            )
            + (COUNTERS_STOP if exp.get("counters") else "")
            if args.telemetry
            else "",
            expect_compiler=EXPECTED_COMPILER,
            catalyst_lib_path=CATALYST_LIB_PATH,
            paraview_lib_path=os.path.dirname(CATALYST_LIB_PATH.rstrip("/")),
            gallium_driver="softpipe" if exp.get("paper") == "paper1" else "llvmpipe",
            mesa_cache_line="" if exp.get("paper") == "paper1" else MESA_CACHE_LINE,
            inline_viz_env=inline_viz_env(exp, args.telemetry),
            ascent_image_times=ASCENT_IMAGE_TIMES if ascent_renders(exp) else "",
        )

        reduce_content = REDUCE_TEMPLATE.format(
            id=exp["id"],
            account=args.account,
            partition=SYSTEM_CONFIG["partition"],
            output_dir=run_output_dir,
            results_dir=args.results_dir,
            perf_env=args.perf_env,
            repo_path=args.repo_path,
            data_cleanup=DATA_CLEANUP.format(results_dir=args.results_dir, id=exp["id"])
            if drops_data_output(exp)
            else "",
            telemetry_reduce=TELEMETRY_REDUCE.format(
                repo_path=args.repo_path,
                results_dir=args.results_dir,
                id=exp["id"],
                darshan_prefix=args.darshan_prefix,
                sim_ranks=sim_ranks,
                # a --counters run is summarized even with no counters
                # directory: every rank is then missing
                counters_run=1 if exp.get("counters") else 0,
                # ranks each program must report (summarize_counters.py)
                counters_expect=f"--expect gray-scott={sim_ranks}"
                + (
                    f" --expect analysis-reader={total_stage_ranks}"
                    if exp["type"] == "intransit"
                    else ""
                ),
            )
            if args.telemetry
            else "",
        )
        with open(f"{run_output_dir}/reduce.sbat", "w") as f:
            f.write(reduce_content)
        with open(f"{args.output_dir}/{exp['id']}.sbat", "w") as f:
            f.write(script_content)

    # Every run's need, refused runs included (fits "no"), for the feeder.
    write_run_sizes(sizes_path, all_experiments, sizes)
    print(
        f"Generated {len(EXPERIMENTS)} scripts in {args.output_dir}; disk need per run in {sizes_path}"
    )


def build_parser():
    """The command line. sites/kw61316/run_generator_locally.py takes its
    options from here too, at their defaults. It does not run the block below,
    so a value computed there, as with_kombyne is, must be set there as well."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-path", required=True)
    parser.add_argument(
        "--bin-path",
        required=True,
        help="directory with gray-scott and analysis-reader, built against the "
        "same ParaView as CATALYST_LIB_PATH (config.bash)",
    )
    parser.add_argument("--results-dir", required=True)
    parser.add_argument("--output-dir", default="generated_scripts")
    parser.add_argument("--account", default=SYSTEM_CONFIG["account"])
    parser.add_argument(
        "--volume-samples-per-cell",
        type=float,
        default=VOLUME_SAMPLES_PER_CELL,
        help="Ascent volume samples per cell along the ray (9 avoids rank-dependent banding; fewer is cheaper)",
    )
    parser.add_argument(
        "--telemetry",
        action="store_true",
        help="Sample per-node power, CPU, memory and NIC counters at 1 Hz, record "
        "Slurm step accounting with energy and an environment snapshot "
        "(sites/shaheen/README.md, Telemetry)",
    )
    parser.add_argument(
        "--counters",
        action="store_true",
        help="With --telemetry: add one more repeat per run with perf stat per rank "
        "and Darshan DXT (#254). Off by default; never on the timed repeats",
    )
    parser.add_argument(
        "--idle-baseline-s",
        type=int,
        default=None,
        help="With --telemetry: seconds of the sampler alone on the nodes before "
        "the run, for idle vs run power (#254); 0 leaves it out. Default: 30 up "
        "to 64 nodes, 10 above",
    )
    parser.add_argument(
        "--no-darshan",
        action="store_true",
        help="With --telemetry, leave out Darshan (I/O characterization)",
    )
    parser.add_argument(
        "--darshan-prefix",
        default=DARSHAN_PREFIX,
        help="Darshan install with lib/libdarshan.so and bin/darshan-parser",
    )
    parser.add_argument(
        "--reader-decomposition",
        choices=("slab", "brick"),
        default=READ_DECOMPOSITION,
        help="How the in transit reader splits the domain: brick (aligned with writer blocks; the default) or "
        "slab (slowest axis, the layout of runs before 16 Nov 2026). Paper 1 jobs always use slab, as run",
    )
    parser.add_argument(
        "--adios-endstep-barrier",
        action="store_true",
        help="Diagnostic: MPI_Barrier before each SST EndStep, timed as endstep_barrier (ADIOS2 #5272)",
    )
    parser.add_argument(
        "--adios-queue-full-policy",
        choices=("Block", "Discard"),
        default=QUEUE_FULL_POLICY,
        help="SST QueueFullPolicy for the simulation's output (Discard: the writer never waits for readers)",
    )
    parser.add_argument(
        "--reader-shared-planes",
        choices=("exchange", "read"),
        default=READER_SHARED_PLANES,
        help="How each reader gets the plane it shares with the next: exchange (from the neighbouring reader "
        "over MPI) or read (from the writers, the old way)",
    )
    parser.add_argument(
        "--ascent-timings",
        action="store_true",
        help="Turn on Ascent's per-filter timings (ascent_options.yaml `timings`)",
    )
    parser.add_argument(
        "--ascent-tiled-rendering",
        action="store_true",
        help="Keep Ascent 0.9.6's default tiled rendering in Paper 2 renders "
        "(off by default; for A/B runs)",
    )
    # Python 3.6 on the login nodes has no BooleanOptionalAction.
    parser.add_argument(
        "--reader-smt",
        dest="reader_smt",
        action="store_true",
        help="Run the in transit reader with 48 threads on both hardware threads of its 24 cores (the default)",
    )
    parser.add_argument(
        "--no-reader-smt",
        dest="reader_smt",
        action="store_false",
        help="Run the in transit reader with 24 threads, one per core",
    )
    parser.set_defaults(reader_smt=READER_SMT)
    parser.add_argument(
        "--catalyst-stage",
        choices=("off", "tar", "sbcast", "auto"),
        default=CATALYST_STAGE,
        help="Copy ParaView's lib/ to node-local /tmp on the in transit Catalyst reader nodes (inline runs: "
        "--catalyst-stage-inline) and load it from there: tar (each node reads the tarball from Lustre), sbcast (Slurm fans it out), auto "
        f"(sbcast from {CATALYST_STAGE_SBCAST_MIN_NODES} nodes to copy to). Needs a reader built with "
        "GS_READER_RUNPATH=ON and the tarball from build-catalyst-stage.sh (default off)",
    )
    parser.add_argument(
        "--catalyst-stage-inline",
        action="store_true",
        default=CATALYST_STAGE_INLINE,
        help="With --catalyst-stage, stage the inline Catalyst runs too, on all their nodes. Needs "
        "gray-scott built with GS_SIM_RUNPATH=ON (default off)",
    )
    parser.add_argument(
        "--fixed-addresses",
        action="store_true",
        default=FIXED_ADDRESSES,
        help="Start both programs without address space randomization (setarch -R), so all ranks get "
        "nearly the same stack address and one unlucky rank no longer holds up a run; do not mix with runs made without it (default off)",
    )
    parser.add_argument(
        "--transit-data-overwrite",
        action="store_true",
        default=TRANSIT_DATA_OVERWRITE,
        help="In transit Catalyst and Ascent data runs: the reader overwrites its last output instead of "
        "writing one per step (overwrite_last_step in settings-stage.json). ADIOS2 data runs and the "
        "simulation are unchanged (default off)",
    )
    parser.add_argument(
        "--outputs",
        type=int,
        help="Outputs of every Paper 2 run that writes no full data, and with them its steps, "
        f"{GLOBAL_SETTINGS['plotgap']} per output (default: {GLOBAL_SETTINGS['run_steps']} steps, 3 outputs). "
        "A baseline gets the same steps",
    )
    parser.add_argument(
        "--data-outputs",
        type=int,
        help="As --outputs, for the Paper 2 runs that write full data: each output stays on disk "
        "until the run is reduced (default: 3 outputs)",
    )
    parser.add_argument(
        "--transit-gaps",
        type=int,
        nargs="+",
        metavar="STEPS",
        help="Also generate the in transit rendering runs with this many steps between outputs, "
        "as paper2_transit_<name>_g<STEPS>_N..., with as many outputs as the usual ones",
    )
    parser.add_argument(
        "--repeats",
        type=int,
        default=REPEATS,
        help=f"Generate every measured run (not Paper 1 or the initialisations) this many times, as <id>_r01 ... (default {REPEATS})",
    )
    parser.add_argument(
        "--repeats-always-suffix",
        action="store_true",
        help="Give measured runs the _r01 suffix even with --repeats 1, so a later generation with more repeats extends the same IDs",
    )
    parser.add_argument(
        "--kombyne",
        choices=("auto", "on", "off"),
        default="auto",
        help="Paper 1's two Kombyne inline jobs: auto (the default) generates them when the "
        "gray-scott in --bin-path lists kombynelite among its recorded backends, on requires "
        "that and stops otherwise, off never generates them. The prebuilt Kombyne-lite "
        "does not link with Cray MPICH, so the Shaheen builds so far have no Kombyne",
    )
    parser.add_argument(
        "--with-kombyne",
        dest="kombyne",
        action="store_const",
        const="on",
        help="Same as --kombyne on",
    )
    parser.add_argument(
        "--only-runs",
        help="File with one run ID per line (as in the job script names): generate, and check the "
        "recorded settings of, only these runs. For rerunning some runs on a new build in the same "
        "--results-dir after their old results are set aside; every other run's files stay untouched",
    )
    parser.add_argument(
        "--quota-tib",
        type=float,
        default=None,
        help="Leave out every run whose disk need (run_sizes.tsv) exceeds this quota in TiB less the "
        f"checkpoints the runs restart from. Without it or --quota-files, such runs are generated with a "
        f"warning against {SCRATCH_QUOTA_TIB} TiB and {SCRATCH_QUOTA_FILES} files",
    )
    parser.add_argument(
        "--quota-files",
        type=int,
        default=None,
        help="As --quota-tib, for the file (inode) quota; either option turns refusal on, and the other "
        "then keeps its default",
    )
    parser.add_argument(
        "--sizes-only",
        action="store_true",
        help="Write only <output-dir>/run_sizes.tsv (every run's disk need), no scripts, settings or "
        "run directories: for a sweep that is already generated, with the flags it was generated with",
    )
    parser.add_argument(
        "--perf-env",
        default=f"/scratch/{os.environ.get('USER', 'user')}/perf_env",
        help="Python venv with pandas, activated after each run to reduce its timings",
    )
    parser.add_argument(
        "--allow-mixed-builds",
        action="store_true",
        help="generate even if the --bin-path programs mix OpenMP runtimes, MPI "
        "libraries or compilers (every job still warns); for a deliberate A/B only",
    )
    return parser


if __name__ == "__main__":
    parser = build_parser()
    args = parser.parse_args()
    # The jobs cd into their run directory before using these paths, so a
    # relative --results-dir would resolve from there, not from here.
    args.results_dir = os.path.abspath(args.results_dir)
    # Every path below is written into shell scripts (the job, reduce.sbat)
    # and expanded there, much of it unquoted. Rather than quote each use,
    # accept only paths that need no quoting: letters, digits and . _ - + /
    # (no spaces, $, quotes or other shell characters).
    for name in (
        "repo_path",
        "bin_path",
        "results_dir",
        "output_dir",
        "perf_env",
        "darshan_prefix",
    ):
        value = getattr(args, name)
        if not re.fullmatch(r"[A-Za-z0-9._+/-]+", value):
            parser.error(
                f"--{name.replace('_', '-')} {value!r}: only letters, digits and . _ - + / are allowed, "
                "because the path is written unquoted into the generated job scripts"
            )
    VOLUME_SAMPLES_PER_CELL = args.volume_samples_per_cell
    READ_DECOMPOSITION = args.reader_decomposition
    READER_SHARED_PLANES = args.reader_shared_planes
    ADIOS_ENDSTEP_BARRIER = args.adios_endstep_barrier
    QUEUE_FULL_POLICY = args.adios_queue_full_policy
    ASCENT_TIMINGS = args.ascent_timings
    ASCENT_TILED_RENDERING = args.ascent_tiled_rendering
    READER_SMT = args.reader_smt
    CATALYST_STAGE = args.catalyst_stage
    TRANSIT_DATA_OVERWRITE = args.transit_data_overwrite
    CATALYST_STAGE_INLINE = args.catalyst_stage_inline
    FIXED_ADDRESSES = args.fixed_addresses
    if CATALYST_STAGE_INLINE and CATALYST_STAGE == "off":
        parser.error(
            "--catalyst-stage-inline needs --catalyst-stage tar, sbcast or auto"
        )
    STAGED_BIN_PATH = args.bin_path
    check_bin_path_builds(args.bin_path, args.allow_mixed_builds)
    for option in ("outputs", "data_outputs"):
        if getattr(args, option) is not None and getattr(args, option) < 1:
            parser.error(f"--{option.replace('_', '-')} must be at least 1")
    for gap in args.transit_gaps or []:
        # The checkpoints are at multiples of 1000: the first output must be
        # at the restart step, as in the usual runs.
        if gap < 1 or 1000 % gap or gap == GLOBAL_SETTINGS["plotgap"]:
            parser.error(
                f"--transit-gaps {gap}: must divide 1000 and differ from the usual "
                f"{GLOBAL_SETTINGS['plotgap']}"
            )
    if len(set(args.transit_gaps or [])) != len(args.transit_gaps or []):
        parser.error("--transit-gaps: a gap is given twice")
    if args.repeats < 1 or args.repeats > 99:
        parser.error("--repeats must be between 1 and 99")
    if args.idle_baseline_s is not None and args.idle_baseline_s < 0:
        parser.error("--idle-baseline-s must be 0 or more")
    if args.counters and not args.telemetry:
        parser.error("--counters needs --telemetry (its files go under the telemetry)")
    if args.quota_tib is not None and args.quota_tib <= 0:
        parser.error("--quota-tib must be positive")
    if args.quota_files is not None and args.quota_files <= 0:
        parser.error("--quota-files must be positive")
    # The binary records its enabled backends as "pvti,catalyst,...,kombynelite"
    # (CMakeLists.txt, gs_build_info); a binary built before that has no list
    # and counts as having no Kombyne. One that cannot be read stops the run.
    args.with_kombyne = False
    if args.kombyne != "off":
        gs_exe = os.path.join(args.bin_path, "gray-scott")
        try:
            with open(gs_exe, "rb") as f, mmap.mmap(
                f.fileno(), 0, access=mmap.ACCESS_READ
            ) as m:
                args.with_kombyne = (
                    re.search(rb"pvti(,[a-z0-9]+)*,kombynelite(?![a-z0-9_])", m)
                    is not None
                )
            found = "lists kombynelite" if args.with_kombyne else "has no Kombyne"
        except (OSError, ValueError) as e:
            # Unknown is not "no Kombyne": stop rather than drop (and delete)
            # the Kombyne scripts on a failed reading.
            parser.error(
                f"--kombyne {args.kombyne}: cannot read {gs_exe} ({e}) to see whether it "
                "has Kombyne; fix --bin-path or pass --kombyne off"
            )
        if args.kombyne == "on" and not args.with_kombyne:
            parser.error(
                f"--kombyne on: {gs_exe} {found}; it must list kombynelite among its enabled "
                "backends (built with ENABLE_KOMBYNELITE=ON, recent enough to record them)"
            )
        print(f"Kombyne ({args.kombyne}): {gs_exe} {found}")
    else:
        print("Kombyne (off): not checked")
    generate_scripts(args)
