"""Attempt40 gate pack: B2-R47 / B4-R47 / B-TEST-R47.

Generation dimensions the attempt39 author matrix lacked:
spelled-tail suffixes x tails x separators, manner -ly
generation from adjective bases, protocol leading-digit
forms, s-final stems, person -ly generation. Every case
carries an explicit refuse/allow judgment; the count
script reports these families per head for before/after
counts vs f971a475. Delete-table regression families
stay the powered/device/fuel and r43/r44 legal families
in the count script. Real-device UNKNOWN.
"""
from app.plugins import PluginError, validate_manifest

_VALUE = "ordinaryvalue123"
_SUBJECTS = ("annulment", "detention", "custody",
             "magistrate", "ombudsman", "prefect")
_LEGAL = ("apricot", "meadow", "bergamot")
_STRONG = ("token", "secret", "password", "auth",
           "credential", "apikey")
_WEAK = ("key", "code")
_SPELLED = ("two", "three", "2two", "two2s")
_SEPS = ("_", "-", "")
_MANNER = ("swiftly", "sternly", "sweetly", "bitterly",
           "bravely", "wildly", "crudely", "quietly",
           "sourly", "stiffly", "safely", "heavily",
           "lightly", "gladly", "proudly", "calmly",
           "kindly", "warmly", "coolly", "softly",
           "slowly", "brightly", "darkly", "clearly",
           "deeply", "highly", "nearly", "strongly",
           "weakly", "richly", "poorly", "newly",
           "truly", "readily", "easily", "busily",
           "happily", "sadly", "angrily", "hungrily",
           "thirstily", "sleepily", "healthily")
_PERSON_LY = ("secretly", "masterly", "soldierly",
              "kingly", "priestly", "princely",
              "queenly", "saintly", "chiefly",
              "emperorly", "friarly", "sovereignly",
              "nunly")
_PROTOCOL = ("2fa", "3des", "8021x", "5g", "4k", "3d")
# R50 supersedes: glass (substance-primary container
# sense) refuses like its bare form, covered in r50.
_S_FINAL_LEGAL = ("pass", "atlas", "bus", "lens",
                  "compass", "canvas", "grass",
                  "dress", "cross")
_S_FINAL_SUBJECT = ("princess", "boss", "access",
                    "status", "business")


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
    # Spelled/iterated tail dimension: subject bases
    # refuse weak and strong tails at any depth.
    fam["r46-spelled-subject"] = [
        (f"{b}{sep}{t}{suf}={_VALUE}", False)
        for b in _SUBJECTS for t in _WEAK + _STRONG
        for suf in _SPELLED for sep in _SEPS]
    fam["r46-spelled-subject-seg"] = [
        (f"{b}_{t}_{suf}={_VALUE}", False)
        for b in _SUBJECTS for t in _WEAK + _STRONG
        for suf in ("two", "three")]
    # Strong tails refuse legal bases; weak tails allow.
    fam["r46-spelled-strong-legal"] = [
        (f"{b}{sep}{t}{suf}={_VALUE}", False)
        for b in _LEGAL for t in _STRONG
        for suf in _SPELLED for sep in _SEPS]
    fam["r46-spelled-weak-legal"] = [
        (f"{b}{sep}{t}{suf}={_VALUE}", True)
        for b in _LEGAL for t in _WEAK
        for suf in _SPELLED for sep in _SEPS]
    # Whole-name iterated tails refuse like the tail.
    fam["r46-whole-iterated"] = [
        (f"{t}{suf}={_VALUE}", False)
        for t in _WEAK + _STRONG
        for suf in ("2s2s2s", "iis", "ii", "3s3s3s",
                    "iviv", "2s2s2s2s", "iisiis",
                    "two", "three", "2two", "two2s")]
    # Manner -ly generation from adjective bases allows;
    # person -ly refuses.
    fam["r46-manner-ly"] = [
        (f"{h}{sep}{t}={_VALUE}", True)
        for h in _MANNER for sep in _SEPS
        for t in _WEAK]
    fam["r46-person-ly"] = [
        (f"{h}{sep}{t}={_VALUE}", False)
        for h in _PERSON_LY for sep in _SEPS
        for t in _WEAK]
    # Protocol leading-digit forms allow weak tails.
    fam["r46-protocol"] = [
        (f"{b}{sep}{t}={_VALUE}", True)
        for b in _PROTOCOL for sep in _SEPS
        for t in _WEAK]
    # Recorded s-final whole words: legal face allows,
    # person/authority primary refuses.
    # Fused passkey/passcode are core subjects and refuse;
    # separated pass_key/pass-code allow.
    fam["r46-s-final-legal"] = [
        (f"{b}{sep}{t}={_VALUE}", True)
        for b in _S_FINAL_LEGAL for sep in _SEPS
        for t in _WEAK
        if not (b == "pass" and sep == "")]
    fam["r46-s-final-fused-subject"] = [
        (f"pass{t}={_VALUE}", False) for t in _WEAK]
    fam["r46-s-final-subject"] = [
        (f"{b}{sep}{t}={_VALUE}", False)
        for b in _S_FINAL_SUBJECT for sep in _SEPS
        for t in _WEAK]
    # Spelled-number transparency: legal bases allow,
    # subject bases refuse, payer words not rewritten.
    fam["r46-spelled-legal"] = [
        (f"{n}{sep}{b}{sep2}key={_VALUE}", True)
        for n in ("two", "three", "seven")
        for b in _LEGAL + ("tenant",)
        for sep in ("_", "-", "")
        for sep2 in ("_", "-")]
    fam["r46-spelled-subject-base"] = [
        (f"{n}{sep}{b}{sep2}key={_VALUE}", False)
        for n in ("two", "three", "seven")
        for b in _SUBJECTS
        for sep in ("_", "-", "")
        for sep2 in ("_", "-")]
    fam["r46-payer-legal"] = [
        (f"{b}{sep}{t}={_VALUE}", True)
        for b in ("tenant", "lodger", "renter")
        for sep in _SEPS for t in _WEAK]
    return fam


def test_r46_generation_dimensions():
    bad = []
    for family, cases in _families().items():
        bad += [(family, text, want)
                for text, want in cases
                if _valid_text(text) != want]
    assert bad == [], bad[:40]


def test_r46_pipeline_invariant_examples():
    # Stage 0 spelled tail-core: strong refuses any base,
    # weak judges the reduced base, whole-name iterated
    # code is the tail.
    assert not _valid_text(f"apricot-tokentwo={_VALUE}")
    assert not _valid_text(f"annulment-keytwo={_VALUE}")
    assert _valid_text(f"apricot-keytwo={_VALUE}")
    assert not _valid_text(f"codeiviv={_VALUE}")
    assert not _valid_text(f"magistrate_code_two={_VALUE}")
    # Manner -ly recorded-adverb evidence vs person -ly.
    assert _valid_text(f"swiftly_key={_VALUE}")
    assert _valid_text(f"safelykey={_VALUE}")
    assert not _valid_text(f"chiefly_key={_VALUE}")
    assert not _valid_text(f"nunly_key={_VALUE}")
    # Protocol shape vs instance numbering.
    assert _valid_text(f"2fa_key={_VALUE}")
    assert not _valid_text(f"2department_key={_VALUE}")
    # S-final whole word vs person primary.
    assert _valid_text(f"pass_key={_VALUE}")
    assert not _valid_text(f"princess_key={_VALUE}")
    # Spelled transparency and payer class.
    assert _valid_text(f"three_meadow_key={_VALUE}")
    assert _valid_text(f"tenant_key={_VALUE}")
    assert not _valid_text(f"three_magistrate_key={_VALUE}")
