"""
PlayIQ – player model + animation builder for Blender (tested on 5.3).

Builds an athletic basketball player (skinned mesh + armature) with
separate materials (Skin, Jersey, JerseyTrim, Shorts, Socks, Shoes, Hair)
so the web app can recolor jerseys per team, then keys these animations:
Idle, Run, Defense, Screen, Dribble, Pass, Shoot – and exports a GLB.

Run headless:
  blender --background --factory-startup --python build_player.py -- <out_dir> [--render]
"""
import bpy, math, os, sys
if os.environ.get('PLAYIQ_LOG'):
    sys.stdout = sys.stderr = open(os.environ['PLAYIQ_LOG'], 'w', buffering=1)
from mathutils import Vector, Quaternion

argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = argv[0] if argv else os.path.dirname(os.path.abspath(__file__))
RENDER = '--render' in argv
RENDER_DIR = argv[argv.index('--render') + 1] if RENDER and len(argv) > argv.index('--render') + 1 else OUT

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.fps = 30

# ---------------------------------------------------------------------------
# 1. Body shape: a vertex skeleton with per-vertex radii -> Skin modifier.
#    Radii are shaped for an athletic build (delts, biceps, quads, calves).
#    Character faces -Y, +X is the player's LEFT. Units: meters.
# ---------------------------------------------------------------------------
pts, order, edges = {}, [], []
def P(name, co, r, parent=None):
    pts[name] = (Vector(co), r if isinstance(r, tuple) else (r, r))
    order.append(name)
    if parent:
        edges.append((parent, name))

P('pelvis', (0, 0.01, 0.99), (0.155, 0.12))
P('waist', (0, 0, 1.12), (0.13, 0.098), 'pelvis')
P('abs', (0, -0.005, 1.25), (0.145, 0.10), 'waist')
P('chest', (0, -0.014, 1.37), (0.19, 0.125), 'abs')
P('upchest', (0, 0.0, 1.47), (0.165, 0.1), 'chest')
P('neck', (0, 0.008, 1.58), (0.062, 0.066), 'upchest')
P('jaw', (0, -0.03, 1.665), (0.078, 0.08), 'neck')
P('head', (0, -0.008, 1.735), (0.112, 0.126), 'jaw')
P('nose', (0, -0.112, 1.715), (0.016, 0.02), 'head')
P('headtop', (0, 0.01, 1.83), (0.095, 0.108), 'head')
for s, sd in ((1, 'L'), (-1, 'R')):
    P('clav' + sd, (0.11 * s, 0.0, 1.49), (0.07, 0.06), 'upchest')
    P('shoulder' + sd, (0.215 * s, 0.0, 1.465), (0.088, 0.08), 'clav' + sd)
    P('bicep' + sd, (0.242 * s, -0.012, 1.33), (0.062, 0.066), 'shoulder' + sd)
    P('elbow' + sd, (0.26 * s, 0.0, 1.19), (0.045, 0.045), 'bicep' + sd)
    P('forearm' + sd, (0.27 * s, -0.006, 1.075), (0.052, 0.047), 'elbow' + sd)
    P('wrist' + sd, (0.28 * s, 0.0, 0.945), (0.029, 0.024), 'forearm' + sd)
    P('hand' + sd, (0.286 * s, -0.006, 0.865), (0.042, 0.02), 'wrist' + sd)
    P('fingers' + sd, (0.288 * s, -0.008, 0.80), (0.034, 0.016), 'hand' + sd)
    P('hip' + sd, (0.092 * s, 0.0, 0.95), (0.1, 0.1), 'pelvis')
    P('quad' + sd, (0.11 * s, -0.012, 0.77), (0.095, 0.094), 'hip' + sd)
    P('knee' + sd, (0.108 * s, 0.0, 0.55), (0.058, 0.058), 'quad' + sd)
    P('calf' + sd, (0.108 * s, 0.022, 0.40), (0.064, 0.068), 'knee' + sd)
    P('ankle' + sd, (0.108 * s, 0.0, 0.11), (0.036, 0.036), 'calf' + sd)
    P('toe' + sd, (0.108 * s, -0.155, 0.045), (0.052, 0.036), 'ankle' + sd)
    P('heel' + sd, (0.108 * s, 0.035, 0.05), (0.046, 0.042), 'ankle' + sd)

