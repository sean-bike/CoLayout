"""StrongGroup/pseudoparallel OA subnet hierarchy and canonical parent net tests."""

import copy
import pytest

from colayout_lite.codec import decode
from colayout_lite.circuit.codec import decode_context
from colayout_lite.circuit.models import (
    CircuitContext,
    LayoutConnectivity,
    LayoutInstance,
    LayoutNet,
    NativeBinding,
    NativeCheck,
    NativePathSegment,
    ReferenceInstance,
    Terminal,
    ViewRef,
)
from colayout_lite.circuit.net_names import (
    canonical_parent_net,
    canonical_parent_net_map,
    signal_names,
    subnet_metadata_map,
    subnets_for_signal,
)
from colayout_lite.document import load_document, save_document
from colayout_lite.editor import Editor
from colayout_lite.inspection_data import scope_pins
from colayout_lite.model import LiteError, Object, Placement, Shape, Snapshot, Workspace
from colayout_lite.region_analysis import connectivity, scope_graph
from colayout_lite.regions.actions import RegionActions
from colayout_lite.regions.constraints import validate_workspace
from colayout_lite.regions.query import boundary
from tests_lite.test_kernel import profile as kernel_profile


@pytest.fixture
def profile():
    return kernel_profile.__wrapped__()


def _make_strong_group_workspace(
    profile,
    *,
    include_layout_nets=True,
    include_member_signals=True,
    include_native_pins=False,
    subnet_name_prefix="opaque_grp",
    override_signals=None,
    override_member_signals=None,
    break_parent_subnets=False,
):
    """Build a synthetic circuit shaped like dtc_qao4 (m=4 M7/M8 on output y).

    Uses arbitrary subnet names by default to prove nothing parses '_StrongGroup_'.
    """
    override_signals = override_signals or {}
    override_member_signals = override_member_signals or {}
    objects = {}
    physical = {}
    bindings = []
    baseline_pins = []

    def add_inst(name, x, y, sch_name, terms_spec):
        uid = f"obj-{name}"
        objects[uid] = Object(
            uid=uid,
            native_id=name,
            kind="inst",
            bbox=((x, y), (x + 1000, y + 1000)),
            placement=Placement(origin=(x, y)),
            attributes={"name": name},
        )
        terms = {}
        for ti, (tname, mem_net, sig_name) in enumerate(terms_spec):
            mem_sigs = {}
            if include_member_signals:
                mem_sigs = {tname: override_member_signals.get(mem_net, sig_name)}
            oa_net = mem_net
            if sig_name == "y" and mem_net.startswith("N__"):
                oa_net = f"{subnet_name_prefix}_{mem_net}"
            terms[tname] = Terminal(
                name=tname,
                net=oa_net,
                direction="inputOutput",
                members={tname: mem_net},
                member_signals=mem_sigs,
            )
            if include_native_pins:
                # Non-overlapping 100x100 pin figure per terminal; place D well separated
                # from G/S/B so test vias never accidentally graze neighbor terminals.
                px0 = x + 100 + ti * 200
                py0 = y + 700 if tname == "D" else y + 100
                baseline_pins.append(
                    {
                        "instance_uid": uid,
                        "terminal": tname,
                        "pin_index": 0,
                        "figure_index": 0,
                        "lpp": ["wire_a", "drawing"],
                        "kind": "rect",
                        "bbox": [[px0, py0], [px0 + 100, py0 + 100]],
                        "local_bbox": [[px0 - x, py0 - y], [px0 - x + 100, py0 - y + 100]],
                        "local_geometry": {},
                    }
                )
        physical[uid] = LayoutInstance(
            uid=uid,
            name=name,
            master=("PDK", "mos", "layout"),
            terminals=terms,
            black_box=False,
        )
        bindings.append(
            NativeBinding(
                layout_uid=uid,
                schematic_paths=(
                    (
                        NativePathSegment(
                            library="L",
                            cell="dtc",
                            view="schematic",
                            instance=sch_name,
                            member=0,
                            row=0,
                            column=0,
                        ),
                    ),
                ),
            )
        )

    # Ordinary single-instance devices M1..M6
    add_inst("M1", 0, 0, "M1", [("G", "f", "f"), ("S", "g", "g"), ("B", "g", "g"), ("D", "yb", "yb")])
    add_inst("M2", 2000, 0, "M2", [("G", "a", "a"), ("S", "s", "s"), ("B", "g", "g"), ("D", "yb", "yb")])
    add_inst("M3", 4000, 0, "M3", [("G", "t", "t"), ("S", "g", "g"), ("B", "g", "g"), ("D", "s", "s")])
    add_inst("M4", 0, 2000, "M4", [("G", "f", "f"), ("S", "v", "v"), ("B", "v", "v"), ("D", "h", "h")])
    add_inst("M5", 2000, 2000, "M5", [("G", "a", "a"), ("S", "h", "h"), ("B", "v", "v"), ("D", "yb", "yb")])
    add_inst("M6", 4000, 2000, "M6", [("G", "t", "t"), ("S", "h", "h"), ("B", "v", "v"), ("D", "yb", "yb")])

    # Multiplier=4 devices M7.1..M7.4 and M8.1..M8.4 sharing 4 StrongGroup subnets
    pair_nets = [("1", "N__16"), ("2", "N__14"), ("3", "N__12"), ("4", "N__10")]
    for idx, (suffix, mem_net) in enumerate(pair_nets):
        x = 6000 + idx * 2000
        add_inst(
            f"M7.{suffix}", x, 2000, "M7",
            [("G", "yb", "yb"), ("S", "v", "v"), ("B", "v", "v"), ("D", mem_net, "y")],
        )
        add_inst(
            f"M8.{suffix}", x, 0, "M8",
            [("G", "yb", "yb"), ("S", "g", "g"), ("B", "g", "g"), ("D", mem_net, "y")],
        )

    def sch_terms(pairs):
        return {t: Terminal(name=t, net=n, members={t: n}, member_signals={t: n}) for t, n in pairs}

    logical = {
        "M1": ReferenceInstance(name="M1", master=("PDK", "n", "symbol"), terminals=sch_terms([("G", "f"), ("S", "g"), ("B", "g"), ("D", "yb")])),
        "M2": ReferenceInstance(name="M2", master=("PDK", "n", "symbol"), terminals=sch_terms([("G", "a"), ("S", "s"), ("B", "g"), ("D", "yb")])),
        "M3": ReferenceInstance(name="M3", master=("PDK", "n", "symbol"), terminals=sch_terms([("G", "t"), ("S", "g"), ("B", "g"), ("D", "s")])),
        "M4": ReferenceInstance(name="M4", master=("PDK", "p", "symbol"), terminals=sch_terms([("G", "f"), ("S", "v"), ("B", "v"), ("D", "h")])),
        "M5": ReferenceInstance(name="M5", master=("PDK", "p", "symbol"), terminals=sch_terms([("G", "a"), ("S", "h"), ("B", "v"), ("D", "yb")])),
        "M6": ReferenceInstance(name="M6", master=("PDK", "p", "symbol"), terminals=sch_terms([("G", "t"), ("S", "h"), ("B", "v"), ("D", "yb")])),
        "M7": ReferenceInstance(name="M7", master=("PDK", "p", "symbol"), terminals=sch_terms([("G", "yb"), ("S", "v"), ("B", "v"), ("D", "y")]), member_count=4),
        "M8": ReferenceInstance(name="M8", master=("PDK", "n", "symbol"), terminals=sch_terms([("G", "yb"), ("S", "g"), ("B", "g"), ("D", "y")]), member_count=4),
    }

    layout_nets = {}
    if include_layout_nets:
        all_y_drains = tuple((f"M{m}.{s}", "D") for s, _ in pair_nets for m in (7, 8))
        sub_names = []
        for idx, (suffix, mem_net) in enumerate(pair_nets):
            weak_name = f"{subnet_name_prefix}_weak_{idx}"
            strong_name = f"{subnet_name_prefix}_{mem_net}"
            sub_names.extend([strong_name, weak_name])
            sigs = override_signals.get(mem_net, ("y",))
            it_pair = ((f"M7.{suffix}", "D"), (f"M8.{suffix}", "D"))
            layout_nets[weak_name] = LayoutNet(
                name=weak_name,
                aliases=(f"N__w{idx}",),
                sig_names=("y",),
                signals=("y",),
                parent="y",
                subnets=() if break_parent_subnets else (strong_name,),
                inst_terms=(),
                all_inst_terms=it_pair,
                member_signal=f"N__w{idx}",
            )
            layout_nets[strong_name] = LayoutNet(
                name=strong_name,
                aliases=(mem_net,),
                sig_names=sigs,
                signals=sigs,
                parent=weak_name,
                subnets=(),
                inst_terms=it_pair,
                all_inst_terms=it_pair,
                member_signal=mem_net,
            )
        layout_nets["y"] = LayoutNet(
            name="y",
            aliases=("y",),
            sig_names=("y",),
            signals=("y",),
            parent=None,
            subnets=() if break_parent_subnets else tuple(sub_names),
            inst_terms=(),
            all_inst_terms=all_y_drains,
            member_signal="y",
        )
        for plain in ("a", "f", "g", "h", "s", "t", "v", "yb"):
            layout_nets[plain] = LayoutNet(
                name=plain,
                aliases=(plain,),
                sig_names=(plain,),
                signals=(plain,),
                parent=None,
                member_signal=plain,
            )

    source = ViewRef(library="L", cell="dtc", view="schematic", session="s1", counter="1")
    ports = {p: Terminal(name=p, net=p, members={p: p}, member_signals={p: p}) for p in ("a", "f", "t", "v", "g", "y")}
    circuit = CircuitContext(
        source=source,
        pair_id="pair-1",
        instances=logical,
        ports=ports,
        bindings=tuple(bindings),
        native_check=NativeCheck(report="clean"),
    )
    layout = LayoutConnectivity(
        source=source.model_copy(update={"view": "layout"}),
        pair_id="pair-1",
        instances=physical,
        ports={},
        nets=layout_nets,
    )
    snap = Snapshot(
        library="L",
        cell="dtc",
        library_path="/L",
        session="s1",
        counter="1",
        dirty=False,
        dbu_per_micron=profile.dbu_per_micron,
        grid=profile.grid,
        objects=objects,
        pins=baseline_pins,
        routes={},
        fig_groups={},
        technology_fingerprint=profile.native_fingerprint,
    )
    return Workspace(baseline=snap, profile_id=profile.id, circuit=circuit, layout_connectivity=layout)


