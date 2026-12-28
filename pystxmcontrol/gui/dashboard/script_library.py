"""The rules behind the Scripts tab, with no Qt import (unit-tested in tests/).

* where scripts live: the folder named by ``gui.scripts_dir`` in main.json, plus the
  example templates shipped in ``script_templates/``;
* what the Functions drawer offers: the user's own snippets (``.py`` files in
  ``<scripts_dir>/snippets``), every public ``scripter`` method, a handful of
  built-in snippets, the rotation imaging and orbit helpers, and one move per
  motor;
* how a script is launched (``script_runner`` in a subprocess, pointed at the
  dashboard's server through ``PYSTXM_HOST``/``PYSTXM_PORT``) and how its exit is
  described;
* reading the data files a script produced off its output.

``script_app`` is the widget layer over these.
"""

import inspect
import json
import os
import re
import sys
from dataclasses import dataclass

from pystxmcontrol.controller import scripter as scripter_module
from pystxmcontrol.controller.scan_model import ScanModel
from pystxmcontrol.controller.script_runner import EXIT_INTERRUPTED

TEMPLATES_DIR = os.path.join(os.path.dirname(__file__), "script_templates")
RUNNER_MODULE = "pystxmcontrol.controller.script_runner"


# ── where scripts live ──────────────────────────────────────────────────────
def scripts_dir(cfg):
    """The scripts folder named by ``gui.scripts_dir`` in main.json, or None if unset.

    ``~`` and environment variables are expanded.  The folder need not exist yet; it
    is created on the first save into it.
    """
    path = ((cfg or {}).get("gui") or {}).get("scripts_dir")
    if not path or not str(path).strip():
        return None
    return os.path.abspath(os.path.expandvars(os.path.expanduser(str(path).strip())))


def list_scripts(directory):
    """The ``.py`` files directly in *directory*, sorted by name (case-insensitive).

    Hidden files are skipped.  A missing or unreadable folder gives an empty list.
    """
    if not directory:
        return []
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    paths = [os.path.join(directory, n) for n in names
             if n.endswith(".py") and not n.startswith(".")]
    return sorted((p for p in paths if os.path.isfile(p)),
                  key=lambda p: os.path.basename(p).lower())


def list_subfolders(directory, exclude=()):
    """The folders directly in *directory* that the Scripts drawer shows, sorted by
    name (case-insensitive).

    Hidden folders and ``__pycache__`` are skipped, and so are the names in
    *exclude* (the drawer passes ``snippets`` and ``agent`` at the top of the scripts
    folder, since those are shown elsewhere).  A missing or unreadable folder gives an
    empty list.
    """
    if not directory:
        return []
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    skip = {"__pycache__", *exclude}
    paths = [os.path.join(directory, n) for n in names
             if not n.startswith(".") and n not in skip]
    return sorted((p for p in paths if os.path.isdir(p)),
                  key=lambda p: os.path.basename(p).lower())


def drawer_excluded(directory, root):
    """Folder names the drawer leaves out of *directory*: the snippets and agent-draft
    folders at the top of the scripts folder *root*, nothing deeper down."""
    if root and os.path.normpath(directory) == os.path.normpath(root):
        return (SNIPPETS_SUBDIR, AGENT_SUBDIR)
    return ()


def list_templates():
    """The example scripts shipped with the package."""
    return list_scripts(TEMPLATES_DIR)


# ── the user's own snippets ─────────────────────────────────────────────────
SNIPPETS_SUBDIR = "snippets"
USER_GROUP = "My snippets"


def snippets_dir(cfg):
    """``<scripts_dir>/snippets``, or None when no scripts folder is configured."""
    folder = scripts_dir(cfg)
    return os.path.join(folder, SNIPPETS_SUBDIR) if folder else None


AGENT_SUBDIR = "agent"


def agent_drafts_dir(cfg):
    """``<scripts_dir>/agent``, where the agent saves the scripts it writes, or None
    when no scripts folder is configured."""
    folder = scripts_dir(cfg)
    return os.path.join(folder, AGENT_SUBDIR) if folder else None


