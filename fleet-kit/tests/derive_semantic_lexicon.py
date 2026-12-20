"""Derive the _SEMANTIC_BLOB in test_runway_midjourney_connector.py.

Source: Open English WordNet (OEWN), derived from Princeton
WordNet under the WordNet License and further developed under
CC BY 4.0; attribution to Princeton WordNet and the Open
English WordNet team.  Checkout used for the committed blob:
globalwordnet/english-wordnet commit
31eff7383c1e4e23e795047ee6ffa5299cc21155 (2026-12-10).

The blob is a generic semantic oracle, not a domain word
list: every noun lemma is tagged by hypernym closure under
fixed ontology roots (person / structure / institution /
organization / location / plant / animal / matter / food /
act / time), by the same closure for its first listed noun
sense (primary), and by verb-lemma membership.  Re-running
this script against that OEWN checkout reproduces the blob:

    python derive_semantic_lexicon.py /path/to/english-wordnet

The primary-abstract tag is restricted to attested words in
agent-derivation shape (the only place it is consulted);
attestation comes from the test module's frequency lexicon.
"""
import base64
import collections
import importlib.util
import pathlib
import re
import sys
import zlib

ROOTS = {
    "person": "00007846-n",
    "structure": "04348764-n",
    "institution": "08070328-n",
    "organization": "08024893-n",
    "location": "00027365-n",
    "plant": "00017402-n",
    "animal": "00015568-n",
    "matter": "00021007-n",
    "food": "00021445-n",
    "act": "00030657-n",
    "time": "00028468-n",
    # Group (any number of entities considered as a
    # unit): the collective category root.  Only the
    # primary-sense closure is emitted (bit 15), so a
    # secondary group sense (garden) never tags.
    "group": "00031563-n",
}
ABSTRACT_CATS = {
    "act", "attribute", "cognition", "communication",
    "event", "feeling", "motive", "phenomenon", "process",
    "quantity", "relation", "shape", "state", "time",
    "Tops",
}
AGENT_SHAPE = (
    "er", "or", "ar", "ian", "ist", "ant", "ent", "ess",
    "ite", "yte", "crat", "arch", "ster", "ate", "ice",
    "ic", "le", "on", "et", "yr", "it", "im", "ain",
    "ot",
)


def parse(oewn):
    base = pathlib.Path(oewn) / "src" / "yaml"
    syn_cat, syn_hyp = {}, {}
    for f in sorted(base.glob("noun.*.yaml")):
        cat = f.name[5:-5]
        cur = mode = None
        for line in f.read_text().splitlines():
            m = re.match(r"^(\d{8}-n):$", line)
            if m:
                cur = m.group(1)
                syn_cat[cur] = cat
                syn_hyp[cur] = []
                mode = None
                continue
            if cur is None:
                continue
            if line == "  hypernym:":
                mode = "hyp"
                continue
            if re.match(r"^  \w", line):
                mode = None
                continue
            if mode == "hyp" and line.startswith("  - "):
                syn_hyp[cur].append(line[4:].strip())
    lemma_syn = collections.defaultdict(set)
    primary = {}
    verbs = set()
    for f in sorted(base.glob("entries-*.yaml")):
        if "-name" in f.name:
            continue
        lemma = pos = None
        for line in f.read_text().splitlines():
            m = re.match(r"^([^\s].*):$", line)
            if m:
                lemma = m.group(1).strip("'").lower()
                pos = None
                continue
            m = re.match(r"^  ([a-z]+(?:-\d+)?):$", line)
            if m:
                pos = m.group(1)
                continue
            m = re.match(r"^\s+synset: (\d{8}-[a-z])$", line)
            if m and lemma and pos and re.fullmatch(
                r"[a-z]+", lemma
            ):
                if pos.startswith("n"):
                    lemma_syn[lemma].add(m.group(1))
                    primary.setdefault(lemma, m.group(1))
                elif pos.startswith("v"):
                    verbs.add(lemma)
    return syn_cat, syn_hyp, lemma_syn, primary, verbs


def main():
    syn_cat, syn_hyp, lemma_syn, primary, verbs = parse(
        sys.argv[1]
    )
    children = collections.defaultdict(set)
    for s, hs in syn_hyp.items():
        for h in hs:
            children[h].add(s)

    def closure(root):
        seen, stack = set(), [root]
        while stack:
            s = stack.pop()
            if s in seen:
                continue
            seen.add(s)
            stack.extend(children.get(s, ()))
        return seen

    sets, prim = {}, {}
    for name, root in ROOTS.items():
        ss = closure(root)
        sets[name] = {
            w for w, syns in lemma_syn.items() if syns & ss
        }
        prim[name] = {
            w for w, s in primary.items() if s in ss
        }
    spec = importlib.util.spec_from_file_location(
        "guard",
        pathlib.Path(__file__).with_name(
            "test_runway_midjourney_connector.py"
        ),
    )
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    place = (
        sets["structure"] | sets["institution"]
        | sets["organization"]
    )
    natural = sets["plant"] | sets["matter"] | sets["food"]
    prim_place = (
        prim["structure"] | prim["institution"]
        | prim["organization"]
    )
    prim_natural = (
        prim["plant"] | prim["matter"] | prim["food"]
    )
    act = {
        w for w in sets["act"]
        if len(w) <= 8 or w.endswith("ing")
    }
    prim_act = {
        w for w in prim["act"]
        if len(w) <= 8 or w.endswith("ing")
    }
    prim_abstract = {
        w for w, s in primary.items()
        if syn_cat.get(s) in ABSTRACT_CATS
        and w in guard._ATTESTED
        and w.endswith(AGENT_SHAPE)
    }
    cats = [
        sets["person"], place, sets["location"], natural,
        sets["animal"], act, sets["time"],
        {w for w in verbs if len(w) <= 10},
        prim["person"], prim_place, prim["location"],
        prim_natural, prim["animal"], prim_act,
        prim_abstract, prim["group"],
    ]
    cats = [
        {w for w in s if len(w) <= 18} for s in cats
    ]
    words = sorted(set().union(*cats))
    raw = bytearray()
    prev = ""
    for w in words:
        keep = 0
        while (
            keep < min(len(prev), len(w))
            and prev[keep] == w[keep]
        ):
            keep += 1
        mask = sum(
            1 << i for i, s in enumerate(cats) if w in s
        )
        raw.append(keep)
        raw.extend(w[keep:].encode())
        raw.append(1)
        raw.append(mask & 255)
        raw.append(mask >> 8)
        prev = w
    blob = base64.b85encode(
        zlib.compress(bytes(raw), 9)
    ).decode()
    for i in range(0, len(blob), 90):
        print(f'    "{blob[i:i + 90]}"')


if __name__ == "__main__":
    main()
