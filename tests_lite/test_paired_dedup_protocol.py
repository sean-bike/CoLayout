"""Verify v7 master_params dedup and v6 hierarchy dedup keep exact semantics."""

import copy
import pytest

from colayout_lite.codec import decode
from colayout_lite.circuit.codec import decode_context
from colayout_lite.circuit.hierarchy import validate_capture
from colayout_lite.model import LiteError


def _tech():
    return [
        "demoTech",
        "1000",
        "5",
        [["M1", "drawing", "metal"]],
        [],
        [],
    ]


def _inst_row(ident, name, master_id, params):
    geom = [
        ["name", name],
        ["master", ["L", "M", "layout"]],
        ["xy", ["0", "0"]],
        ["orientation", "R0"],
        ["magnification", "1"],
        ["master_bbox", [["0", "0"], ["100", "100"]]],
        ["master_counter", "1"],
        ["parameters", params],
        ["connections", [["P", "VDD"]]],
    ]
    return [ident, "inst", [["0", "0"], ["100", "100"]], None, None, [], geom]


def _meta(ident, uid, master_id):
    return [ident, uid, None, False, master_id, None, None, None, None, None, False, None]


def test_native_v7_restores_exact_master_parameters_into_native_row():
    params = [["w", "string", ["string", "1u"]], ["l", "string", ["string", "40n"]]]
    row1_v7 = _inst_row("i1", "I1", "m1", None)
    row2_v7 = _inst_row("i2", "I2", "m1", None)
    row1_full = _inst_row("i1", "I1", "m1", params)
    row2_full = _inst_row("i2", "I2", "m1", params)

    root_node = ["root", "L", "top", "layout", "1000", [["0", "0"], ["100", "100"]], [], [], [], [], []]
    snap = [
        "s1", "cv1", "/proj", "/proj/L", "L", "top", "1", False, "ts", "1000", "5",
        [row1_v7, row2_v7], [], [], [0, 0, 0, 0, 0],
    ]
    metas = [_meta("i1", "u1", "m1"), _meta("i2", "u2", "m1")]
    raw_v7 = [
        "colayout-lite-native-7", snap, metas, [], _tech(),
        ["root", [root_node], [], [], []], [], [], [],
        [["m1", params]],
    ]
    snapshot, _ = decode(raw_v7)
    assert snapshot.objects["u1"].native_row == row1_full
    assert snapshot.objects["u2"].native_row == row2_full
    assert snapshot.objects["u1"].attributes["parameters"] == params
    assert snapshot.objects["u2"].attributes["parameters"] == params


def test_native_v6_remains_supported_without_master_params_table():
    params = [["w", "string", ["string", "1u"]]]
    row = _inst_row("i1", "I1", "m1", params)
    root_node = ["root", "L", "top", "layout", "1000", [["0", "0"], ["100", "100"]], [], [], [], [], []]
    snap = ["s1", "cv1", "/proj", "/proj/L", "L", "top", "1", False, "ts", "1000", "5", [row], [], [], [0, 0, 0, 0, 0]]
    raw_v6 = [
        "colayout-lite-native-6", snap, [_meta("i1", "u1", "m1")], [], _tech(),
        ["root", [root_node], [], [], []], [], [], [],
    ]
    snapshot, _ = decode(raw_v6)
    assert snapshot.objects["u1"].native_row == row


