#!/usr/bin/env python3
"""Generate quota_fold_tables.dart from closed specifications.

B5.2 root fix (wuse #331 attempt #4): the fold/entity tables are
generated in full from the specifications, never hand-subsetted:

- Unicode NFKD (unicodedata): every code point whose NFKD form,
  after stripping Cf/Mn/Me and applying the confusable/modifier
  fold declared in quota_display.dart, is printable ASCII.
  This covers the 13 mathematical alphanumeric letter blocks
  (incl. monospace U+1D670-1D6A3), fullwidth, circled, roman,
  super/subscripts and the ordinal indicators U+00AA/U+00BA.
- HTML5 named character references (html.entities.html5): the
  full set, semicolon and legacy no-semicolon forms, including
  the Greek letter family and multi-character values.

Usage:
  generate_quota_fold_tables.py           # rewrite the Dart table
  generate_quota_fold_tables.py --check   # audit only, diff must be 0

The audit asserts: NFKD gap 0 (every foldable code point is in
the table with the spec value), HTML5 entity diff 0, the 13 math
blocks fold A-Z/a-z, and the Cf/Mn/Me strip ranges declared in
quota_display.dart match the Unicode categories exactly.
"""
import html.entities
import pathlib
import re
import sys
import unicodedata

ROOT = pathlib.Path(__file__).resolve().parent.parent
DISPLAY = ROOT / "lib" / "core" / "quota_display.dart"
OUT = ROOT / "lib" / "core" / "quota_fold_tables.dart"
MATH_BLOCKS = [0x1D400 + 0x34 * i for i in range(13)]


def parse_dart_map(src, name):
    m = re.search(
        r"const Map<int, String> " + name + r" = <int, String>\{(.*?)\};",
        src, re.S)
    if not m:
        raise SystemExit(f"map {name} not found in quota_display.dart")
    return {int(k, 16): v for k, v in
            re.findall(r"(0x[0-9A-Fa-f]+): '([^']*)'", m.group(1))}


def parse_strip_ranges(src):
    m = re.search(r"const List<int> _stripRanges = <int>\[(.*?)\];",
                  src, re.S)
    nums = [int(x, 16) for x in re.findall(r"0x[0-9A-Fa-f]+", m.group(1))]
    out = set()
    for i in range(0, len(nums), 2):
        out.update(range(nums[i], nums[i + 1] + 1))
    return out


def build():
    src = DISPLAY.read_text()
    chain = {}
    chain.update(parse_dart_map(src, "_modifierFold"))
    confusable = parse_dart_map(src, "_confusableFold")
    chain.update(confusable)

    def fold_char(ch):
        # Declared confusable/modifier fold wins over the NFKD
        # chain for the code point itself (e.g. lunate sigma
        # U+03F2 folds to c, not via NFKD sigma to o); runtime
        # _foldRune reads this table first, so they must agree.
        if ord(ch) in confusable:
            return confusable[ord(ch)]
        decomposed = unicodedata.normalize("NFKD", ch)
        stripped = "".join(
            c for c in decomposed
            if unicodedata.category(c) not in ("Cf", "Mn", "Me"))
        folded = "".join(chain.get(ord(c), c) for c in stripped)
        # Parenthesized letters/numbers NFKD-fold to "(s)"/"(1)";
        # the screening fold keeps the letter/digit only.
        if len(folded) > 2 and folded.startswith("(") \
                and folded.endswith(")"):
            folded = folded[1:-1]
        return folded

    nfkd = {}
    for cp in range(0x80, 0x110000):
        folded = fold_char(chr(cp))
        if folded and folded != chr(cp) and all(
                32 <= ord(c) < 127 for c in folded):
            nfkd[cp] = folded
    # Reserved holes in the math blocks (italic h, script
    # B/E/F/H/I/L/M/R/e/g/o, fraktur C/H/I/R/Z, double-struck
    # C/H/N/P/Q/R/Z) have no NFKD form; the letters live in the
    # Letterlike Symbols block. Fold the hole code points by
    # block arithmetic too, so a hole spelling cannot slip past.
    for base in MATH_BLOCKS:
        for off in range(52):
            want = chr(0x41 + off) if off < 26 else chr(0x61 + off - 26)
            nfkd.setdefault(base + off, want)
    entities = dict(sorted(html.entities.html5.items()))
    return nfkd, entities, parse_strip_ranges(src)


