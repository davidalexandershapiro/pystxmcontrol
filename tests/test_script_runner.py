"""controller.script_runner: how a dashboard-launched script runs and reports its end."""

import os
import signal
import subprocess
import sys
import time

import pytest

from pystxmcontrol.controller.script_runner import EXIT_INTERRUPTED, EXIT_FAILED

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run(tmp_path, source, preexec_fn=None, interrupt_after=None):
    script = tmp_path / "user_script.py"
    script.write_text(source)
    env = dict(os.environ, PYTHONPATH=REPO + os.pathsep + os.environ.get("PYTHONPATH", ""))
    p = subprocess.Popen([sys.executable, "-u", "-m", "pystxmcontrol.controller.script_runner",
                          str(script), "a1"],
                         cwd=str(tmp_path), env=env, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, preexec_fn=preexec_fn)
    if interrupt_after is not None:
        # Wait for the script to say it is running, then interrupt it.
        assert p.stdout.readline().strip() == "ready"
        time.sleep(interrupt_after)
        p.send_signal(signal.SIGINT)
    out, err = p.communicate(timeout=20)
    return p.returncode, out, err


def test_runs_as_main_with_arguments(tmp_path):
    code, out, _ = _run(tmp_path, "import sys\n"
                                  "print(__name__, sys.argv[1:])\n")
    assert code == 0
    assert out.strip() == "__main__ ['a1']"


def test_script_folder_is_importable(tmp_path):
    (tmp_path / "helper.py").write_text("VALUE = 42\n")
    code, out, _ = _run(tmp_path, "import helper\nprint(helper.VALUE)\n")
    assert code == 0 and out.strip() == "42"


def test_exception_exits_1_with_a_trimmed_traceback(tmp_path):
    code, _out, err = _run(tmp_path, "x = 1\nraise ValueError('bad motor')\n")
    assert code == EXIT_FAILED
    assert "ValueError: bad motor" in err
    assert "runpy" not in err and "script_runner" not in err
    assert 'user_script.py", line 2' in err


def test_sys_exit_code_is_kept(tmp_path):
    assert _run(tmp_path, "import sys\nsys.exit(3)\n")[0] == 3
    assert _run(tmp_path, "import sys\nsys.exit()\n")[0] == 0


@pytest.mark.skipif(sys.platform == "win32", reason="SIGINT delivery is POSIX-only")
def test_sigint_stops_the_script_even_if_the_parent_ignored_it(tmp_path):
    # A dashboard started with & or nohup hands its children an ignored SIGINT;
    # the runner must undo that or Stop would do nothing.
    ignore = lambda: signal.signal(signal.SIGINT, signal.SIG_IGN)  # noqa: E731
    code, _out, err = _run(tmp_path,
                           "import time\nprint('ready', flush=True)\ntime.sleep(30)\n",
                           preexec_fn=ignore, interrupt_after=0.2)
    assert code == EXIT_INTERRUPTED
    assert "KeyboardInterrupt" in err
