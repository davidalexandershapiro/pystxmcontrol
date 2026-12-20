"""Help an agent write ``scripter`` scripts: a reference to write from, and a checker.

Qt-free and server-free, so both agent surfaces (the GUI task agent and the MCP server)
share it through the ``get_scripting_guide`` / ``check_script`` tools, and it is
unit-tested without an instrument.

* :func:`scripting_guide` renders what an agent needs to write a script for *this*
  instrument: the scripter API, the ``update_scan`` fields, the motors (with limits),
  scan types and detectors from the live config, and the helpers, snippets and
  examples the Scripts tab's Functions drawer offers.  It is generated from the same
  sources as that drawer (``gui.dashboard.script_library``), so the two cannot drift.

* :func:`check_script` reads a script without running it and reports what would fail
  at the beamline: syntax errors, scripter methods that don't exist or are called
  with the wrong arguments, unknown ``update_scan`` fields and invalid values, motor,
  scan-type and detector names the instrument doesn't have, and motor targets outside
  the software limits.  Values are followed through simple assignments and through
  ``for`` loops over literals, ``range``, ``np.linspace`` and ``np.arange``, so a
  tilt series that overruns CoarseR's limit is caught; anything computed beyond that
  is left unchecked.

Nothing here runs the script.
"""

from __future__ import annotations

import ast
import difflib
import importlib.util
import inspect
import logging
import os
from dataclasses import dataclass, field

import numpy as np

from pystxmcontrol.controller import scripter as scripter_module
from pystxmcontrol.controller.scan_model import ScanModel

log = logging.getLogger(__name__)

#: Motors no script may move (mirrors the agent's safety rules).
FORBIDDEN_MOTORS = {"OSA_Z": "Never move OSA_Z: it can cause a hardware failure."}

#: Attributes of a scripter that are data, not methods.
_SCRIPTER_ATTRS = {"MOTORS", "SCANS", "POSITIONS", "DAQS", "CONFIG", "scan",
                   "host", "port", "timeout", "sock"}

#: Modules whose functions are checked by name and signature when a script imports them.
CHECKED_MODULES = ("pystxmcontrol.utils.rotation.imaging",
                   "pystxmcontrol.utils.rotation.orbit")

#: Subfolder of the scripts folder that agent-written scripts go in (script_library's
#: AGENT_SUBDIR; repeated so this module does not import the GUI package at load).
_AGENT_SUBDIR = "agent"

GUIDE_SECTIONS = ("overview", "scripter", "helpers", "snippets", "examples", "all")


# ════════════════════════════════════════════════════════════════════════════
#  Instrument facts
# ════════════════════════════════════════════════════════════════════════════
@dataclass
class Instrument:
    """What the checker and guide know about the instrument; empty means unknown.

    :param motors: motor name -> motor config (``minValue``/``maxValue``, ``unit``).
    :param scan_types: scan type names from scan.json.
    :param daqs: detector names.
    :param scripts_dir: the Scripts tab's folder (``gui.scripts_dir``), for snippets.
    """
    motors: dict = field(default_factory=dict)
    scan_types: list = field(default_factory=list)
    daqs: list = field(default_factory=list)
    scripts_dir: str | None = None

    def limits(self, motor):
        """``(min, max)`` move limits of *motor*, either of which may be None."""
        m = self.motors.get(motor)
        if not isinstance(m, dict):
            return None, None
        return m.get("minValue"), m.get("maxValue")

    @property
    def motor_names(self):
        return [m for m in self.motors if m != "status"]


