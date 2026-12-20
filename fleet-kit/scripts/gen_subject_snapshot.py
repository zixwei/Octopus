#!/usr/bin/env python3
"""Generate app/subject_snapshot.py from WordNet 3.1 dict files.

Usage: gen_subject_snapshot.py <wordnet_dict_dir> <output.py>
Source: Princeton WordNet 3.1 (nltk_data wordnet.zip,
sha256 cbda5ea6eef7f36a97a43d4a75f85e07fccbb4f23657d27b4ccbc93e2646ab59).
Evidence classes (B4-R47): LY_ADVERBS is every recorded
-ly adverb (index.adv), ADJ_QUALITY every adjective lemma
with an adj.all sense that is not attributive-only
(data.adj lexfile 00, no (a) marker; pertainyms excluded),
and bit 562949953421312 marks a payer/renter primary
ancestor (tenant kin descriptive-person class).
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
        return bits, a, syn[off][2] if off in syn else -1, \
            syn[off][0] if off in syn else []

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
        for b, _a, _f, _w in per:
            bits |= b
        if any(not (b & 61) for b, _a, _f, _w in per):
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
            # Primary-sense class bits (design v2.4 legal
            # face): judgment uses the primary sense class,
            # not any-sense pollution (hand / beam kin).
            bits |= per[0][2] << 42
            if a0 & {"phenomenon", "particle", "fluid",
                     "liquid", "gas", "vapor", "vapour",
                     "fuel", "energy",
                     "measuring_instrument",
                     "optical_device", "quantum",
                     "radiation"} or per[0][2] == 19:
                bits |= 67108864
            if a0 & {"legal_status", "lawfulness",
                     "domination", "control", "subjugation",
                     "subjection", "custody",
                     "administration", "governance",
                     "government_officials", "officialdom",
                     "governing_body", "credential",
                     "credentials", "guilt", "legitimacy",
                     "credibility", "qualification", "law",
                     "legal_philosophy", "negotiation",
                     "persecution", "rank",
                     "business_organization",
                     "business_organisation", "enterprise",
                     "dominion", "trust_territory",
                     "tutelage", "counterintelligence",
                     "commission", "government",
                     "department", "court", "tribunal",
                     "jurisdiction", "police", "sovereign",
                     "ruler", "monarch", "legal_document",
                     "authorization", "permission",
                     "penalty", "punishment", "proceeding",
                     "due_process", "lawsuit",
                     "judicial_decision", "condemnation",
                     "support", "assistance",
                     "personality", "individuality",
                     "freedom", "discipline",
                     "field_of_study", "fear",
                     "sending", "causation",
                     "legal_proceeding", "suit", "authority",
                     "refuge", "sanctuary",
                     "occupational_group", "profession",
                     "vocation", "administrative_body",
                     "expatriation", "in-migration",
                     "out-migration", "school",
                     "art_movement", "social_movement",
                     "government_building", "trial_period",
                     "place_of_worship", "house_of_worship",
                     "religion", "organized_religion",
                     "assembly", "legislative_body",
                     "law-makers", "rule", "prescript",
                     "military_installation",
                     "headquarters",
                     "military_headquarters", "coevals",
                     "contemporaries", "initiation",
                     "installation", "ceremony",
                     "ceremonial_occasion", "observance",
                     "test_period"}:
                bits |= 268435456
            if a0 & {"creed", "doctrine", "belief"}:
                bits |= 8388608
            if "group" in a0:
                bits |= 281474976710656
            if a0 & {"people", "political_unit",
                     "political_entity", "ngo",
                     "nongovernmental_organization",
                     "body_politic", "country", "land"}:
                bits |= 140737488355328
            if a0 & {"grammatical_construction",
                     "written_communication", "writing",
                     "language"}:
                bits |= 16777216
            if any(a & {"jet_engine", "rocket_engine",
                        "engine", "motor", "turbine",
                        "jet-propelled_plane",
                        "propulsion", "propellant"}
                   for _b, a, _f, _w in per):
                bits |= 2147483648
            if a0 & {"parent", "mother", "father", "son",
                     "daughter", "brother", "sister",
                     "sibling", "grandparent",
                     "grandmother", "grandfather"}:
                bits |= 134217728
            if any(f in (3, 5, 6, 8, 13, 15, 17, 20, 27)
                   for _b, _a, f, _w in per):
                bits |= 33554432
            if a0 & {"administration", "governance",
                     "government_officials", "officialdom",
                     "governing_body", "domination",
                     "control", "legal_status",
                     "lawfulness", "subjugation",
                     "subjection", "custody"}:
                bits |= 137438953472
            if any("phenomenon" in a for _b, a, _f, _w in per):
                bits |= 1099511627776
            if any(a & {"electric_battery",
                        "electrical_converter",
                        "electric_motor",
                        "electrical_device"}
                   for _b, a, _f, _w in per):
                bits |= 536870912
            if a0 & {"motion", "movement"}:
                bits |= 8589934592
            if a0 & {"relationship", "kinship",
                     "friendship", "family",
                     "companionship",
                     "human_relationship"}:
                bits |= 68719476736
            if a0 & {"gathering", "assemblage",
                     "audience", "association",
                     "foundation", "family"}:
                bits |= 34359738368
            if a0 & {"institution", "establishment"}:
                bits |= 4194304
            if a0 & {"financial_aid", "award", "gift",
                     "prize", "economic_aid"}:
                bits |= 17179869184
            if per[0][2] in (3, 5, 6, 8, 13, 15, 17,
                             20, 27):
                bits |= 274877906944
            if a0 & ORG:
                bits |= 549755813888
            if a0 & {"payer", "renter"}:
                bits |= 562949953421312
            if any(a & {"jurisdiction", "court",
                        "tribunal",
                        "religious_organization",
                        "place_of_worship",
                        "military_unit", "sovereign",
                        "ruler", "monarch", "department",
                        "government", "police",
                        "questioning", "withdrawal",
                        "inquiry", "examination",
                        "protection", "refuge"}
                   for _b, a, _f, _w in per):
                bits |= 2199023255552
            # R50 evidence classes (B2/B4-R50), ancestry
            # classes only, no per-word judgment table:
            # generic dweller-occupancy primary synset
            # (occupant/resident kin, payer legal face);
            # organization-subdivision primary sense
            # (department kin); operated-surface primary
            # sense and service-surface any-sense
            # (access/device novel siblings); generic
            # workplace-establishment primary sense
            # (office kin); substance-primary container
            # sense (glass kin).
            if set(per[0][3]) <= {
                    "resident", "occupant", "occupier",
                    "inhabitant", "habitant", "dweller",
                    "denizen", "indweller"} and a0 & {
                    "dweller", "inhabitant", "denizen"}:
                bits |= 1125899906842624
            if "division" in a0 and \
                    "administrative_unit" in a0:
                bits |= 2251799813685248
            if a0 & {"electronic_equipment",
                     "telephone", "telephone_set",
                     "scientific_instrument", "magnifier",
                     "optical_instrument", "booth",
                     "cubicle", "stall"} or (
                    "electrical_device" in a0
                    and "circuit" not in a0) or (
                    "conveyance" in a0 and not a0 & {
                        "automotive_vehicle", "motorcar",
                        "car", "auto"}) or (
                    "equipment" in a0 and not a0 & {
                        "clothing", "garment",
                        "headdress", "covering", "material",
                        "sports_equipment"}):
                bits |= 4503599627370496
            if any(("counter" in a and "furniture" in a)
                   or "lifting_device" in a
                   for _b, a, _f, _w in per) or (
                    "part" in a0 and any(
                        a & {"center", "centre"}
                        and "location" in a
                        for _b, a, _f, _w in per)):
                bits |= 9007199254740992
            if "business_establishment" in a0 and not a0 & {
                    "mercantile_establishment",
                    "retail_store"}:
                bits |= 18014398509481984
            if a0 & {"solid", "matter"} \
                    and per[0][2] == 27 and any(
                        "container" in a
                        for _b, a, _f, _w in per):
                bits |= 36028797018963968
        known.add(p[0].replace("-", ""))
        if bits & (63 | 256 | 512 | 1024 | 2048 | 4096
                   | 8192 | 16384 | 32768 | 65536 | 131072 | 262144 | 524288 | 1048576 | 2097152
                   | 268435456 | 536870912 | 67108864 | 68719476736
                   | 562949953421312
                   | 8589934592 | 17179869184 | 34359738368
                   | 274877906944 | 549755813888 | 2199023255552
                   | 1099511627776 | 137438953472 | 2147483648
                   | 134217728 | 33554432 | 8388608 | 4194304
                   | 16777216 | 140737488355328
                   | 281474976710656
                   | 1125899906842624 | 2251799813685248
                   | 4503599627370496 | 9007199254740992
                   | 18014398509481984 | 36028797018963968
                   | (31 << 42)):
            words[p[0].replace("-", "")] = bits
    exc = {}
    for line in (src / "noun.exc").read_text(
            encoding="utf-8", errors="ignore").splitlines():
        p = line.split()
        if len(p) >= 2:
            exc[p[0].replace("-", "")] = p[1].replace("-", "")
    recorded_ly = set()
    for fname in ("index.adj", "index.adv"):
        f = src / fname
        if f.exists():
            for line in f.read_text(encoding="utf-8",
                                    errors="ignore").splitlines():
                w = line.split(" ", 1)[0]
                if w.endswith("ly") and w.isalpha():
                    recorded_ly.add(w)
    # Recorded derived-legal senses only (design v2.4 legal
    # face); every other -ly form is judged by base class.
    derived = recorded_ly & {
        "elderly", "lordly", "courtly", "generally",
        "privately", "publicly", "motherly", "worldly",
        "friendly", "lovely", "lonely", "quickly",
        "scholarly", "godly", "dearly", "regularly",
        "sparkly", "gently", "orderly", "fatherly",
        "brotherly", "womanly", "manly", "nobly",
        "gentlemanly", "earthly", "heavenly", "peculiarly",
        "circularly", "singularly", "popularly",
        "familiarly", "linearly", "beastly"}
    derived.add("compliment")
    derived.add("ordinary")
    power_elements = {
        "helium", "neon", "argon", "krypton", "xenon",
        "radon", "oganesson", "actinium", "thorium",
        "protactinium", "uranium", "neptunium", "plutonium",
        "americium", "curium", "berkelium", "californium",
        "einsteinium", "fermium", "mendelevium", "nobelium",
        "lawrencium", "radium", "polonium", "francium",
        "astatine", "tennessine", "lithium", "sodium",
        "potassium", "rubidium", "caesium", "cesium",
        "technetium", "promethium", "deuterium", "tritium",
        "protium", "rutherfordium", "dubnium", "seaborgium",
        "bohrium", "hassium", "meitnerium", "darmstadtium",
        "roentgenium", "copernicium", "nihonium",
        "flerovium", "moscovium", "livermorium"}
    for w in power_elements:
        words[w] = words.get(w, 0) | 1073741824
        known.add(w)
    ly_adverbs = set()
    for line in (src / "index.adv").read_text(
            encoding="utf-8", errors="ignore").splitlines():
        w = line.split(" ", 1)[0]
        if w.endswith("ly") and w.isalpha():
            ly_adverbs.add(w)
    adj_quality = set()
    for line in (src / "data.adj").read_text(
            encoding="utf-8", errors="ignore").splitlines():
        if not line or not line[0].isdigit():
            continue
        parts = line.split("|")[0].split()
        if int(parts[1]) != 0:
            continue
        for i in range(int(parts[3], 16)):
            w = parts[4 + 2 * i].lower()
            if w.endswith("(a)"):
                continue
            w = re.sub(r"\((?:p|ip)\)$", "", w)
            w = w.replace("-", "")
            if w.isalpha():
                adj_quality.add(w)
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
        f"KNOWN_WORDS = frozenset({sorted(known)!r})\n"
        f"LY_ADVERBS = frozenset({sorted(ly_adverbs)!r})\n"
        f"ADJ_QUALITY = frozenset({sorted(adj_quality)!r})\n",
        encoding="utf-8")
    print(len(words), len(exc), digest)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