def parse_snippet(text):
    """``(description, code)`` from a snippet file's text.

    The description is a leading docstring, or else a leading block of ``#``
    comment lines; it is not part of the inserted code.  Blank lines around the
    code are dropped.  Snippet code need not be valid on its own (a loop body,
    say), so this reads the text rather than parsing it as Python.
    """
    lines = text.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    description = ""
    head = lines[i].lstrip() if i < len(lines) else ""
    delim = head[:3] if head[:3] in ('"""', "'''") else None
    if delim:
        rest = head[3:]
        if delim in rest:                                   # one-line docstring
            description = rest[:rest.index(delim)].strip()
            i += 1
        else:
            body = [rest]
            j = i + 1
            while j < len(lines) and delim not in lines[j]:
                body.append(lines[j])
                j += 1
            if j < len(lines):
                body.append(lines[j][:lines[j].index(delim)])
                description = inspect.cleandoc("\n".join(body))
                i = j + 1
            # an unterminated docstring is left in the code for the user to see
    elif head.startswith("#"):
        body = []
        while i < len(lines) and lines[i].lstrip().startswith("#"):
            body.append(lines[i].lstrip()[1:].strip())
            i += 1
        description = " ".join(b for b in body if b)
    code = lines[i:]
    while code and not code[0].strip():
        code.pop(0)
    while code and not code[-1].strip():
        code.pop()
    return description, "\n".join(code)


def snippet_file_text(code, description=""):
    """The text of a snippet file holding *code*, described by *description*."""
    code = code.replace("\u2029", "\n").strip("\n")
    description = (description or "").strip().replace('"""', "'''")
    head = f'"""{description}"""\n' if description else ""
    return head + code + "\n"


def snippet_filename(title):
    """A file name for a snippet called *title*: letters, digits, ``-`` and ``_``
    kept, runs of anything else become one ``_``.  None for an unusable title."""
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", (title or "").strip()).strip("_-")
    return f"{stem}.py" if stem else None


def snippet_title(path):
    """The drawer title for a snippet file: its name, ``_`` read as a space."""
    return os.path.splitext(os.path.basename(path))[0].replace("_", " ")


def user_snippets(directory):
    """One Entry per ``.py`` file in *directory* (the user's snippets), by title."""
    out = []
    for path in list_scripts(directory):
        try:
            with open(path, encoding="utf-8") as f:
                description, code = parse_snippet(f.read())
        except (OSError, UnicodeDecodeError):
            continue
        out.append(Entry(key=f"user:{path}", group=USER_GROUP, title=snippet_title(path),
                         signature=snippet_title(path),
                         doc=(description or "(no description)") + f"\n\nFile: {path}",
                         snippet=code, path=path))
    return out


def folder_signature(directory):
    """``((path, mtime), ...)`` of the ``.py`` files in *directory*: changes when a
    file is added, removed, renamed or rewritten."""
    sig = []
    for path in list_scripts(directory):
        try:
            sig.append((path, os.path.getmtime(path)))
        except OSError:
            pass
    return tuple(sig)


# ── launching ───────────────────────────────────────────────────────────────
def server_endpoint(cfg):
    """``(host, port)`` of the command server from main.json's ``server`` section.

    Wildcard bind addresses map to loopback, as in the dashboard's own connection.
    Falls back to the scripter's defaults when unset.
    """
    srv = (cfg or {}).get("server") or {}
    host = srv.get("stxm_address") or scripter_module.DEFAULT_HOST
    if host in ("*", "0.0.0.0", "::"):
        host = "127.0.0.1"
    try:
        port = int(srv.get("command_port"))
    except (TypeError, ValueError):
        port = scripter_module.DEFAULT_PORT
    return host, port


def runner_command(script_path, python=None):
    """``(program, args)`` that run *script_path* under ``script_runner``, unbuffered."""
    return (python or sys.executable,
            ["-u", "-m", RUNNER_MODULE, os.path.abspath(script_path)])


def script_environment(base_env, host, port):
    """*base_env* (a mapping) plus what a launched script needs: the server address
    for ``scripter()`` and unbuffered output so lines reach the output pane live."""
    env = dict(base_env)
    env[scripter_module.HOST_ENV] = str(host)
    env[scripter_module.PORT_ENV] = str(port)
    env[scripter_module.LOGBOOK_ENV] = "1"   # this launcher handles scripter.log()
    env["PYTHONUNBUFFERED"] = "1"
    return env