idx = {n: i for i, n in enumerate(order)}
me = bpy.data.meshes.new('skel')
me.from_pydata([pts[n][0] for n in order], [(idx[a], idx[b]) for a, b in edges], [])
skel = bpy.data.objects.new('skel', me)
scene.collection.objects.link(skel)
skin = skel.modifiers.new('Skin', 'SKIN')
skin.branch_smoothing = 0.6
skin.use_smooth_shade = True
for n in order:
    sv = me.skin_vertices[0].data[idx[n]]
    sv.radius = pts[n][1]
    sv.use_root = (n == 'pelvis')
sub = skel.modifiers.new('Sub', 'SUBSURF')
sub.levels = 2
sub.render_levels = 2

dg = bpy.context.evaluated_depsgraph_get()
body_me = bpy.data.meshes.new_from_object(skel.evaluated_get(dg))
bpy.data.objects.remove(skel)
body_me.name = 'PlayerBody'
minz = min(v.co.z for v in body_me.vertices)
for v in body_me.vertices:
    v.co.z -= minz
for p in body_me.polygons:
    p.use_smooth = True
body = bpy.data.objects.new('PlayerBody', body_me)
scene.collection.objects.link(body)

# ---------------------------------------------------------------------------
# 2. Materials by body region (uniform = jersey + shorts + socks + shoes)
# ---------------------------------------------------------------------------
def mat(name, rgb, rough=0.6):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    bsdf = m.node_tree.nodes.get('Principled BSDF')
    bsdf.inputs['Base Color'].default_value = (*rgb, 1)
    bsdf.inputs['Roughness'].default_value = rough
    m.diffuse_color = (*rgb, 1)
    return m
MATS = [mat('Skin', (0.42, 0.25, 0.16), 0.55), mat('UnderJersey', (0.9, 0.9, 0.9), 0.8),
        mat('UnderShorts', (0.9, 0.9, 0.9), 0.8), mat('Socks', (0.95, 0.95, 0.95), 0.9),
        mat('Shoes', (0.12, 0.12, 0.14), 0.4), mat('Hair', (0.05, 0.04, 0.035), 0.9)]
for m in MATS:
    body_me.materials.append(m)
M = {m.name: i for i, m in enumerate(MATS)}
z = lambda h: h - minz  # convert design heights to shifted heights

# ---------------------------------------------------------------------------
# 3. Armature (bone names use _L/_R so three.js keeps them intact)
# ---------------------------------------------------------------------------
arm = bpy.data.armatures.new('Rig')
rig = bpy.data.objects.new('Player', arm)
scene.collection.objects.link(rig)
bpy.context.view_layer.objects.active = rig
rig.select_set(True)
bpy.ops.object.mode_set(mode='EDIT')
def V(n, dz=0.0):
    v = pts[n][0].copy(); v.z += dz - minz; return v
def B(name, head, tail, parent=None, connect=False):
    b = arm.edit_bones.new(name)
    b.head, b.tail, b.roll = head, tail, 0.0
    if parent:
        b.parent = arm.edit_bones[parent]
        b.use_connect = connect
B('hips', V('pelvis'), V('waist'))
B('spine', V('waist'), V('abs'), 'hips', True)
B('chest', V('abs'), V('upchest'), 'spine', True)
B('neck', V('upchest', 0.03), V('neck', 0.04), 'chest')
B('head', V('neck', 0.04), V('headtop', 0.08), 'neck', True)
for sd in 'LR':
    s = 1 if sd == 'L' else -1
    B('shoulder_' + sd, V('upchest') + Vector((0.03 * s, 0, 0)), V('shoulder' + sd), 'chest')
    B('upper_arm_' + sd, V('shoulder' + sd), V('elbow' + sd), 'shoulder_' + sd, True)
    B('forearm_' + sd, V('elbow' + sd), V('wrist' + sd), 'upper_arm_' + sd, True)
    B('hand_' + sd, V('wrist' + sd), V('fingers' + sd, -0.03), 'forearm_' + sd, True)
    B('thigh_' + sd, V('hip' + sd), V('knee' + sd), 'hips')
    B('shin_' + sd, V('knee' + sd), V('ankle' + sd), 'thigh_' + sd, True)
    B('foot_' + sd, V('ankle' + sd), V('toe' + sd), 'shin_' + sd, True)
bpy.ops.object.mode_set(mode='OBJECT')

# skin the body (bone heat weights)
bpy.ops.object.select_all(action='DESELECT')
body.select_set(True); rig.select_set(True)
bpy.context.view_layer.objects.active = rig
bpy.ops.object.parent_set(type='ARMATURE_AUTO')
unweighted = sum(1 for v in body_me.vertices if not any(g.weight > 0.01 for g in v.groups))
print('PLAYIQ vertices:', len(body_me.vertices), 'unweighted:', unweighted)

