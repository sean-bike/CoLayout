"""Prepare large local batches off the UI thread; publish once on the owner thread.

Every operation still runs the ordinary domain validation in order. Only
direct-object edits, routing windows and own-region interfaces use this lane; child
frame transforms retain their existing rigid-pose transaction semantics.
"""
from threading import Event
from itertools import groupby
from time import perf_counter, monotonic
from uuid import uuid4
from ..editor import Editor
from ..model import LiteError, Operation
from .jobs import Job
from .region_edits import apply_operation


_WINDOW_ACTIONS = {
    'create_native_routing_window', 'set_native_routing_window',
    'delete_native_routing_window', 'set_native_blocked_layers',
}
_OWN_INTERFACE_ACTIONS = {'set_region_pin', 'resize_region', 'set_region'}


def eligible(args):
    from ..commands import COMMANDS
    from .contract import EDIT_ACTIONS
    from ..layout_helpers.contracts import SLOW_ACTIONS
    return (args.mode == 'apply' and len(args.operations) >= 8
            and all(op.action in EDIT_ACTIONS and op.action not in SLOW_ACTIONS
                    and (op.action in COMMANDS or op.action in _WINDOW_ACTIONS or op.action in _OWN_INTERFACE_ACTIONS)
                    for op in args.operations))


def submit(session, lease, args):
    e = lease.editor
    registry = session.tasks
    with session.actor(lease, args.expected_revision):
        source, profile = e.w, e.profile
        ident = uuid4().hex
        job = Job(ident, lease, 'edit', source, profile, session.drc_source(),
                  session.folder / 'jobs' / ident, Event())

    def compute():
        # Heavy Python geometry/validation in several threads still competes
        # with Qt for the GIL. Use the existing cancellable process lifecycle.
        from .batch_worker import prepare
        started = monotonic()
        registry.progress(job, '正在校验批次，尚未采用。')
        candidate, result = prepare(source, profile, lease.region_id, args, job.folder, job.cancelled)
        result['performance']['submit_to_worker_s'] = started - job.started
        registry.progress(job, '校验完成，等待主线程采用。')
        return candidate, result

    def adopt(value):
        from .edit_adoption import adopt_edit
        candidate,result=value
        def validate(merged):
            if any(op.action in _WINDOW_ACTIONS or op.action in _OWN_INTERFACE_ACTIONS for op in args.operations):
                from ..regions.constraints import validate_workspace
                validate_workspace(merged,profile)
        from .. import edit_metrics
        metrics=result['performance']
        started=perf_counter()
        with edit_metrics.recording(metrics):
            adopted=adopt_edit(session,lease,job,source,candidate,result,changed=result['changed'],validate=validate,
                               stale_message='本层输入、工艺或接入已改变，整批未采用。')
        metrics.update(adopt_s=perf_counter()-started, app_peak_bytes=edit_metrics.peak_bytes())
        return adopted

    job.adopt = adopt
    return {**registry.submit(job, compute), 'edit_applied': False,
            'next': {'tool': 'edit_region', 'mode': 'status', 'job_id': ident}}


def _create_group(operation):
    if operation.action in ('create_rect', 'create_via'):
        return 'shapes'
    if operation.action == 'create_native_routing_window':
        return 'windows'


def _create_run(editor, kind, items):
    from ..actions import Actions
    from ..native_routing_windows import NativeRoutingWindows
    from .child_regions import execute
    pending, results = [], []
    for op in items:
        if kind == 'windows':
            results.append(execute(editor, op.action, op.params, op.uid, pending_windows=pending))
        else:
            if op.uid is not None:
                raise LiteError('CREATE_UID_ASSIGNED_BY_APP')
            shape = Actions(editor).execute(op.action, op.params, prepare_shape=True)
            uid = str(uuid4())
            pending.append(Operation(action='create', uid=uid, shape=shape))
            results.append({'created_uids': [uid]})
    if kind == 'windows':
        NativeRoutingWindows(editor).add_windows(pending)
    else:
        editor.apply(pending)
    return results


def prepare_local(source, profile, region_id, operations, *, timings=None):
    """Worker-side ordered validation, also usable by deterministic tests."""
    staged = Editor(source, profile, scope_id=region_id)
    results, created = [], []
    # A window changes routing permissions. Never group shapes across one.
    with staged.transaction(expected_revision=source.revision) as batch:
        offset = 0
        for kind, group in groupby(operations, _create_group):
            items = list(group)
            start = perf_counter()
            prepared = None
            if kind:
                try:
                    prepared = _create_run(batch, kind, items)
                except (LiteError, ValueError):
                    # No run is published until validation succeeds. Diagnose
                    # in request order to preserve the first failing index.
                    prepared = None
            for index, operation in enumerate(items, offset):
                try:
                    result = prepared[index-offset] if prepared is not None else apply_operation(batch, region_id, operation)
                except LiteError as exc:
                    exc.details.update(operation_index=index, action=operation.action,
                                       operation_uid=operation.uid, edit_applied=False)
                    raise
                if result is not None:
                    created.extend(result.get('created_uids', []))
                    results.append({'index': index, 'action': operation.action, **result})
            offset += len(items)
            if timings is not None:
                key = (kind or 'other') + '_s'
                timings[key] = timings.get(key, 0.) + perf_counter() - start
    if timings is not None:
        old = {op.uid: op for op in source.operations}
        new = {op.uid: op for op in staged.w.operations}
        changed = {uid for uid in old.keys() | new.keys() if old.get(uid) != new.get(uid)}
        timings['changed_intent_nets'] = len({op.shape.net_intent for ops in (old,new) for uid in changed
                                              if (op := ops.get(uid)) and op.shape and op.shape.net_intent})
    return staged.w, {'created_uids': created, 'operations': results,
                      'changed': staged.w is not source, 'batch_atomic': True}
