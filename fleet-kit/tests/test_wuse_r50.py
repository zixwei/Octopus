"""Attempt43 gate pack: B2/B4/B-TEST-R50.

Generation dimensions the attempt42 author matrix
lacked (fix list 7881269974): separated plural weak
tails, compound spelled prefixes, tail iteration
depth>=3, access/device novel siblings, -ness novel
stems, bare -ss legal whole words, -ically manner.
Every case carries an explicit refuse/allow judgment;
the count script reports these families per head for
before/after counts vs 320aa095. R50 flips disclosed
in r46/r48/r41/test_plugins (separated plural, -ness,
bare -ss, glass, telescope/microscope/submarine
legal-baseline heads). Real-device UNKNOWN.
"""
from app.plugins import PluginError, validate_manifest

_VALUE = "ordinaryvalue123"
_SEPS = ("_", "-", "")
_WEAK = ("key", "code")
_PAYER = ("tenant", "lodger", "renter", "boarder")
_ACCESS_NOVEL = (
    "handset", "hub", "antenna", "satellite",
    "telescope", "microscope", "kiosk", "checkout",
    "vehicle", "aircraft", "submarine", "locomotive",
    "crane", "forklift")
_NESS = (
    "darkness", "kindness", "sadness", "weakness",
    "illness", "fitness", "goodness", "madness",
    "softness", "thickness", "freshness", "sweetness",
    "bitterness", "loneliness", "happiness",
    "readiness", "emptiness", "fullness")
_BARE_SS = (
    "harness", "address", "congress", "fortress",
    "mattress", "process", "success", "excess",
    "compass", "grass", "dress", "cross", "class",
    "pass", "press", "stress", "chess")


def _valid_text(text):
    try:
        validate_manifest({
            "name": "demo-plugin", "version": "1.0.0",
            "description": text,
            "author": {"name": "zixwei"}})
        return True
    except PluginError:
        return False


def _families():
    fam = {}
    # Separated plural weak tails refuse like fused,
    # separator-transparent (B2-R50).
    fam["r50-separated-plural-weak"] = [
        (f"{b}{sep}{t}s={_VALUE}", False)
        for b in _PAYER + ("occupant", "resident",
                           "harness", "congress", "pass")
        for sep in _SEPS for t in _WEAK] + [
        (f"{b}_{t}s={_VALUE}", True)
        for b in ("apricot", "meadow", "basically")
        for t in _WEAK]
    # Compound spelled prefixes parse compositionally
    # over the full closed cardinal/ordinal class.
    fam["r50-compound-spelled-prefix"] = [
        (f"{n}{sep}{b}_key={_VALUE}", False)
        for n in ("twentyone", "twentyfirst",
                  "onehundred", "twohundred",
                  "threehundred", "millionth",
                  "billionth", "twentysecond",
                  "thirtythree", "twotwo", "twentytwenty")
        for sep in _SEPS
        for b in ("department", "company", "agency",
                  "school", "office")] + [
        (f"{n}={_VALUE}", False) for n in (
            "twenty-one_department_key",
            "twenty_one_department_key",
            "twenty_twenty_department_key",
            "departmenttwentyone_key",
            "tenanttwentyone_key",
            "twentyone_company_key",
            "millionth_company_key")] + [
        (f"{n}_{b}_key={_VALUE}", True)
        for n in ("twentyone", "millionth", "fortytwo")
        for b in ("tenant", "occupant", "apricot")]
    # Org-subdivision weak tail, bare unchanged.
    fam["r50-org-subdivision"] = [
        (f"{b}{sep}{t}={_VALUE}", False)
        for b in ("department", "branch")
        for sep in _SEPS for t in _WEAK] + [
        (f"{b}={_VALUE}", True)
        for b in ("department", "company", "school",
                  "agency", "office")]
    # Access/device novel siblings by evidence class;
    # concrete legal controls allow.
    fam["r50-access-device-novel"] = [
        (f"{b}{sep}{t}={_VALUE}", False)
        for b in _ACCESS_NOVEL for sep in ("_", "")
        for t in _WEAK] + [
        (f"{b}_key={_VALUE}", True)
        for b in ("window", "dashboard", "instrument",
                  "tool", "jigsaw", "ambulance", "lamp",
                  "clock")]
    # Tail iteration depth>=3 to fixpoint.
    fam["r50-tail-depth3"] = [
        (f"{n}={_VALUE}", False) for n in (
            "tenant_key2s2s2s2s", "tenant_keyiisiis",
            "tenant_key2s2i2s", "tenant_keyss2s2s",
            "tenant_keytwo2s2s", "tenant_key2s2stwo",
            "tenant_keyi2s2s2s", "tenant_code2s2s2s2s",
            "lodger_key2s2s2s", "boarder2_key",
            "glass_key", "glasskey")] + [
        (f"{n}={_VALUE}", True) for n in (
            "apricot_key2s2s", "meadow_keys")]
    # -ness quality derivation legal; org/person
    # -ss controls refuse.
    fam["r50-ness-legal"] = [
        (f"{b}{sep}{t}={_VALUE}", True)
        for b in _NESS for sep in _SEPS
        for t in _WEAK] + [
        (f"{b}_key={_VALUE}", False)
        for b in ("business", "witness", "princess",
                  "boss", "access", "status")]
    # Bare -ss legal whole words on the same evidence
    # path as tail forms.
    fam["r50-bare-ss-legal"] = [
        (f"{b}={_VALUE}", True) for b in _BARE_SS] + [
        (f"{b}_key={_VALUE}", True) for b in _BARE_SS] + [
        ("press_key=" + _VALUE, True),
        ("glass=" + _VALUE, False),
        ("tenant=" + _VALUE, False),
        ("status=" + _VALUE, False)]
    # -ically manner derivation.
    fam["r50-ically-manner"] = [
        (f"{b}{sep}{t}={_VALUE}", True)
        for b in ("electronically", "chemically",
                  "optically", "magnetically")
        for sep in _SEPS for t in _WEAK] + [
        (f"{b}_key={_VALUE}", False)
        for b in ("chiefly", "secretly", "kingly")]
    # Payer-kin legal face under spelled/digit
    # transparency; office numbered workplace slot.
    fam["r50-payer-kin-legal"] = [
        (f"{n}={_VALUE}", True) for n in (
            "occupant_key", "resident_key",
            "inhabitant_key", "two_occupant_key",
            "two_resident_key", "twentyone_tenant_key",
            "millionth_tenant_key", "office2_key",
            "darkness_key")] + [
        (f"{n}={_VALUE}", False) for n in (
            "tenant2_key", "occupant2_key",
            "school2_key", "company2_key",
            "department2_key", "magistrate_key",
            "american_key")]
    # Independent holdout: novel stems in every new
    # generation dimension, not in the fix list.
    fam["r50-holdout"] = [
        (f"{n}={_VALUE}", False) for n in (
            "inhabitant_codes", "pass_keys",
            "fortytwo_department_key",
            "ninetyfirst_company_key",
            "twohundredfifty_school_key",
            "departmentfortytwo_key",
            "occupant_codeiisiis", "harness_key2s2s",
            "projector_key", "elevator_key",
            "booth_key", "ferry_key", "canoe_key",
            "periscope_key", "headset_key",
            "branchkey")] + [
        (f"{n}={_VALUE}", True) for n in (
            "apricot_codes", "fortytwo_tenant_key",
            "brightness_key", "sharpness_key",
            "smoothness_key", "bliss", "moss",
            "canvas", "dramatically_key",
            "chair_key", "table_key")]
    return fam


