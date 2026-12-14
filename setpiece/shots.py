"""Shot presets: named camera intents. Each preset gives default view / lens / stage / lighting / look suggestions;
anything in the scene's own `view`, `stage`, `lighting`, `look` overrides it.

View conventions (world Z up, subject front faces -Y):
  azimuth   degrees around the subject, 0 = camera in front (-Y side), +90 = camera on the +X side, 180 = behind.
            Names: front, back, left, right, broadside (look along the subject's thinnest horizontal axis: the
            largest silhouette), broadside_back, end (look along the longest horizontal axis), section (face the cut).
  elevation degrees above the horizon (90 = straight down).
  fill      fraction of the frame (the tighter of width/height) the subject's projected bounds occupy.
  dof       deep (everything sharp) | natural (slight falloff) | shallow (macro look); or give `fstop` explicitly.
"""

AZIMUTH_NAMES = ["front", "back", "left", "right", "broadside", "broadside_back", "end", "end_back", "section"]
DOF_NAMES = ["deep", "natural", "shallow"]
SIZE_NAMES = {"landscape": [1800, 1200], "portrait": [1200, 1500], "square": [1400, 1400], "wide": [1920, 1080], "tall": [1080, 1920]}

SHOTS = {
    "hero": {"doc": "Signature product shot: front three-quarter from slightly above, 85 mm, natural depth of field.",
             "view": {"azimuth": 35, "elevation": 18, "fill": 0.80, "focal_mm": 85, "dof": "natural"},
             "stage": "seamless_grey", "lighting": "product_dark", "look": "product_clean"},
    "three_quarter": {"doc": "Neutral documentation three-quarter view, higher and more open than hero, everything sharp.",
                      "view": {"azimuth": 45, "elevation": 28, "fill": 0.82, "focal_mm": 70, "dof": "deep"},
                      "stage": "seamless_grey", "lighting": ["softbox_key", "three_point", "studio_soft"], "look": "neutral"},
    "catalog_profile": {"doc": "Dead-on side view of the largest silhouette with a 200 mm (near-orthographic) lens; catalogue / spec-sheet look.",
                        "view": {"azimuth": "broadside", "elevation": 0, "fill": 0.86, "focal_mm": 200, "dof": "deep"},
                        "stage": "seamless_white", "lighting": ["product_white", "light_tent", "catalog_even"], "look": ["catalog_white", "catalog"]},
    "front": {"doc": "Straight-on front elevation (camera on the -Y side), long lens.",
              "view": {"azimuth": 0, "elevation": 3, "fill": 0.82, "focal_mm": 135, "dof": "deep"},
              "stage": "seamless_grey", "lighting": ["softbox_key", "three_point", "studio_soft"], "look": "neutral"},
    "back": {"doc": "Straight-on rear elevation (camera on the +Y side), long lens.",
             "view": {"azimuth": 180, "elevation": 3, "fill": 0.82, "focal_mm": 135, "dof": "deep"},
             "stage": "seamless_grey", "lighting": ["softbox_key", "three_point", "studio_soft"], "look": "neutral"},
    "side": {"doc": "Straight-on right side elevation (camera on the +X side), long lens.",
             "view": {"azimuth": 90, "elevation": 3, "fill": 0.82, "focal_mm": 135, "dof": "deep"},
             "stage": "seamless_grey", "lighting": ["softbox_key", "three_point", "studio_soft"], "look": "neutral"},
    "top_down": {"doc": "Plan view from directly above; the subject is laid on its largest flat side, long axis horizontal.",
                 "view": {"azimuth": "broadside", "elevation": 90, "fill": 0.80, "focal_mm": 100, "dof": "deep"},
                 "lay_flat": True, "stage": "seamless_grey", "lighting": ["top_down_soft", "softbox_key", "studio_soft"], "look": "neutral"},
    "bench_flatlay": {"doc": "Subject lying on its side on a workbench, shot from above at an angle (editorial flat-lay).",
                      "view": {"azimuth": "broadside", "azimuth_offset": 12, "elevation": 58, "fill": 0.78, "focal_mm": 60, "dof": "natural"},
                      "lay_flat": True, "stage": "bench_dark", "lighting": ["bench_tungsten", "product_dark"], "look": "product_clean"},
    "low_angle": {"doc": "Dramatic low three-quarter view looking slightly up at the subject, wider lens.",
                  "view": {"azimuth": 30, "elevation": -4, "fill": 0.84, "focal_mm": 40, "dof": "natural"},
                  "stage": "seamless_charcoal", "lighting": "product_dark", "look": ["product_dark", "moody"]},
    "macro": {"doc": "Close detail on `view.look_at` (node regex; default: the whole subject at 2.2x) with shallow depth of field.",
              "view": {"azimuth": 30, "elevation": 22, "fill": 0.9, "focal_mm": 100, "dof": "shallow", "zoom": 2.2},
              "stage": "seamless_grey", "lighting": "product_dark", "look": ["macro_crisp", "product_clean"]},
    "exploded": {"doc": "Exploded assembly view: parts pushed apart (explode defaults to \"auto\"), three-quarter, everything sharp.",
                 "view": {"azimuth": 38, "elevation": 22, "fill": 0.86, "focal_mm": 100, "dof": "deep"},
                 "explode": "auto", "stage": "seamless_grey", "lighting": ["softbox_key", "three_point", "studio_soft"], "look": "neutral"},
    "section": {"doc": "Capped cutaway: the half facing the camera is removed (section defaults to axis \"auto\"), camera faces the cut.",
                "view": {"azimuth": "section", "azimuth_offset": 18, "elevation": 12, "fill": 0.82, "focal_mm": 100, "dof": "deep"},
                "section": {"axis": "auto"}, "stage": "seamless_grey", "lighting": ["softbox_key", "three_point", "studio_soft"], "look": "neutral"},
    "turntable": {"doc": "Framing that stays constant while the subject spins about its vertical axis (used by `setpiece turntable` / animation.turntable).",
                  "view": {"azimuth": 30, "elevation": 14, "fill": 0.80, "focal_mm": 85, "dof": "deep"},
                  "sweep": True, "stage": "seamless_grey", "lighting": ["softbox_key", "three_point", "studio_soft"], "look": "neutral"},
    "portrait": {"doc": "Busts and statues: eye-level, slight three-quarter, 100 mm, upright 4:5 frame, soft falloff behind the face.",
                 "view": {"azimuth": 22, "elevation": 2, "fill": 0.84, "focal_mm": 100, "dof": "natural"},
                 "size": [1200, 1500], "stage": "seamless_black", "lighting": ["rembrandt", "portrait_rembrandt"], "look": ["museum", "portrait"]},
    "detail_grid": {"doc": "Grid of macro crops, one per entry of `view.targets` (node regexes; default: the 4 largest distinct parts).",
                    "view": {"azimuth": 30, "elevation": 22, "fill": 0.9, "focal_mm": 100, "dof": "natural"},
                    "grid": True, "stage": "seamless_grey", "lighting": "product_dark", "look": "product_clean"},
    "glamour_glass": {"doc": "Lenses and glass: dark reflective stage, strip lights, low three-quarter so the coatings and elements catch reflections.",
                      "view": {"azimuth": 32, "elevation": 14, "fill": 0.76, "focal_mm": 90, "dof": "natural"},
                      "stage": "gloss_black", "lighting": ["strip_pair", "glass_strips"], "look": ["product_dark", "glamour"]},
    "high_angle": {"doc": "Three-quarter from well above (45 degrees): shows the top surfaces and layout.",
                   "view": {"azimuth": 35, "elevation": 45, "fill": 0.82, "focal_mm": 70, "dof": "deep"},
                   "stage": "seamless_grey", "lighting": ["softbox_key", "three_point", "studio_soft"], "look": "neutral"},
    "rear_three_quarter": {"doc": "Three-quarter view from behind.",
                           "view": {"azimuth": 145, "elevation": 18, "fill": 0.80, "focal_mm": 85, "dof": "natural"},
                           "stage": "seamless_grey", "lighting": "product_dark", "look": "product_clean"},
}

