# Setpiece as MCP tools

`setpiece/mcp_server.py` is a Model Context Protocol server: any MCP-capable client (Claude Desktop, Claude Code, an agent
framework, your own script) can inspect GLB models, render them, read the QA findings, re-grade and build contact
sheets and turntables through ten tools, and gets the picture back inline.

- Transport: **stdio**, newline-delimited JSON-RPC 2.0 (one message per line, UTF-8).
- Protocol revisions: `2025-06-18`, `2025-03-26`, `2024-11-05` (the client's version is echoed when supported,
  otherwise the server answers with `2025-06-18`).
- Dependencies: none beyond Setpiece's own (`numpy`, `Pillow`). The protocol is implemented directly; the official `mcp`
  Python package is neither needed nor used.
- Start it by hand: `python3 -m setpiece.mcp_server` (or `setpiece-mcp` after `pip install -e .`). It then waits for JSON-RPC on
  stdin. `python3 -m setpiece.mcp_server --list-tools` prints the tool definitions and exits.

Install Setpiece first (`./install.sh`, see `docs/INSTALL.md`) and check it with `python3 -m setpiece doctor`.

## Client configuration

Replace `/opt/setpiece` with the directory that contains `setpiece/` and `build/`. `PYTHONPATH` is not needed when Setpiece was
installed with `pip install -e .`. `SETPIECE_OUT` is where every file the server writes will go.

### Claude Desktop

