"""3D 建模（.stl .obj .glb .3mf）轉接器：固定角度渲染圖與尺寸數據。純 CPU、不開視窗。"""
import json
import math
import struct
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image as PILImage, ImageDraw, ImageFont

from . import Adapter, Content, Image, Section

MAX_FILE = 150 * 1024 * 1024
MAX_UNZIPPED = 400 * 1024 * 1024
MAX_FACES = 2_000_000
RENDER_FACES = 250_000      # 超過就先簡化再畫
TIME_LIMIT = 20
MAX_PARTS_CHECKED = 300     # 零件更多就不檢查接觸與懸空
TOUCH_RATIO = 0.005         # 間隙在模型最長邊的 0.5% 以內就當作有碰到
VIEW_W, VIEW_H, SS = 640, 520, 2
HEADER = 40
BG = (251, 241, 222)
INK = (30, 41, 59)

BROKEN = "3D 檔打不開，可能損壞或格式不對"
TOO_BIG = "模型太大（超過 %d 個三角面或檔案太大），沒有讀" % MAX_FACES


class _Bad(Exception):
    pass


# ---------- 讀檔：每種格式回傳 (頂點 Nx3, 三角面 Mx3, 物件名稱, 資訊) ----------

def _check(n_faces):
    if n_faces > MAX_FACES:
        raise _Bad(TOO_BIG)


