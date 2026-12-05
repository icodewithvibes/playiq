"""
Re-key the animations of an already built player (.blend from build_mpfb.py)
with blender/anims.py and re-export the GLB – no need to rebuild the body.

  blender --background --python reanimate.py -- <player_x.blend> <out.glb> [--render <dir>]
"""
import bpy, os, sys, json, math
if os.environ.get('PLAYIQ_LOG'):
    sys.stdout = sys.stderr = open(os.environ['PLAYIQ_LOG'], 'w', buffering=1)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import importlib, anims
importlib.reload(anims)
from mathutils import Vector

argv = sys.argv[sys.argv.index('--') + 1:]
SRC, OUT = argv[0], argv[1]
RENDER = argv[argv.index('--render') + 1] if '--render' in argv else None

bpy.ops.wm.open_mainfile(filepath=SRC)
scene = bpy.context.scene
rig = bpy.data.objects['Player']
ad = rig.animation_data_create()
for tr in list(ad.nla_tracks):
    ad.nla_tracks.remove(tr)
ad.action = None
for a in list(bpy.data.actions):
    bpy.data.actions.remove(a)



def loosen():
    """basketball uniforms hang loose: the jersey drops straight from the chest, the shorts flare wide.
    Runs once per .blend (guarded), on the rest mesh, so the skin weights still drive it."""
    import math as m
    for ob in bpy.data.objects:
        if ob.type != 'MESH' or ob.get('loosened'):
            continue
        nm = ob.name.lower()
        if nm not in ('jersey', 'shorts'):
            continue
        vs = ob.data.vertices
        zs = [v.co.z for v in vs]; z0, z1 = min(zs), max(zs); H = max(z1 - z0, 1e-6)
        cx = sum(v.co.x for v in vs) / len(vs); cy = sum(v.co.y for v in vs) / len(vs)
        if nm == 'jersey':
            chest = z0 + 0.62 * H
            # radius of the chest at each angle (16 bins) - below the chest the shirt hangs at that width
            bins = [0.0] * 16
            for v in vs:
                if abs(v.co.z - chest) < 0.05 * H:
                    a = m.atan2(v.co.y - cy, v.co.x - cx); b = int((a + m.pi) / (2 * m.pi) * 16) % 16
                    bins[b] = max(bins[b], m.hypot(v.co.x - cx, v.co.y - cy))
            for v in vs:
                dx, dy = v.co.x - cx, v.co.y - cy; r = m.hypot(dx, dy)
                if r < 1e-5:
                    continue
                if v.co.z < chest:
                    t = min(1.0, (chest - v.co.z) / (chest - z0))
                    a = m.atan2(dy, dx); b = int((a + m.pi) / (2 * m.pi) * 16) % 16
                    tgt = max(r, bins[b] * (0.98 + 0.06 * t)) + 0.012 + 0.02 * t
                else:
                    tgt = r + 0.008
                k = tgt / r; v.co.x = cx + dx * k; v.co.y = cy + dy * k
        else:
            crotch = z1 - 0.38 * H
            legx = {}
            for sd in (1, -1):
                xs = [v.co.x for v in vs if v.co.z < crotch and (v.co.x - cx) * sd > 0]
                legx[sd] = sum(xs) / len(xs) if xs else cx + sd * 0.1
            for v in vs:
                t = min(1.0, max(0.0, (crotch + 0.12 * H - v.co.z) / (crotch + 0.12 * H - z0)))
                side = 1 if v.co.x >= cx else -1
                # centre of this leg tube at this height
                lx = legx[side] if v.co.z < crotch + 0.12 * H else cx + (legx[side] - cx) * 0.5
                dx, dy = v.co.x - lx, v.co.y - cy; r = m.hypot(dx, dy)
                if r < 1e-5:
                    continue
                k = (r + 0.012 + 0.065 * t) / r
                v.co.x = lx + dx * k; v.co.y = cy + dy * k * 0.9
        ob.data.update(); ob['loosened'] = 1
        print('PLAYIQ loosened', ob.name, round(z0, 3), round(z1, 3))


loosen()
an = anims.build(rig)
print('PLAYIQ_INFO ' + json.dumps(an.info))

if RENDER:
    os.makedirs(RENDER, exist_ok=True)
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.display.shading.light = 'STUDIO'
    scene.display.shading.color_type = 'MATERIAL'
    scene.render.resolution_x, scene.render.resolution_y = 260, 340
    for o in list(bpy.data.objects):
        if o.type in ('CAMERA', 'LIGHT'):
            bpy.data.objects.remove(o)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=20, y_subdivisions=20, size=6)
    cam = bpy.data.objects.new('cam', bpy.data.cameras.new('cam'))
    scene.collection.objects.link(cam); scene.camera = cam
    cam.data.type = 'ORTHO'; cam.data.ortho_scale = float(argv[argv.index('--scale') + 1]) if '--scale' in argv else 2.4
    views = {'side': ((4, 0, 1.0), (0, 0, 1.0)), 'front': ((0, -4, 1.0), (0, 0, 1.0)), 'q': ((2.6, -2.8, 1.25), (0, 0, 0.95)), 'tall': ((3.2, -3.4, 1.7), (0, 0, 1.55))}
    ONLY = argv[argv.index('--only') + 1].split(',') if '--only' in argv else None
    for name in an.actions:
        if ONLY and name not in ONLY:
            continue
        ad.action = an.actions[name]
        n = an.info[name]['frames']
        view = argv[argv.index('--view') + 1] if '--view' in argv else ('front' if name.startswith('Slide') else 'side')
        for i in range(6):
            fr = round(i * n / 6)
            scene.frame_set(fr)
            loc, look = views[view]
            cam.location = loc
            cam.rotation_euler = (Vector(look) - Vector(loc)).to_track_quat('-Z', 'Y').to_euler()
            scene.render.filepath = os.path.join(RENDER, f'{name}_{i}.png')
            bpy.ops.render.render(write_still=True)
    sys.exit(0)

for name, act in an.actions.items():
    tr = ad.nla_tracks.new(); tr.name = name
    tr.strips.new(name, 0, act); tr.mute = False
ad.action = None
an.solve(anims.stance())
# textures come back at full size when the .blend is reopened - cap them like build_mpfb.py does
CAP = {'Skin': 1024, 'Eyes': 512, 'Brows': 256, 'Lashes': 256, 'Hair': 512, 'Shoes': 512}
for m in bpy.data.materials:
    if not m.use_nodes:
        continue
    for nd in m.node_tree.nodes:
        im = getattr(nd, 'image', None)
        if im and im.size[0]:
            cap = CAP.get(m.name, 512)
            w, h = im.size
            if max(w, h) > cap:
                k = cap / max(w, h)
                im.scale(max(1, int(w * k)), max(1, int(h * k)))
bpy.ops.object.select_all(action='DESELECT')
for ob in bpy.data.objects:
    if ob.type in ('MESH', 'ARMATURE'):
        ob.select_set(True)
bpy.ops.export_scene.gltf(filepath=OUT, export_format='GLB', use_selection=True,
                          export_animation_mode='NLA_TRACKS', export_image_format='AUTO')
bpy.ops.wm.save_as_mainfile(filepath=SRC)
print('PLAYIQ exported', OUT, os.path.getsize(OUT))
