"""Native display names never replace the identities of routing groups."""
from collections import defaultdict


def _net_logical_signals(layout_net):
    """Logical signal name(s) from real OA net attributes."""
    names = {s for s in layout_net.sig_names if s}
    if not names:
        names = {s for s in layout_net.signals if s}
    return names


def signal_names(connectivity):
    """Resolve only unambiguous, explicitly exported member-to-signal facts."""
    if connectivity is None:
        return {}
    candidates = defaultdict(set)
    terminals = list(connectivity.ports.values())
    for inst in connectivity.instances.values():
        terminals.extend(inst.terminals.values())
    for term in terminals:
        for member, net in term.members.items():
            if net is not None and member in term.member_signals:
                candidates[net].add(term.member_signals[member])
    for lnet in getattr(connectivity, 'nets', {}).values():
        sig_set = _net_logical_signals(lnet)
        if not sig_set:
            continue
        keys = set()
        if lnet.member_signal:
            keys.add(lnet.member_signal)
        keys.update(a for a in lnet.aliases if a)
        if lnet.parent is None or not keys:
            keys.add(lnet.name)
        for key in keys:
            candidates[key].update(sig_set)
    return {net: next(iter(names)) for net, names in candidates.items()
            if len(names) == 1 and None not in names}


def subnets_for_signal(connectivity, signal_name):
    """Return OA child nets whose unambiguous logical signal matches signal_name."""
    if connectivity is None or not signal_name:
        return {}
    result = {}
    for name, lnet in getattr(connectivity, 'nets', {}).items():
        if lnet.parent is None:
            continue
        sig_set = _net_logical_signals(lnet)
        if sig_set == {signal_name}:
            result[name] = lnet
    return result


def _net_index(connectivity):
    """Build unambiguous member_key -> LayoutNet map within one cellview."""
    nets = getattr(connectivity, 'nets', None) or {}
    if not nets:
        return {}, set()
    by_key = {}
    ambiguous = set()
    for lnet in nets.values():
        keys = set()
        if lnet.member_signal:
            keys.add(lnet.member_signal)
        keys.update(a for a in lnet.aliases if a)
        if lnet.parent is None or not keys:
            keys.add(lnet.name)
        for key in keys:
            if key in by_key and by_key[key].name != lnet.name:
                ambiguous.add(key)
            else:
                by_key[key] = lnet
    for key in ambiguous:
        by_key.pop(key, None)
    return by_key, ambiguous


def canonical_parent_net_map(connectivity):
    """Map OA child net member keys strictly to their same-cellview OA root net.

    Only follows real, acyclic, parent/subnets-confirmed OA chains inside one
    cellview whose logical signals uniquely match the root net. Never merges
    nets merely by equal signal strings across unrelated nets or hierarchies.
    """
    nets = getattr(connectivity, 'nets', None) or {}
    if not nets:
        return {}
    by_key, ambiguous = _net_index(connectivity)
    term_signals = defaultdict(set)
    terminals = list(connectivity.ports.values())
    for inst in connectivity.instances.values():
        terminals.extend(inst.terminals.values())
    for term in terminals:
        for member, net in term.members.items():
            if net is not None and member in term.member_signals:
                term_signals[net].add(term.member_signals[member])

    resolved = {}
    for key, lnet in by_key.items():
        if key in ambiguous or lnet.parent is None:
            continue
        curr = lnet
        seen = {curr.name}
        valid = True
        while curr.parent is not None:
            parent_obj = nets.get(curr.parent)
            if parent_obj is None or parent_obj.name in seen:
                valid = False
                break
            if curr.name not in parent_obj.subnets:
                valid = False
                break
            seen.add(parent_obj.name)
            curr = parent_obj
        if not valid:
            continue
        root = curr
        child_sigs = _net_logical_signals(lnet)
        if not child_sigs:
            continue
        root_sigs = _net_logical_signals(root) or {root.name}
        allowed_root_names = {root.name, *root.aliases, *root_sigs}
        if len(child_sigs) != 1 or not child_sigs <= allowed_root_names:
            continue
        if len(root_sigs) != 1:
            continue
        ts = term_signals.get(key)
        if ts and (None in ts or not ts <= allowed_root_names):
            continue
        resolved[key] = root.name
    return resolved


def canonical_parent_net(connectivity, net_name):
    """Return same-cellview OA root parent net name if proven, else net_name."""
    if connectivity is None or net_name is None:
        return net_name
    return canonical_parent_net_map(connectivity).get(net_name, net_name)


def subnet_metadata_map(connectivity):
    """Return member_net -> OA subnet provenance for proven child nets."""
    nets = getattr(connectivity, 'nets', None) or {}
    if not nets:
        return {}
    by_key, _ = _net_index(connectivity)
    canon_map = canonical_parent_net_map(connectivity)
    result = {}
    for key, canonical in canon_map.items():
        lnet = by_key.get(key)
        if lnet is None:
            continue
        result[key] = {
            'member_net': key,
            'subnet': lnet.name,
            'subnet_parent': lnet.parent,
            'canonical_net': canonical,
        }
    return result


def display_net(net, names):
    signal = names.get(net)
    return f'{signal}（连接组 {net}）' if signal and signal != net else net


def pin_signal_names(pins):
    candidates = defaultdict(set)
    for pin in pins:
        if pin.get('net') is not None:
            candidates[pin['net']].add(pin.get('signal'))
    return {net: next(iter(names)) for net, names in candidates.items()
            if len(names) == 1 and None not in names}
