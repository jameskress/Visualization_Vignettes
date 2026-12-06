# Where to Visualize at KAUST

<!-- The KSL user docs (docs.hpc.kaust.edu.sa) include this file from master
at every build. Use no in-page (#...) or relative links here: write
full GitHub URLs into this repository's master branch instead.
CI checks it: Testing/ksl_docs_check.py. -->

Where to run ParaView or VisIt depends mostly on how big your data is and
whether you already know what you want to see. Start at the first row that
fits.

| Your situation | Where | How |
| :--- | :--- | :--- |
| The data fits on your own computer | Your laptop or desktop | Install ParaView or VisIt and open the files directly. |
| The data is too big to copy, and you want to explore it | Ibex, interactively | Run the ParaView or VisIt program on your own computer, connected to an Ibex job that reads and renders the data (client-server mode). |
| The data is very large and you know what to produce | Shaheen III, in batch | Write a script once, then run it as a Slurm job with no window open. |
| You repeat the same steps on many files or timesteps | Ibex or Shaheen III, in batch | Turn the steps into a script; the vignettes in this repository are ready-made starting points. |
| You want to visualize while the simulation runs | Inside the simulation (in situ) | See the In situ section below. |

The ParaView and VisIt versions installed on each system are listed by
`module avail paraview visit`. Your local program must be the same version
as the one on the cluster for client-server mode to connect.

## Ibex, interactively

Interactive sessions run your local ParaView or VisIt against an Ibex job.
The two guides walk through installing the matching program and connecting:

* ParaView: [Part 2: Interactive ParaView](https://github.com/jameskress/Visualization_Vignettes/blob/master/ParaView_Vignettes/README.md#part-2-interactive-paraview)
* VisIt: [Client/Server Setup](https://github.com/jameskress/Visualization_Vignettes/blob/master/VisIt_Vignettes/README.md#clientserver-setup)

Ibex has separate login nodes for CPU and GPU work: submit CPU-only jobs
from `ilogin.ibex.kaust.edu.sa` and jobs that ask for a GPU from
`glogin.ibex.kaust.edu.sa`. The KSL page on
[Ibex login nodes](https://docs.hpc.kaust.edu.sa/systems/ibex/login_node.html)
has the details.

## Shaheen III, in batch

Batch jobs need no connection from your computer: you submit a script and
collect the images or movies when it finishes. Each vignette in this
repository comes with a Shaheen III and an Ibex job script to copy.

* ParaView: [KAUST Shaheen III Setup](https://github.com/jameskress/Visualization_Vignettes/blob/master/ParaView_Vignettes/README.md#kaust-shaheen-iii-setup),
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
