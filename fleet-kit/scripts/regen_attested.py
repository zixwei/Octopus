#!/usr/bin/env python3
"""Regenerate app/attested_dwyl.lzma from the pinned dwyl
english-words table (design v2.5 section 5.1).

Usage: regen_attested.py /path/to/words_alpha.txt

The input must be dwyl/english-words words_alpha.txt at master
commit 20f5cc9b3f0ccc8ce45d814c532b7c2031bba31c (blob
d3a119e7ce57d068c3f3c9cbd694fc2ff14571ab, Unlicense).  Words
longer than P_att = 32 are dropped and counted (none in the
pinned table).  The output is the newline-joined retained
words, lzma-compressed; its sha256 is printed for the mapping
comment.  Quad tiers in app/quota_sync.py are derived from the
same table: framed (^^^word$) quadgram counts, tier 1 = count
1-4, tier 2 = 5-49, tier 3 = >= 50, packed 2 bits per quadgram
over the 28-symbol alphabet, lzma + base85.
"""
import hashlib
import lzma
import sys
from pathlib import Path

EXPECTED_WORDS = 370105


def main():
    words = Path(sys.argv[1]).read_text().split()
    retained = [w for w in words if len(w) <= 32]
    dropped = len(words) - len(retained)
    raw = "\n".join(retained).encode()
    out = (Path(__file__).resolve().parent.parent
           / "app" / "attested_dwyl.lzma")
    out.write_bytes(lzma.compress(raw, preset=9))
    print(f"words={len(words)} retained={len(retained)} "
          f"dropped_over_32={dropped}")
    print(f"raw_sha256={hashlib.sha256(raw).hexdigest()}")
    print(f"file_sha256="
          f"{hashlib.sha256(out.read_bytes()).hexdigest()}")
    if len(words) != EXPECTED_WORDS:
        print("WARNING: word count differs from pinned table; "
              "a table change needs a new design version or a "
              "mapping delta rerun (section 5.1)")


if __name__ == "__main__":
    main()
