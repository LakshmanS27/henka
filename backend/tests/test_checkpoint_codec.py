"""The graph's barrier sets round-trip without constructor deserialization."""

import math

import pytest
from henka_backend.persistence.ai_checkpoints import JSONSerializer


def test_graph_containers_and_tag_shaped_untrusted_dictionaries_round_trip():
    serializer = JSONSerializer()
    source = {
        "barrier": {"dependency_investigator", "test_analyst"},
        "tuple": ("branch", frozenset({1, 2})),
        "source": {"encoding_version": 1, "value": ["set", ["payload"]]},
        "tags": ["dict", [["__type__", ["scalar", "set"]]]],
        "null": None,
    }
    restored = serializer.loads_typed(serializer.dumps_typed(source))
    assert restored == source
    assert type(restored["barrier"]) is set
    assert type(restored["tuple"]) is tuple
    assert type(restored["tuple"][1]) is frozenset
    assert type(restored["source"]) is dict
    assert type(restored["tags"]) is list


def test_checkpoint_encoding_is_canonical_for_unordered_graph_values():
    serializer = JSONSerializer()
    left = {"barrier": {"tests", "dependencies"}, "mapping": {"b": 2, "a": 1}}
    right = {"mapping": {"a": 1, "b": 2}, "barrier": {"dependencies", "tests"}}
    assert serializer.dumps_typed(left) == serializer.dumps_typed(right)


@pytest.mark.parametrize("value", [object(), {1: "key"}, math.nan, math.inf])
def test_checkpoint_codec_rejects_nonportable_or_executable_types(value):
    with pytest.raises((TypeError, ValueError)):
        JSONSerializer().dumps_typed(value)


@pytest.mark.parametrize(
    "value",
    [
        b'{"encoding_version": 2, "value": null}',
        b'{"encoding_version": 1, "value": ["constructor", "os.system"]}',
    ],
)
def test_checkpoint_codec_rejects_unknown_versions_and_tags(value):
    with pytest.raises(ValueError):
        JSONSerializer().loads_typed(("json", value))
