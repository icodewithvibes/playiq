"""
PlayIQ – procedural player animations (used by build_mpfb.py and reanimate.py).

Every clip is computed frame by frame:
  * legs use analytic two-bone IK, so planted feet never slide or sink;
  * gaits (walk / jog / run / dribble-run / defensive slides / backpedal) are
    generated from real gait parameters (speed, cadence, ground-contact time,
    heel-strike and toe-off roll), so the app can match playback speed to the
    player's real speed;
  * hips bob / twist and the upper body (arm swing, counter-rotation, head
    stabilisation) are driven from the same gait phase.

Conventions: armature space, Z up, the player faces -Y, his left is +X.
Upper-body angles are rotations about the armature axes in degrees
(X-: arm/leg forward, spine X+: lean forward, Z+: turn to his left).
"""
import math
from mathutils import Vector, Quaternion, Matrix

FPS = 30
AX = {'X': Vector((1, 0, 0)), 'Y': Vector((0, 1, 0)), 'Z': Vector((0, 0, 1))}
LEG = ('thigh', 'shin', 'foot', 'toe')


def smooth(t):
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


def lerp(a, b, t):
    return a + (b - a) * t


class Animator:
    def __init__(self, rig):
        self.rig = rig
        self.pb = rig.pose.bones
        B = rig.data.bones
        self.R = {b.name: b.matrix_local.copy() for b in B}
        self.inv3 = {b.name: b.matrix_local.to_3x3().inverted() for b in B}
        self.fingers = [b.name for b in B if b.name.split('_')[0] in ('index', 'middle', 'ring', 'pinky', 'thumb')]
        self.ctrl = [b.name for b in B if not b.name.startswith('cloth') and b.name != 'Root']
        self.len = {}
        self.ank, self.ball_o, self.heel_o, self.toe_o = {}, {}, {}, {}
        for s in 'LR':
            th, sh, ft, to = (B[f'{n}_{s}'] for n in LEG)
            self.len[s] = ((th.tail_local - th.head_local).length, (sh.tail_local - sh.head_local).length)
            a = ft.head_local.copy()
            self.ank[s] = a
            self.ball_o[s] = to.head_local - a                       # ball of the foot, relative to ankle
            self.heel_o[s] = Vector((0, 0.055, 0.014 - a.z))           # heel contact point
        self.actions = {}
        self.info = {}
        self.shortfall = 0.0

    # ------------------------------------------------------------------ math
    def spec_q(self, bone, rots):
        inv = self.inv3[bone]
        q = Quaternion()
        for a in 'XYZ':
            d = rots.get(a, 0.0)
            if d:
                q = Quaternion((inv @ AX[a]).normalized(), math.radians(d)) @ q
        return q

    def chain(self, parent_pose, parent, bone):
        """pose matrix of `bone` with identity basis, following its posed parent"""
        return parent_pose @ self.R[parent].inverted() @ self.R[bone]

    @staticmethod
    def aim(C, d):
        """rotate frame C (4x4) so its Y axis points along d; returns 3x3"""
        cy = (C.to_3x3() @ Vector((0, 1, 0))).normalized()
        return cy.rotation_difference(d.normalized()).to_matrix() @ C.to_3x3()

    def basis_from(self, C, rot3):
        return (C.to_3x3().inverted() @ rot3).to_quaternion()

    # ------------------------------------------------------------------ pose
    def solve(self, p):
        """p = dict(hip=(x,y,z), spec={bone:{axis:deg}}, feet={s:(dx,dy,dz,pitch,yaw,pole_out,toe)})"""
        pb, R = self.pb, self.R
        for n in self.ctrl:
            pb[n].rotation_mode = 'QUATERNION'
            pb[n].rotation_quaternion = (1, 0, 0, 0)
            pb[n].location = (0, 0, 0)
        for n in self.fingers:
            curl = -22 if n.endswith(('_01_l', '_01_r')) else -27
            if n.startswith('thumb'):
                curl = -12
            extra = p.get('spec', {}).get('fingers_L' if n.lower().endswith('l') else 'fingers_R', {}).get('X', 0.0)
            curl = min(6.0, max(-85.0, curl + extra * (0.45 if n.startswith('thumb') else 1.0)))
            pb[n].rotation_quaternion = Quaternion((self.inv3[n] @ AX['X']).normalized(), math.radians(curl))
        spec = p.get('spec', {})
        for b, rots in spec.items():
            if b in pb and not b.startswith(LEG):
                pb[b].rotation_quaternion = self.spec_q(b, rots)
        # hips
        hq = self.spec_q('hips', spec.get('hips', {}))
        hl = self.inv3['hips'] @ Vector(p.get('hip', (0, 0, 0)))
        pb['hips'].rotation_quaternion = hq
        pb['hips'].location = hl
        P_hips = R['hips'] @ Matrix.Translation(hl) @ hq.to_matrix().to_4x4()
        for s, f in p['feet'].items():
            self.leg(s, P_hips, *f)

    def leg(self, s, P_hips, dx, dy, dz, pitch, yaw, pole_out, toe_bend):
        R, pb = self.R, self.pb
        th, sh, ft, to = (f'{n}_{s}' for n in LEG)
        sg = 1 if s == 'L' else -1
        Ry = Matrix.Rotation(math.radians(yaw * sg), 3, 'Z')
        Rp = Matrix.Rotation(math.radians(pitch), 3, 'X')
        rot = Ry @ Rp
        a0 = self.ank[s] + Vector((dx, dy, dz))
        piv = self.ball_o[s] if pitch > 0 else self.heel_o[s]
        A = a0 + Ry @ piv - rot @ piv                              # ankle target (rolls about heel or ball)
        C_th = self.chain(P_hips, 'hips', th)
        H = C_th.translation
        la, lb = self.len[s]
        v = A - H
        D = v.length
        Lmax = la + lb
        soft = 0.04 * Lmax
        if D > Lmax - soft:
            Dc = min(Lmax - soft + soft * (1 - math.exp(-(D - (Lmax - soft)) / soft)), Lmax - 1e-4)
        else:
            Dc = max(D, abs(la - lb) + 1e-3)
        self.shortfall = max(self.shortfall, D - Dc)
        u = v.normalized()
        pole = (Ry @ Vector((pole_out * sg, -1, 0.0)))
        w = (pole - u * pole.dot(u))
        w = w.normalized() if w.length > 1e-6 else Vector((0, -1, 0))
        ca = (la * la + Dc * Dc - lb * lb) / (2 * la * Dc)
        al = math.acos(max(-1, min(1, ca)))
        K = H + (u * math.cos(al) + w * math.sin(al)) * la
        # thigh
        rot_th = self.aim(C_th, K - H)
        pb[th].rotation_quaternion = self.basis_from(C_th, rot_th)
        P_th = Matrix.Translation(H) @ rot_th.to_4x4()
        # shin
        C_sh = self.chain(P_th, th, sh)
        rot_sh = self.aim(C_sh, (H + u * Dc) - K)
        pb[sh].rotation_quaternion = self.basis_from(C_sh, rot_sh)
        P_sh = Matrix.Translation(C_sh.translation) @ rot_sh.to_4x4()
        # foot: world rotation = yaw * pitch * rest
        C_ft = self.chain(P_sh, sh, ft)
        rot_ft = rot @ R[ft].to_3x3()
        pb[ft].rotation_quaternion = self.basis_from(C_ft, rot_ft)
        P_ft = Matrix.Translation(C_ft.translation) @ rot_ft.to_4x4()
        # toe: stays flat on the floor while the heel is up (toe_bend = 1), or follows the foot
        C_to = self.chain(P_ft, ft, to)
        tp = pitch * (1 - toe_bend) if pitch > 0 else pitch * 0.6
        rot_to = Ry @ Matrix.Rotation(math.radians(tp), 3, 'X') @ R[to].to_3x3()
        pb[to].rotation_quaternion = self.basis_from(C_to, rot_to)

    def polish(self, act, n, loop, sigma):
        """keep every quaternion on one side (no flips between frames) and take the corners off the motion"""
        groups = {}
        for fc in _fcurves(act):
            groups.setdefault(fc.data_path, {})[fc.array_index] = fc
        R = max(1, int(math.ceil(sigma * 2.5)))
        ws = [math.exp(-0.5 * (k / sigma) ** 2) for k in range(-R, R + 1)]
        tot = sum(ws); ws = [w / tot for w in ws]
        for path, fcs in groups.items():
            idx = sorted(fcs)
            rows = []
            for f in range(n + 1):
                rows.append([fcs[i].evaluate(f) for i in idx])
            isq = path.endswith('rotation_quaternion') and len(idx) == 4
            if isq:
                for f in range(1, n + 1):
                    if sum(a * b for a, b in zip(rows[f], rows[f - 1])) < 0:
                        rows[f] = [-x for x in rows[f]]
            out = []
            for f in range(n + 1):
                acc = [0.0] * len(idx)
                for k, w in zip(range(-R, R + 1), ws):
                    g = f + k
                    if loop:
                        src = rows[g % n]
                        if isq and sum(a * b for a, b in zip(src, rows[f])) < 0:
                            src = [-x for x in src]
                    else:
                        src = rows[min(n, max(0, g))]
                    for j in range(len(idx)):
                        acc[j] += w * src[j]
                if not loop:                                  # one-shots start and end exactly on their key pose
                    e = min(1.0, min(f, n - f) / (R + 1.0))
                    acc = [rows[f][j] + (acc[j] - rows[f][j]) * e for j in range(len(idx))]
                if isq:
                    m = math.sqrt(sum(x * x for x in acc)) or 1.0
                    acc = [x / m for x in acc]
                out.append(acc)
            if loop:
                out[n] = list(out[0])
            for j, i in enumerate(idx):
                for kp in fcs[i].keyframe_points:
                    f = int(round(kp.co[0]))
                    if 0 <= f <= n:
                        kp.co[1] = out[f][j]
                fcs[i].update()

    def key(self, frame):
        for n in self.ctrl:
            b = self.pb[n]
            b.keyframe_insert('rotation_quaternion', frame=frame)
            if n == 'hips':
                b.keyframe_insert('location', frame=frame)

    def clip(self, name, n_frames, fn, loop=True, **info):
        rig = self.rig
        rig.animation_data_create()
        act = self.actions.get(name) or __import__('bpy').data.actions.new(name)
        rig.animation_data.action = act
        self.shortfall = 0.0
        gaitlike = 'speed' in info
        lags = (('forearm', 0.5), ('hand', 1.0), ('fingers', 1.2), ('head', 0.7)) if gaitlike else (('forearm', 0.8), ('hand', 1.7), ('fingers', 2.0), ('neck', 0.5), ('head', 1.2), ('chest', 0.35))
        def at(t):
            return t % 1.0 if loop else min(1.0, max(0.0, t))
        for f in range(n_frames + 1):
            t = f / n_frames
            p = fn(t, f)
            spec = {b: dict(r) for b, r in p.get('spec', {}).items()}
            for grp, d in lags:
                q = fn(at(t - d / n_frames), f).get('spec', {})
                for b in set(spec) | set(q):
                    if b.startswith(grp):
                        spec[b] = dict(q.get(b, {}))
            p = dict(p); p['spec'] = spec
            self.solve(p)
            self.key(f)
        self.polish(act, n_frames, loop, 0.55 if gaitlike else (0.9 if loop else 1.0))
        for fc in _fcurves(act):
            for kp in fc.keyframe_points:
                kp.interpolation = 'LINEAR'
        self.actions[name] = act
        self.info[name] = dict(frames=n_frames, dur=n_frames / FPS, loop=loop, shortfall=round(self.shortfall, 3), **info)
        return act


