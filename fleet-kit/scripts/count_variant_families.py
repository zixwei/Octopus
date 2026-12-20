#!/usr/bin/env python3
"""Per-family variant counts for PR #322 gate pack
(B-TEST-R46 gates 1/3): one full run over every prior
variant family (r37-r45 matrices, incl. attempt37
B2/B4 named families in r44), printing cases and bad
(escape + false-block) per family. Run the identical
script and test files against two heads to get
before/after counts; aggregate pass counts are not a
substitute. Table-deletion regression families are
the powered/device/fuel families (deleted
_ENERGY_BARE_MODIFIERS / _POWER_ELEMENTS) and the
r43-allow / r44 legal families (DERIVED_LEGAL
narrowing 3134 -> 36). Attempt40 (B-TEST-R47) adds the
r46 generation dimensions: spelled-tail suffixes x
tails x separators, manner -ly generation, protocol
leading-digit forms, s-final stems and person -ly
generation, each family counted separately.
"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.join(HERE, "..", "tests")
sys.path.insert(0, os.path.join(HERE, ".."))


def load(name):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(TESTS, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def count_matrix(mod, heads, want_valid, legal=False):
    if legal:
        cases = list(mod._cases(
            heads, mod._LEGAL_TAILS, mod._LEGAL_SEPS,
            **({"numbered": False}
               if mod.__name__ in ("test_wuse_r39",
                                   "test_wuse_r41")
               else {})))
    else:
        cases = list(mod._cases(heads))
    bad = sum(1 for path, text in cases
              if mod._valid(path, text) != want_valid)
    return len(cases), bad


def main():
    rows = []

    def add(family, cases, bad):
        rows.append((family, cases, bad))

    r37 = load("test_wuse_r37")
    for fam, heads in (("r37-office", r37._OFFICE),
                       ("r37-office-plural",
                        r37._OFFICE_PLURAL),
                       ("r37-powered-device*",
                        r37._POWERED),
                       ("r37-subject-ee", r37._SUBJECT_EE)):
        add(fam, *count_matrix(r37, heads, False))
    add("r37-blocked-total",
        *count_matrix(r37, r37._BLOCKED, False))
    add("r37-legal", *count_matrix(
        r37, r37._LEGAL, True, legal=True))

    r38 = load("test_wuse_r38")
    for fam, heads in (("r38-office", r38._OFFICE),
                       ("r38-device*", r38._DEVICE),
                       ("r38-subject-ee", r38._SUBJECT_EE),
                       ("r38-fuel*", r38._FUEL)):
        add(fam, *count_matrix(r38, heads, False))
    add("r38-blocked-total",
        *count_matrix(r38, r38._BLOCKED, False))
    add("r38-legal", *count_matrix(
        r38, r38._LEGAL, True, legal=True))

    r39 = load("test_wuse_r39")
    for fam, heads in (("r39-office", r39._OFFICE),
                       ("r39-device*", r39._DEVICE),
                       ("r39-fuel*", r39._FUEL),
                       ("r39-abstract", r39._ABSTRACT)):
        add(fam, *count_matrix(r39, heads, False))
    add("r39-blocked-total",
        *count_matrix(r39, r39._BLOCKED, False))
    add("r39-legal", *count_matrix(
        r39, r39._LEGAL, True, legal=True))

    r41 = load("test_wuse_r41")
    for fam, heads in (("r41-abstract", r41._ABSTRACT),
                       ("r41-court", r41._COURT),
                       ("r41-derivation", r41._DERIV)):
        add(fam, *count_matrix(r41, heads, False))
    add("r41-blocked-total",
        *count_matrix(r41, r41._BLOCKED, False))
    add("r41-legal", *count_matrix(
        r41, r41._LEGAL, True, legal=True))

    r42 = load("test_wuse_r42")
    add("r42-blocked",
        *count_matrix(r42, r42._BLOCKED, False))
    add("r42-holdout-blocked",
        *count_matrix(r42, r42._HOLDOUT_BLOCKED, False))
    cases = list(r42._cases(
        r42._LEGAL, ("key", "code", "count", "name"),
        ("_", "-", "")))
    add("r42-legal", len(cases), sum(
        1 for c in cases if not r42._valid(*c)))

    r43 = load("test_wuse_r43")
    for fam, words, want in (
            ("r43-refuse", r43._REFUSE, False),
            ("r43-allow+", r43._ALLOW, True)):
        texts = [f"{w}={r43._VALUE}" for w in words] + \
            [f"{w}_key={r43._VALUE}" for w in words]
        add(fam, len(texts), sum(
            1 for t in texts
            if r43._valid_text(t) != want))

    r44 = load("test_wuse_r44")
    ly_refuse = [f"{h}{sep}key={r44._VALUE}"
                 for h in ("secretly", "masterly",
                           "soldierly", "kingly",
                           "priestly", "princely",
                           "queenly", "saintly",
                           "chiefly", "emperorly",
                           "friarly", "sovereignly")
                 for sep in ("_", "-", "")]
    add("r44-B2-ly-refuse", len(ly_refuse), sum(
        1 for t in ly_refuse if r44._valid_text(t)))
    ly_legal = [f"{h}_key={r44._VALUE}" for h in (
        "elderly", "lordly", "generally", "courtly",
        "privately", "publicly", "motherly", "worldly",
        "friendly")]
    add("r44-ly-legal+", len(ly_legal), sum(
        1 for t in ly_legal if not r44._valid_text(t)))
    design_legal = [f"{h}_key={r44._VALUE}" for h in (
        "jigsaw", "sibling", "courtly", "yearling",
        "fledgling", "rotation", "ambulance", "gallery",
        "ordinary", "doormat", "claycourt", "foodcourt",
        "championship", "fellowship", "friendship",
        "charity", "community", "population", "nation",
        "mission", "instrument", "testament", "agency",
        "company")]
    add("r44-B4-design-legal+", len(design_legal), sum(
        1 for t in design_legal
        if not r44._valid_text(t)))

    r45 = load("test_wuse_r45")
    subj = [t for root in r45._SUBJECT_ROOTS
            for t in r45._forms(root)]
    add("r45-holdout-subject", len(subj), sum(
        1 for t in subj if r45._valid_text(t)))
    legal = [t for root in r45._LEGAL_ROOTS
             for t in r45._forms(root)[:-1]]
    add("r45-holdout-legal", len(legal), sum(
        1 for t in legal if not r45._valid_text(t)))
    strong = [r45._forms(root)[-1]
              for root in r45._LEGAL_ROOTS]
    add("r45-holdout-strong-tail", len(strong), sum(
        1 for t in strong if r45._valid_text(t)))

    r46 = load("test_wuse_r46")
    for fam, cases in r46._families().items():
        add(fam, len(cases), sum(
            1 for text, want in cases
            if r46._valid_text(text) != want))

    # Attempt41 (B-TEST-R48) adds the seven generation
    # dimensions attempt40 lacked: fused plural weak
    # tails, bare whole-word forms, access/device
    # siblings, spelled-suffix payer instances,
    # department spelled-prefix full cardinal class,
    # -ally manner derivation and -ss legal stems, each
    # family counted separately for before/after counts
    # vs 446e9bf5.
    r48 = load("test_wuse_r48")
    for fam, cases in r48._families().items():
        add(fam, len(cases), sum(
            1 for text, want in cases
            if r48._valid_text(text) != want))

    # Attempt43 (B-TEST-R50) adds the generation
    # dimensions attempt42 lacked: separated plural
    # weak tails, compound spelled prefixes, tail
    # iteration depth>=3, access/device novel
    # siblings, -ness novel stems, bare -ss legal
    # whole words, -ically manner, plus an
    # independent holdout family.
    r50 = load("test_wuse_r50")
    for fam, cases in r50._families().items():
        add(fam, len(cases), sum(
            1 for text, want in cases
            if r50._valid_text(text) != want))

    print("| family | cases | bad |")
    print("|---|---|---|")
    for fam, cases, bad in rows:
        print(f"| {fam} | {cases} | {bad} |")
    print(f"| TOTAL (families overlap) | "
          f"{sum(c for _, c, _ in rows)} | "
          f"{sum(b for _, _, b in rows)} |")


if __name__ == "__main__":
    main()
