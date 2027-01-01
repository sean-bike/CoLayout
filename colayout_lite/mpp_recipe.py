"""A single native MPP factory, with independently validated open-path caps."""
from typing import Literal
from pydantic import Field,StrictInt,model_validator
from .model import Record,LiteError,digest,Shape

class GuardPart(Record):
    kind:Literal['offsetPath','enclosurePath','rectangle']
    lpp:tuple[str,str]
    choppable:bool=True
    width:StrictInt|None=None
    length:StrictInt|None=None
    enclosure:StrictInt|None=None
    separation:StrictInt=0
    justification:Literal['center','left','right']='center'
    beginOffset:StrictInt=0
    endOffset:StrictInt=0
    beginSegOffset:StrictInt=0
    endSegOffset:StrictInt=0
    space:StrictInt|None=None
    gap:Literal['distribute','minimum']='distribute'
    diagonal:bool=False
    @model_validator(mode='after')
    def valid(self):
        if self.kind!='enclosurePath' and (self.width is None or self.width<=0):raise ValueError('Part requires positive width')
        if self.kind=='rectangle' and (self.length is None or self.length<=0 or self.space is None or self.space<=0):raise ValueError('Cut requires positive length/space')
        if self.kind=='enclosurePath' and self.enclosure is None:raise ValueError('Missing enclosure')
        return self

def open_termination(parts,master_width,grid):
    """Candidate cap extensions from enclosure geometry, requiring Calibre QA."""
    from math import ceil
    result=[]
    for part in parts:
        distance=max(0,-part.enclosure) if part.kind=='enclosurePath' else max(0,(part.width-master_width)/2) if part.kind=='offsetPath' else None
        result.append(part if distance is None else part.model_copy(update={'beginOffset':ceil(distance/grid)*grid,'endOffset':ceil(distance/grid)*grid}))
    return tuple(result)


def _dedup_orthogonal_ring(pts):
    """Strip consecutive duplicate and collinear vertices; reject 180° reversals."""
    verts = []
    for p in pts:
        if not verts or p != verts[-1]:
            verts.append(p)
    while len(verts) >= 2 and verts[0] == verts[-1]:
        verts.pop()
    if len(verts) < 4:
        raise LiteError('GUARD_INVALID_POLYGON', '闭合正交保护环至少需要 4 个独立拐点。')
    changed = True
    while changed and len(verts) >= 3:
        changed = False
        out = []
        n = len(verts)
        for i in range(n):
            a = verts[(i - 1) % n]
            b = verts[i]
            c = verts[(i + 1) % n]
            if a == c:
                raise LiteError('GUARD_SELF_INTERSECTION', '闭合正交保护环包含折返重叠边。')
            d1x, d1y = b[0] - a[0], b[1] - a[1]
            d2x, d2y = c[0] - b[0], c[1] - b[1]
            if (d1x != 0 and d1y != 0) or (d2x != 0 and d2y != 0):
                raise LiteError('MPP_ORTHOGONAL_REQUIRED', '当前生成配方支持水平、竖直及90°转角；斜向MPP需要另行验证孔阵列。')
            if (d1x == 0 and d2x == 0) or (d1y == 0 and d2y == 0):
                if d1x * d2x + d1y * d2y <= 0:
                    raise LiteError('GUARD_SELF_INTERSECTION', '闭合正交保护环包含180°折返共线边。')
                changed = True
                continue
            out.append(b)
        verts = out
    if len(verts) < 4:
        raise LiteError('GUARD_INVALID_POLYGON', '闭合正交保护环归一化后不足 4 个拐点。')
    return verts


