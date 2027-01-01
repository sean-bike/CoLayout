"""Tests for multi-network overlapping cursor pick menu and rotation-safe tolerance."""

import os
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QTransform
from PySide6.QtWidgets import QApplication
from shapely.geometry import box

from colayout_lite.inspection_view import InspectionView, resolve_pick_menu_items


def _make_graph():
    # All conductors overlap at cursor (5, 5) while their PIN contacts sit at
    # disjoint outer locations so distinct networks are NEVER shorted together.
    nodes = [
        {'id': 'n1', 'owner_uid': 'u_s1_m4', 'layer': 'M4', 'geometry': box(0, 0, 20, 10), 'component_id': 1, 'nets': ['S1']},
        {'id': 'n2', 'owner_uid': 'u_s1_m3', 'layer': 'M3', 'geometry': box(0, 0, 20, 10), 'component_id': 1, 'nets': ['S1']},
        {'id': 'n3', 'owner_uid': 'u_s2_m3', 'layer': 'M3', 'geometry': box(-10, 0, 10, 10), 'component_id': 2, 'nets': ['S2']},
        {'id': 'n4', 'owner_uid': 'u_gnd_m2', 'layer': 'M2', 'geometry': box(0, 0, 10, 20), 'component_id': 3, 'nets': ['GND']},
        {'id': 'n5', 'owner_uid': 'u_flt_m2', 'layer': 'M2', 'geometry': box(0, 0, 10, 10), 'component_id': 4, 'nets': []},
    ]
    pins = [
        {'id': 'p_s1', 'net': 'S1', 'owner': 'o1', 'figures': [('M4', box(18, 2, 20, 8))], 'physical_required': True},
        {'id': 'p_s2', 'net': 'S2', 'owner': 'o2', 'figures': [('M3', box(-10, 2, -8, 8))], 'physical_required': True},
        {'id': 'p_gnd', 'net': 'GND', 'owner': 'o3', 'figures': [('M2', box(2, 18, 8, 20))], 'physical_required': True},
    ]
    graph = {'nodes': nodes, 'edges': [], 'pins': pins, 'warnings': [], 'report': {'coverage': {'conduction': {'gate_layers': []}}}}
    from colayout_lite.net_selection import index_contacts

    index_contacts(graph)
    return graph


def test_same_net_multilayer_merges_and_skips_menu():
    graph = _make_graph()
    cands = [
        {'kind': 'point', 'layer': 'M4', 'selection': {'point': ('u_s1_m4', 5.0, 5.0, 'M4', 0.5)}},
        {'kind': 'point', 'layer': 'M3', 'selection': {'point': ('u_s1_m3', 5.0, 5.0, 'M3', 0.5)}},
    ]
    items = resolve_pick_menu_items(graph, cands)
    assert len(items) == 1
    assert items[0]['nets'] == ('S1',)
    assert items[0]['layers'] == ['M4', 'M3']
    assert items[0]['label'] == 'S1  (M4, M3)'

    # Verify _show_pick_menu highlights directly without calling menu_factory
    view = object.__new__(InspectionView)
    menu_called = []
    requests = []
    view._menu_factory = lambda its, pos: menu_called.append(its)
    view._reset_trace = lambda: True
    view.request = lambda sel, **kw: requests.append(sel)
    view._show_pick_menu(items, QPointF(10, 10))
    assert menu_called == []
    assert requests == [cands[0]['selection']]


def test_multi_net_overlap_builds_ordered_menu_and_highlights_selected():
    graph = _make_graph()
    cands = [
        {'kind': 'point', 'layer': 'M4', 'selection': {'point': ('u_s1_m4', 5.0, 5.0, 'M4', 0.5)}},
        {'kind': 'point', 'layer': 'M3', 'selection': {'point': ('u_s2_m3', 5.0, 5.0, 'M3', 0.5)}},
        {'kind': 'point', 'layer': 'M2', 'selection': {'point': ('u_gnd_m2', 5.0, 5.0, 'M2', 0.5)}},
    ]
    items = resolve_pick_menu_items(graph, cands)
    assert [it['label'] for it in items] == [
        'S1  (M4)',
        'S2  (M3)',
        'GND  (M2)',
    ]

    # Pick the middle item (S2 on M3)
    view = object.__new__(InspectionView)
    shown = []
    requests = []
    view._menu_factory = lambda its, pos: (shown.append((its, pos)) or its[1])
    view._reset_trace = lambda: True
    view.request = lambda sel, **kw: requests.append(sel)
    view._show_pick_menu(items, QPointF(100, 200))
    assert len(shown) == 1
    assert requests == [cands[1]['selection']]

    # Cancel menu -> no request emitted
    requests.clear()
    view._menu_factory = lambda its, pos: None
    view._show_pick_menu(items, QPointF(100, 200))
    assert requests == []


def test_unnamed_floating_island_distinct_from_named_net():
    graph = _make_graph()
    cands = [
        {'kind': 'point', 'layer': 'M4', 'selection': {'point': ('u_s1_m4', 5.0, 5.0, 'M4', 0.5)}},
        {'kind': 'point', 'layer': 'M2', 'selection': {'point': ('u_flt_m2', 5.0, 5.0, 'M2', 0.5)}},
    ]
    items = resolve_pick_menu_items(graph, cands)
    assert [it['label'] for it in items] == [
        'S1  (M4)',
        '<未命名网络>  (M2)',
    ]


