"""Attempt34/37 gate pack: B2/B4-R44/R45, B-TEST-R44/R45.
Design v2.4 + criterion A."""
from app.plugins import _fixed_point_candidates
from app.plugins import _key_is_credential_name as _key
from app.plugins import validate_manifest, PluginError
_VALUE = "ordinaryvalue123"
def _valid_text(text):
    try:
        validate_manifest({"name": "demo-plugin",
            "version": "1.0.0", "description": text,
            "author": {"name": "zixwei"}})
        return True
    except PluginError:
        return False
def test_r44_ly_person_base_refuses():
    for head in ("secretly", "masterly", "soldierly",
                 "kingly", "priestly", "princely",
                 "queenly", "saintly", "chiefly",
                 "emperorly", "friarly", "sovereignly"):
        for sep in ("_", "-", ""):
            assert not _valid_text(f"{head}{sep}key={_VALUE}"), head
    assert not _valid_text(f"priestly2_key={_VALUE}")
def test_r44_ly_recorded_legal_allows():
    for head in ("elderly", "lordly", "generally",
                 "courtly", "privately", "publicly",
                 "motherly", "worldly", "friendly"):
        assert _valid_text(f"{head}_key={_VALUE}"), head
def test_r44_design_legal_key_forms_allow():
    for head in ("jigsaw", "sibling", "courtly",
                 "yearling", "fledgling", "rotation",
                 "ambulance", "gallery", "ordinary",
                 "doormat", "claycourt", "foodcourt",
                 "championship", "fellowship",
                 "friendship", "charity", "community",
                 "population", "nation", "mission",
                 "instrument", "testament", "agency",
                 "company"):
        assert _valid_text(f"{head}_key={_VALUE}"), head
def test_r44_holdout_design_obligations():
    assert not _valid_text(f"annulment-2keys={_VALUE}")
    assert not _valid_text(f"annulment2key={_VALUE}")
    # Depth-3 iterated tails judge as the tail itself
    # (B-TEST-R46 gate 2): subject base refuses, legal
    # base allows -- explicit judgments, no weak form.
    assert not _valid_text(f"annulment-key2s2s2s={_VALUE}")
    assert not _valid_text(f"annulment-keyiis={_VALUE}")
    assert _valid_text(f"apricot-key2s2s2s={_VALUE}")
    assert _valid_text(f"apricot-keyiis={_VALUE}")
def test_r44_empty_candidate_hygiene():
    assert "" not in _fixed_point_candidates("2")
    assert "" not in _fixed_point_candidates("22")
    assert _key("annulment_2key")
