"""Optional high-quality denoising with Intel Open Image Denoise (owner: post).

    from setpiece import denoise_oidn
    if denoise_oidn.available():
        path = denoise_oidn.denoise("out/aov/shot1")        # -> "out/aov/shot1.beauty_dn.npy"

Pipeline for the front end:
    setpiece_core integrate scene.json                           # writes <prefix>.beauty/.albedo/.normal/... .npy
    denoise_oidn.denoise(prefix)                             # RT filter, HDR, albedo + normal guides
    setpiece_core post scene.json <prefix>.beauty_dn.npy         # view transform + effects -> PNG

Command line:  python3 -m setpiece.denoise_oidn <prefix> [--threads 2] [--no-guides]

Needs the `oidn` wheel (0.2.1, OIDN 1.4.3; Linux x86-64 with SSE4.1, or macOS on Apple silicon):
    pip install --break-system-packages oidn
macOS: the arm64 wheel does not bundle TBB. Its library links to /opt/homebrew/opt/tbb/lib/libtbb.12.dylib, so it also
needs `brew install tbb`; without it available() is False and why_unavailable() says so (`setpiece doctor` prints it).
Linux:
The wheel's library is linked against `libtbb.so.12` but ships it as `libtbb.so.12.5`, so a plain `import oidn` fails
with "libtbb.so.12: cannot open shared object file". This module preloads the bundled TBB itself; nothing to configure.

Notes
- HDR mode: values are scene-linear radiance; OIDN handles the range internally. NaN/Inf and negatives are cleaned first.
- Alpha: the beauty buffer is premultiplied when the background is transparent, which is what OIDN wants. Pixels with
  zero coverage keep their original value. Alpha itself is antialiased by the renderer and not filtered, unless
  `denoise_alpha=True`, which writes `<prefix>.alpha_dn.npy` (useful for depth-of-field edges at very low spp).
- The albedo/normal guides are the first-hit AOVs. They are noise-free except in defocused regions, so they are passed
  as-is (OIDN `cleanAux` is NOT set: with depth of field the guides are noisy and must not be trusted blindly).
- Speed on this class of machine (2 cores, AVX-512): about 1.5 s + 2.5 s per megapixel. See docs/POST.md.
"""
import ctypes
import importlib.util
import os
import sys
import time

import numpy as np

_lib = None
_err = None
_FLOAT3 = 3            # OIDN_FORMAT_FLOAT3
_DEVICE_DEFAULT = 0


def _load():
    """Load libOpenImageDenoise from the `oidn` wheel (preloading its TBB). Returns the CDLL or None."""
    global _lib, _err
    if _lib is not None or _err is not None:
        return _lib
    try:
        spec = importlib.util.find_spec("oidn")
        if spec is None or not spec.origin:
            raise ImportError("python package 'oidn' is not installed (pip install oidn)")
        base = os.path.dirname(spec.origin)
        cands = []
        if sys.platform.startswith("linux"):
            d = os.path.join(base, "lib.linux.x64")
            for f in sorted(os.listdir(d)):
                if f.startswith("libtbb.so"):
                    ctypes.CDLL(os.path.join(d, f), mode=ctypes.RTLD_GLOBAL)   # satisfies the libtbb.so.12 dependency
            cands = [os.path.join(d, f) for f in sorted(os.listdir(d)) if f.startswith("libOpenImageDenoise")]
        elif sys.platform == "darwin":
            d = os.path.join(base, "lib.macos.aarch64")
            cands = [os.path.join(d, f) for f in sorted(os.listdir(d)) if "OpenImageDenoise" in f]
        else:
            d = os.path.join(base, "lib.win.x64")
            cands = [os.path.join(d, "OpenImageDenoise.dll")]
        if not cands:
            raise ImportError("no OpenImageDenoise library inside the oidn package")
        lib = ctypes.CDLL(cands[0])
        P, I, Z, S = ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t, ctypes.c_char_p
        sigs = {
            "oidnNewDevice": ([I], P), "oidnCommitDevice": ([P], None), "oidnReleaseDevice": ([P], None),
            "oidnSetDevice1i": ([P, S, I], None), "oidnSetDevice1b": ([P, S, ctypes.c_bool], None),
            "oidnGetDeviceError": ([P, ctypes.POINTER(S)], I),
            "oidnNewFilter": ([P, S], P), "oidnSetSharedFilterImage": ([P, S, P, I, Z, Z, Z, Z, Z], None),
            "oidnSetFilter1b": ([P, S, ctypes.c_bool], None), "oidnCommitFilter": ([P], None),
            "oidnExecuteFilter": ([P], None), "oidnReleaseFilter": ([P], None),
        }
        for name, (args, res) in sigs.items():
            fn = getattr(lib, name); fn.argtypes = args; fn.restype = res
        _lib = lib
    except Exception as e:   # ImportError, OSError (missing .so), AttributeError (API mismatch)
        _err = f"{type(e).__name__}: {e}"
    return _lib



