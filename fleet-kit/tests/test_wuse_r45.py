"""Attempt38 gate pack B-TEST-R46 (gates 1/2/4).

Gate 2 independent hold-out: roots below are predeclared
here (seed 20261219) and disjoint from the r37-r44 named
matrix roots and from the r43 hold-out roots. Every form
carries an explicit refuse/allow judgment: leading-digit,
spelled-number and depth-3 iterated-tail forms inherit
the base class (subject refuses, legal allows), the same
judgment the bare and trailing-numbered forms carry.
Gate 4 invariant examples pin the stated pipeline order.
Per-family before/after counts (gate 1/3) are produced
by fleet-kit/scripts/count_variant_families.py in one
full run per head; this file pins the after judgments.
"""
import random

from app.plugins import PluginError, validate_manifest

_VALUE = "ordinaryvalue123"
_HOLDOUT_SEED = 20261219


def _valid_text(text):
    try:
        validate_manifest({
            "name": "demo-plugin", "version": "1.0.0",
            "description": text,
            "author": {"name": "zixwei"}})
        return True
    except PluginError:
        return False


# Hold-out roots: person/authority class vs food/plant
# class, none of them a named r37-r44 matrix root.
_SUBJECT_ROOTS = ("ombudsman", "prefect", "alderman",
                  "bursar", "vicar", "rector")
_LEGAL_ROOTS = ("bergamot", "medlar", "damson",
                "tamarind", "quince", "hazelnut")


def _forms(root):
    return (
        f"{root}={_VALUE}",
        f"{root}_key={_VALUE}",
        # leading-digit: fused, separated, multi-digit
        f"2{root}_key={_VALUE}",
        f"2_{root}_key={_VALUE}",
        f"22{root}key={_VALUE}",
        f"9-{root}-key={_VALUE}",
        # spelled-number: fused and separated
        f"two{root}_key={_VALUE}",
        f"two_{root}_key={_VALUE}",
        f"seven{root}key={_VALUE}",
        f"three-{root}-key={_VALUE}",
        # depth-3 iterated tail: digit/plural and roman
        f"{root}-key2s2s2s={_VALUE}",
        f"{root}-keyiis={_VALUE}",
        f"{root}key2s2s2s={_VALUE}",
        f"{root}-keys2s2s={_VALUE}",
        # strong tail at depth 3 refuses for every base
        f"{root}-token2s2s2s={_VALUE}",
    )


def test_r45_holdout_leading_spelled_depth3():
    rng = random.Random(_HOLDOUT_SEED)
    cases = []
    for root in _SUBJECT_ROOTS:
        cases += [(t, False) for t in _forms(root)]
    for root in _LEGAL_ROOTS:
        # strong-tail form (last) refuses even for legal
        cases += [(t, False) for t in _forms(root)[-1:]]
        cases += [(t, True) for t in _forms(root)[:-1]]
    rng.shuffle(cases)
    bad = [(t, want) for t, want in cases
           if _valid_text(t) != want]
    assert bad == [], bad


def test_r45_depth3_whole_and_named():
    # Whole-name iterated tails refuse like the tail.
    for name in ("key2s2s2s", "keyiis", "token2s2s2s",
                 "secretsss", "auth2s2s2s",
                 "credential2s2s2s", "password2s2s2s",
                 "apikey2s2s2s", "api-key2s2s2s"):
        assert not _valid_text(f"{name}={_VALUE}"), name
    # Named depth-3 kin from attempt37, explicit judgment.
    assert not _valid_text(f"annulment-key2s2s2s={_VALUE}")
    assert not _valid_text(f"annulment-keyiis={_VALUE}")
    assert not _valid_text(f"magistrate-key2s2s2s={_VALUE}")
    assert _valid_text(f"apricot-key2s2s2s={_VALUE}")
    assert _valid_text(f"meadow-keyiis={_VALUE}")


def test_r45_leading_digit_equivalence():
    # Leading-digit numbering judges as trailing-digit
    # numbering, separated and fused, org instance incl.
    for name, want in (
            ("2department_key", False),
            ("2_department_key", False),
            ("department2_key", False),
            ("2kettle_key", False),
            ("2_meadow_key", True),
            ("2drawer_key", True),
            ("2_harbor_key", True),
            ("2_annulment_key", False),
            ("2_key", False),
            # protocol names allow by evidence class
            # (B4-R47: digit run + short stem, not
            # instance numbering)
            ("3des_key", True),
            ("2fa_code", True),
            ("8021x_code", True)):
        assert _valid_text(f"{name}={_VALUE}") is want, name


def test_r45_pipeline_invariant_examples():
    # Stage 1 semantic-subject refuse beats legal shape.
    assert not _valid_text(f"secretly_key={_VALUE}")
    assert not _valid_text(f"friarly_key={_VALUE}")
    # Stage 2 semantic-legal allow overrides legacy.
    assert _valid_text(f"courtly_key={_VALUE}")
    assert _valid_text(f"sibling_key={_VALUE}")
    assert _valid_text(f"jigsaw_key={_VALUE}")
    # Strong tail never reaches a stage-2 allow.
    assert not _valid_text(f"sibling_token={_VALUE}")
    assert not _valid_text(f"jigsaw_secret={_VALUE}")
    # -ly inherits stem class without being listed.
    assert not _valid_text(f"kingly_key={_VALUE}")
    assert _valid_text(f"motherly_key={_VALUE}")
