# Where to Visualize at KAUST

<!-- The KSL user docs (docs.hpc.kaust.edu.sa) include this file from master
at every build. Use no in-page (#...) or relative links here: write
full GitHub URLs into this repository's master branch instead.
CI checks it: Testing/ksl_docs_check.py. -->

Where to run ParaView or VisIt depends on how you want to work and on how
big your data is. If you want to visualize while the simulation runs, or to
repeat the same steps over many files, start with those rows; otherwise
choose by data size.

| Your situation | Where | How |
| :--- | :--- | :--- |
| You want to visualize while the simulation runs | Inside the simulation (in situ) | See the In situ section below. |
| You repeat the same steps on many files or timesteps | Ibex or Shaheen III, in batch | Turn the steps into a script; the ParaView and VisIt vignettes in this repository are ready-made starting points. |
| The data fits on your own computer | Your laptop or desktop | Install ParaView or VisIt and open the files directly. |
| The data is too big to copy, and you want to explore it | Ibex or Shaheen III, interactively | Run the ParaView or VisIt program on your own computer, connected to a cluster job that reads and renders the data (client-server mode). |
| You know what to produce, or the data is very large | Ibex or Shaheen III, in batch | Write a script once, then run it as a Slurm job with no window open. |

Both ways of working are available almost everywhere:

| System and nodes | Interactive (client-server) | Batch scripts |
| :--- | :--- | :--- |
| Ibex CPU nodes | ParaView and VisIt | ParaView and VisIt |
| Ibex GPU nodes | ParaView and VisIt | ParaView and VisIt |
| Shaheen III CPU nodes (`workq`, `shared`) | ParaView and VisIt | ParaView and VisIt |
| Shaheen III `ppn` (large-memory and L40 GPU nodes) | ParaView and VisIt | ParaView and VisIt |
| Shaheen III GH200 nodes | Not possible | ParaView scripts (`pvbatch`, `pvpython`) |

The ParaView and VisIt versions installed on each system are listed by
`module avail paraview visit`. Your local program must be the same version
as the one on the cluster for client-server mode to connect.

## Interactive: Ibex or Shaheen III

An interactive session runs ParaView or VisIt on your own computer, connected
to a job on Ibex or Shaheen III that reads and renders the data. The guides
walk through installing the matching program and connecting to either
system:

* ParaView: [Part 2: Interactive ParaView](https://github.com/jameskress/Visualization_Vignettes/blob/master/ParaView_Vignettes/README.md#part-2-interactive-paraview),
  with the connection settings for each Shaheen III queue and Ibex node type
* VisIt: [Client/Server Setup](https://github.com/jameskress/Visualization_Vignettes/blob/master/VisIt_Vignettes/README.md#clientserver-setup)
  for Ibex, and [Using VisIt Interactively on Shaheen III](https://github.com/jameskress/Visualization_Vignettes/blob/master/VisIt_Vignettes/README.md#using-visit-interactively-on-shaheen-iii)

Ibex has separate login nodes for CPU and GPU work: submit CPU-only jobs
from `ilogin.ibex.kaust.edu.sa` and jobs that ask for a GPU from
`glogin.ibex.kaust.edu.sa`. The KSL page on
[Ibex login nodes](https://docs.hpc.kaust.edu.sa/systems/ibex/login_node.html)
has the details.

## Batch: Ibex or Shaheen III

Batch jobs need no connection from your computer: you submit a script and
collect the images or movies when it finishes. Each ParaView and VisIt
vignette in this repository comes with a Shaheen III and an Ibex job script
to copy.

* ParaView: [KAUST Ibex Setup](https://github.com/jameskress/Visualization_Vignettes/blob/master/ParaView_Vignettes/README.md#kaust-ibex-setup),
  [KAUST Shaheen III Setup](https://github.com/jameskress/Visualization_Vignettes/blob/master/ParaView_Vignettes/README.md#kaust-shaheen-iii-setup),
  and [Part 3: HPC Resource Strategy](https://github.com/jameskress/Visualization_Vignettes/blob/master/ParaView_Vignettes/README.md#part-3-hpc-resource-strategy)
  for how many nodes and tasks to ask for
* VisIt: [KAUST HPC Systems](https://github.com/jameskress/Visualization_Vignettes/blob/master/VisIt_Vignettes/README.md#kaust-hpc-systems)

ParaView is also installed as a module on the Shaheen III GH200 nodes, for
script-based visualization (`pvbatch` or `pvpython`). Interactive
client-server sessions are not possible there.

## CPU or GPU rendering

ParaView comes in two builds on both systems, named by how they draw images:

* **Mesa** renders in software on the CPU. It handles isosurfaces, slices,
  clips and most analysis well, and runs on any node.
* **EGL** renders on a GPU without a display. It pays off for volume
  rendering and very large triangle counts, and needs a GPU node.

A plain `module load paraview` gives Mesa on Shaheen III and EGL on Ibex.
Load the other one by its full name when you need it, for example
`paraview/<version>-egl` on Shaheen III. The ParaView guide's
[Rendering Backend: Mesa vs. EGL](https://github.com/jameskress/Visualization_Vignettes/blob/master/ParaView_Vignettes/README.md#1-rendering-backend-mesa-vs-egl)
section says which to choose and how to ask for GPU nodes.

## In situ

In situ visualization processes data while the simulation runs, instead of
writing everything to disk first. KAUST has no ready-to-load in situ
modules; the
[In situ overview](https://github.com/jameskress/Visualization_Vignettes/blob/master/In_Situ_Vignettes/In_Situ_At_KAUST.md)
describes the options and the Gray-Scott example application, and the KAUST
Visualization Core Lab can help you choose one.

## Help

Contact the KAUST Visualization Core Lab (KVL) for visualization advice,
help, collaboration and consulting:

* [KVL Wiki](https://wiki.vis.kaust.edu.sa/)
* Email: help@vis.kaust.edu.sa