# ════════════════════════════════════════════════════════════════════════════
#  The guide
# ════════════════════════════════════════════════════════════════════════════
_RULES = """\
HOW TO WRITE A SCRIPT
* Start with:
      from pystxmcontrol.controller.scripter import scripter
      S = scripter()      # in the Scripts tab this reaches the dashboard's server
* S.update_scan(**fields) edits ONE working scan definition; only the fields you pass
  change. Set the scan up once, then vary one or two fields (or a motor) in a loop.
* S.stxm_scan() runs the working definition, blocks until the scan finishes and
  returns the data file name. There is no `meta` dict: S.stxm_scan(meta) is the old,
  removed API.
* Units: positions and ranges in µm, energies in eV, dwell in ms, CoarseR in degrees.
* Failures raise (ScanRejected, ScanFailed, ScanCancelled, ValueError for a bad name
  or field, RuntimeError for a failed move), so a script stops at the first problem.
  Catch ScanFailed only when the user wants a series to continue past a bad scan.
* Pass plain floats to move_motor: float(angle), not a numpy scalar.
* print() progress: the output streams live into the Scripts tab.
* S.log(text, attach="scan") records a result in the dashboard's open logbook (author
  "script"), optionally with the last scan's image. Log milestones and results the user
  will want to find later (one entry per series or notable scan), not every step.
* Return the motors a script moved (e.g. CoarseR) to a sensible position at the end.
* Never move OSA_Z. Keep every motor target inside the limits listed below.
* Before handing a script to the user, run check_script on it and fix every error.
  The user reviews the script and runs it from the Scripts tab; you do not run it.
"""


def _entries(kind, instrument):
    """Functions-drawer entries of one *kind*, from the drawer's own builders."""
    from pystxmcontrol.gui.dashboard import script_library as lib
    if kind == "scripter":
        return lib.scripter_functions()
    if kind == "helpers":
        try:
            return lib.rotation_imaging_functions() + lib.rotation_orbit_functions()
        except ImportError as e:        # e.g. no scipy where the MCP server runs
            log.warning("rotation helpers unavailable: %s", e)
            return []
    if kind == "builtin_snippets":
        return lib.convenience_snippets()
    if kind == "user_snippets":
        folder = lib.snippets_dir({"gui": {"scripts_dir": instrument.scripts_dir}})
        return lib.user_snippets(folder) if folder and os.path.isdir(folder) else []
    raise ValueError(kind)


def _first_line(doc):
    return (doc or "").strip().split("\n\n")[0].replace("\n", " ")


def _scan_fields():
    lines = []
    for name, f in ScanModel.model_fields.items():
        ann = getattr(f.annotation, "__name__", None) or str(f.annotation)
        ann = ann.replace("typing.", "")
        lines.append(f"  {name}: {ann} = {f.default!r}")
    return "\n".join(lines)


def _instrument_text(instrument):
    if not (instrument.motors or instrument.scan_types or instrument.daqs):
        return ("INSTRUMENT\n  (configuration unavailable: call get_config, or connect "
                "to the server, then ask again)\n")
    lines = ["INSTRUMENT", "Scan types: " + (", ".join(instrument.scan_types) or "?"),
             "Detectors (daq_list / read_daq): " + (", ".join(instrument.daqs) or "?"),
             "Motors (move limits, unit):"]
    for name in instrument.motor_names:
        lo, hi = instrument.limits(name)
        m = instrument.motors.get(name)
        unit = m.get("unit", "") if isinstance(m, dict) else ""
        rng = f"[{lo}, {hi}]" if lo is not None or hi is not None else "[no limits]"
        flag = "  DO NOT MOVE" if name in FORBIDDEN_MOTORS else ""
        lines.append(f"  {name} {rng} {unit or ''}{flag}".rstrip())
    return "\n".join(lines) + "\n"


def scripting_guide(instrument: Instrument | None = None, section: str = "overview",
                    can_save: bool = True) -> str:
    """The reference an agent writes scripts from.

    :param section: "overview" (rules, scripter signatures, scan fields, instrument
        and an index of the rest), "scripter" (full method docs), "helpers" (rotation
        imaging/orbit functions), "snippets" (the user's and built-in snippets, with
        code), "examples" (complete example scripts), or "all".
    :param can_save: whether this surface has ``save_script``.  Without it the overview
        says how to hand a script over instead (an MCP client writes the file itself).
    """
    instrument = instrument or Instrument()
    section = (section or "overview").strip().lower()
    if section not in GUIDE_SECTIONS:
        raise ValueError(f"Unknown section {section!r}; choose from "
                         + ", ".join(GUIDE_SECTIONS))
    wanted = GUIDE_SECTIONS[:-1] if section == "all" else (section,)
    parts = []
    if "overview" in wanted:
        parts.append(_overview(instrument, can_save))
    if "scripter" in wanted:
        parts.append("SCRIPTER METHODS (full documentation)\n" + "\n\n".join(
            f"{e.signature}\n{_indent(e.doc)}" for e in _entries("scripter", instrument)))
    if "helpers" in wanted:
        parts.append(_helpers(instrument))
    if "snippets" in wanted:
        parts.append(_snippets(instrument))
    if "examples" in wanted:
        parts.append(_examples())
    return "\n\n".join(parts)