# ---------------------------------------------------------------------------
# 3b. Uniform: body regions + separate loose JERSEY and SHORTS garments.
#     Garments are copies of the body surface pushed outward (looser at the
#     hem / leg openings), skinned to the same rig, with cylindrical UVs so
#     the app can paint the real Salem Academy home/away designs on them.
#     Cloth bones (hem front/back, shorts legs) are driven by spring physics
#     in the app so the fabric sways and flutters.
# ---------------------------------------------------------------------------
import bmesh
VGN = {vg.index: vg.name for vg in body.vertex_groups}
def wsum(v, names):
    return sum(g.weight for g in v.groups if VGN.get(g.group) in names)
ARM = {f'{b}_{sd}' for b in ('upper_arm', 'forearm', 'hand') for sd in 'LR'}
SHO = {'shoulder_L', 'shoulder_R'}
LEG = {f'{b}_{sd}' for b in ('shin', 'foot') for sd in 'LR'}
va = [wsum(v, ARM) for v in body_me.vertices]
vs = [wsum(v, SHO) for v in body_me.vertices]
vl = [wsum(v, LEG) for v in body_me.vertices]
fw = lambda p, arr: sum(arr[i] for i in p.vertices) / len(p.vertices)
def is_neck(p):
    c = p.center; zd = c.z + minz; ax = abs(c.x)
    return (c.y < 0 and ax < (zd - 1.462) * 0.8) or (c.y >= 0 and zd > 1.548 and ax < 0.075)
def jersey_pred(p):
    c = p.center; zd = c.z + minz
    if fw(p, va) > 0.35 or not (0.93 <= zd < 1.575) or is_neck(p): return False
    if fw(p, vs) > 0.5 and abs(c.x) > 0.15: return False   # deltoids stay bare (tank top)
    return True
def shorts_pred(p):
    c = p.center; zd = c.z + minz
    return fw(p, va) <= 0.35 and fw(p, vl) < 0.5 and 0.56 <= zd < 1.045 and abs(c.x) < 0.24
for p in body_me.polygons:
    c = p.center; zd = c.z + minz; ax = abs(c.x)
    m = 'Skin'
    if zd < 0.095: m = 'Shoes'
    elif zd < 0.27 and ax < 0.2: m = 'Socks'
    elif jersey_pred(p): m = 'UnderJersey'
    elif shorts_pred(p): m = 'UnderShorts'
    if zd > 1.78 or (zd > 1.70 and c.y > 0.03): m = 'Hair'
    p.material_index = M[m]

def cyl_uv(bm, z0, z1):
    uvl = bm.loops.layers.uv.new('UVMap')
    for f in bm.faces:
        us = [(math.atan2(l.vert.co.x, -l.vert.co.y) / (2 * math.pi) + 0.75) % 1.0 for l in f.loops]
        if max(us) - min(us) > 0.5:
            us = [u + 1 if u < 0.5 else u for u in us]
        for l, u in zip(f.loops, us):
            l[uvl].uv = (u, ((l.vert.co.z + minz) - z0) / (z1 - z0))

def garment(name, pred, offset_fn, matname, z0, z1, hem=None):
    me2 = body_me.copy(); me2.name = name
    ob = bpy.data.objects.new(name, me2); scene.collection.objects.link(ob)
    for i in sorted(VGN): ob.vertex_groups.new(name=VGN[i])
    ob.parent = rig
    ob.modifiers.new('Armature', 'ARMATURE').object = rig
    keep = [pred(p) for p in body_me.polygons]
    bm = bmesh.new(); bm.from_mesh(me2); bm.faces.ensure_lookup_table()
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if not keep[f.index]], context='FACES')
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context='VERTS')
    if hem:  # straighten the bottom opening(s) into a clean hem line
        below, target = hem
        for v in bm.verts:
            if any(e.is_boundary for e in v.link_edges) and v.co.z + minz < below:
                v.co.z = z(target)
    bm.normal_update()
    for v in bm.verts:
        v.co += v.normal * offset_fn(v.co.z + minz)
    cyl_uv(bm, z0, z1)
    bm.to_mesh(me2); bm.free()
    me2.materials.clear(); me2.materials.append(mat(matname, (1, 1, 1), 0.75))
    for p in me2.polygons:
        p.material_index = 0; p.use_smooth = True
    return ob

