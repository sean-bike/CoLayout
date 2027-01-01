"""Verify terminal_query distinguishes parent_net_missing, geometry_unavailable, and unattached."""

import pytest

from colayout_lite.agent_tools.contract import CaptureTarget
from colayout_lite.agent_tools.inspection import layout, net as inspect_net
from colayout_lite.region_analysis import connectivity, scope_graph
from colayout_lite.agent_tools.terminal_query import query as terminal_query
from colayout_lite.circuit.models import (
    CircuitContext,
    LayoutConnectivity,
    LayoutInstance,
    NativeBinding,
    NativeCheck,
    NativePathSegment,
    ReferenceInstance,
    Terminal,
    ViewRef,
)
from colayout_lite.editor import Editor
from colayout_lite.inspection_data import scope_pins
from colayout_lite.model import Object, Placement, Snapshot, Workspace
from colayout_lite.regions.actions import RegionActions
from tests_lite.test_kernel import profile as kernel_profile


@pytest.fixture
def profile():
    return kernel_profile.__wrapped__()


def _build_qtherm_col_workspace(profile, *, mode="bound", wires=()):
    """Build an isolated 25-instance hierarchical cell modeled on dtc_qtherm_col.

    mode:
      - 'bound': parent has full instTerms & net bindings for all 150 endpoints
      - 'missing_inst_terms': parent has instTerms={} (like live dtc_qtherm_col)
      - 'null_net_inst_terms': parent has instTerms with net=None
    """
    term_names = ("a", "f", "g", "t", "v", "y")
    instances_spec = [
        ("Xu2_0", "dtc_qao4", {"a": "u1_0", "f": "b2", "t": "v", "y": "u2_0", "v": "v", "g": "g"}),
        ("Xy0", "dtc_qao14", {"a": "u2_0", "f": "b3", "t": "v", "y": "y0", "v": "v", "g": "g"}),
        ("Xy8", "dtc_qao14", {"a": "b3", "f": "g", "t": "u2_0", "y": "y8", "v": "v", "g": "g"}),
    ]
    # Add 22 more instances so total = 25 instances x 6 terminals = 150 endpoints
    for i in range(9):
        instances_spec.append(
            (f"Xu{i}", "dtc_qao4", {"a": f"ia_{i}", "f": "b1", "t": "v", "y": f"u_out_{i}", "v": "v", "g": "g"})
        )
    for i in range(13):
        instances_spec.append(
            (f"Xy_x{i}", "dtc_qao14", {"a": f"xa_{i}", "f": "b3", "t": "v", "y": f"yx_{i}", "v": "v", "g": "g"})
        )
    assert len(instances_spec) == 25

    objects = {}
    physical = {}
    logical = {}
    bindings = []
    baseline_pins = []
    external_ports = {}

    for idx, (name, cell, net_map) in enumerate(instances_spec):
        uid = f"uid-{idx + 1}"
        x = (idx % 5) * 3000
        y = (idx // 5) * 3000
        objects[uid] = Object(
            uid=uid,
            native_id=name,
            kind="inst",
            bbox=((x, y), (x + 2000, y + 2000)),
            placement=Placement(origin=(x, y)),
            attributes={"name": name},
        )
        sch_terms = {
            tn: Terminal(name=tn, net=n, members={tn: n}, member_signals={tn: n})
            for tn, n in net_map.items()
        }
        logical[name] = ReferenceInstance(
            name=name, master=("L", cell, "symbol"), terminals=sch_terms
        )
        if mode == "bound":
            lay_terms = {
                tn: Terminal(name=tn, net=n, members={tn: n}, member_signals={tn: n})
                for tn, n in net_map.items()
            }
        elif mode == "null_net_inst_terms":
            lay_terms = {
                tn: Terminal(name=tn, net=None, members={tn: None}, member_signals={})
                for tn in term_names
            }
        else:
            lay_terms = {}
        physical[uid] = LayoutInstance(
            uid=uid, name=name, master=("L", cell, "layout"), terminals=lay_terms, black_box=True
        )
        bindings.append(
            NativeBinding(
                layout_uid=uid,
                schematic_paths=(
                    (
                        NativePathSegment(
                            library="L", cell="col", view="schematic",
                            instance=name, member=0, row=0, column=0,
                        ),
                    ),
                ),
            )
        )
        # Child master pin geometries always exist (even when parent lacks instTerms)
        for ti, tn in enumerate(term_names):
            px0 = x + 100 + ti * 250
            py0 = y + 500
            baseline_pins.append(
                {
                    "instance_uid": uid,
                    "terminal": tn,
                    "pin_index": 0,
                    "figure_index": 0,
                    "lpp": ["wire_a", "drawing"],
                    "kind": "rect",
                    "bbox": [[px0, py0], [px0 + 120, py0 + 120]],
                    "local_bbox": [[px0 - x, py0 - y], [px0 - x + 120, py0 - y + 120]],
                    "local_geometry": {},
                }
            )
        if name == "Xy0":
            external_ports["y0"] = Terminal(name="y0", net="y0", members={"y0": "y0"}, member_signals={"y0": "y0"})
        elif name == "Xy8":
            external_ports["y8"] = Terminal(name="y8", net="y8", members={"y8": "y8"}, member_signals={"y8": "y8"})
        for pnet in ("b1", "b2", "b3", "v", "g"):
            external_ports[pnet] = Terminal(name=pnet, net=pnet, members={pnet: pnet}, member_signals={pnet: pnet})

    source = ViewRef(library="L", cell="col", view="schematic", session="s1", counter="1")
    circuit = CircuitContext(
        source=source,
        pair_id="p1",
        instances=logical,
        ports=external_ports,
        bindings=tuple(bindings),
        native_check=NativeCheck(report="clean"),
    )
    layout = LayoutConnectivity(
        source=source.model_copy(update={"view": "layout"}),
        pair_id="p1",
        instances=physical,
        ports={},
    )
    for index, bbox in enumerate(wires):
        uid = f"wire-{index}"
        objects[uid] = Object(uid=uid, native_id=uid, kind="rect", bbox=bbox,
                              shape=dict(kind="rect", lpp=("wire_a", "drawing"), bbox=bbox))
    snap = Snapshot(
        library="L",
        cell="col",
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
    w = Workspace(baseline=snap, profile_id=profile.id, circuit=circuit, layout_connectivity=layout)
    e = Editor(w, profile)
    rid = RegionActions(e).create((-1000, -1000, 16000, 16000), "col_full")
    return e, rid


def test_unbound_endpoints_survive_check_and_pin_selection(profile):
    e, rid = _build_qtherm_col_workspace(profile, mode="missing_inst_terms")
    RegionActions(e).set_pin_mode(rid, "directional")
    report = connectivity(scope_graph(e.w, profile, rid))
    assert report["total_nets"] == 0 and not report["complete"]
    assert len(report["unresolved_pins"]) == 150
    for row in report["unresolved_pins"]:
        assert row["missing_field"] == "instTerm"
        assert row["owner_name"] and row["terminal"]
        assert "Update Components and Nets" in row["recovery_hint"]
    pin = next(p for p in layout(e.w, profile, rid)["pins"] if p["name"] == "Xu2_0.y")
    assert pin["figures"] and pin["missing_field"] == "instTerm"
    selected = inspect_net(e.w, profile, rid, target=CaptureTarget(kind="pin", id=pin["id"]))
    assert [r["id"] for r in selected["unresolved_pins"]] == [pin["id"]]


def test_directional_internal_branch_open_and_restore(profile):
    trunk = [((1350, 800), (6970, 920)), ((1350, 500), (1470, 920)), ((3100, 500), (3220, 920))]
    branch = ((6850, 500), (6970, 920))
    for wires, connected in [(trunk + [branch], True), (trunk, False), (trunk + [branch], True)]:
        e, rid = _build_qtherm_col_workspace(profile, wires=wires)
        RegionActions(e).set_pin_mode(rid, "directional")
        row = inspect_net(e.w, profile, rid, "u2_0")["nets"][0]
        assert set(row["pin_names"]) == {"Xu2_0.y", "Xy0.a", "Xy8.t"}
        assert row["connected"] is connected
        assert row["logical_component_count"] == (1 if connected else 2)


def test_named_net_exposes_unbound_driver_on_same_component(profile):
    wires = [((1350, 800), (6970, 920)), ((1350, 500), (1470, 920)),
             ((3100, 500), (3220, 920)), ((6850, 500), (6970, 920))]
    e, rid = _build_qtherm_col_workspace(profile, wires=wires)
    lc = e.w.layout_connectivity
    driver = lc.instances["uid-1"]
    terms = dict(driver.terminals)
    del terms["y"]
    instances = {**lc.instances, driver.uid: driver.model_copy(update={"terminals": terms})}
    w = e.w.model_copy(update={"layout_connectivity": lc.model_copy(update={"instances": instances})})
    report = inspect_net(w, profile, rid, "u2_0")
    row, = report["nets"]
    assert not row["connected"] and not report["complete"]
    assert set(row["pin_names"]) == {"Xy0.a", "Xy8.t"}
    missing, = report["unresolved_pins"]
    assert missing["name"] == "Xu2_0.y" and missing["net"] is None
    assert missing["missing_field"] == "instTerm"
    assert not inspect_net(w, profile, rid, "y8")["unresolved_pins"]


def test_missing_parent_inst_terms_exposes_real_pin_ids_and_recovery_hint(profile):
    e, rid = _build_qtherm_col_workspace(profile, mode="missing_inst_terms")
    sp, _ = scope_pins(e.w, profile, rid)
    xy0_layout = {p["name"]: p["id"] for p in sp if not p["local"] and p["owner_name"] == "Xy0"}
    assert len(xy0_layout) == 6

    res = terminal_query(e.w, profile, rid, "Xy0", name_source="layout")
    assert res["status"] == "found" and not res["ambiguous"]
    terms = res["candidates"][0]["terminals"]
    assert len(terms) == 6
    for t in terms:
        assert t["pin_ids"] == [xy0_layout[t["terminal"]]]
        assert t["net"] is None and t["signal"] is None
        assert t["contact_state"] == "parent_net_missing"
        assert t["reason"] == "layout_net_unbound"
        assert t["evidence_source"] == "layout_geometry_with_schematic_reference"
        assert t["layers"] == ["wire_a"] and len(t["figures"]) == 1
        assert "Update Components and Nets" in t["recovery_hint"]
        assert "sync_from_schematic" in t["recovery_hint"]
    assert any(w["kind"] == "layout_net_unbound" for w in res["coverage_warnings"])


def test_null_net_inst_term_with_geometry_reports_parent_net_missing(profile):
    e, rid = _build_qtherm_col_workspace(profile, mode="missing_inst_terms")
    # Inject parent instTerms with net=None on Xy0 (uid-2) after region creation
    inst = e.w.layout_connectivity.instances["uid-2"]
    null_terms = {
        tn: Terminal(name=tn, net=None, members={tn: None}, member_signals={})
        for tn in ("a", "f", "g", "t", "v", "y")
    }
    lc = e.w.layout_connectivity.model_copy(
        update={"instances": {**e.w.layout_connectivity.instances, "uid-2": inst.model_copy(update={"terminals": null_terms})}}
    )
    w_null = e.w.model_copy(update={"layout_connectivity": lc})
    report = connectivity(scope_graph(w_null, profile, rid))
    missing = [r for r in report["unresolved_pins"] if r["name"].startswith("Xy0.")]
    assert len(missing) == 6 and all(r["missing_field"] == "instTerm.net" for r in missing)
    res = terminal_query(w_null, profile, rid, "Xy0", name_source="layout")
    for t in res["candidates"][0]["terminals"]:
        assert len(t["pin_ids"]) == 1 and t["figures"]
        assert t["contact_state"] == "parent_net_missing"
        assert t["reason"] == "layout_net_unbound"
        assert t["net"] is None


def test_truly_missing_geometry_still_reports_geometry_unavailable(profile):
    e, rid = _build_qtherm_col_workspace(profile, mode="missing_inst_terms")
    # Remove Xy0.y baseline pin geometry
    stripped = [p for p in e.w.baseline.pins if not (p["instance_uid"] == "uid-2" and p["terminal"] == "y")]
    w2 = e.w.model_copy(update={"baseline": e.w.baseline.model_copy(update={"pins": stripped})})
    res = terminal_query(w2, profile, rid, "Xy0", terminal="y", name_source="layout")
    t = res["candidates"][0]["terminals"][0]
    assert t["pin_ids"] == []
    assert t["contact_state"] == "geometry_unavailable"
    assert t["reason"] == "layout_terminal_unavailable"
    assert t["evidence_source"] == "schematic_reference_only"


def test_bound_parent_consistent_across_layout_terminals_and_net_queries(profile):
    e, rid = _build_qtherm_col_workspace(profile, mode="bound")
    sp, _ = scope_pins(e.w, profile, rid)
    dev_pins = [p for p in sp if not p["local"]]
    assert len(dev_pins) == 150
    layout_nets = {pin["id"]: pin["net"] for pin in layout(e.w, profile, rid)["pins"] if not pin["local"]}
    net_pins = {pid: row["net"] for row in inspect_net(e.w, profile, rid)["nets"] for pid in row["pins"]}
    assert len(layout_nets) == 150

    # All 150 endpoints across all 25 instances are traceable with real pin_ids and parent nets
    total = 0
    for inst in e.w.layout_connectivity.instances.values():
        tr = terminal_query(e.w, profile, rid, inst.name, name_source="layout")
        for t in tr["candidates"][0]["terminals"]:
            total += 1
            assert len(t["pin_ids"]) == 1
            assert t["net"] is not None
            assert layout_nets[t["pin_ids"][0]] == t["net"] == net_pins[t["pin_ids"][0]]
            assert t["contact_state"] in ("attached", "unattached")
            assert t["evidence_source"] == "layout"
    assert total == 150

    # y0 contains region boundary PIN y0 and Xy0.y; unrouted -> open (connected=False)
    y0 = inspect_net(e.w, profile, rid, "y0")
    assert len(y0["nets"]) == 1
    assert set(y0["nets"][0]["pin_names"]) == {"y0", "Xy0.y"}
    assert y0["nets"][0]["connected"] is False

    # Same-named terminal y on Xy8 belongs strictly to y8, never conflated with y0
    y8 = inspect_net(e.w, profile, rid, "y8")
    assert set(y8["nets"][0]["pin_names"]) == {"y8", "Xy8.y"}
    assert y8["nets"][0]["connected"] is False

    # Internal net u2_0 connects Xu2_0.y, Xy0.a, Xy8.t; unrouted -> open
    u2 = inspect_net(e.w, profile, rid, "u2_0")
    assert set(u2["nets"][0]["pin_names"]) == {"Xu2_0.y", "Xy0.a", "Xy8.t"}
    assert u2["nets"][0]["connected"] is False
