"""Unit tests for non-rectangular 90-degree closed guard rings."""
# ruff: noqa: F811
import pytest
from colayout_lite.adapter import Adapter
from colayout_lite.editor import Editor
from colayout_lite.guard_qualification import check_closed_seam
from colayout_lite.layout_helpers.contracts import Guard
from colayout_lite.layout_helpers.guard import templates as helper_templates
from colayout_lite.model import LiteError, MultipartPath, Object, Placement, Shape, Workspace
from colayout_lite.mpp_recipe import GuardPart, GuardRecipe, normalize_closed_orthogonal_ring
from tests_lite.test_kernel import profile


def _make_recipe(profile, *, kind='single'):
    parts = (
        GuardPart(kind='enclosurePath', lpp=('wire_a', 'drawing'), enclosure=-20),
        GuardPart(kind='rectangle', lpp=('cut_a', 'drawing'), width=60, length=60, space=80, beginOffset=-40, endOffset=-40),
    )
    return GuardRecipe(
        id='r-single',
        name='Single Ring',
        library='Sample',
        kind=kind,
        technology_fingerprint=profile.native_fingerprint,
        master_lpp=('wire_a', 'drawing'),
        width=100,
        parts=parts,
        open_parts=parts,
        min_side_dbu=400,
        min_length_dbu=390,
        source={'sample': {'library': 'S', 'cell': 'C'}, 'source_digest': 'd', 'native_id': 'n'},
        validation={'status': 'passed', 'forms': ['ring', 'path']},
    )


def _validated_recipe(profile):
    r = _make_recipe(profile)
    return r.model_copy(update={'validation': {'status': 'passed', 'geometry_key': r.geometry_key(), 'forms': ['ring', 'path']}})


def test_lshape_horizontal_seam_rotation_and_closed_termination(profile):
    r = _validated_recipe(profile)
    # 6-vertex L-shape (5 outer + 1 concave corner); bottom edge (len 4000) ties with left edge (len 4000) -> picks edge 0
    lshape = [(0, 0), (4000, 0), (4000, 2000), (2000, 2000), (2000, 4000), (0, 4000), (0, 0)]
    payload = r.payload(None, profile.grid, net_intent='VDD', points=lshape)
    pts = [tuple(map(int, p)) for p in payload['points']]
    assert pts[0] == pts[-1] == (2000, 0)
    assert len(pts) == 8  # mid + 6 corners + mid
    assert pts == [(2000, 0), (4000, 0), (4000, 2000), (2000, 2000), (2000, 4000), (0, 4000), (0, 0), (2000, 0)]
    cut = next(p for p in payload['parts'] if p['kind'] == 'rectangle')
    assert cut['beginOffset'] == '-40' and cut['endOffset'] == '-40'
    enc = next(p for p in payload['parts'] if p['kind'] == 'enclosurePath')
    assert enc['beginOffset'] == '0' and enc['endOffset'] == '0'


def test_tall_lshape_selects_vertical_longest_edge_midpoint(profile):
    r = _validated_recipe(profile)
    tall_l = [(0, 0), (3000, 0), (3000, 1500), (1500, 1500), (1500, 5000), (0, 5000), (0, 0)]
    pts = normalize_closed_orthogonal_ring(tall_l, profile.grid, r.min_length_dbu, min_seam_dbu=r.min_side_dbu)
    assert pts[0] == pts[-1] == (0, 2500)
    assert pts[1] == (0, 0) and pts[-2] == (0, 5000)


def test_ushape_and_collinear_duplicate_normalization(profile):
    r = _validated_recipe(profile)
    u_raw = [
        (0, 0), (0, 0), (2000, 0), (6000, 0), (6000, 3000),
        (4500, 3000), (4500, 1500), (1500, 1500), (1500, 3000),
        (0, 3000), (0, 1000), (0, 0),
    ]
    pts = normalize_closed_orthogonal_ring(u_raw, profile.grid, r.min_length_dbu, min_seam_dbu=r.min_side_dbu)
    assert pts[0] == pts[-1] == (3000, 0)
    # 8 true corners + opening & closing mid
    assert len(pts) == 10


