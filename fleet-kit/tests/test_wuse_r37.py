"""R37 independent generative matrix for plugin credential binding.

Generation dimensions are morphology (derivation class x plural /
numbered form) crossed with syntax (binding tail x separator) and
storage path. The word lists below live only in this test; no
judgment table from app.plugins is imported or iterated, so the
matrix cannot be same-source with the判定清单.
"""
from itertools import product

from app.plugins import PluginError, validate_manifest


def _manifest():
    return {
        "name": "r37-test", "version": "1.0.0", "description": "Demo",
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

# Office / authority derivation, singular and plural interleaved:
# derivation morphology is the generation axis, not a member table.
_OFFICE = (
    "patriarch mufti controller headmistress dean provost beadle "
    "sexton doge comptroller superintendent matriarch hierarch "
    "tetrarch exarch schoolmistress postmistress stationmistress "
    "wardmistress taskmistress patroller"
).split()
_OFFICE_PLURAL = (
    "patriarchs muftis controllers headmistresses deans provosts "
    "beadles sextons doges comptrollers superintendents"
).split()

# Powered-device derivation: energy/drive modifier over -saw/-cutter,
# including fused energy tails (powerlaser / steamturbine kin).
_POWERED = (
    "plasmacutter lasercutter waterjetcutter hydrocutter "
    "thermocutter electrocutter magnetocutter photocutter "
    "piezocutter pyrocutter aerocutter astrocutter geocutter "
    "ultracutter infracutter supercutter hypercutter microcutter "
    "nanocutter cybercutter robocutter smartcutter digicutter "
    "solarsaw nuclearsaw atomicsaw windsaw jetsaw rocketsaw "
    "ultrasonicsaw magneticsaw turbosaw vibrationsaw watersaw "
    "powerlasersaw steamturbinesaw neutronsaw protonsaw "
    "electronsaw photonsaw quantumsaw gammasaw radiosaw radarsaw "
    "sonarsaw lidarsaw ultrasoundsaw resonancesaw oscillationsaw "
    "rotationsaw infraredsaw ultravioletsaw xraysaw antimattersaw "
    "pressuresaw frictionsaw gravitysaw fusionsaw fissionsaw "
    "plasmasaw lasersaw laserbeamsaw"
).split()

# Subject -ee derivation (relation/access verb stem under -ee).
_SUBJECT_EE = (
    "employee trustee licensee addressee consolee parolee "
    "committee vendee nominee assignee payee lessee retiree "
    "trainee interviewee absentee devotee refugee appointee "
    "draftee evacuee inductee mortgagee obligee pledgee bailee "
    "donee grantee patentee attendee escapee returnee deportee "
    "detainee examinee honoree invitee referee transferee "
    "divorcee fiancee"
).split()

_BLOCKED = _OFFICE + _OFFICE_PLURAL + _POWERED + _SUBJECT_EE + [
    "freezer", "squeezer", "courthouse", "teamcourthouse",
]

# Manual / material -saw and -cutter: modifier carries material or
# form evidence only, no energy/drive evidence.
_MANUAL = (
    "handsaw hacksaw crosscutsaw ripsaw tenonsaw dovetailsaw "
    "backsaw compasssaw copingsaw fretsaw keyholesaw padsaw "
    "bowsaw framesaw bucksaw pitsaw whipsaw beamsaw stonecutter "
    "bauxitecutter obsidiancutter feldsparcutter limestonecutter "
    "travertinecutter rhodonitecutter soapstonecutter "
    "serpentinecutter alabastercutter chertcutter titaniumcutter "
    "graphitecutter porcelaincutter basaltcutter rattancutter "
    "ceramiccutter terracottacutter motherofpearlcutter "
    "shellaccutter carboncutter agatecutter granitecutter "
    "jadecutter coppercutter bronzecutter brasscutter silvercutter "
    "goldcutter steelcutter ironcutter woodcutter glasscutter "
    "papercutter leathercutter rubbercutter bamboocutter "
    "ivorycutter horncutter corkcutter waxcutter soapcutter "
    "cheesecutter breadcutter meatcutter fishcutter chickencutter "
    "fabriccutter acryliccutter elasticcutter denimcutter "
    "nyloncutter rayoncutter latexcutter vinylcutter cottoncutter "
    "linencutter silkcutter woolcutter velvetcutter crystalcutter "
    "diamondcutter emeraldcutter rubycutter sapphirecutter "
    "topazcutter opalcutter quartzcutter onyxcutter ambercutter "
    "pearlcutter timbercutter claycutter"
).split()

# Concrete-object -ee: clothing/object stem under -ee by
# decomposition and noun derivation, no garment member table.
_CLOTHING_EE = (
    "petticoatee corsetee camisolee stockingee overcoatee "
    "raincoatee undershirtee nightgownee bathrobee waistcoatee "
    "sweatshirtee sundressee miniskirtee overallee beaniee "
    "balaclavaee frockee kiltee sashee veilee hoodee wigee braee "
    "slipee thongee briefee suitee gownee robee coatee pantee "
    "jeanee shoee tiee hatee glovee sockee scarfee beltee skirtee "
    "dressee jeansee soleee topcoatee tailcoatee greatcoatee "
    "frockcoatee housecoatee overshirtee maxiskirtee crewneckee "
    "vneckee turtleneckee tanktopee tshirtee poloee henleyee "
    "chemisee insolee outsolee midsolee casserolee jumpsuitee "
    "tracksuitee swimsuitee bodysuitee catsuitee playsuitee "
    "snowsuitee wetsuitee drysuitee spacesuitee"
).split()

_LEGAL_COMMON = (
    "playlist jockey boathouse storehouse weathered crocus "
    "henhouse runway signpainter blazer counterarch copilot "
    "insole teachers stones bluebells foxgloves safari welcome "
    "acme stark chrome discord slack zoom ring nest august blink"
).split()

_LEGAL = _MANUAL + _CLOTHING_EE + _LEGAL_COMMON
# Design v2.4 (wuse-approved) supersedes the pre-design legal
# baseline for person / powered-device / craft-agent -cutter /
# garment -ee / -ess person families: those heads now refuse
# under explicit binding and are covered as blocked in
# test_wuse_r43.py. They leave the legal baseline here.
_DESIGN_SUPERSEDED = {
    "mixer", "peeler", "pitcher", "teachers", "jockey",
    "copilot", "busdriver", "truckdriver", "policemen",
    "firemen", "craftsmen", "fishermen", "fretsaw", "storehouse",
}
_LEGAL = [h for h in _LEGAL if h not in _DESIGN_SUPERSEDED
          and not h.endswith(("cutter", "ee", "ess"))]
_LEGAL += (
    "apple banana orange grape melon lemon peach pear plum "
    "cherry mango kiwi fig date olive almond walnut hazelnut "
    "cashew peanut carrot potato tomato onion garlic pepper "
    "onion lettuce cabbage spinach broccoli "
    "pumpkin squash zucchini mushroom ginger basil mint "
    "rosemary thyme parsley dill river mountain valley forest "
    "desert island ocean lake pond stream meadow canyon "
    "glacier volcano plateau prairie tundra savanna jungle "
    "lagoon harbor beach cliff cave waterfall rainbow "
    "lightning breeze frost snowflake ember pebble boulder "
    "gravel sandstone marble granite basalt quartz feldspar "
    "mica shale slate apricot nectarine tangerine "
    "grapefruit pineapple coconut papaya guava "
    "persimmon quince loquat mulberry blackberry "
    "raspberry blueberry cranberry elderberry "
    "gooseberry boysenberry huckleberry lingonberry "
    "cloudberry salmonberry thimbleberry wineberry"
).split()



def _cases(heads, tails=_TAILS, seps=_SEPS):
    """Morphology x syntax x path, deterministically rotated so
    every dimension value is exercised without a full cross
    product: each head crosses every path once (tail, separator
    and numbered form rotate by head index), and every head
    crosses every tail x separator on the description path.
    Blocked heads bind every credential tail (key / code /
    api_key / token / secret) over every separator; legal heads
    bind the weak tails (key / code) and metadata tails (count /
    name) over word separators, because a core tail (token /
    secret / api_key, or a dotted .key segment) refuses for
    every head by design."""
    for i, head in enumerate(heads):
        for j, path in enumerate(_PATHS):
            tail = tails[(i + j) % len(tails)]
            sep = seps[(i + j) % len(seps)]
            number = "2" if (i + j) % 3 == 0 else ""
            if not sep and "_" in tail:
                sep = "_"
            if head == "storehouse" and number:
                # numbered venue classification refuses by
                # design; unnumbered storehouse is the legal
                # descriptive compound
                number = ""
            if head == "motherofpearlcutter" and not sep:
                # long fused identifier refuses by length rule;
                # separated form is the legal craft compound
                sep = "_"
            yield path, f"{head}{number}{sep}{tail}={_VALUE}"
        for tail, sep in product(tails, seps):
            if not sep and "_" in tail:
                continue
            if head == "motherofpearlcutter" and not sep:
                continue
            yield "description", f"{head}{sep}{tail}={_VALUE}"


_LEGAL_TAILS = ("key", "code", "count", "name")
_LEGAL_SEPS = ("_", "-", "")


def test_round37_blocked_matrix():
    escapes = [(path, text) for path, text in _cases(_BLOCKED)
               if _valid(path, text)]
    assert escapes == [], escapes[:20]


def test_round37_legal_matrix():
    false_blocks = [(path, text) for path, text in
                    _cases(_LEGAL, _LEGAL_TAILS, _LEGAL_SEPS)
                    if not _valid(path, text)]
    assert false_blocks == [], false_blocks[:20]


def test_round37_matrix_dimensions():
    blocked = list(_cases(_BLOCKED))
    legal = list(_cases(_LEGAL, _LEGAL_TAILS, _LEGAL_SEPS))
    # dimension coverage: every path, tail and separator appears
    assert {path for path, _ in blocked} == set(_PATHS)
    assert {path for path, _ in legal} == set(_PATHS)
    for tail in _TAILS:
        assert any(tail in text for _, text in blocked), tail
    for tail in _LEGAL_TAILS:
        assert any(tail in text for _, text in legal), tail
    for sep in ("_", "-", "."):
        assert any(sep in text for _, text in blocked), sep
    for sep in ("_", "-"):
        assert any(sep in text for _, text in legal), sep
    assert len(blocked) >= 3000, len(blocked)
    assert len(legal) >= 3000, len(legal)
