"""Thin, cached wrapper around the C core binary (`build/setpiece_core`).

    core_path()            -> path of the binary: env SETPIECE_CORE, else <repo>/build/setpiece_core, else setpiece_core next to this package
    info(glb)              -> dict from `setpiece_core info` (cached per file mtime)
    procs()                -> list of procedural layers
    run(cmd, scene_json)   -> (returncode, stderr_text, seconds)
"""
import json, os, subprocess, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "setpiece", "data")
_cache = {}


class CoreError(RuntimeError):
    pass


def core_candidates():
    """Where the core binary is looked for, in order: [(label, path)]. SETPIECE_CORE, when set, is the only candidate."""
    p = os.environ.get("SETPIECE_CORE")
    if p:
        if not os.path.isabs(p):
            p = os.path.join(ROOT, p) if not os.path.exists(p) else os.path.abspath(p)
        return [("env SETPIECE_CORE", p)]
    return [("<repo>/build", os.path.join(ROOT, "build", "setpiece_core")),
            ("package directory", os.path.join(os.path.dirname(os.path.abspath(__file__)), "setpiece_core"))]


def core_path():
    cands = core_candidates()
    for _, p in cands:
        if os.path.isfile(p):
            return p
    return cands[0][1]


def core_source():
    """Which lookup rule produced core_path()."""
    cands = core_candidates()
    return next((label for label, p in cands if os.path.isfile(p)), cands[0][0])


def build_hint():
    """Exactly how to get a core binary; used in every "core binary missing" error."""
    looked = ", ".join("%s (%s)" % (p, label) for label, p in core_candidates())
    if os.path.isfile(os.path.join(ROOT, "core", "Makefile")):
        how = "build it with `make -C %s` (or run %s)" % (os.path.join(ROOT, "core"), os.path.join(ROOT, "install.sh"))
    else:
        how = "build it from a Setpiece source tree (`./install.sh` or `make -C core`)"
    return "looked in: %s. Fix: %s, or set SETPIECE_CORE=/path/to/setpiece_core" % (looked, how)


def default_threads():
    """Render threads when SETPIECE_THREADS is not set: every CPU this process may use (the affinity mask on Linux, so a
    container limited to 2 cores gets 2; the logical core count elsewhere), at most 256."""
    try:
        n = len(os.sched_getaffinity(0))        # Linux
    except (AttributeError, OSError):
        n = os.cpu_count() or 2
    return max(1, min(256, n))


def threads():
    """Render threads: SETPIECE_THREADS when it is a positive integer, else default_threads()."""
    try:
        n = int(os.environ.get("SETPIECE_THREADS", ""))
        if n >= 1:
            return min(256, n)
    except ValueError:
        pass
    return default_threads()


def _env():
    e = dict(os.environ)
    e.setdefault("SETPIECE_THREADS", str(threads()))
    return e


def info(path):
    path = os.path.abspath(path)
    try:
        key = (path, os.path.getmtime(path), os.path.getsize(path))
    except OSError:
        raise CoreError("model file not found: %s" % path)
    if key in _cache:
        return _cache[key]
    disk = _disk_cache_path(key)
    d = load_json(disk) if disk else None
    if isinstance(d, dict) and d.get("nodes") is not None:
        _cache[key] = d
        return d
    exe = core_path()
    if not os.path.exists(exe):
        raise CoreError("core binary missing: %s; %s" % (exe, build_hint()))
    r = subprocess.run([exe, "info", path], capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip():
        raise CoreError("setpiece_core info failed for %s: %s" % (path, r.stderr.strip()[-300:]))
    try:
        d = json.loads(r.stdout)
    except ValueError as e:
        raise CoreError("setpiece_core info returned bad JSON for %s: %s" % (path, e))
    _cache[key] = d
    if disk:
        try:
            tmp = "%s.%d.tmp" % (disk, os.getpid())
            with open(tmp, "w") as f:
                json.dump(d, f)
            os.replace(tmp, disk)
        except OSError:
            pass
    return d


def _disk_cache_path(key):
    """`setpiece_core info` results are cached on disk per (path, mtime, size): big models take seconds to scan."""
    if os.environ.get("SETPIECE_NO_CACHE"):
        return None
    import hashlib
    d = os.environ.get("SETPIECE_CACHE") or os.path.join("/tmp", "setpiece_cache_%d" % os.getuid())
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        return None
    return os.path.join(d, "info_" + hashlib.sha1(repr(key).encode()).hexdigest()[:20] + ".json")


def procs():
    if "procs" in _cache:
        return _cache["procs"]
    try:
        r = subprocess.run([core_path(), "procs"], capture_output=True, text=True, timeout=20)
        d = json.loads(r.stdout)
    except Exception:
        d = []
    _cache["procs"] = d
    return d


def run(cmd, scene_path, extra=(), quiet=False, timeout=None):
    """Run `setpiece_core <cmd> scene.json [extra]`. Core chatter goes to our stderr. Returns (rc, stderr, seconds)."""
    exe = core_path()
    if not os.path.exists(exe):
        raise CoreError("core binary missing: %s; %s" % (exe, build_hint()))
    t0 = time.time()
    # the core must not outlive a killed front end (a stale setpiece_core ran for 14 minutes).
    # Linux: the child asks the kernel to kill it when this process dies (prctl). macOS and other POSIX systems have no
    # such call, so the core watches the pid passed in SETPIECE_PARENT_PID itself (core/main.c, watch_parent).
    # Any exception here (timeout, Ctrl-C, SIGTERM turned into SystemExit by setpiece.cli) kills it explicitly as well.
    env = _env()
    guard = os.name == "posix" and not os.environ.get("SETPIECE_NO_PDEATHSIG")
    linux = sys.platform.startswith("linux")
    if guard and not linux:
        env["SETPIECE_PARENT_PID"] = str(os.getpid())
    else:
        env.pop("SETPIECE_PARENT_PID", None)

    def _die_with_parent():
        try:
            import ctypes, signal
            ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGKILL)   # PR_SET_PDEATHSIG
        except Exception:
            pass
    p = subprocess.Popen([exe, cmd, scene_path] + list(extra), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                         preexec_fn=_die_with_parent if guard and linux else None)
    try:
        _, err = p.communicate(timeout=timeout)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        p.kill(); p.communicate()
        rc, err = 124, "setpiece_core %s timed out after %ss" % (cmd, timeout)
    except BaseException:
        p.kill()
        raise
    dt = time.time() - t0
    if not quiet and err:
        sys.stderr.write(err if err.endswith("\n") else err + "\n")
    return rc, err, dt


def load_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default
