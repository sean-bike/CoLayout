"""Expose only leaf gate/well access material; native modules stay opaque.

Metals enter through real PINs or a geometrically proven N-well contact
landing, not arbitrary device-internal routing. AA/implant/cut rows are evidence.
"""
from .conduction_rules import ConductionRules
from .materials import Physical,polygon_from_figure,placement_delta,apply_delta
from .scene import figures_by_owner
from .editor import projected
from shapely.geometry import box
from .hierarchy import node_info,child_count
from collections import OrderedDict,defaultdict
import threading
import weakref


_LEAF_ACCESS_CACHE: dict[int, tuple[weakref.ReferenceType, OrderedDict]] = {}
_LEAF_ACCESS_LOCK = threading.Lock()
_LEAF_ACCESS_CACHE_MAX = 4096


def _baseline_cache(baseline):
    key=id(baseline)
    entry=_LEAF_ACCESS_CACHE.get(key)
    if entry is not None and entry[0]() is baseline:
        return entry[1]
    store=OrderedDict()

    def _evict(ref,_key=key):
        with _LEAF_ACCESS_LOCK:
            current=_LEAF_ACCESS_CACHE.get(_key)
            if current is not None and current[0] is ref:
                _LEAF_ACCESS_CACHE.pop(_key,None)

    _LEAF_ACCESS_CACHE[key]=(weakref.ref(baseline,_evict),store)
    return store


def default_access_projection(workspace,profile,physical):
    """Apply the same native GT/NW boundary to the legacy whole-document check."""
    rules=ConductionRules(profile)
    if not rules.gates and not rules.wells:return physical,[]
    from .inspection_data import pins_for_view
    objects=projected(workspace);uids={u for u,o in objects.items() if o.kind in ('inst','mosaic')}
    pins,warnings=pins_for_view(workspace,profile,uids,[],include_top=False)
    access,problems=leaf_access_material(workspace,profile,uids,pins)
    rows=[r for r in physical if not r.inside_instance or r.layer not in rules.access_layers]
    rows+=access
    for pin in pins:
        rows.extend(Physical(pin['owner'],layer,g,True) for layer,g in pin['figures'] if layer in rules.gates|rules.wells)
    return rows,warnings+problems


