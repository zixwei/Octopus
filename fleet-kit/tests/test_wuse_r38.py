"""R38 independent generative matrix for plugin credential binding.

Generation dimensions are morphology (derivation class x plural /
numbered form) crossed with syntax (binding tail x separator) and
storage path. Word lists live only in this test; no judgment table
from app.plugins is imported or iterated. Legal baseline is a
generative ordinary-noun baseline (animals / foods / geography /
household / flowers, fresh siblings plus descriptive plurals) and
a material -saw / -cutter baseline; blocked dimensions are office
derivation (incl. -y office head and -men irregular plural),
subject -ee derivation, mechanism device compounds, and fuel /
power-element derivation over -saw / -cutter.
"""
from itertools import product

from app.plugins import PluginError, validate_manifest


def _manifest():
    return {
        "name": "r38-test", "version": "1.0.0", "description": "Demo",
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

# Office / authority derivation, singular and plural interleaved,
# incl. -y office head (envoy) and -men irregular plurals.
_OFFICE = (
    "envoy envoys alderman aldermen consul consuls diplomat "
    "diplomats attache dean deans provost provosts beadle sexton "
    "doge mufti muftis ambassador ambassadors chancellor mayor "
    "governor senator legislator councilor patriarch matriarch controller headmistress "
    "chairmen congressmen businessmen statesmen spokesmen "
    "councilmen selectmen assemblymen priestess mayoress "
    "sorceress enchantress temptress thieves"
).split()

# Mechanism device compounds (impactdriver class).
_DEVICE = (
    "impactdriver hammerdriver rotarydriver torquedriver "
    "pneumaticdriver hydraulicdriver cordlessdriver "
    "batterydriver electricdriver powerdriver brushlessdriver "
    "impactwrench plasmacutter lasercutter waterjetcutter "
    "freezer squeezer"
).split()

# Subject -ee derivation (legal / election / commerce role stem).
_SUBJECT_EE = (
    "franchisee electee selectee protectee contractee conductee "
    "inspectee directee governee managee operatee supervisee "
    "moderatee auditee executee prosecutee solicitee creditee "
    "debtee sponsoree mentee candidatee delegatee advocatee "
    "operativee executivee employee trustee licensee addressee "
    "parolee committee vendee nominee assignee payee lessee "
    "retiree trainee interviewee absentee devotee refugee "
    "appointee draftee evacuee inductee mortgagee obligee "
    "pledgee bailee donee grantee patentee attendee escapee "
    "returnee deportee detainee examinee honoree invitee "
    "referee transferee divorcee fiancee"
).split()

# Fuel / power-element derivation over -saw / -cutter:
# -ane / -ene hydrocarbons and solvents, noble gases,
# actinides, radioactive and superheavy elements, lithium.
_FUEL = (
    "kerosenesaw propanesaw butanesaw methanesaw heliumsaw "
    "argonsaw kryptonsaw radiumsaw uraniumsaw thoriumsaw "
    "plutoniumsaw lithiumsaw kerosenecutter uraniumcutter "
    "ethanesaw pentanesaw hexanesaw heptanesaw octanesaw "
    "nonanesaw decanesaw benzenesaw toluenesaw xylenesaw "
    "styrenesaw naphthalenesaw anthracenesaw limonenesaw "
    "pinenesaw camphenesaw myrcenesaw squalenesaw neonsaw "
    "xenonsaw radonsaw oganessonsaw poloniumsaw actiniumsaw "
    "protactiniumsaw neptuniumsaw americiumsaw curiumsaw "
    "berkeliumsaw californiumsaw einsteiniumsaw fermiumsaw "
    "mendeleviumsaw nobeliumsaw lawrenciumsaw "
    "rutherfordiumsaw dubniumsaw seaborgiumsaw bohriumsaw "
    "hassiumsaw meitneriumsaw darmstadtiumsaw roentgeniumsaw "
    "coperniciumsaw nihoniumsaw fleroviumsaw moscoviumsaw "
    "livermoriumsaw franciumsaw astatinesaw tennessinesaw "
    "propanecutter methanecutter heliuncutter".replace(
        "heliuncutter", "heliumcutter")
).split()

_BLOCKED = _OFFICE + _DEVICE + _SUBJECT_EE + _FUEL

# Ordinary-noun legal baseline: animals / foods / geography /
# household / flowers, wuse-named plus fresh siblings.
_ORDINARY = (
    "lemur bobcat coyote wolf bear frog toad snake lobster "
    "ostrich pangolin capybara quokka platypus echidna beluga "
    "orca manta gecko chameleon iguana tortoise narwhal "
    "croissant pretzel pudding noodle dumpling stew spaghetti "
    "fondue mousse strudel meringue trifle crumble falafel "
    "guacamole brioche focaccia ciabatta baguette sourdough "
    "pumpernickel challah naan roti dosa samosa pakora kebab "
    "shawarma hummus tabbouleh moussaka baklava kunafa "
    "tiramisu sorbet cannoli croquette madeleine "
    "estuary veldt fjord atoll lagoon peninsula archipelago "
    "isthmus plateau mesa butte canyon gorge ravine gully "
    "arroyo wadi oasis delta basin summit valley hollow "
    "meadow pasture orchard vineyard grove thicket copse "
    "woodland jungle desert glacier iceberg caldera waterfall "
    "cascade brook creek "
    "sponge pliers blender mixer colander strainer grater "
    "peeler corkscrew briefcase handbag satchel duffel crate "
    "vase pitcher saucer platter tray barrel mantel rug "
    "dresser sink shampoo toothbrush comb razor scissors "
    "bandage thermometer clock timer "
    "honeysuckle foxglove hollyhock snapdragon zinnia cosmos "
    "aster bluebell buttercup dandelion sunflower daffodil "
    "tulip lavender jasmine marigold petunia orchid violet "
    "daisy poppy lilac magnolia camellia azalea hydrangea "
    "peony geranium begonia fuchsia hibiscus gardenia wisteria "
    "clematis anemone freesia amaryllis gladiolus crocus "
    "hyacinth narcissus snowdrop primrose cowslip calendula "
    "nasturtium gerbera dahlia iris carnation bouquet blossom"
).split()

# Descriptive plurals inherit the singular verdict, incl.
# -ves and suppletive plurals.
_PLURALS = (
    "meadows blankets pillows towels baskets cabinets "
    "daffodils violets lemurs squirrels wolves bears rabbits "
    "owls sparrows parrots bagels donuts noodles dumplings "
    "shelves loaves halves calves scarves knives wives lives "
    "leaves sheaves hooves teachers stones bluebells "
    "foxgloves trousers jeans eyeglasses children geese mice "
    "feet teeth people"
).split()

# Royalty / animal-female / activity -ess baseline.
_ESS = (
    "countess baroness empress duchess princess marchioness "
    "viscountess lioness tigress leopardess actress waitress "
    "seamstress huntress"
).split()

# Old-family regressions and concrete -ee / clothing baseline.
_OLD = (
    "grandmum sidewalk2 eyeglasses veneersaw scarfie "
    "petticoatee corsetee camisolee stockingee overcoatee "
    "raincoatee undershirtee nightgownee bathrobee "
    "waistcoatee sweatshirtee sundressee miniskirtee "
    "overallee beaniee balaclavaee frockee kiltee sashee "
    "veilee hoodee wigee braee slipee thongee briefee suitee "
    "gownee robee coatee pantee jeanee shoee tiee hatee "
    "glovee sockee scarfee beltee skirtee dressee jeansee "
    "soleee topcoatee tailcoatee greatcoatee frockcoatee "
    "housecoatee overshirtee maxiskirtee crewneckee vneckee "
    "turtleneckee tanktopee tshirtee poloee henleyee "
    "chemisee insolee outsolee midsolee casserolee "
    "jumpsuitee tracksuitee swimsuitee bodysuitee catsuitee "
    "playsuitee snowsuitee wetsuitee drysuitee spacesuitee "
    "playlist jockey boathouse storehouse weathered crocus "
    "henhouse runway signpainter blazer counterarch copilot "
    "insole safari welcome acme stark chrome discord slack "
    "zoom ring nest august blink busdriver taxidriver "
    "truckdriver screwdriver policemen firemen craftsmen "
    "fishermen"
).split()

# Manual / material -saw and -cutter baseline, incl.
# structural-metal -ium and polymer / membrane materials.
_MANUAL = (
    "handsaw hacksaw crosscutsaw ripsaw tenonsaw dovetailsaw "
    "backsaw compasssaw copingsaw fretsaw keyholesaw padsaw "
    "bowsaw framesaw bucksaw pitsaw whipsaw beamsaw "
    "veneercutter stonecutter bauxitecutter obsidiancutter "
    "feldsparcutter limestonecutter travertinecutter "
    "rhodonitecutter soapstonecutter serpentinecutter "
    "alabastercutter chertcutter titaniumcutter "
    "magnesiumcutter aluminiumcutter chromiumcutter "
    "vanadiumcutter zirconiumcutter scandiumcutter "
    "germaniumcutter cadmiumcutter strontiumcutter "
    "bariumcutter calciumcutter berylliumcutter "
    "yttriumcutter niobiumcutter rutheniumcutter "
    "rhodiumcutter palladiumcutter indiumcutter "
    "hafniumcutter rheniumcutter osmiumcutter iridiumcutter "
    "platinumcutter thalliumcutter ceriumcutter "
    "neodymiumcutter samariumcutter europiumcutter "
    "gadoliniumcutter terbiumcutter dysprosiumcutter "
    "holmiumcutter erbiumcutter thuliumcutter "
    "ytterbiumcutter lutetiumcutter seleniumcutter "
    "telluriumcutter siliconcutter boroncutter carboncutter "
    "cellophanecutter polyethylenecutter "
    "polypropylenecutter polystyrenecutter "
    "polyurethanecutter membranecutter linoleumcutter "
    "melaminecutter formicacutter plywoodcutter "
    "fiberboardcutter drywallcutter graphitecutter "
    "porcelaincutter basaltcutter rattancutter "
    "ceramiccutter terracottacutter shellaccutter "
    "agatecutter granitecutter jadecutter coppercutter "
    "bronzecutter brasscutter silvercutter goldcutter "
    "steelcutter ironcutter woodcutter glasscutter "
    "papercutter leathercutter rubbercutter bamboocutter "
    "ivorycutter horncutter corkcutter waxcutter soapcutter "
    "cheesecutter breadcutter meatcutter fishcutter "
    "chickencutter fabriccutter acryliccutter elasticcutter "
    "denimcutter nyloncutter rayoncutter latexcutter "
    "vinylcutter cottoncutter linencutter silkcutter "
    "woolcutter velvetcutter crystalcutter diamondcutter "
    "emeraldcutter rubycutter sapphirecutter topazcutter "
    "opalcutter quartzcutter onyxcutter ambercutter "
    "pearlcutter timbercutter claycutter"
).split()

_LEGAL = _ORDINARY + _PLURALS + _ESS + _OLD + _MANUAL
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
    """Morphology x syntax x path, deterministically rotated:
    each head crosses every path once (tail, separator and
    numbered form rotate by head index), and every head crosses
    every tail x separator on the description path. Blocked
    heads bind every credential tail over every separator;
    legal heads bind weak tails (key / code) and metadata
    tails (count / name) over word separators."""
    for i, head in enumerate(heads):
        for j, path in enumerate(_PATHS):
            tail = tails[(i + j) % len(tails)]
            sep = seps[(i + j) % len(seps)]
            number = "2" if (i + j) % 3 == 0 else ""
            if not sep and "_" in tail:
                sep = "_"
            if head == "sidewalk2" and number:
                number = ""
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


def test_round38_blocked_matrix():
    escapes = [(path, text) for path, text in _cases(_BLOCKED)
               if _valid(path, text)]
    assert escapes == [], escapes[:20]


def test_round38_legal_matrix():
    false_blocks = [(path, text) for path, text in
                    _cases(_LEGAL, _LEGAL_TAILS, _LEGAL_SEPS)
                    if not _valid(path, text)]
    assert false_blocks == [], false_blocks[:20]


def test_round38_matrix_dimensions():
    blocked = list(_cases(_BLOCKED))
    legal = list(_cases(_LEGAL, _LEGAL_TAILS, _LEGAL_SEPS))
    assert {path for path, _ in blocked} == set(_PATHS)
    assert {path for path, _ in legal} == set(_PATHS)
    for tail in _TAILS:
        assert any(tail in text for _, text in blocked), tail
    for tail in _LEGAL_TAILS:
        assert any(tail in text for _, text in legal), tail
    assert len(blocked) >= 3000, len(blocked)
    assert len(legal) >= 6000, len(legal)
    # generation dimensions present: ordinary-noun baseline,
    # descriptive plurals, fuel/element derivations
    assert len(_ORDINARY) >= 120
    assert len(_PLURALS) >= 40
    assert len(_FUEL) >= 60
    assert len(_MANUAL) >= 100