def _indent(text, prefix="    "):
    return "\n".join(prefix + ln if ln.strip() else ln for ln in (text or "").split("\n"))


def _delivery(instrument):
    where = (f"<scripts folder>/{_AGENT_SUBDIR}/ (on the instrument the scripts folder is "
             f"{instrument.scripts_dir})" if instrument.scripts_dir
             else f"<scripts folder>/{_AGENT_SUBDIR}/")
    return f"""\
HANDING THE SCRIPT TO THE USER (no save_script tool on this connection)
* Check the script with check_script and fix every error first.
* If you can write files and can reach the Scripts tab's folder, save the script as
  {where}<short_name>.py. That folder may be your working directory (the Docker
  deployment starts you in the mounted scripts folder): then write ./{_AGENT_SUBDIR}/<name>.py.
  The dashboard lists it under "Agent drafts". Start the file with a docstring saying
  what the script does and that the agent wrote it. Never overwrite the user's own
  scripts outside {_AGENT_SUBDIR}/.
* Otherwise give the user the complete checked script in a ```python block.
* Say what the script does, roughly how long it takes, and any check_script warnings.
  Never run the script yourself: the user reviews it and runs it from the Scripts tab.
"""


def _overview(instrument, can_save=True):
    from pystxmcontrol.gui.dashboard import script_library as lib
    scripter_lines = "\n".join(f"  {e.signature}\n      {_first_line(e.doc)}"
                               for e in _entries("scripter", instrument))
    helpers = [e for e in _entries("helpers", instrument) if e.title != "import"]
    snippets = (_entries("user_snippets", instrument)
                + _entries("builtin_snippets", instrument))
    examples = [os.path.basename(p) for p in lib.list_templates()]
    return "\n".join([
        _RULES,
        "SCRIPTER METHODS (section='scripter' for full docs)", scripter_lines, "",
        "update_scan FIELDS (field: type = default)", _scan_fields(), "",
        _instrument_text(instrument),
        "MORE (call again with section=...)",
        (f"  helpers:  {len(helpers)} rotation imaging/orbit analysis functions: "
         + ", ".join(e.title for e in helpers)) if helpers else
        "  helpers:  (rotation imaging/orbit helpers can't be loaded here: they need "
        "scipy; scripts can still use them on the instrument)",
        f"  snippets: {len(snippets)} reusable code blocks, the user's own first: "
        + ", ".join(e.title for e in snippets),
        "  examples: complete scripts: " + ", ".join(examples),
    ] + ([] if can_save else ["", _delivery(instrument)]))


def _helpers(instrument):
    out = ["ANALYSIS HELPERS (import them as the first entry of each group shows)"]
    group = None
    for e in _entries("helpers", instrument):
        if e.group != group:
            group = e.group
            out.append(f"\n## {group}")
        if e.title == "import":
            out.append(e.snippet)
            continue
        out.append(f"{e.signature}\n{_indent(e.doc)}\n    e.g. {e.snippet}")
    return "\n".join(out)


def _snippets(instrument):
    out = ["SNIPPETS (reuse the user's own where they fit: they encode local practice)"]
    for label, kind in (("The user's snippets", "user_snippets"),
                        ("Built-in snippets", "builtin_snippets")):
        entries = _entries(kind, instrument)
        out.append(f"\n## {label}" + ("" if entries else "\n(none)"))
        for e in entries:
            out.append(f"### {e.title}\n{e.doc}\n{_indent(e.snippet)}")
    return "\n".join(out)


