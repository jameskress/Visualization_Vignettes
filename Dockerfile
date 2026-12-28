# =========================================================================
# Stage 1: The "Builder"
# This stage has all the tools needed to compile ParaView, ADIOS2, etc.
# =========================================================================
# Base image pinned by digest (the multi-platform index for ubuntu:22.04 as
# of 28 Dec 2026). The tag alone moves whenever Ubuntu refreshes it, which
# invalidates every cached layer: the weekly arm64 build then reused nothing
# and rebuilt ParaView for 3 h. Move the digest on purpose (this one ARG
# feeds both stages), e.g. for security updates. Until then the cached apt and
# pip layers above it stay as they are too:
#   docker buildx imagetools inspect ubuntu:22.04   (the top "Digest:" line)
ARG UBUNTU_BASE=ubuntu:22.04@sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f
FROM ${UBUNTU_BASE} AS builder

LABEL org.opencontainers.image.source=https://github.com/jameskress/Visualization_Vignettes
LABEL org.opencontainers.image.description="Scientific Visualization Examples and Best Practices"
LABEL org.opencontainers.image.licenses=BSD-3-Clause

# Set an environment variable to avoid interactive prompts during package installation
ENV DEBIAN_FRONTEND=noninteractive

# Install all build-time dependencies
# This includes compilers, CMake, Git, MPI, Python, HDF5, NetCDF, and OpenGL libraries
RUN apt-get update && apt-get install -y -qq \
    build-essential \
    cmake \
    git \
    libopenmpi-dev \
    openmpi-bin \
    python3-dev \
    python3-pip \
    libgl1-mesa-dev \
    libosmesa6-dev \
    libxt-dev \
    libnetcdf-dev \
    libhdf5-dev \
    libfmt-dev \
    ninja-build \
    wget \
    ca-certificates \
    gpg \
    curl \
    flex \
    bison \
    && rm -rf /var/lib/apt/lists/*

# --- Install/Upgrade Python build dependencies needed by the superbuild ---
# An older version of pip can cause issues with modern packages.
# We upgrade pip and its core components, and ensure flit-core is present.
RUN pip3 install --upgrade --quiet pip setuptools wheel
RUN pip3 install --quiet flit-core

# --- Upgrade CMake to a version required by ParaView Superbuild ---
# The default Ubuntu 22.04 CMake is too old. We'll use the official Kitware APT repo.
# We explicitly install both cmake and cmake-data with the same version to avoid dependency issues.
RUN wget -O - https://apt.kitware.com/keys/kitware-archive-latest.asc 2>/dev/null | gpg --dearmor - | tee /usr/share/keyrings/kitware-archive-keyring.gpg >/dev/null && \
    echo 'deb [signed-by=/usr/share/keyrings/kitware-archive-keyring.gpg] https://apt.kitware.com/ubuntu/ jammy main' | tee /etc/apt/sources.list.d/kitware.list >/dev/null && \
    apt-get update && \
    apt-get install -y cmake=3.28.1* cmake-data=3.28.1* && \
    rm -rf /var/lib/apt/lists/*

# Set the working directory for all our source code builds
WORKDIR /builds

# --- Build and Install ADIOS2 ---
# We will install it to a custom prefix to keep it organized
# Pinned to a commit. Cloning the default branch made every image build a
# different, untested ADIOS2. This is the release_213 commit the Gray-Scott
# work is tested against (the project's target stack, Nov 2026); it moves only
# for fixes that matter to us. It has no tag, so clone the branch and check
# out the hash.
ARG ADIOS2_BRANCH=release_213
ARG ADIOS2_COMMIT=8d727016477d7a1e7e238bb82e80285c13bd8a6a
RUN git clone --quiet --branch ${ADIOS2_BRANCH} https://github.com/ornladios/ADIOS2.git adios2-src && \
    git -C adios2-src checkout --quiet ${ADIOS2_COMMIT}
RUN cmake -S adios2-src -B adios2-build \
    -DCMAKE_INSTALL_PREFIX=/opt/adios2 \
    -DCMAKE_C_FLAGS="-D'sys_icache_invalidate(a,s)=__builtin___clear_cache((char*)(a),(char*)(a)+(s))'" \
    -DCMAKE_CXX_FLAGS="-D'sys_icache_invalidate(a,s)=__builtin___clear_cache((char*)(a),(char*)(a)+(s))'" \
    -DADIOS2_USE_MPI=ON \
    -DBUILD_TESTING=OFF
RUN cmake --build adios2-build -j$(nproc)
RUN cmake --install adios2-build


# --- Build and Install ParaView via Superbuild ---
# This is a major build and will take a significant amount of time.
# The superbuild handles fetching and building ParaView, Catalyst, VTK, and other dependencies.
# When changing this, also change paraview-6.2 in CMAKE_PREFIX_PATH below.
# ParaView 6.2's superbuild has no osmesa project any more (VTK loads OSMesa
# at run time), so ENABLE_osmesa below is ignored and headless rendering
# relies on libosmesa6 in the runtime stage.
ARG PARAVIEW_VERSION=v6.2.1
RUN git clone --quiet --recursive -b ${PARAVIEW_VERSION} https://gitlab.kitware.com/paraview/paraview-superbuild.git
WORKDIR /builds/paraview-superbuild/build
RUN cmake \
    -G Ninja \
    -DCMAKE_BUILD_TYPE=RelWithDebInfo \
    -DUSE_SYSTEM_mpi=ON \
    -DUSE_SYSTEM_python3=OFF \
    -DENABLE_catalyst=ON \
    -DENABLE_mpi=ON \
    -DENABLE_netcdf=ON \
    -DENABLE_hdf5=ON \
    -DENABLE_python3=ON \
    -DENABLE_openmp=ON \
    -DENABLE_osmesa=ON \
    -DUSE_SYSTEM_netcdf=ON \
    -DUSE_SYSTEM_hdf5=ON \
    -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
    ..
# Limiting parallel jobs to 2 to avoid running out of memory, a common issue on large builds.
# A machine with the memory for it can pass --build-arg BUILD_JOBS=N.
ARG BUILD_JOBS=2
RUN cmake --build . -j${BUILD_JOBS}

# Reset WORKDIR for any subsequent builds
WORKDIR /builds

# --- Build and Install Ascent ---
RUN git clone --quiet --recursive https://github.com/alpine-dav/ascent.git ascent-src
WORKDIR /builds/ascent-src
# Checkout a stable, tagged release instead of the main development branch,
# and move the submodules (cloned at the default branch) to that tag.
RUN git checkout --quiet v0.9.6 && git submodule update --quiet --init --recursive
# The build script uses environment variables for configuration.
# We set the installation prefix to /opt/ascent to keep it organized.
# build_config=Release: 0.9.6's script defaults to Debug (0.9.5 defaulted to
# Release), and a Debug Ascent would skew every timing taken in this image.
# The rest are the script's defaults, including 32-bit Viskores IDs.
RUN env prefix=/opt/ascent enable_mpi=ON enable_openmp=ON enable_verbose=OFF build_config=Release ./scripts/build_ascent/build_ascent.sh

# Reset WORKDIR for any subsequent builds
WORKDIR /builds


# --- Build other dependencies (Fides, Viskores, etc.) ---
# You would follow a similar pattern for your other dependencies.
# For example:
# RUN git clone <fides_repo_url> fides-src
# RUN cmake -S fides-src -B fides-build -DCMAKE_INSTALL_PREFIX=/opt/fides ...
# RUN cmake --build fides-build -j$(nproc)
# RUN cmake --install fides-build


# =========================================================================
# Stage 2: The "Final" Image
# This is the clean, small image you will distribute. It only contains
# the runtime dependencies and the installed software from the builder stage.
# =========================================================================
FROM ${UBUNTU_BASE}

# --- Install RUNTIME dependencies AND build tools for the user code ---
# The -dev packages are needed to compile the user code against these libraries.
RUN apt-get update && apt-get install -y -qq \
    build-essential \
    libopenmpi-dev \
    openmpi-bin \
    python3 \
    python3-pip \
    git \
    libgl1 \
    libopengl0 \
    libosmesa6 \
    libxt6 \
    libnetcdf19 \
    libhdf5-103 \
    wget \
    ca-certificates \
    gpg \
    vim \
    nano \
    gosu \
    && rm -rf /var/lib/apt/lists/*

# --- Upgrade CMake in the final image to match the builder stage ---
# This is required because the pre-built Ascent libraries require a modern CMake.
RUN wget -O - https://apt.kitware.com/keys/kitware-archive-latest.asc 2>/dev/null | gpg --dearmor - | tee /usr/share/keyrings/kitware-archive-keyring.gpg >/dev/null && \
    echo 'deb [signed-by=/usr/share/keyrings/kitware-archive-keyring.gpg] https://apt.kitware.com/ubuntu/ jammy main' | tee /etc/apt/sources.list.d/kitware.list >/dev/null && \
    apt-get update && \
    apt-get install -y cmake=3.28.1* cmake-data=3.28.1* && \
    rm -rf /var/lib/apt/lists/*

# Copy the installed software from the "builder" stage
COPY --from=builder /opt/adios2 /opt/adios2
COPY --from=builder /builds/paraview-superbuild/build/install /opt/paraview
COPY --from=builder /opt/ascent /opt/ascent

# --- IMPORTANT: Set Environment Variables ---
# This makes the installed libraries and executables discoverable by the system.
ENV PATH="/opt/paraview/bin:/opt/adios2/bin:${PATH}"
# The Ascent build script places many libraries in versioned subdirectories.
# We add them all here using wildcards for resilience.
# Define the library path directly. It is empty by default.
ENV LD_LIBRARY_PATH="/opt/paraview/lib:/opt/adios2/lib:/opt/ascent/install/ascent-checkout/lib:/opt/ascent/install/conduit-*/lib:/opt/ascent/install/raja-*/lib:/opt/ascent/install/umpire-*/lib:/opt/ascent/install/mfem-*/lib:/opt/ascent/install/silo-*/lib:/opt/ascent/install/viskores-*/lib:/opt/ascent/install/zlib-*/lib:/usr/lib/x86_64-linux-gnu:/usr/lib/aarch64-linux-gnu"
# The CMAKE_PREFIX_PATH helps CMake find all your custom-built packages
# We add /opt/ascent/install so CMake can find Ascent's dependencies like Conduit.
ENV CMAKE_PREFIX_PATH="/opt/ascent/install:/opt/paraview/lib/cmake/paraview-6.2:/opt/paraview/lib/cmake/catalyst-2.0:/opt/adios2/lib/cmake/adios2:/opt/ascent/lib/cmake/ascent"

