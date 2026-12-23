"""3D 建模轉接器。模型全部現場造。"""
import json
import struct
import time
import zipfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image as PILImage

from assessor import adapters
from assessor.adapters import model3d

# ---------- 造模型（Z 朝上，公釐） ----------

QUADS = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]


def box(x, y, z, w, d, h):
    v = np.array([(x, y, z), (x + w, y, z), (x + w, y + d, z), (x, y + d, z),
                  (x, y, z + h), (x + w, y, z + h), (x + w, y + d, z + h), (x, y + d, z + h)], float)
    f = np.array([t for a, b, c, e in QUADS for t in ((a, b, c), (a, c, e))])
    return v, f


def merge(*meshes):
    verts, faces, n = [], [], 0
    for v, f in meshes:
        verts.append(v)
        faces.append(f + n)
        n += len(v)
    return np.concatenate(verts), np.concatenate(faces)


def house():
    """房子：牆 40×30×20、屋頂高 15、右前方一根煙囪（三個分開的零件中的兩個）。"""
    walls = box(0, 0, 0, 40, 30, 20)
    rv = np.array([(0, 0, 20.5), (40, 0, 20.5), (40, 30, 20.5), (0, 30, 20.5), (0, 15, 35), (40, 15, 35)], float)
    rf = np.array([(0, 2, 1), (0, 3, 2), (0, 1, 5), (0, 5, 4), (2, 3, 4), (2, 4, 5), (1, 2, 5), (3, 0, 4)])
    return merge(walls, (rv, rf), box(30, 4, 36, 5, 5, 8))


def stl_binary(path, mesh):
    v, f = mesh
    with open(path, "wb") as fh:
        fh.write(b"\0" * 80 + struct.pack("<I", len(f)))
        for tri in f:
            fh.write(struct.pack("<12fH", 0, 0, 0, *v[tri].ravel(), 0))
    return path


def stl_ascii(path, mesh):
    v, f = mesh
    lines = ["solid cup"]
    for tri in f:
        lines += ["facet normal 0 0 0", "outer loop"] + ["vertex %g %g %g" % tuple(v[i]) for i in tri] + ["endloop", "endfacet"]
    path.write_text("\n".join(lines + ["endsolid cup"]), "utf-8")
    return path


def holed(path):
    """少掉頂面的盒子（破洞）。"""
    v, f = box(0, 0, 0, 30, 30, 20)
    return stl_ascii(path, (v, np.delete(f, [2, 3], axis=0)))


def obj(path, mesh):
    v, f = mesh
    path.write_text("o table\n" + "".join("v %g %g %g\n" % tuple(p) for p in v)
                    + "".join("f %d %d %d\n" % tuple(t + 1) for t in f), "utf-8")
    return path


def table():
    legs = [box(x, y, 0, 4, 4, 25) for x in (1, 45) for y in (1, 25)]
    return merge(box(0, 0, 25, 50, 30, 4), *legs)


def glb(path, mesh):
    """glTF 規定：公尺、Y 朝上。兩個節點共用一個網格（第二個平移）。"""
    v, f = mesh
    pos = np.stack([v[:, 0], v[:, 2], -v[:, 1]], 1).astype("<f4") / 1000
    idx = f.astype("<u2").ravel()
    blob = pos.tobytes() + idx.tobytes()
    blob += b"\0" * (-len(blob) % 4)
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0, 1]}],
           "nodes": [{"mesh": 0, "name": "block"}, {"mesh": 0, "translation": [0.03, 0, 0]}],
           "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
           "buffers": [{"byteLength": len(blob)}],
           "bufferViews": [{"buffer": 0, "byteLength": pos.nbytes},
                           {"buffer": 0, "byteOffset": pos.nbytes, "byteLength": idx.nbytes}],
           "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(pos), "type": "VEC3"},
                         {"bufferView": 1, "componentType": 5123, "count": len(idx), "type": "SCALAR"}]}
    js = json.dumps(doc).encode()
    js += b" " * (-len(js) % 4)
    total = 12 + 8 + len(js) + 8 + len(blob)
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<I4s", len(js), b"JSON") + js
                     + struct.pack("<I4s", len(blob), b"BIN\0") + blob)
    return path


