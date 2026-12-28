"""Writing scripts for the user: a reference to write from, and a checker.

A mixin: ToolSet composes this with the other domains, so `self` is the whole ToolSet.

The agent writes ``scripter`` scripts; the user reviews them and runs them from the
dashboard's Scripts tab.  No tool here runs anything or touches the instrument.  The
guide and the checker are offered on every surface, read-only MCP included;
``save_script`` needs a script sink (the GUI's Scripts tab), so an MCP client saves
files with its own tools instead.  The logic is in ``controller.script_authoring``.
"""

import json
import logging

from pystxmcontrol.controller import script_authoring as sa
from pystxmcontrol.controller.tool_registry import tool

log = logging.getLogger(__name__)


class ScriptTools:
    """Script authoring: the scripting guide and the script checker."""

    def _script_instrument(self) -> sa.Instrument:
        """What this session knows about the instrument, fetching the config if needed."""
        if not self._motors or not self._scans_config:
            try:
                self.get_config()
            except Exception as e:                       # the guide still works without
                log.warning("[ScriptTools] could not fetch the config: %s", e)
        daqs = getattr(self._client, "daqConfig", None) or {}
        main_cfg = getattr(self._client, "main_config", None) or {}
        scripts_dir = (main_cfg.get("gui") or {}).get("scripts_dir")
        if not scripts_dir:
            try:
                from pystxmcontrol.gui.dashboard.scan_files import runtime_main_config
                scripts_dir = (runtime_main_config().get("gui") or {}).get("scripts_dir")
            except Exception:
                scripts_dir = None
        if scripts_dir:
            from pystxmcontrol.gui.dashboard.script_library import scripts_dir as resolve
            scripts_dir = resolve({"gui": {"scripts_dir": scripts_dir}})
        return sa.Instrument(
            motors=dict(self._motors or {}),
            scan_types=list((self._scans_config or {}).keys()),
            daqs=[d for d in daqs if d != "status"] if isinstance(daqs, dict) else list(daqs),
            scripts_dir=scripts_dir or None)

    @tool()
    def get_scripting_guide(self, section: str = "overview") -> str:
        """Reference for writing a Python script the user will run from the dashboard's
        Scripts tab (scripter API). Call this before writing a script, when the user asks
        for a script, a macro, or a repeatable/unattended acquisition (tilt series,
        energy or polarization loops, overnight runs) rather than a scan right now.

        The overview gives the rules, every scripter method's signature, the
        update_scan fields, and this instrument's motors (with move limits), scan
        types and detectors. Other sections give detail on demand.

        Args:
            section: "overview" (start here), "scripter" (full method docs),
                "helpers" (rotation imaging/orbit analysis functions), "snippets" (the
                user's own and built-in code snippets, with code: reuse the user's
                where they fit), "examples" (complete example scripts), or "all".
        """
        try:
            return sa.scripting_guide(self._script_instrument(), section,
                                      can_save="scripts" in self.capabilities())
        except ValueError as e:
            return f"Error: {e}"

    @tool()
    def check_script(self, code: str) -> str:
        """Check a scripter script WITHOUT running it, against this instrument's config.

        Reports syntax errors; scripter methods and analysis-helper functions that don't
        exist or get the wrong arguments; unknown update_scan fields and invalid values;
        motor, scan type and detector names the instrument lacks; moves of forbidden
        motors; and motor targets outside the software limits, following values through
        simple assignments and for-loops over literals, range, np.linspace and
        np.arange. Values computed any other way are not checked.

        Always run this on a script before giving it to the user, fix every error and
        check again. Mention any warnings to the user. Returns JSON: ok, errors and
        warnings (each with line and message), and counts of scan and move calls.

        Args:
            code: the complete script source.
        """
        result = sa.check_script(code, self._script_instrument())
        return json.dumps(result.as_dict(), indent=2)

    @tool(requires=("scripts",))
    def save_script(self, name: str, code: str, description: str = "",
                    overwrite: bool = False) -> str:
        """Save a script you wrote into the user's Scripts tab, under "Agent drafts", and
        open it in the tab's editor for the user to review and run. You cannot run it.

        The script is checked first (as check_script does) and NOT saved if it has
        errors: fix them and call again. To revise a draft you saved earlier, call again
        with the same name and overwrite=True. After saving, tell the user the draft is
        in the Scripts tab, what it does, and any warnings.

        Args:
            name: short file name for the script, e.g. "CoarseR_tilt_series" (letters,
                digits, '-', '_'; ".py" is added).
            code: the complete script source.
            description: one or two sentences saying what the script does, shown at the
                top of the file and to the user.
            overwrite: replace an existing draft of the same name (only for revising
                your own draft).
        """
        folder = self._script_sink.folder()
        if not folder:
            return ("Error: no scripts folder is configured, so the script can't be saved. "
                    "Give the user the script in your reply instead, and tell them that "
                    'setting "scripts_dir" in the "gui" section of main.json lets you save '
                    "scripts straight into the Scripts tab.")
        result = sa.check_script(code, self._script_instrument())
        if not result.ok:
            return ("NOT SAVED: the script has errors. Fix them and call save_script again.\n"
                    + json.dumps(result.as_dict(), indent=2))
        import time
        try:
            path = sa.save_draft(folder, name, code, description, overwrite=overwrite,
                                 when=time.strftime("%Y-%m-%d %H:%M"))
        except FileExistsError as e:
            return (f"NOT SAVED: a draft named {name!r} already exists ({e}). Pick another "
                    "name, or pass overwrite=True if you are revising your own draft.")
        except (ValueError, OSError) as e:
            return f"NOT SAVED: {e}"
        try:
            self._script_sink.saved(path, description)
        except Exception as e:                 # the file is saved either way
            log.warning("[ScriptTools] script sink failed for %s: %s", path, e)
        return json.dumps({"saved": path, "warnings": [w.as_dict() for w in result.warnings],
                           "scan_calls": result.scans, "move_motor_calls": result.moves},
                          indent=2)