def describe_exit(exit_code, crashed=False, abort_requested=False):
    """``(state, text)`` for how a script ended.

    *state* is one of "finished", "stopped", "aborted", "failed".  *crashed* is
    True when the process died from a signal rather than exiting.
    """
    if abort_requested:
        return "aborted", "Aborted (process killed)"
    if crashed:
        return "failed", "Crashed (killed by a signal)"
    if exit_code == 0:
        return "finished", "Finished"
    if exit_code == EXIT_INTERRUPTED:
        return "stopped", "Stopped"
    return "failed", f"Failed (exit code {exit_code})"


def check_syntax(source, filename="<script>"):
    """None if *source* compiles, else ``(line, column, message)`` of the first error."""
    try:
        compile(source, filename, "exec")
    except SyntaxError as e:
        return (e.lineno or 1, e.offset or 1, e.msg or "invalid syntax")
    except ValueError as e:          # e.g. source containing NUL bytes
        return (1, 1, str(e))
    return None


def scan_finished_file(line):
    """The data file named by a scripter "Scan finished:" output line, else None."""
    prefix = scripter_module.SCAN_FINISHED
    line = line.strip()
    if not line.startswith(prefix):
        return None
    rest = line[len(prefix):].strip()
    # "<file> (<n> s)"
    if rest.endswith(")") and " (" in rest:
        rest = rest.rsplit(" (", 1)[0]
    return rest or None


def logbook_request(line):
    """The request a scripter ``log()`` output line carries, else None.

    A dict with "text", "attach" ("none"/"scan"/"file") and, unless "none", "file".
    A malformed request comes back as ``{"error": ...}`` so the caller can say so.
    """
    prefix = scripter_module.LOGBOOK
    line = line.strip()
    if not line.startswith(prefix):
        return None
    try:
        req = json.loads(line[len(prefix):])
    except ValueError as e:
        return {"error": f"unreadable logbook request ({e})"}
    if not isinstance(req, dict) or not str(req.get("text") or "").strip():
        return {"error": "logbook request has no text"}
    attach = req.get("attach") or "none"
    if attach not in scripter_module.LOGBOOK_ATTACH:
        return {"error": f"unknown logbook attach {attach!r}"}
    if attach != "none" and not req.get("file"):
        return {"error": f"logbook attach {attach!r} names no file"}
    return {"text": str(req["text"]).strip(), "attach": attach,
            "file": req.get("file") if attach != "none" else None}


# ── the Functions drawer ────────────────────────────────────────────────────
@dataclass
class Entry:
    """One item in the Functions drawer."""
    key: str          # stable id, e.g. "scripter.move_motor", "snippet.energy_loop"
    group: str        # "Scripter", "Snippets" or "Motors"
    title: str        # list text
    signature: str    # one-line description shown above the doc
    doc: str          # help text
    snippet: str      # code inserted at the cursor
    path: str = None  # the snippet's file, for the user's own snippets


_PLACEHOLDER = {str: '""', float: "0.0", int: "0", bool: "True"}

# Methods whose generated call would be unhelpful.
_METHOD_SNIPPETS = {
    "get_config": "MOTORS, SCANS, POSITIONS, DAQS, CONFIG = S.get_config()",
    "get_status": "status = S.get_status()",
    "is_scanning": "S.is_scanning()",
    "get_motor_position": 'position = S.get_motor_position("SampleX")',
    "read_daq": 'data = S.read_daq("default", 100)',
    "stxm_scan": "file_name = S.stxm_scan()",
    "ptychography_scan": "file_name = S.ptychography_scan()",
    "multi_region_stxm_scan": ("file_name = S.multi_region_stxm_scan(\n"
                               "    [(0.0, 5.0, 0.0, 5.0), (10.0, 15.0, 0.0, 5.0)],\n"
                               "    pixel_size=0.05)"),
    "multi_region_ptychography_scan": (
        "file_name = S.multi_region_ptychography_scan(\n"
        "    [(0.0, 5.0, 0.0, 5.0), (10.0, 15.0, 0.0, 5.0)],\n"
        "    pixel_size=0.05)"),
    "send": 'reply = S.send({"command": "getStatus"})',
    "log": ('S.log("Scan done", attach="scan")   '
            '# attach: "none", "scan" (last scan, or file=) or "file" (file=image)'),
}