`claude_desktop_config.json` (Settings > Developer > Edit Config; macOS:
`~/Library/Application Support/Claude/claude_desktop_config.json`, Windows: `%APPDATA%\Claude\claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "setpiece": {
      "command": "python3",
      "args": ["-m", "setpiece.mcp_server"],
      "env": {
        "PYTHONPATH": "/opt/setpiece",
        "SETPIECE_OUT": "/Users/me/setpiece_out",
        "SETPIECE_THREADS": "8"
      }
    }
  }
}
```

Use the absolute path of the interpreter as `command` (for example `/opt/setpiece/.venv/bin/python`) when Setpiece's Python
packages live in a virtual environment. Restart Claude Desktop after editing the file.

### Claude Code

Either add the server from the command line:

```sh
claude mcp add --env PYTHONPATH=/opt/setpiece --env SETPIECE_OUT=/opt/setpiece/setpiece_out setpiece -- python3 -m setpiece.mcp_server
```

or commit a project-scoped `.mcp.json` in the repository root (the same shape as `mcp/setpiece.mcp.json` in this repository):

```json
{
  "mcpServers": {
    "setpiece": {
      "command": "python3",
      "args": ["-m", "setpiece.mcp_server"],
      "env": { "PYTHONPATH": "/opt/setpiece", "SETPIECE_OUT": "/opt/setpiece/setpiece_out", "SETPIECE_THREADS": "4" }
    }
  }
}
```

`claude mcp list` shows the connection state; inside a session `/mcp` lists the tools.

### Any other stdio client

Spawn the process, write one JSON object per line to its stdin, read one per line from its stdout:

```python
import json, subprocess
p = subprocess.Popen(["python3", "-m", "setpiece.mcp_server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                     env={"PATH": "/usr/bin:/bin", "PYTHONPATH": "/opt/setpiece", "SETPIECE_OUT": "/tmp/setpiece_out"})
def rpc(id, method, params=None):
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}}) + "\n"); p.stdin.flush()
    while True:
        msg = json.loads(p.stdout.readline())
        if msg.get("id") == id:          # skip notifications/progress
            return msg
rpc(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "me", "version": "1"}})
p.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n'); p.stdin.flush()
r = rpc(2, "tools/call", {"name": "setpiece_quick", "arguments": {"models": ["/data/part.glb"], "quality": "preview"}})
for block in r["result"]["content"]:
    print(block["type"], block.get("text", "")[:200] or "%d base64 chars" % len(block["data"]))
```

`tests/mcp_client_test.py` is a complete client of this kind (handshake, every tool, error cases).

The same three lines work from a shell:

```sh
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"sh","version":"1"}}}' \
              '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
              '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' | PYTHONPATH=/opt/setpiece python3 -m setpiece.mcp_server
```

## Environment

| variable | default | meaning |
|---|---|---|
| `SETPIECE_OUT` | `./setpiece_out` (relative to the server's working directory) | The only directory the server writes to: images, resolved scenes, AOV buffers, turntable frames, `logs/`. Output names given by the caller are re-rooted here. |
| `SETPIECE_CORE` | `<setpiece dir>/build/setpiece_core` | Path of the core binary. |
| `SETPIECE_THREADS` | `2` | Render threads. Set it to the number of cores you want Setpiece to use. |
| `SETPIECE_MCP_TIMEOUT` | `900` | Default per-call timeout in seconds when a call has no `timeout_s`. |
| `SETPIECE_MCP_IMAGE_MAX` | `1024` | Long side of the PNG preview returned inline. |
| `SETPIECE_MCP_KEEP_AOVS` | `3` | How many recent renders keep their AOV buffers (about 60 bytes per pixel each) for instant `setpiece_post`. |

Model and scene paths in tool arguments are read from wherever they point (absolute, or relative to the server's
working directory). Clients often start servers in an arbitrary directory: prefer absolute paths.

## Tools

Every tool returns `content`: first a `text` block holding one JSON object (or plain text for `setpiece_spec`), then, for
tools that produce a picture, an `image` block (`image/png`, base64, long side <= 1024 px). The full-resolution file is
named in the JSON (`image`), as is the per-call log file (`log`).

| tool | arguments | returns | typical time |
|---|---|---|---|
| `setpiece_spec` | `topic?`, `term?` | the built-in manual as text (same as `setpiece spec`) | instant |
| `setpiece_info` | `model`, `all_nodes?` | triangles, bbox, size, nodes, materials, auto-assignment, suggested shots | 0.1-3 s |
| `setpiece_render` | `scene` (object or file path), `quality?`, `overrides?`, `qa?`, `timeout_s?` | result JSON (image path, size, timings, camera, materials, `qa`, `warnings`, `core_scene`) + image | preview 1-3 s, draft 5-20 s, standard 1-3 min, final 3-15 min |
| `setpiece_quick` | `models[]`, `shot?`, `view?`, `stage?`, `lighting?`, `look?`, `size?`, `quality?` (default draft), `output?`, `overrides?`, `timeout_s?` | same as `setpiece_render` | 5-20 s at draft |
| `setpiece_check` | `image_or_prefix`, `verbose?`, `intent?`, `timeout_s?` | QA report: `qa {ok, score, issues[code, severity, message, fix], metrics}` | ~1 s (re-traces if the AOVs are gone) |
| `setpiece_post` | `core_scene`, `post_overrides`, `output?`, `timeout_s?` | new image path, the post block used, `retraced` flag + image | 0.2-2 s |
| `setpiece_materials` | `query?`, `params?` | matching material presets with one-line docs and tags | instant |
| `setpiece_presets` | `kind`: shots, stages, rigs, envs, looks, effects, sets; `query?` | `{name: one-line doc}` | instant |
| `setpiece_sheet` | `images[]`, `labels?`, `cols?`, `cell?`, `output?` | sheet path, grid + image | < 1 s |
| `setpiece_turntable` | `scene`, `frames?` (24), `fps?` (24), `quality?`, `overrides?`, `output?`, `timeout_s?` (3600) | mp4/gif path, frames directory + contact sheet of 6 frames as image | frames x one render |

Notes on behaviour:

- **Draft renders are smaller than asked.** `draft` renders at half and `preview` at a third of the requested size
  (see `setpiece_spec('quality')`); the result's `size` is what was actually rendered.
- **`setpiece_post` needs AOVs.** The MCP render tools keep them by default (`keep_aovs: true` unless the scene says
  otherwise) for the last `SETPIECE_MCP_KEEP_AOVS` renders. For an older render `setpiece_post` traces the scene again, says
  `"retraced": true`, and keeps the new AOVs.
- **`overrides`** are dotted scene keys, the MCP equivalent of `--set`: `{"view.azimuth": 60, "stage": "gloss_black"}`.
- **QA findings are not errors.** A render whose QA reports problems still returns `isError: false` with the image; read
  `qa.issues[].fix`. `exit_code` 3 in the JSON mirrors the CLI's "rendered, QA errors remain".

## Errors

- A problem the caller can fix (unknown key, missing file, bad value, failed render, timeout) is a normal tool result
  with `isError: true`; its text is `{"ok": false, "error": {"message", "code", "valid", "did_you_mean", "fix",
  "log", "log_tail"}}`, with the same message the `setpiece` command line would give. The server keeps running.
- Protocol-level problems use JSON-RPC errors: `-32700` parse error, `-32600` invalid request, `-32601` unknown method,
  `-32602` unknown tool or malformed params, `-32002` unknown resource.
- Arguments are checked against each tool's `inputSchema` (types, required, enums, ranges); unknown argument names are
  rejected with a "did you mean".

## Long renders, timeouts, cancellation

- Requests are handled strictly one at a time, in arrival order. A second `tools/call` waits for the first.
- Each render runs in a child process in its own process group. When `timeout_s` (default `SETPIECE_MCP_TIMEOUT`, 900 s;
  3600 s for turntables) expires, the whole group is killed and the call returns `isError: true` with the log tail.
- `notifications/cancelled` with the `requestId` of the running call kills it the same way; per the protocol no
  response is then sent for that request. Closing stdin stops the server and any running render.
- If the request carries `_meta.progressToken`, the server sends `notifications/progress` about every 3 s with the
  elapsed seconds and the tracer's last log line.
- Nothing but protocol messages is ever written to stdout: the server points file descriptor 1 at stderr for itself
  and its children and keeps a private handle for the protocol. Tracer output goes to `SETPIECE_OUT/logs/<tool>_<time>.log`.

## Resources

| URI | content |
|---|---|
| `setpiece://spec/<topic>` | a manual topic as `text/plain` (`overview`, `scene`, `shots`, `stages`, `sets`, `lighting`, `environments`, `materials`, `procs`, `effects`, `looks`, `post`, `quality`, `qa`, `core`, ...: whatever `setpiece spec` lists); `setpiece://spec/<topic>/<term>` details one entry |
| `setpiece://docs/<file>` | a Markdown file from `docs/` (`SCENE_SPEC.md`, `LIGHTING.md`, `POST.md`, `QA.md`, ...) |

`resources/list` enumerates both sets; `resources/templates/list` gives the two URI templates.

## A typical session

1. `setpiece_spec()` then `setpiece_spec(topic="scene")`.
2. `setpiece_info(model="/data/part.glb")`: note node and material names, `unmatched_materials`, `suggest.shots`.
3. `setpiece_quick(models=["/data/part.glb"], quality="preview")`: look at the image, read `qa.issues` and `warnings`.
4. `setpiece_presets(kind="stages")`, `setpiece_presets(kind="rigs")`, `setpiece_materials(query="anodized")`: pick names.
5. `setpiece_render(scene={...}, quality="draft")`: iterate; use `overrides` for one-key changes.
6. `setpiece_post(core_scene=..., post_overrides={"exposure": 0.4, "look": "..."})`: grade without tracing again.
7. `setpiece_sheet(images=[...])`: compare candidates in one picture; then `setpiece_render(..., quality="final")`.

## Testing

```sh
python3 tests/mcp_client_test.py [model.glb]      # spawns the server; about 120 checks, well under a minute on an idle machine
SETPIECE_TEST_TURNTABLE=1 python3 tests/mcp_client_test.py model.glb     # also renders a 6-frame turntable
```

The returned images are saved as `returned_*.png` in `SETPIECE_OUT` (default `out/mcp_test/`).