def test_context_v6_deduplicates_hierarchy_and_matches_v5():
    params = [["w", "string", ["string", "1u"]]]
    snap_raw = [
        "colayout-lite-native-7",
        ["s1", "cv1", "/proj", "/proj/L", "L", "top", "1", False, "ts", "1000", "5",
         [_inst_row("i1", "I1", "m1", None), _inst_row("i2", "I2", "m1", None)],
         [], [], [0, 0, 0, 0, 0]],
        [_meta("i1", "u1", "m1"), _meta("i2", "u2", "m1")],
        [], _tech(),
        ["root", [["root", "L", "top", "layout", "1000", [["0", "0"], ["100", "100"]], [], [], [], [], []]], [], [], []],
        [], [], [], [["m1", params]],
    ]
    snapshot, _ = decode(snap_raw)

    clean_report = (
        "*** Checking layout cellview 'L/top/layout' against source cellview 'L/top/schematic'. ***\n"
        "*** Check Against Source complete. ***\n"
    )
    sub_ref = ["L", "sub", "schematic", "s1", "10"]
    sub_rows = [["M0", ["PDK", "nch", "symbol"], [["D", "OUT", "inputOutput", [["D", "OUT"]], [["D", "OUT"]]]],
                 ["captured", [["w", "string", "m", ["string", "1u"], ["string", "0.5u"], "instance_property", ["string", "1u"]]]],
                 [], 1]]
    sub_ports = [["OUT", "OUT", "inputOutput", [["OUT", "OUT"]], [["OUT", "OUT"]]]]

    top_rows = [
        ["X1", ["L", "sub", "symbol"], [], ["no_cdf", None], [], 1],
        ["X2", ["L", "sub", "symbol"], [], ["no_cdf", None], [], 1],
    ]
    lay_rows = [
        ["u1", "I1", ["L", "M", "layout"], 0, [],
         [[["L", "top", "schematic", "X1", 0, 0, 0], ["L", "sub", "schematic", "M0", 0, 0, 0]]]],
        ["u2", "I2", ["L", "M", "layout"], 0, [],
         [[["L", "top", "schematic", "X2", 0, 0, 0], ["L", "sub", "schematic", "M0", 0, 0, 0]]]],
    ]
    p1 = [["L", "top", "schematic", "X1", 0, 0, 0]]
    p2 = [["L", "top", "schematic", "X2", 0, 0, 0]]

    ctx_v5 = [
        "colayout-context-native-5", ["L", "top", "schematic", "s1", "1"],
        top_rows, [], lay_rows, [], [True, clean_report, True], "pair-1",
        [[p1, sub_ref, sub_rows, sub_ports], [p2, sub_ref, sub_rows, sub_ports]],
    ]
    ctx_v6 = [
        "colayout-context-native-6", ["L", "top", "schematic", "s1", "1"],
        top_rows, [], lay_rows, [], [True, clean_report, True], "pair-1",
        [[["1", sub_ref, sub_rows, sub_ports]], [[p1, "1"], [p2, "1"]]],
    ]

    c5, l5 = decode_context(ctx_v5, snapshot)
    c6, l6 = decode_context(ctx_v6, snapshot)
    assert c6 == c5
    assert l6 == l5
    assert len(c6.hierarchy) == 2
    assert c6.hierarchy[0].instances == c6.hierarchy[1].instances
    validate_capture(c6)

    # Verify v6 decodes each shared schematic definition once, not per occurrence
    from colayout_lite.circuit import codec as circuit_codec
    orig_ref = circuit_codec.reference_instances
    calls = []
    def counting_ref(rows, current=True):
        calls.append(len(rows))
        return orig_ref(rows, current)
    circuit_codec.reference_instances = counting_ref
    try:
        decode_context(ctx_v6, snapshot)
    finally:
        circuit_codec.reference_instances = orig_ref
    # 1 call for top_rows + 1 call for shared def "1" (NOT 2!)
    assert calls == [2, 1]

    # Corrupt missing def_id must be rejected cleanly
    bad = copy.deepcopy(ctx_v6)
    bad[8][1][0][1] = "missing"
    with pytest.raises(LiteError, match="NATIVE_CONTEXT_INVALID"):
        decode_context(bad, snapshot)

    # Duplicate def_id must be rejected cleanly
    dup = copy.deepcopy(ctx_v6)
    dup[8][0].append(["1", sub_ref, sub_rows, sub_ports])
    with pytest.raises(LiteError, match="NATIVE_CONTEXT_INVALID"):
        decode_context(dup, snapshot)
