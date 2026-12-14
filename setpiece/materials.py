"""Material preset library: merged from every `setpiece/data/materials_*.json` plus a small built-in fallback set.

Library file schema: {"materials": {name: {"doc", "tags": [...], "match": [regex...], "params": {core material}, "render_hints": {...}}}}
`auto_assign(glb_material_name)` picks the preset whose `match` regex matches the longest span of the name.
"""
import glob, json, os, re, difflib
from . import core

_MATERIAL_KEYS = ["name", "base", "metallic", "roughness", "specular", "specular_tint", "ior", "transmission", "absorption_color",
                  "absorption_dist", "anisotropy", "aniso_dir", "clearcoat", "clearcoat_roughness", "sheen", "sheen_tint",
                  "sheen_roughness", "subsurface", "sss_radius", "thin_film", "thin_film_ior", "emission", "emission_strength",
                  "opacity", "thin", "shadow_catcher", "no_shadow", "camera_invisible", "procs"]

BUILTIN = {
    "steel_polished": {"doc": "bright polished steel", "tags": ["metal"], "match": ["polished.*steel", "steel.*polish", "chrome"],
                       "params": {"base": [0.62, 0.62, 0.64], "metallic": 1, "roughness": 0.12}},
    "steel_blued": {"doc": "dark blued gun steel, satin", "tags": ["metal", "gun"], "match": ["blued", "gun_?steel", "barrel", "steel"],
                    "params": {"base": [0.07, 0.075, 0.09], "metallic": 1, "roughness": 0.28}},
    "parkerized": {"doc": "matte grey-black phosphate finish", "tags": ["metal", "gun"], "match": ["parkeri[sz]ed", "phosphate"],
                   "params": {"base": [0.085, 0.09, 0.09], "metallic": 0.85, "roughness": 0.62}},
    "aluminum_anodized_black": {"doc": "black anodized aluminium, satin", "tags": ["metal"], "match": ["anodi[sz]ed.*black", "black.*anodi[sz]ed", "anodi[sz]ed"],
                                "params": {"base": [0.03, 0.03, 0.035], "metallic": 1, "roughness": 0.38}},
    "aluminum_brushed": {"doc": "brushed bare aluminium", "tags": ["metal"], "match": ["alumin(i)?um", "alu_"],
                         "params": {"base": [0.78, 0.78, 0.8], "metallic": 1, "roughness": 0.3, "anisotropy": 0.5}},
    "brass": {"doc": "yellow brass", "tags": ["metal"], "match": ["brass"], "params": {"base": [0.86, 0.62, 0.28], "metallic": 1, "roughness": 0.22}},
    "walnut_oiled": {"doc": "oiled walnut wood", "tags": ["wood"], "match": ["walnut", "wood"],
                     "params": {"base": [0.20, 0.10, 0.05], "roughness": 0.42, "clearcoat": 0.15}},
    "polymer_black": {"doc": "matte black moulded polymer", "tags": ["plastic"], "match": ["polymer", "plastic", "nylon"],
                      "params": {"base": [0.025, 0.025, 0.027], "roughness": 0.55}},
    "rubber_black": {"doc": "black rubber", "tags": ["rubber"], "match": ["rubber"], "params": {"base": [0.02, 0.02, 0.02], "roughness": 0.8}},
    "glass_clear": {"doc": "clear optical glass", "tags": ["glass"], "match": ["glass"],
                    "params": {"base": [1, 1, 1], "roughness": 0.0, "transmission": 1, "ior": 1.52}, "render_hints": {"min_depth": 10}},
    "marble_white": {"doc": "white statuary marble with subsurface", "tags": ["stone"], "match": ["marble"],
                     "params": {"base": [0.86, 0.84, 0.8], "roughness": 0.35, "subsurface": 0.5, "sss_radius": [0.012, 0.009, 0.006]}},
    "plaster_white": {"doc": "matte white plaster / clay", "tags": ["stone"], "match": ["plaster", "clay"], "params": {"base": [0.8, 0.79, 0.76], "roughness": 0.85}},
    "paint_black_matte": {"doc": "matte black paint", "tags": ["paint"], "match": ["paint.*black", "black.*paint"], "params": {"base": [0.02, 0.02, 0.02], "roughness": 0.7}},
    "leatherette_black": {"doc": "black textured covering", "tags": ["leather"], "match": ["leather"], "params": {"base": [0.03, 0.03, 0.03], "roughness": 0.6, "sheen": 0.3}},
}
for _n, _e in BUILTIN.items():
    _e["source"] = "builtin"

_lib = None
_lib_stamp = None
_assign_cache = {}


def _data_files():
    return sorted(glob.glob(os.path.join(core.DATA, "materials_*.json")))