def _examples():
    from pystxmcontrol.gui.dashboard import script_library as lib
    out = ["EXAMPLE SCRIPTS"]
    for path in lib.list_templates():
        with open(path, encoding="utf-8") as f:
            out.append(f"## {os.path.basename(path)}\n{f.read().rstrip()}")
    return "\n\n".join(out)


# ════════════════════════════════════════════════════════════════════════════
#  The checker
# ════════════════════════════════════════════════════════════════════════════
@dataclass
class Issue:
    line: int
    severity: str        # "error" or "warning"
    message: str

    def as_dict(self):
        return {"line": self.line, "severity": self.severity, "message": self.message}


@dataclass
class CheckResult:
    issues: list = field(default_factory=list)
    moves: int = 0           # move_motor calls seen
    scans: int = 0           # scan-method calls seen

    @property
    def errors(self):
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self):
        return [i for i in self.issues if i.severity == "warning"]

    @property
    def ok(self):
        return not self.errors

    def as_dict(self):
        return {"ok": self.ok,
                "errors": [i.as_dict() for i in self.errors],
                "warnings": [i.as_dict() for i in self.warnings],
                "move_motor_calls": self.moves, "scan_calls": self.scans}


class _Unknown(Exception):
    """A value the checker cannot work out without running the script."""


_BINOPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b,
           ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b}

_SCAN_METHODS = {"stxm_scan", "ptychography_scan", "multi_region_stxm_scan",
                 "multi_region_ptychography_scan"}
_NUMPY = {"numpy", "np"}


def _suggest(name, options):
    close = difflib.get_close_matches(name, list(options), n=1)
    return f" Did you mean {close[0]!r}?" if close else ""


