"""R42 generative matrix: abstract authority field, court
venue derivation, prefix transparency, -ary/-ly/-ling
same-source evidence, sport/geology legal fields.
Generated in this test only; no judgment table imported.
Hold-out heads are same-class siblings not named in the
FAIL list. Regression dimension vs immediate parent is
recorded in the mapping (parent escapes/false-blocks)."""
from itertools import product
from app.plugins import PluginError, validate_manifest
_PATHS=("description","homepage","keywords","repository","author","interface","hooks","mcpServers")
_TAILS=("key","code","api_key","token","secret"); _SEPS=("_","-",".",""); _VALUE="ordinaryvalue123"
def _valid(path,text):
    m={"name":"r42-test","version":"1.0.0","description":"Demo","author":{"name":"Octopus"},"skills":["skills/demo"],"mcpServers":{"demo":{"url":"https://example.test/mcp"}},"connectors":[{"id":"slack","auth":"oauth"}],"interface":{"displayName":"Demo","category":"tools"}}
    if path in ("homepage","repository"): m[path]=f"https://example.test/?{text}"
    elif path=="keywords": m[path]=[text]
    elif path=="author": m[path]={"name":text}
    elif path=="interface": m[path]={"displayName":text,"category":"tools"}
    elif path=="hooks": m[path]={"Stop":[{"command":text}]}
    elif path=="mcpServers": m[path]={"local":{"command":"run","args":[text]}}
    else: m[path]=text
    try:
        validate_manifest(m); return True
    except PluginError:
        return False

_BLOCKED = (
    "acquittal sequestration garnishment injunction rendition "
    "annexation enactment promulgation ordinance sanction "
    "penalty levy jurisdiction treaty mandate oath verdict "
    "summons subpoena decree edict embargo mobilization "
    "demobilization remand culpability incumbency regency "
    "lieutenancy courtroom courtmartial vicechair cochair "
    "counterparty legionary revolutionary reactionary "
    "secretariat guardianly underling teamjurisdiction "
    "teamcourtroom jurisdiction2 treaty2 penalty2 courtroom2"
).split()
_HOLDOUT_BLOCKED = (
    "absolution commutation exoneration disbarment dissolution "
    "excommunication inauguration inquest jurisprudence "
    "mediation moratorium petition precedent prohibition "
    "quarantine rebellion recall recusal referendum "
    "rehabilitation repeal reprieve restitution secession "
    "sovereignty testimony veto writ appeal asylum censure "
    "citation coercion damages declaration defamation "
    "demotion dismissal exile franchise plea trial sentence"
).split()
_LEGAL = (
    "complement itinerary commentary documentary padelcourt "
    "futsalcourt obsidian schist scree rotation migration "
    "basalt granite marble slate shale pumice quartz "
    "feldspar mica talc gypsum sandstone flint chert gabbro "
    "rhyolite talus alluvium loess tenniscourt squashcourt "
    "hatchling yearling seedling worldly motherly scholarly"
).split()

def _cases(heads, tails=_TAILS, seps=_SEPS):
    for i, head in enumerate(heads):
        for j, path in enumerate(_PATHS):
            tail = tails[(i+j) % len(tails)]; sep = seps[(i+j) % len(seps)]
            if not sep and "_" in tail: sep = "_"
            yield path, f"{head}{sep}{tail}={_VALUE}"
        for tail, sep in product(tails, seps):
            if not sep and "_" in tail: continue
            yield "description", f"{head}{sep}{tail}={_VALUE}"

def test_r42_blocked():
    e=[c for c in _cases(_BLOCKED+_HOLDOUT_BLOCKED) if _valid(*c)]
    assert e==[], e[:20]
def test_r42_legal():
    f=[c for c in _cases(_LEGAL,("key","code","count","name"),("_","-","")) if not _valid(*c)]
    assert f==[], f[:20]
def test_r42_dims():
    assert len(list(_cases(_BLOCKED+_HOLDOUT_BLOCKED)))>=2000
    assert len(list(_cases(_LEGAL)))>=700
