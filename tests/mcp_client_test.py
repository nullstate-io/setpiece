#!/usr/bin/env python3
"""End-to-end test of the Setpiece MCP server: spawns `python3 -m setpiece.mcp_server` and talks JSON-RPC over its stdio.

    python3 tests/mcp_client_test.py [model.glb]        (SETPIECE_TEST_MODEL also works; default: a bundled model, else a
                                                         generated sample object)

Validates every response against the JSON-RPC 2.0 / MCP shapes, checks that stdout carries nothing but protocol
messages, and writes the returned images to <SETPIECE_OUT>/returned_*.png for inspection. Exit code 0 = all passed.
"""
import base64, json, os, struct, subprocess, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.abspath(os.environ.get("SETPIECE_OUT") or os.path.join(ROOT, "out", "mcp_test"))
FAILS, PASSES = [], []


def check(cond, what, detail=""):
    (PASSES if cond else FAILS).append(what)
    print("  %s %s%s" % ("ok  " if cond else "FAIL", what, (" -- " + str(detail)[:300]) if (detail and not cond) else ""), flush=True)
    return cond


def pick_model():
    cands = [sys.argv[1] if len(sys.argv) > 1 else None, os.environ.get("SETPIECE_TEST_MODEL"), "models/samples/m1911.glb"]
    md = os.path.join(ROOT, "models")
    if os.path.isdir(md):
        for d in sorted(os.listdir(md)):
            cands += [os.path.join(md, d, f) for f in sorted(os.listdir(os.path.join(md, d))) if f.endswith(".glb")] if os.path.isdir(os.path.join(md, d)) else []
    found = next((c for c in cands if c and os.path.isfile(c)), None)
    if not found:   # no model anywhere (fresh source archive): generate the small sample object
        sample = os.path.join(OUT, "setpiece_sample.glb")
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "pkg_sample_model.py"), sample], capture_output=True, text=True)
        found = sample if r.returncode == 0 and os.path.isfile(sample) else None
    return found