# --- FIX for HDF5 version mismatch ---
# We must use LD_PRELOAD to force the dynamic linker to load the correct HDF5
# library from Ascent's installation before it finds the older system version.
# We use the stable symlink created above for resilience.
ENV LD_PRELOAD="/opt/ascent/install/hdf5/lib/libhdf5.so"

# --- Install the test harness's Python dependencies into ParaView's Python ---
# We must use the pip associated with ParaView's self-contained Python to install packages.
#
#   numpy, pandas, matplotlib  the metric history and its plots
#   pillow                     image comparison; without it no image gate runs
#   psutil                     per-vignette peak memory and whole-tree CPU.
#                              Not optional: without it Testing/metrics.py
#                              omits the memory figure rather than recording
#                              a wrong one, so every run is missing a gate.
RUN /opt/paraview/bin/python3 -m pip install numpy pandas matplotlib pillow psutil

# --- Create a stable symlink to the versioned HDF5 directory ---
# This makes the environment resilient to minor version changes from the Ascent build.
# We remove the trailing slash from the source path glob for robustness.
RUN ln -s /opt/ascent/install/hdf5-* /opt/ascent/install/hdf5

# --- Create a non-root user that will be modified by the entrypoint script ---
# The -m flag creates a home directory, which is needed by applications like Matplotlib.
RUN groupadd -r viz && useradd --no-log-init -r -m -g viz vizuser