def _call_snippet(name, func):
    sig = inspect.signature(func)
    args = []
    for p in list(sig.parameters.values())[1:]:          # skip self
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD) or p.default is not p.empty:
            continue
        ann = p.annotation
        if isinstance(ann, str):
            ann = {"str": str, "float": float, "int": int, "bool": bool}.get(ann, ann)
        args.append(_PLACEHOLDER.get(ann, "None"))
    return f"S.{name}({', '.join(args)})"


def scripter_functions(scan_definition=None):
    """One Entry per public ``scripter`` method, in the order the class defines them.

    ``update_scan`` inserts a full scan definition (see :func:`scan_definition_snippet`).
    """
    cls = scripter_module.scripter
    out = []
    for name, func in vars(cls).items():
        if name.startswith("_") or not inspect.isfunction(func):
            continue
        sig = str(inspect.signature(func)).replace("(self, ", "(").replace("(self)", "()")
        if name == "update_scan":
            snippet = scan_definition_snippet(scan_definition)
        else:
            snippet = _METHOD_SNIPPETS.get(name) or _call_snippet(name, func)
        out.append(Entry(key=f"scripter.{name}", group="Scripter", title=name,
                         signature=f"S.{name}{sig}", doc=inspect.getdoc(func) or "",
                         snippet=snippet))
    return out


# Order and grouping of the fields a scan-definition snippet spells out.
_DEF_FIELDS = (
    ("scan_type", "x_motor", "y_motor"),
    ("x_center", "x_range", "x_points"),
    ("y_center", "y_range", "y_points"),
)
_DEF_TAIL = (
    ("dwell",),
    ("daq_list",),
    ("autofocus", "defocus"),
    ("proposal", "experimenters"),
    ("sample_description", "comment"),
)


def _fmt(value):
    if isinstance(value, float):
        value = round(value, 6)
        return repr(value)
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k!r}: {_fmt(v)}" for k, v in value.items()) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_fmt(v) for v in value) + "]"
    return repr(value)


def scan_definition_snippet(scan_definition=None, source=None):
    """An ``S.update_scan(...)`` call spelling out a whole scan definition.

    *scan_definition* is a flat ScanModel dict (e.g. the Acquisition tab's current
    scan); None gives the ScanModel defaults.  *source* labels the comment line.
    """
    base = ScanModel().model_dump()
    d = {**base, **(scan_definition or {})}
    try:
        d = ScanModel(**d).model_dump()
    except Exception:
        pass   # spell out what we were given; update_scan will report what is wrong

    groups = [list(g) for g in _DEF_FIELDS]
    if d.get("z_motor") or (d.get("z_points") or 1) > 1:
        groups.append(["z_motor", "z_center", "z_range", "z_points"])
    if d.get("energy_regions"):
        regions = [{k: r[k] for k in ("start", "stop", "n_energies", "dwell")}
                   for r in d["energy_regions"]]
        energy_lines = ["    energy_regions=["]
        energy_lines += [f"        {_fmt(r)}," for r in regions]
        energy_lines.append("    ],")
    elif d.get("energy_list"):
        energy_lines = [f"    energy_list={_fmt(list(d['energy_list']))},"]
    else:
        groups.append(["energy_start", "energy_stop", "energy_points"])
        energy_lines = []
    tail = [list(g) for g in _DEF_TAIL]
    if d.get("spiral"):
        tail.append(["spiral"])

    lines = [f"# Scan definition {source or '(defaults: edit the values)'}",
             "S.update_scan("]
    for g in groups:
        lines.append("    " + " ".join(f"{k}={_fmt(d.get(k))}," for k in g))
    lines += energy_lines
    for g in tail:
        lines.append("    " + " ".join(f"{k}={_fmt(d.get(k))}," for k in g))
    lines.append(")")
    return "\n".join(lines)


CONNECT_SNIPPET = (
    "from pystxmcontrol.controller.scripter import scripter\n"
    "\n"
    "S = scripter()   # connects to the server the dashboard uses\n"
)


