import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from tools.script_process import run_script


class ScriptProcessTests(unittest.TestCase):
    def test_capture(self):
        p = run_script([sys.executable, "-c", "import sys; print(1); sys.exit(5)"],
                       timeout=10, text=True)
        self.assertEqual((p.returncode, p.stdout.strip()), (5, "1"))

    @unittest.skipUnless(os.name == "posix", "Docker / POSIX process groups")
    def test_timed_out_script_cannot_leave_a_writer_running(self):
        with tempfile.TemporaryDirectory() as folder:
            child = ("from pathlib import Path; import time; Path('started').touch(); "
                     "time.sleep(1.5); Path('late').touch()")
            parent = ("import sys, subprocess, time; "
                      "subprocess.Popen([sys.executable, '-c', sys.argv[1]]); time.sleep(20)")
            with self.assertRaises(subprocess.TimeoutExpired):
                run_script([sys.executable, "-c", parent, child], cwd=folder, timeout=1)
            self.assertTrue(Path(folder, "started").exists())
            time.sleep(1)
            self.assertFalse(Path(folder, "late").exists())