class _Checker(ast.NodeVisitor):

    def __init__(self, instrument):
        self.inst = instrument
        self.result = CheckResult()
        self.scripter_names = set()        # variables holding a scripter
        self.scripter_ctor = {"scripter"}  # names the scripter class is bound to
        self.modules = {}                  # alias -> imported module (checked ones)
        self.numpy_names = set()
        self.unloadable = set()            # checked modules that failed to import
        self.env = [{}]                    # scopes: name -> value or _Choices
        self.methods = {n: f for n, f in vars(scripter_module.scripter).items()
                        if not n.startswith("_") and inspect.isfunction(f)}

    # ── reporting ──
    def error(self, node, msg):
        self.result.issues.append(Issue(getattr(node, "lineno", 0), "error", msg))

    def warn(self, node, msg):
        self.result.issues.append(Issue(getattr(node, "lineno", 0), "warning", msg))

    # ── values ──
    def lookup(self, name):
        for scope in reversed(self.env):
            if name in scope:
                if isinstance(scope[name], _Opaque):
                    raise _Unknown(name)
                return scope[name]
        raise _Unknown(name)

    def values(self, node):
        """Every value *node* may take (a list), or raise _Unknown."""
        if isinstance(node, ast.Name):
            v = self.lookup(node.id)
            return list(v.options) if isinstance(v, _Choices) else [v]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id in ("float", "int") and len(node.args) == 1:
            conv = float if node.func.id == "float" else int
            return [conv(v) for v in self.values(node.args[0])]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return [-v for v in self.values(node.operand)]
        if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
            left, right = self.values(node.left), self.values(node.right)
            if len(left) * len(right) > 10000:
                raise _Unknown("too many combinations")
            op = _BINOPS[type(node.op)]
            try:
                return [op(a, b) for a in left for b in right]
            except Exception:
                raise _Unknown("operator")
        return [self.value(node)]

    def value(self, node):
        """The single value of *node*, or raise _Unknown."""
        try:
            return ast.literal_eval(node)
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
            pass
        if isinstance(node, ast.Name):
            v = self.lookup(node.id)
            if isinstance(v, _Choices):
                raise _Unknown(node.id)
            return v
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -self.value(node.operand)
        if isinstance(node, ast.BinOp):
            op = _BINOPS.get(type(node.op))
            if op is None:
                raise _Unknown("operator")
            try:
                return op(self.value(node.left), self.value(node.right))
            except _Unknown:
                raise
            except Exception:
                raise _Unknown("operator")
        if isinstance(node, (ast.List, ast.Tuple)):
            return [self.value(e) for e in node.elts]
        if isinstance(node, ast.Call):
            return self.call_value(node)
        raise _Unknown(type(node).__name__)

    def call_value(self, node):
        func = node.func
        if node.keywords and not all(k.arg for k in node.keywords):
            raise _Unknown("**kwargs")
        args = [self.value(a) for a in node.args]
        kwargs = {k.arg: self.value(k.value) for k in node.keywords}
        if isinstance(func, ast.Name) and func.id in ("float", "int", "range", "list",
                                                       "tuple", "abs", "round"):
            fn = {"float": float, "int": int, "range": range, "list": list,
                  "tuple": tuple, "abs": abs, "round": round}[func.id]
            out = fn(*args, **kwargs)
            return list(out) if isinstance(out, range) else out
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) \
                and func.value.id in self.numpy_names \
                and func.attr in ("linspace", "arange", "array", "deg2rad", "rad2deg"):
            out = getattr(np, func.attr)(*args, **kwargs)
            if isinstance(out, np.ndarray):
                if out.size > 100000:
                    raise _Unknown("large array")
                return out.tolist()
            return out
        raise _Unknown("call")

    # ── scopes and bindings ──
    def bind(self, target, value):
        if isinstance(target, ast.Name):
            self.env[-1][target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            for t in target.elts:
                self.forget(t)

    def forget(self, target):
        for n in ast.walk(target):
            if isinstance(n, ast.Name):
                for scope in self.env:
                    scope.pop(n.id, None)

    # ── statements ──
    def visit_Import(self, node):
        for a in node.names:
            self.check_module(node, a.name)
            alias = a.asname or a.name.split(".")[0]
            if a.name == "numpy":
                self.numpy_names.add(alias)
            if a.name in CHECKED_MODULES and a.asname:
                m = self.load(node, a.name)
                if m is not None:
                    self.modules[a.asname] = m

    def visit_ImportFrom(self, node):
        mod = node.module or ""
        if node.level:
            return
        if not self.check_module(node, mod):
            return
        for a in node.names:
            alias = a.asname or a.name
            full = f"{mod}.{a.name}"
            if a.name == "*":
                if mod == scripter_module.__name__:
                    self.scripter_ctor.add("scripter")
                continue
            if mod == scripter_module.__name__:
                if not hasattr(scripter_module, a.name):
                    self.error(node, f"{mod} has no {a.name!r}."
                               + _suggest(a.name, dir(scripter_module)))
                elif a.name == "scripter":
                    self.scripter_ctor.add(alias)
            elif full in CHECKED_MODULES:
                m = self.load(node, full)
                if m is not None:
                    self.modules[alias] = m
            elif mod in CHECKED_MODULES:
                m = self.load(node, mod)
                if m is None:
                    self.check_name_in_module(node, mod, a.name)
                elif not hasattr(m, a.name):
                    self.error(node, f"{mod} has no {a.name!r}." + _suggest(a.name, dir(m)))
            elif mod.split(".")[0] == "pystxmcontrol":
                self.check_name_in_module(node, mod, a.name)

    def load(self, node, name):
        """Import checked module *name*, or None (with one warning) when it can't be
        imported here, e.g. without scipy where the MCP server runs.  Calls into it
        then go unchecked; the script may still run fine at the beamline."""
        try:
            return importlib.import_module(name)
        except Exception as e:
            if name not in self.unloadable:
                self.unloadable.add(name)
                self.warn(node, f"Calls into {name} are not checked: it can't be "
                                f"imported where this check runs ({e}).")
            return None

    def check_name_in_module(self, node, mod, name):
        """Error if pystxmcontrol module *mod* neither defines *name* nor has it as a
        submodule.  Read from the source rather than imported, since importing some
        modules pulls in Qt or hardware drivers."""
        try:
            if importlib.util.find_spec(f"{mod}.{name}") is not None:
                return
        except (ImportError, ValueError):
            pass
        defined = _module_names(mod)
        if defined is not None and name not in defined:
            subs = _submodules(mod)
            self.error(node, f"{mod} has no {name!r}."
                       + _suggest(name, sorted(defined | set(subs))))

    def check_module(self, node, name):
        if not name:
            return False
        try:
            found = importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            found = False
        if not found:
            parent = name.rpartition(".")[0]
            hint = ""
            if parent:
                try:
                    if importlib.util.find_spec(parent) is not None:
                        import pkgutil
                        subs = [m.name for m in pkgutil.iter_modules(
                            importlib.import_module(parent).__path__)]
                        hint = _suggest(name.rpartition(".")[2], subs)
                except Exception:
                    pass
            self.error(node, f"Module {name!r} cannot be imported.{hint}")
        return found

    def visit_Assign(self, node):
        self.visit(node.value)
        if self.is_scripter_ctor(node.value):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    self.scripter_names.add(t.id)
            return
        try:
            v = self.value(node.value)
        except _Unknown:
            for t in node.targets:
                self.forget(t)
            return
        for t in node.targets:
            self.bind(t, v)

    def visit_AugAssign(self, node):
        self.generic_visit(node)
        self.forget(node.target)

    def visit_For(self, node):
        self.visit(node.iter)
        try:
            options = list(self.value(node.iter))
        except (_Unknown, TypeError):
            options = None
        self.env.append({})
        if options is not None and isinstance(node.target, ast.Name):
            self.env[-1][node.target.id] = _Choices(options)
        else:
            self.forget(node.target)
        for stmt in node.body:
            self.visit(stmt)
        self.env.pop()
        self.forget(node.target)
        for stmt in node.orelse:
            self.visit(stmt)

    def visit_While(self, node):
        self.env.append({})
        self.generic_visit(node)
        self.env.pop()

    def visit_FunctionDef(self, node):
        self.env.append({})
        for a in node.args.args + node.args.kwonlyargs:
            self.env[-1][a.arg] = _Opaque()
        for stmt in node.body:
            self.visit(stmt)
        self.env.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def is_scripter_ctor(self, node):
        return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in self.scripter_ctor)

    # ── calls ──
    def visit_Call(self, node):
        self.generic_visit(node)
        func = node.func
        if not (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)):
            return
        owner, name = func.value.id, func.attr
        if owner in self.scripter_names:
            self.check_scripter_call(node, name)
        elif owner in self.modules:
            self.check_module_call(node, self.modules[owner], owner, name)

    def visit_Attribute(self, node):
        self.generic_visit(node)
        if (isinstance(node.value, ast.Name) and node.value.id in self.scripter_names
                and node.attr not in self.methods and node.attr not in _SCRIPTER_ATTRS):
            self.error(node, f"{node.value.id}.{node.attr} does not exist."
                       + _suggest(node.attr, list(self.methods) + list(_SCRIPTER_ATTRS)))

    def bind_args(self, node, func, label, skip_self):
        sig = inspect.signature(func)
        if skip_self:
            sig = sig.replace(parameters=list(sig.parameters.values())[1:])
        if any(isinstance(a, ast.Starred) for a in node.args) \
                or any(k.arg is None for k in node.keywords):
            return None
        try:
            return sig.bind(*node.args, **{k.arg: k.value for k in node.keywords})
        except TypeError as e:
            hint = ""
            if label.endswith("_scan") and node.args and label != "update_scan":
                hint = (" Scan methods take no scan definition: set it with "
                        "update_scan(...) first (S.stxm_scan(meta) is the old API).")
            self.error(node, f"{label}{sig}: {e}.{hint}")
            return None

    def check_scripter_call(self, node, name):
        func = self.methods.get(name)
        if func is None:
            return  # reported by visit_Attribute
        owner = node.func.value.id
        if name == "update_scan":
            self.check_update_scan(node)
            return
        bound = self.bind_args(node, func, f"{owner}.{name}", skip_self=True)
        if name in _SCAN_METHODS:
            self.result.scans += 1
        if bound is None:
            return
        args = bound.arguments
        if name == "move_motor":
            self.result.moves += 1
            self.check_motor_move(node, args.get("axis"), args.get("pos"))
        elif name == "get_motor_position":
            self.check_name(node, args.get("motor"), self.inst.motor_names, "motor")
        elif name == "read_daq":
            self.check_name(node, args.get("daq"), self.inst.daqs, "detector")
        elif name == "send":
            self.warn(node, f"{owner}.send sends a raw server command; it is not checked.")

    def check_name(self, node, arg, known, kind):
        if arg is None or not known:
            return None
        try:
            names = self.values(arg)
        except _Unknown:
            return None
        for n in names:
            if isinstance(n, str) and n not in known:
                self.error(node, f"Unknown {kind} {n!r}." + _suggest(n, known)
                           + f" Available: {', '.join(known)}.")
        return names

    def check_motor_move(self, node, axis, pos):
        if axis is None:
            return
        try:
            motors = self.values(axis)
        except _Unknown:
            return
        for m in motors:
            if m in FORBIDDEN_MOTORS:
                self.error(node, FORBIDDEN_MOTORS[m])
        if self.inst.motors:
            self.check_name(node, axis, self.inst.motor_names, "motor")
        if pos is None:
            return
        try:
            targets = self.values(pos)
        except _Unknown:
            return
        for m in motors:
            lo, hi = self.inst.limits(m)
            for t in targets:
                if not isinstance(t, (int, float)) or isinstance(t, bool):
                    continue
                if (lo is not None and t < lo) or (hi is not None and t > hi):
                    self.error(node, f"{m} target {t:g} is outside its limits "
                               f"[{lo}, {hi}].")

    def check_update_scan(self, node):
        if node.args:
            self.error(node, "update_scan takes keyword arguments only, e.g. "
                             "S.update_scan(dwell=1.0).")
        fields = ScanModel.model_fields
        literal = {}
        for k in node.keywords:
            if k.arg is None:
                continue
            if k.arg not in fields:
                self.error(node, f"update_scan has no field {k.arg!r}."
                           + _suggest(k.arg, fields))
                continue
            try:
                literal[k.arg] = self.value(k.value)
            except _Unknown:
                pass
        if not literal:
            return
        try:
            ScanModel(**literal)
        except Exception as e:
            self.error(node, f"update_scan values are invalid: {_pydantic_brief(e)}")
        st = literal.get("scan_type")
        if isinstance(st, str) and self.inst.scan_types and st not in self.inst.scan_types:
            self.error(node, f"Unknown scan_type {st!r}." + _suggest(st, self.inst.scan_types)
                       + f" Available: {', '.join(self.inst.scan_types)}.")
        for axis in ("x_motor", "y_motor", "z_motor"):
            m = literal.get(axis)
            if isinstance(m, str) and m and self.inst.motors \
                    and m not in self.inst.motor_names:
                self.error(node, f"Unknown {axis} {m!r}." + _suggest(m, self.inst.motor_names))
        daqs = literal.get("daq_list")
        if isinstance(daqs, (list, tuple)) and self.inst.daqs:
            for d in daqs:
                if d not in self.inst.daqs:
                    self.error(node, f"Unknown detector {d!r} in daq_list."
                               + _suggest(str(d), self.inst.daqs))

    def check_module_call(self, node, module, owner, name):
        func = getattr(module, name, None)
        if func is None:
            public = [n for n in dir(module) if not n.startswith("_")]
            self.error(node, f"{owner}.{name} does not exist." + _suggest(name, public))
            return
        if inspect.isfunction(func):
            self.bind_args(node, func, f"{owner}.{name}", skip_self=False)


