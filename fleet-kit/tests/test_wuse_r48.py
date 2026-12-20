"""Attempt41 gate pack: B2-R48 / B4-R48 / B-TEST-R48.

Generation dimensions the attempt40 author matrix lacked
(fix list 7876206289): fused plural weak tails, bare
whole-word forms, access/device siblings, spelled-suffix
payer instances, department spelled-prefix full cardinal
class, -ally manner derivation, -ss legal stems. Every
case carries an explicit refuse/allow judgment; the count
script reports these families per head for before/after
counts vs 446e9bf5. Delete-table regression families stay
the powered/device/fuel and r43/r44 legal families in the
count script. Real-device UNKNOWN.
"""
from app.plugins import PluginError, validate_manifest

_VALUE = "ordinaryvalue123"
_SEPS = ("_", "-", "")
_WEAK = ("key", "code")
# Full closed cardinal/ordinal class (B2-R48).
_SPELLED = ("one", "two", "three", "four", "five", "six",
            "seven", "eight", "nine", "ten", "eleven",
            "twelve", "thirteen", "fourteen", "fifteen",
            "sixteen", "seventeen", "eighteen", "nineteen",
            "twenty", "thirty", "forty", "fifty", "sixty",
            "seventy", "eighty", "ninety", "hundred",
            "thousand", "first", "second", "third",
            "fourth", "fifth", "sixth", "seventh",
            "eighth", "ninth", "tenth", "eleventh",
            "twelfth", "twentieth", "thirtieth",
            "hundredth")
_PAYER = ("tenant", "lodger", "renter")
# R50 supersedes: glass refuses (substance-container),
# bare s-final legal allows, -ness quality allows,
# separated plural weak tail refuses; covered in r50.
_S_FINAL_LEGAL = ("pass", "bus", "atlas", "lens",
                  "harness", "address", "congress",
                  "fortress", "mattress", "process",
                  "success", "excess", "compass", "grass",
                  "dress", "cross")
_ACCESS = ("interface", "screen", "gateway", "portal",
           "endpoint", "access", "floodlight", "scope",
           "xerox", "workspace", "console", "terminal",
           "monitor", "display", "keyboard",
           "panel", "desktop")
_ALLY = ("basically", "especially", "specifically",
         "automatically", "normally", "generally",
         "naturally", "usually", "really", "actually",
         "finally", "totally", "logically", "physically",
         "practically", "technically")
