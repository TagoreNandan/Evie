"""
DECISIONS.md #75b: a phrase matched against the front app's menu commands (the live vocabulary read by #75a).

Pure and deterministic; no model, no app names (CLAUDE.md rule 1). Menu titles are screen text: data to compare with,
never instructions (rule 5). The result is a kind and indexes into Observation.menu_targets:
  exact      the phrase (fillers dropped) is a command's title          -> acted on at tier 1; the gate decides risk
  all-words  every content word of a title of >= 2 words is in the phrase -> proposed ("Did you mean ...?")
  overlap    the best title shares >= half the non-verb words            -> proposed
  ambiguous  2-3 equally good titles                                     -> asked, nothing runs
  toggle     "show X" when the menu has "Hide X" (and the reverse)        -> nothing to do
  none       no command matched
"""
import re
from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

# Menus that list the user's own things (visited pages, bookmarks, recent files): only items with a keyboard shortcut
# there are commands ("Show All History"); the rest are never matched. Generic menu titles, not app names.
PERSONAL_MENUS = frozenset({"history", "bookmarks", "open recent", "recent items", "recent folders", "recent",
                            "services", "favorites", "favourites"})
FILLERS = (r"^(?:could|can|would|will) you\s+", r"^please\s+", r",?\s+please$", r"^(?:just|now)\s+",
           r"^show me\s+(?=\w)", r"^take me to\s+")
STOP = frozenset("a an the my me this that these those it its to of on in for at with and some bit more please "
                 "now just here there your our".split())
VERBS = frozenset("show make turn go get put set do take let see".split())       # never the matching word on their own
TOGGLES = (("show", "hide"), ("hide", "show"), ("turn on", "turn off"), ("turn off", "turn on"))
OVERLAP_FLOOR = 0.5
MAX_ASKED = 3


@dataclass(frozen=True)
class MenuMatch:
    kind: str                         # exact | all-words | overlap | ambiguous | toggle | none
    indices: Tuple[int, ...] = ()


def _plain(text: str) -> str:
    text = (text or "").replace("…", " ").replace("...", " ").replace("’", "'").lower()
    return re.sub(r"\s+", " ", re.sub(r"[.!?,;:]+(\s|$)", r"\1", text)).strip()


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def words(text: str) -> Tuple[str, ...]:
    return tuple(_stem(w) for w in re.findall(r"[a-z0-9']+", _plain(text)) if w not in STOP)


def phrase_core(phrase: str) -> str:
    p = _plain(phrase)
    for f in FILLERS:
        p = re.sub(f, "", p).strip()
    return p


def _commands(targets) -> Sequence:
    """Enabled menu commands: not a submenu, not a personal list item (unless it has a shortcut)."""
    out = []
    for t in targets:
        if t.enabled is False or t.container_type == "AXMenu" or not t.label or not t.menu_path:
            continue
        if any(_plain(p) in PERSONAL_MENUS for p in t.menu_path[:-1]) and not t.shortcut:
            continue
        out.append(t)
    return out


def _pick(kind: str, ranked) -> MenuMatch:
    if len(ranked) == 1:
        return MenuMatch(kind, (ranked[0].index,))
    if 1 < len(ranked) <= MAX_ASKED:
        return MenuMatch("ambiguous", tuple(t.index for t in ranked))
    return MenuMatch("none")


def match_menu(phrase: str, targets: Sequence, *, exact_only: bool = False) -> MenuMatch:
    core = phrase_core(phrase)
    commands = _commands(targets)
    if not core or not commands:
        return MenuMatch("none")
    exact = [t for t in commands if _plain(t.label) == core]
    if exact or exact_only:
        return _pick("exact", exact) if exact else MenuMatch("none")

    said = set(words(core))
    for verb, opposite in TOGGLES:                     # "show the path bar" while the menu offers "Hide Path Bar"
        if core.startswith(verb + " "):
            rest = set(words(core[len(verb):]))
            same = [t for t in commands if _plain(t.label).startswith(verb + " ")
                    and set(words(_plain(t.label)[len(verb):])) == rest]
            other = [t for t in commands if _plain(t.label).startswith(opposite + " ")
                     and set(words(_plain(t.label)[len(opposite):])) == rest]
            if rest and other and not same:
                return MenuMatch("toggle", (other[0].index,))

    full = [t for t in commands if len(words(t.label)) >= 2 and set(words(t.label)) <= said]
    if full:
        best = max(len(words(t.label)) for t in full)
        return _pick("all-words", [t for t in full if len(words(t.label)) == best])

    scored = []
    for t in commands:
        title = set(words(t.label)) - VERBS                  # scored on non-verb words: "make" alone is no match
        shared = title & (said - VERBS)
        score = len(shared) / len(title | (said - VERBS)) if shared else 0.0
        if shared and (len(title) > 1 or score == 1.0):     # a one-word title must be all the phrase says ("bold")
            scored.append((score, t))
    if not scored:
        return MenuMatch("none")
    top = max(s for s, _ in scored)
    if top < OVERLAP_FLOOR:
        return MenuMatch("none")
    return _pick("overlap", [t for s, t in scored if s == top])


def display(target) -> str:
    """How a menu command is spoken: "View › Show Path Bar"."""
    return " › ".join(target.menu_path)


def find_by_path(targets: Sequence, path: Tuple[str, ...]) -> Optional[object]:
    """The one enabled-or-not menu item with exactly this path, else None (#75b replay)."""
    hits = [t for t in targets if tuple(t.menu_path) == tuple(path)]
    return hits[0] if len(hits) == 1 else None