class _Choices:
    """The values a loop variable takes."""

    def __init__(self, options):
        self.options = options


class _Opaque:
    """A function parameter: shadows outer bindings, has no known value."""


def _module_names(mod):
    """Top-level names *mod*'s source defines, or None when it can't be read."""
    try:
        spec = importlib.util.find_spec(mod)
        if spec is None or not spec.origin or not spec.origin.endswith(".py"):
            return None
        with open(spec.origin, encoding="utf-8") as f:
            tree = ast.parse(f.read())
    except Exception:
        return None
    names = set()
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(n.name)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            if any(a.name == "*" for a in n.names):
                return None          # star import: can't know what it defines
            names.update((a.asname or a.name).split(".")[0] for a in n.names)
        else:
            for t in ast.walk(n):
                if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store):
                    names.add(t.id)
    return names


def _submodules(mod):
    try:
        import pkgutil
        spec = importlib.util.find_spec(mod)
        return [m.name for m in pkgutil.iter_modules(spec.submodule_search_locations or [])]
    except Exception:
        return []


def _pydantic_brief(e):
    errors = getattr(e, "errors", None)
    if callable(errors):
        try:
            return "; ".join(f"{'.'.join(str(p) for p in err.get('loc', ()))}: "
                             f"{err.get('msg')}" for err in errors())
        except Exception:
            pass
    return str(e).split("\n")[0]