def test_pick_tolerance_rotation_safe_r270():
    app = QApplication.instance() or QApplication([])
    assert app is not None

    # R270 transform: m11 == 0, m12 == -10 -> hypot(m11, m12) == 10.0 -> tolerance == 0.3!
    tr = QTransform().rotate(270).scale(10.0, 10.0)
    assert abs(tr.m11()) < 1e-6

    class _Item:
        def __init__(self, uid, layer):
            self._uid = uid
            self.style = {'lpp': [layer, 'drawing']}

        def data(self, idx):
            return self._uid if idx == 0 else None

        def parentItem(self):
            return None

    class _Canvas:
        region_select = False
        blackbox_peek = 0

        def mapFromScene(self, pt):
            return pt

        def transform(self):
            return tr

        def items(self, pt):
            return [_Item('u_s1_m4', 'M4'), _Item('u_s2_m3', 'M3')]

    from unittest.mock import patch

    obj_m4 = SimpleNamespace(kind='shape', mpp=None, shape=SimpleNamespace(lpp=['M4', 'drawing']))
    obj_m3 = SimpleNamespace(kind='shape', mpp=None, shape=SimpleNamespace(lpp=['M3', 'drawing']))
    fake_editor = SimpleNamespace(w=object(), profile=object(), scope_id=None)
    view = object.__new__(InspectionView)
    view.window = SimpleNamespace(editor=fake_editor, canvas=_Canvas(), region_panel=None)
    view.hit_pin = lambda pixel, include_preview=False: None
    view.preview_hit = lambda x, y: None

    fake_rules = SimpleNamespace(
        wells=frozenset(),
        gates=frozenset(),
        clickable=frozenset({'M4', 'M3'}),
        contact_cuts=frozenset(),
    )
    fake_visible = SimpleNamespace(visible=lambda uid: True)
    with (
        patch('colayout_lite.editor.projected', return_value={'u_s1_m4': obj_m4, 'u_s2_m3': obj_m3}),
        patch('colayout_lite.view_scope.view_scope', return_value=fake_visible),
        patch('colayout_lite.conduction_rules.ConductionRules', return_value=fake_rules),
    ):
        cands = view._collect_pick_candidates(5.0, 5.0, QPointF(5.0, 5.0))

    assert len(cands) == 2
    assert cands[0]['layer'] == 'M4'
    assert cands[1]['layer'] == 'M3'
    tol0 = cands[0]['selection']['point'][4]
    assert abs(tol0 - 0.3) < 1e-6


def test_async_poll_completes_pending_pick_menu():
    app = QApplication.instance() or QApplication([])
    assert app is not None

    graph = _make_graph()

    class _DoneFuture:
        def done(self):
            return True

        def result(self):
            return graph

    class _Timer:
        def stop(self):
            pass

    view = object.__new__(InspectionView)
    view._future = _DoneFuture()
    view._timer = _Timer()
    view._query_key = ('k1',)
    view.state_key = lambda: ('k1',)
    view.pending = None
    cands = [
        {'kind': 'point', 'layer': 'M4', 'selection': {'point': ('u_s1_m4', 5.0, 5.0, 'M4', 0.5)}},
        {'kind': 'point', 'layer': 'M3', 'selection': {'point': ('u_s2_m3', 5.0, 5.0, 'M3', 0.5)}},
    ]
    view._pending_pick = (cands, QPointF(50, 60), ('k1',))
    chosen_reqs = []
    shown_labels = []
    view._menu_factory = lambda items, pos: (shown_labels.extend(i['label'] for i in items) or items[0])
    view._reset_trace = lambda: True
    view.request = lambda sel, **kw: chosen_reqs.append(sel)
    view.window = SimpleNamespace(status=SimpleNamespace(setText=lambda s: None))

    view._poll()
    assert shown_labels == ['S1  (M4)', 'S2  (M3)']
    assert chosen_reqs == [cands[0]['selection']]
    assert view._pending_pick is None


def test_real_qmenu_exec_builds_actions_for_multi_net(monkeypatch):
    app = QApplication.instance() or QApplication([])
    assert app is not None

    from PySide6.QtWidgets import QWidget

    import colayout_lite.inspection_view as iv_mod

    graph = _make_graph()
    cands = [
        {'kind': 'point', 'layer': 'M4', 'selection': {'point': ('u_s1_m4', 5.0, 5.0, 'M4', 0.5)}},
        {'kind': 'point', 'layer': 'M3', 'selection': {'point': ('u_s2_m3', 5.0, 5.0, 'M3', 0.5)}},
    ]
    items = resolve_pick_menu_items(graph, cands)
    canvas = QWidget()
    view = object.__new__(InspectionView)
    view.window = SimpleNamespace(canvas=canvas)
    view._menu_factory = None
    requests = []
    view._reset_trace = lambda: True
    view.request = lambda sel, **kw: requests.append(sel)

    captured_labels = []
    captured_pos = []

    class _FakeMenu:
        def __init__(self, parent):
            self._parent = parent
            self._actions = []

        def addAction(self, text):
            act = SimpleNamespace(text=lambda t=text: t)
            self._actions.append(act)
            return act

        def exec(self, pos):
            captured_pos.append(pos)
            captured_labels.extend(a.text() for a in self._actions)
            return self._actions[1]

    monkeypatch.setattr(iv_mod, 'QMenu', _FakeMenu)
    target_pos = QPointF(10, 10).toPoint()
    view._show_pick_menu(items, target_pos)
    assert captured_labels == ['S1  (M4)', 'S2  (M3)']
    assert captured_pos == [target_pos]
    assert requests == [cands[1]['selection']]
    canvas.close()
    assert QRectF(0, 0, 1, 1).isValid()
