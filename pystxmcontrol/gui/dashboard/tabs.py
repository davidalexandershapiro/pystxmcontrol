"""Which top-level tabs the dashboard main window shows, and in what order.

The list comes from ``main.json``::

    "gui": {
        "tabs": [
            "acquisition", "browser", "analysis", "agent", "scripts",
            {"label": "Tomo", "class": "mypackage.tomo_app:TomoApp"}
        ]
    }

Each entry is either

* a **built-in key** (``acquisition``, ``browser``, ``analysis``, ``agent``,
  ``scripts``; case ignored): one of the apps the window knows how to wire to
  its other views, or
* a **custom tab**, ``{"label": ..., "class": "module.path:ClassName"}`` with an
  optional ``"key"`` (default: the label, lower-cased).  The class is a
  ``QWidget`` built as ``ClassName(controller=..., logbook_model=..., parent=...)``,
  the signature the built-in apps share.  If it has ``set_controller(controller)``
  it is called when the window goes live after starting in placeholder mode;
  otherwise a ``controller`` attribute, if present, is assigned.

Acquisition is always shown, and always first: the rest of the window is built
around it.  A missing or empty list gives the default five tabs.  Bad entries
(unknown keys, duplicates, a custom tab without a label or class) are skipped
with a warning rather than stopping the window from opening.
"""

import importlib
from dataclasses import dataclass

# key -> tab label, in the default order.
BUILTIN_TABS = {
    "acquisition": "Acquisition",
    "browser": "Browser",
    "analysis": "Analysis",
    "agent": "Agent",
    "scripts": "Scripts",
}
DEFAULT_TABS = tuple(BUILTIN_TABS)


@dataclass(frozen=True)
class TabSpec:
    key: str
    label: str
    class_path: str = None      # None for a built-in tab

    @property
    def builtin(self):
        return self.class_path is None


def resolve_tabs(entries, warn=print):
    """Turn the configured ``tabs`` list into ``TabSpec`` s (see the module docstring).

    ``entries`` is the raw JSON value (``None`` when not configured).  Problems
    are reported through ``warn`` and the offending entry skipped.
    """
    if entries is None:
        entries = DEFAULT_TABS
    elif not isinstance(entries, (list, tuple)):
        warn(f"[dashboard] gui.tabs must be a list, got {type(entries).__name__}; "
             "using the default tabs")
        entries = DEFAULT_TABS
    elif not entries:
        entries = DEFAULT_TABS

    specs, seen = [], set()
    for entry in entries:
        spec = _parse_entry(entry, warn)
        if spec is None:
            continue
        if spec.key in seen:
            warn(f"[dashboard] duplicate tab {spec.key!r} skipped")
            continue
        seen.add(spec.key)
        specs.append(spec)

    acquisition = TabSpec("acquisition", BUILTIN_TABS["acquisition"])
    specs = [s for s in specs if s.key != "acquisition"]
    return [acquisition] + specs


def _parse_entry(entry, warn):
    if isinstance(entry, str):
        key = entry.strip().lower()
        if key not in BUILTIN_TABS:
            warn(f"[dashboard] unknown tab {entry!r} skipped "
                 f"(built-in tabs: {', '.join(BUILTIN_TABS)})")
            return None
        return TabSpec(key, BUILTIN_TABS[key])
    if isinstance(entry, dict):
        label = str(entry.get("label") or "").strip()
        class_path = str(entry.get("class") or "").strip()
        if not label or not class_path:
            warn(f"[dashboard] custom tab {entry!r} needs both \"label\" and "
                 "\"class\"; skipped")
            return None
        if ":" not in class_path:
            warn(f"[dashboard] custom tab class {class_path!r} must be "
                 "\"module.path:ClassName\"; skipped")
            return None
        key = str(entry.get("key") or label).strip().lower()
        if key in BUILTIN_TABS:
            warn(f"[dashboard] custom tab key {key!r} clashes with a built-in tab; "
                 "skipped (set a different \"key\")")
            return None
        return TabSpec(key, label, class_path)
    warn(f"[dashboard] tab entry {entry!r} is neither a key nor an object; skipped")
    return None


def load_class(class_path):
    """Import ``"module.path:ClassName"`` and return the class."""
    module_name, _, attr = class_path.partition(":")
    obj = importlib.import_module(module_name)
    for part in attr.split("."):
        obj = getattr(obj, part)
    return obj
