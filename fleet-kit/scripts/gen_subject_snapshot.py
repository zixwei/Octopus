#!/usr/bin/env python3
"""Generate app/subject_snapshot.py from WordNet 3.1 dict files.

Usage: gen_subject_snapshot.py <wordnet_dict_dir> <output.py>
Source: Princeton WordNet 3.1 (nltk_data wordnet.zip,
sha256 cbda5ea6eef7f36a97a43d4a75f85e07fccbb4f23657d27b4ccbc93e2646ab59).
Class bits per design v2.4 V1: 1 person, 2 kin, 4 organization,
8 abstract-authority, 16 device, 32 garment, 64 any legal sense,
128 legal primary sense, 256 primary person/org/authority,
512 kin primary, 1024 powered device, 2048 person-nonkin sense,
4096 animal sense, 8192 civil-authority sense, 16384 geology,
32768 bag/container, 65536 sport, 131072 plant,
262144 strong-authority sense. Ancestor lemma sets are the
class definitions; no per-word judgment table is hand kept.
"""
import hashlib
import re
import sys
from functools import lru_cache
from pathlib import Path

AUTH = {"proceeding", "due_process", "authorization", "social_control",
        "legal_document", "written_agreement", "legal_right", "policy",
        "peace", "jurisdiction", "penalty", "punishment", "banishment",
        "debarment", "abrogation", "cancellation", "dissolution",
        "settlement", "relinquishment", "override",
        "systematization", "recovery", "resignation", "liabilities",
        "demand", "permission", "right", "prevention", "extortion"}
ORG = {"organization", "institution", "social_group",
       "place_of_worship", "jurisdiction", "military_installation"}
DEV = {"tool", "machine", "instrument", "device", "appliance", "utensil"}
GAR = {"clothing", "garment"}


def main(src: Path, out: Path) -> None:
    syn = {}
    for line in (src / "data.noun").read_text(
            encoding="utf-8", errors="ignore").splitlines():
        if not line or not line[0].isdigit():
            continue
        parts = line.split("|")[0].split()
        wcnt = int(parts[3], 16)
        words = [parts[4 + 2 * i].lower() for i in range(wcnt)]
        rest = parts[4 + 2 * wcnt:]
        ptrs = [rest[2 + 4 * i] for i in range(int(rest[0]))
                if rest[1 + 4 * i] == "@"]
        syn[parts[0]] = (words, ptrs, int(parts[1]))

    @lru_cache(maxsize=None)
    def anc(off):
        if off not in syn:
            return frozenset()
        words, ptrs, _f = syn[off]
        s = set(words)
        for p in ptrs:
            s |= anc(p)
        return frozenset(s)

    def sense_bits(off):
        a = anc(off)
        bits = 0
        if "person" in a:
            bits |= 1
            if "relative" in a or "kin" in a:
                bits |= 2
        if a & ORG:
            bits |= 4
        if a & AUTH:
            bits |= 8
        if a & DEV:
            bits |= 16
        if a & GAR:
            bits |= 32
        if a & {"power_tool", "machine",
                "electronic_equipment", "appliance"}:
            bits |= 1024
        if "person" in a and not (
                "relative" in a or "kin" in a):
            bits |= 2048
        if "animal" in a:
            bits |= 4096
        if a & {"civil_authority"}:
            bits |= 8192
        if a & {"mineral", "rock", "gemstone",
                "geological_formation", "crystal"}:
            bits |= 16384
        if a & {"bag"}:
            bits |= 32768
        if a & {"sport", "game", "athletic_game"}:
            bits |= 65536
        if a & {"plant", "tree", "flower"}:
            bits |= 131072
        if a & {"food", "dish", "sandwich"}:
            bits |= 524288
        if a & {"place_of_worship", "jurisdiction",
                "military_installation"}:
            bits |= 1048576
        if a & {"legal_document", "written_agreement",
                "legal_right", "authorization", "permission",
                "liabilities", "demand", "extortion",
                "penalty", "punishment", "banishment",
                "debarment", "jurisdiction", "dissolution",
                "abrogation", "cancellation", "settlement",
                "relinquishment", "resignation", "recovery",
                "systematization", "social_control", "policy",
                "peace", "prevention", "override", "right",
                "judicial_decision", "condemnation", "lawsuit"}:
            bits |= 262144
        return bits, a, syn[off][2] if off in syn else -1

    words = {}
    known = set()
    for line in (src / "index.noun").read_text(
            encoding="utf-8", errors="ignore").splitlines():
        if not line or line[0] == " ":
            continue
        p = line.split()
        if len(p) < 6 or not re.fullmatch(r"[a-z][a-z\-']*", p[0]):
            continue
        offs = p[-int(p[2]):]
        per = [sense_bits(o) for o in offs]
        bits = 0
        for b, _a, _f in per:
            bits |= b
        if any(not (b & 61) for b, _a, _f in per):
            bits |= 64
        if per and not (per[0][0] & 61):
            bits |= 128
        if per:
            a0 = per[0][1]
            if ("person" in a0 and not (
                    "relative" in a0 or "kin" in a0)) \
                    or per[0][2] == 18 \
                    or a0 & ORG or a0 & AUTH:
                bits |= 256
            if ("person" in a0 and not (
                    "relative" in a0 or "kin" in a0)) \
                    or per[0][2] == 18 or a0 & AUTH:
                bits |= 2097152
            if "relative" in a0 or "kin" in a0:
                bits |= 512
        known.add(p[0].replace("-", ""))
        if bits & (63 | 256 | 512 | 1024 | 2048 | 4096
                   | 8192 | 16384 | 32768 | 65536 | 131072 | 262144 | 524288 | 1048576 | 2097152):
            words[p[0].replace("-", "")] = bits
    exc = {}
    for line in (src / "noun.exc").read_text(
            encoding="utf-8", errors="ignore").splitlines():
        p = line.split()
        if len(p) >= 2:
            exc[p[0].replace("-", "")] = p[1].replace("-", "")
    derived = set()
    for fname in ("index.adj", "index.adv"):
        f = src / fname
        if f.exists():
            for line in f.read_text(encoding="utf-8",
                                    errors="ignore").splitlines():
                w = line.split(" ", 1)[0]
                if w.endswith("ly") and w.isalpha():
                    derived.add(w)
    payload = ",".join(f"{w}:{words[w]}" for w in sorted(words))
    exc_payload = ",".join(f"{k}:{exc[k]}" for k in sorted(exc))
    digest = hashlib.sha256(payload.encode()).hexdigest()
    out.write_text(
        '"""Generated by scripts/gen_subject_snapshot.py from\n'
        'WordNet 3.1 (nltk_data wordnet.zip sha256\n'
        'cbda5ea6eef7f36a97a43d4a75f85e07fccbb4f23657d27b4ccbc93e2646ab59).\n'
        f'Payload sha256 {digest}. Do not edit by hand."""\n'
        f"_PAYLOAD = {payload!r}\n"
        "SUBJECT_BITS = {k: int(v) for k, v in "
        "(item.rsplit(':', 1) for item in _PAYLOAD.split(','))}\n"
        f"_EXC = {exc_payload!r}\n"
        "MORPHY_EXC = dict(item.rsplit(':', 1) "
        "for item in _EXC.split(','))\n"
        f"DERIVED_LEGAL = frozenset({sorted(derived)!r})\n"
        f"KNOWN_WORDS = frozenset({sorted(known)!r})\n",
        encoding="utf-8")
    print(len(words), len(exc), digest)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