def test_context_v6_decodes_layout_nets_and_keeps_v5_backward_compatible():
    tech = ["demoTech", "1000", "5", [["M1", "drawing", "metal"]], [], []]
    inst_row = [
        "i1", "inst", [["0", "0"], ["100", "100"]], None, None, [],
        [
            ["name", "M7.1"], ["master", ["L", "M", "layout"]], ["xy", ["0", "0"]],
            ["orientation", "R0"], ["magnification", "1"],
            ["master_bbox", [["0", "0"], ["100", "100"]]], ["master_counter", "1"],
            ["parameters", []], ["connections", [["D", "N__16"]]],
        ],
    ]
    meta = ["i1", "u1", None, False, "m1", None, None, None, None, None, False, None]
    root_node = ["root", "L", "top", "layout", "1000", [["0", "0"], ["100", "100"]], [], [], [], [], []]
    snap_raw = [
        "colayout-lite-native-6",
        ["s1", "cv1", "/proj", "/proj/L", "L", "top", "1", False, "ts", "1000", "5",
         [inst_row], [], [], [0, 0, 0, 0, 0]],
        [meta], [], tech, ["root", [root_node], [], [], []], [], [], [],
    ]
    snapshot, _ = decode(snap_raw)
    clean_report = (
        "*** Checking layout cellview 'L/top/layout' against source cellview 'L/top/schematic'. ***\n"
        "*** Check Against Source complete. ***\n"
    )
    top_rows = [["M7", ["L", "M", "symbol"], [["D", "y", "inputOutput", [["D", "y"]], [["D", "y"]]]], ["no_cdf", None], [], 1]]
    lay_rows = [
        ["u1", "M7.1", ["L", "M", "layout"], 0,
         [["D", "grp_x", "inputOutput", [["D", "N__16"]], [["D", "y"]]]],
         [[["L", "top", "schematic", "M7", 0, 0, 0]]]],
    ]
    ctx_v5 = [
        "colayout-context-native-5", ["L", "top", "schematic", "s1", "1"],
        top_rows, [["y", "y", "output", [["y", "y"]], [["y", "y"]]]],
        lay_rows, [], [True, clean_report, True], "pair-1", [],
    ]
    _, l5 = decode_context(ctx_v5, snapshot)
    assert l5.nets == {}

    net_rows = [
        ["y", ["y"], ["y"], ["y"], None, ["grp_x"], [], [["M7.1", "D"]], "y"],
        ["grp_x", ["N__16"], ["y"], ["y"], "y", [], [["M7.1", "D"]], [["M7.1", "D"]], "N__16"],
    ]
    ctx_v6 = ["colayout-context-native-6", *ctx_v5[1:], net_rows]
    _, l6 = decode_context(ctx_v6, snapshot)
    assert set(l6.nets) == {"y", "grp_x"}
    assert canonical_parent_net(l6, "N__16") == "y"
    assert l6.nets["grp_x"].parent == "y"
    assert l6.nets["grp_x"].aliases == ("N__16",)
    assert l6.nets["grp_x"].sig_names == ("y",)
    assert l6.nets["grp_x"].inst_terms == (("M7.1", "D"),)
    assert l6.nets["y"].all_inst_terms == (("M7.1", "D"),)
    assert l6.nets["y"].inst_terms == ()

    bad = copy.deepcopy(ctx_v6)
    bad[9].append(bad[9][0])
    with pytest.raises(LiteError, match="NATIVE_CONTEXT_INVALID"):
        decode_context(bad, snapshot)


