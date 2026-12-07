"""Run a user script the way the dashboard's script tab needs it run.

    python -u -m pystxmcontrol.controller.script_runner path/to/script.py [args...]

This is ``python script.py`` with three differences:

* SIGINT is restored to Python's default handler before the script starts.  A child
  process inherits an *ignored* SIGINT from its parent (a dashboard launched with
  ``&`` or ``nohup`` from a non-interactive shell has one), and Python then never
  raises KeyboardInterrupt — so the tab's Stop button would silently do nothing.
* A traceback starts at the script's own frames; the runner's are trimmed off.
* The exit code says how the script ended: 0 finished, 1 raised an exception,
  130 interrupted (Stop), otherwise whatever the script passed to ``sys.exit``.

No Qt and nothing from the dashboard is imported here, so starting a script stays fast.
"""

import os
import runpy
import signal
import sys
import traceback

#: Exit code for a script stopped by KeyboardInterrupt (128 + SIGINT, as shells report).
EXIT_INTERRUPTED = 130
#: Exit code for a script that raised.
EXIT_FAILED = 1


def run(path: str, argv=None) -> int:
    """Run the script at *path* as ``__main__`` and return its exit code."""
    path = os.path.abspath(path)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    sys.argv = [path] + list(argv or [])
    sys.path.insert(0, os.path.dirname(path))
    try:
        runpy.run_path(path, run_name="__main__")
    except SystemExit as e:
        code = e.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        print(code, file=sys.stderr)
        return EXIT_FAILED
    except BaseException as e:
        tb = e.__traceback__
        # Skip runpy's and this module's frames down to the script's first one.
        while tb is not None and tb.tb_frame.f_code.co_filename != path:
            tb = tb.tb_next
        traceback.print_exception(type(e), e, tb or e.__traceback__)
        return EXIT_INTERRUPTED if isinstance(e, KeyboardInterrupt) else EXIT_FAILED
    return 0


def main():
    if len(sys.argv) < 2:
        print("usage: python -m pystxmcontrol.controller.script_runner SCRIPT [ARGS...]",
              file=sys.stderr)
        sys.exit(2)
    sys.stdout.flush()
    code = run(sys.argv[1], sys.argv[2:])
    sys.stdout.flush()
    sys.stderr.flush()
    sys.exit(code)


if __name__ == "__main__":
    main()
