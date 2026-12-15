# Example scenes

The scene files that made the pictures in the [README](../README.md) and the [gallery](../docs/GALLERY.md). Each
one is a complete example of the lighting and material choices behind a finished image. Render any of them with

```sh
python3 -m setpiece render scenes/camera/hero.json
python3 -m setpiece render scenes/camera/hero.json --quality draft     # a quick look first
```

They are set to final quality with a time limit of one to four minutes. Images are written to `out/showcase/`.
The bust scenes need the two large models: `sh scripts/fetch_models.sh`.

| folder | scenes |
|---|---|
| `camera/` | `hero`, `section`, `exploded`, `front_glass`, `top_plate`, `rear` |
| `m16/` | `hero`, `exploded`, `profile_left`, `profile_right`, `detail_receiver`, `atmosphere` |
| `bust/` | `hero`, `front`, `profile`, `face_closeup`, `gallery`, `backlit_translucency`, and the same views of the second bust (`*_bust_b`) |

`camera/_build.py`, `bust/_build.py` and `m16/gen_scenes.py` are the scripts that wrote these files. For short
starter scenes, see [`examples/`](../examples).
