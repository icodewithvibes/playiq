"""
PlayIQ – realistic player builder (MPFB / MakeHuman, all assets CC0).

Builds a real human (face, eyes, brows, lashes, hair, muscles) with MPFB,
re-rests the rig to arms-down, renames bones to the PlayIQ names, dresses it
in the Salem Academy uniform (loose jersey + shorts garments with cylindrical
UVs the web app paints the home/away designs onto, plus cloth bones driven by
spring physics in the app), keys the procedural animations from anims.py and exports a GLB.

Needs Blender 5.x with the MPFB extension and the makehuman_system_assets pack.
Run headless (output goes to the PLAYIQ_LOG file):
  blender --background --python build_mpfb.py -- <out_dir> <variant a|b|c> [--render <dir>]
"""
import bpy, bmesh, math, os, sys, importlib, re, traceback
if os.environ.get('PLAYIQ_LOG'):
    sys.stdout = sys.stderr = open(os.environ['PLAYIQ_LOG'], 'w', buffering=1)
from mathutils import Vector, Quaternion, Matrix

argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = argv[0] if argv else os.path.dirname(os.path.abspath(__file__))
VARIANT = argv[1] if len(argv) > 1 else 'a'
RENDER = '--render' in argv
RENDER_DIR = argv[argv.index('--render') + 1] if RENDER else OUT

BASE = 'bl_ext.blender_org.mpfb'
if BASE not in bpy.context.preferences.addons:
    bpy.ops.preferences.addon_enable(module=BASE)
mod = lambda n: importlib.import_module(BASE + '.services.' + n)
HS = mod('humanservice').HumanService
TS = mod('targetservice').TargetService
UD = mod('locationservice').LocationService.get_user_data()
A = lambda *p: os.path.join(UD, *p)

# ---- the three looks (different faces / builds / skin / hair) -------------
VARIANTS = {
    'a': dict(race={'african': 0.85, 'caucasian': 0.05, 'asian': 0.10}, muscle=0.85, weight=0.55, proportions=0.9, age=0.40,
              skin='young_african_male', hair='afro01', eyes='brown', brows='eyebrow001'),
    'b': dict(race={'african': 0.05, 'caucasian': 0.9, 'asian': 0.05}, muscle=0.8, weight=0.5, proportions=0.85, age=0.40,
              skin='young_caucasian_male2', hair='short04', eyes='brownlight', brows='eyebrow003'),
    'c': dict(race={'african': 0.55, 'caucasian': 0.15, 'asian': 0.30}, muscle=0.9, weight=0.6, proportions=0.9, age=0.42,
              skin='middleage_african_male', hair='short02', eyes='brown', brows='eyebrow007'),
}
V = VARIANTS[VARIANT]
TARGET_H = 1.93          # meters, top of head (same as the old procedural model)

for o in list(bpy.data.objects):
    bpy.data.objects.remove(o)
scene = bpy.context.scene
scene.render.fps = 30

def eval_height(ob):
    dg = bpy.context.evaluated_depsgraph_get()
    me = ob.evaluated_get(dg).to_mesh()
    h = max(v.co.z for v in me.vertices) - min(v.co.z for v in me.vertices)
    ob.evaluated_get(dg).to_mesh_clear()
    return h

macro = TS.get_default_macro_info_dict()
macro.update(gender=1.0, age=V['age'], muscle=V['muscle'], weight=V['weight'], proportions=V['proportions'], height=0.7)
macro['race'] = V['race']
bm_ob = HS.create_human(macro_detail_dict=macro)
print('PLAYIQ raw height', round(eval_height(bm_ob), 3))

rig = HS.add_builtin_rig(bm_ob, 'game_engine')
rig.name = 'Player'

def add(path, kind):
    try:
        return HS.add_mhclo_asset(A(*path), bm_ob, asset_type=kind, subdiv_levels=0, material_type='NONE')
    except Exception:
        traceback.print_exc()
        return None