def _fcurves(act):
    if hasattr(act, 'fcurves') and len(getattr(act, 'fcurves', [])):
        return list(act.fcurves)
    out = []   # Blender 4.4+/5.x layered actions
    for layer in getattr(act, 'layers', []):
        for strip in layer.strips:
            for cb in strip.channelbags:
                out.extend(cb.fcurves)
    return out


# ---------------------------------------------------------------------------
# spec helpers
# ---------------------------------------------------------------------------
def mirror_spec(spec):
    out = {}
    for b, rots in spec.items():
        nb = b[:-1] + ('R' if b.endswith('L') else 'L') if b[-2:] in ('_L', '_R') else b
        out[nb] = {a: (d if a == 'X' else -d) for a, d in rots.items()}
    return out


def both(spec_left):
    d = {k: dict(v) for k, v in spec_left.items()}
    d.update(mirror_spec({k: v for k, v in spec_left.items() if k.endswith('_L')}))
    return d


def merge(*specs):
    out = {}
    for s in specs:
        for b, r in s.items():
            out.setdefault(b, {}).update(r)
    return out


def blend_spec(a, b, t):
    out = {}
    for bone in set(a) | set(b):
        ra, rb = a.get(bone, {}), b.get(bone, {})
        out[bone] = {ax: lerp(ra.get(ax, 0.0), rb.get(ax, 0.0), t) for ax in set(ra) | set(rb)}
    return out


def blend_pose(a, b, t):
    return dict(hip=tuple(lerp(x, y, t) for x, y in zip(a['hip'], b['hip'])),
                spec=blend_spec(a['spec'], b['spec'], t),
                feet={s: tuple(lerp(x, y, t) for x, y in zip(a['feet'][s], b['feet'][s])) for s in 'LR'})


def _cr(a, b, c, d, s):
    """Catmull-Rom between b and c"""
    return 0.5 * (2 * b + (-a + c) * s + (2 * a - 5 * b + 4 * c - d) * s * s + (-a + 3 * b - 3 * c + d) * s * s * s)


def _tup(a, b, c, d, s):
    return tuple(_cr(w, x, y, z, s) for w, x, y, z in zip(a, b, c, d))


def cr_pose(a, b, c, d, s):
    bones = set(a['spec']) | set(b['spec']) | set(c['spec']) | set(d['spec'])
    spec = {}
    for bn in bones:
        ra, rb, rc, rd = (x['spec'].get(bn, {}) for x in (a, b, c, d))
        spec[bn] = {ax: _cr(ra.get(ax, 0.0), rb.get(ax, 0.0), rc.get(ax, 0.0), rd.get(ax, 0.0), s) for ax in set(ra) | set(rb) | set(rc) | set(rd)}
    return dict(hip=_tup(a['hip'], b['hip'], c['hip'], d['hip'], s), spec=spec,
                feet={k: _tup(a['feet'][k], b['feet'][k], c['feet'][k], d['feet'][k], s) for k in 'LR'})