# UV height ranges (design meters) – the app's texture painter uses the same numbers
JZ0, JZ1, SZ0, SZ1 = 0.86, 1.62, 0.55, 1.06
jersey = garment('Jersey', jersey_pred, lambda zd: 0.016 + max(0.0, 1.08 - zd) * 0.12, 'KitJersey', JZ0, JZ1, hem=(1.0, 0.925))
shorts = garment('Shorts', shorts_pred, lambda zd: 0.010 + max(0.0, 0.86 - zd) * 0.12, 'KitShorts', SZ0, SZ1, hem=(0.72, 0.565))

# cloth bones
bpy.ops.object.select_all(action='DESELECT')
bpy.context.view_layer.objects.active = rig
bpy.ops.object.mode_set(mode='EDIT')
B('cloth_jersey_F', Vector((0, -0.15, z(1.12))), Vector((0, -0.17, z(0.92))), 'hips')
B('cloth_jersey_B', Vector((0, 0.13, z(1.12))), Vector((0, 0.15, z(0.92))), 'hips')
for sd, s in (('L', 1), ('R', -1)):
    B('cloth_shorts_' + sd, Vector((0.11 * s, 0, z(0.86))), Vector((0.115 * s, 0, z(0.57))), 'thigh_' + sd)
bpy.ops.object.mode_set(mode='OBJECT')
def add_cloth_weights(ob, fn):
    groups = {}
    for v in ob.data.vertices:
        r = fn(v.co.z + minz, v.co)
        if not r: continue
        bone, w = r
        if w <= 0: continue
        for g in v.groups: g.weight *= (1 - w)
        if bone not in groups: groups[bone] = ob.vertex_groups.new(name=bone)
        groups[bone].add([v.index], w, 'REPLACE')
add_cloth_weights(jersey, lambda zd, co: ('cloth_jersey_F' if co.y < 0 else 'cloth_jersey_B', min(1, max(0, (1.12 - zd) / 0.2)) * 0.85) if zd < 1.12 else None)
add_cloth_weights(shorts, lambda zd, co: ('cloth_shorts_L' if co.x > 0 else 'cloth_shorts_R', min(1, max(0, (0.86 - zd) / 0.29)) * 0.6) if zd < 0.86 else None)
print('PLAYIQ garments', len(jersey.data.vertices), len(shorts.data.vertices))

# ---------------------------------------------------------------------------
# 4. Animation helpers. Rotations are given about ARMATURE axes:
#    X = left/right axis. For bones hanging DOWN (arms, legs): X- swings
#    forward, X+ swings back. For bones pointing UP (spine/neck): X+ leans
#    forward. Y rotates out to the side (left side: Y- = out). Z = twist.
# ---------------------------------------------------------------------------
AX = {'X': Vector((1, 0, 0)), 'Y': Vector((0, 1, 0)), 'Z': Vector((0, 0, 1))}
def mirror(spec):
    out = {}
    for b, rots in spec.items():
        nb = b[:-1] + ('R' if b.endswith('L') else 'L') if b[-2:] in ('_L', '_R') else b
        out[nb] = [(a, d if a == 'X' else -d) for a, d in rots]
    return out
def both(spec_left):
    """spec for _L bones, auto-mirrored onto _R"""
    d = dict(spec_left); d.update(mirror({k: v for k, v in spec_left.items() if k.endswith('_L')})); return d
def apply_pose(spec, up=0.0, fwd=0.0):
    for pb in rig.pose.bones:
        pb.rotation_mode = 'QUATERNION'
        pb.rotation_quaternion = (1, 0, 0, 0)
        pb.location = (0, 0, 0)
    for b, rots in spec.items():
        pb = rig.pose.bones[b]
        inv = pb.bone.matrix_local.to_3x3().inverted()
        q = Quaternion()
        for a, deg in rots:
            q = Quaternion((inv @ AX[a]).normalized(), math.radians(deg)) @ q
        pb.rotation_quaternion = q
    rig.pose.bones['hips'].location = (0, up, -fwd)
def key(frame):
    for pb in rig.pose.bones:
        if pb.name.startswith('cloth'):
            continue
        pb.keyframe_insert('rotation_quaternion', frame=frame)
        pb.keyframe_insert('location', frame=frame)

STAND = both({'thigh_L': [('X', -6)], 'shin_L': [('X', 12)], 'foot_L': [('X', -6)],
              'upper_arm_L': [('Y', -7)], 'forearm_L': [('X', -14)], 'spine': [('X', 3)]})