@pytest.mark.parametrize(
    'bad_points,expected_code',
    [
        # Figure-8 self intersection
        ([(0, 0), (2000, 0), (2000, 2000), (1000, 2000), (1000, -1000), (3000, -1000), (3000, 1000), (0, 1000), (0, 0)], 'GUARD_SELF_INTERSECTION'),
        # Non-orthogonal edge
        ([(0, 0), (2000, 0), (2500, 1000), (0, 1000), (0, 0)], 'MPP_ORTHOGONAL_REQUIRED'),
        # 180-degree hairpin reversal
        ([(0, 0), (2000, 0), (1000, 0), (1000, 2000), (0, 2000), (0, 0)], 'GUARD_SELF_INTERSECTION'),
        # Too few corners after collinear dedup
        ([(0, 0), (1000, 0), (2000, 0), (2000, 0), (0, 0)], 'GUARD_INVALID_POLYGON'),
        # Short edge
        ([(0, 0), (2000, 0), (2000, 200), (1000, 200), (1000, 2000), (0, 2000), (0, 0)], 'MPP_SEGMENT_TOO_SHORT'),
        # Float coordinate
        ([(0.0, 0), (2000, 0), (2000, 2000), (0, 2000), (0.0, 0)], 'GUARD_INVALID_POLYGON'),
    ],
)
def test_rejects_invalid_closed_polygons(profile, bad_points, expected_code):
    r = _validated_recipe(profile)
    with pytest.raises(LiteError) as exc:
        r.payload(None, profile.grid, net_intent='VSS', points=bad_points)
    assert exc.value.code == expected_code


def test_rejects_off_grid_closed_polygon(profile):
    r = _validated_recipe(profile)
    with pytest.raises(LiteError) as exc:
        r.payload(None, 5, net_intent='VSS', points=[(0, 0), (2002, 0), (2002, 2000), (1000, 2000), (1000, 3000), (0, 3000), (0, 0)])
    assert exc.value.code == 'OFF_GRID'


def test_rejects_longest_edge_too_small_for_seam(profile):
    r = _validated_recipe(profile)
    # All edges 390 >= min_length_dbu(390) but < min_side_dbu(400)
    sq = [(0, 0), (390, 0), (390, 390), (0, 390), (0, 0)]
    with pytest.raises(LiteError) as exc:
        r.payload(None, profile.grid, net_intent='VSS', points=sq)
    assert exc.value.code == 'GUARD_TOO_SMALL'


def test_rect_and_open_path_regressions(profile):
    r = _validated_recipe(profile)
    rect_payload = r.payload(((0, 0), (4000, 2000)), profile.grid, net_intent='VSS')
    assert rect_payload['points'][0] == rect_payload['points'][-1] == ['2000', '0']
    assert next(p for p in rect_payload['parts'] if p['kind'] == 'rectangle')['beginOffset'] == '-40'

    open_payload = r.payload(None, profile.grid, net_intent='VSS', points=[(0, 0), (2000, 0), (2000, 2000)])
    assert open_payload['points'] == [['0', '0'], ['2000', '0'], ['2000', '2000']]


def _synth_cut_workspace(profile, master_pts, cut_boxes):
    nodes = {
        'root': ['root', 'L', 'top', 'layout', str(profile.dbu_per_micron), [[0, 0], [10000, 10000]], [], [], [], [], []]
    }
    figs = []
    for i, ((x0, y0), (x1, y1)) in enumerate(cut_boxes):
        figs.append([f'c{i}', 'g', False, None, 'rect', 'cut_a/drawing', [[str(x0), str(y0)], [str(x1), str(y1)]], None])
    nodes['root'][9] = figs
    shape = Shape(kind='path', lpp=('wire_a', 'drawing'), points=master_pts, width=100)
    mpp = MultipartPath(
        master=shape,
        name='g',
        parts=(),
        choppable=True,
        chopped=False,
        member_counts={'rect/cut_a/drawing': len(cut_boxes)},
        member_native_ids=[f'c{i}' for i in range(len(cut_boxes))],
        member_uids=[f'u{i}' for i in range(len(cut_boxes))],
        native_definition='d',
    )
    obj = Object(uid='g', native_id='g', kind='mpp', bbox=((0, 0), (6000, 5000)), placement=Placement(origin=master_pts[0]), mpp=mpp)
    from colayout_lite.model import Snapshot
    styles = [
        ['cut_a/drawing', [['cut_a', 'drawing'], 'cut', '10', True, 'cut', None, None, None, None, None]]
    ]
    snap = Snapshot(
        library='L',
        cell='top',
        library_path='/L',
        session='s',
        counter='1',
        dirty=False,
        dbu_per_micron=profile.dbu_per_micron,
        grid=profile.grid,
        objects={'g': obj},
        dependencies=[],
        dependency_digest='x',
        display={'root': 'root', 'nodes': nodes, 'styles': styles},
        technology_fingerprint=profile.native_fingerprint,
    )
    ws = Workspace(baseline=snap, profile_id=profile.id)
    return ws, obj