def three_mf(path):
    """單位公分；一個物件被放兩次，第二個旋轉並平移。"""
    v, f = box(0, 0, 0, 2, 1, 3)
    xml = ('<?xml version="1.0" encoding="UTF-8"?><model unit="centimeter" '
           'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
           '<object id="1" name="tower" type="model"><mesh><vertices>%s</vertices><triangles>%s</triangles></mesh></object>'
           '</resources><build><item objectid="1"/><item objectid="1" transform="0 1 0 -1 0 0 0 0 1 6 0 0"/></build></model>') % (
        "".join('<vertex x="%g" y="%g" z="%g"/>' % tuple(p) for p in v),
        "".join('<triangle v1="%d" v2="%d" v3="%d"/>' % tuple(t) for t in f))
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("3D/3dmodel.model", xml)
    return path


def sphere(n=320):
    """面數很多的球（約 2n² 面）。"""
    lat = np.linspace(0, np.pi, n + 1)
    lon = np.linspace(0, 2 * np.pi, n, endpoint=False)
    v = 20 * np.stack([np.outer(np.sin(lat), np.cos(lon)), np.outer(np.sin(lat), np.sin(lon)),
                       np.outer(np.cos(lat), np.ones(n))], -1).reshape(-1, 3)
    i, j = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
    a, b = i * n + j, i * n + (j + 1) % n
    c, d = a + n, b + n
    f = np.concatenate([np.stack([a, c, d], -1).reshape(-1, 3), np.stack([a, d, b], -1).reshape(-1, 3)])
    return v, f


SAMPLES = {
    "house.stl": lambda p: stl_binary(p, house()),
    "holed.stl": holed,
    "table.obj": lambda p: obj(p, table()),
    "blocks.glb": lambda p: glb(p, box(0, 0, 0, 20, 10, 15)),
    "towers.3mf": three_mf,
    "ball.stl": lambda p: stl_binary(p, sphere()),
}


# ---------- 測試 ----------

def run(tmp_path, *paths):
    return model3d.read(list(paths), adapters.Context(tmp_path / "out"))


def make(tmp_path, name):
    return SAMPLES[name](tmp_path / name)


@pytest.mark.parametrize("name,dims,parts,closed,volume", [
    ("house.stl", (40, 30, 44), 3, True, 24000 + 40 * 30 * 14.5 / 2 + 200),
    ("table.obj", (50, 30, 29), 5, True, 6000 + 4 * 400),
    ("blocks.glb", (50, 10, 15), 2, True, 6000),
    ("towers.3mf", (60, 20, 30), 2, True, 12000),
])
def test_formats(tmp_path, name, dims, parts, closed, volume):
    c = run(tmp_path, make(tmp_path, name))
    m = c.metrics
    assert (m["length"], m["width"], m["height"]) == pytest.approx(dims, abs=0.01)
    assert m["parts"] == parts and m["closed"] is closed and m["volume"] == pytest.approx(volume, rel=1e-3)
    assert len(c.images) == 6 and all(PILImage.open(i.path).size == (640, 560) for i in c.images)
    assert c.sections[0].text.startswith("長（左右）")