def check_script(code: str, instrument: Instrument | None = None) -> CheckResult:
    """Check *code* without running it.  See the module docstring for what is checked."""
    instrument = instrument or Instrument()
    result = CheckResult()
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        result.issues.append(Issue(e.lineno or 1, "error",
                                   f"SyntaxError: {e.msg} (column {e.offset or 1})."))
        return result
    checker = _Checker(instrument)
    checker.visit(tree)
    result = checker.result
    if not checker.scripter_names and _mentions(tree, {"S", "s"}):
        result.issues.append(Issue(1, "warning",
            "The script uses S but never creates it, so nothing on it is checked: add "
            "'from pystxmcontrol.controller.scripter import scripter' and 'S = scripter()'."))
    result.issues.sort(key=lambda i: (i.line, i.severity != "error"))
    return result


def _mentions(tree, names):
    return any(isinstance(n, ast.Name) and n.id in names for n in ast.walk(tree))


def draft_text(code: str, description: str = "", when: str = "") -> str:
    """The file text for an agent-written script: *code*, headed by a docstring that
    holds *description* and says the agent wrote it, unless *code* has its own
    docstring (then a one-line comment says so instead)."""
    code = code.replace("\r\n", "\n").strip("\n") + "\n"
    stamp = f"Written by the agent{' on ' + when if when else ''}; review before running."
    try:
        has_doc = ast.get_docstring(ast.parse(code)) is not None
    except SyntaxError:
        has_doc = False
    if has_doc:
        return f"# {stamp}\n{code}"
    description = (description or "").strip().replace('"""', "'''")
    body = f"{description}\n\n{stamp}" if description else stamp
    return f'"""{body}\n"""\n{code}'


