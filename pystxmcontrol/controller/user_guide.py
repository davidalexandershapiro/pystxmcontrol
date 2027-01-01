"""The dashboard's user guide, as something the agents can look things up in.

The guide is Markdown in ``pystxmcontrol/user_guide/``, one or more ``.md`` files, so the
text people read and the text the agent answers from are the same file.  It is split at its
"##" headings; :meth:`UserGuide.search` finds the sections that fit a question.

The task agent and the MCP server read it through the ``read_user_guide`` tool.  The
dashboard also shows a section directly, without any language model, when the agent is
switched off or has no API key.

Facts about one instrument (who to call, usual dwell times) do not belong in the packaged
guide.  They go in the server's ``main.json``, which every dashboard receives::

    "task_agent": {"help_notes": ["Ask the scientist on shift first; the number is on the hutch door."]}
"""

import math
import re
from dataclasses import dataclass
from pathlib import Path

GUIDE_DIR = Path(__file__).resolve().parents[1] / "user_guide"

NOTES_TITLE = "Notes for this instrument"

_HEADING = re.compile(r"^##?\s+(.+?)\s*#*$")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\(#[^)]*\)")
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_WORD = re.compile(r"[a-z0-9]+")

# Words that appear in most questions and say nothing about the subject.
_STOP = frozenset("""
a about all am an and any are as at be been but by can could did do does doing for from
get had has have how i if in into is it its just me my need no not of on one or our please
should so some tell than that the their them then there these they thing this to up use
used using want was we were what when where which who why will with would you your
mean means work works explain show
""".split())

# The same thing under the names people use for it.
_SYNONYMS = {
    "blurry": "focus", "blurred": "focus", "fuzzy": "focus", "sharp": "focus",
    "unfocused": "focus", "abort": "cancel", "grey": "greyed", "gray": "greyed",
    "grayed": "greyed", "disabled": "greyed", "picture": "image", "photo": "image",
    "beam": "signal", "ray": "signal", "rays": "signal", "file": "data", "files": "data",
    "count": "signal", "counts": "signal", "stage": "motor",
    "spectra": "spectrum", "colour": "contrast", "color": "contrast",
    "brightness": "contrast",
}


def _terms(text: str) -> list[str]:
    out = []
    for word in _WORD.findall(text.lower()):
        if word in _STOP:
            continue
        word = _SYNONYMS.get(word, word)
        for ending in ("ing", "es", "ed", "s"):
            if word.endswith(ending) and len(word) - len(ending) >= 3:
                word = word[:-len(ending)]
                break
        if len(word) > 3 and word[-1] == word[-2]:      # "scann(ing)", "mapp(ed)"
            word = word[:-1]
        out.append(word.rstrip("e") if len(word) > 3 else word)
    return out


@dataclass(frozen=True)
class Section:
    title: str
    body: str

    def text(self) -> str:
        return f"## {self.title}\n\n{self.body}".strip()


class UserGuide:
    """The guide's sections, in reading order."""

    def __init__(self, sections: list[Section]):
        self.sections = sections
        self._title_terms = [set(_terms(s.title)) for s in sections]
        self._body_terms = [_terms(s.body) for s in sections]
        n = len(sections)
        containing: dict[str, int] = {}
        for title, body in zip(self._title_terms, self._body_terms):
            for term in title | set(body):
                containing[term] = containing.get(term, 0) + 1
        # A word that is in every section ("scan") hardly counts; one the guide never uses
        # counts as much as its rarest.
        self._weight = {t: math.log((n + 1) / c) for t, c in containing.items()}
        self._unknown = math.log(n + 1)

    def titles(self) -> list[str]:
        return [s.title for s in self.sections]

    def search(self, query: str, limit: int = 3, min_share: float = 0.0) -> list[Section]:
        """The sections that fit *query*, best first; empty when none does.

        A section title, in full, gets that section alone.  Otherwise sections are ranked
        by the words they share with the query, rare words and words in the title counting
        for more, and any far behind the best one are left out.  With *min_share*, so are
        those holding less than that share of what the query's words are worth.
        """
        wanted = query.strip().lower()
        for section in self.sections:
            if section.title.lower() == wanted:
                return [section]
        terms = set(_terms(query))
        total = sum(self._weight.get(t, self._unknown) for t in terms)
        scored = []
        for i, section in enumerate(self.sections):
            score = share = 0.0
            for term in terms:
                weight = self._weight.get(term, 0.0)
                if term in self._title_terms[i]:
                    score += 3 * weight
                count = self._body_terms[i].count(term)
                if count:
                    score += weight * (1 + math.log(count))
                if count or term in self._title_terms[i]:
                    share += weight
            if score > 0 and share >= min_share * total:
                scored.append((score, -i, section))
        scored.sort(reverse=True)
        return [s for score, _, s in scored[:limit] if score >= 0.4 * scored[0][0]]


def _split(markdown: str) -> list[Section]:
    """The sections of one file: one for each "##" heading, with any smaller headings in its
    text, so that a section is a whole job.  Text under the file's own title is one too.

    Pictures are left out and links within the guide become plain words, since neither works
    in a reply."""
    text = _LINK.sub(r"\1", _IMAGE.sub("", _COMMENT.sub("", markdown)))
    sections, title, lines = [], "", []

    def close():
        body = "\n".join(lines).strip()
        if body and title:
            sections.append(Section(title, body))
        lines.clear()

    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        heading = None if fenced else _HEADING.match(line)
        if heading:
            close()
            title = heading.group(1)
        else:
            lines.append(line)
    close()
    return sections


def load_user_guide(notes=None, folder=None) -> UserGuide:
    """The packaged guide, with this instrument's *notes* (a string or list of them) last."""
    sections = []
    for path in sorted(Path(folder or GUIDE_DIR).glob("*.md")):
        sections += _split(path.read_text(encoding="utf-8"))
    if isinstance(notes, str):
        notes = [notes]
    notes = [str(n).strip() for n in notes or [] if str(n).strip()]
    if notes:
        sections.append(Section(NOTES_TITLE, "\n".join(f"- {n}" for n in notes)))
    return UserGuide(sections)


def help_notes(main_config: dict | None):
    """The instrument's ``task_agent.help_notes`` from the server's configuration."""
    return ((main_config or {}).get("task_agent") or {}).get("help_notes")


def guide_reply(question: str, guide: UserGuide, reason: str) -> str:
    """An answer without a language model: the best-fitting section, word for word.

    *reason* says why there is no agent, as a full sentence, so that nobody takes a passage
    of the guide for an answer written for them.
    """
    found = guide.search(question, limit=1, min_share=0.5)
    if not found:
        return (f"{reason} I also found nothing in the user guide that fits your question. "
                "Please ask beamline staff.\n\nThe guide covers: "
                + ", ".join(guide.titles()) + ".")
    return (f"{reason} This is the part of the user guide that fits your question best:\n\n"
            f"**{found[0].title}**\n\n{found[0].body}")