VIEW_KEYS = {
    "azimuth": "degrees or name (%s); 0 = camera in front (-Y side), 90 = +X side" % ", ".join(AZIMUTH_NAMES),
    "azimuth_offset": "degrees added to a named azimuth",
    "elevation": "degrees above the horizon, -30..90 (90 = straight down)",
    "fill": "0.05..1.5 fraction of the frame the subject (or look_at target) fills; default from the shot",
    "zoom": "extra magnification about the framing centre (2 = twice as close)",
    "focal_mm": "lens focal length on a 36x24 mm sensor (24 wide .. 85 portrait .. 200 flat)",
    "fstop": "explicit aperture (1.4 .. 64); overrides dof",
    "dof": "deep | natural | shallow (aperture chosen automatically for the subject size)",
    "focus_on": "node regex or [x,y,z]: focus on the nearest visible point of it (default: the subject's visible front third)",
    "look_at": "node regex or [x,y,z]: frame this instead of the whole subject",
    "targets": "detail_grid only: list of node regexes, one crop each",
    "roll": "camera roll in degrees",
    "ortho": "true = orthographic camera",
    "offset": "[x, y] shift of the subject in the frame as a fraction of the frame (-0.5..0.5), e.g. [0.15, 0] for copy space on the left",
    "prepass": "false = skip the tiny silhouette/depth pre-pass (framing then uses bounding boxes only)",
}


def names():
    return list(SHOTS.keys())


def get(name):
    return SHOTS.get(name)
