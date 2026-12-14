"""GLB metadata for the front end: nodes, materials, bounding boxes (via `setpiece_core info`) plus the optional
`manifest.json` that a model generator writes next to a model (parts, groups, explode_hints, interface notes)."""
import json, os, re
from . import core


def find_model(ref, base_dir=None):
    """Resolve a subject reference: absolute path, path relative to the scene file / cwd / repo root, or a bare model
    name ("m16" -> models/m16/m16.glb). Returns an absolute path or None."""
    cands = []
    if os.path.isabs(ref):
        cands.append(ref)
    else:
        for b in (base_dir, os.getcwd(), core.ROOT):
            if b:
                cands.append(os.path.join(b, ref))
        if not ref.lower().endswith(".glb"):
            cands.append(os.path.join(core.ROOT, "models", ref, ref + ".glb"))
            cands.append(os.path.join(core.ROOT, "models", ref + ".glb"))
    for c in cands:
        if os.path.isfile(c):
            return os.path.abspath(c)
    return None


def available_models():
    out = []
    mdir = os.path.join(core.ROOT, "models")
    if os.path.isdir(mdir):
        for d in sorted(os.listdir(mdir)):
            p = os.path.join(mdir, d)
            if os.path.isdir(p):
                out += [os.path.join("models", d, f) for f in sorted(os.listdir(p)) if f.endswith(".glb")]
    return out


def manifest_for(path):
    m = core.load_json(os.path.join(os.path.dirname(os.path.abspath(path)), "manifest.json"))
    return m if isinstance(m, dict) else None


def load(path):
    """-> {"file", "triangles", "bbox", "nodes": [{"name","material","triangles","bbox"}], "materials": [names], "manifest"}"""
    d = dict(core.info(path))
    nodes = [n for n in d.get("nodes", []) if n.get("bbox")]
    d["nodes"] = nodes
    mats = []
    for n in nodes:
        m = n.get("material")
        if m and m not in mats:
            mats.append(m)
    for m in d.get("materials", []) if isinstance(d.get("materials"), list) else []:
        name = m.get("name") if isinstance(m, dict) else m
        if name and name not in mats:
            mats.append(name)
    d["materials"] = mats
    d["manifest"] = manifest_for(path)
    return d


def node_groups(meta):
    """node name -> group name from the manifest parts list (empty if no manifest)."""
    g = {}
    man = meta.get("manifest") or {}
    for p in man.get("parts", []) or []:
        if isinstance(p, dict) and p.get("node"):
            g[p["node"]] = p.get("group")
    return g


def match_nodes(meta, pattern):
    """Node names matching a regex (search, case-insensitive) on the node name or its manifest group."""
    try:
        rx = re.compile(pattern, re.I)
    except re.error:
        rx = re.compile(re.escape(pattern), re.I)
    groups = node_groups(meta)
    return [n["name"] for n in meta["nodes"] if rx.search(n["name"]) or (groups.get(n["name"]) and rx.fullmatch(str(groups[n["name"]])))]


def corners(bbox):
    (x0, y0, z0), (x1, y1, z1) = bbox
    return [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