def library(refresh=False):
    """name -> entry. Data files override the built-ins; later files do not override earlier ones (first wins)."""
    global _lib, _lib_stamp
    files = _data_files()
    stamp = tuple((f, os.path.getmtime(f)) for f in files if os.path.exists(f))
    if _lib is not None and stamp == _lib_stamp and not refresh:
        return _lib
    lib, from_files = {}, {}
    for f in files:
        d = core.load_json(f)
        if not isinstance(d, dict):
            continue
        mats = d.get("materials", d)
        if not isinstance(mats, dict):
            continue
        for name, e in mats.items():
            if not isinstance(e, dict) or name in from_files:
                continue
            params = e.get("params")
            if not isinstance(params, dict):   # tolerate a bare core material
                params = {k: v for k, v in e.items() if k in _MATERIAL_KEYS}
                if not params:
                    continue
            match = e.get("match") or []
            if isinstance(match, str):
                match = [match]
            from_files[name] = {"doc": str(e.get("doc", "")), "tags": list(e.get("tags") or []), "match": list(match), "params": params,
                                "render_hints": e.get("render_hints") or {}, "source": os.path.basename(f)}
    lib.update(BUILTIN)
    lib.update(from_files)
    for e in lib.values():   # compile once: the library has more patterns than the `re` module caches
        rxs = []
        for rx in e.get("match", []):
            try:
                rxs.append((rx, re.compile(rx, re.I)))
            except (re.error, TypeError):
                pass
        e["_rx"] = rxs
    _lib, _lib_stamp = lib, stamp
    _assign_cache.clear()
    return lib


def names():
    return sorted(library().keys())


def auto_assign(glb_name, lib=None):
    """-> (preset_name, how) or (None, None). Exact name match wins, then the longest regex span; file presets beat built-ins on ties."""
    own = lib is None
    lib = lib or library()
    if own and glb_name in _assign_cache:
        return _assign_cache[glb_name]
    if glb_name in lib:
        res = (glb_name, "name")
    else:
        best = None
        for name, e in lib.items():
            for rx, crx in e.get("_rx", ()):
                m = crx.search(glb_name)
                if m and m.end() > m.start():
                    score = (m.end() - m.start(), 0 if e.get("source") == "builtin" else 1, len(rx), name)
                    if best is None or score > best[0]:
                        best = (score, name, rx)
        res = (best[1], "match:" + best[2]) if best else (None, None)
    if own:
        _assign_cache[glb_name] = res
    return res


def suggest(name, n=4):
    return difflib.get_close_matches(name, names(), n=n, cutoff=0.5)


def get(name):
    return library().get(name)


def params_for(spec):
    """Resolve a material value from the scene spec. -> (label, core params dict, render_hints). Raises KeyError(name) on unknown preset."""
    lib = library()
    if isinstance(spec, str):
        if spec not in lib:
            raise KeyError(spec)
        return spec, dict(lib[spec]["params"]), lib[spec].get("render_hints") or {}
    if isinstance(spec, dict):
        if "preset" in spec:
            p = spec["preset"]
            if p not in lib:
                raise KeyError(p)
            params = dict(lib[p]["params"])
            ov = spec.get("override") or {k: v for k, v in spec.items() if k not in ("preset", "override")}
            params.update(ov)
            # many finish layers (anodized, polished_metal, sandblasted, polymer ...) carry
            # their own color / roughness / metallic, which wins over the material-level value, so an override of
            # base / roughness / metallic had no visible effect. Push it into the first layer that sets the same quantity.
            procs = params.get("procs")
            if isinstance(procs, list) and procs and "procs" not in ov and any(k in ov for k in ("base", "roughness", "metallic")):
                procs = [dict(p_) if isinstance(p_, dict) else p_ for p_ in procs]
                for src, dst in (("base", "color"), ("roughness", "roughness"), ("metallic", "metallic")):
                    if src in ov:
                        for p_ in procs:
                            if isinstance(p_, dict) and p_.get(dst) is not None:
                                p_[dst] = ov[src]
                                break
                params["procs"] = procs
            return (p + "+override") if ov else p, params, lib[p].get("render_hints") or {}
        return "inline", dict(spec), {}
    raise TypeError("material value must be a preset name, {\"preset\":..,\"override\":{..}} or an inline core material dict")


def first_available(candidates, fallback):
    """Stage helper: params of the first preset in `candidates` that exists, else `fallback`."""
    lib = library()
    for c in candidates:
        if c in lib and lib[c].get("source") != "builtin":
            return dict(lib[c]["params"]), c
    return dict(fallback), None


def search(query=None):
    """Presets whose name, tags or doc contain every word of the query."""
    lib = library()
    words = [w.lower() for w in (query or "").replace(",", " ").split()]
    out = []
    for name in sorted(lib):
        e = lib[name]
        hay = (name + " " + " ".join(map(str, e.get("tags", []))) + " " + e.get("doc", "")).lower()
        if all(w in hay for w in words):
            out.append((name, e))
    return out
