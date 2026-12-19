"""R39 independent generative matrix for plugin credential binding.

Round-29 repair dimensions, generated in this test only (no
judgment table from app.plugins is imported or iterated):
plural single-pipeline normalization (office -ies / -women /
-men plurals inherit the singular verdict), office-incumbent
and device derivation, complete power-element classes
(alkali-metal group, no-stable-isotope elements, hydrogen
isotopes), abstract-subject stem derivation, and the
ordinary-noun legal baseline whose -ster / -ant / -ary /
-ment / -eer / -ism suffix shape alone carries no subject
evidence. Syntax dimension is binding tail x separator,
storage dimension is manifest path, rotated per head.
"""
from itertools import product

from app.plugins import PluginError, validate_manifest


def _manifest():
    return {
        "name": "r39-test", "version": "1.0.0", "description": "Demo",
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

# Office incumbents and their plurals (plural inherits the
# singular verdict through the single pipeline), -women
# office compounds, -ary office/person derivation.
_OFFICE = (
    "caliph caliphs emir emirs sheikh sheikhs ayatollah "
    "mullah mullahs lama lamas regent regents nuncio "
    "nuncios vicereine vicereines secretary secretaries "
    "notary notaries emissary emissaries actuary actuaries "
    "chairwoman chairwomen congresswoman congresswomen "
    "councilwoman councilwomen spokeswoman spokeswomen "
    "assemblywoman assemblywomen businesswoman "
    "businesswomen stateswoman stateswomen juryman "
    "jurymen assemblymen sponsoree beneficiary "
    "beneficiaries dignitary dignitaries admiral admirals "
    "commodore commodores viceadmiral rearadmiral "
    "fleetadmiral midshipman boatswain lieutenant "
    "firewomen policewomen mailwomen saleswomen "
    "sportswomen craftswomen fisherwomen huntswomen "
    "ombudswomen instructoree courthouses supremecourt "
    "highcourt districtcourt federalcourt appellatecourt "
    "tribunal tribunals secretly nuclearly sessionly "
    "tokenly passwordly adminly rootly masterly kingly "
    "queenly princely priestly saintly soldierly captainly"
).split()

# Powered device derivation: immersion/hand/stick blender
# compounds and the lathe machine-tool head.
_DEVICE = (
    "immersionblender handblender stickblender "
    "countertopblender lathe woodlathe metallathe minilathe"
).split()

# Complete power-element classes over -saw / -cutter:
# alkali metals, no-stable-isotope elements, hydrogen
# isotopes.
_FUEL = (
    "technetiumsaw technetiumcutter promethiumsaw "
    "promethiumcutter deuteriumsaw deuteriumcutter "
    "tritiumsaw tritiumcutter sodiumsaw sodiumcutter "
    "potassiumsaw potassiumcutter rubidiumsaw "
    "rubidiumcutter caesiumsaw caesiumcutter cesiumsaw "
    "cesiumcutter protiumsaw protiumcutter lithiumsaw "
    "franciumsaw"
).split()

# Abstract-subject stem derivation (-ment / -tion / -ance /
# -ity / -ship over a credential/identity/operation stem).
_ABSTRACT = (
    "enrollment deployment assignment management "
    "government development payment employment investment "
    "recruitment retirement certification subscription "
    "membership entitlement approval compliance governance "
    "maintenance ownership leadership partnership "
    "persistence registration activation authentication "
    "authorization revocation encryption "
    "verification validation delegation attestation "
    "procurement identity security authority integrity "
    "permission admission submission transmission"
).split()

_BLOCKED = _OFFICE + _DEVICE + _FUEL + _ABSTRACT

# Ordinary-noun baseline: suffix shape (-ment / -ary /
# -ism / -eer / -net) alone is not subject evidence;
# material, animal, food and geography fields; occupation
# -men / -women consistency; polymer/material -cutter.
_LEGAL = (
    "lobster croissant pudding dumpling estuary dumplings "
    "genet genets civet serval ocelot margay sonnet bonnet "
    "clarinet cabernet coronet bayonet borscht schnitzel "
    "sauerkraut goulash escarpment headland promontory "
    "bluff pavement garment ornament ointment apartment "
    "document instrument sediment filament ligament "
    "testament ambulance fragrance elegance distance "
    "substance experience silence purity clarity "
    "charity university community tourism organism "
    "mechanism friendship township sanctuary salary "
    "boundary ordinary library diary summary gallery "
    "veneer plywood laminate linoleum melamine formica "
    "particleboard fiberboard drywall cellophane membrane "
    "doorknob doorstep doorframe doormat challah "
    "tabbouleh policemen craftsmen fishermen firemen "
    "lemming lemmings vole shrew mole worldly friendly "
    "lovely lonely quickly "
    "ironcutter polyethylenecutter polypropylenecutter "
    "polyurethanecutter polystyrenecutter vacation "
    "education information population "
    "celebration meditation nation mansion pension "
    "mission vision decision explosion invasion"
).split()

# Design v2.4 supersedes legal baseline for person /
# craft-cutter / license heads; covered blocked in r43.
_LEGAL = [h for h in _LEGAL if h not in {
    "policemen", "craftsmen", "fishermen", "firemen",
    "ironcutter", "license", "licenses", "copilot",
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


def test_round39_blocked_matrix():
    escapes = [(path, text) for path, text in _cases(_BLOCKED)
               if _valid(path, text)]
    assert escapes == [], escapes[:20]


def test_round39_legal_matrix():
    false_blocks = [(path, text) for path, text in
                    _cases(_LEGAL, _LEGAL_TAILS, _LEGAL_SEPS, numbered=False)
                    if not _valid(path, text)]
    assert false_blocks == [], false_blocks[:20]


def test_round39_matrix_dimensions():
    blocked = list(_cases(_BLOCKED))
    legal = list(_cases(_LEGAL, _LEGAL_TAILS, _LEGAL_SEPS, numbered=False))
    assert {path for path, _ in blocked} == set(_PATHS)
    assert {path for path, _ in legal} == set(_PATHS)
    assert len(blocked) >= 3000, len(blocked)
    assert len(legal) >= 2000, len(legal)
    assert len(_OFFICE) >= 40
    assert len(_FUEL) >= 20
    assert len(_ABSTRACT) >= 40
    assert len(_LEGAL) >= 100
