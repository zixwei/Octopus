"""Secret scanner (P3 #b3lnso, design v2.4-v2.8).

One candidate rule for every assignment form, fixed order:
  1. locate the key (exact closed set, case-exact) and separator;
  2. quoted value: strip exactly one quote layer, whole segment is
     the candidate, terminators inside quotes never truncate;
     unquoted token: truncate at the first terminator in
     {space, #, ;, comma, ), ], }} and take the head segment;
  3. hit iff candidate length >= 8 (after truncation/strip) and the
     candidate is not full-equal (case-exact) to one of the seven
     placeholder literals. No pattern/prefix/substring exemption.

Hits report (pattern_name, line_number) only -- never the value.
Exact-file exemptions are a closed set (this module, its tests, the
design-clause doc carrying synthetic samples); no directory or
pattern exemption, so the same shape anywhere else still hits.
"""
import re
import sys
from pathlib import Path

PLACEHOLDERS = frozenset({
    "example", "placeholder", "xxx",
    "<client_secret>", "<api_key>", "<access_token>",
    "<refresh_token>",
})
TERMINATORS = " \t#;,)]}"
SNAKE_KEYS = ("client_secret", "api_key", "access_token",
              "refresh_token")
CAMEL_KEYS = ("clientSecret", "apiKey", "accessToken",
              "refreshToken")
UPPER_KEYS = ("CLIENT_SECRET", "API_KEY", "ACCESS_TOKEN",
              "REFRESH_TOKEN")

EXEMPT_FILES = frozenset({
    "fleet-kit/app/secret_scan.py",
    "fleet-kit/tests/test_p3_oauth_hub.py",
    "docs/cloud-slim-p3-design-clauses.md",
    "docs/oauth-hub-plan.md",
})

_VALUE = r"""(?:"([^"\n]*)"|'([^'\n]*)'|([^\s"'#][^\s]*))"""
_SNAKE = "|".join(SNAKE_KEYS)
_CAMEL = "|".join(CAMEL_KEYS)
_UPPER = "|".join(UPPER_KEYS)

# (name, regex, candidate groups in priority order)
_PATTERNS = [
    ("notion_token", re.compile(r"\bntn_[A-Za-z0-9]{20,}"), (0,)),
    ("notion_secret", re.compile(r"\bsecret_[A-Za-z0-9]{20,}"), (0,)),
    ("google_secret", re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{10,}"), (0,)),
    ("google_token", re.compile(r"\bya29\.[A-Za-z0-9_-]{10,}"), (0,)),
    ("private_key", re.compile(
        r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"), (0,)),
    ("bearer", re.compile(r"\bBearer\s+([A-Za-z0-9._-]{20,})"), (1,)),
    # YAML: line-anchored snake key, bare or single/double quoted.
    ("yaml_assign", re.compile(
        r"""(?m)^[ \t]*(?:(["'])(?:%s)\1|(?:%s))[ \t]*:[ \t]*%s"""
        % (_SNAKE, _SNAKE, _VALUE)), (2, 3, 4)),
    # JSON-style quoted snake key anywhere.
    ("json_snake", re.compile(
        r"""(["'])(?:%s)\1[ \t]*:[ \t]*%s""" % (_SNAKE, _VALUE)),
     (2, 3, 4)),
    # snake key with equals anywhere (env/python assignment).
    ("snake_assign", re.compile(
        r"\b(?:%s)[ \t]*=[ \t]*%s" % (_SNAKE, _VALUE)), (1, 2, 3)),
    # uppercase env assignment.
    ("upper_env", re.compile(
        r"\b(?:%s)[ \t]*=[ \t]*%s" % (_UPPER, _VALUE)), (1, 2, 3)),
    # camelCase bare key, colon or equals.
    ("camel_assign", re.compile(
        r"\b(?:%s)[ \t]*[:=][ \t]*%s" % (_CAMEL, _VALUE)), (1, 2, 3)),
    # camelCase quoted key (single or double), colon or equals.
    ("camel_quoted_key", re.compile(
        r"""(["'])(?:%s)\1[ \t]*[:=][ \t]*%s""" % (_CAMEL, _VALUE)),
     (2, 3, 4)),
]


def _candidate(match, groups):
    """Return (candidate, was_quoted) or (None, False)."""
    for idx in groups:
        if idx == 0:
            return match.group(0), False
        val = match.group(idx)
        if val is not None:
            # The last group of _VALUE is the unquoted token; the
            # two before it are quoted values.
            quoted = idx != groups[-1]
            return val, quoted
    return None, False


def _is_hit(candidate, quoted):
    if candidate is None:
        return False
    if not quoted:
        cut = len(candidate)
        for i, ch in enumerate(candidate):
            if ch in TERMINATORS:
                cut = i
                break
        candidate = candidate[:cut]
        # An unquoted code expression is not a literal token:
        # exclude only expression shapes -- contains ( or [, starts
        # with $, or full-equals a key-name identifier. Every other
        # candidate (any charset, e.g. abc:def, abc@def, abc$def)
        # follows the unified length/placeholder rule.
        if candidate in SNAKE_KEYS + CAMEL_KEYS + UPPER_KEYS:
            return False  # variable reference named like the key
        if "(" in candidate or "[" in candidate \
                or candidate.startswith("$"):
            return False
    return len(candidate) >= 8 and candidate not in PLACEHOLDERS


def scan_text(text):
    """Return [(pattern_name, line_number)] with no values."""
    hits = []
    for name, regex, groups in _PATTERNS:
        for match in regex.finditer(text):
            candidate, quoted = _candidate(match, groups)
            if name in ("notion_token", "notion_secret",
                        "google_secret", "google_token",
                        "private_key", "bearer"):
                hit = candidate is not None and \
                    candidate not in PLACEHOLDERS
            else:
                hit = _is_hit(candidate, quoted)
            if hit:
                line = text.count("\n", 0, match.start()) + 1
                hits.append((name, line))
    return sorted(hits, key=lambda h: (h[1], h[0]))


def scan_paths(paths, root="."):
    """Scan files/dirs; exact exempt relpaths skipped, nothing else."""
    root = Path(root)
    hits = []
    for raw in paths:
        path = Path(raw)
        files = [path] if path.is_file() else sorted(
            p for p in path.rglob("*") if p.is_file())
        for file in files:
            try:
                rel = file.resolve().relative_to(
                    root.resolve()).as_posix()
            except ValueError:
                rel = file.as_posix()
            if rel in EXEMPT_FILES:
                continue
            try:
                text = file.read_text(encoding="utf-8",
                                      errors="strict")
            except (UnicodeDecodeError, OSError):
                continue
            for name, line in scan_text(text):
                hits.append((rel, name, line))
    return hits


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    hits = scan_paths(argv or ["."])
    for rel, name, line in hits:
        print(f"{rel}:{line}: {name}")
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main())