class Client:
    def __init__(self):
        env = dict(os.environ, SETPIECE_OUT=OUT, PYTHONPATH=ROOT)
        env.setdefault("SETPIECE_THREADS", "1")
        self.errlog = open(os.path.join(OUT, "server_stderr.log"), "wb")
        self.p = subprocess.Popen([sys.executable, "-m", "setpiece.mcp_server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.errlog, env=env, cwd=ROOT)
        self.n = 0
        self.notifications = []

    def send_raw(self, text):
        self.p.stdin.write(text.encode() + b"\n")
        self.p.stdin.flush()

    def read(self, want_id="any", timeout=600):
        """Read protocol lines until the response for want_id. Every line must be a JSON-RPC 2.0 message."""
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("server closed stdout (exit code %s)" % self.p.poll())
            try:
                msg = json.loads(line)
            except ValueError:
                FAILS.append("non-protocol output on stdout: %r" % line[:120])
                continue
            if isinstance(msg, dict) and "method" in msg and "id" not in msg:
                self.notifications.append(msg)
                continue
            if want_id == "any" or isinstance(msg, list) or msg.get("id") == want_id:
                return msg

    def request(self, method, params=None, meta=None):
        self.n += 1
        msg = {"jsonrpc": "2.0", "id": self.n, "method": method}
        if params is not None:
            msg["params"] = params
        self.send_raw(json.dumps(msg))
        r = self.read(self.n)
        ok = isinstance(r, dict) and r.get("jsonrpc") == "2.0" and r.get("id") == self.n and (("result" in r) != ("error" in r))
        if "error" in r:
            e = r["error"]
            ok = ok and isinstance(e, dict) and isinstance(e.get("code"), int) and isinstance(e.get("message"), str)
        check(ok, "%s: well-formed JSON-RPC response" % method, r)
        return r

    def notify(self, method, params=None):
        self.send_raw(json.dumps({"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {})}))

    def tool(self, name, arguments, expect_error=False):
        t0 = time.time()
        r = self.request("tools/call", {"name": name, "arguments": arguments})
        res = r.get("result") or {}
        content = res.get("content")
        shape = isinstance(content, list) and len(content) > 0 and isinstance(res.get("isError", False), bool)
        for c in content or []:
            if c.get("type") == "text":
                shape = shape and isinstance(c.get("text"), str)
            elif c.get("type") == "image":
                shape = shape and isinstance(c.get("data"), str) and c.get("mimeType") == "image/png"
            else:
                shape = False
        check(shape, "%s: CallToolResult shape (content[], isError)" % name, r)
        check(bool(res.get("isError")) == expect_error, "%s: isError == %s" % (name, expect_error), (content or [{}])[0].get("text", "")[:400])
        text = next((c["text"] for c in content or [] if c.get("type") == "text"), "")
        image = next((c for c in content or [] if c.get("type") == "image"), None)
        print("       (%s took %.1f s; %d text chars%s)" % (name, time.time() - t0, len(text), ", image %d b64 chars" % len(image["data"]) if image else ""), flush=True)
        return text, image

    def close(self):
        self.p.stdin.close()
        try:
            return self.p.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.p.kill()
            return None


def png_size(data):
    return struct.unpack(">II", data[16:24]) if data[:8] == b"\x89PNG\r\n\x1a\n" else None


def save_image(image, name):
    data = base64.b64decode(image["data"])
    path = os.path.join(OUT, name)
    with open(path, "wb") as f:
        f.write(data)
    return path, png_size(data), len(data)


def main():
    os.makedirs(OUT, exist_ok=True)
    model = pick_model()
    if not model:
        print("no GLB model found: pass one as the first argument")
        return 2
    print("model: %s\nSETPIECE_OUT: %s" % (model, OUT), flush=True)
    c = Client()

    print("[handshake]")
    r = c.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "setpiece-test-client", "version": "1.0"}})
    res = r.get("result", {})
    check(res.get("protocolVersion") == "2025-06-18", "initialize: protocolVersion echoed", res)
    check(isinstance(res.get("capabilities", {}).get("tools"), dict) and isinstance(res.get("capabilities", {}).get("resources"), dict), "initialize: capabilities {tools, resources}", res)
    check(isinstance(res.get("serverInfo", {}).get("name"), str) and isinstance(res.get("serverInfo", {}).get("version"), str), "initialize: serverInfo {name, version}", res)
    c.notify("notifications/initialized")
    r = c.request("ping")
    check(r.get("result") == {}, "ping: empty result", r)

    print("[tools/list]")
    r = c.request("tools/list")
    tools = r.get("result", {}).get("tools", [])
    names = [t.get("name") for t in tools]
    want = ["setpiece_spec", "setpiece_info", "setpiece_render", "setpiece_quick", "setpiece_check", "setpiece_post", "setpiece_materials", "setpiece_presets", "setpiece_sheet", "setpiece_turntable"]
    check(all(w in names for w in want), "tools/list: all %d tools present" % len(want), names)
    check(all(isinstance(t.get("description"), str) and len(t["description"]) > 40 and isinstance(t.get("inputSchema"), dict) and t["inputSchema"].get("type") == "object"
              for t in tools), "tools/list: every tool has a description and an object inputSchema")

    print("[resources]")
    r = c.request("resources/list")
    resources = r.get("result", {}).get("resources", [])
    uris = [x.get("uri") for x in resources]
    check("setpiece://spec/overview" in uris and any(u.startswith("setpiece://docs/") for u in uris), "resources/list: spec topics and docs files", uris[:5])
    check(all(isinstance(x.get("uri"), str) and isinstance(x.get("name"), str) for x in resources), "resources/list: uri + name on every entry")
    r = c.request("resources/read", {"uri": "setpiece://spec/shots"})
    cont = r.get("result", {}).get("contents", [{}])
    check(cont and cont[0].get("uri") == "setpiece://spec/shots" and "hero" in cont[0].get("text", ""), "resources/read setpiece://spec/shots", r)
    doc = next((u for u in uris if u.startswith("setpiece://docs/")), "setpiece://docs/SCENE_SPEC.md")
    r = c.request("resources/read", {"uri": doc})
    check(len(r.get("result", {}).get("contents", [{}])[0].get("text", "")) > 200, "resources/read %s" % doc, r)
    r = c.request("resources/read", {"uri": "setpiece://docs/../../etc/passwd"})
    check(r.get("error", {}).get("code") == -32002, "resources/read: path traversal refused (-32002)", r)

    print("[setpiece_spec]")
    text, _ = c.tool("setpiece_spec", {})
    check("MINIMAL SCENE" in text or "subject" in text, "setpiece_spec: overview text", text[:200])
    text, _ = c.tool("setpiece_spec", {"topic": "post"})
    check("exposure" in text, "setpiece_spec(post) mentions exposure", text[:200])

    print("[setpiece_info]")
    text, _ = c.tool("setpiece_info", {"model": model})
    info = json.loads(text)
    check(info.get("ok") and info.get("triangles", 0) > 0 and len(info.get("bbox", [])) == 2 and isinstance(info.get("nodes"), list)
          and isinstance(info.get("auto_materials"), dict), "setpiece_info: triangles, bbox, nodes, auto_materials", text[:300])
    print("       %s: %s triangles, %d nodes, size %s m, %d/%d materials auto-assigned" % (
        os.path.basename(model), info.get("triangles"), info.get("node_count", 0), info.get("size_m"), len(info.get("auto_materials", {})), len(info.get("materials", []))))

    print("[setpiece_materials / setpiece_presets]")
    text, _ = c.tool("setpiece_materials", {"query": "steel"})
    check(json.loads(text).get("count", 0) > 0, "setpiece_materials('steel') finds presets", text[:200])
    for kind in ("shots", "stages", "rigs", "envs", "looks", "effects", "sets"):
        text, _ = c.tool("setpiece_presets", {"kind": kind})
        d = json.loads(text)
        check(d.get("ok") and isinstance(d.get("presets"), dict) and (d["count"] > 0 or kind == "sets"), "setpiece_presets(%s): %d names" % (kind, d.get("count", -1)), text[:200])

    print("[setpiece_quick] tiny draft render")
    text, image = c.tool("setpiece_quick", {"models": [model], "shot": "hero", "quality": "draft", "size": [480, 320], "timeout_s": 420})
    res = json.loads(text)
    check(res.get("ok") and os.path.isfile(res.get("image", "")), "setpiece_quick: ok, full-resolution PNG exists", text[:400])
    check(os.path.realpath(res.get("image", "")).startswith(os.path.realpath(OUT) + os.sep), "setpiece_quick: image written inside SETPIECE_OUT", res.get("image"))
    check(isinstance(res.get("seconds"), dict) and "qa" in res and isinstance(res.get("warnings"), list) and res.get("core_scene"), "setpiece_quick: seconds, qa, warnings, core_scene in result")
    quick_png = None
    if check(image is not None, "setpiece_quick: image content block returned"):
        quick_png, size, nbytes = save_image(image, "returned_quick.png")
        check(size is not None and max(size) <= 1024 and list(size) == list(res.get("preview", {}).get("sent_size", [])) and list(size) == list(res.get("size", [])),
              "setpiece_quick: returned PNG decodes at the rendered size, long side <= 1024 (%s, %d bytes)" % (size, nbytes))
        print("       returned image saved: %s" % quick_png)
    qa = res.get("qa") or {}
    print("       render: %s  seconds=%s  qa.ok=%s score=%s issues=%s" % (res.get("image"), res.get("seconds"), qa.get("ok"), qa.get("score"), [i.get("code") for i in qa.get("issues", [])]))

    print("[setpiece_check]")
    text, _ = c.tool("setpiece_check", {"image_or_prefix": res.get("image", "")})
    chk = json.loads(text)
    check(chk.get("ok") and isinstance(chk.get("qa"), dict) and isinstance(chk["qa"].get("issues"), list), "setpiece_check: qa report with issues[]", text[:300])
    print("       check: qa.ok=%s score=%s issues=%s" % (chk.get("qa", {}).get("ok"), chk.get("qa", {}).get("score"), [i.get("code") for i in chk.get("qa", {}).get("issues", [])]))

    print("[setpiece_post] re-grade from saved AOVs")
    text, image2 = c.tool("setpiece_post", {"core_scene": res.get("core_scene", ""), "post_overrides": {"exposure": 1.0, "saturation": 0.0}})
    post = json.loads(text)
    check(post.get("ok") and os.path.isfile(post.get("image", "")) and post.get("image") != res.get("image"), "setpiece_post: new image written", text[:300])
    check(post.get("retraced") is False, "setpiece_post: used the saved AOVs (no re-trace)", post.get("retraced"))
    if check(image2 is not None, "setpiece_post: image content block returned"):
        p2, size2, _ = save_image(image2, "returned_post.png")
        print("       returned image saved: %s  seconds=%s" % (p2, post.get("seconds")))
        try:
            from PIL import Image, ImageStat
            a = ImageStat.Stat(Image.open(quick_png).convert("RGB")).mean
            b = ImageStat.Stat(Image.open(p2).convert("RGB")).mean
            check(sum(b) > sum(a) * 1.15, "setpiece_post: +1 EV is visibly brighter (mean %.0f -> %.0f)" % (sum(a) / 3, sum(b) / 3))
            check(max(b) - min(b) < 2.0, "setpiece_post: saturation 0 gives a neutral image (channel means %s)" % [round(x, 1) for x in b])
        except ImportError:
            pass
    text, _ = c.tool("setpiece_post", {"core_scene": res.get("core_scene", ""), "post_overrides": {"exposur": 1}}, expect_error=True)
    check("exposure" in text, "setpiece_post: unknown key error suggests 'exposure'", text[:300])

    print("[setpiece_sheet]")
    if post.get("image") and res.get("image"):
        text, image3 = c.tool("setpiece_sheet", {"images": [res["image"], post["image"]], "labels": ["draft", "post +1EV mono"]})
        check(image3 is not None and os.path.isfile(json.loads(text).get("image", "")), "setpiece_sheet: sheet written and returned", text[:200])
        if image3:
            save_image(image3, "returned_sheet.png")

    if os.environ.get("SETPIECE_TEST_TURNTABLE"):
        print("[setpiece_turntable] 6 preview frames")
        text, image4 = c.tool("setpiece_turntable", {"scene": {"subject": model, "size": [240, 160]}, "frames": 6, "fps": 6, "quality": "preview", "timeout_s": 600})
        tt = json.loads(text)
        check(tt.get("ok") and tt.get("frames") == 6 and image4 is not None, "setpiece_turntable: 6 frames + contact sheet", text[:300])
        if image4:
            save_image(image4, "returned_turntable_sheet.png")
        print("       video: %s  seconds=%s" % (tt.get("video"), tt.get("seconds")))

    print("[invalid calls]")
    text, _ = c.tool("setpiece_quick", {"models": ["/nonexistent/thing.glb"], "quality": "draft"}, expect_error=True)
    check("not found" in text.lower() or "nonexistent" in text, "bad model path: tool error carries the tool's own message", text[:300])
    text, _ = c.tool("setpiece_quick", {"models": [model], "qualty": "draft"}, expect_error=True)
    check("quality" in text, "misspelt argument: error suggests 'quality'", text[:300])
    text, _ = c.tool("setpiece_render", {"scene": {"subject": model, "shot": "heroo"}}, expect_error=True)
    check("hero" in text, "unknown shot: error lists valid shots / did_you_mean", text[:300])
    text, _ = c.tool("setpiece_presets", {"kind": "nonsense"}, expect_error=True)
    text, _ = c.tool("setpiece_quick", {"models": [model], "quality": "final", "size": [1600, 1200], "timeout_s": 2}, expect_error=True)
    check("timed out" in text, "timeout_s honoured: render killed after 2 s", text[:300])
    r = c.request("tools/call", {"name": "setpiece_nope", "arguments": {}})
    check(r.get("error", {}).get("code") == -32602, "unknown tool: JSON-RPC error -32602", r)
    r = c.request("no/such/method")
    check(r.get("error", {}).get("code") == -32601, "unknown method: JSON-RPC error -32601", r)
    c.send_raw("{this is not json")
    r = c.read("any")
    check(r.get("error", {}).get("code") == -32700 and r.get("id") is None, "malformed JSON: parse error -32700 with id null", r)
    c.send_raw(json.dumps([{"jsonrpc": "2.0", "id": "b1", "method": "ping"}, {"jsonrpc": "2.0", "method": "notifications/initialized"}]))
    r = c.read("any")
    check(isinstance(r, list) and len(r) == 1 and r[0].get("id") == "b1" and r[0].get("result") == {}, "batch: one reply for the one request in it", r)
    r = c.request("ping")
    check(r.get("result") == {}, "server still alive after every bad call", r)
    code = c.close()
    check(code == 0, "server exits 0 when stdin closes", code)

    print("\n%d checks passed, %d failed" % (len(PASSES), len(FAILS)))
    for f in FAILS:
        print("  FAILED: %s" % f)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