def merge(*specs):
    out = {}
    for s in specs:
        out.update(s)
    return out

clips = {}
def clip(name, frames, loop=True):
    """frames: list of (frame, spec, up, fwd)"""
    rig.animation_data_create()
    act = bpy.data.actions.new(name)
    rig.animation_data.action = act
    for f, spec, up, fwd in frames:
        apply_pose(spec, up, fwd)
        key(f)
    clips[name] = (act, frames[-1][0])
    return act

# Idle – relaxed athletic stance with breathing
clip('Idle', [
    (0, STAND, -0.015, 0),
    (30, merge(STAND, {'chest': [('X', -1.5)], 'neck': [('X', 2)]}), -0.01, 0),
    (60, STAND, -0.015, 0),
])

# Run – 2-step cycle (20 frames)
def run_contact(lead):
    o = 'R' if lead == 'L' else 'L'
    return {'thigh_' + lead: [('X', -42)], 'shin_' + lead: [('X', 22)], 'foot_' + lead: [('X', 8)],
            'thigh_' + o: [('X', 28)], 'shin_' + o: [('X', 75)], 'foot_' + o: [('X', 25)],
            'upper_arm_' + o: [('X', -48), ('Y', 8 if o == 'L' else -8)], 'forearm_' + o: [('X', -95)],
            'upper_arm_' + lead: [('X', 40), ('Y', -8 if lead == 'L' else 8)], 'forearm_' + lead: [('X', -70)],
            'spine': [('X', 11), ('Z', 6 if lead == 'L' else -6)], 'chest': [('Z', -8 if lead == 'L' else 8)],
            'neck': [('X', -8)]}
def run_pass(support):
    o = 'R' if support == 'L' else 'L'
    return {'thigh_' + support: [('X', 2)], 'shin_' + support: [('X', 18)], 'foot_' + support: [('X', -10)],
            'thigh_' + o: [('X', -28)], 'shin_' + o: [('X', 105)], 'foot_' + o: [('X', 10)],
            'upper_arm_L': [('X', -5), ('Y', -8)], 'upper_arm_R': [('X', -5), ('Y', 8)],
            'forearm_L': [('X', -85)], 'forearm_R': [('X', -85)], 'spine': [('X', 11)], 'neck': [('X', -8)]}
clip('Run', [(0, run_contact('L'), -0.03, 0), (5, run_pass('L'), 0.035, 0),
             (10, run_contact('R'), -0.03, 0), (15, run_pass('R'), 0.035, 0), (20, run_contact('L'), -0.03, 0)])

# Defense – low wide stance, active hands, slight bounce
DEF = both({'thigh_L': [('Y', -14), ('X', -42)], 'shin_L': [('X', 72)], 'foot_L': [('X', -30)],
            'upper_arm_L': [('Y', -62), ('X', -28)], 'forearm_L': [('X', -55)], 'hand_L': [('X', 10)],
            'spine': [('X', 26)], 'neck': [('X', -20)], 'head': [('X', -6)]})
clip('Defense', [(0, DEF, -0.2, 0), (10, merge(DEF, both({'upper_arm_L': [('Y', -70), ('X', -22)]})), -0.175, 0), (20, DEF, -0.2, 0)])

# Screen – set, wide base, arms crossed at chest, braced
SCR = both({'thigh_L': [('Y', -11), ('X', -14)], 'shin_L': [('X', 26)], 'foot_L': [('X', -12)],
            'upper_arm_L': [('X', -32), ('Y', 14)], 'forearm_L': [('X', -104), ('Z', -58)],
            'spine': [('X', 5)], 'neck': [('X', -3)]})
clip('Screen', [(0, SCR, -0.08, 0), (20, merge(SCR, {'chest': [('X', -2)]}), -0.07, 0), (40, SCR, -0.08, 0)])

# Dribble – right-hand dribble in a ready stance, left arm protecting
DRB = merge(both({'thigh_L': [('X', -22), ('Y', -6)], 'shin_L': [('X', 40)], 'foot_L': [('X', -18)], 'spine': [('X', 16)], 'neck': [('X', -14)]}),
            {'upper_arm_L': [('Y', -28), ('X', -48)], 'forearm_L': [('X', -45)]})
