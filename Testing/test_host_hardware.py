"""host_hardware(): the CPU model is recorded on ARM hosts too.

On aarch64, /proc/cpuinfo has no "model name" line (only CPU implementer
and part numbers), so records from an ARM node carried no cpu_model at all.
lscpu names the core (Neoverse-V2 and so on) and is the fallback.
"""

import io
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_suite  # noqa: E402

ARM_CPUINFO = """processor\t: 0
BogoMIPS\t: 2000.00
Features\t: fp asimd evtstrm aes pmull sha1 sha2 crc32 atomics
CPU implementer\t: 0x41
CPU architecture: 8
CPU variant\t: 0x0
CPU part\t: 0xd4f
CPU revision\t: 0
"""

# util-linux 2.37+ indents Model name under Vendor ID.
ARM_LSCPU = """Architecture:             aarch64
  CPU op-mode(s):         64-bit
  Byte Order:             Little Endian
CPU(s):                   288
  On-line CPU(s) list:    0-287
Vendor ID:                ARM
  Model name:             Neoverse-V2
    Model:                0
    Thread(s) per core:   1
"""

X86_CPUINFO = """processor\t: 0
vendor_id\t: AuthenticAMD
model name\t: AMD EPYC 9534 64-Core Processor
"""


def fake_open(cpuinfo):
    real_open = open

    def _open(path, *args, **kwargs):
        if path == "/proc/cpuinfo":
            return io.StringIO(cpuinfo)
        if path == "/proc/meminfo":
            return io.StringIO("MemTotal:       1048576 kB\n")
        return real_open(path, *args, **kwargs)

    return _open


class CpuModel(unittest.TestCase):
    def hardware(self, cpuinfo, lscpu):
        run = mock.Mock(return_value=mock.Mock(returncode=0, stdout=lscpu))
        with mock.patch.object(test_suite, "_HOST_HARDWARE", None), mock.patch(
            "builtins.open", fake_open(cpuinfo)
        ), mock.patch.object(
            test_suite, "host_environment", return_value={}
        ), mock.patch.object(
            test_suite.subprocess, "run", run
        ), mock.patch.object(
            test_suite.sys, "platform", "linux"
        ):
            return test_suite.host_hardware(), run

    def test_arm_model_comes_from_lscpu(self):
        info, _ = self.hardware(ARM_CPUINFO, ARM_LSCPU)
        self.assertEqual(info.get("cpu_model"), "Neoverse-V2")

    def test_x86_keeps_cpuinfo_and_runs_no_lscpu(self):
        info, run = self.hardware(X86_CPUINFO, ARM_LSCPU)
        self.assertEqual(info.get("cpu_model"), "AMD EPYC 9534 64-Core Processor")
        run.assert_not_called()

    def test_no_model_anywhere_records_none(self):
        info, _ = self.hardware(ARM_CPUINFO, "Architecture: aarch64\nModel name: -\n")
        self.assertNotIn("cpu_model", info)

    def test_two_core_types_are_both_kept(self):
        lscpu = (
            "Vendor ID: ARM\n  Model name: Cortex-A55\n"
            "  Model name: Cortex-A76\n  Model name: Cortex-A55\n"
        )
        info, _ = self.hardware(ARM_CPUINFO, lscpu)
        self.assertEqual(info.get("cpu_model"), "Cortex-A55 / Cortex-A76")

    def test_lscpu_missing_is_not_an_error(self):
        with mock.patch.object(test_suite, "_HOST_HARDWARE", None), mock.patch(
            "builtins.open", fake_open(ARM_CPUINFO)
        ), mock.patch.object(
            test_suite, "host_environment", return_value={}
        ), mock.patch.object(
            test_suite.subprocess, "run", side_effect=FileNotFoundError
        ), mock.patch.object(
            test_suite.sys, "platform", "linux"
        ):
            info = test_suite.host_hardware()
        self.assertNotIn("cpu_model", info)
        self.assertEqual(info["memory_total_gb"], 1.0)


if __name__ == "__main__":
    unittest.main()
