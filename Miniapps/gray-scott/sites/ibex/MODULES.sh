#!/bin/bash
#
# Visualization Vignettes
#
# Author: James Kress, <james@jameskress.com>
#

module load ucx/1.13.1/gnu11.2.1
export PATH=/ibex/user/kressjm/Visualization_Vignettes/software/openmpi-4.1.4-cxx/bin:$PATH
export LD_LIBRARY_PATH=/ibex/user/kressjm/Visualization_Vignettes/software/openmpi-4.1.4-cxx/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
module load cmake/3.28.4/gnu-11.3.1
