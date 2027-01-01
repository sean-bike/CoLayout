"""Regression tests for net selection indexing, pin caching, and culled highlight rendering."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QTransform
from shapely.geometry import MultiPolygon, box

from colayout_lite.inspection_data import build_scope_graph, scope_pins, trace_at
from colayout_lite.inspection_view import InspectionView, _draw_highlight, _highlight_entry, polygon_path
from colayout_lite.model import Shape
from colayout_lite.net_selection import index_contacts, select_net
from colayout_lite.physical_connectivity import physical_graph
from colayout_lite.theme import COMPACT, net_fill
from tests_lite.test_agent_connectivity import intent, local, rect, tech, workspace


def _strip_indices(graph):
    stripped = dict(graph)
    for key in ('nodes_by_owner', 'nodes_by_component', 'vias_by_component', 'pins_by_id'):
        stripped.pop(key, None)
    return stripped


def test_physical_graph_include_component_geometry_parity(tech):  # noqa: F811
    shapes = [
        rect(0, 0, 100, 40, 'M1'),
        rect(80, 0, 200, 40, 'M1'),
        rect(160, 0, 260, 40, 'M2'),
        Shape(kind='stdVia', via_definition='V12', origin=(180, 20)),
        rect(400, 0, 500, 40, 'M1'),
    ]
    w = workspace(tech, shapes)
    pins = {'A': local(10, 10, 30, 30, 'M1'), 'B': local(220, 10, 240, 30, 'M2')}
    full = physical_graph(w, tech, intent(), pins, include_component_geometry=True)
    fast = physical_graph(w, tech, intent(), pins, include_component_geometry=False)
    assert fast['report']['components'] == full['report']['components']
    assert fast['report']['status'] == full['report']['status']
    assert len(fast['edges']) == len(full['edges'])


def test_indexed_trace_at_and_select_net_match_unindexed(tech):  # noqa: F811
    shapes = [
        rect(0, 0, 200, 80, 'M1'),
        rect(120, 0, 320, 80, 'M2'),
        Shape(kind='stdVia', via_definition='V12', origin=(160, 40)),
        rect(500, 0, 620, 80, 'M1'),
    ]
    w = workspace(tech, shapes)
    g = build_scope_graph(w, tech, None)
    owner_m1 = g['nodes'][0]['owner_uid']
    # Add a non-local pin, a fully covered local pin, and a partial local pin.
    g['pins'] = [
        {'id': 'nat1', 'label': 'nat1', 'net': 'SIG', 'local': False, 'figures': [('M1', box(10, 10, 50, 50))]},
        {'id': 'loc_full', 'label': 'loc_full', 'net': 'SIG', 'local': True, 'figures': [('M2', box(220, 10, 260, 50))]},
        {'id': 'loc_part', 'label': 'loc_part', 'net': 'CLK', 'local': True, 'figures': [('M1', box(580, 10, 660, 50))]},
    ]
    with patch('colayout_lite.net_selection.unary_union', wraps=__import__('shapely.ops', fromlist=['unary_union']).unary_union) as spy:
        index_contacts(g)
        # Only local pins should invoke unary_union in index_contacts (2 local pins, not the native pin).
        assert spy.call_count == 2

    assert 'nodes_by_owner' in g and 'nodes_by_component' in g
    assert 'vias_by_component' in g and 'pins_by_id' in g
    assert 'loc_part' in g['partial_pin_ids']
    assert 'loc_full' not in g['partial_pin_ids']

    unindexed = _strip_indices(g)
    unindexed_full = _strip_indices(g)
    unindexed_full.pop('component_pins', None)
    unindexed_full.pop('partial_pin_ids', None)

    for pt in [(owner_m1, 20, 20, 'M1', 0), (g['nodes'][-1]['owner_uid'], 520, 20, 'M1', 0)]:
        r_idx = trace_at(g, *pt[:3], layer=pt[3], tolerance=pt[4])
        r_raw = trace_at(unindexed_full, *pt[:3], layer=pt[3], tolerance=pt[4])
        assert r_idx['component_id'] == r_raw['component_id']
        assert r_idx['nets'] == r_raw['nets']
        assert set(r_idx['pin_ids']) == set(r_raw['pin_ids'])
        assert set(r_idx['partial_pins']) == set(r_raw['partial_pins'])
        assert r_idx['message'] == r_raw['message']
        assert len(r_idx['vias']) == len(r_raw['vias'])

    for kw in ({'pin_id': 'nat1'}, {'pin_id': 'loc_part'}, {'point': (owner_m1, 20, 20, 'M1', 0)}):
        s_idx = select_net(g, **kw)
        s_raw = select_net(unindexed, **kw)
        assert s_idx['component_ids'] == s_raw['component_ids']
        assert s_idx['nets'] == s_raw['nets']
        assert s_idx['pin_ids'] == s_raw['pin_ids']
        assert s_idx['target_pin_ids'] == s_raw['target_pin_ids']
        assert s_idx['seed_pin_ids'] == s_raw['seed_pin_ids']
        assert s_idx['partial_pin_ids'] == s_raw['partial_pin_ids']
        assert s_idx['short_nets'] == s_raw['short_nets']
        assert s_idx['message'] == s_raw['message']
        assert {n['id'] for n in s_idx['nodes']} == {n['id'] for n in s_raw['nodes']}
        assert len(s_idx['vias']) == len(s_raw['vias'])


def test_build_scope_graph_pins_override_does_not_mutate_cache(tech):  # noqa: F811
    w = workspace(tech, [rect(0, 0, 100, 100, 'M1')])
    pins, warnings = scope_pins(w, tech, None)
    # Seed a cached pin dict to prove build_scope_graph never mutates it.
    cached_pin = {
        'id': 'p1', 'owner': None, 'name': 'A', 'label': 'A', 'net': 'N',
        'local': True, 'figures': [('M1', box(10, 10, 30, 30))],
    }
    pins_cache = (*pins, cached_pin)
    warnings_cache = tuple(warnings)
    snapshot_keys = [set(p.keys()) for p in pins_cache]
    g = build_scope_graph(w, tech, None, pins_override=(pins_cache, warnings_cache))
    assert [set(p.keys()) for p in pins_cache] == snapshot_keys
    assert 'contact_figures' not in cached_pin
    assert any(p['id'] == 'p1' and 'contact_figures' in p for p in g['pins'])


def test_highlight_entry_pixel_equivalence_and_culling():
    geoms = [
        box(0, 0, 40, 40),  # plain rect
        box(20, 20, 60, 60),  # overlapping rect
        box(10, 50, 90, 90).difference(box(30, 60, 70, 80)),  # polygon with hole
        MultiPolygon([box(70, 0, 95, 25), box(75, 20, 98, 45)]),  # multipolygon
    ]
    tr = QTransform.fromTranslate(10, 110)

    def render(draw_fn):
        img = QImage(140, 140, QImage.Format.Format_ARGB32)
        img.fill(QColor(COMPACT.background))
        painter = QPainter(img)
        painter.setTransform(tr)
        under = QPen(QColor('#111317'), COMPACT.net_line_width + 2)
        under.setCosmetic(True)
        painter.setPen(under)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        draw_fn(painter)
        pen = QPen(QColor('#69db95'), COMPACT.net_line_width)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(net_fill('#69db95', COMPACT.background))
        draw_fn(painter)
        painter.end()
        return img

    orig_paths = [polygon_path(g) for g in geoms]
    entries = [_highlight_entry(g) for g in geoms]
    assert isinstance(entries[0][4], QRectF)
    assert isinstance(entries[1][4], QRectF)
    assert not isinstance(entries[2][4], QRectF)
    assert not isinstance(entries[3][4], QRectF)

    img_orig = render(lambda p: [p.drawPath(path) for path in orig_paths])
    img_opt = render(lambda p: _draw_highlight(p, [item for *_, item in entries]))
    assert img_opt == img_orig


def test_inspection_view_record_pin_ids_and_culling():
    view = object.__new__(InspectionView)
    view.records = [{'pin': {'id': 'a'}}, {'pin': {'id': 'b'}}]
    view._record_pin_ids = frozenset({'a', 'b'})
    view.trace = None
    view.pending = {'pin_id': 'a'}
    view.focus_pin_id = None
    assert view.dim_active is True
    view.pending = {'pin_id': 'missing'}
    assert view.dim_active is False
    view.pending = None
    view.focus_pin_id = 'b'
    assert view.dim_active is True
    # Also verify empty editor refresh resets _record_pin_ids.
    view.window = SimpleNamespace(editor=None)
    view.refresh()
    assert view._record_pin_ids == frozenset()


def test_leaf_access_material_cache_hit_miss_and_invalidation():
    import colayout_lite.conduction_access as ca
    from colayout_lite.conduction_access import leaf_access_material
    from colayout_lite.editor import Editor
    from colayout_lite.scene import figures_by_owner as real_figures_by_owner
    from tests_lite.test_conduction_access import access_workspace
    from tests_lite.test_agent_connectivity import tech as tech_fn

    # Build a self-contained tech fixture directly to avoid pytest param F811 issues.
    base_tech = tech_fn.__wrapped__()
    from copy import deepcopy

    layers = base_tech.layers + [
        dict(layer=layer_name, purpose='drawing', material=mat)
        for layer_name, mat in [('NW', 'nwell'), ('NP', 'nplus'), ('PP', 'pplus'), ('PW', 'pwell')]
    ]
    well_via = deepcopy(base_tech.vias['contact'])
    well_via.update(implant1='NP', implant2='NW')
    well_via['defaults'].update(imp1Enc=[10, 10], imp2Enc=[40, 40])
    p = base_tech.model_copy(update={'layers': layers, 'vias': {**base_tech.vias, 'WELL': well_via}})

    w = access_workspace(p, 'NW', exposed=True)
    pins, _ = scope_pins(w, p, None)
    ca._LEAF_ACCESS_CACHE.clear()

    with patch('colayout_lite.conduction_access.figures_by_owner', wraps=real_figures_by_owner) as spy:
        rows1, warns1 = leaf_access_material(w, p, {'mos'}, pins)
        assert spy.call_count == 1
        assert rows1

        # Mutate returned lists and verify cache is unaffected on hit.
        rows1_copy = list(rows1)
        rows1.clear()
        warns1.append({'kind': 'mutated'})

        rows2, warns2 = leaf_access_material(w, p, {'mos'}, pins)
        assert spy.call_count == 1  # cache hit skips figures_by_owner
        assert len(rows2) == len(rows1_copy)
        assert [r.geometry.wkb for r in rows2] == [r.geometry.wkb for r in rows1_copy]
        assert not any(r.get('kind') == 'mutated' for r in warns2)

        # Moving the instance invalidates only its cache entry.
        e = Editor(w, p)
        e.place('mos', (2000, 3000), 'R0')
        moved_pins, _ = scope_pins(e.w, p, None)
        rows3, _ = leaf_access_material(e.w, p, {'mos'}, moved_pins)
        assert spy.call_count == 2
        assert spy.call_args.kwargs['owner_filter'] == {'mos'}
        assert rows3 and rows3[0].geometry.bounds[0] >= 2000

        # Changing a pin figure invalidates the cache entry even at same placement.
        changed_pins = [dict(moved_pins[0], figures=[('M1', box(2000, 3000, 2040, 3040))])]
        leaf_access_material(e.w, p, {'mos'}, changed_pins)
        assert spy.call_count == 3


def test_contact_links_single_polygon_short_circuit_and_multi_fallback(tech):  # noqa: F811
    from colayout_lite.conduction_contacts import contact_links
    from colayout_lite.conduction_rules import ConductionRules
    from colayout_lite.materials import Physical

    rules = ConductionRules(tech)
    cut = box(40, 40, 60, 60)

    # Single polygon covering both M1 and M2 -> unary_union must not be called.
    rows_single = [
        Physical('w1', 'M1', box(0, 0, 100, 100), False),
        Physical('w2', 'M2', box(0, 0, 100, 100), False),
        Physical('v1', 'V1', cut, False),
    ]
    nodes_single = [{'owner': r.owner, 'layer': r.layer, 'geometry': r.geometry} for r in rows_single[:2]]
    with patch('colayout_lite.conduction_contacts.unary_union', wraps=__import__('shapely.ops', fromlist=['unary_union']).unary_union) as spy:
        links_single, warns_single, count_single = contact_links(rows_single, nodes_single, rules, {})
        assert spy.call_count == 0
        assert count_single == 1 and len(links_single) == 1 and not warns_single

    # Cut straddling two abutting M1 polygons -> must fall back to unary_union.
    rows_multi = [
        Physical('w1a', 'M1', box(0, 0, 50, 100), False),
        Physical('w1b', 'M1', box(50, 0, 100, 100), False),
        Physical('w2', 'M2', box(0, 0, 100, 100), False),
        Physical('v1', 'V1', cut, False),
    ]
    nodes_multi = [{'owner': r.owner, 'layer': r.layer, 'geometry': r.geometry} for r in rows_multi[:3]]
    with patch('colayout_lite.conduction_contacts.unary_union', wraps=__import__('shapely.ops', fromlist=['unary_union']).unary_union) as spy:
        links_multi, warns_multi, count_multi = contact_links(rows_multi, nodes_multi, rules, {})
        assert spy.call_count >= 1
        assert count_multi == 1 and len(links_multi) == 2 and not warns_multi


def test_skip_redundant_same_layer_edges_preserves_components_and_vias(tech):  # noqa: F811
    # Dense 4x4 overlapping M1 mesh + M2 + via: full graph records redundant edges,
    # skip_redundant_same_layer_edges skips cycle edges while keeping exact components & vias.
    shapes = [
        rect(i * 40, j * 40, i * 40 + 60, j * 40 + 60, 'M1')
        for i in range(4)
        for j in range(4)
    ]
    shapes.append(rect(0, 0, 180, 180, 'M2'))
    shapes.append(Shape(kind='stdVia', via_definition='V12', origin=(80, 80)))
    w = workspace(tech, shapes)
    full = physical_graph(w, tech, intent(), {}, skip_redundant_same_layer_edges=False)
    fast = physical_graph(w, tech, intent(), {}, skip_redundant_same_layer_edges=True)

    full_same = [e for e in full['edges'] if e['kind'] == 'same_layer_contact']
    fast_same = [e for e in fast['edges'] if e['kind'] == 'same_layer_contact']
    assert len(fast_same) < len(full_same)
    assert [n['component_id'] for n in fast['nodes']] == [n['component_id'] for n in full['nodes']]
    assert len([e for e in fast['edges'] if e['kind'] == 'via']) == len([e for e in full['edges'] if e['kind'] == 'via'])
    assert fast['report']['components'] == full['report']['components']

    for g in (full, fast):
        g['pins'] = [{'id': 'p1', 'label': 'p1', 'net': 'VDD', 'local': False, 'figures': [('M1', box(10, 10, 30, 30))]}]
        g['warnings'] = []
        index_contacts(g)
    s_full = select_net(full, pin_id='p1')
    s_fast = select_net(fast, pin_id='p1')
    assert s_fast['component_ids'] == s_full['component_ids']
    assert {n['id'] for n in s_fast['nodes']} == {n['id'] for n in s_full['nodes']}
    assert len(s_fast['vias']) == len(s_full['vias'])


def test_render_pins_rect_clip_and_concave_fallback_and_font_cache():
    from PySide6.QtWidgets import QApplication
    from shapely.geometry import Polygon
    from colayout_lite.pin_labels import _LABEL_FONTS, _label_fonts, render_pins
    from colayout_lite.pin_projection import prepared_record

    QApplication.instance() or QApplication([])
    _LABEL_FONTS.clear()
    f1 = _label_fonts(True)
    f2 = _label_fonts(True)
    assert f1 is f2

    viewport = QRectF(0, 0, 200, 200)
    tr = QTransform()

    # Large rectangle partially offscreen to the right: center (350, 100) is outside viewport,
    # fast rect clipping should place marker inside viewport at rect.intersected(viewport).center() = (150, 100).
    rect_geom = box(100, -150, 600, -50)  # in Qt y-flipped coords: x=[100,600], y=[50,150]
    rect_path = polygon_path(rect_geom)
    rect_rec = prepared_record(
        {'id': 'r1', 'label': 'R1', 'net': 'N1', 'local': False, 'figures': [('M1', rect_geom)]},
        [rect_path],
    )
    assert rect_rec['geometry_info'].is_rect == (True,)

    # L-shaped concave polygon whose bbox center lies outside the polygon body.
    l_geom = Polygon([(10, -10), (190, -10), (190, -40), (40, -40), (40, -190), (10, -190)])
    l_path = polygon_path(l_geom)
    l_rec = prepared_record(
        {'id': 'l1', 'label': 'L1', 'net': 'N2', 'local': False, 'figures': [('M1', l_geom)]},
        [l_path],
    )
    assert l_rec['geometry_info'].is_rect == (False,)
    assert l_rec['geometry_info'].center_inside == (False,)

    img = QImage(200, 200, QImage.Format.Format_ARGB32)
    img.fill(QColor(COMPACT.background))
    painter = QPainter(img)
    with patch('colayout_lite.pin_labels._rectangle', wraps=__import__('colayout_lite.pin_labels', fromlist=['_rectangle'])._rectangle) as spy:
        hits = render_pins(painter, tr, viewport, [rect_rec], lambda p: '#69db95', lambda p: True, label_style='plain')
        assert spy.call_count == 0
        hits_l = render_pins(painter, tr, viewport, [l_rec], lambda p: '#69db95', lambda p: True, label_style='plain')
        assert spy.call_count == 1
    painter.end()

    rect_hit = next(h for h in hits if h['pin']['id'] == 'r1' and not h['label'])
    l_hit = next(h for h in hits_l if h['pin']['id'] == 'l1' and not h['label'])
    assert viewport.contains(rect_hit['anchor'])
    assert rect_hit['anchor'].x() == pytest.approx(150.0)
    assert rect_hit['anchor'].y() == pytest.approx(100.0)
    from shapely.geometry import Point
    assert viewport.contains(l_hit['anchor'])
    assert l_geom.covers(Point(l_hit['anchor'].x(), -l_hit['anchor'].y()))


def test_inspection_view_pick_switches_net_without_clear_flash():
    from PySide6.QtCore import QPointF

    status_texts = []
    updates = []

    class _Status:
        def setText(self, text):
            status_texts.append(text)

    class _Viewport:
        def update(self):
            updates.append(True)

    class _Canvas:
        region_select = False
        blackbox_peek = 0

        def mapFromScene(self, pt):
            return pt

        def viewport(self):
            return _Viewport()

        def transform(self):
            return QTransform()

    view = object.__new__(InspectionView)
    view.window = SimpleNamespace(editor=True, canvas=_Canvas(), status=_Status(), region_panel=None)
    view.trace = {'nodes': [1], 'target_pin_ids': {'p1'}, 'nets': ['A'], 'message': 'NET：A'}
    view.pending = {'pin_id': 'p1'}
    view.highlight = [(0, 0, 10, 10, QRectF(0, 0, 10, 10))]
    view.conflict_points = []
    view.highlighted_owners = {'u1'}
    view.focus_region = None
    view.focus_net = 'A'
    view.focus_pin_id = None
    view.focus_owners = set()
    view._paint_revision = 0
    view.hit_pin = lambda pixel, include_preview=False: {'pin': {'id': 'p2'}}
    view.preview_hit = lambda x, y: None
    requests = []
    view.request = lambda sel, **kw: requests.append(sel)

    view.pick(QPointF(5, 5).x(), QPointF(5, 5).y())
    assert requests == [{'pin_id': 'p2'}]
    assert not any('网络高亮已清除' in t for t in status_texts)
    assert len(updates) == 0