def _check(lib, dev, what):
    msg = ctypes.c_char_p()
    code = lib.oidnGetDeviceError(dev, ctypes.byref(msg))
    if code:
        raise RuntimeError(f"OIDN {what} failed: {(msg.value or b'?').decode(errors='replace')}")


def _run(lib, color, albedo=None, normal=None, hdr=True, threads=0):
    """Run the RT filter on float32 HxWx3 arrays; returns a new array."""
    h, w = color.shape[:2]
    color = np.ascontiguousarray(color, dtype=np.float32)
    out = np.empty_like(color)
    keep = [color, out]
    dev = lib.oidnNewDevice(_DEVICE_DEFAULT)
    if not dev:
        raise RuntimeError("OIDN: cannot create a device (CPU without SSE4.1?)")
    try:
        if threads and threads > 0:
            lib.oidnSetDevice1i(dev, b"numThreads", int(threads))
        lib.oidnSetDevice1b(dev, b"setAffinity", False)
        lib.oidnCommitDevice(dev); _check(lib, dev, "device commit")
        flt = lib.oidnNewFilter(dev, b"RT")
        try:
            def img(name, arr):
                lib.oidnSetSharedFilterImage(flt, name, arr.ctypes.data_as(ctypes.c_void_p), _FLOAT3, w, h, 0, 0, 0)
            img(b"color", color)
            if albedo is not None:
                albedo = np.ascontiguousarray(albedo, dtype=np.float32); keep.append(albedo); img(b"albedo", albedo)
                if normal is not None:   # OIDN accepts normal only together with albedo
                    normal = np.ascontiguousarray(normal, dtype=np.float32); keep.append(normal); img(b"normal", normal)
            img(b"output", out)
            lib.oidnSetFilter1b(flt, b"hdr", bool(hdr))
            lib.oidnCommitFilter(flt); _check(lib, dev, "filter commit")
            lib.oidnExecuteFilter(flt); _check(lib, dev, "filter execute")
        finally:
            lib.oidnReleaseFilter(flt)
    finally:
        lib.oidnReleaseDevice(dev)
    return out


_avail = None


def available():
    """True when OIDN can be loaded AND actually runs on this CPU (a 16x16 smoke test is executed once)."""
    global _avail, _err
    if _avail is None:
        lib = _load()
        if lib is None:
            _avail = False
        else:
            try:
                t = np.full((16, 16, 3), 0.5, np.float32)
                r = _run(lib, t, hdr=True)
                _avail = bool(np.isfinite(r).all() and abs(float(r.mean()) - 0.5) < 0.1)
                if not _avail:
                    _err = "OIDN smoke test returned wrong values"
            except Exception as e:
                _avail, _err = False, f"{type(e).__name__}: {e}"
    return _avail