def leaf_access_material(workspace,profile,uids,pins):
    rules=ConductionRules(profile)
    if not rules.gates and not rules.wells:return [],[]
    # NW follows a proved tap. GT only extends an actual GT PIN on its own
    # layer; a metal PIN never acquires GT material via a Gate contact.
    candidates={pin['owner'] for pin in pins if not pin['local']}
    selected=set();warnings=[]
    for uid in candidates & set(uids):
        obj=workspace.baseline.objects.get(uid)
        if not obj or obj.kind not in ('inst','mosaic'):continue
        inst=workspace.layout_connectivity.instances.get(uid) if workspace.layout_connectivity else None
        node=workspace.baseline.display.get('nodes',{}).get(obj.attributes.get('master_key'))
        if inst and inst.black_box or node and child_count(node)>0:continue
        if node is None or node_info(node).get('collapsed'):
            warnings.append({'kind':'access_geometry_missing','uid':uid,'message':'GT/NW 接入检查缺少器件几何缓存，请显式刷新。'});continue
        selected.add(uid)
    if not selected:return [],warnings
    profile_key=(rules.gates,rules.wells,rules.metals,rules.access_layers,rules.conductors,rules.access_rules)
    objects=projected(workspace)
    pins_by_owner=defaultdict(list)
    for pin in pins:
        owner=pin.get('owner')
        if owner in selected:pins_by_owner[owner].append(pin)
    cache_keys={}
    for uid in selected:
        inst=workspace.layout_connectivity.instances.get(uid) if workspace.layout_connectivity else None
        blackbox_flag=bool(inst and inst.black_box)
        pin_sig=tuple(sorted(
            (
                pin['id'],
                pin.get('name'),
                pin.get('net'),
                bool(pin.get('local')),
                tuple((layer,g.wkb) for layer,g in pin.get('figures',())),
            )
            for pin in pins_by_owner.get(uid,())
        ))
        cache_keys[uid]=(uid,objects[uid].placement,profile_key,pin_sig,blackbox_flag)
    cached_results={}
    uncached=set()
    with _LEAF_ACCESS_LOCK:
        store=_baseline_cache(workspace.baseline)
        for uid in selected:
            key=cache_keys[uid]
            entry=store.get(key)
            if entry is not None:
                store.move_to_end(key)
                cached_results[uid]=entry
            else:
                uncached.add(uid)
    computed={}
    if uncached:
        # Connectivity does not need DRC widths/skeletons. Decode only contact
        # evidence and conductors, using the same exact native geometry decoder.
        figures,_=figures_by_owner(workspace.baseline,owner_filter=uncached,modes={u:'full' for u in uncached})
        from .conduction_contacts import contact_links
        from .conduction_domains import access_domains
        cut_layers={r.cut for r in rules.access_rules}
        for uid in uncached:
            owner_rows=[];owner_problems=[]
            delta=placement_delta(workspace.baseline.objects[uid].placement,objects[uid].placement)
            if not figures.get(uid):
                owner_problems.append({'kind':'access_geometry_missing','uid':uid,'message':'器件内部几何缓存为空。'})
            for f in figures.get(uid,[]):
                layer=(f.get('lpp') or [f.get('style','').split('/')[0]])[0]
                if layer not in rules.access_layers|rules.metals:continue
                if f.get('geometry',{}).get('opaque_type') or f.get('interface'):
                    owner_problems.append({'kind':'access_geometry_missing','uid':uid,'layer':layer});continue
                if f['kind'] not in ('rect','polygon','path','pathSeg'):
                    if f['kind'] not in ('label','textDisplay'):
                        owner_problems.append({'kind':'access_geometry_unsupported','uid':uid,'layer':layer,'figure_kind':f['kind']})
                    continue
                g=box(*f['bbox'][0],*f['bbox'][1]) if f['kind']=='rect' else polygon_from_figure(f)
                if delta!=(1,0,0,1,0,0):g=apply_delta(g,delta)
                if not g.is_empty:owner_rows.append(Physical(uid,layer,g,True))
            conductive=[r for r in owner_rows if r.layer in rules.conductors]
            nodes=[{'owner':r.owner,'layer':r.layer,'geometry':r.geometry} for r in conductive]
            cuts=set()
            links,_,_=contact_links(owner_rows,nodes,rules,{},contacts=rules.access_rules,evidence_cuts=cuts)
            used={i for a,b,g,details in links for i in (a,b) if nodes[i]['layer'] in rules.metals}
            master=workspace.baseline.display['nodes'][workspace.baseline.objects[uid].attributes['master_key']]
            allowed,touches_access=access_domains(nodes,links,used,pins_by_owner.get(uid,[]),master,rules)
            retained={id(conductive[i]) for i in allowed}
            owner_landings=tuple(conductive[i] for i in sorted(used & allowed))

            def relevant_cut(row,_cuts=cuts,_touches=touches_access):
                parts=[row.geometry] if row.geometry.geom_type=='Polygon' else row.geometry.geoms
                return any((row.owner,row.layer,g.wkb) in _cuts and _touches(g) for g in parts)

            owner_access=tuple(
                r for r in owner_rows
                if r.layer in rules.access_layers
                and (r.layer not in rules.conductors or id(r) in retained)
                and (r.layer not in cut_layers or relevant_cut(r))
            )
            computed[uid]=(owner_access,owner_landings,tuple(owner_problems))
        with _LEAF_ACCESS_LOCK:
            store=_baseline_cache(workspace.baseline)
            for uid,entry in computed.items():
                key=cache_keys[uid]
                store[key]=entry
                store.move_to_end(key)
                while len(store)>_LEAF_ACCESS_CACHE_MAX:
                    store.popitem(last=False)
        cached_results.update(computed)
    access_rows=[];landings=[];problems=[]
    for uid in selected:
        owner_access,owner_landings,owner_problems=cached_results[uid]
        access_rows.extend(owner_access)
        landings.extend(owner_landings)
        problems.extend(owner_problems)
    return access_rows+landings,warnings+problems