def keyposes(keys, loop):
    """keys = [(t 0..1, pose)] - a smooth spline through every key pose, so the motion flows
    through the keys instead of stopping at each one (ease in at the start, ease out at the end)"""
    n = len(keys)
    def fn(t, f):
        for i in range(n - 1):
            t0, p1 = keys[i]
            t1, p2 = keys[i + 1]
            if t <= t1 or i == n - 2:
                s = min(1.0, max(0.0, (t - t0) / max(t1 - t0, 1e-6)))
                if i == 0: s = smooth(s) * 0.5 + s * 0.5           # gentle start
                if i == n - 2: s = smooth(s) * 0.5 + s * 0.5       # gentle settle
                p0 = keys[i - 1][1] if i > 0 else p1
                p3 = keys[i + 2][1] if i + 2 < n else p2
                return cr_pose(p0, p1, p2, p3, s)
    return fn


def stance(width=0.0, crouch=0.0, fwd=0.0, yaw=8, pole=0.12, stagger=0.0, spec=None, hip_x=0.0, feet_z=0.0, pitch=0.0):
    """a planted two-foot pose; stagger > 0 puts the left foot forward"""
    return dict(hip=(hip_x, fwd, -crouch), spec=spec or {},
                feet={'L': (width, -stagger / 2, feet_z, pitch, yaw, pole, 1.0),
                      'R': (-width, stagger / 2, feet_z, pitch, yaw, pole, 1.0)})


# ---------------------------------------------------------------------------
# gait generator
# ---------------------------------------------------------------------------
def gait(v, T, duty, direction, crouch, bob, bob_sign, lift, width, hs_pitch, to_pitch, swing_pitch,
         center=0.0, pole=0.12, yaw=6, hip_twist=0.0, hip_sway=0.0, upper=None, lift_peak=0.45):
    """
    v: speed (m/s), T: frames per cycle (two steps), duty: stance fraction,
    direction: unit (x, y) the body travels in (armature space), center: stance
    centre offset along -direction (m), bob_sign: +1 walk (high at midstance) / -1 run.
    """
    dx, dy = direction
    S = v * duty * T / FPS                                       # stance foot travel (m)
    stride = v * T / FPS

    def foot(phi):
        if phi < duty:                                           # stance – planted, moving back at -v
            w = phi / duty
            s = S * (0.5 - w) - center
            h = 0.0
            if w < 0.18:
                p = lerp(hs_pitch, 0, smooth(w / 0.18))
            elif w > 0.55:
                p = lerp(0, to_pitch, smooth((w - 0.55) / 0.45))
            else:
                p = 0.0
            toe = 1.0
        else:                                                    # swing
            w = (phi - duty) / (1 - duty)
            s = -S / 2 - center + (S + 0.0) * smooth(w)
            h = lift * math.sin(math.pi * min(1, w ** (math.log(0.5) / math.log(lift_peak))))
            if w < 0.35:
                p = lerp(to_pitch, swing_pitch, smooth(w / 0.35))
            else:
                p = lerp(swing_pitch, hs_pitch, smooth((w - 0.35) / 0.65))
            toe = max(0.0, 1 - w * 4)
        return s, h, p, toe

    def fn(t, f):
        feet = {}
        for s_, off in (('L', 0.0), ('R', 0.5)):
            phi = (t + off) % 1.0
            s, h, p, toe = foot(phi)
            sg = 1 if s_ == 'L' else -1
            feet[s_] = (dx * s + sg * width, dy * s, h, p, yaw, pole, toe)
        c2 = math.cos(2 * math.pi * 2 * (t - duty / 2))
        c1 = math.cos(2 * math.pi * t)
        z = -crouch + bob_sign * bob * c2
        hip = (hip_sway * math.cos(2 * math.pi * (t - duty / 2)), 0.0, z)
        sp = upper(t, c1) if upper else {}
        sp = merge(sp, {'hips': {'Z': -hip_twist * c1}})
        return dict(hip=hip, spec=sp, feet=feet)

    fn.speed, fn.stride = v, stride
    return fn