eyes = add(('eyes', 'high-poly', 'high-poly.mhclo'), 'Eyes')
brows = add(('eyebrows', V['brows'], V['brows'] + '.mhclo'), 'Eyebrows')
lashes = add(('eyelashes', 'eyelashes01', 'eyelashes01.mhclo'), 'Eyelashes')
hair = add(('hair', V['hair'], V['hair'] + '.mhclo'), 'Hair')
shoes = add(('clothes', 'shoes05', 'shoes05.mhclo'), 'Clothes')
parts = {'body': bm_ob, 'eyes': eyes, 'brows': brows, 'lashes': lashes, 'hair': hair, 'shoes': shoes}
parts = {k: v for k, v in parts.items() if v}
print('PLAYIQ parts', {k: (v.name, len(v.data.vertices)) for k, v in parts.items()})

# ---------------------------------------------------------------------------
# Re-rest: MakeHuman stands in an A-pose with bent elbows and wide feet.
# The PlayIQ animations are authored for arms hanging straight down, so pose
# the rig that way and make it the new rest pose (baking meshes to match).
# ---------------------------------------------------------------------------
bpy.ops.object.select_all(action='DESELECT')
bpy.context.view_layer.objects.active = rig
rig.select_set(True)
bpy.ops.object.mode_set(mode='POSE')
def aim(name, d):
    pb = rig.pose.bones[name]
    bpy.context.view_layer.update()
    cur = (pb.tail - pb.head).normalized()
    q = cur.rotation_difference(Vector(d).normalized())
    pb.matrix = Matrix.Translation(pb.head) @ q.to_matrix().to_4x4() @ Matrix.Translation(-pb.head) @ pb.matrix
    bpy.context.view_layer.update()
foot_dir = {s: (rig.pose.bones['foot_' + s].tail - rig.pose.bones['foot_' + s].head).copy() for s in 'lr'}
for s, k in (('l', 1), ('r', -1)):
    aim('upperarm_' + s, (0.10 * k, 0.0, -1))
    aim('lowerarm_' + s, (0.05 * k, -0.04, -1))
    aim('hand_' + s, (0.02 * k, -0.05, -1))
    aim('thigh_' + s, (0.025 * k, -0.02, -1))
    aim('calf_' + s, (0.0, 0.03, -1))
    aim('foot_' + s, foot_dir[s])
bpy.ops.object.mode_set(mode='OBJECT')