def _load_stl(path: Path):
    data = path.read_bytes()
    n = struct.unpack_from("<I", data, 80)[0] if len(data) >= 84 else -1
    binary = n >= 0 and (84 + 50 * n == len(data) or (not data[:5].lower() == b"solid" and 84 + 50 * n <= len(data)))
    if binary:
        _check(n)
        rec = np.frombuffer(data, dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]),
                            count=n, offset=84)
        v = rec["v"].reshape(-1, 3).astype(np.float64)
        names = []
    else:
        pts, names = [], []
        for line in data.decode("utf-8", "replace").splitlines():
            parts = line.split()
            if not parts:
                continue
            word = parts[0].lower()
            if word == "vertex":
                pts.append((float(parts[1]), float(parts[2]), float(parts[3])))
                _check(len(pts) // 3)
            elif word == "solid" and len(parts) > 1:
                names.append(" ".join(parts[1:]))
        v = np.array(pts[:len(pts) // 3 * 3], np.float64).reshape(-1, 3)
    f = np.arange(len(v)).reshape(-1, 3)
    return v, f, names, {"unit": None, "up": "z"}


def _load_obj(path: Path):
    verts, faces, names, blender = [], [], [], False
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("v "):
                p = line.split()
                verts.append((float(p[1]), float(p[2]), float(p[3])))
                if len(verts) > MAX_FACES * 2:
                    raise _Bad(TOO_BIG)
            elif line.startswith("f "):
                idx = [int(t.split("/")[0]) for t in line.split()[1:]]
                idx = [i - 1 if i > 0 else len(verts) + i for i in idx]
                faces += [(idx[0], idx[k], idx[k + 1]) for k in range(1, len(idx) - 1)]
                _check(len(faces))
            elif line.startswith(("o ", "g ")):
                name = line[2:].strip()
                if name and name not in names:
                    names.append(name)
            elif line.startswith("#") and "blender" in line.lower():
                blender = True
    v = np.array(verts, np.float64).reshape(-1, 3)
    f = np.array(faces, np.int64).reshape(-1, 3)
    if len(f) and (f.min() < 0 or f.max() >= len(v)):
        raise _Bad(BROKEN)
    # OBJ 沒規定哪邊朝上：Blender 匯出是 Y 朝上，Tinkercad 等列印軟體是 Z 朝上
    return v, f, names, {"unit": None, "up": "y" if blender else "z", "up_guess": True}


def _node_matrix(node):
    if "matrix" in node:
        return np.array(node["matrix"], np.float64).reshape(4, 4).T
    m = np.eye(4)
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    m[:3, :3] = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                 [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                 [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    m[:3, :3] *= np.array(node.get("scale", (1, 1, 1)), np.float64)
    m[:3, 3] = node.get("translation", (0, 0, 0))
    return m


def _load_glb(path: Path):
    data = path.read_bytes()
    if data[:4] != b"glTF":
        raise _Bad(BROKEN)
    pos, gltf, blob = 12, None, b""
    while pos + 8 <= len(data):
        length, kind = struct.unpack_from("<I4s", data, pos)
        chunk = data[pos + 8:pos + 8 + length]
        if kind == b"JSON":
            gltf = json.loads(chunk)
        elif kind == b"BIN\x00":
            blob = chunk
        pos += 8 + length
    if gltf is None:
        raise _Bad(BROKEN)
    if "KHR_draco_mesh_compression" in gltf.get("extensionsRequired", []) \
            or "EXT_meshopt_compression" in gltf.get("extensionsRequired", []):
        raise _Bad("這個 GLB 用了壓縮格式，讀不到。請匯出時關掉壓縮，或改存 STL")
    dtypes = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}

    def accessor(i, width):
        a = gltf["accessors"][i]
        view = gltf["bufferViews"][a["bufferView"]]
        dt = np.dtype(dtypes[a["componentType"]])
        count, size = a["count"], dt.itemsize * width
        stride = view.get("byteStride") or size
        start = view.get("byteOffset", 0) + a.get("byteOffset", 0)
        if count > MAX_FACES * 3 or (count and start + stride * (count - 1) + size > len(blob)):
            raise _Bad(BROKEN)
        raw = np.frombuffer(blob, np.uint8)
        rows = raw[(start + stride * np.arange(count))[:, None] + np.arange(size)]
        return np.frombuffer(rows.tobytes(), dt).reshape(count, width)

    nodes = gltf.get("nodes", [])
    scenes = gltf.get("scenes")
    if scenes:
        roots = scenes[gltf.get("scene", 0)].get("nodes", [])
    else:
        children = {c for n in nodes for c in n.get("children", [])}
        roots = [i for i in range(len(nodes)) if i not in children]
    verts, faces, names, total = [], [], [], 0
    todo = [(i, np.eye(4), 0) for i in roots]
    visited = 0
    while todo:
        i, parent, depth = todo.pop(0)
        visited += 1
        if depth > 50 or visited > 20000:
            raise _Bad(BROKEN)
        node = nodes[i]
        m = parent @ _node_matrix(node)
        todo += [(c, m, depth + 1) for c in node.get("children", [])]
        if "mesh" not in node:
            continue
        mesh = gltf["meshes"][node["mesh"]]
        name = node.get("name") or mesh.get("name")
        if name and name not in names:
            names.append(name)
        for prim in mesh.get("primitives", []):
            mode = prim.get("mode", 4)
            if mode not in (4, 5, 6) or "POSITION" not in prim.get("attributes", {}):
                continue
            p = accessor(prim["attributes"]["POSITION"], 3).astype(np.float64)
            idx = accessor(prim["indices"], 1).ravel().astype(np.int64) if "indices" in prim else np.arange(len(p))
            if len(idx) and idx.max() >= len(p):
                raise _Bad(BROKEN)
            if mode == 4:
                tri = idx[:len(idx) // 3 * 3].reshape(-1, 3)
            elif mode == 5:
                tri = np.stack([idx[:-2], idx[1:-1], idx[2:]], 1)
                tri[1::2] = tri[1::2][:, [1, 0, 2]]
            else:
                tri = np.stack([np.full(max(len(idx) - 2, 0), idx[0]), idx[1:-1], idx[2:]], 1)
            if np.linalg.det(m[:3, :3]) < 0:
                tri = tri[:, [0, 2, 1]]
            faces.append(tri + total)
            verts.append(p @ m[:3, :3].T + m[:3, 3])
            total += len(p)
            _check(sum(len(x) for x in faces))
    v = np.concatenate(verts) if verts else np.zeros((0, 3))
    f = np.concatenate(faces) if faces else np.zeros((0, 3), np.int64)
    return v, f, names, {"unit": "m", "up": "y"}


UNITS = {"micron": 0.001, "millimeter": 1.0, "centimeter": 10.0, "inch": 25.4, "foot": 304.8, "meter": 1000.0}


def _matrix_3mf(text):
    m = np.eye(4)
    if text:
        a = [float(x) for x in text.split()]
        m[:3, :3] = np.array(a[:9]).reshape(3, 3).T
        m[:3, 3] = a[9:12]
    return m


def _tag(el):
    return el.tag.rsplit("}", 1)[-1]


def _attr(el, name):
    for k, v in el.attrib.items():
        if k == name or k.endswith("}" + name):
            return v
    return None


def _load_3mf(path: Path):
    with zipfile.ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED or len(z.infolist()) > 2000:
            raise _Bad(TOO_BIG)
        files = {i.filename.lower(): i.filename for i in z.infolist()}
        parsed = {}

        def model(name):
            key = name.lstrip("/").lower()
            if key not in parsed:
                root = ET.fromstring(z.read(files[key]))
                objects, items = {}, []
                for el in root.iter():
                    if _tag(el) == "object":
                        objects[el.get("id")] = el
                    elif _tag(el) == "item":
                        items.append(el)
                parsed[key] = (root.get("unit", "millimeter"), objects, items)
            return parsed[key]

        main = "3d/3dmodel.model"
        if main not in files:
            found = sorted(k for k in files if k.endswith(".model"))
            if not found:
                raise _Bad(BROKEN)
            main = found[0]
        unit, objects, items = model(main)
        verts, faces, names = [], [], []
        total, visited = 0, 0
        cache = {}

        def mesh_of(el):
            if el not in cache:
                v, f = [], []
                for child in el.iter():
                    t = _tag(child)
                    if t == "vertex":
                        v.append((float(child.get("x")), float(child.get("y")), float(child.get("z"))))
                    elif t == "triangle":
                        f.append((int(child.get("v1")), int(child.get("v2")), int(child.get("v3"))))
                    if len(f) > MAX_FACES:
                        raise _Bad(TOO_BIG)
                v = np.array(v, np.float64).reshape(-1, 3)
                f = np.array(f, np.int64).reshape(-1, 3)
                if len(f) and (f.min() < 0 or f.max() >= len(v)):
                    raise _Bad(BROKEN)
                cache[el] = (v, f)
            return cache[el]

        def add(file, oid, m, depth):
            nonlocal total, visited
            visited += 1
            if depth > 30 or visited > 5000:
                raise _Bad(BROKEN)
            el = model(file)[1].get(oid)
            if el is None:
                raise _Bad(BROKEN)
            name = el.get("name")
            if name and name not in names:
                names.append(name)
            comps = [c for c in el.iter() if _tag(c) == "component"]
            if comps:
                for c in comps:
                    add(_attr(c, "path") or file, c.get("objectid"), m @ _matrix_3mf(c.get("transform")), depth + 1)
                return
            v, f = mesh_of(el)
            if np.linalg.det(m[:3, :3]) < 0:
                f = f[:, [0, 2, 1]]
            faces.append(f + total)
            verts.append(v @ m[:3, :3].T + m[:3, 3])
            total += len(v)
            _check(sum(len(x) for x in faces))

        if items:
            for it in items:
                add(_attr(it, "path") or main, it.get("objectid"), _matrix_3mf(it.get("transform")), 0)
        else:
            for oid in objects:
                add(main, oid, np.eye(4), 0)
    v = np.concatenate(verts) if verts else np.zeros((0, 3))
    f = np.concatenate(faces) if faces else np.zeros((0, 3), np.int64)
    return v * UNITS.get(unit, 1.0), f, names, {"unit": "mm", "up": "z"}


LOADERS = {".stl": _load_stl, ".obj": _load_obj, ".glb": _load_glb, ".3mf": _load_3mf}


# ---------- 分析 ----------

def _weld(v, f):
    """把同一個位置的頂點合併（STL 每個三角形各自存一份），順便丟掉壞面。"""
    f = f[np.isfinite(v[f]).all(axis=(1, 2))]
    if not len(f):
        raise _Bad("檔案裡沒有任何可以看的立體（沒有三角面）")
    used, f = np.unique(f, return_inverse=True)
    v = v[used]
    f = f.reshape(-1, 3)
    size = float(np.ptp(v, axis=0).max())
    if not size > 0 or size > 1e9:
        raise _Bad("模型的尺寸不正常")
    keys = np.round((v - v.min(0)) / (size * 1e-6)).astype(np.int64)
    _, first, inverse = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    f = inverse.ravel()[f]
    f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
    if not len(f):
        raise _Bad("檔案裡沒有任何可以看的立體（沒有三角面）")
    return v[first], f


def _labels(n, edges):
    """連通元件：每個頂點拿到所在零件裡最小的頂點編號。"""
    lab = np.arange(n)
    while True:
        a, b = lab[edges[:, 0]], lab[edges[:, 1]]
        if (a == b).all():
            return lab
        low = np.minimum(a, b)
        np.minimum.at(lab, a, low)
        np.minimum.at(lab, b, low)
        while True:
            nxt = lab[lab]
            if (nxt == lab).all():
                break
            lab = nxt


def _triangles_touch(a, b, tol):
    """分離軸檢查：a、b 是 Nx3x3 的三角形配對，回傳哪幾對相交或距離在 tol 以內。"""
    ea, eb = np.roll(a, -1, 1) - a, np.roll(b, -1, 1) - b
    na, nb = np.cross(ea[:, 0], ea[:, 1]), np.cross(eb[:, 0], eb[:, 1])
    axes = [na, nb] + [np.cross(ea[:, i], eb[:, j]) for i in range(3) for j in range(3)]
    axes += [np.cross(na, ea[:, i]) for i in range(3)] + [np.cross(nb, eb[:, i]) for i in range(3)]
    axes = np.stack(axes, 1)
    length = np.linalg.norm(axes, axis=2, keepdims=True)
    axes = np.divide(axes, length, out=np.zeros_like(axes), where=length > 1e-12)
    pa, pb = np.einsum("nkj,nij->nki", axes, a), np.einsum("nkj,nij->nki", axes, b)
    apart = (pa.min(2) > pb.max(2) + tol) | (pb.min(2) > pa.max(2) + tol)
    return ~apart.any(1)


def _inside(point, tri):
    """點在不在這個殼裡面：往一個歪斜的方向射線，穿過奇數次就是在裡面。"""
    d = np.array((0.5377, 0.3119, 0.7833))
    e1, e2 = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    h = np.cross(d, e2)
    det = np.einsum("ij,ij->i", e1, h)
    ok = np.abs(det) > 1e-12
    e1, e2, h, det = e1[ok], e2[ok], h[ok], det[ok]
    rel = point - tri[ok, 0]
    u = np.einsum("ij,ij->i", rel, h) / det
    q = np.cross(rel, e1)
    w = q @ d / det
    t = np.einsum("ij,ij->i", e2, q) / det
    return bool(((u >= 0) & (w >= 0) & (u + w <= 1) & (t > 0)).sum() % 2)


def _parts_touch(a, b, tol, deadline):
    """兩個零件（各是 Nx3x3）有沒有碰到。算不完就當作有碰到，寧可不提醒也不誤報。"""
    alo, ahi, blo, bhi = a.min(1), a.max(1), b.min(1), b.max(1)
    lo, hi = np.maximum(alo.min(0), blo.min(0)) - tol, np.minimum(ahi.max(0), bhi.max(0)) + tol
    if (lo > hi).any():
        return False
    full_a, full_b = a, b
    a = a[((alo <= hi) & (ahi >= lo)).all(1)]
    b = b[((blo <= hi) & (bhi >= lo)).all(1)]
    if not len(a) or not len(b):
        return _inside(full_a[0, 0], full_b) or _inside(full_b[0, 0], full_a)
    if len(a) * len(b) > 20_000_000:
        return True
    blo, bhi = b.min(1), b.max(1)
    step = max(1, 500_000 // len(b))
    for s in range(0, len(a), step):
        if time.monotonic() > deadline:
            return True
        part = a[s:s + step]
        near = ((part.min(1)[:, None] <= bhi + tol) & (part.max(1)[:, None] >= blo - tol)).all(2)
        i, j = np.nonzero(near)
        for k in range(0, len(i), 50_000):
            if _triangles_touch(part[i[k:k + 50_000]], b[j[k:k + 50_000]], tol).any():
                return True
    # 表面沒碰到，但整個藏在另一個裡面也算連著
    return _inside(full_a[0, 0], full_b) or _inside(full_b[0, 0], full_a)


def _contacts(v, tri, face_part, lo, hi, deadline):
    """依外形估算哪些零件碰在一起。回傳 (和主體沒碰到的零件數, 懸空零件數)。
    主體＝外框最大的那一群；懸空＝沒碰到底面（整個模型最低處）、也沒碰到任何別的零件。"""
    n = len(lo)
    tol = float(np.ptp(v, axis=0).max()) * TOUCH_RATIO
    group = list(range(n))

    def find(i):
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i

    meshes = [tri[face_part == i] for i in range(n)]
    for i in range(n):
        for j in np.flatnonzero(((lo <= hi[i] + tol) & (hi >= lo[i] - tol)).all(1)):
            if j > i and find(i) != find(j) and _parts_touch(meshes[i], meshes[j], tol, deadline):
                group[find(j)] = find(i)
    roots = np.array([find(i) for i in range(n)])
    ids, counts = np.unique(roots, return_counts=True)
    size = [np.prod(hi[roots == r].max(0) - lo[roots == r].min(0)) for r in ids]
    loose = n - int(counts[int(np.argmax(size))])
    floor = lo[:, 2].min()
    floating = sum(int(c) == 1 and lo[r, 2] > floor + tol for r, c in zip(ids, counts)) if n > 1 else 0
    return loose, int(floating)


def _analyse(v, f, deadline):
    edges = np.sort(np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), axis=1)
    _, counts = np.unique(edges[:, 0] * len(v) + edges[:, 1], return_counts=True)
    lab = _labels(len(v), edges)
    face_part = lab[f[:, 0]]
    ids, face_part = np.unique(face_part, return_inverse=True)
    face_part = face_part.ravel()
    parts = []
    tri = v[f]
    lo = np.full((len(ids), 3), np.inf)
    hi = np.full((len(ids), 3), -np.inf)
    np.minimum.at(lo, face_part, tri.min(axis=1))
    np.maximum.at(hi, face_part, tri.max(axis=1))
    sizes = hi - lo
    for i in np.argsort(-sizes.prod(axis=1))[:10]:
        parts.append(sizes[i])
    closed = bool((counts == 2).all())
    volume = None
    if closed:
        t = tri - v.mean(0)
        volume = abs(float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum()) / 6)
    loose, floating = _contacts(v, tri, face_part, lo, hi, deadline) if len(ids) <= MAX_PARTS_CHECKED else (None, 0)
    return {"loose": loose, "floating": floating, "closed": closed, "open_edges": int((counts == 1).sum()), "odd_edges": int((counts > 2).sum()),
            "parts": len(ids), "part_sizes": parts, "volume": volume}


def _simplify(v, f, deadline):
    """頂點分群：格子越粗面越少。只給畫圖用。"""
    cells = 400
    lo, size = v.min(0), float(np.ptp(v, axis=0).max())
    while len(f) > RENDER_FACES and cells > 20 and time.monotonic() < deadline:
        keys = np.floor((v - lo) / (size / cells)).astype(np.int64)
        _, inverse, counts = np.unique(keys, axis=0, return_inverse=True, return_counts=True)
        inverse = inverse.ravel()
        nv = np.zeros((len(counts), 3))
        np.add.at(nv, inverse, v)
        nv /= counts[:, None]
        nf = inverse[f]
        nf = nf[(nf[:, 0] != nf[:, 1]) & (nf[:, 1] != nf[:, 2]) & (nf[:, 0] != nf[:, 2])]
        v, f = nv, nf
        cells = int(cells * 0.7)
    return v, f


# ---------- 畫圖 ----------

def _raster(pts, depth, w, h, deadline):
    """pts: Mx3x2 螢幕座標；depth: Mx3（越小越近）。回傳每個像素的三角面編號（-1=背景）與深度。"""
    zbuf = np.full(w * h, np.inf)
    ids = np.full(w * h, -1, np.int64)
    lo = np.clip(np.ceil(pts.min(1) - 0.5).astype(np.int64), 0, [w - 1, h - 1])
    hi = np.clip(np.floor(pts.max(1) - 0.5).astype(np.int64), 0, [w - 1, h - 1])
    span = hi - lo + 1
    a, b, c = pts[:, 0], pts[:, 1], pts[:, 2]
    area = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    live = np.flatnonzero((np.abs(area) > 1e-9) & (span > 0).all(1))
    if not len(live):
        return ids, zbuf
    # 小三角形依大小分批一起算；大的照自己的外框逐個算，才不會多掃一大片
    large = span[live].prod(axis=1) > 4096
    bucket = np.ceil(np.log2(span[live])).astype(np.int64)
    key = np.where(large, -1 - np.arange(len(live)), bucket[:, 0] * 32 + bucket[:, 1])
    order = np.argsort(key, kind="stable")
    keys, starts = np.unique(key[order], return_index=True)
    for k, group in zip(keys, np.split(live[order], starts[1:])):
        if k < 0:
            bw, bh = (int(n) for n in span[group[0]])
        else:
            bw, bh = 1 << int(k // 32), 1 << int(k % 32)
        step = max(1, 1_500_000 // (bw * bh))
        ox, oy = np.tile(np.arange(bw), bh), np.repeat(np.arange(bh), bw)
        for s in range(0, len(group), step):
            if time.monotonic() > deadline:
                raise TimeoutError
            t = group[s:s + step]
            x = lo[t, 0, None] + ox
            y = lo[t, 1, None] + oy
            px, py = x + 0.5, y + 0.5
            ax, ay = a[t, 0, None], a[t, 1, None]
            d1x, d1y = b[t, 0, None] - ax, b[t, 1, None] - ay
            d2x, d2y = c[t, 0, None] - ax, c[t, 1, None] - ay
            u = ((px - ax) * d2y - (py - ay) * d2x) / area[t, None]
            vv = (d1x * (py - ay) - d1y * (px - ax)) / area[t, None]
            inside = (u >= -1e-7) & (vv >= -1e-7) & (u + vv <= 1 + 1e-7) & (x <= hi[t, 0, None]) & (y <= hi[t, 1, None])
            row, col = np.nonzero(inside)
            if not len(row):
                continue
            tri = t[row]
            uu, ww = u[row, col], vv[row, col]
            z = depth[tri, 0] * (1 - uu - ww) + depth[tri, 1] * uu + depth[tri, 2] * ww
            idx = y[row, col] * w + x[row, col]
            np.minimum.at(zbuf, idx, z)
            win = z <= zbuf[idx]
            ids[idx[win]] = tri[win]
    return ids, zbuf


def _rotation(direction):
    """direction 是「從哪裡看過去」的方向（模型座標，Z 朝上）。回傳列向量＝畫面右、畫面上、朝向觀看者。"""
    toward = np.array(direction, np.float64)
    toward /= np.linalg.norm(toward)
    up = np.array((0, 0, 1.0)) if abs(toward[2]) < 0.99 else np.array((0, 1.0, 0))
    right = np.cross(up, toward)
    right /= np.linalg.norm(right)
    return np.stack([right, np.cross(toward, right), toward])


def _render(v, f, direction, scale, closed, deadline):
    w, h = VIEW_W * SS, VIEW_H * SS
    r = _rotation(direction)
    center = (v.min(0) + v.max(0)) / 2
    cam = (v - center) @ r.T
    screen = np.stack([w / 2 + cam[:, 0] * scale, h / 2 - cam[:, 1] * scale], 1)
    ids, zbuf = _raster(screen[f], -cam[:, 2][f], w, h, deadline)
    tri = cam[f]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-30)
    back = n[:, 2] < 0
    n[back] *= -1
    light = np.array((-0.45, 0.65, 0.62))
    light /= np.linalg.norm(light)
    lam = np.clip(n @ light, 0, 1)
    fill = np.clip(n @ np.array((0.8, 0.0, 0.6)), 0, 1)     # 右邊補光，背光面才不會黑成一片
    shade = 0.56 + 0.44 * lam + 0.14 * fill
    base = np.array((88, 150, 205), np.float64)
    color = np.clip(base * shade[:, None], 0, 255)
    if not closed:   # 有破洞時，看得到內側的地方用橘紅色
        color[back] = np.clip(np.array((214, 110, 80)) * shade[back, None], 0, 255)
    img = np.empty((h, w, 3), np.uint8)
    img[:] = BG
    hit = ids >= 0
    flat = img.reshape(-1, 3)
    flat[hit] = color[ids[hit]].astype(np.uint8)
    # 邊線：輪廓、深度落差、面的轉折超過約 30 度
    idmap = ids.reshape(h, w)
    normals = np.zeros((h, w, 3))
    normals.reshape(-1, 3)[hit] = n[ids[hit]]
    z = np.where(hit, zbuf, 0).reshape(h, w)
    edge = np.zeros((h, w), bool)
    jump = max(float(np.ptp(cam[:, 2])), float(np.ptp(cam[:, 0]))) * 0.012
    for axis in (0, 1):
        a = [slice(None)] * 2
        b = [slice(None)] * 2
        a[axis], b[axis] = slice(None, -1), slice(1, None)
        a, b = tuple(a), tuple(b)
        ha, hb = idmap[a] >= 0, idmap[b] >= 0
        crease = np.einsum("ijk,ijk->ij", normals[a], normals[b]) < 0.87
        e = (ha != hb) | (ha & hb & (crease | (np.abs(z[a] - z[b]) > jump)))
        edge[a] |= e
    thick = edge.copy()
    thick[1:] |= edge[:-1]
    thick[:, 1:] |= edge[:, :-1]
    img[thick] = (25, 45, 70)
    return PILImage.fromarray(img).resize((VIEW_W, VIEW_H), PILImage.LANCZOS)


def _font(size):
    for name in ("msjh.ttc", "mingliu.ttc", "arial.ttf"):
        try:
            return ImageFont.truetype("C:/Windows/Fonts/" + name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _num(x):
    return "%.1f" % x if x < 1000 else "%.0f" % x


def _views(v, f, dims, unit, closed, out, prefix, label_prefix, deadline):
    X, Y, Z = (_num(d) for d in dims)
    views = [
        ("正面", (0, -1, 0), "長 %s × 高 %s" % (X, Z)),
        ("右面", (1, 0, 0), "寬 %s × 高 %s" % (Y, Z)),
        ("上面", (0, 0, 1), "長 %s × 寬 %s" % (X, Y)),
        ("後面", (0, 1, 0), "長 %s × 高 %s" % (X, Z)),
        ("斜角（右前上方）", (1, -1, 0.8), "長 %s × 寬 %s × 高 %s" % (X, Y, Z)),
        ("斜角（左後上方）", (-1, 1, 0.8), "長 %s × 寬 %s × 高 %s" % (X, Y, Z)),
    ]
    # 六張用同一個比例，大小才能互相比較
    half = (v - (v.min(0) + v.max(0)) / 2)
    ext = np.zeros(2)
    for _, d, _ in views:
        p = half @ _rotation(d)[:2].T
        ext = np.maximum(ext, np.abs(p).max(0))
    scale = min((VIEW_W * SS / 2 - 24) / max(ext[0], 1e-12), (VIEW_H * SS / 2 - 24) / max(ext[1], 1e-12))
    images, missing = [], []
    for i, (name, d, size) in enumerate(views, 1):
        title = "%s　%s %s" % (name, size, unit)
        try:
            body = _render(v, f, d, scale, closed, deadline)
        except TimeoutError:
            missing.append(name)
            continue
        card = PILImage.new("RGB", (VIEW_W, VIEW_H + HEADER), BG)
        card.paste(body, (0, HEADER))
        draw = ImageDraw.Draw(card)
        draw.text((14, 8), title, fill=INK, font=_font(21))
        draw.rectangle([0, 0, VIEW_W - 1, VIEW_H + HEADER - 1], outline=(214, 199, 170))
        path = out / ("%sview%d.png" % (prefix, i))
        card.save(path)
        images.append(Image(path, label=label_prefix + title))
    return images, missing


# ---------- read ----------

ADAPTER_METRICS = {
    "length": "長（左右，公釐）", "width": "寬（前後，公釐）", "height": "高（上下，公釐）",
    "volume": "體積（立方公釐，沒有破洞才量得到）", "faces": "三角面數", "parts": "零件數",
    "closed": "沒有破洞（每個零件都封閉）", "floating": "懸空的零件數",
}


def _read_one(path: Path, out: Path, index: int, many: bool, deadline: float):
    loader = LOADERS.get(path.suffix.lower())
    if loader is None:
        raise _Bad("不支援的 3D 格式，請存成 STL、OBJ、GLB 或 3MF")
    if not path.is_file() or path.stat().st_size > MAX_FILE:
        raise _Bad(TOO_BIG if path.is_file() else BROKEN)
    try:
        v, f, names, info = loader(path)
    except _Bad:
        raise
    except Exception:  # noqa: BLE001  壞檔的例外種類很多，訊息可能含路徑
        raise _Bad(BROKEN) from None
    v, f = _weld(v, f)
    problems = []
    if info["up"] == "y":
        v = np.stack([v[:, 0], -v[:, 2], v[:, 1]], 1)
    unit = "公釐"
    if info["unit"] == "m":
        if np.ptp(v, axis=0).max() <= 10:
            v = v * 1000
        else:
            problems.append("GLB 的單位應該是公尺，但數字大得不合理，這裡照公釐看")
    elif info["unit"] is None:
        unit = "（單位不明）"
        problems.append("這個格式沒有記單位，尺寸是檔案裡的數字（3D 列印通常是公釐）")
    if info.get("up_guess"):
        problems.append("OBJ 沒有記哪一邊朝上，視圖如果是躺著的，以斜角圖判斷形狀")
    a = _analyse(v, f, deadline - TIME_LIMIT / 2)
    if a["parts"] > MAX_PARTS_CHECKED:
        problems.append("零件太多，沒有檢查有沒有碰在一起、有沒有懸空")
    dims = np.ptp(v, axis=0)
    if not a["closed"]:
        problems.append("模型沒有完全封閉（有破洞或重疊的面），體積量不到；圖上橘紅色是看到內側的地方")
    elif a["parts"] > 1:
        problems.append("由 %d 個零件組成，彼此重疊的地方體積會重複計算" % a["parts"])
    label = "模型%d " % index if many else ""
    lines = ["長（左右） %s、寬（前後） %s、高（上下） %s %s" % (*(_num(d) for d in dims), unit),
             "三角面 %d 個，零件 %d 個" % (len(f), a["parts"]),
             "每個零件都封閉（沒有破洞）" if a["closed"] else
             "沒有封閉（破洞邊 %d 條，重疊邊 %d 條）" % (a["open_edges"], a["odd_edges"])]
    if a["parts"] > 1:
        if a["loose"] is None:
            lines.append("由 %d 個零件組成" % a["parts"])
        elif a["loose"]:
            lines.append("由 %d 個零件組成，有 %d 個零件和其他部分沒有碰到" % (a["parts"], a["loose"]))
        else:
            lines.append("由 %d 個零件組成，都貼在一起" % a["parts"])
    if a["floating"]:
        lines.append("有零件懸空（%d 個沒碰到底面，也沒碰到別的零件）" % a["floating"])
    if a["volume"] is not None:
        lines.append("體積約 %s 立方%s" % (_num(a["volume"]), unit))
    if a["parts"] > 1:
        lines += ["零件 %d：%s × %s × %s" % (i, *(_num(d) for d in s)) for i, s in enumerate(a["part_sizes"], 1)]
    if names:
        lines.append("檔案裡的物件名稱：" + "、".join(str(n)[:50] for n in names[:30]))
    metrics = {"length": round(float(dims[0]), 2), "width": round(float(dims[1]), 2),
               "height": round(float(dims[2]), 2),
               "volume": None if a["volume"] is None else round(a["volume"], 1),
               "faces": int(len(f)), "parts": int(a["parts"]), "closed": a["closed"], "floating": int(a["floating"])}
    rv, rf = v, f
    if len(f) > RENDER_FACES:
        rv, rf = _simplify(v, f, deadline)
        problems.append("面數很多，圖片是簡化後畫的")
    images, missing = _views(rv, rf, dims, unit, a["closed"], out, "m%d_" % index, label, deadline)
    if missing:
        problems.append("時間不夠，這幾個角度沒有畫：" + "、".join(missing))
    return Section(at=label + "模型資料", text="\n".join(lines)), images, metrics, problems


def read(paths, ctx):
    out = Path(ctx.tmp)
    out.mkdir(parents=True, exist_ok=True)
    paths = [Path(p) for p in paths]
    sections, images, problems, results = [], [], [], []
    limit = min(ctx.timeout, TIME_LIMIT)
    for i, path in enumerate(paths, 1):
        try:
            section, im, m, p = _read_one(path, out, i, len(paths) > 1, time.monotonic() + limit)
        except _Bad as e:
            problems.append(str(e))
            continue
        except Exception:  # noqa: BLE001
            problems.append(BROKEN)
            continue
        sections.append(section)
        images += im
        results.append(m)
        problems += p
    metrics = {}
    if results:
        for key in ("length", "width", "height"):
            metrics[key] = max(r[key] for r in results)
        for key in ("faces", "parts", "floating"):
            metrics[key] = sum(r[key] for r in results)
        metrics["closed"] = all(r["closed"] for r in results)
        metrics["volume"] = None if any(r["volume"] is None for r in results) else \
            round(sum(r["volume"] for r in results), 1)
    return Content(sections=sections, images=images, metrics=metrics, problems=list(dict.fromkeys(problems)))


ADAPTER = Adapter(
    id="model3d",
    name="3D 建模",
    extensions=(".stl", ".obj", ".glb", ".3mf"),
    links=(),
    metrics=ADAPTER_METRICS,
    view="gallery",
    guide=(
        "段落「模型資料」是程式量到的尺寸、面數、零件數、有沒有破洞、有沒有懸空的零件。沒有破洞不代表一定印得出來；懸空只是提醒，不扣分。"
        "圖片是同一比例的正面、右面、上面、後面與兩個斜角（正投影，不是照片），顏色是程式上的，不代表學生選的顏色；"
        "橘紅色只出現在沒封閉的模型，表示從破洞看到內側。"
        "看不到內部構造，也沒有材質與顏色。「零件」是沒有合併成一塊的形狀；貼在一起的零件（常見做法）不算散掉。"
        "有沒有碰到、有沒有懸空是用外形估算的（間隙在最長邊 0.5% 以內算碰到），以圖片為準。"
    ),
    read=read,
)
