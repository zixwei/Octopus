#!/usr/bin/env python3
"""Generate/audit quota_attested_tables.dart (#331 C contract).

Source: Open English WordNet (OEWN), globalwordnet/english-wordnet
commit 31eff7383c1e4e23e795047ee6ffa5299cc21155, src/yaml/
entries-[a-z0].yaml lemma keys (proper-name entries excluded),
lowercase alpha only. License CC BY 4.0 + Princeton WordNet
license; attribution to Princeton WordNet and the OEWN team.
No hand-added words: any lemma not in the source entries is a
blocking audit failure.

Usage:
  generate_quota_attested_tables.py <oewn-checkout>   # rewrite
  generate_quota_attested_tables.py --check <oewn-checkout>
Audit asserts lemma count, sha256, and blob sizes match the
committed Dart table header exactly.
"""
import base64
import hashlib
import pathlib
import re
import sys
import zlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "lib" / "core" / "quota_attested_tables.dart"
COMMIT = "31eff7383c1e4e23e795047ee6ffa5299cc21155"


def lemmas(checkout):
    base = pathlib.Path(checkout) / "src" / "yaml"
    out = set()
    for f in sorted(base.glob("entries-?.yaml")):
        if not re.fullmatch(r"entries-[a-z0]\.yaml", f.name):
            continue
        for line in f.read_text().splitlines():
            if line and not line[0].isspace() and line.endswith(":"):
                w = line[:-1].strip().strip("'\"").lower()
                if re.fullmatch(r"[a-z]+", w):
                    out.add(w)
    return sorted(out)


def build(words):
    raw = bytearray()
    prev = ""
    for w in words:
        keep = 0
        while keep < min(len(prev), len(w), 250) and prev[keep] == w[keep]:
            keep += 1
        raw.append(keep)
        raw += w[keep:].encode()
        raw.append(1)
        prev = w
    comp = zlib.compress(bytes(raw), 9)
    b64 = base64.b64encode(comp).decode()
    digest = hashlib.sha256("\n".join(words).encode()).hexdigest()
    lines = [b64[i:i + 100] for i in range(0, len(b64), 100)]
    hdr = (
        "// GENERATED attestation table for #331 root fix (C contract).\n"
        "// Source: Open English WordNet (OEWN), globalwordnet/english-wordnet\n"
        f"// commit {COMMIT} (2026-12-10),\n"
        "// src/yaml/entries-[a-z0].yaml lemma keys (proper-name entries\n"
        "// excluded), lowercase alpha only. License: CC BY 4.0 (OEWN) +\n"
        "// Princeton WordNet license; attribution to Princeton WordNet\n"
        "// and the Open English WordNet team. No hand-added words.\n"
        f"// Audit: lemmas={len(words)} sha256={digest}\n"
        f"// front-coded raw={len(raw)}B zlib={len(comp)}B base64={len(b64)}B\n"
        "// Regenerate/audit: flutter-app/tool/generate_quota_attested_tables.py\n"
        "import 'dart:convert';\n"
        "import 'dart:io';\n\n"
        "const String _attestedBlob =\n"
    )
    body = "\n".join(f"    '{line}'" for line in lines)
    tail = """;

Set<String>? _attestedCache;

/// Attested lemma set (analysis-record evidence only; judgment
/// consumes the boolean, never this table directly elsewhere).
Set<String> quotaAttestedLemmas() {
  final Set<String>? cached = _attestedCache;
  if (cached != null) return cached;
  final List<int> raw =
      ZLibDecoder().convert(base64Decode(_attestedBlob));
  final Set<String> out = <String>{};
  String prev = '';
  int i = 0;
  while (i < raw.length) {
    final int keep = raw[i];
    i++;
    int j = i;
    while (raw[j] > 1) {
      j++;
    }
    final String word =
        prev.substring(0, keep) + String.fromCharCodes(raw.sublist(i, j));
    out.add(word);
    prev = word;
    i = j + 1;
  }
  _attestedCache = out;
  return out;
}
"""
    return hdr + body + tail


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--check"]
    if len(args) != 1:
        raise SystemExit(__doc__)
    text = build(lemmas(args[0]))
    if "--check" in sys.argv:
        if OUT.read_text() != text:
            raise SystemExit("attested table diff != 0")
        print("attested table audit diff=0")
    else:
        OUT.write_text(text)
        print(f"wrote {OUT} ({len(text)} chars)")