def convenience_snippets(scan_definition=None, source=None):
    """The ready-made snippets in the Functions drawer."""
    def e(key, title, doc, snippet):
        return Entry(key=f"snippet.{key}", group="Snippets", title=title,
                     signature=title, doc=doc, snippet=snippet)

    return [
        e("connect", "Connect to the server",
          "Import the scripter and connect. Every script starts with this.",
          CONNECT_SNIPPET),
        e("scan_definition", "New STXM scan definition",
          "An S.update_scan(...) call spelling out every field of a scan. It is "
          "filled in from the Acquisition tab's current scan when one is available, "
          "otherwise from the defaults.",
          scan_definition_snippet(scan_definition, source)),
        e("run_scan", "Run the scan",
          "Run the working scan definition, wait for it to finish, and print the "
          "file name.",
          "file_name = S.stxm_scan()\nprint(file_name)"),
        e("energy_loop", "Energy loop",
          "One single-energy image per energy in the list.",
          "for energy in [700.0, 705.0, 710.0]:\n"
          "    S.update_scan(energy_start=energy, energy_stop=energy, energy_points=1)\n"
          "    S.stxm_scan()"),
        e("rotation_series", "Rotation series (tomography)",
          "One scan per rotation angle.",
          "import numpy as np\n"
          "\n"
          "for angle in np.linspace(-60.0, 60.0, 13):\n"
          '    S.move_motor("CoarseR", float(angle))\n'
          "    S.stxm_scan()"),
        e("polarization_pair", "Polarization pair (XMCD)",
          "The same scan at both circular polarizations.",
          "for polarization in (-1, 1):\n"
          '    S.move_motor("POLARIZATION", polarization)\n'
          "    S.stxm_scan()"),
        e("repeat", "Repeat a scan",
          "Run the working scan definition several times.",
          "for i in range(5):\n"
          "    print(f\"Repeat {i + 1} of 5\")\n"
          "    S.stxm_scan()"),
        e("read_detector", "Read a detector",
          "Count on a detector for a dwell time (ms) and print the result.",
          'counts = S.read_daq("default", 100)\nprint(counts)'),
        e("wait", "Wait",
          "Pause the script for a number of seconds.",
          "import time\n\ntime.sleep(10)"),
    ]


def module_functions(module, alias, group, results=None):
    """One Entry per public function defined in *module*, in definition order.

    The first entry imports the module as *alias*; each function's entry inserts
    ``<result> = <alias>.<name>(<required args>)`` with the required parameters
    spelled by name, so the call reads as a template.  *results* maps a function
    name to the left-hand side of that assignment (default ``result``), e.g.
    ``"dy, dx"`` for a function returning a pair.  Functions imported into
    *module* from elsewhere are skipped.
    """
    results = results or {}
    path = module.__name__
    parent, _, leaf = path.rpartition(".")
    import_line = (f"from {parent} import {leaf}" if leaf == alias and parent
                   else f"import {path} as {alias}")
    out = [Entry(key=f"{alias}.import", group=group, title="import",
                 signature=import_line,
                 doc=inspect.getdoc(module) or f"Import {path}.",
                 snippet=import_line)]
    for name, func in vars(module).items():
        if (name.startswith("_") or not inspect.isfunction(func)
                or func.__module__ != path):
            continue
        out.append(_call_entry(alias, name, func, group, results.get(name, "result"),
                               inspect.getdoc(func) or "", title=name))
    return out


def method_entries(cls, instance, group, results=None):
    """One Entry per public method of *cls*, called on a variable named *instance*.

    Like :func:`module_functions`: ``<result> = <instance>.<name>(<required args>)``
    with ``self`` dropped.  A method without a docstring is described by the class's.
    """
    results = results or {}
    out = []
    for name, func in vars(cls).items():
        if name.startswith("_") or not inspect.isfunction(func):
            continue
        doc = inspect.getdoc(func) or (f"{cls.__name__}.{name}: "
                                       + (inspect.getdoc(cls) or ""))
        out.append(_call_entry(instance, name, func, group,
                               results.get(name, "result"), doc, skip_self=True))
    return out


