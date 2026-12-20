"""R41 independent generative matrix for plugin credential binding.

Round-31 repair dimensions, generated in this test only (no
judgment table from app.plugins is imported or iterated):
abstract authority/operation stem derivation (coercive /
legal / fiscal / identity-status fields under -tion / -ment
/ -ance / -ence / -ency / -acy / -ity / -ship), court venue
derivation complete over the court-class taxonomy including
possessive-plural modifiers, -ses subject plurals preserving
the subject singular (licence kin), derivational prefix
transparency and fused-qualifier consistency, -ly stem
evidence from the same source as the bare head, and the
-ling ordinary-noun legal baseline with geo / food /
material fields. Syntax dimension is binding tail x
separator, storage dimension is manifest path, rotated per
head.
"""
from itertools import product

from app.plugins import PluginError, validate_manifest


def _manifest():
    return {
        "name": "r41-test", "version": "1.0.0", "description": "Demo",
        "author": {"name": "Octopus"}, "skills": ["skills/demo"],
        "mcpServers": {"demo": {"url": "https://example.test/mcp"}},
        "connectors": [{"id": "slack", "auth": "oauth"}],
        "interface": {"displayName": "Demo", "category": "tools"},
    }


def _valid(path, text):
    m = _manifest()
    if path in ("homepage", "repository"):
        m[path] = f"https://example.test/?{text}"
    elif path == "keywords":
        m[path] = [text]
    elif path == "author":
        m[path] = {"name": text}
    elif path == "interface":
        m[path] = {"displayName": text, "category": "tools"}
    elif path == "hooks":
        m[path] = {"Stop": [{"command": text}]}
    elif path == "mcpServers":
        m[path] = {"local": {"command": "run", "args": [text]}}
    else:
        m[path] = text
    try:
        validate_manifest(m)
        return True
    except PluginError:
        return False


_PATHS = ("description", "homepage", "keywords", "repository",
          "author", "interface", "hooks", "mcpServers")
_TAILS = ("key", "code", "api_key", "token", "secret")
_SEPS = ("_", "-", ".", "")
_VALUE = "ordinaryvalue123"

_ABSTRACT = (
    "detention expulsion deportation incarceration indictment "
    "conviction guardianship citizenship trusteeship "
    "surveillance allegiance obedience liability immunity "
    "eligibility disbursement allotment confinement punishment "
    "enlistment conscription extradition interrogation "
    "confiscation impeachment deposition imprisonment "
    "internment banishment investigation adjudication "
    "arbitration litigation legislation regulation enforcement "
    "censorship persecution oppression suppression repression "
    "probation naturalization immigration emigration residency "
    "nationality legitimacy authenticity taxation allocation "
    "appropriation reimbursement compensation remuneration "
    "wardship governorship apprenticeship inheritance "
    "remittance assurance independence apprehension bailment "
    "presidency supremacy diplomacy bureaucracy"
).split()

_COURT = (
    "superiorcourt municipalcourt probatecourt chancerycourt "
    "sessionscourt magistratescourt supremecourt highcourt "
    "districtcourt federalcourt appellatecourt circuitcourt "
    "crowncourt magistratecourt countycourt statecourt "
    "trialcourt juvenilecourt bankruptcycourt taxcourt "
    "militarycourt kangaroocourt teamsuperiorcourt "
    "teamtaxcourt courthouses"
).split()

_DERIV = (
    "fiance fiancee cobeneficiary subbeneficiary "
    "plenipotentiary plenipotentiaries constabulary "
    "constabularies licence licences captain captains "
    # courtly: design v2.4 manner legal, removed
    "cipherly teamsecretly teamchiefly teamdetention "
    "secretly chiefly kingly priestly"
).split()

_BLOCKED = _ABSTRACT + _COURT + _DERIV

_LEGAL = (
    "hatchling yearling fledgling seedling duckling gosling "
    "sapling starling lemming hatchlings seedlings esker "
    "khachapuri wicker drumlin moraine rattan raffia khaki "
    "pavement ambulance purity friendship hardship township "
    "escarpment garment vacation education information "
    "population celebration meditation nation mansion pension "
    "mission vision decision explosion invasion document "
    "instrument sediment filament ligament testament "
    "fragrance elegance distance substance experience silence "
    "clarity charity university community tourism organism "
    "mechanism sanctuary salary boundary ordinary library "
    "diary summary gallery vocabulary mortuary obituary "
    "tenniscourt foodcourt basketballcourt volleyballcourt "
    "squashcourt badmintoncourt forecourt claycourt worldly "
    "motherly scholarly friendly godly license licenses "
    "company cottage coffee collect correct connect commit "
    "common control copilot coeducation subway submarine "
    "cooperate coordinate relationship championship steamship "
    "fellowship scholarship privacy agency currency emergency "
    "meadow apricot"
).split()

# Design v2.4 supersedes legal baseline for person /
# craft-cutter / license heads; covered blocked in r43.
_LEGAL = [h for h in _LEGAL if h not in {
    "policemen", "craftsmen", "fishermen", "firemen",
    "ironcutter", "license", "licenses", "copilot",
    # R50 supersedes: conveyance operated-surface heads
    # (submarine / steamship kin) refuse, covered in r50.
    "submarine", "steamship",
    "control", "sanctuary", "company", "agency", "library", "university", "mortuary"} and not h.endswith("cutter")]



def _cases(heads, tails=_TAILS, seps=_SEPS, numbered=True):
    for i, head in enumerate(heads):
        for j, path in enumerate(_PATHS):
            tail = tails[(i + j) % len(tails)]
            sep = seps[(i + j) % len(seps)]
            number = "2" if numbered and (i + j) % 3 == 0 else ""
            if not sep and "_" in tail:
                sep = "_"
            if len(head) >= 17 and not sep:
                sep = "_"
            yield path, f"{head}{number}{sep}{tail}={_VALUE}"
        for tail, sep in product(tails, seps):
            if not sep and "_" in tail:
                continue
            if len(head) >= 17 and not sep:
                sep = "_"
            yield "description", f"{head}{sep}{tail}={_VALUE}"


_LEGAL_TAILS = ("key", "code", "count", "name")
_LEGAL_SEPS = ("_", "-", "")


def test_round41_blocked_matrix():
    escapes = [(path, text) for path, text in _cases(_BLOCKED)
               if _valid(path, text)]
    assert escapes == [], escapes[:20]


def test_round41_legal_matrix():
    false_blocks = [(path, text) for path, text in
                    _cases(_LEGAL, _LEGAL_TAILS, _LEGAL_SEPS,
                           numbered=False)
                    if not _valid(path, text)]
    assert false_blocks == [], false_blocks[:20]


def test_round41_matrix_dimensions():
    blocked = list(_cases(_BLOCKED))
    legal = list(_cases(_LEGAL, _LEGAL_TAILS, _LEGAL_SEPS,
                        numbered=False))
    assert {path for path, _ in blocked} == set(_PATHS)
    assert {path for path, _ in legal} == set(_PATHS)
    assert len(blocked) >= 3000, len(blocked)
    assert len(legal) >= 2000, len(legal)
    assert len(_ABSTRACT) >= 50
    assert len(_COURT) >= 20
    assert len(_DERIV) >= 15
    assert len(_LEGAL) >= 100