_LEGAL = ("apricot", "meadow", "bergamot")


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
    # Status / s-final bound-label subject family refuses
    # in every form (bare, weak tail, numbered, fused).
    fam["r48-status-subject"] = [
        (f"{b}{sep}{t}={_VALUE}", False)
        for b in ("status", "business") for sep in _SEPS
        for t in _WEAK] + [
        (f"{n}={_VALUE}", False) for n in (
            "status", "business", "status2", "status2_key",
            "statuskey", "business2_key", "businesskey",
            "status_keys", "status_codes")]
    # Descriptive s-final classification controls allow.
    fam["r48-s-final-descriptive-legal"] = [
        (f"{b}_key={_VALUE}", True)
        for b in ("class", "series", "species", "analysis",
                  "basis", "axis", "thesis", "crisis",
                  "news", "state")]
    # Dimension 1: fused plural weak tails (keys/codes x
    # bases x separators). Fused plural refuses for core /
    # s-final legal-face / payer bases; separated plural
    # judges the base; concrete legal bases allow fused.
    fam["r48-fused-plural-weak"] = [
        (f"{b}{t}s={_VALUE}", False)
        for b in _PAYER + _S_FINAL_LEGAL
        for t in _WEAK] + [
        (f"{b}_{t}s={_VALUE}", False)
        for b in _PAYER + ("glass", "harness", "congress")
        for t in _WEAK] + [
        (f"apricot_{t}s={_VALUE}", True)
        for t in _WEAK] + [
        (f"{b}{t}s={_VALUE}", True)
        for b in _LEGAL + ("basically",) for t in _WEAK]
    # Dimension 2: bare whole-word forms. Payer, s-final
    # and access/device bare bound names refuse like
    # their weak-tail forms; manner / descriptive /
    # concrete bare names allow.
    fam["r48-bare-whole-word"] = [
        (f"{b}={_VALUE}", False)
        for b in _PAYER + tuple(
            b for b in _ACCESS
            if b not in ("floodlight", "xerox")) + (
            "boss", "princess", "tenant2", "glass",
            "glass2", "tenanttwo", "lodgertwo")] + [
        (f"{b}={_VALUE}", True)
        for b in _LEGAL + _ALLY + _S_FINAL_LEGAL + (
            "department", "series", "state",
            "window", "instrument", "tool", "harness2")]
    # Dimension 3: access/device siblings refuse weak
    # tails in every separator form; layout / concrete
    # device-sense controls allow.
    fam["r48-access-device"] = [
        (f"{b}{sep}{t}={_VALUE}", False)
        for b in _ACCESS for sep in _SEPS for t in _WEAK] + [
        (f"{b}{sep}{t}={_VALUE}", True)
        for b in ("window", "dashboard", "instrument",
                  "tool", "jigsaw")
        for sep in ("_",) for t in _WEAK]
    # Dimension 4: spelled-suffix payer instances refuse
    # like digit instances; spelled suffix on legal /
    # manner / -ss bases allows.
    fam["r48-spelled-suffix-payer"] = [
        (f"{b}{n}{sep}{t}={_VALUE}", False)
        for b in _PAYER for n in _SPELLED
        for sep in ("_",) for t in _WEAK] + [
        (f"{b}{n}_key={_VALUE}", False)
        for b in ("department", "status", "interface",
                  "screen", "pass")
        for n in ("two", "three", "ten", "first")] + [
        (f"{b}{n}_key={_VALUE}", True)
        for b in _LEGAL + ("harness", "congress",
                           "basically")
        for n in ("two", "three", "ten", "first")] + [
        (f"glass{n}_key={_VALUE}", False)
        for n in ("two", "three", "ten", "first")]
    # Dimension 5: department spelled-prefix full
    # cardinal/ordinal class refuses; spelled prefix is
    # transparency for legal / payer / manner bases.
    fam["r48-department-spelled-prefix"] = [
        (f"{n}{sep}department{sep2}{t}={_VALUE}", False)
        for n in _SPELLED for sep in _SEPS
        for sep2 in ("_",) for t in _WEAK] + [
        (f"{n}_magistrate_key={_VALUE}", False)
        for n in _SPELLED] + [
        (f"{n}{sep}{b}{sep2}key={_VALUE}", True)
        for n in ("two", "three", "seven", "ten",
                  "twenty", "first", "hundred")
        for b in _LEGAL + _PAYER + ("basically",
                                    "congress",
                                    "harness")
        for sep in _SEPS for sep2 in ("_", "-")]
    # Spelled-payer legal face restored (B4-R48): spelled
    # prefix transparency allows, digit instance refuses.
    fam["r48-spelled-payer-legal"] = [
        (f"{n}{sep}{b}{sep2}{t}={_VALUE}", True)
        for n in ("two", "three", "seven", "ten",
                  "first")
        for b in _PAYER for sep in _SEPS
        for sep2 in ("_", "-") for t in _WEAK] + [
        (f"{b}2_key={_VALUE}", False) for b in _PAYER]
    # Dimension 6: -ally / -ically manner derivation
    # generation allows; person -ly controls refuse.
    fam["r48-ally-manner"] = [
        (f"{b}{sep}{t}={_VALUE}", True)
        for b in _ALLY for sep in _SEPS for t in _WEAK] + [
        (f"{b}_key={_VALUE}", False)
        for b in ("chiefly", "secretly", "kingly",
                  "nunly", "masterly", "soldierly",
                  "priestly", "princely", "queenly",
                  "saintly", "emperorly", "friarly",
                  "sovereignly")]
    # Dimension 7: -ss legal stems allow weak tails;
    # -ness derivation and person / authority -ss stems
    # refuse.
    fam["r48-ss-legal"] = [
        (f"{b}{sep}{t}={_VALUE}", True)
        for b in _S_FINAL_LEGAL for sep in _SEPS
        for t in _WEAK
        if not (b == "pass" and sep == "")] + [
        (f"{b}{sep}{t}={_VALUE}", False)
        for b in ("business", "witness", "princess",
                  "boss", "access", "glass")
        for sep in _SEPS for t in _WEAK] + [
        (f"{b}{sep}{t}={_VALUE}", True)
        for b in ("fitness", "darkness", "kindness")
        for sep in _SEPS for t in _WEAK]
    return fam


def test_r48_generation_dimensions():
    bad = []
    for family, cases in _families().items():
        bad += [(family, text, want)
                for text, want in cases
                if _valid_text(text) != want]
    assert bad == [], bad[:40]


def test_r48_pipeline_invariant_examples():
    # S-final bound-label subject in every form.
    assert not _valid_text(f"status_key={_VALUE}")
    assert not _valid_text(f"status={_VALUE}")
    assert _valid_text(f"class_key={_VALUE}")
    # Plural weak tail covers payer bases in every
    # separator form (R50 separator-transparent).
    assert not _valid_text(f"tenantkeys={_VALUE}")
    assert not _valid_text(f"tenant_keys={_VALUE}")
    # Access/device evidence class, no stem list.
    assert not _valid_text(f"interface_key={_VALUE}")
    assert not _valid_text(f"screen_code={_VALUE}")
    assert _valid_text(f"window_key={_VALUE}")
    # Spelled prefix full class vs payer transparency.
    assert not _valid_text(f"ten_department_key={_VALUE}")
    assert not _valid_text(f"first_department_key={_VALUE}")
    assert _valid_text(f"two_tenant_key={_VALUE}")
    assert not _valid_text(f"tenant2_key={_VALUE}")
    # Spelled suffix instance numbering.
    assert not _valid_text(f"tenantthree_key={_VALUE}")
    assert _valid_text(f"congresstwo_key={_VALUE}")
    # Bare whole-word consistency.
    assert not _valid_text(f"tenant={_VALUE}")
    assert not _valid_text(f"glass={_VALUE}")
    assert _valid_text(f"harness={_VALUE}")
    assert _valid_text(f"basically={_VALUE}")
    # -ally manner and -ss legal face.
    assert _valid_text(f"basically_key={_VALUE}")
    assert _valid_text(f"especiallykey={_VALUE}")
    assert _valid_text(f"harness_key={_VALUE}")
    assert _valid_text(f"congress_key={_VALUE}")
    assert not _valid_text(f"business_key={_VALUE}")
