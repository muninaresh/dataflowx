"""File name matching: one name or wildcard pattern, extra include patterns, exclude patterns and an extension filter."""
import fnmatch


def listed(value):
    """'a, b' or ['a', 'b'] -> ['a', 'b']."""
    items = value if isinstance(value, list) else str(value or "").replace("\n", ",").split(",")
    return [str(x).strip() for x in items if str(x).strip()]


class Matcher:
    def __init__(self, cfg):
        self.case = bool(cfg.get("case_sensitive", True))
        self.wildcard = bool(cfg.get("wildcard", True))
        fold = self._fold
        self.patterns = [fold(p) for p in [str(cfg.get("file_name") or "").strip()] + listed(cfg.get("include")) if p]
        self.exclude = [fold(p) for p in listed(cfg.get("exclude"))]
        self.extensions = [e.lower().lstrip("*").lstrip(".") for e in listed(cfg.get("extensions"))]

    def _fold(self, text):
        return text if self.case else text.casefold()

    def matches(self, name):
        folded = self._fold(name)
        hit = (lambda p: fnmatch.fnmatchcase(folded, p)) if self.wildcard else (lambda p: folded == p)
        if not any(hit(p) for p in self.patterns):
            return False
        # exclude patterns are always wildcards: "*.tmp" must work when the name itself is matched exactly
        if any(fnmatch.fnmatchcase(folded, p) for p in self.exclude):
            return False
        return not self.extensions or extension(name).lower() in self.extensions


def extension(name):
    stem, dot, ext = name.rpartition(".")
    return ext if dot and stem else ""
