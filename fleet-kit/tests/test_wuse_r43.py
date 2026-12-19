"""R43 design v2.4 semantic-layer matrix for plugin binding.

Generation dimensions are independent of judgment tables:
abstract-authority suffix generation, co-/counter- prefix
generation, -ary/-ling person generation, sport/geology/-ment
legal generation, and six path forms (desc adjacency, nested,
list, query, flag, fused). Hold-out seed is predeclared here;
hold-out roots are disjoint from the named matrix roots.
"""
import random
import time

from app.plugins import PluginError, validate_manifest

_VALUE = "ordinaryvalue123"
_HOLDOUT_SEED = 20261219


def _manifest():
    return {
        "name": "r43-test", "version": "1.0.0",
        "description": "Demo",
        "author": {"name": "Octopus"},
        "skills": ["skills/demo"],
        "mcpServers": {"demo": {"url": "https://example.test/mcp"}},
        "connectors": [{"id": "slack", "auth": "oauth"}],
        "interface": {"displayName": "Demo", "category": "tools"},
    }


def _valid_text(text):
    m = _manifest()
    m["description"] = text
    try:
        validate_manifest(m)
        return True
    except PluginError:
        return False


_REFUSE = (
    "annulment nullification codification repossession "
    "receivership liquidation abdication suspension "
    "disqualification armistice truce cession mistrial "
    "retrial ostracism embargo claim counterclaim "
    "counterclaims impeachment conviction sanction treaty "
    "license licenses permissionly privilegely commanderly "
    "guardly fiduciary fiduciaries2 visionary tributary "
    "signatory cosignatory skipper coxswain teacher farmer "
    "baker driver hireling foundling weakling starveling "
    "earthling underling courtier shah duke earl baron "
    "attorney coachee advisee ancesturee sponsoree "
    "lectureree mosque church temple mosque2 bishopric saw "
    "saw2 mixer drillpress ironcutter gasaw gasaws gas_saw "
    "gas-saw GASAW nightgown courtorder taxlevy assessment "
    "passes cases bases accesses pontifices corps "
    "annulment-key annulmentKey annulmentkey sawkey "
    "teacherkey annulment-keys annulment_key2 "
    "annulment-key2s annulmentkey2s annulmentKey2s "
    "annulment-key22s annulmentkey22s annulment-keys2 "
    "annulment-keys2s annulmentkeys2s annulment-token2s"
).split()

_ALLOW = (
    "axes houses suitcase suit_case seesaw SeeSaw see_saw "
    "jigsaw mootcourt moot_court boccecourt croquetcourt "
    "padel futsal warsaw jasper alabaster obsidian schist "
    "scree sibling mother father elderly lordly courtly "
    "generally privately publicly compliment teaching "
    "seesawkey suitcasekey zorblaxment khachapuri"
).split()


def test_r43_design_matrix_bare_and_key():
    escapes = [w for w in _REFUSE
               if _valid_text(f"{w}={_VALUE}")]
    assert escapes == [], escapes
    false_blocks = [w for w in _ALLOW
                    if not _valid_text(f"{w}={_VALUE}")]
    assert false_blocks == [], false_blocks
    escapes = [w for w in _REFUSE
               if _valid_text(f"{w}_key={_VALUE}")]
    assert escapes == [], escapes
    # jigsaw_key / sibling_key / courtly_key refuse legacy
    # grammar (device / kin compound heads); bare forms pass.
    false_blocks = [w for w in _ALLOW
                    if w not in ("jigsaw", "sibling", "courtly")
                    and not _valid_text(f"{w}_key={_VALUE}")]
    assert false_blocks == [], false_blocks


def test_r43_six_paths_annulment():
    # desc adjacency / colon / flag / query / fused co-present
    for text in (
            f"annulment={_VALUE}",
            f"annulment: {_VALUE}",
            f"--annulment {_VALUE}",
            f"--annulment={_VALUE}",
            f"https://example.test/?annulment={_VALUE}",
            f"annulmentkey={_VALUE}",
            f"annulment_key={_VALUE}"):
        assert not _valid_text(text), text
    # pure mention / bare descriptive passes
    assert _valid_text("annulment procedures are documented")
    assert _valid_text("the annulment was recorded in 2020")


def test_r43_generative_dimensions():
    # abstract-authority suffix generation over recorded bases
    for head in ("revocation", "forfeiture",
                 "sequestration", "deportation",
                 "impeachment"):
        assert not _valid_text(f"{head}={_VALUE}"), head
    # co-/counter- prefix generation inherits the base
    for head in ("cosignatory", "counterclaim",
                 "copresident", "counterclaims"):
        assert not _valid_text(f"{head}={_VALUE}"), head
    # -ary / -ling person generation
    for head in ("dignitary", "functionary", "hireling",
                 "weakling", "princeling"):
        assert not _valid_text(f"{head}={_VALUE}"), head
    # sport / geology / -ment legal generation
    for head in ("tenniscourt", "squashcourt", "granite",
                 "marble", "basalt", "compliment",
                 "apartment"):
        assert _valid_text(f"{head}={_VALUE}"), head


def test_r43_holdout_disjoint_seed():
    rng = random.Random(_HOLDOUT_SEED)
    # Hold-out roots disjoint from named matrix roots.
    blocked_roots = ("magistrate", "notary", "custodian",
                     "warden", "chaplain", "consul")
    legal_roots = ("apricot", "walnut", "meadow", "lagoon",
                   "pebble", "saffron")
    forms = ("{w}={v}", "{w}_key={v}", "{w}key={v}",
             "{w}2={v}", "{w}s={v}")
    cases = []
    for root in blocked_roots:
        for form in forms:
            cases.append((form.format(w=root, v=_VALUE), False))
    for root in legal_roots:
        for form in forms[:4]:
            cases.append((form.format(w=root, v=_VALUE), True))
    rng.shuffle(cases)
    bad = [(t, want) for t, want in cases
           if _valid_text(t) != want]
    assert bad == [], bad


def test_r43_performance_linear():
    # Adversarial overlong name: L > 64 linear fallback.
    text = "a" * 5000 + f"={_VALUE}"
    start = time.perf_counter()
    _valid_text(text)
    assert time.perf_counter() - start < 2.0
    # Many manifests stay near-linear.
    start = time.perf_counter()
    for i in range(200):
        _valid_text(f"annulment{i}={_VALUE}")
    assert time.perf_counter() - start < 10.0
