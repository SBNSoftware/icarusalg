#!/usr/bin/env python3
"""
Move the CRT modules of an ICARUS GDML (full file or CRT fragment) to the measured alignment.
Table columns: module,subsystem,region,sim_mac5,layer,X,Y,Z,dx,dy,dz,axis,angle_mrad,length (cm, world frame).

Usage: apply_crt_alignment.py input.gdml output.gdml table.csv [table.csv ...] [--grow cm]
"""
import argparse
import csv
import math
import re

# standard library only (called by gen_crt_frags_refactored.py)
EYE = [[1., 0., 0.], [0., 1., 0.], [0., 0., 1.]]
def mm(A, B): return [[sum(A[i][k] * B[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
def mv(A, v): return [sum(A[i][k] * v[k] for k in range(3)) for i in range(3)]
def tr(A): return [[A[j][i] for j in range(3)] for i in range(3)]
def absm(A): return [[abs(x) for x in row] for row in A]
def add(u, v): return [a + b for a, b in zip(u, v)]
def sub(u, v): return [a - b for a, b in zip(u, v)]


def Rx(t):
    c, s = math.cos(t), math.sin(t); return [[1, 0, 0], [0, c, -s], [0, s, c]]


def Ry(t):
    c, s = math.cos(t), math.sin(t); return [[c, 0, s], [0, 1, 0], [-s, 0, c]]


def Rz(t):
    c, s = math.cos(t), math.sin(t); return [[c, -s, 0], [s, c, 0], [0, 0, 1]]


def active(a, b, c):
    """active rotation of a GDML physvol <rotation x=a y=b z=c> (degrees)"""
    d = math.pi / 180.
    return mm(mm(Rx(-a * d), Ry(-b * d)), Rz(-c * d))


def _wrap(x):
    return (x + 180.) % 360. - 180.


def gdml_angles(M, ref=(0., 0., 0.)):
    """GDML angles (deg) of M, the solution closest to ref"""
    cB = math.hypot(M[0][0], M[0][1])
    B = math.atan2(M[0][2], cB)
    if cB > 1e-7:
        A = math.atan2(-M[1][2], M[2][2]); C = math.atan2(-M[0][1], M[0][0])
    else:                                    # gimbal lock
        A = 0.; C = math.atan2(M[1][0], M[1][1])
    a, b, c = (-A * 180 / math.pi, -B * 180 / math.pi, -C * 180 / math.pi)
    best = None
    for sol in ((a, b, c), (a + 180., 180. - b, c + 180.)):
        sol = tuple(r + _wrap(x - r) for x, r in zip(sol, ref))
        d = sum(abs(x - r) for x, r in zip(sol, ref))
        if best is None or d < best[0]:
            best = (d, sol)
    a, b, c = best[1]
    assert all(abs(x - y) < 1e-9 for ra, rb in zip(active(a, b, c), M) for x, y in zip(ra, rb)), "rotation decomposition failed"
    return a, b, c


AXES = {"x": Rx, "y": Ry, "z": Rz}
PAD = 0.05     # cm, tagger box margin
NUM = r'"([^"]*)"'


def attr(tag, name, default=0.):
    m = re.search(r'\b' + name + r'=' + NUM, tag)
    return float(m.group(1)) if m else default


def setattrs(t, **k):
    for n, v in k.items(): t, c = re.subn(r'\b' + n + '="[^"]*"', f'{n}="{v}"', t); assert c == 1, (n, t)
    return t
def xyz(t): return [attr(t, a) for a in 'xyz']


def apply_top(txt, rows, grow=0.):
    """Top CRT: move/rotate modules, resize taggers, grow shell and enclosure in y"""
    shell = re.search(r'<volume name="volCRTShell">(.*?)</volume>', txt, re.S).group(1)
    tagrot = {}
    for pv in re.findall(r'<physvol>(.*?)</physvol>', shell, re.S):
        ref = re.search(r'<volumeref ref=' + NUM, pv).group(1)
        rot = re.search(r'<rotation[^>]*>', pv)
        tagrot[ref] = active(attr(rot.group(0), 'x'), attr(rot.group(0), 'y'), attr(rot.group(0), 'z')) if rot else EYE

    out = txt; nchg = 0; moved = set()
    for r in rows:
        mod = re.search(r'<volume name="(volAuxDetCERNmodule' + r["module"] + r'(?:Top|RimEast|RimWest|RimNorth|RimSouth))">', txt).group(1)
        vm = None
        for v in re.finditer(r'<volume name="(vol(?:tagger)[^"]*)">(.*?)</volume>', out, re.S):
            if f'<volumeref ref="{mod}"/>' in v.group(2):
                vm = v; break
        assert vm is not None, f"{mod}: tagger volume not found"
        tagger = vm.group(1); Rm = tagrot[tagger]; moved.add(tagger)
        body = vm.group(2)
        pm = re.search(r'<physvol>\s*<volumeref ref="' + re.escape(mod) + r'"/>(.*?)</physvol>', body, re.S)
        blk = pm.group(1)
        pos = re.search(r'<position[^>]*/>', blk).group(0)
        rot = re.search(r'<rotation[^>]*/>', blk)
        p0 = xyz(pos)
        ang0 = (attr(rot.group(0), 'x'), attr(rot.group(0), 'y'), attr(rot.group(0), 'z')) if rot else (0., 0., 0.)
        L0 = active(*ang0)
        dW = [float(r["dx"]), float(r["dy"]), float(r["dz"])]
        Rw = AXES[r["axis"]](float(r["angle_mrad"]) * 1e-3) if r["axis"] else EYE
        p1 = add(p0, mv(tr(Rm), dW))
        L1 = mm(mm(mm(tr(Rm), Rw), Rm), L0)
        a, b, c = gdml_angles(L1, ang0)
        unit = re.search(r'unit=' + NUM, pos).group(1)
        assert unit == "cm", f"{mod}: position unit {unit}"
        pname = re.search(r'name=' + NUM, pos).group(1)
        newpos = f'<position name="{pname}" unit="cm" x="{p1[0]:.6f}" y="{p1[1]:.6f}" z="{p1[2]:.6f}"/>'
        rname = re.search(r'name=' + NUM, rot.group(0)).group(1) if rot else 'rot' + mod
        newrot = f'<rotation name="{rname}" unit="deg" x="{a:.9f}" y="{b:.9f}" z="{c:.9f}"/>'
        if rot:
            assert re.search(r'unit=' + NUM, rot.group(0)).group(1) == "deg"
            nblk = blk.replace(pos, newpos).replace(rot.group(0), newrot)
        else:
            indent = re.search(r'\n(\s*)<position', blk).group(1)
            nblk = blk.replace(pos, newpos + "\n" + indent + newrot)
        nbody = body[:pm.start(1)] + nblk + body[pm.end(1):]
        out = out[:vm.start(2)] + nbody + out[vm.end(2):]
        nchg += 1
    # taggers: box around the moved modules, world positions unchanged
    for tagger in sorted(moved):
        vm = re.search(r'<volume name="' + tagger + r'">(.*?)</volume>', out, re.S)
        body = vm.group(1)
        lo = [math.inf] * 3; hi = [-math.inf] * 3
        for pv in re.findall(r'<physvol>(.*?)</physvol>', body, re.S):
            ref = re.search(r'<volumeref ref=' + NUM, pv).group(1)
            sref = re.search(r'<volume name="' + re.escape(ref) + r'">\s*<materialref[^>]*/>\s*<solidref ref=' + NUM, out).group(1)
            box = re.search(r'<box[^>]*name="' + re.escape(sref) + r'"[^>]*/>', out).group(0)
            half = [0.5 * x for x in xyz(box)]
            pos = re.search(r'<position[^>]*/>', pv).group(0); rot = re.search(r'<rotation[^>]*/>', pv)
            p = xyz(pos)
            L = active(attr(rot.group(0), 'x'), attr(rot.group(0), 'y'), attr(rot.group(0), 'z')) if rot else EYE
            ext = mv(absm(L), half)
            lo = [min(l, x - e - PAD) for l, x, e in zip(lo, p, ext)]; hi = [max(h, x + e + PAD) for h, x, e in zip(hi, p, ext)]
        sname = re.search(r'<solidref ref=' + NUM, body).group(1)
        box = re.search(r'<box[^>]*name="' + re.escape(sname) + r'"[^>]*/>', out).group(0)
        old = xyz(box)
        size = sub(hi, lo); c = [0.5 * (h + l) for h, l in zip(hi, lo)]
        if all(abs(x - y) < 1e-9 for x, y in zip(size, old)):
            continue
        nb = box
        for k, n in zip('xyz', size):
            nb = re.sub(r'\b' + k + r'="[^"]*"', f'{k}="{n:.4f}"', nb)
        def shift(mpv):
            t = mpv.group(0); pos = re.search(r'<position[^>]*/>', t).group(0)
            q = sub(xyz(pos), c)
            npos = re.sub(r'\bx="[^"]*"', f'x="{q[0]:.6f}"', pos)
            npos = re.sub(r'\by="[^"]*"', f'y="{q[1]:.6f}"', npos)
            npos = re.sub(r'\bz="[^"]*"', f'z="{q[2]:.6f}"', npos)
            return t.replace(pos, npos)
        nbody = re.sub(r'<physvol>.*?</physvol>', shift, body, flags=re.S)
        out = out[:vm.start(1)] + nbody + out[vm.end(1):]
        sh = re.search(r'<volume name="volCRTShell">(.*?)</volume>', out, re.S)
        pm = re.search(r'<physvol>\s*<volumeref ref="' + tagger + r'"/>.*?</physvol>', sh.group(1), re.S)
        pos = re.search(r'<position[^>]*/>', pm.group(0)).group(0)
        P = add(xyz(pos), mv(tagrot[tagger], c))
        npos = re.sub(r'\bx="[^"]*"', f'x="{P[0]:.6f}"', pos)
        npos = re.sub(r'\by="[^"]*"', f'y="{P[1]:.6f}"', npos)
        npos = re.sub(r'\bz="[^"]*"', f'z="{P[2]:.6f}"', npos)
        nsh = sh.group(1)[:pm.start()] + pm.group(0).replace(pos, npos) + sh.group(1)[pm.end():]
        out = out[:sh.start(1)] + nsh + out[sh.end(1):]
        out = out.replace(box, nb)
    for sname in ("CRTShellexternal", "DetEnclosure") if grow > 0 else ():
        box = re.findall(r'<box[^>]*name="' + sname + r'"[^>]*/>', out); assert len(box) <= 1, sname
        if not box: continue     # DetEnclosure is not in the CRT fragment
        y = attr(box[0], 'y')
        out = out.replace(box[0], re.sub(r'\by="[^"]*"', f'y="{y + grow:.4f}"', box[0]))
    print(f"Top CRT: {nchg} modules moved")
    return out


def apply_side(txt, rows):
    """Side CRT: move modules, shorten cut North/South modules, one box per tagger"""
    solid = lambda s: re.search(r'<box\b[^>]*name="' + re.escape(s) + r'"[^>]*/>', txt).group(0)
    volume = lambda v: re.search(r'<volume name="' + re.escape(v) + r'">(.*?)</volume>', txt, re.S)

    # South: new solids for shortened modules
    made = set(); south = set()
    for i, r in rows.items():
        m = re.search(r'<volume name="volAuxDetMINOSmodule%03dcut(\d+)South">' % i, txt)
        if not r.get('length') or not m: continue
        south.add(i); L = float(r['length']); c = m.group(1); to = f'{int(L):03d}'
        if to not in made:
            assert f'cut{to}' not in txt, to
            for n, d in (('AuxDetSensitiveMINOScut', 0.), ('AuxDetMINOSmodulecut%sinner', .02), ('AuxDetMINOSmodulecut', .12)):
                o = n % c if '%s' in n else n + c; w = n % to if '%s' in n else n + to; b = solid(o); txt = txt.replace(b, b + '\n\t\t' + setattrs(b, name=w, z=f'{L + d:.4f}'))
            b = volume('volAuxDetSensitiveMINOScut' + c).group(0); txt = txt.replace(b, b + '\n\t\t' + b.replace('cut' + c, 'cut' + to)); made.add(to)
        txt, k = re.subn(r'(MINOSmodule%03dcut)%s(?=South|strip)' % (i, c), r'\g<1>' + to, txt)
        for v in ('volAuxDetMINOSmodule%03dcut%sSouthinner' % (i, to), 'volAuxDetMINOSmodule%03dcut%sSouth' % (i, to)):
            m = volume(v); b = re.sub(r'(<solidref ref="AuxDetMINOSmodulecut)' + c, r'\g<1>' + to, m.group(1)).replace('<volumeref ref="volAuxDetSensitiveMINOScut' + c + '"', '<volumeref ref="volAuxDetSensitiveMINOScut' + to + '"')
            txt = txt[:m.start(1)] + b + txt[m.end(1):]

    # North: shorten the cut solids
    cut = {}
    for i, r in rows.items():
        if r.get('length') and i not in south: name = re.search(r'<volume name="volAuxDetMINOSmodule%03dcut(\d+)North">' % i, txt).group(1); cut.setdefault(name, set()).add(float(r['length']))
    newlen = {}
    for c in sorted(cut): newlen[c] = max(cut[c])
    for i, r in rows.items():
        if not r.get('length') or i in south: continue
        L = float(r['length']); c = re.search(r'<volume name="volAuxDetMINOSmodule%03dcut(\d+)North">' % i, txt).group(1)
        if abs(newlen[c] - L) > .01:
            to = [k for k in newlen if abs(newlen[k] - L) < .01]; assert len(to) == 1, (i, L)
            for v in ('volAuxDetMINOSmodule%03dcut%sNorthinner' % (i, c), 'volAuxDetMINOSmodule%03dcut%sNorth' % (i, c)):
                m = volume(v); b = m.group(1)
                b = re.sub(r'(<solidref ref="[^"]*)cut' + c, r'\1cut' + to[0], b); b = b.replace('<volumeref ref="volAuxDetSensitiveMINOScut' + c + '"', '<volumeref ref="volAuxDetSensitiveMINOScut' + to[0] + '"')
                txt = txt[:m.start(1)] + b + txt[m.end(1):]
    for c, L in newlen.items():
        users = {v for v, b in re.findall(r'<volume name="(volAuxDetMINOSmodule[^"]*)">(.*?)</volume>', txt, re.S) if re.search(r'<solidref ref="[^"]*cut' + c, b)}
        assert all('North' in u for u in users), (c, users)
        for n, d in (('AuxDetSensitiveMINOScut' + c, 0.), ('AuxDetMINOSmodulecut' + c + 'inner', .02), ('AuxDetMINOSmodulecut' + c, .12)):
            b = solid(n); txt = txt.replace(b, setattrs(b, z=f'{L + d:.4f}'))

    # positions, one box per tagger
    done = 0
    for tagger in re.findall(r'<volume name="(voltaggerSide[^"]*)">', txt):
        m = volume(tagger); body = m.group(1); lo, hi = [math.inf] * 3, [-math.inf] * 3; P = []; B = []
        for pv in re.findall(r'<physvol>.*?</physvol>', body, re.S):
            ref = re.search(r'<volumeref ref=' + NUM, pv).group(1); r = rows[int(re.search(r'module(\d{3})', ref).group(1))]; pos = re.search(r'<position[^>]*/>', pv).group(0); assert 'unit="cm"' in pos
            p = add(xyz(pos), [float(r[k]) for k in ('dx', 'dy', 'dz')]); rot = re.search(r'<rotation[^>]*/>', pv); a = xyz(rot.group(0)) if rot else [0.] * 3; assert all(abs(x / 90 - round(x / 90)) < 1e-9 for x in a)
            h = [x / 2 for x in xyz(solid(re.search(r'<solidref ref=' + NUM, volume(ref).group(1)).group(1)))]; R = EYE
            R = mm(mm(Rx(math.radians(-a[0])), Ry(math.radians(-a[1]))), Rz(math.radians(-a[2])))
            e = mv(absm(R), h); lo = [min(l, x - y - PAD) for l, x, y in zip(lo, p, e)]; hi = [max(u, x + y + PAD) for u, x, y in zip(hi, p, e)]; P.append((pv, pos, p)); B.append((sub(p, e), add(p, e))); done += 1
        c, size = [(u + l) / 2 for u, l in zip(hi, lo)], sub(hi, lo)
        for pv, pos, p in P: q = sub(p, c); body = body.replace(pv, pv.replace(pos, setattrs(pos, x=f'{q[0]:.6f}', y=f'{q[1]:.6f}', z=f'{q[2]:.6f}')))
        s = tagger[3:] + 'box'; old = re.search(r'<solidref ref=' + NUM, body).group(1); body = body.replace(f'<solidref ref="{old}"/>', f'<solidref ref="{s}"/>'); txt = txt[:m.start(1)] + body + txt[m.end(1):]
        sh = volume('volCRTShell'); pm = re.search(r'<physvol>\s*<volumeref ref="' + tagger + r'"/>.*?</physvol>', sh.group(1), re.S); assert '<rotation' not in pm.group(0); pos = re.search(r'<position[^>]*/>', pm.group(0)).group(0); q = add(xyz(pos), c)
        txt = txt[:sh.start(1) + pm.start()] + pm.group(0).replace(pos, setattrs(pos, x=f'{q[0]:.6f}', y=f'{q[1]:.6f}', z=f'{q[2]:.6f}')) + txt[sh.start(1) + pm.end():]
        new = f'\n\t\t<box name="{s}" lunit="cm" x="{size[0]:.4f}" y="{size[1]:.4f}" z="{size[2]:.4f}"/>'
        top = max(b[1][1] for b in B); zt = min(b[0][2] for b in B if b[1][1] > top - 5) - PAD; yt = max(b[1][1] for b in B if b[0][2] < zt - 1) + PAD if zt > lo[2] + 10 else None
        if yt is not None:      # staggered top row: cut the empty corner
            d = [size[0] + 2, hi[1] - yt + 2, zt - lo[2] + 2]; q = [0, yt + d[1] / 2 - c[1], zt - d[2] / 2 - c[2]]
            new = new.replace(f'"{s}"', f'"{s}external"') + f'\n\t\t<box name="{s}internal" lunit="cm" x="{d[0]:.4f}" y="{d[1]:.4f}" z="{d[2]:.4f}"/>\n\t\t<subtraction name="{s}">\n\t\t\t<first ref="{s}external"/>\n\t\t\t<second ref="{s}internal"/>\n\t\t\t<position name="{s}subpos" unit="cm" x="0" y="{q[1]:.4f}" z="{q[2]:.4f}"/>\n\t\t</subtraction>'
        k = txt.rindex('</solids>'); k = len(txt[:k].rstrip()); txt = txt[:k] + new + txt[k:]
    assert done == len(rows), (done, len(rows)); print(f'Side CRT: {done} modules moved')
    return txt


def apply_alignment(txt, tables, grow=0.):
    """aligned GDML text"""
    rows = [r for t in tables for r in csv.DictReader(open(t))]
    assert {r["subsystem"] for r in rows} <= {"top", "side"}
    top = [r for r in rows if r["subsystem"] == "top"]
    side = {int(r["module"]): r for r in rows if r["subsystem"] == "side"}
    assert not any(r["axis"] for r in side.values()), "Side modules cannot be rotated"
    if top: txt = apply_top(txt, top, grow)
    if side: txt = apply_side(txt, side)
    return txt


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input"); ap.add_argument("output"); ap.add_argument("tables", nargs="+")
    ap.add_argument("--grow", type=float, default=0., help="growth in y of the CRT shell and detector enclosure [cm]")
    a = ap.parse_args()
    txt = apply_alignment(open(a.input).read(), a.tables, a.grow)
    open(a.output, "w").write(txt)
    print("->", a.output)


if __name__ == "__main__":
    main()
