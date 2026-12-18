"""3MF geometry shared by build validation and toolpath verification."""
from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np

from .slice_cache import build_items, instance_key

NS = {"c": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}
P_NS = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}"
_OBJ_ID_ATTR_RE = re.compile(rb'\bid="([^"]+)"')
_VERTEX_RE = re.compile(rb'<vertex\s+x="([^"]+)"\s+y="([^"]+)"\s+z="([^"]+)"')
_TRIANGLE_RE = re.compile(rb'<triangle\s+v1="([^"]+)"\s+v2="([^"]+)"\s+v3="([^"]+)"')


def _tr(s: str) -> np.ndarray:
    v = [float(x) for x in s.split()]
    return np.array(v).reshape(4, 3)


def _apply(M: np.ndarray, V: np.ndarray) -> np.ndarray:
    return np.einsum("ij,jk->ik", V, M[:3]) + M[3]


def _compose(inner: np.ndarray, outer: np.ndarray) -> np.ndarray:
    R = inner[:3, :3] @ outer[:3, :3]
    t = inner[3] @ outer[:3, :3] + outer[3]
    return np.vstack([R, t])


def _parse_object_model(name: str, raw: bytes, meshes: dict) -> None:
    """Fast regex + ``np.fromiter`` mesh parser for ``3D/Objects/*.model``,
    falling back to ElementTree if attributes appear in non-standard order."""
    parsed = False
    pos = 0
    while True:
        start = raw.find(b"<object", pos)
        if start < 0:
            break
        gt = raw.find(b">", start)
        if gt < 0:
            break
        end = raw.find(b"</object>", gt)
        if end < 0:
            break
        attrs = raw[start + 7:gt]
        body = raw[gt + 1:end]
        pos = end + 9
        im = _OBJ_ID_ATTR_RE.search(attrs)
        if not im:
            continue
        oid = im.group(1).decode("utf-8", errors="replace")
        vs = _VERTEX_RE.findall(body)
        if not vs:
            continue
        ts = _TRIANGLE_RE.findall(body)
        V = np.fromiter((float(c) for row in vs for c in row), dtype=np.float64,
                        count=len(vs) * 3).reshape(-1, 3)
        T = np.fromiter((int(c) for row in ts for c in row), dtype=np.int64,
                        count=len(ts) * 3).reshape(-1, 3) if ts else np.empty((0, 3), dtype=np.int64)
        meshes[("/" + name, oid)] = (V, T)
        parsed = True
    if not parsed and b"<vertex" in raw:
        root = ET.fromstring(raw)
        for obj in root.findall(".//c:object", NS):
            vs = obj.findall(".//c:vertex", NS)
            if not vs:
                continue
            V = np.array([[float(v.get("x")), float(v.get("y")), float(v.get("z"))] for v in vs])
            T = np.array([[int(t.get("v1")), int(t.get("v2")), int(t.get("v3"))]
                          for t in obj.findall(".//c:triangle", NS)])
            meshes[("/" + name, obj.get("id"))] = (V, T)


def read_project(path: Path, *, require_settings=True) -> dict:
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        meshes = {}
        sha = hashlib.sha1()
        model_3d_raw: bytes | None = None
        for name in sorted(names):
            if not name.startswith("3D/"):
                continue
            data = z.read(name)
            sha.update(data)
            if name == "3D/3dmodel.model":
                model_3d_raw = data
            elif name.startswith("3D/Objects/") and name.endswith(".model"):
                _parse_object_model(name, data, meshes)
        root = ET.fromstring(model_3d_raw if model_3d_raw is not None else z.read("3D/3dmodel.model"))
        comps = {}
        for obj in root.findall("c:resources/c:object", NS):
            cl = []
            for c in obj.findall(".//c:component", NS):
                cl.append(((c.get(P_NS + "path") or "").replace("//", "/"), c.get("objectid"),
                           _tr(c.get("transform") or "1 0 0 0 1 0 0 0 1 0 0 0")))
            comps[obj.get("id")] = cl
        items = dict(build_items(root))
        ms = ET.fromstring(z.read("Metadata/model_settings.config"))
        objmeta, subtypes, pnames = {}, {}, {}
        for o in ms.findall("object"):
            oid = o.get("id")
            objmeta[oid] = {m.get("key"): m.get("value") for m in o.findall("metadata") if m.get("key")}
            part_els = o.findall("part")
            subtypes[oid] = [p.get("subtype", "normal_part") for p in part_els]
            nm = []
            for p in part_els:
                el = p.find("metadata[@key='name']")
                nm.append(el.get("value") if el is not None else "")
            pnames[oid] = nm
        plates = []
        for pl in ms.findall("plate"):
            pid = int(pl.find("metadata[@key='plater_id']").get("value"))
            pname = pl.find("metadata[@key='plater_name']").get("value")
            objs = []
            for mi in pl.findall("model_instance"):
                key = instance_key(mi)
                oid = key[0]
                label = mi.find("metadata[@key='identify_id']")
                ident = int(label.get("value")) if label is not None else None
                st = subtypes.get(oid) or []
                nm = pnames.get(oid) or []
                parts = []
                item = items[key]
                item_tr = _tr(item.get("transform") or "1 0 0 0 1 0 0 0 1 0 0 0")
                for k, (mpath, mid, M) in enumerate(comps.get(oid, [])):
                    sub = st[k] if k < len(st) else "normal_part"
                    W = _compose(M, item_tr)
                    name = nm[k] if k < len(nm) else ""
                    parts.append({"mesh": (mpath, mid), "M": W, "subtype": sub,
                                  "name": name, "rib": name.endswith(" ceiling rib")})
                objs.append({"oid": oid, "ident": ident, "meta": objmeta.get(oid, {}), "parts": parts,
                             "printable": item.get("printable", "1").lower() not in ("0", "false")})
            plates.append({"id": pid, "name": pname, "objects": objs})
        config = "Metadata/project_settings.config"
        settings = json.loads(z.read(config)) if require_settings or config in names else {}
        has_thumbs = any(n.startswith("Metadata/plate_") and n.endswith(".png") for n in names)
    return {"path": str(path), "settings": settings, "meshes": meshes, "plates": plates,
            "thumbnails": has_thumbs, "models_sha": sha.hexdigest()}


def models_sha(path: Path) -> str:
    sha = hashlib.sha1()
    with zipfile.ZipFile(path) as z:
        for n in sorted(z.namelist()):
            if n.startswith("3D/"):
                sha.update(z.read(n))
    return sha.hexdigest()