def save_draft(folder: str, name: str, code: str, description: str = "",
               overwrite: bool = False, when: str = "") -> str:
    """Write an agent-written script into *folder* and return its path.

    The file name comes from *name* (letters, digits, ``-`` and ``_``; ``.py`` added).
    Raises FileExistsError when the file exists and *overwrite* is False, and
    ValueError for an unusable name.
    """
    from pystxmcontrol.gui.dashboard.script_library import snippet_filename
    stem = name[:-3] if name.lower().endswith(".py") else name
    filename = snippet_filename(stem)
    if not filename:
        raise ValueError(f"{name!r} can't be used as a file name: use letters, digits, "
                         "'-' or '_'.")
    path = os.path.join(folder, filename)
    if os.path.exists(path) and not overwrite:
        raise FileExistsError(path)
    os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(draft_text(code, description, when))
    os.replace(tmp, path)       # the Scripts tab's folder watcher never sees half a file
    return path


def format_check(result: CheckResult) -> str:
    """A short human-readable report of *result*."""
    head = ("OK: no errors." if result.ok
            else f"{len(result.errors)} error(s): fix them before giving the script to the user.")
    lines = [head + f" ({result.scans} scan call(s), {result.moves} move_motor call(s))"]
    for i in result.issues:
        lines.append(f"  line {i.line}: {i.severity}: {i.message}")
    return "\n".join(lines)