# Set the main application directory
WORKDIR /app

# Create a directory for mounting host data and set permissions
RUN mkdir /app/data && chown -R vizuser:viz /app/data
# Create a separate directory for the installed user application
RUN mkdir /app/install && chown -R vizuser:viz /app/install

# Copy your application's source code into the container
# This copies the entire project, including the Miniapps subdirectory
COPY . .

# Change ownership of the copied files to the new user.
# This must be done *before* switching to the non-root user.
#
# Also let every user write under /app. The entrypoint gives vizuser the UID of
# the person on the host, so at run time vizuser no longer owns these files, and
# a vignette run in place could not write its results. The permissions are set
# here because a chown of /app at container start copies every file into the
# container's own layer, which took about a minute.
RUN chown -R vizuser:viz /app && chmod -R a+rwX /app

# --- Automatically update Catalyst settings files ---
# This finds all catalyst-related JSON settings files and replaces any existing
# library path with the correct path inside the container. This must be run
# before switching to the non-root user if permissions are restricted.
RUN find /app -name "settings-catalyst*.json" -print0 | xargs -0 sed -i 's|"catalyst_lib_path": ".*"|"catalyst_lib_path": "/opt/paraview/lib/catalyst"|g'

# --- Set up the entrypoint and setup scripts ---
# The scripts are now copied from the scripts/docker subdirectory
COPY Scripts/docker/entrypoint.sh /usr/local/bin/entrypoint.sh
COPY Scripts/docker/setup_rundir.sh /usr/local/bin/setup_rundir.sh
RUN chmod +x /usr/local/bin/entrypoint.sh /usr/local/bin/setup_rundir.sh

# --- Build the user's application as the final step of the image build ---
# We switch to the non-root user temporarily just for this build step.
USER vizuser
WORKDIR /app/Miniapps/gray-scott
RUN rm -rf build
# We now install the application to /app/install, which serves as a template for the user.
# The chmod lets the run-time user replace these files. To rebuild in place,
# delete build/ first, and /app/install too before `cmake --install`: CMake sets
# permissions on files that are already there, which only their owner may do.
RUN cmake -S . -B build \
    -DENABLE_TIMERS=1 \
    -DBUILD_ANALYSIS_READER=ON \
    -DCMAKE_BUILD_TYPE=RELEASE \
    -DENABLE_ASCENT=ON \
    -DENABLE_CATALYST=ON \
    -DENABLE_ADIOS2=ON \
    -DENABLE_KOMBYNELITE=OFF \
    -DCMAKE_INSTALL_PREFIX=/app/install && \
    cmake --build build -j$(nproc) && \
    cmake --install build && \
    chmod -R a+rwX build /app/install

# Switch back to the root user before setting the entrypoint.
# This ensures the entrypoint script will be run as root.
USER root

# The entrypoint script takes over as the initial process
ENTRYPOINT ["entrypoint.sh"]

# Set the default starting directory for the container.
# The entrypoint script will drop the user into this directory.
WORKDIR /app/data

# Define the default command to be executed by the entrypoint script.
# The entrypoint will switch to 'vizuser' before running this command.
CMD ["/bin/bash"]