clip('Dribble', [
    (0, merge(DRB, {'upper_arm_R': [('Y', 14), ('X', -22)], 'forearm_R': [('X', -72)], 'hand_R': [('X', -25)]}), -0.09, 0),
    (6, merge(DRB, {'upper_arm_R': [('Y', 14), ('X', -12)], 'forearm_R': [('X', -22)], 'hand_R': [('X', 15)]}), -0.1, 0),
    (12, merge(DRB, {'upper_arm_R': [('Y', 14), ('X', -22)], 'forearm_R': [('X', -72)], 'hand_R': [('X', -25)]}), -0.09, 0),
])

# Pass – two-hand chest pass (one-shot)
LOAD = both({'upper_arm_L': [('X', -28), ('Y', 16)], 'forearm_L': [('X', -122), ('Z', -38)]})
PUSH = both({'upper_arm_L': [('X', -82), ('Y', 6)], 'forearm_L': [('X', -6)], 'hand_L': [('X', 25)]})
clip('Pass', [(0, STAND, -0.015, 0), (4, merge(STAND, LOAD), -0.04, 0),
              (9, merge(STAND, PUSH, {'spine': [('X', 12)]}), -0.03, 0.06), (16, STAND, -0.015, 0)], loop=False)

# Shoot – jump shot (one-shot). Release ~ frame 19.
DIP = both({'thigh_L': [('X', -38)], 'shin_L': [('X', 70)], 'foot_L': [('X', -32)], 'spine': [('X', 10)]})
SET = {'upper_arm_R': [('X', -105)], 'forearm_R': [('X', -105)], 'upper_arm_L': [('X', -95), ('Y', -12)], 'forearm_L': [('X', -95), ('Z', -30)]}
AIR = both({'thigh_L': [('X', -4)], 'shin_L': [('X', 6)], 'foot_L': [('X', 40)]})
clip('Shoot', [(0, STAND, -0.015, 0), (8, merge(DIP, SET), -0.15, 0),
               (15, merge(AIR, {'upper_arm_R': [('X', -158)], 'forearm_R': [('X', -70)], 'upper_arm_L': [('X', -150), ('Y', -10)], 'forearm_L': [('X', -40), ('Z', -30)]}), 0.32, 0),
               (19, merge(AIR, {'upper_arm_R': [('X', -168)], 'forearm_R': [('X', -2)], 'hand_R': [('X', -70)], 'upper_arm_L': [('X', -140), ('Y', -14)], 'forearm_L': [('X', -30), ('Z', -30)]}), 0.36, 0),
               (27, merge(DIP, {'upper_arm_R': [('X', -150)], 'forearm_R': [('X', -5)], 'hand_R': [('X', -70)]}), -0.1, 0),
               (36, STAND, -0.015, 0)], loop=False)

# ---------------------------------------------------------------------------
# 5. Optional preview renders (to check poses)
# ---------------------------------------------------------------------------
if RENDER:
    os.makedirs(RENDER_DIR, exist_ok=True)
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.display.shading.color_type = 'MATERIAL'
    scene.display.shading.light = 'STUDIO'
    scene.render.resolution_x, scene.render.resolution_y = 260, 340
    scene.render.film_transparent = False
    world = bpy.data.worlds.new('w'); scene.world = world
    cam = bpy.data.objects.new('cam', bpy.data.cameras.new('cam'))
    scene.collection.objects.link(cam); scene.camera = cam
    cam.location = (2.4, -3.6, 1.25)
    cam.rotation_euler = (Vector((0, 0, 0.95)) - cam.location).to_track_quat('-Z', 'Y').to_euler()
    for name, (act, last) in clips.items():
        rig.animation_data.action = act
        for f in ([0] if name in ('Idle', 'Run', 'Defense') else []):
            scene.frame_set(f)
            scene.render.filepath = os.path.join(RENDER_DIR, f'{name}_{f:02d}.png')
            bpy.ops.render.render(write_still=True)

# ---------------------------------------------------------------------------
# 6. Push every clip to its own NLA track and export GLB
# ---------------------------------------------------------------------------
ad = rig.animation_data
for name, (act, last) in clips.items():
    tr = ad.nla_tracks.new()
    tr.name = name
    tr.strips.new(name, 0, act)
    tr.mute = False
ad.action = None
apply_pose({})
os.makedirs(OUT, exist_ok=True)
bpy.ops.object.select_all(action='SELECT')
bpy.ops.export_scene.gltf(filepath=os.path.join(OUT, 'player.glb'), export_format='GLB',
                          export_animation_mode='NLA_TRACKS')
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, 'player.blend'))
print('PLAYIQ exported', os.path.join(OUT, 'player.glb'))