def test_unified_canonical_parent_boundary_and_preserved_subnet_metadata(profile, tmp_path):
    from colayout_lite.agent_tools.layout_query import pin_row

    w = _make_strong_group_workspace(
        profile, include_layout_nets=True, include_member_signals=True, include_native_pins=True
    )
    e = Editor(w, profile)
    rid = RegionActions(e).create((-500, -500, 14000, 4000), "full")
    report = boundary(e.w, rid)
    assert report["unresolved"] == []
    # Exactly 6 logical boundary PINs matching the 6 schematic ports.
    assert sorted(p.net for p in e.w.local_data.regions[rid].pins.values()) == [
        "a", "f", "g", "t", "v", "y"
    ]
    assert {r["net"] for r in report["nets"]} == {"a", "f", "g", "t", "v", "y"}

    y_row = next(r for r in report["nets"] if r["net"] == "y")
    assert sorted(y_row["inside_endpoints"]) == [
        "M7.1.D", "M7.2.D", "M7.3.D", "M7.4.D",
        "M8.1.D", "M8.2.D", "M8.3.D", "M8.4.D",
    ]
    assert {s["member_net"] for s in y_row["subnets"]} == {"N__10", "N__12", "N__14", "N__16"}
    assert {s["subnet"] for s in y_row["subnets"]} == {
        "opaque_grp_N__10", "opaque_grp_N__12", "opaque_grp_N__14", "opaque_grp_N__16"
    }
    assert set(subnets_for_signal(e.w.layout_connectivity, "y")) == {
        "opaque_grp_N__10", "opaque_grp_N__12", "opaque_grp_N__14", "opaque_grp_N__16",
        "opaque_grp_weak_0", "opaque_grp_weak_1", "opaque_grp_weak_2", "opaque_grp_weak_3",
    }

    # Unified y boundary PIN carries OA subnet grouping evidence.
    y_pin = next(p for p in e.w.local_data.regions[rid].pins.values() if p.net == "y")
    assert any("OA 子网络分组" in ev for ev in y_pin.evidence)

    # Device drain pins expose canonical net='y' AND preserve subnet metadata.
    sp, _ = scope_pins(e.w, profile, rid)
    dev_drains = [pin_row(p, profile.dbu_per_micron, "summary") for p in sp if not p["local"] and p["net"] == "y"]
    assert len(dev_drains) == 8
    assert {d["member_net"] for d in dev_drains} == {"N__10", "N__12", "N__14", "N__16"}
    assert all(d["subnet"].startswith("opaque_grp_N__") for d in dev_drains)
    assert all(d["subnet_parent"].startswith("opaque_grp_weak_") for d in dev_drains)
    assert set(subnet_metadata_map(e.w.layout_connectivity)) >= {"N__10", "N__12", "N__14", "N__16"}

    validate_workspace(e.w, profile)

    # Document save/load preserves unified 6 pins and full OA subnet hierarchy.
    doc = tmp_path / "strong_group.colayout.json"
    save_document(doc, e.w, profile)
    loaded, lp = load_document(doc)
    assert loaded.layout_connectivity.nets == w.layout_connectivity.nets
    assert sorted(p.net for p in loaded.local_data.regions[rid].pins.values()) == ["a", "f", "g", "t", "v", "y"]
    validate_workspace(loaded, lp)

    # Sub-region wrapping only M7.1 + M8.1 also presents a single unified 'y' boundary PIN.
    e_sub = Editor(w, profile)
    sub_rid = RegionActions(e_sub).create((5200, -1000, 7800, 4000), "pair1")
    sub_report = boundary(e_sub.w, sub_rid)
    assert sub_report["unresolved"] == []
    sub_y = [r for r in sub_report["nets"] if r["net"] == "y"]
    assert len(sub_y) == 1
    assert sorted(sub_y[0]["inside_endpoints"]) == ["M7.1.D", "M8.1.D"]