# bake every mesh (shape keys + masks + the new pose) into plain geometry
dg = bpy.context.evaluated_depsgraph_get()
for k, ob in parts.items():
    me = bpy.data.meshes.new_from_object(ob.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
    old = ob.data
    ob.modifiers.clear()
    if ob.data.shape_keys:
        ob.shape_key_clear()
    ob.data = me
    me.name = 'Player_' + k
    print('PLAYIQ baked', k, len(me.vertices), 'groups', len(ob.vertex_groups))
bpy.context.view_layer.objects.active = rig
bpy.ops.object.mode_set(mode='POSE')
bpy.ops.pose.armature_apply(selected=False)
bpy.ops.object.mode_set(mode='OBJECT')

# scale to height, feet on the floor, apply transforms
allv = [ob.matrix_world @ v.co for ob in parts.values() for v in ob.data.vertices]
minz, maxz = min(v.z for v in allv), max(v.z for v in allv)
f = TARGET_H / (maxz - minz)
print('PLAYIQ rest height', round(maxz - minz, 3), 'scale', round(f, 4))
for ob in parts.values():
    mw = ob.matrix_world.copy()
    ob.parent = None
    ob.matrix_world = mw
for ob in [rig, *parts.values()]:
    ob.location = (ob.location.x * f, ob.location.y * f, (ob.location.z - minz) * f)
    ob.scale = (ob.scale.x * f, ob.scale.y * f, ob.scale.z * f)
bpy.ops.object.select_all(action='DESELECT')
for ob in [rig, *parts.values()]:
    ob.select_set(True)
bpy.context.view_layer.objects.active = rig
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

# ---- rename bones to the PlayIQ names --------------------------------------
REN = {'pelvis': 'hips', 'spine_01': 'spine', 'spine_03': 'chest', 'neck_01': 'neck', 'head': 'head'}
for s, S in (('l', 'L'), ('r', 'R')):
    REN.update({f'clavicle_{s}': f'shoulder_{S}', f'upperarm_{s}': f'upper_arm_{S}', f'lowerarm_{s}': f'forearm_{S}',
                f'hand_{s}': f'hand_{S}', f'thigh_{s}': f'thigh_{S}', f'calf_{s}': f'shin_{S}', f'foot_{s}': f'foot_{S}',
                f'ball_{s}': f'toe_{S}'})
for old, new in REN.items():
    if old in rig.data.bones and old != new:
        rig.data.bones[old].name = new
    for ob in parts.values():
        vg = ob.vertex_groups.get(old)
        if vg and old != new:
            vg.name = new
for ob in parts.values():
    ob.parent = rig
    ob.matrix_parent_inverse = Matrix.Identity(4)
    m = ob.modifiers.new('Armature', 'ARMATURE')
    m.object = rig
body = bm_ob
body.name = 'PlayerBody'
body_me = body.data

# ---- design-height map: torso landmarks line up with the old model so the
# ---- uniform thresholds and the app's texture painters (JZ/SZ) still fit
bones = rig.data.bones
L = [(0.0, 0.0),
     (bones['shin_L'].head_local.z, 0.55),
     (bones['thigh_L'].head_local.z, 0.95),
     (bones['upper_arm_L'].head_local.z, 1.465),
     ((bones['neck'].head_local.z + bones['head'].head_local.z) / 2, 1.58),
     (TARGET_H, 1.93)]
def _interp(x, pts):
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x <= x1 or (x1, y1) == pts[-1]:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
def zd(zr): return _interp(zr, L)                      # real z -> design height
def zr(h): return _interp(h, [(b, a) for a, b in L])   # design height -> real z
print('PLAYIQ landmarks', [(round(a, 3), b) for a, b in L])
torso = [v.co for v in body_me.vertices if 1.25 < zd(v.co.z) < 1.45 and abs(v.co.x) < 0.12]
YC = sum(v.y for v in torso) / max(1, len(torso))
print('PLAYIQ torso center y', round(YC, 4))

# ---------------------------------------------------------------------------
# Materials (glTF-friendly Principled BSDF with the MakeHuman textures)
# ---------------------------------------------------------------------------
def parse_mhmat(path):
    d = {}
    for line in open(path, encoding='utf-8', errors='ignore'):
        p = line.strip().split(None, 1)
        if len(p) == 2 and not p[0].startswith('#'):
            d.setdefault(p[0], p[1])
    return d
def tex_mat(name, mhmat, size=1024, alpha=False, rough=0.55, normal=True):
    d = parse_mhmat(mhmat)
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes.get('Principled BSDF')
    bsdf.inputs['Roughness'].default_value = rough
    folder = os.path.dirname(mhmat)
    if d.get('diffuseTexture'):
        img = bpy.data.images.load(os.path.join(folder, os.path.basename(d['diffuseTexture'])))
        if max(img.size) > size:
            img.scale(size, size)
        img.name = name + '_tex'
        t = nt.nodes.new('ShaderNodeTexImage'); t.image = img
        nt.links.new(t.outputs['Color'], bsdf.inputs['Base Color'])
        if alpha:
            nt.links.new(t.outputs['Alpha'], bsdf.inputs['Alpha'])
            if hasattr(m, 'blend_method'):
                m.blend_method = 'CLIP'
    nk = d.get('normalmapTexture')
    if normal and nk and os.path.isfile(os.path.join(folder, os.path.basename(nk))):
        img = bpy.data.images.load(os.path.join(folder, os.path.basename(nk)))
        img.colorspace_settings.name = 'Non-Color'
        if max(img.size) > size:
            img.scale(size, size)
        t = nt.nodes.new('ShaderNodeTexImage'); t.image = img
        nm = nt.nodes.new('ShaderNodeNormalMap'); nm.inputs['Strength'].default_value = 0.6
        nt.links.new(t.outputs['Color'], nm.inputs['Color'])
        nt.links.new(nm.outputs['Normal'], bsdf.inputs['Normal'])
    return m
def flat(name, rgb, rough=0.8):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes.get('Principled BSDF')
    b.inputs['Base Color'].default_value = (*rgb, 1)
    b.inputs['Roughness'].default_value = rough
    m.diffuse_color = (*rgb, 1)
    return m
def first(folder, ext):
    for fn in sorted(os.listdir(folder)):
        if fn.endswith(ext):
            return os.path.join(folder, fn)
def set_mats(ob, mats):
    ob.data.materials.clear()
    for m in mats:
        ob.data.materials.append(m)
    for p in ob.data.polygons:
        p.material_index = 0
        p.use_smooth = True

skin_m = tex_mat('Skin', first(A('skins', V['skin']), '.mhmat'), 1024, rough=0.5)
set_mats(body, [skin_m, flat('UnderJersey', (0.9, 0.9, 0.9)), flat('UnderShorts', (0.9, 0.9, 0.9)), flat('Socks', (0.95, 0.95, 0.95), 0.9)])
if 'eyes' in parts:
    set_mats(eyes, [tex_mat('Eyes', A('eyes', 'materials', V['eyes'] + '.mhmat'), 512, alpha=True, rough=0.15)])
if 'brows' in parts:
    set_mats(brows, [tex_mat('Brows', first(A('eyebrows', V['brows']), '.mhmat'), 256, alpha=True, rough=0.9)])
if 'lashes' in parts:
    set_mats(lashes, [tex_mat('Lashes', first(A('eyelashes', 'eyelashes01'), '.mhmat'), 256, alpha=True, rough=0.9)])
if 'hair' in parts:
    set_mats(hair, [tex_mat('Hair', first(A('hair', V['hair']), '.mhmat'), 512, alpha=True, rough=0.85)])
if 'shoes' in parts:
    set_mats(shoes, [tex_mat('Shoes', first(A('clothes', 'shoes05'), '.mhmat'), 512, rough=0.6)])

# ---------------------------------------------------------------------------
# Uniform: body regions + loose JERSEY and SHORTS garments (as before)
# ---------------------------------------------------------------------------
VGN = {vg.index: vg.name for vg in body.vertex_groups}
def wsum(v, names):
    return sum(g.weight for g in v.groups if VGN.get(g.group) in names)
ARM = {f'{b}_{sd}' for b in ('upper_arm', 'forearm', 'hand') for sd in 'LR'} | {n for n in VGN.values() if re.match(r'(thumb|index|middle|ring|pinky)_0\d_[lr]$', n)}
SHO = {'shoulder_L', 'shoulder_R'}
LEG = {f'{b}_{sd}' for b in ('shin', 'foot', 'toe') for sd in 'LR'}
va = [wsum(v, ARM) for v in body_me.vertices]
vs = [wsum(v, SHO) for v in body_me.vertices]
vl = [wsum(v, LEG) for v in body_me.vertices]
fw = lambda p, arr: sum(arr[i] for i in p.vertices) / len(p.vertices)
def is_neck(p):
    c = p.center; h = zd(c.z); ax = abs(c.x); y = c.y - YC
    return (y < 0 and ax < (h - 1.462) * 0.8) or (y >= 0 and h > 1.548 and ax < 0.075)
def jersey_pred(p):
    c = p.center; h = zd(c.z)
    if fw(p, va) > 0.35 or not (0.93 <= h < 1.575) or is_neck(p): return False
    if fw(p, vs) > 0.5 and abs(c.x) > 0.15: return False
    return True
def shorts_pred(p):
    c = p.center; h = zd(c.z)
    return fw(p, va) <= 0.35 and fw(p, vl) < 0.5 and 0.56 <= h < 1.045 and abs(c.x) < 0.26
SOCK_TOP = zr(0.30)
def eroded(pred, rings=2):
    # the white under-layer stays a couple of rings inside the garment edge,
    # so its polygon stair-steps never peek out past the smooth garment hem
    inside = [pred(p) for p in body_me.polygons]
    for _ in range(rings):
        edge = set()
        for p in body_me.polygons:
            if not inside[p.index]:
                edge.update(p.vertices)
        inside = [inside[p.index] and not any(v in edge for v in p.vertices) for p in body_me.polygons]
    return inside
UJ, US = eroded(jersey_pred), eroded(shorts_pred)
for p in body_me.polygons:
    c = p.center
    m = 0
    if c.z < SOCK_TOP and abs(c.x) < 0.25: m = 3
    elif UJ[p.index]: m = 1
    elif US[p.index]: m = 2
    p.material_index = m

def cyl_uv(bmh, z0, z1):
    uvl = bmh.loops.layers.uv.new('UVMap')
    for fc in bmh.faces:
        us = [(math.atan2(l.vert.co.x, -(l.vert.co.y - YC)) / (2 * math.pi) + 0.75) % 1.0 for l in fc.loops]
        if max(us) - min(us) > 0.5:
            us = [u + 1 if u < 0.5 else u for u in us]
        for l, u in zip(fc.loops, us):
            l[uvl].uv = (u, (zd(l.vert.co.z) - z0) / (z1 - z0))

def garment(name, pred, offset_fn, matname, z0, z1, hem=None):
    me2 = body_me.copy(); me2.name = name
    for uv in list(me2.uv_layers):
        me2.uv_layers.remove(uv)
    ob = bpy.data.objects.new(name, me2); scene.collection.objects.link(ob)
    for i in sorted(VGN): ob.vertex_groups.new(name=VGN[i])
    ob.parent = rig
    ob.modifiers.new('Armature', 'ARMATURE').object = rig
    keep = [pred(p) for p in body_me.polygons]
    bmh = bmesh.new(); bmh.from_mesh(me2); bmh.faces.ensure_lookup_table()
    bmesh.ops.delete(bmh, geom=[fc for fc in bmh.faces if not keep[fc.index]], context='FACES')
    bmesh.ops.delete(bmh, geom=[v for v in bmh.verts if not v.link_faces], context='VERTS')
    # smooth every opening (neck, armholes, legs) along its own edge loop so
    # the cut follows a clean line instead of the body's polygon stair-steps
    bnd = [v for v in bmh.verts if any(e.is_boundary for e in v.link_edges)]
    nbr = {v: [e.other_vert(v) for e in v.link_edges if e.is_boundary] for v in bnd}
    for _ in range(10):
        new = {v: sum((n.co for n in nbr[v]), Vector()) / len(nbr[v]) for v in bnd if len(nbr[v]) == 2}
        for v, c in new.items():
            v.co = v.co.lerp(c, 0.6)
    if hem:
        below, target = hem
        for v in bnd:
            if zd(v.co.z) < below:
                v.co.z = zr(target)
    bmh.normal_update()
    for v in bmh.verts:
        v.co += v.normal * offset_fn(zd(v.co.z))
    cyl_uv(bmh, z0, z1)
    bmh.to_mesh(me2); bmh.free()
    me2.materials.clear(); me2.materials.append(flat(matname, (1, 1, 1), 0.75))
    for p in me2.polygons:
        p.material_index = 0; p.use_smooth = True
    return ob

JZ0, JZ1, SZ0, SZ1 = 0.86, 1.62, 0.55, 1.06
jersey = garment('Jersey', jersey_pred, lambda h: 0.014 + max(0.0, 1.08 - h) * 0.12, 'KitJersey', JZ0, JZ1, hem=(1.0, 0.925))
shorts = garment('Shorts', shorts_pred, lambda h: 0.010 + max(0.0, 0.86 - h) * 0.12, 'KitShorts', SZ0, SZ1, hem=(0.72, 0.565))
print('PLAYIQ garments', len(jersey.data.vertices), len(shorts.data.vertices))

# cloth bones
bpy.ops.object.select_all(action='DESELECT')
bpy.context.view_layer.objects.active = rig
rig.select_set(True)
bpy.ops.object.mode_set(mode='EDIT')
arm = rig.data
def B(name, head, tail, parent):
    b = arm.edit_bones.new(name)
    b.head, b.tail, b.roll = head, tail, 0.0
    b.parent = arm.edit_bones[parent]
B('cloth_jersey_F', Vector((0, YC - 0.15, zr(1.12))), Vector((0, YC - 0.17, zr(0.92))), 'hips')
B('cloth_jersey_B', Vector((0, YC + 0.13, zr(1.12))), Vector((0, YC + 0.15, zr(0.92))), 'hips')
for sd, s in (('L', 1), ('R', -1)):
    kx = arm.edit_bones['thigh_' + sd].head.x
    B('cloth_shorts_' + sd, Vector((kx + 0.01 * s, YC, zr(0.86))), Vector((kx + 0.02 * s, YC, zr(0.57))), 'thigh_' + sd)
bpy.ops.object.mode_set(mode='OBJECT')
def add_cloth_weights(ob, fn):
    groups = {}
    for v in ob.data.vertices:
        r = fn(zd(v.co.z), v.co)
        if not r: continue
        bone, w = r
        if w <= 0: continue
        for g in v.groups: g.weight *= (1 - w)
        if bone not in groups: groups[bone] = ob.vertex_groups.new(name=bone)
        groups[bone].add([v.index], w, 'REPLACE')
add_cloth_weights(jersey, lambda h, co: ('cloth_jersey_F' if co.y < YC else 'cloth_jersey_B', min(1, max(0, (1.12 - h) / 0.2)) * 0.85) if h < 1.12 else None)
add_cloth_weights(shorts, lambda h, co: ('cloth_shorts_L' if co.x > 0 else 'cloth_shorts_R', min(1, max(0, (0.86 - h) / 0.29)) * 0.6) if h < 0.86 else None)

# ---------------------------------------------------------------------------
# Animations – procedural, IK-planted feet (see anims.py)
# ---------------------------------------------------------------------------
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import anims
an = anims.build(rig)
clips = {n: (act, an.info[n]['frames']) for n, act in an.actions.items()}

# ---------------------------------------------------------------------------
# Optional preview renders
# ---------------------------------------------------------------------------
if RENDER:
    os.makedirs(RENDER_DIR, exist_ok=True)
    scene.render.engine = 'BLENDER_EEVEE_NEXT' if 'BLENDER_EEVEE_NEXT' in [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items] else 'BLENDER_EEVEE'
    scene.render.resolution_x, scene.render.resolution_y = 420, 560
    for m in (jersey.data.materials[0], shorts.data.materials[0], body.data.materials[1], body.data.materials[2]):
        m.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (0.92, 0.92, 0.9, 1)
    world = bpy.data.worlds.new('w'); scene.world = world
    world.use_nodes = True
    world.node_tree.nodes['Background'].inputs['Color'].default_value = (0.25, 0.27, 0.27, 1)
    world.node_tree.nodes['Background'].inputs['Strength'].default_value = 1.0
    sun = bpy.data.objects.new('sun', bpy.data.lights.new('sun', 'SUN')); scene.collection.objects.link(sun)
    sun.data.energy = 3.5; sun.rotation_euler = (math.radians(50), 0, math.radians(30))
    cam = bpy.data.objects.new('cam', bpy.data.cameras.new('cam'))
    scene.collection.objects.link(cam); scene.camera = cam
    def shot(tag, loc, look, lens=50):
        cam.location = loc; cam.data.lens = lens
        cam.rotation_euler = (Vector(look) - Vector(loc)).to_track_quat('-Z', 'Y').to_euler()
        scene.render.filepath = os.path.join(RENDER_DIR, f'{VARIANT}_{tag}.png')
        bpy.ops.render.render(write_still=True)
    rig.animation_data.action = clips['Idle'][0]; scene.frame_set(0)
    shot('full', (1.6, -4.2, 1.2), (0, 0, 0.98), 45)
    shot('face', (0.25, -0.9, 1.78), (0, 0, 1.76), 85)
    for nm, fr in (('Run', 0), ('Screen', 0), ('Shoot', 19), ('Defense', 0)):
        rig.animation_data.action = clips[nm][0]; scene.frame_set(fr)
        shot(nm.lower(), (2.6, -3.6, 1.2), (0, 0, 0.95), 40)

# ---------------------------------------------------------------------------
# NLA tracks + GLB export
# ---------------------------------------------------------------------------
ad = rig.animation_data
for name, (act, last) in clips.items():
    tr = ad.nla_tracks.new(); tr.name = name
    tr.strips.new(name, 0, act); tr.mute = False
ad.action = None
an.solve(anims.stance())
os.makedirs(OUT, exist_ok=True)
bpy.ops.object.select_all(action='DESELECT')
for ob in [rig, *parts.values(), jersey, shorts]:
    ob.select_set(True)
fn = os.path.join(OUT, f'player_{VARIANT}.glb')
bpy.ops.export_scene.gltf(filepath=fn, export_format='GLB', use_selection=True,
                          export_animation_mode='NLA_TRACKS', export_image_format='AUTO')
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, f'player_{VARIANT}.blend'))
print('PLAYIQ exported', fn, os.path.getsize(fn))
