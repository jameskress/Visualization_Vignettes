"""A preload library that makes Bash's lost `read -t` timer happen every time.

Bash (4.4.23 on Shaheen and 5.1.16 tried) arms a timer for `read -t` and then
calls read(). If the timer fires between the two, the signal is spent and the
read never ends. The library delays read() on fd 9, the descriptor the scripts
wait on, past the timer. A Bash that waits for input before it reads (as 5.2
may) does not hang, so there these tests pass with the old scripts too.
"""

import os
import shutil
import subprocess

SOURCE = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <time.h>
#include <unistd.h>
ssize_t read(int fd, void *buf, size_t n) {
  static ssize_t (*real)(int, void *, size_t);
  if (!real) real = dlsym(RTLD_NEXT, "read");
  if (fd == 9) {
    struct timespec t = {0, 300 * 1000000L};
    while (nanosleep(&t, &t) && errno == EINTR) ;
  }
  return real(fd, buf, n);
}
"""

GCC = shutil.which("gcc")


def build(directory):
    """Compile the library into directory and return its path."""
    src = os.path.join(directory, "late_read.c")
    lib = os.path.join(directory, "late_read.so")
    with open(src, "w") as f:
        f.write(SOURCE)
    subprocess.run([GCC, "-shared", "-fPIC", "-o", lib, src, "-ldl"], check=True)
    return lib