def test_connectivity_accepts_merged_y_catches_open_and_yb_short(profile):
    w = _make_strong_group_workspace(
        profile, include_layout_nets=True, include_member_signals=True, include_native_pins=True
    )
    e = Editor(w, profile)
    rid = RegionActions(e).create((-1000, -1000, 14500, 4500), "full")
    region = e.w.local_data.regions[rid]
    (rx0, ry0), (rx1, ry1) = region.bbox

    def route(editor, *, skip_drain=None, short_yb=False):
        editor.scope_id = rid
        sp, _ = scope_pins(editor.w, profile, rid)
        y_bpin = next(p for p in sp if p["local"] and p["net"] == "y")
        bx0, by0, bx1, by1 = [int(round(v)) for v in y_bpin["figures"][0][1].bounds]
        bx0, by0, bx1, by1 = max(rx0, bx0), max(ry0, by0), min(rx1, bx1), min(ry1, by1)
        bcx = int(round((bx0 + bx1) / 2))
        trunk_y = 3300
        drains = [p for p in sp if not p["local"] and p["net"] == "y" and p["label"] != skip_drain]
        xs = [bcx - 20, bcx + 20]
        editor.create(Shape(kind="rect", lpp=("wire_b", "drawing"), bbox=((bx0, by0), (bx1, by1))))
        editor.create(Shape(kind="rect", lpp=("wire_b", "drawing"), bbox=((bcx - 20, min(by0, trunk_y - 20)), (bcx + 20, max(by1, trunk_y + 20)))))
        for dp in drains:
            dx0, dy0, dx1, dy1 = [int(round(v)) for v in dp["figures"][0][1].bounds]
            cx = int(round((dx0 + dx1) / 2))
            cy = int(round((dy0 + dy1) / 2))
            editor.create(Shape(kind="rect", lpp=("wire_a", "drawing"), bbox=((dx0, dy0), (dx1, dy1))))
            editor.create(Shape(kind="stdVia", origin=(cx, cy), via_definition="JOIN"))
            editor.create(Shape(kind="rect", lpp=("wire_b", "drawing"), bbox=((cx - 20, min(cy - 20, trunk_y - 20)), (cx + 20, max(cy + 20, trunk_y + 20)))))
            xs.extend([cx - 20, cx + 20])
        if short_yb:
            yb = next(p for p in sp if not p["local"] and p["label"] == "M1.D")
            yx0, yy0, yx1, yy1 = [int(round(v)) for v in yb["figures"][0][1].bounds]
            cx, cy = int(round((yx0 + yx1) / 2)), int(round((yy0 + yy1) / 2))
            editor.create(Shape(kind="rect", lpp=("wire_a", "drawing"), bbox=((yx0, yy0), (yx1, yy1))))
            editor.create(Shape(kind="stdVia", origin=(cx, cy), via_definition="JOIN"))
            editor.create(Shape(kind="rect", lpp=("wire_b", "drawing"), bbox=((cx - 20, min(cy - 20, trunk_y - 20)), (cx + 20, max(cy + 20, trunk_y + 20)))))
            xs.extend([cx - 20, cx + 20])
        editor.create(Shape(kind="rect", lpp=("wire_b", "drawing"), bbox=((min(xs), trunk_y - 20), (max(xs), trunk_y + 20))))
        return connectivity(scope_graph(editor.w, profile, rid))

    # All 8 drains + unified y boundary PIN -> connected=True, 0 shorts!
    r_ok = route(Editor(e.w, profile))
    y_ok = next(n for n in r_ok["nets"] if n["net"] == "y")
    assert y_ok["connected"] is True and y_ok["shorted"] is False and r_ok["shorts"] == []

    # Missing 1 drain (M8.4.D) -> connected=False (open)!
    r_open = route(Editor(e.w, profile), skip_drain="M8.4.D")
    y_open = next(n for n in r_open["nets"] if n["net"] == "y")
    assert y_open["connected"] is False and y_open["logical_component_count"] == 2

    # Shorting y to yb -> connected=False, short reported between y and yb!
    r_short = route(Editor(e.w, profile), short_yb=True)
    y_short = next(n for n in r_short["nets"] if n["net"] == "y")
    assert y_short["connected"] is False and y_short["shorted"] is True
    assert any({"y", "yb"} <= set(s["nets"]) for s in r_short["shorts"])