def normalize_closed_orthogonal_ring(points, grid, min_length_dbu=1, *, min_seam_dbu=None):
    """Validate a simple closed 90° polygon and rotate seam to longest edge midpoint.

    Returns closed vertex list ``[mid, v_{i+1}, ..., v_i, mid]`` aligned to ``grid``.
    """
    from .model import segments_intersect

    raw = list(points)
    if len(raw) < 2 or any(not isinstance(p, (tuple, list)) or len(p) != 2 for p in raw):
        raise LiteError('GUARD_INVALID_POLYGON', '闭合保护环顶点格式无效。')
    if any(type(v) is not int for p in raw for v in p):
        raise LiteError('GUARD_INVALID_POLYGON', '闭合保护环坐标必须为整数 DBU。')
    if any(v % grid for p in raw for v in p):
        raise LiteError('OFF_GRID')
    pts = [tuple(p) for p in raw]
    if pts[0] != pts[-1]:
        raise LiteError('GUARD_INVALID_POLYGON', '闭合保护环首尾顶点必须重合。')
    verts = _dedup_orthogonal_ring(pts[:-1])
    n = len(verts)
    edges = [(verts[i], verts[(i + 1) % n]) for i in range(n)]
    for i, (a, b) in enumerate(edges):
        for j, (c, d) in enumerate(edges):
            if j <= i + 1 or (i == 0 and j == n - 1):
                continue
            if segments_intersect(a, b, c, d):
                raise LiteError(
                    'GUARD_SELF_INTERSECTION',
                    f'边 {i+1}→{(i+1)%n+1} 与边 {j+1}→{(j+1)%n+1} 相交或重叠。',
                )
    area2 = sum(a[0] * b[1] - b[0] * a[1] for a, b in edges)
    if area2 == 0:
        raise LiteError('GUARD_INVALID_POLYGON', '闭合正交保护环围成的面积为零。')
    lengths = [max(abs(b[0] - a[0]), abs(b[1] - a[1])) for a, b in edges]
    if any(length < min_length_dbu for length in lengths):
        raise LiteError('MPP_SEGMENT_TOO_SHORT')
    idx = max(range(n), key=lambda i: (lengths[i], -i))
    seam_req = min_length_dbu if min_seam_dbu is None else max(min_length_dbu, min_seam_dbu)
    if lengths[idx] < seam_req:
        raise LiteError('GUARD_TOO_SMALL', '最长直边不足以容纳闭合接缝。')
    a, b = edges[idx]
    if a[1] == b[1]:
        lo, hi = min(a[0], b[0]), max(a[0], b[0])
        mid = (((lo + hi) // (2 * grid)) * grid, a[1])
    else:
        lo, hi = min(a[1], b[1]), max(a[1], b[1])
        mid = (a[0], ((lo + hi) // (2 * grid)) * grid)
    if mid == a or mid == b:
        raise LiteError('GUARD_TOO_SMALL', '最长直边中点无法避开拐角。')
    rotated = [mid] + [verts[(idx + 1 + k) % n] for k in range(n)] + [mid]
    return rotated


def closed_termination(parts,grid):
    """Keep contact rows separated across a closed path's coincident endpoints.

    ROD's negative offsets retract each endpoint. Open caps only need contact
    enclosure; the two ends of a ring together need one full sampled cut gap.
    Round outward on the native grid, and retain larger explicit retractions.
    """
    from math import ceil
    result=[]
    for part in parts:
        if part.kind=='rectangle':
            retreat=ceil(part.space/(2*grid))*grid
            result.append(part.model_copy(update={'beginOffset':min(part.beginOffset,-retreat),
                                                  'endOffset':min(part.endOffset,-retreat)}))
        else:result.append(part.model_copy(update={'beginOffset':0,'endOffset':0}))
    return tuple(result)

class GuardRecipe(Record):
    schema_version:Literal['colayout-mpp-recipe-2']='colayout-mpp-recipe-2'
    id:str
    name:str
    library:str
    technology_fingerprint:str
    kind:Literal['single','double']
    master_lpp:tuple[str,str]
    width:StrictInt
    parts:tuple[GuardPart,...]
    open_parts:tuple[GuardPart,...]
    min_side_dbu:StrictInt
    min_length_dbu:StrictInt
    source:dict=Field(default_factory=dict)
    validation:dict=Field(default_factory=dict)
    @model_validator(mode='after')
    def valid(self):
        if min(self.width,self.min_side_dbu,self.min_length_dbu)<=0 or not self.parts or not self.open_parts:raise ValueError('Invalid MPP recipe')
        if self.kind=='double':
            for parts in (self.parts,self.open_parts):
                cuts=[p for p in parts if p.kind=='rectangle']
                if len(cuts)!=2 or cuts[0].lpp!=cuts[1].lpp or (cuts[0].justification,cuts[0].separation)==(cuts[1].justification,cuts[1].separation):raise ValueError('Double requires two distinct contact rows')
        return self
    def geometry_key(self):return digest(self.model_dump(exclude={'name','source','validation'}))
    def check_profile(self,p):
        if self.technology_fingerprint!=p.native_fingerprint:raise LiteError('GUARD_PROCESS_MISMATCH')
        known={(r['layer'],r['purpose']) for r in p.layers}
        if self.master_lpp not in known or any(part.lpp not in known for part in (*self.parts,*self.open_parts)):raise LiteError('GUARD_LAYER_UNKNOWN')
        values=[self.width,self.min_side_dbu,self.min_length_dbu]+[v for part in (*self.parts,*self.open_parts) for v in part.model_dump().values() if type(v) is int]
        if any(v%p.grid for v in values):raise LiteError('GUARD_RECIPE_OFF_GRID')
    def ready(self):
        # Generation qualification is not a DRC/LVS signoff of a placed guard.
        return self.validation.get('status')=='passed' and self.validation.get('geometry_key')==self.geometry_key() and set(self.validation.get('forms',[]))=={'ring','path'}
    def payload(self,bbox,grid,net_intent=None,*,points=None):
        if net_intent is not None and not isinstance(net_intent,str):raise LiteError('INVALID_GUARD_NET_INTENT')
        if points is None:
            closed=True
            (x,y),(xx,yy)=bbox
            if min(xx-x,yy-y)<self.min_side_dbu:raise LiteError('GUARD_TOO_SMALL')
            mid=((x+xx)//(2*grid))*grid;points=[(mid,y),(xx,y),(xx,yy),(x,yy),(x,y),(mid,y)]
        else:
            raw=[tuple(p) for p in points]
            if len(raw)>=2 and raw[0]==raw[-1]:
                closed=True
                from math import ceil
                seam_min=max(
                    [self.min_side_dbu]
                    + [2*(ceil(p.space/(2*grid))*grid+p.length) for p in self.parts if p.kind=='rectangle']
                )
                points=normalize_closed_orthogonal_ring(raw,grid,self.min_length_dbu,min_seam_dbu=seam_min)
                Shape(kind='path',lpp=self.master_lpp,points=points,width=self.width)
            else:
                closed=False
                points=raw
                Shape(kind='path',lpp=self.master_lpp,points=points,width=self.width)
                if any(a[0]!=b[0] and a[1]!=b[1] for a,b in zip(points,points[1:])):raise LiteError('MPP_ORTHOGONAL_REQUIRED','当前生成配方支持水平、竖直及90°转角；斜向MPP需要另行验证孔阵列。')
                if any(max(abs(a[0]-b[0]),abs(a[1]-b[1]))<self.min_length_dbu for a,b in zip(points,points[1:])):raise LiteError('MPP_SEGMENT_TOO_SHORT')
        if any(type(v) is not int or v%grid for point in points for v in point):raise LiteError('OFF_GRID')
        def native(v):return ('yes' if v else 'no') if isinstance(v,bool) else str(v) if type(v) is int else v
        return {'version':'mpp-generation-2','recipe_id':self.id,'recipe_key':self.geometry_key(),
            'master_lpp':self.master_lpp,'width':str(self.width),'points':[[str(v) for v in p] for p in points],
            'parts':[{k:native(v) for k,v in part.model_dump(exclude_none=True).items()} for part in (closed_termination(self.parts,grid) if closed else self.open_parts)],'net_intent':net_intent}

def migrate_recipes(rows,grid):
    """Read old configuration only; never remove existing layout geometry."""
    result=[]
    for raw in rows or []:
        if raw.get('kind')=='nested':continue
        if raw.get('schema_version')=='colayout-guard-recipe-1':
            if len(raw.get('components',[]))!=1:continue
            c=raw['components'][0];parts=tuple(GuardPart.model_validate(p) for p in c['parts'])
            raw={k:v for k,v in raw.items() if k not in ('schema_version','components','validation')}
            raw.update(schema_version='colayout-mpp-recipe-2',master_lpp=c['master_lpp'],width=c['width'],parts=parts,
                open_parts=open_termination(parts,c['width'],grid),min_length_dbu=raw['min_side_dbu'],validation={'status':'requires_path_validation'})
        result.append(GuardRecipe.model_validate(raw).model_dump(mode='json'))
    return result

def sampled(recipe):
    source=recipe.source
    return bool(source.get('sample',{}).get('library') and source.get('sample',{}).get('cell')
                and source.get('source_digest') and source.get('native_id'))

def native_templates(profile):
    # Double rows require a sampled recipe, including when the PDK happens to
    # ship a double-row template. No sample means neither ring nor path support.
    from .sexpr import parse_native
    result=[]
    for template in profile.guard_templates:
        try:
            definition=parse_native(template['definition'])
            if isinstance(definition,list) and len((definition+[None]*4)[3] or [])<=1:result.append(template)
        except (ValueError,TypeError,KeyError):continue
    return result

def available(profile,kind=None):return [r.model_dump() for raw in profile.guard_recipes if (r:=GuardRecipe.model_validate(raw)).ready() and (r.kind!='double' or sampled(r)) and (kind is None or r.kind==kind)]
def configured(profile,raw,*,validation=False):
    recipe=GuardRecipe.model_validate(raw);recipe.check_profile(profile)
    if not any(GuardRecipe.model_validate(saved)==recipe for saved in profile.guard_recipes) or (not validation and not recipe.ready()):raise LiteError('GUARD_RECIPE_NOT_CONFIGURED')
    if recipe.kind=='double' and not sampled(recipe):raise LiteError('GUARD_SAMPLE_REQUIRED','双排保护环和开放路径需先提供样例并完成工艺审核。')
    return recipe
def summary(profile):return '；'.join(label+'：'+('已配置' if (bool(native_templates(profile)) if kind=='single' else False) or available(profile,kind) else '未配置') for kind,label in [('single','单排 MPP'),('double','双排 MPP')])
