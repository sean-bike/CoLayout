import pytest

from colayout_lite.agent_tools.batch_edits import prepare_local
from colayout_lite.agent_tools.contract import Operation
from colayout_lite.agent_tools.region_edits import apply_operation
from colayout_lite.circuit.models import CircuitContext, NativeCheck, Terminal
from colayout_lite.editor import Editor
from colayout_lite.model import LiteError
from colayout_lite.regions.models import OperationRegion
from tests_lite.test_drc_hierarchy_scope import device_fixture, tech, with_native_module


@pytest.fixture
def source(tech):  # noqa: F811
    w = with_native_module(device_fixture(tech, nested=True), 'i')
    w.layout_connectivity.instances['i'].terminals['P'] = Terminal(name='P', net='N')
    region = OperationRegion(id='r', name='r', bbox=((-500, -500), (2000, 1500)), object_uids=('i',))
    circuit = CircuitContext(source=w.layout_connectivity.source.model_copy(update={'view': 'schematic'}),
                             instances={}, ports={}, bindings=(), native_check=NativeCheck(report='fixture'))
    return w.model_copy(update={'circuit': circuit,
                                'local_data': w.local_data.model_copy(update={'regions': {'r': region}})})


window = Operation(action='create_native_routing_window', uid='i',
                   params=dict(bounds_um=[.2, .2, .8, .8], layers=['M1', 'M2']))
via = Operation(action='create_via', params=dict(x=.5, y=.5, definition='V12'))


def rect(x):
    return Operation(action='create_rect', params=dict(x=x, y=.4, width=.2, height=.2, lpp=['M1', 'drawing']))


def test_window_then_shapes_match_sequential(source, tech):  # noqa: F811
    operations = [window, rect(.4), via]
    metrics = {}
    staged, result = prepare_local(source, tech, 'r', operations, timings=metrics)
    sequential = Editor(source, tech, scope_id='r')
    for op in operations:
        apply_operation(sequential, 'r', op)
    assert [op.shape for op in staged.operations] == [op.shape for op in sequential.w.operations]
    assert result['created_uids'] == [*staged.local_data.native_routing_windows, *(op.uid for op in staged.operations)]
    assert staged.revision == source.revision + 1
    assert metrics['windows_s'] > 0 and metrics['shapes_s'] > 0
    live = Editor(source, tech, scope_id='r')
    live.publish(staged)
    live.undo()
    assert live.w.operations == source.operations
    assert live.w.local_data == source.local_data


@pytest.mark.parametrize('operations,index', [
    ([rect(1.2), rect(.4), window], 1),
    ([window, rect(.4), rect(3)], 2),
    ([rect(.4), Operation(action='create_rect')], 0),
])
def test_first_error_is_atomic_and_later_window_cannot_authorize(source, tech, operations, index):  # noqa: F811
    original = source.model_dump()
    with pytest.raises(LiteError) as caught:
        prepare_local(source, tech, 'r', operations)
    assert caught.value.details['operation_index'] == index
    assert caught.value.details['edit_applied'] is False
    assert source.model_dump() == original


def test_window_touching_owner_edge_has_no_area(source, tech):  # noqa: F811
    outside = window.model_copy(update={'params': dict(bounds_um=[1, .2, 1.2, .8], layers=['M1'])})
    with pytest.raises(LiteError, match='NATIVE_WINDOW_OUTSIDE_OWNER') as caught:
        prepare_local(source, tech, 'r', [window, outside])
    assert caught.value.details['operation_index'] == 1
    assert not source.local_data.native_routing_windows


@pytest.mark.parametrize('missing', [True, False])
def test_window_only_exempts_its_owner(source, tech, missing):  # noqa: F811
    from colayout_lite.regions.constraints import PolicyGeometry
    from shapely.geometry import box

    staged, _ = prepare_local(source, tech, 'r', [window])
    obj = staged.baseline.objects['i']
    objects = {'i': obj, 'j': obj.model_copy(update={'uid': 'j', 'bbox': None if missing else obj.bbox})}
    instances = staged.layout_connectivity.instances
    instances['j'] = instances['i'].model_copy(update={'uid': 'j'})
    area = box(400, 400, 600, 600)
    rows, unknown = PolicyGeometry(staged, tech, objects).candidates('r', 'M1', None, area)
    hits = [uid for uid, obstacle, _ in rows if obstacle.intersection(area).area]
    assert hits + unknown == ['j']


def test_own_interface_actions_are_batch_eligible():
    from colayout_lite.agent_tools.batch_edits import eligible
    from colayout_lite.agent_tools.contract import Edit

    base = [rect(i * 0.3) for i in range(5)]
    own = [
        Operation(action='set_region_pin', uid='p', params={}),
        Operation(action='resize_region', uid='r', params={}),
        Operation(action='set_region', uid='r', params={}),
    ]
    token = 's' * 16
    assert eligible(Edit(session_token=token, expected_revision=1, operations=base + own))
    assert not eligible(Edit(session_token=token, expected_revision=1, operations=own))
    assert not eligible(Edit(session_token=token, expected_revision=1, operations=base + own + [
        Operation(action='set_child_region', uid='c', params={})
    ]))
    assert not eligible(Edit(session_token=token, expected_revision=1, mode='status', operations=base + own))


def test_window_validate_caches_owner_bounds(source, tech, monkeypatch):  # noqa: F811
    import colayout_lite.native_routing_windows as nrw

    second = window.model_copy(update={'params': dict(bounds_um=[.1, .1, .3, .3], layers=['M2'])})
    staged, _ = prepare_local(source, tech, 'r', [window, second])
    calls = []
    orig = nrw.object_bounds

    def counting(w, obj, profile):
        calls.append(obj.uid)
        return orig(w, obj, profile)

    monkeypatch.setattr(nrw, 'object_bounds', counting)
    nrw.validate(staged, tech)
    assert calls == ['i']
