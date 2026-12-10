"""Writing scripts for the user: a reference to write from, and a checker.

A mixin: ToolSet composes this with the other domains, so `self` is the whole ToolSet.

The agent writes ``scripter`` scripts; the user reviews them and runs them from the
dashboard's Scripts tab.  Neither tool runs anything or touches the instrument, so
both are offered on every surface, read-only MCP included.  The logic is in
``controller.script_authoring``.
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
            return sa.scripting_guide(self._script_instrument(), section)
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