# ---------------------------------------------------------------------------
# the clips
# ---------------------------------------------------------------------------
def build(rig):
    an = Animator(rig)
    TAU = 2 * math.pi

    # -------- standing poses ------------------------------------------------
    IDLE_ARMS = both({'upper_arm_L': {'Y': -8, 'X': -4}, 'forearm_L': {'X': -16}, 'hand_L': {'X': 4}})
    IDLE_ARMS = merge(IDLE_ARMS, {'fingers_L': {'X': -10}, 'fingers_R': {'X': -10}})

    def idle(t, f):
        sh = math.sin(TAU * t) * 0.75 + math.sin(TAU * 2 * t + 0.7) * 0.25   # uneven, lazy weight shift from foot to foot
        lag = math.sin(TAU * t - 0.6) * 0.75 + math.sin(TAU * 2 * t + 0.1) * 0.25   # the top half follows a beat late
        br = math.sin(TAU * 5 * t)                               # breathing
        look = math.sin(TAU * t + 1) * abs(math.sin(TAU * t * 0.5 + .3))
        roll = max(0.0, math.sin(TAU * t * 2 - 1.2)) ** 6        # now and then rolls his shoulders loose
        p = stance(width=0.07, crouch=0.016 + 0.014 * abs(sh), yaw=13, hip_x=0.075 * sh, stagger=0.05,
                   spec=merge(IDLE_ARMS, {'hips': {'Y': 4.5 * sh, 'Z': 2 * sh}, 'spine': {'X': 3, 'Y': -3.5 * sh, 'Z': -1.5 * lag},
                                          'chest': {'X': -1 - 2.2 * br - 3 * roll, 'Y': -2.5 * lag, 'Z': 2 * lag},
                                          'neck': {'X': 3 - 2 * roll, 'Y': 2 * sh}, 'head': {'Z': 20 * look, 'X': 1.5 * br - 3 * abs(look), 'Y': 2.5 * lag},
                                          'shoulder_L': {'Z': -4 * roll - 1.2 * br}, 'shoulder_R': {'Z': 4 * roll + 1.2 * br},
                                          'upper_arm_L': {'X': -4 + 5 * lag + 2 * br, 'Y': -9 - 3 * sh}, 'upper_arm_R': {'X': -4 - 5 * lag + 2 * br, 'Y': 9 - 3 * sh},
                                          'forearm_L': {'X': -18 - 7 * max(0, lag) - 10 * roll}, 'forearm_R': {'X': -18 - 7 * max(0, -lag) - 10 * roll},
                                          'hand_L': {'X': 4 + 5 * lag}, 'hand_R': {'X': 4 - 5 * lag}}))
        p['feet']['L'] = p['feet']['L'][:2] + (0.012 * max(0, -sh) ** 2,) + (8 * max(0, -sh) ** 2,) + p['feet']['L'][4:]   # the free heel comes up a touch
        p['feet']['R'] = p['feet']['R'][:2] + (0.012 * max(0, sh) ** 2,) + (8 * max(0, sh) ** 2,) + p['feet']['R'][4:]
        return p
    an.clip('Idle', 150, idle)

    READY = both({'upper_arm_L': {'X': -32, 'Y': -14}, 'forearm_L': {'X': -78, 'Z': -10}, 'hand_L': {'X': -10}})

    def ready(t, f):
        b = math.sin(TAU * 2 * t); s_ = math.sin(TAU * t)
        return stance(width=0.1, crouch=0.085 + 0.018 * b, yaw=11, fwd=-0.015, hip_x=0.02 * s_, stagger=0.04, pitch=4 + 3 * b,
                      spec=merge(READY, {'spine': {'X': 14 + 1.5 * b}, 'chest': {'X': 2 + 1.5 * b, 'Y': 2 * s_}, 'neck': {'X': -11}, 'head': {'Z': 12 * math.sin(TAU * t + .4)},
                                         'upper_arm_L': {'X': -32 + 4 * b}, 'upper_arm_R': {'X': -32 - 4 * b},
                                         'forearm_L': {'X': -78 - 6 * b}, 'forearm_R': {'X': -78 + 6 * b}, 'hips': {'Y': 2 * s_}}))
    an.clip('Ready', 60, ready)

    DEF_ARMS = merge({'upper_arm_L': {'X': -64, 'Y': -46}, 'forearm_L': {'X': -66, 'Z': -8}, 'hand_L': {'X': -34}},
                     {'upper_arm_R': {'X': -22, 'Y': 58}, 'forearm_R': {'X': -44, 'Z': 10}, 'hand_R': {'X': -26}})
    DEF_ARMS = merge(DEF_ARMS, {'fingers_L': {'X': 14}, 'fingers_R': {'X': 14}})

    def defense(t, f):
        b = math.sin(TAU * 4 * t)                                # choppy, active feet
        hands = math.sin(TAU * 2 * t); tr = math.sin(TAU * t)     # hands trace the ball, weight rocks side to side
        sp = merge(DEF_ARMS, {'spine': {'X': 27 + 1.5 * b}, 'chest': {'X': 5, 'Y': 3 * tr, 'Z': 4 * tr}, 'neck': {'X': -25}, 'head': {'X': -8, 'Z': -5 * tr},
                              'hips': {'Y': 2.5 * tr},
                              'upper_arm_L': {'X': -64 - 16 * hands, 'Y': -46 + 8 * tr}, 'forearm_L': {'X': -66 + 14 * hands, 'Z': -8},
                              'hand_L': {'X': -34 - 10 * hands, 'Z': 10 * tr},
                              'upper_arm_R': {'X': -22 + 9 * hands, 'Y': 58 + 8 * tr}, 'forearm_R': {'X': -44 - 10 * hands, 'Z': 10},
                              'hand_R': {'X': -26, 'Z': -10 * tr}})
        p = stance(width=0.2, crouch=0.235 + 0.018 * b, yaw=15, pole=0.4, stagger=0.07, hip_x=0.03 * tr, fwd=0.02, spec=sp)
        p['feet']['L'] = p['feet']['L'][:2] + (0.032 * max(0, b),) + (10 * max(0, b),) + p['feet']['L'][4:]
        p['feet']['R'] = p['feet']['R'][:2] + (0.032 * max(0, -b),) + (10 * max(0, -b),) + p['feet']['R'][4:]
        return p
    an.clip('Defense', 40, defense)

    SCREEN_ARMS = both({'upper_arm_L': {'X': -34, 'Y': 14}, 'forearm_L': {'X': -104, 'Z': -58}})

    def screen(t, f):
        b = math.sin(TAU * t)
        return stance(width=0.15, crouch=0.1 + 0.008 * b, yaw=10, pole=0.3,
                      spec=merge(SCREEN_ARMS, {'spine': {'X': 6}, 'chest': {'X': -2 * b}, 'neck': {'X': -4}}))
    an.clip('Screen', 40, screen)

    DRB_BASE = merge(both({'spine': {'X': 20}, 'neck': {'X': -18}}),
                     {'upper_arm_L': {'X': -56, 'Y': -34}, 'forearm_L': {'X': -74, 'Z': -22}, 'hand_L': {'X': -18}, 'fingers_L': {'X': 10}})

    def dribble_arm(ph, reach=0.0):
        """ph 0..1 per bounce: 0 = ball in the hand at the top, 0.5 = ball at the floor"""
        c = 0.5 + 0.5 * math.cos(TAU * ph)                       # 1 at top, 0 at push-down
        w = 0.5 + 0.5 * math.cos(TAU * (ph - 0.09))              # the wrist trails the arm: it snaps through late
        return {'upper_arm_R': {'X': lerp(-8 - reach, -30 - reach * 0.4, c), 'Y': 18},
                'forearm_R': {'X': lerp(-14, -86, c)}, 'hand_R': {'X': lerp(30, -36, w)},
                'shoulder_R': {'Z': lerp(-3, 6, c)}, 'fingers_R': {'X': lerp(-4, 16, w)}}

    def dribble(t, f):
        ph = (t * 2) % 1.0
        b = math.cos(TAU * ph); s_ = math.sin(TAU * t)
        return stance(width=0.13, crouch=0.14 - 0.022 * b, yaw=11, stagger=0.16, pole=0.28, hip_x=-0.02 + 0.012 * s_,
                      spec=merge(DRB_BASE, dribble_arm(ph), {'spine': {'X': 20 - 2.5 * b}, 'chest': {'Z': 7 - 3 * b, 'Y': -2},
                                                               'head': {'Z': 18 * math.sin(TAU * t + .5), 'X': -3},
                                                               'upper_arm_L': {'X': -56 + 4 * b, 'Y': -34}, 'hips': {'Y': 1.5 * s_}}))
    an.clip('Dribble', 24, dribble, bounces=2)

    # -------- gaits -----------------------------------------------------------
    def swing_arms(amp, base, elbow, elbow_amp, lean, twist, neck=None):
        def up(t, c1):
            return merge({'upper_arm_R': {'X': -base - amp * c1, 'Y': 8}, 'upper_arm_L': {'X': -base + amp * c1, 'Y': -8},
                          'forearm_R': {'X': -elbow - elbow_amp * max(0, c1)}, 'forearm_L': {'X': -elbow - elbow_amp * max(0, -c1)},
                          'hand_R': {'X': 6}, 'hand_L': {'X': 6}, 'fingers_L': {'X': -8 - amp}, 'fingers_R': {'X': -8 - amp},
                          'shoulder_R': {'Z': 0.08 * amp * c1}, 'shoulder_L': {'Z': 0.08 * amp * c1}, 'head': {'X': -lean * 0.25},
                          'spine': {'X': lean, 'Z': twist * 0.6 * c1}, 'chest': {'Z': twist * c1},
                          'neck': {'X': neck if neck is not None else -lean * 0.8, 'Z': -twist * 0.9 * c1}})
        return up

    walk = gait(v=1.3, T=32, duty=0.6, direction=(0, -1), crouch=0.035, bob=0.022, bob_sign=1, lift=0.1, width=0.0,
                hs_pitch=-16, to_pitch=34, swing_pitch=8, center=-0.02, hip_twist=5, hip_sway=0.022,
                upper=swing_arms(16, 2, 16, 14, 3, 4), lift_peak=0.4)
    an.clip('Walk', 32, walk, speed=walk.speed, stride=walk.stride)

    jog = gait(v=3.0, T=24, duty=0.4, direction=(0, -1), crouch=0.07, bob=0.035, bob_sign=-1, lift=0.2, width=-0.01,
               hs_pitch=-4, to_pitch=42, swing_pitch=40, center=0.06, hip_twist=7, hip_sway=0.012,
               upper=swing_arms(34, 8, 74, 12, 10, 8), lift_peak=0.38)
    an.clip('Jog', 24, jog, speed=jog.speed, stride=jog.stride)

    run = gait(v=5.2, T=20, duty=0.32, direction=(0, -1), crouch=0.09, bob=0.04, bob_sign=-1, lift=0.34, width=-0.015,
               hs_pitch=4, to_pitch=50, swing_pitch=65, center=0.1, hip_twist=9, hip_sway=0.01,
               upper=swing_arms(52, 10, 78, 12, 17, 10), lift_peak=0.33)
    an.clip('Run', 20, run, speed=run.speed, stride=run.stride)

    def drb_upper(t, c1):
        base = swing_arms(20, 8, 70, 10, 15, 5, neck=-14)(t, c1)
        base = {k: v for k, v in base.items() if not k.endswith('_R') or k.startswith('thigh')}
        return merge(base, {'upper_arm_L': {'X': -48 + 10 * c1, 'Y': -26}, 'forearm_L': {'X': -55}}, dribble_arm(t, reach=10))
    drun = gait(v=4.2, T=22, duty=0.35, direction=(0, -1), crouch=0.1, bob=0.035, bob_sign=-1, lift=0.27, width=0.0,
                hs_pitch=2, to_pitch=44, swing_pitch=55, center=0.08, hip_twist=6, hip_sway=0.01,
                upper=drb_upper, lift_peak=0.35)
    an.clip('DribbleRun', 22, drun, speed=drun.speed, stride=drun.stride, bounces=1)

    def slide_upper(t, c1):
        b = math.cos(TAU * 2 * t)
        return merge(both({'upper_arm_L': {'X': -42, 'Y': -58}, 'forearm_L': {'X': -55}, 'hand_L': {'X': -18}}),
                     {'spine': {'X': 24 + 1.5 * b}, 'neck': {'X': -22}, 'head': {'X': -5}, 'chest': {'X': 3}})
    for nm, d in (('SlideL', (1, 0)), ('SlideR', (-1, 0))):
        sl = gait(v=2.4, T=12, duty=0.5, direction=d, crouch=0.21, bob=0.012, bob_sign=-1, lift=0.05, width=0.17,
                  hs_pitch=0, to_pitch=12, swing_pitch=4, center=0.0, pole=0.9, yaw=14, upper=slide_upper, lift_peak=0.5)
        an.clip(nm, 12, sl, speed=sl.speed, stride=sl.stride)

    def back_upper(t, c1):
        return merge(both({'upper_arm_L': {'X': -38, 'Y': -40}, 'forearm_L': {'X': -60}}),
                     {'upper_arm_L': {'X': -38 - 10 * c1}, 'upper_arm_R': {'X': -38 + 10 * c1},
                      'spine': {'X': 20}, 'neck': {'X': -18}, 'chest': {'Z': 4 * c1}})
    back = gait(v=2.6, T=18, duty=0.45, direction=(0, 1), crouch=0.13, bob=0.015, bob_sign=-1, lift=0.1, width=0.05,
                hs_pitch=14, to_pitch=10, swing_pitch=18, center=-0.04, pole=0.2, yaw=8, upper=back_upper, lift_peak=0.5)
    an.clip('Backpedal', 18, back, speed=back.speed, stride=back.stride)

    # -------- one-shots ---------------------------------------------------------
    R0 = stance(width=0.09, crouch=0.07, yaw=10, spec=merge(READY, {'spine': {'X': 13}, 'neck': {'X': -10}}))
    TARGET = both({'upper_arm_L': {'X': -78, 'Y': -12}, 'forearm_L': {'X': -40}, 'hand_L': {'X': -42}})
    TARGET = merge(TARGET, {'fingers_L': {'X': 12}, 'fingers_R': {'X': 12}})
    GIVE = both({'upper_arm_L': {'X': -46, 'Y': -4}, 'forearm_L': {'X': -92, 'Z': -12}, 'hand_L': {'X': -24}})
    POCKET = merge(both({'upper_arm_L': {'X': -22, 'Y': 10}, 'forearm_L': {'X': -112, 'Z': -22}, 'hand_L': {'X': -10}}), {'chest': {'Z': -10}})
    an.clip('Catch', 20, keyposes([
        (0.0, R0),
        (0.22, stance(width=0.1, crouch=0.06, yaw=10, stagger=0.05, fwd=-0.02, spec=merge(TARGET, {'spine': {'X': 9}, 'neck': {'X': -12}}))),     # show a target
        (0.42, stance(width=0.11, crouch=0.12, yaw=10, stagger=0.1, fwd=-0.03, spec=merge(TARGET, {'spine': {'X': 14}, 'neck': {'X': -14}}))),    # ball arrives
        (0.6, stance(width=0.12, crouch=0.17, yaw=10, stagger=0.1, spec=merge(GIVE, {'spine': {'X': 20}, 'neck': {'X': -16}}))),                   # give with it
        (0.8, stance(width=0.12, crouch=0.15, yaw=10, stagger=0.08, spec=merge(POCKET, {'spine': {'X': 20}, 'neck': {'X': -16}, 'chest': {'Z': -14}}))),  # rip to the pocket
        (1.0, stance(width=0.11, crouch=0.13, yaw=10, stagger=0.06, spec=merge(POCKET, {'spine': {'X': 18}, 'neck': {'X': -16}}))),
    ], False), loop=False)

    LOAD = both({'upper_arm_L': {'X': -24, 'Y': 18}, 'forearm_L': {'X': -124, 'Z': -40}, 'hand_L': {'X': 18}})
    PUSH = both({'upper_arm_L': {'X': -82, 'Y': 4}, 'forearm_L': {'X': -10, 'Z': 18}, 'hand_L': {'X': 34}})
    SNAP = both({'upper_arm_L': {'X': -80, 'Y': -2}, 'forearm_L': {'X': -4, 'Z': 34}, 'hand_L': {'X': 58}})   # thumbs down, fingers through
    SNAP = merge(SNAP, {'fingers_L': {'X': 12}, 'fingers_R': {'X': 12}})
    an.clip('Pass', 20, keyposes([
        (0.0, R0),
        (0.2, stance(width=0.11, crouch=0.14, yaw=10, fwd=0.02, spec=merge(LOAD, {'spine': {'X': 12}, 'neck': {'X': -12}, 'chest': {'X': -5}, 'head': {'X': -4}}))),   # sit, ball to the chest, elbows out
        (0.4, stance(width=0.1, crouch=0.15, yaw=10, stagger=0.3, fwd=-0.09, spec=merge(PUSH, {'spine': {'X': 18}, 'chest': {'X': 4}, 'neck': {'X': -16}}))),            # step + push
        (0.54, stance(width=0.1, crouch=0.14, yaw=10, stagger=0.42, fwd=-0.16, spec=merge(SNAP, {'spine': {'X': 24}, 'chest': {'X': 6}, 'neck': {'X': -20}, 'shoulder_L': {'Z': 6}, 'shoulder_R': {'Z': -6}}))),   # release: weight over the front foot
        (0.74, stance(width=0.1, crouch=0.12, yaw=10, stagger=0.4, fwd=-0.14, spec=merge(SNAP, {'spine': {'X': 20}, 'neck': {'X': -17}, 'hand_L': {'X': 48}, 'hand_R': {'X': 48}}))),   # hold the follow-through
        (1.0, stance(width=0.1, crouch=0.08, yaw=10, stagger=0.16, fwd=-0.04, spec=merge(READY, {'spine': {'X': 12}, 'neck': {'X': -10}}))),
    ], False), loop=False)

    SET = {'upper_arm_R': {'X': -112}, 'forearm_R': {'X': -112}, 'hand_R': {'X': -40},
           'upper_arm_L': {'X': -98, 'Y': -14}, 'forearm_L': {'X': -96, 'Z': -32}}
    DIP = {'upper_arm_R': {'X': -70}, 'forearm_R': {'X': -120}, 'hand_R': {'X': -30},
           'upper_arm_L': {'X': -64, 'Y': -14}, 'forearm_L': {'X': -110, 'Z': -32}}
    RISE = {'upper_arm_R': {'X': -150}, 'forearm_R': {'X': -80}, 'hand_R': {'X': -55},
            'upper_arm_L': {'X': -146, 'Y': -10}, 'forearm_L': {'X': -48, 'Z': -30}}
    REL = {'upper_arm_R': {'X': -166}, 'forearm_R': {'X': -4}, 'hand_R': {'X': 70},
           'upper_arm_L': {'X': -140, 'Y': -16}, 'forearm_L': {'X': -30, 'Z': -30}}
    REL = merge(REL, {'fingers_R': {'X': 6}})

    def air(z, pitch, crouch=-0.02):
        p = stance(width=0.07, crouch=crouch, yaw=8, feet_z=z, pitch=pitch)
        for s_ in 'LR':
            p['feet'][s_] = p['feet'][s_][:6] + (0.0,)
        return p

    def with_spec(p, spec):
        q = dict(p); q['spec'] = spec; return q
    an.clip('Shoot', 40, keyposes([
        (0.0, R0),
        (0.14, stance(width=0.08, crouch=0.2, yaw=8, spec=merge(DIP, {'spine': {'X': 16}, 'neck': {'X': -18}}))),           # dip
        (0.27, stance(width=0.08, crouch=0.14, yaw=8, spec=merge(SET, {'spine': {'X': 8}, 'neck': {'X': -12}}))),           # set point
        (0.38, with_spec(air(0.05, 32, crouch=-0.06), merge(RISE, {'spine': {'X': 2}, 'neck': {'X': -6}}))),               # up
        (0.5, with_spec(air(0.2, 38, crouch=-0.24), merge(REL, {'spine': {'X': -2}, 'neck': {'X': -4}}))),                 # release at the top
        (0.64, with_spec(air(0.12, 32, crouch=-0.15), merge(REL, {'spine': {'X': 0}, 'neck': {'X': -4}}))),                # hold the follow-through
        (0.78, stance(width=0.1, crouch=0.14, yaw=8, spec=merge(REL, {'spine': {'X': 8}, 'neck': {'X': -8}, 'upper_arm_R': {'X': -158}}))),   # land, still holding it
        (1.0, R0),
    ], False), loop=False)

    # -------- finishes at the rim ----------------------------------------------------
    def legs(up, fwd, L, R, spec, width=0.08):
        """in the air (or taking off): L / R = (y, z, pitch, planted) - y < 0 is in front of the body"""
        return dict(hip=(0.0, fwd, up), spec=spec,
                    feet={'L': (width, L[0], L[1], L[2], 8, 0.12, L[3]), 'R': (-width, R[0], R[1], R[2], 8, 0.12, R[3])})
    GUARD_L = {'upper_arm_L': {'X': -62, 'Y': -34}, 'forearm_L': {'X': -58, 'Z': -20}, 'hand_L': {'X': -10}}
    BALL_R = {'upper_arm_R': {'X': -40, 'Y': 14}, 'forearm_R': {'X': -110, 'Z': -24}, 'hand_R': {'X': -20},
              'upper_arm_L': {'X': -46, 'Y': -8}, 'forearm_L': {'X': -100, 'Z': 30}, 'hand_L': {'X': -10}}      # ball protected at the right hip
    LIFT_R = {'upper_arm_R': {'X': -128}, 'forearm_R': {'X': -70}, 'hand_R': {'X': -40},
              'upper_arm_L': {'X': -110, 'Y': -12}, 'forearm_L': {'X': -70, 'Z': -24}}
    ROLL_R = merge({'upper_arm_R': {'X': -172, 'Y': -4}, 'forearm_R': {'X': -4}, 'hand_R': {'X': 26}}, GUARD_L)   # finger roll at the top
    # right-handed layup: gather, left foot plants, right knee drives up, lay it in at the top
    an.clip('Layup', 36, keyposes([
        (0.0, R0),
        (0.16, stance(width=0.08, crouch=0.17, yaw=8, stagger=0.34, fwd=-0.06, spec=merge(BALL_R, {'spine': {'X': 20}, 'neck': {'X': -14}}))),
        (0.32, legs(0.03, -0.12, (-0.04, 0.0, 30, 1.0), (-0.26, 0.24, 10, 0.0), merge(LIFT_R, {'spine': {'X': 8}, 'neck': {'X': -12}}))),
        (0.5, legs(0.54, -0.18, (0.2, 0.42, 40, 0.0), (-0.22, 0.74, 6, 0.0), merge(ROLL_R, {'spine': {'X': -2}, 'chest': {'X': -4}, 'neck': {'X': -14}}))),
        (0.68, legs(0.3, -0.14, (0.06, 0.23, 22, 0.0), (-0.06, 0.32, 12, 0.0), merge(ROLL_R, {'spine': {'X': 4}, 'neck': {'X': -8}}))),
        (0.82, stance(width=0.1, crouch=0.2, yaw=8, stagger=0.1, spec=merge(READY, {'spine': {'X': 16}, 'neck': {'X': -10}}))),
        (1.0, R0),
    ], False), loop=False, release=0.5)

    LOAD2 = both({'upper_arm_L': {'X': -14, 'Y': 12}, 'forearm_L': {'X': -100, 'Z': -34}, 'hand_L': {'X': 10}})          # ball at the waist
    UP2 = both({'upper_arm_L': {'X': -118, 'Y': -2}, 'forearm_L': {'X': -84, 'Z': -10}, 'hand_L': {'X': -24}})
    COCK2 = both({'upper_arm_L': {'X': -176, 'Y': -8}, 'forearm_L': {'X': -74}, 'hand_L': {'X': -34}})                    # ball back behind the head
    SLAM2 = merge(both({'upper_arm_L': {'X': -126, 'Y': -6}, 'forearm_L': {'X': -6}, 'hand_L': {'X': 52}}), {'fingers_L': {'X': -30}, 'fingers_R': {'X': -30}})
    HANG2 = merge(both({'upper_arm_L': {'X': -168, 'Y': -10}, 'forearm_L': {'X': -10}, 'hand_L': {'X': 18}}), {'fingers_L': {'X': -58}, 'fingers_R': {'X': -58}})
    BAL2 = both({'upper_arm_L': {'X': -44, 'Y': -30}, 'forearm_L': {'X': -52}, 'hand_L': {'X': -8}})                      # arms out to land
    # two-foot power dunk: gather, sit into it, explode, cock it back, throw it down, hang, swing, land soft
    an.clip('Dunk', 40, keyposes([
        (0.0, R0),
        (0.09, stance(width=0.11, crouch=0.2, yaw=8, fwd=0.02, spec=merge(LOAD2, {'spine': {'X': 22}, 'neck': {'X': -18}}))),
        (0.19, stance(width=0.12, crouch=0.37, yaw=9, fwd=0.05, spec=merge(LOAD2, {'spine': {'X': 32}, 'chest': {'X': 4}, 'neck': {'X': -26}}))),
        (0.3, legs(0.16, -0.05, (0.0, 0.06, 44, 1.0), (0.0, 0.06, 44, 1.0), merge(UP2, {'spine': {'X': 6}, 'neck': {'X': -16}}), width=0.1)),
        (0.41, legs(0.74, -0.1, (0.32, 0.7, 46, 0.0), (0.24, 0.62, 40, 0.0), merge(COCK2, {'spine': {'X': -12}, 'chest': {'X': -10}, 'neck': {'X': -10}}), width=0.1)),
        (0.51, legs(0.82, -0.17, (0.12, 0.74, 26, 0.0), (0.06, 0.68, 22, 0.0), merge(SLAM2, {'spine': {'X': 18}, 'chest': {'X': 6}, 'neck': {'X': -2}}), width=0.1)),
        (0.62, legs(0.66, -0.06, (-0.2, 0.46, 4, 0.0), (-0.14, 0.42, 6, 0.0), merge(HANG2, {'spine': {'X': 0}, 'neck': {'X': -8}}), width=0.1)),
        (0.73, legs(0.36, -0.03, (0.03, 0.2, 20, 0.0), (0.02, 0.18, 20, 0.0), merge(BAL2, {'spine': {'X': 8}, 'neck': {'X': -8}}), width=0.11)),
        (0.85, stance(width=0.13, crouch=0.31, yaw=9, spec=merge(BAL2, {'spine': {'X': 24}, 'neck': {'X': -14}}))),
        (1.0, R0),
    ], False), loop=False, release=0.5)

    COCK_R = merge({'upper_arm_R': {'X': -162, 'Y': -12}, 'forearm_R': {'X': -98}, 'hand_R': {'X': -34}, 'fingers_R': {'X': -16}}, GUARD_L)   # tomahawk: ball cocked back in one hand
    TOMA_R = merge({'upper_arm_R': {'X': -130, 'Y': -4}, 'forearm_R': {'X': -6}, 'hand_R': {'X': 56}, 'fingers_R': {'X': -34}},
                   {'upper_arm_L': {'X': -30, 'Y': -46}, 'forearm_L': {'X': -40}, 'hand_L': {'X': -6}})
    HANG_R = merge({'upper_arm_R': {'X': -172, 'Y': -6}, 'forearm_R': {'X': -6}, 'hand_R': {'X': 16}, 'fingers_R': {'X': -60}},
                   {'upper_arm_L': {'X': -24, 'Y': -34}, 'forearm_L': {'X': -36}})
    # one-hand tomahawk off the left foot: gather, plant, knee drives, cock it back, hammer it, hang by one hand
    an.clip('Dunk2', 40, keyposes([
        (0.0, R0),
        (0.14, stance(width=0.08, crouch=0.18, yaw=8, stagger=0.36, fwd=-0.06, spec=merge(BALL_R, {'spine': {'X': 22}, 'neck': {'X': -16}}))),
        (0.28, legs(0.04, -0.12, (-0.04, 0.0, 34, 1.0), (-0.28, 0.28, 10, 0.0), merge(LIFT_R, {'spine': {'X': 8}, 'neck': {'X': -14}}))),
        (0.4, legs(0.7, -0.16, (0.26, 0.52, 44, 0.0), (-0.28, 0.88, 6, 0.0), merge(COCK_R, {'spine': {'X': -10}, 'chest': {'X': -8, 'Z': 16}, 'neck': {'X': -10}}))),
        (0.51, legs(0.82, -0.2, (0.2, 0.6, 30, 0.0), (-0.12, 0.74, 10, 0.0), merge(TOMA_R, {'spine': {'X': 16}, 'chest': {'X': 4, 'Z': -12}, 'neck': {'X': -2}}))),
        (0.62, legs(0.64, -0.06, (-0.16, 0.42, 6, 0.0), (-0.22, 0.48, 4, 0.0), merge(HANG_R, {'spine': {'X': 0}, 'chest': {'Z': -6}, 'neck': {'X': -8}}))),
        (0.73, legs(0.36, -0.03, (0.03, 0.2, 20, 0.0), (0.0, 0.2, 18, 0.0), merge(BAL2, {'spine': {'X': 8}, 'neck': {'X': -8}}), width=0.11)),
        (0.85, stance(width=0.13, crouch=0.3, yaw=9, stagger=0.08, spec=merge(BAL2, {'spine': {'X': 24}, 'neck': {'X': -14}}))),
        (1.0, R0),
    ], False), loop=False, release=0.5)

    # -------- reactions -------------------------------------------------------------
    PUMP_UP = merge(both({'upper_arm_L': {'X': -20, 'Y': -10}, 'forearm_L': {'X': -60}}),
                    {'upper_arm_R': {'X': -158, 'Y': 16}, 'forearm_R': {'X': -38}, 'hand_R': {'X': -10}})
    PUMP_UP = merge(PUMP_UP, {'fingers_R': {'X': -70}, 'fingers_L': {'X': -40}})
    PUMP_DN = merge(both({'upper_arm_L': {'X': -10, 'Y': -10}, 'forearm_L': {'X': -50}}),
                    {'upper_arm_R': {'X': -40, 'Y': 26}, 'forearm_R': {'X': -128}, 'hand_R': {'X': -10}})
    PUMP_DN = merge(PUMP_DN, {'fingers_R': {'X': -70}, 'fingers_L': {'X': -40}})
    STAND = stance(width=0.08, crouch=0.03, yaw=10, spec=merge(IDLE_ARMS, {'spine': {'X': 4}}))
    FISTS = {'fingers_L': {'X': -72}, 'fingers_R': {'X': -72}}
    BOTH_UP = merge(both({'upper_arm_L': {'X': -164, 'Y': -22}, 'forearm_L': {'X': -26}, 'hand_L': {'X': -8}}), FISTS)
    FLEX = merge(both({'upper_arm_L': {'X': -58, 'Y': -52}, 'forearm_L': {'X': -124}, 'hand_L': {'X': -14}}), FISTS)
    an.clip('Celebrate', 46, keyposes([
        (0.0, R0),
        (0.13, stance(width=0.1, crouch=0.19, yaw=10, spec=merge(PUMP_DN, {'spine': {'X': 22}, 'neck': {'X': -10}}))),                                # load
        (0.28, with_spec(air(0.2, 34, crouch=-0.26), merge(BOTH_UP, {'spine': {'X': -10}, 'chest': {'X': -10}, 'neck': {'X': -16}, 'head': {'X': -8}}))),   # up, both fists to the roof
        (0.4, with_spec(air(0.07, 24, crouch=-0.1), merge(BOTH_UP, {'spine': {'X': -4}, 'chest': {'X': -6}, 'neck': {'X': -10}}))),
        (0.54, stance(width=0.14, crouch=0.2, yaw=12, spec=merge(FLEX, {'spine': {'X': 20}, 'chest': {'X': 6, 'Z': 8}, 'neck': {'X': -6}, 'head': {'X': -4}}))),   # land and flex
        (0.7, stance(width=0.14, crouch=0.1, yaw=12, spec=merge(FLEX, {'spine': {'X': -4}, 'chest': {'X': -10, 'Z': -6}, 'neck': {'X': -14}, 'head': {'X': -10},
                                                                        'upper_arm_L': {'X': -50, 'Y': -62}, 'upper_arm_R': {'X': -50, 'Y': 62}}))),               # chest out, let it out
        (0.86, stance(width=0.1, crouch=0.06, yaw=10, spec=merge(PUMP_DN, {'spine': {'X': 8}, 'chest': {'Z': -4}}))),
        (1.0, STAND),
    ], False), loop=False)

    LIMP = both({'upper_arm_L': {'X': 6, 'Y': -5}, 'forearm_L': {'X': -10}, 'hand_L': {'X': 6}})   # arms hanging, a little behind
    LIMP = merge(LIMP, {'fingers_L': {'X': -8}, 'fingers_R': {'X': -8}})

    KNEES = merge(both({'upper_arm_L': {'X': -52, 'Y': -10}, 'forearm_L': {'X': -10}, 'hand_L': {'X': -38}}), {'fingers_L': {'X': -22}, 'fingers_R': {'X': -22}})
    def slump(sh, drop, shake):
        return stance(width=0.09, crouch=0.03 + 0.012 * abs(sh), yaw=13, hip_x=0.045 * sh, stagger=0.06,
                      spec=merge(LIMP, {'spine': {'X': 12 + drop}, 'chest': {'X': 9 + drop * 0.6, 'Y': -2 * sh}, 'neck': {'X': 22}, 'head': {'X': 16, 'Z': shake, 'Y': -4 * sh},
                                        'shoulder_L': {'Z': 5}, 'shoulder_R': {'Z': -5}, 'hips': {'Y': 3.5 * sh}}))
    BENT = stance(width=0.13, crouch=0.13, yaw=14, fwd=0.06, pole=0.2,
                  spec=merge(KNEES, {'spine': {'X': 38}, 'chest': {'X': 20}, 'neck': {'X': 12}, 'head': {'X': 12}}))
    BENT2 = stance(width=0.13, crouch=0.145, yaw=14, fwd=0.065, pole=0.2,
                   spec=merge(KNEES, {'spine': {'X': 40}, 'chest': {'X': 22}, 'neck': {'X': 16}, 'head': {'X': 16, 'Z': 10}}))
    an.clip('Dejected', 150, keyposes([
        (0.0, slump(0, 0, 0)),
        (0.1, slump(0.8, 3, 14)), (0.17, slump(0.9, 4, -16)), (0.24, slump(0.6, 4, 12)), (0.32, slump(0, 2, 0)),   # shakes his head
        (0.46, BENT), (0.56, BENT2), (0.66, BENT), (0.74, BENT2),                                                    # hands on his knees, breathing
        (0.88, slump(-0.7, 3, 0)),
        (1.0, slump(0, 0, 0)),
    ], True))

    # -------- more basketball: holding it, asking for it, contesting, boxing out, the bench clap --------
    def triple(t, f):                                            # triple threat: ball on the hip, eyes up, little jabs
        b = math.sin(TAU * t); j = max(0.0, math.sin(TAU * 2 * t)) ** 3
        return stance(width=0.12, crouch=0.14 + 0.012 * math.sin(TAU * 2 * t), yaw=10, stagger=0.1 + 0.05 * j, hip_x=0.02 * b,
                      spec=merge(POCKET, {'spine': {'X': 18 + 2 * b}, 'neck': {'X': -16}, 'chest': {'Z': -10 + 5 * b},
                                          'head': {'Z': 16 * math.sin(TAU * t + 0.6)}}))
    an.clip('Triple', 60, triple)

    def callball(t, f):                                          # open: one hand high, the other showing a target
        b = math.sin(TAU * 2 * t); s = math.sin(TAU * t)
        return stance(width=0.1, crouch=0.08 + 0.012 * b, yaw=10, stagger=0.05, hip_x=0.012 * s,
                      spec=merge(READY, {'upper_arm_R': {'X': -152 + 6 * b, 'Y': 14}, 'forearm_R': {'X': -30 - 12 * b}, 'hand_R': {'X': -22, 'Z': 14 * b},
                                         'upper_arm_L': {'X': -62, 'Y': -10}, 'forearm_L': {'X': -58}, 'hand_L': {'X': -40},
                                         'spine': {'X': 10}, 'chest': {'X': 1 + b}, 'neck': {'X': -10}}))
    an.clip('CallBall', 40, callball)

    def boxout(t, f):                                            # wide and low, arms out, feeling for his man, eyes on the ball
        b = math.sin(TAU * 2 * t); s = math.sin(TAU * t)
        p = stance(width=0.2, crouch=0.2 + 0.015 * b, yaw=14, pole=0.4, hip_x=0.03 * s, fwd=0.03,
                   spec=merge(both({'upper_arm_L': {'X': -18, 'Y': -62}, 'forearm_L': {'X': -72}, 'hand_L': {'X': -10}}),
                              {'spine': {'X': 16}, 'chest': {'X': -4, 'Y': 3 * s}, 'neck': {'X': -26}, 'head': {'X': -14}, 'hips': {'Y': 3 * s}}))
        p['feet']['L'] = p['feet']['L'][:2] + (0.02 * max(0, b),) + p['feet']['L'][3:]
        p['feet']['R'] = p['feet']['R'][:2] + (0.02 * max(0, -b),) + p['feet']['R'][3:]
        return p
    an.clip('Boxout', 40, boxout)

    def cheer(t, f):                                             # teammates clap it up
        c = math.cos(TAU * 2 * t); s = math.sin(TAU * t)
        return stance(width=0.09, crouch=0.035 + 0.015 * (1 - c) * 0.5, yaw=10, hip_x=0.02 * s,
                      spec=merge(both({'upper_arm_L': {'X': -52, 'Y': 6 - 10 * c}, 'forearm_L': {'X': -84, 'Z': -34 - 22 * c}, 'hand_L': {'X': -6}}),
                                 {'spine': {'X': 5}, 'chest': {'X': -2, 'Y': 2 * s}, 'neck': {'X': -4}, 'head': {'X': -3 * c, 'Z': 6 * s}}))
    an.clip('Cheer', 30, cheer)

    D0 = stance(width=0.17, crouch=0.2, yaw=12, pole=0.35, spec=merge(DEF_ARMS, {'spine': {'X': 24}, 'chest': {'X': 4}, 'neck': {'X': -22}, 'head': {'X': -6}}))
    HAND_UP = {'upper_arm_L': {'X': -170, 'Y': -6}, 'forearm_L': {'X': -8}, 'hand_L': {'X': 24},
               'upper_arm_R': {'X': -42, 'Y': 38}, 'forearm_R': {'X': -52}, 'hand_R': {'X': -10}}
    HAND_UP = merge(HAND_UP, {'fingers_L': {'X': 14}, 'fingers_R': {'X': 10}})
    REACH = {'upper_arm_L': {'X': -128, 'Y': -14}, 'forearm_L': {'X': -44}, 'hand_L': {'X': -10},
             'upper_arm_R': {'X': -34, 'Y': 48}, 'forearm_R': {'X': -46}}
    an.clip('Contest', 30, keyposes([
        (0.0, D0),
        (0.2, stance(width=0.15, crouch=0.27, yaw=12, pole=0.35, spec=merge(REACH, {'spine': {'X': 22}, 'neck': {'X': -26}}))),            # load
        (0.4, with_spec(air(0.14, 34, crouch=-0.2), merge(HAND_UP, {'spine': {'X': 2}, 'chest': {'X': -6}, 'neck': {'X': -20}}))),          # up with a hand in his face
        (0.56, with_spec(air(0.1, 30, crouch=-0.14), merge(HAND_UP, {'spine': {'X': 4}, 'chest': {'X': -4}, 'neck': {'X': -18}}))),
        (0.76, stance(width=0.15, crouch=0.22, yaw=12, pole=0.35, spec=merge(REACH, {'spine': {'X': 18}, 'neck': {'X': -22}}))),            # land soft
        (1.0, D0),
    ], False), loop=False)

    return an