def test_check_closed_seam_vertical_and_spacing_guard(profile):
    r = _validated_recipe(profile)
    # Vertical seam on left edge x=0, y in [0, 5000], midpoint at (0, 2500)
    master = [(0, 2500), (0, 0), (3000, 0), (3000, 1500), (1500, 1500), (1500, 5000), (0, 5000), (0, 2500)]
    ok_cuts = [((-30, 2400), (30, 2460)), ((-30, 2540), (30, 2600)), ((2970, 500), (3030, 560))]
    ws, obj = _synth_cut_workspace(profile, master, ok_cuts)
    res = check_closed_seam(ws, obj, r)
    assert len(res) == 1 and res[0]['orientation'] == 'vertical' and res[0]['gap_dbu'] == 80.0

    # Parallel leg cut at y=2400 on x=1500 must NOT interfere with seam at x=0
    far_leg_cut = [((-30, 2400), (30, 2460)), ((-30, 2540), (30, 2600)), ((1470, 2480), (1530, 2520))]
    ws2, obj2 = _synth_cut_workspace(profile, master, far_leg_cut)
    res2 = check_closed_seam(ws2, obj2, r)
    assert res2[0]['gap_dbu'] == 80.0

    bad_cuts = [((-30, 2420), (30, 2480)), ((-30, 2520), (30, 2580))]
    ws_bad, obj_bad = _synth_cut_workspace(profile, master, bad_cuts)
    with pytest.raises(LiteError) as exc:
        check_closed_seam(ws_bad, obj_bad, r)
    assert exc.value.code == 'GUARD_CLOSED_SEAM_SPACING'


def test_check_closed_seam_horizontal_clips_parallel_leg(profile):
    r = _validated_recipe(profile)
    # Horizontal seam at (2000, 0), edge x in [0, 4000]
    master = [(2000, 0), (4000, 0), (4000, 2000), (2000, 2000), (2000, 4000), (0, 4000), (0, 0), (2000, 0)]
    cuts = [((1900, -30), (1960, 30)), ((2040, -30), (2100, 30)), ((5000, -30), (5060, 30))]
    ws, obj = _synth_cut_workspace(profile, master, cuts)
    res = check_closed_seam(ws, obj, r)
    assert len(res) == 1 and res[0]['orientation'] == 'horizontal' and res[0]['gap_dbu'] == 80.0


def test_helper_contract_and_adapter_accept_closed_points(profile, tmp_path):
    r = _validated_recipe(profile)
    p2 = profile.model_copy(update={'guard_recipes': [r.model_dump()], 'layers': (*profile.layers, {'layer': 'cut_a', 'purpose': 'drawing', 'material': 'via'})})
    rows = helper_templates(p2)
    assert len(rows) == 1 and 'closed_polygon_90' in rows[0]['supported_shapes']
    g = Guard(template_id=r.id, net_intent='VDD', points_um=[(0, 0), (4, 0), (4, 2), (2, 2), (2, 4), (0, 4), (0, 0)])
    assert g.points_um[0] == g.points_um[-1]

    # Verify adapter.guard_preview normalizes collinear closed points before Shape check and sends rotated ring to native
    from colayout_lite.model import Snapshot
    snap = Snapshot(
        library='L', cell='COLAYOUT_MVP_LITE_PREVIEW_0123456789', library_path='/L', session='s', counter='1', dirty=False,
        dbu_per_micron=p2.dbu_per_micron, grid=p2.grid, objects={}, dependencies=[],
        dependency_digest='x', display={'root': 'r', 'nodes': {'r': ['r', 'L', 'COLAYOUT_MVP_LITE_PREVIEW_0123456789', 'layout', '1000', None, [], [], [], [], []]}, 'styles': []},
        technology_fingerprint=p2.native_fingerprint,
    )
    e = Editor(Workspace(baseline=snap, profile_id=p2.id, validation_only=True), p2)
    captured = {}

    class StopAfterTransact(RuntimeError):
        pass

    class FakeNative:
        def transact(self, lib, cell, req):
            captured['req'] = req
            raise StopAfterTransact()

    adapter = Adapter.__new__(Adapter)
    adapter.native = FakeNative()
    adapter.state = tmp_path
    adapter.read = lambda lib, cell: (snap, p2)
    adapter.create_validation_workspace = lambda lib, cell, label='X': (
        Workspace(baseline=snap.model_copy(update={'cell': 'COLAYOUT_MVP_LITE_PREVIEW_0123456789'}), profile_id=p2.id, validation_only=True),
        p2,
    )
    e.w = e.w.model_copy(update={'baseline': snap.model_copy(update={'cell': 'COLAYOUT_MVP_LITE_PREVIEW_0123456789'})})
    with pytest.raises(StopAfterTransact):
        adapter.guard_preview(
            e,
            points=[(0, 0), (2000, 0), (4000, 0), (4000, 2000), (2000, 2000), (2000, 4000), (0, 4000), (0, 0)],
            template=r.model_dump(),
            net_intent='VDD',
            _validation=True,
        )
    spec = captured['req']['operations'][0]['guard']
    assert spec['points'][0] == spec['points'][-1] == ['2000', '0']
    assert len(spec['points']) == 8