def test_floating(tmp_path):
    # 房子：屋頂和牆差 0.5、煙囪浮在屋頂上方；桌子：四支腳頂到桌面，沒有懸空
    c = run(tmp_path, make(tmp_path, "house.stl"))
    assert c.metrics["floating"] == 2 and "有 2 個零件和其他部分沒有碰到" in c.sections[0].text
    assert "有零件懸空" in c.sections[0].text and "可以列印" not in c.sections[0].text
    t = run(tmp_path, make(tmp_path, "table.obj"))
    assert t.metrics["floating"] == 0 and "懸空" not in t.sections[0].text
    assert "由 5 個零件組成，都貼在一起" in t.sections[0].text and "沒有碰到" not in t.sections[0].text
    # 浮在斜面上方、外框重疊但沒碰到
    ramp = (np.array([(0, 0, 0), (20, 0, 0), (20, 0, 20), (0, 10, 0), (20, 10, 0), (20, 10, 20)], float),
            np.array([(0, 1, 2), (3, 5, 4), (0, 3, 4), (0, 4, 1), (1, 4, 5), (1, 5, 2), (0, 2, 5), (0, 5, 3)]))
    path = stl_binary(tmp_path / "ramp.stl", merge(ramp, box(2, 2, 12, 4, 4, 4)))
    assert run(tmp_path, path).metrics["floating"] == 1
    # 整個藏在大盒子裡面的小盒子不算懸空
    path = stl_binary(tmp_path / "nest.stl", merge(box(0, 0, 0, 30, 30, 30), box(10, 10, 10, 5, 5, 5)))
    assert run(tmp_path, path).metrics["floating"] == 0


def test_hole(tmp_path):
    c = run(tmp_path, make(tmp_path, "holed.stl"))
    assert c.metrics["closed"] is False and c.metrics["volume"] is None
    assert "沒有封閉" in c.sections[0].text and any("破洞" in p for p in c.problems)
    top = np.array(PILImage.open(c.images[2].path).convert("RGB")).astype(int)
    assert ((top[..., 0] - top[..., 2]) > 80).sum() > 5000    # 從上面看得到內側（橘紅）


def test_front_view_is_really_front(tmp_path):
    # 房子的煙囪在右側：正面圖右半上方有東西、左半沒有；後面圖相反
    c = run(tmp_path, make(tmp_path, "house.stl"))

    def top_rows(i):
        a = np.array(PILImage.open(c.images[i].path).convert("RGB")).astype(int)[40:]
        body = np.abs(a - np.array(model3d.BG)).sum(-1) > 60
        body[:, :2] = body[:, -2:] = False
        body[-2:] = body[:2] = False
        first = np.flatnonzero(body.any(1))[0]
        return np.flatnonzero(body[first:first + 15].any(0)).mean()
    assert top_rows(0) > 320 > top_rows(3)


def test_many_faces_is_fast(tmp_path):
    path = make(tmp_path, "ball.stl")
    start = time.monotonic()
    c = run(tmp_path, path)
    assert time.monotonic() - start < 20
    assert c.metrics["faces"] > 200000 and len(c.images) == 6 and c.metrics["closed"]


@pytest.mark.parametrize("name,content", [("a.stl", b"garbage"), ("a.glb", b"nope"), ("a.3mf", b"PKxx"),
                                          ("a.obj", b"v 0 0 0\nf 1 2 3\n"), ("e.obj", b"")])
def test_broken(tmp_path, name, content):
    (tmp_path / name).write_bytes(content)
    c = run(tmp_path, tmp_path / name)
    assert not c.images and c.problems and str(tmp_path) not in "".join(c.problems)


def test_scoring_evidence(tmp_path):
    from assessor import rubric, scoring
    r = rubric.validate(json.loads((Path(__file__).parent.parent / "rubrics" / "通用_3D建模.json").read_text("utf-8")))
    c = run(tmp_path, make(tmp_path, "house.stl"))
    package = {"metrics": c.metrics, "frames_state": "redacted",
               "text": [{"at": "s01", "text": c.sections[0].text}],
               "frames": [{"id": "f%02d" % i} for i, _ in enumerate(c.images, 1)]}
    j = {"items": [
        {"id": "shape", "checks": [{"id": "solid", "result": "yes", "evidence": [{"frame": "f05"}]},
                                   {"id": "compose", "result": "yes", "evidence": [{"quote": "零件 3 個"}]}]},
        {"id": "idea", "level": 4, "evidence": [{"frame": "f01"}, {"segment": "s01"}]}]}
    result = scoring.score(r, package, j)
    assert not result["pending"] and result["total"] == result["max"] == 100
    assert all(i["rule"]["metric"] in model3d.ADAPTER_METRICS for i in r["items"] if i["mode"] == "auto")