def test_same_signal_without_common_oa_parent_stays_isolated_and_shorts(profile):
    """Two distinct root nets sharing signal name 'y' WITHOUT a common OA parent
    must NEVER be merged; shorting them must still be reported as a short."""
    objects = {}
    physical = {}
    bindings = []
    baseline_pins = []
    for idx, (name, x, net) in enumerate([("A", 0, "net_a"), ("B", 2000, "net_b")]):
        uid = f"obj-{name}"
        objects[uid] = Object(
            uid=uid, native_id=name, kind="inst",
            bbox=((x, 0), (x + 1000, 1000)),
            placement=Placement(origin=(x, 0)),
            attributes={"name": name},
        )
        physical[uid] = LayoutInstance(
            uid=uid, name=name, master=("PDK", "mos", "layout"), black_box=False,
            terminals={"D": Terminal(name="D", net=net, members={"D": net}, member_signals={"D": "y"})},
        )
        baseline_pins.append({
            "instance_uid": uid, "terminal": "D", "pin_index": 0, "figure_index": 0,
            "lpp": ["wire_a", "drawing"], "kind": "rect",
            "bbox": [[x + 100, 100], [x + 200, 200]],
            "local_bbox": [[100, 100], [200, 200]], "local_geometry": {},
        })
        bindings.append(NativeBinding(
            layout_uid=uid,
            schematic_paths=((NativePathSegment(library="L", cell="C", view="schematic", instance=name, member=0, row=0, column=0),),),
        ))
    source = ViewRef(library="L", cell="C", view="schematic", session="s1", counter="1")
    layout_nets = {
        "net_a": LayoutNet(name="net_a", aliases=("net_a",), sig_names=("y",), signals=("y",), parent=None, member_signal="net_a"),
        "net_b": LayoutNet(name="net_b", aliases=("net_b",), sig_names=("y",), signals=("y",), parent=None, member_signal="net_b"),
    }
    circuit = CircuitContext(
        source=source, pair_id="p", bindings=tuple(bindings), native_check=NativeCheck(report="clean"),
        instances={
            "A": ReferenceInstance(name="A", master=("PDK", "mos", "symbol"), terminals={"D": Terminal(name="D", net="net_a")}),
            "B": ReferenceInstance(name="B", master=("PDK", "mos", "symbol"), terminals={"D": Terminal(name="D", net="net_b")}),
        },
        ports={"A": Terminal(name="A", net="net_a"), "B": Terminal(name="B", net="net_b")},
    )
    layout = LayoutConnectivity(
        source=source.model_copy(update={"view": "layout"}), pair_id="p",
        instances=physical, ports={}, nets=layout_nets,
    )
    snap = Snapshot(
        library="L", cell="C", library_path="/L", session="s1", counter="1", dirty=False,
        dbu_per_micron=profile.dbu_per_micron, grid=profile.grid,
        objects=objects, pins=baseline_pins, routes={}, fig_groups={},
        technology_fingerprint=profile.native_fingerprint,
    )
    assert canonical_parent_net_map(layout) == {}
    e = Editor(Workspace(baseline=snap, profile_id=profile.id, circuit=circuit, layout_connectivity=layout), profile)
    rid = RegionActions(e).create((-500, -500, 4000, 2000), "iso")
    assert sorted(p.net for p in e.w.local_data.regions[rid].pins.values()) == ["net_a", "net_b"]
    e.scope_id = rid
    # Short net_a and net_b pins physically -> MUST report short!
    e.create(Shape(kind="rect", lpp=("wire_a", "drawing"), bbox=((100, 100), (2200, 200))))
    report = connectivity(scope_graph(e.w, profile, rid))
    assert any({"net_a", "net_b"} <= set(s["nets"]) for s in report["shorts"])