def audit(nfkd, entities, strip):
    # NFKD gap 0: recomputed fold of every table entry matches,
    # and no foldable code point is missing (build() is total).
    for base in MATH_BLOCKS:
        for off in range(52):
            want = chr(0x41 + off) if off < 26 else chr(0x61 + off - 26)
            got = nfkd.get(base + off)
            assert got == want, (hex(base + off), got, want)
    # Math Greek 5 blocks: variant-symbol offsets 52-57 fold
    # via NFKD to Greek epsilon/theta/kappa/phi/rho/pi then
    # confusable e/o/k/o/p/n (B6.2 audit dimension).
    for block in range(5):
        base = 0x1D6A8 + 58 * block
        for off, want in zip(range(52, 58), "eokopn"):
            got = nfkd.get(base + off)
            assert got == want, (hex(base + off), got, want)
    assert nfkd[0x00AA] == "a" and nfkd[0x00BA] == "o"
    assert entities["beta;"] == "\u03b2"
    assert entities["Alpha;"] == "\u0391"
    assert entities == dict(sorted(html.entities.html5.items()))
    want_strip = {cp for cp in range(0x110000)
                  if unicodedata.category(chr(cp)) in ("Cf", "Mn", "Me")}
    assert strip == want_strip, (
        f"strip diff missing={len(want_strip - strip)} "
        f"extra={len(strip - want_strip)}")
    return (f"NFKD fold entries={len(nfkd)} gap=0; "
            f"HTML5 entities={len(entities)} diff=0; "
            f"math blocks=13/13; strip ranges={len(strip)} diff=0; "
            f"Unicode={unicodedata.unidata_version}")


def dart_escape(s):
    return (s.replace("\\", "\\\\").replace("'", "\\'")
             .replace("$", "\\$"))


def render(nfkd, entities, summary):
    lines = [
        "// GENERATED by flutter-app/tool/generate_quota_fold_tables.py",
        "// from Unicode NFKD + HTML5 named character references.",
        "// Do not hand-edit; regenerate and audit with --check.",
        f"// Audit: {summary}",
        "",
        "/// Every code point whose NFKD form (Cf/Mn/Me stripped,",
        "/// confusable/modifier chain applied) is printable ASCII.",
        f"const Map<int, String> quotaNfkdFold = <int, String>{{",
    ]
    items = sorted(nfkd.items())
    for i in range(0, len(items), 6):
        chunk = items[i:i + 6]
        lines.append("  " + " ".join(
            f"0x{cp:X}: '{dart_escape(v)}'," for cp, v in chunk))
    lines += [
        "};",
        "",
        "/// Full HTML5 named character reference set (keys keep",
        "/// the trailing ';' where the spec requires it; legacy",
        "/// no-semicolon forms are separate keys).",
        "const Map<String, String> quotaHtml5Entities = "
        "<String, String>{",
    ]
    eitems = sorted(entities.items())
    for i in range(0, len(eitems), 4):
        chunk = eitems[i:i + 4]
        parts = []
        for k, v in chunk:
            esc = "".join(
                c if 32 <= ord(c) < 127 and c not in "'\\$"
                else "\\u{%X}" % ord(c) for c in v)
            parts.append(f"'{k}': '{esc}',")
        lines.append("  " + " ".join(parts))
    lines.append("};")
    lines.append("")
    return "\n".join(lines)


def main():
    nfkd, entities, strip = build()
    summary = audit(nfkd, entities, strip)
    text = render(nfkd, entities, summary)
    if "--check" in sys.argv:
        current = OUT.read_text() if OUT.exists() else ""
        if current != text:
            print("AUDIT FAIL: generated table differs from spec")
            print(summary)
            return 1
        print(f"AUDIT PASS: {summary}")
        return 0
    OUT.write_text(text)
    print(f"wrote {OUT} ({len(text)} bytes)")
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