def _call_entry(owner, name, func, group, lhs, doc, title=None, skip_self=False):
    """An Entry inserting ``lhs = owner.name(<required args by name>)``, listed as
    *title* (default ``owner.name``)."""
    sig = inspect.signature(func)
    params = list(sig.parameters.values())
    if skip_self and params:
        params = params[1:]
        sig = sig.replace(parameters=params)
    args = [p.name for p in params
            if p.default is p.empty and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)]
    return Entry(key=f"{owner}.{name}", group=group, title=title or f"{owner}.{name}",
                 signature=f"{owner}.{name}{sig}", doc=doc,
                 snippet=f"{lhs} = {owner}.{name}({', '.join(args)})")


# What each rotation-imaging function's inserted call assigns to.
_IMAGING_RESULTS = {
    "first_frame": "image",
    "despike": "image",
    "i0_mask": "mask",
    "od_image": "od",
    "amplitude_image": "image",
    "crop_spiral_image": "image",
    "cc_confidence": "confidence",
    "cc_shift": "dy, dx, confidence",
    "threshold_from_gaussian": "threshold, mu, sigma",
    "center_mask": "mask",
    "bounding_box_shift": "dy, dx",
    "centroid_shift": "dy, dx",
}
IMAGING_GROUP = "Rotation imaging"


def rotation_imaging_functions():
    """The Functions-drawer entries for ``pystxmcontrol.utils.rotation.imaging``."""
    from pystxmcontrol.utils.rotation import imaging
    return module_functions(imaging, "imaging", IMAGING_GROUP, _IMAGING_RESULTS)


# What each rotation-orbit function's inserted call assigns to.
_ORBIT_RESULTS = {
    "basis": "sec, tan",
    "predict": "Y, X, Z",
    "fit_global": "GY, params",
    "auto_small_terms": "use_small_terms",
    "fit_from_anchors": "fit",
}
# ... and each OrbitFit method's, called on the ``fit`` fit_from_anchors returns.
_ORBIT_FIT_RESULTS = {
    "predict": "Y, X, Z",
    "predict_sigma": "sigma_y, sigma_z",
    "model_sigma": "model_y, model_z",
    "summary": "summary",
}
ORBIT_GROUP = "Rotation orbit"


def rotation_orbit_functions():
    """The Functions-drawer entries for ``pystxmcontrol.utils.rotation.orbit``."""
    from pystxmcontrol.utils.rotation import orbit
    return (module_functions(orbit, "orbit", ORBIT_GROUP, _ORBIT_RESULTS)
            + method_entries(orbit.OrbitFit, "fit", ORBIT_GROUP, _ORBIT_FIT_RESULTS))


def motor_entries(motors, positions=None):
    """One "move" Entry per motor name in *motors* (a dict or iterable of names)."""
    positions = positions or {}
    out = []
    for name in motors or ():
        if name == "status":
            continue
        pos = positions.get(name)
        try:
            pos_text = _fmt(float(pos))
        except (TypeError, ValueError):
            pos_text = "0.0"
        where = f"currently {pos_text}" if pos is not None else "position unknown"
        out.append(Entry(key=f"motor.{name}", group="Motors", title=name,
                         signature=f'S.move_motor("{name}", …)  ({where})',
                         doc=f"Move {name}. The inserted target is its current position.",
                         snippet=f'S.move_motor("{name}", {pos_text})'))
    return out


def reflow_doc(doc):
    """*doc* with each prose paragraph joined onto one line, for a wrapping text pane.

    Lines that start a list item (``*``, ``-``, ``:param``) or are indented are kept
    as they are, so bullet lists and parameter lists survive.
    """
    out = []
    for para in doc.split("\n\n"):
        lines = para.split("\n")
        joined = []
        for ln in lines:
            keep = ln.startswith((" ", "*", "-", ":")) or not joined
            if keep:
                joined.append(ln)
            else:
                joined[-1] = joined[-1].rstrip() + " " + ln.strip()
        out.append("\n".join(joined))
    return "\n\n".join(out)


def indent_snippet(snippet, indent):
    """*snippet* with every line after the first prefixed by *indent*, so it can be
    inserted at a cursor sitting after *indent* on its line."""
    lines = snippet.split("\n")
    return "\n".join([lines[0]] + [(indent + ln) if ln.strip() else ln
                                   for ln in lines[1:]])
