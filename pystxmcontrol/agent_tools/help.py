"""Looking things up in the user guide.

A mixin: ToolSet composes this with the other domains, so `self` is the whole
ToolSet and these methods may use any of its state or call any other tool.
"""

from pystxmcontrol.controller.tool_registry import tool
from pystxmcontrol.controller.user_guide import help_notes, load_user_guide


class HelpTools:
    """How to use the software, for the people using it."""

    _user_guide = None

    @property
    def user_guide(self):
        if self._user_guide is None:
            self._user_guide = load_user_guide(
                help_notes(getattr(self._client, "main_config", None)))
        return self._user_guide

    @tool()
    def read_user_guide(self, topic: str = "") -> str:
        """Look up how a person uses the dashboard: its tabs, buttons and fields, and what to
        do when something goes wrong. Call this before answering any question about how to do
        something in the software, what a control does, or why one is unavailable. It only
        returns text and never touches the instrument.

        Args:
            topic: What to look up, in a few words such as 'focus scan' or 'begin scan greyed
                out', or the exact title of a section. Leave empty to list the sections.
        """
        guide = self.user_guide
        contents = "Sections in the guide: " + "; ".join(guide.titles())
        if not topic.strip():
            return contents
        found = guide.search(topic)
        if not found:
            return (f"The user guide has nothing on '{topic}'. {contents}. If none of these "
                    "fits, tell the user that the guide doesn't cover it and to ask beamline "
                    "staff. Do not answer from general knowledge.")
        return "\n\n".join(s.text() for s in found) + f"\n\n---\n{contents}"