def test_strong_group_resolves_from_oa_nets_even_without_member_signals(profile):
    w = _make_strong_group_workspace(profile, include_layout_nets=True, include_member_signals=False)
    e = Editor(w, profile)
    rid = RegionActions(e).create((-500, -500, 14000, 4000), "oa_only")
    report = boundary(e.w, rid)
    assert report["unresolved"] == []
    assert sorted(r["net"] for r in report["nets"]) == ["a", "f", "g", "t", "v", "y"]


def test_strong_group_backward_compatible_with_member_signals_only(profile):
    w = _make_strong_group_workspace(profile, include_layout_nets=False, include_member_signals=True)
    e = Editor(w, profile)
    rid = RegionActions(e).create((-500, -500, 14000, 4000), "legacy_mem_sigs")
    report = boundary(e.w, rid)
    assert report["unresolved"] == []
    assert {r["signal"] for r in report["nets"]} == {"a", "f", "g", "t", "v", "y"}


def test_conflicting_or_broken_parent_chains_fail_closed(profile):
    # Broken parent.subnets list -> canonical map refuses to merge.
    w_broken = _make_strong_group_workspace(profile, break_parent_subnets=True)
    assert canonical_parent_net_map(w_broken.layout_connectivity) == {}

    # Ambiguous sig_names on one subnet rejects association.
    w_amb = _make_strong_group_workspace(
        profile, include_layout_nets=True, include_member_signals=True,
        override_signals={"N__12": ("y", "z")},
    )
    assert "N__12" not in signal_names(w_amb.layout_connectivity)
    assert "N__12" not in canonical_parent_net_map(w_amb.layout_connectivity)
    with pytest.raises(LiteError, match="BOUNDARY_UNRESOLVED"):
        RegionActions(Editor(w_amb, profile)).create((-500, -500, 14000, 4000), "bad_amb")

    # Conflicting signal between member_signals and OA net sig_names rejects association.
    w_conflict = _make_strong_group_workspace(
        profile, include_layout_nets=True, include_member_signals=True,
        override_member_signals={"N__14": "z"},
    )
    assert "N__14" not in signal_names(w_conflict.layout_connectivity)
    assert "N__14" not in canonical_parent_net_map(w_conflict.layout_connectivity)
    with pytest.raises(LiteError, match="BOUNDARY_UNRESOLVED"):
        RegionActions(Editor(w_conflict, profile)).create((-500, -500, 14000, 4000), "bad_conflict")

    # Neither OA net info nor member_signals -> fails closed.
    w_none = _make_strong_group_workspace(
        profile, include_layout_nets=False, include_member_signals=False
    )
    with pytest.raises(LiteError, match="BOUNDARY_UNRESOLVED"):
        RegionActions(Editor(w_none, profile)).create((-500, -500, 14000, 4000), "bad_none")


