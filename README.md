# Setpiece showcase models (large files)

This branch holds the two marble bust models that are too large for the `main` branch of
[Setpiece](https://github.com/nullstate-io/setpiece). From a checkout of `main`, fetch them with

```sh
sh scripts/fetch_models.sh
```

| file | size | what |
|---|---|---|
| `models/bust_a/bust_a.glb` | 49 MB | marble bust, signed-distance sculpt (`models/bust_a/sculpt_bust.py` on `main`) |
| `models/bust_b/bust_b.glb` | 40 MB | marble bust, mesh sculpt on the MediaPipe canonical face (`models/bust_b/sculpt_bust.py` on `main`) |

Licences and attribution: see `NOTICE.md`.
