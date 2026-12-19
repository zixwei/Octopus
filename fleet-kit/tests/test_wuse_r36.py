"""R36 independent semantic-class matrix for plugin credential binding."""
from itertools import product

import pytest

from app.plugins import (
    PluginError,
    _CLOTHING_CONCEPTS,
    _DESCRIPTIVE_CONCEPTS,
    _DESCRIPTIVE_QUALIFIERS,
    _OFFICE_ROLE_HEADS,
    _R36_CLOTHING_EE_STEMS,
    _R36_POWERED_SAW_MODIFIERS,
    validate_manifest,
)


def _manifest():
    return {
        "name": "r36-test", "version": "1.0.0", "description": "Demo",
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


def test_round36_blocked_legal_and_heldout_matrix():
    # Generation axes are explicitly syntax/storage dimensions, not entries
    # from judgment member tables. Enforce disjointness against every added
    # taxonomy: paths, separators, binding carriers, numeric marker and scalar
    # value are independently specified and cannot leak class members.
    class_members = (_OFFICE_ROLE_HEADS | _R36_POWERED_SAW_MODIFIERS
                     | _R36_CLOTHING_EE_STEMS)
    syntax_dimensions = (set(_PATHS) | set(_SEPS) | set(_TAILS)
                         | {"", "2", _VALUE})
    assert syntax_dimensions.isdisjoint(class_members)
    blocked_count = 0
    for head, number, tail, sep, path in product(
            _OFFICE_ROLE_HEADS, ("", "2"), _TAILS, _SEPS, _PATHS):
        if not sep and "_" in tail:
            continue  # no identifier boundary between lexical subject and carrier
        key = f"{head}{number}{sep}{tail}"
        assert not _valid(path, f"{key}={_VALUE}"), (head, number, tail, sep, path)
        blocked_count += 1

    saw_count = 0
    for modifier, number, tail, path in product(
            _R36_POWERED_SAW_MODIFIERS, ("", "2"), _TAILS[:3], _PATHS):
        if "_" in tail and tail == "api_key":
            continue
        key = f"{modifier}saw{number}_{tail}"
        assert not _valid(path, f"{key}={_VALUE}"), (key, path)
        saw_count += 1
    blocked_count += saw_count

    legal_count = 0
    for stem, number, tail, path in product(
            _CLOTHING_CONCEPTS, ("", "2"),
            ("key", "code", "count", "name"), _PATHS):
        key = f"{stem}ee{number}_{tail}"
        assert _valid(path, f"{key}={_VALUE}"), (key, path)
        legal_count += 1

    # New ordinary material/object words, deliberately not members of the
    # descriptive concept/qualifier tables, paired with productive -cutter.
    modifiers = (
        "bauxite", "obsidian", "feldspar", "limestone", "travertine",
        "rhodonite", "soapstone", "serpentine", "alabaster", "chert",
        "titanium", "graphite", "porcelain", "basalt", "rattan",
        "ceramic", "terracotta", "motherofpearl", "shellac", "carbon",
    )
    for mod in modifiers:
        assert mod not in _DESCRIPTIVE_CONCEPTS
        assert mod not in _DESCRIPTIVE_QUALIFIERS
        for number, tail, path in product(
                ("", "2"), ("key", "code", "count", "name"), _PATHS):
            key = f"{mod}cutter{number}_{tail}"
            assert _valid(path, f"{key}={_VALUE}"), (key, path)
            legal_count += 1

    assert blocked_count >= 700, blocked_count
    assert legal_count >= 800, legal_count

    # Untuned hold-out: terms absent from the added R36 classes. These are
    # validated with the same syntax but were not used to construct them.
    hold_block = (
        "judge_key", "warden_code", "registrar_api_key",
        "cordlesssaw_key", "circularsaw_code",
    )
    hold_legal = (
        "vestee_key", "jacketee_count", "scarfie_code", "agatecutter_key",
        "rattancutter_code",
    )
    assert not (set(x.rsplit("_", 1)[0] for x in hold_block[:3])
                & _OFFICE_ROLE_HEADS)
    assert not ({"vest", "jacket"} & _R36_CLOTHING_EE_STEMS)
    escapes = [x for x in hold_block if _valid("description", f"{x}={_VALUE}")]
    false_blocks = [x for x in hold_legal
                    if not _valid("description", f"{x}={_VALUE}")]
    assert escapes == [], escapes
    assert false_blocks == [], false_blocks