def test_r50_generation_dimensions():
    bad = []
    for family, cases in _families().items():
        bad += [(family, text, want)
                for text, want in cases
                if _valid_text(text) != want]
    assert bad == [], bad[:40]


def test_r50_pipeline_invariant_examples():
    # Separator-transparent plural/iterated weak tail.
    assert not _valid_text(f"tenant_keys={_VALUE}")
    assert not _valid_text(f"tenant-keys={_VALUE}")
    assert not _valid_text(f"tenantkeys={_VALUE}")
    assert not _valid_text(f"tenant_key2s2s2s2s={_VALUE}")
    assert _valid_text(f"tenant_key={_VALUE}")
    # Compositional spelled-number parsing.
    assert not _valid_text(
        f"twentyone_department_key={_VALUE}")
    assert not _valid_text(
        f"millionth_company_key={_VALUE}")
    assert _valid_text(f"twentyone_tenant_key={_VALUE}")
    assert not _valid_text(f"tenant2_key={_VALUE}")
    # Access/device evidence class, no stem list.
    assert not _valid_text(f"handset_key={_VALUE}")
    assert not _valid_text(f"vehicle_code={_VALUE}")
    assert _valid_text(f"window_key={_VALUE}")
    assert _valid_text(f"ambulance_key={_VALUE}")
    # Bare and tail form on one evidence path.
    assert _valid_text(f"harness={_VALUE}")
    assert _valid_text(f"harness_key={_VALUE}")
    assert not _valid_text(f"glass={_VALUE}")
    assert not _valid_text(f"glass_key={_VALUE}")
    assert _valid_text(f"darkness_key={_VALUE}")
    assert not _valid_text(f"business_key={_VALUE}")
    assert _valid_text(f"electronically_key={_VALUE}")
    assert _valid_text(f"occupant_key={_VALUE}")
    assert _valid_text(f"office2_key={_VALUE}")
    assert not _valid_text(f"department_key={_VALUE}")
    assert _valid_text(f"department={_VALUE}")