def test_terminal_query_preserves_subnet_metadata_and_canonical_net(profile):
    from colayout_lite.agent_tools.terminal_query import query as terminal_query

    w = _make_strong_group_workspace(
        profile, include_layout_nets=True, include_member_signals=True, include_native_pins=True
    )
    e = Editor(w, profile)
    rid = RegionActions(e).create((-500, -500, 14000, 4000), "full")
    res = terminal_query(e.w, profile, rid, "M7", terminal="D", name_source="schematic")
    assert res["same_signal_distinct_nets"] == [
        {"signal": "y", "nets": ["N__10", "N__12", "N__14", "N__16"]}
    ]
    for cand in res["candidates"]:
        d = cand["terminals"][0]
        assert d["canonical_net"] == "y"
        assert d["subnet"].startswith("opaque_grp_N__")
        assert d["subnet_parent"].startswith("opaque_grp_weak_")
        assert d["contact_state"] != "shorted"


def test_legacy_four_subnet_pins_load_without_region_interface_stale(profile):
    """Saved regions created before parent-net unification (4 N__* PINs, no 'y')
    must remain loadable without silently mutating their stored PINs."""
    from colayout_lite.regions.models import InterfacePin

    w = _make_strong_group_workspace(
        profile, include_layout_nets=True, include_member_signals=True, include_native_pins=True
    )
    e = Editor(w, profile)
    rid = RegionActions(e).create((-500, -500, 14000, 4000), "legacy_full")
    region = e.w.local_data.regions[rid]
    y_pin = next(p for p in region.pins.values() if p.net == "y")
    base_pins = {k: v for k, v in region.pins.items() if v.net != "y"}
    (rx0, ry0), (rx1, ry1) = region.bbox
    legacy_pins = dict(base_pins)
    for idx, net in enumerate(("N__10", "N__12", "N__14", "N__16")):
        pid = f"legacy-pin-{net}"
        cx = rx0 + 1000 + idx * 1000
        legacy_pins[pid] = InterfacePin(
            id=pid,
            name=net,
            net=net,
            lpp=y_pin.lpp,
            layer_mode="any_metal",
            bbox=((cx - 100, ry0 - 100), (cx + 100, ry0 + 100)),
            evidence=("原理图接口要求：y（OA 子网络）",),
        )
    legacy_region = region.model_copy(update={"pins": legacy_pins})
    w_legacy = e.w.model_copy(
        update={"local_data": e.w.local_data.model_copy(update={"regions": {rid: legacy_region}})}
    )
    # Full 4 legacy subnet PINs cover 'y' -> passes without mutating stored PINs.
    validate_workspace(w_legacy, profile)
    assert sorted(p.net for p in w_legacy.local_data.regions[rid].pins.values()) == [
        "N__10", "N__12", "N__14", "N__16", "a", "f", "g", "t", "v",
    ]

    # Missing even one legacy subnet PIN (N__10) must still fail closed!
    incomplete_pins = {k: v for k, v in legacy_pins.items() if v.net != "N__10"}
    w_incomplete = e.w.model_copy(
        update={
            "local_data": e.w.local_data.model_copy(
                update={"regions": {rid: region.model_copy(update={"pins": incomplete_pins})}}
            )
        }
    )
    with pytest.raises(LiteError, match="REGION_INTERFACE_STALE"):
        validate_workspace(w_incomplete, profile)