def why_unavailable():
    """Human-readable reason when available() is False ('' otherwise): one line, with the fix when it is a known one."""
    if available():
        return ""
    e = _err or "unknown"
    if sys.platform == "darwin" and "libtbb" in e:
        # the macOS arm64 wheel does not bundle TBB: its library links to Homebrew's copy by absolute path
        return "the oidn wheel needs Homebrew's TBB at /opt/homebrew/opt/tbb/lib/libtbb.12.dylib. Fix: brew install tbb"
    return e.splitlines()[0][:200]


def denoise(prefix, threads=0, guides=True, denoise_alpha=False, out=None):
    """Denoise `<prefix>.beauty.npy` using `<prefix>.albedo.npy` and `<prefix>.normal.npy` as guides.

    Returns the path of the written `<prefix>.beauty_dn.npy` (float32 HxWx3, linear HDR), ready for
    `setpiece_core post scene.json <that path>`. Raises RuntimeError when OIDN is unavailable (check available() first).
    threads: 0 = all cores. guides=False ignores the AOVs (only for debugging). out: alternative output path.
    """
    if not available():
        raise RuntimeError("OIDN unavailable: " + why_unavailable())
    lib = _load()
    beauty = np.load(prefix + ".beauty.npy").astype(np.float32)
    if beauty.ndim != 3 or beauty.shape[2] != 3:
        raise ValueError(f"{prefix}.beauty.npy: expected HxWx3, got {beauty.shape}")
    col = np.nan_to_num(beauty, nan=0.0, posinf=0.0, neginf=0.0)
    np.clip(col, 0.0, 1e6, out=col)
    albedo = normal = None
    if guides and os.path.exists(prefix + ".albedo.npy") and os.path.exists(prefix + ".normal.npy"):
        albedo = np.clip(np.nan_to_num(np.load(prefix + ".albedo.npy").astype(np.float32)), 0.0, 1.0)
        normal = np.nan_to_num(np.load(prefix + ".normal.npy").astype(np.float32))
        ln = np.sqrt((normal * normal).sum(axis=2, keepdims=True))
        normal = np.where(ln > 1.0, normal / np.maximum(ln, 1e-6), normal).astype(np.float32)   # keep short (mixed) normals
        if albedo.shape != col.shape or normal.shape != col.shape:
            albedo = normal = None
    res = _run(lib, col, albedo, normal, hdr=True, threads=threads)
    res = np.nan_to_num(res, nan=0.0, posinf=0.0, neginf=0.0)
    np.clip(res, 0.0, None, out=res)
    alpha = None
    if os.path.exists(prefix + ".alpha.npy"):
        alpha = np.load(prefix + ".alpha.npy").astype(np.float32)
        if alpha.shape == res.shape[:2]:
            empty = alpha <= 0.0
            res[empty] = col[empty]              # fully transparent pixels: untouched (no halo bleeding into nothing)
        else:
            alpha = None
    path = out or (prefix + ".beauty_dn.npy")
    np.save(path, res.astype(np.float32))
    if denoise_alpha and alpha is not None and alpha.min() < 1.0:
        a3 = np.repeat(alpha[..., None], 3, axis=2)
        a = _run(lib, a3, None, None, hdr=False, threads=threads)[..., 0]
        np.save(prefix + ".alpha_dn.npy", np.clip(a, 0.0, 1.0).astype(np.float32))
    return path


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Denoise Setpiece AOVs with Intel Open Image Denoise.")
    ap.add_argument("prefix"); ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--no-guides", action="store_true"); ap.add_argument("--alpha", action="store_true"); ap.add_argument("-o", "--out")
    a = ap.parse_args(argv)
    if not available():
        print("setpiece: OIDN unavailable: " + why_unavailable(), file=sys.stderr); return 1
    t0 = time.time()
    p = denoise(a.prefix, threads=a.threads, guides=not a.no_guides, denoise_alpha=a.alpha, out=a.out)
    print(f"setpiece: oidn -> {p} ({time.time() - t0:.2f}s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
