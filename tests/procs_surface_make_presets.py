#!/usr/bin/env python3
"""Generator for setpiece/data/materials_surface.json (the surface-family material presets).

    python3 tests/procs_surface_make_presets.py      # rewrites the JSON, prints the preset count

The JSON is what the front end reads; edit this script (not the JSON) to keep the families consistent, then run
tests/procs_surface_presets.py. Colours are linear RGB; radii / sizes are metres at real-world scale.
"""
import os
OUT_JSON = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "setpiece", "data", "materials_surface.json")
import json, collections
M = collections.OrderedDict()
def add(name, doc, tags, match, base, metallic, rough, procs, **extra):
    assert name not in M, name
    assert len(procs) <= 6, name
    p = {"base": base, "metallic": metallic, "roughness": rough}; p.update(extra); p["procs"] = procs
    M[name] = {"doc": doc, "tags": tags, "match": match, "params": p}
def L(t, **kw): d = {"type": t}; d.update(kw); return d
RE = lambda r=0.0003: L("round_edges", radius=r)
def EW(amount, color=None, radius=0.0008, **kw):
    d = L("edge_wear", amount=amount, radius=radius, **kw)
    if color is not None: d["color"] = color
    return d
GR = lambda a=0.4, **kw: L("grime", amount=a, **kw)
SC = lambda d=0.3, **kw: L("scratches", density=d, **kw)
FP = lambda a=0.3, **kw: L("fingerprints", amount=a, **kw)
STEEL=[0.56,0.57,0.58]; ALU=[0.91,0.92,0.92]; BRASS=[0.89,0.68,0.3]; BRONZE=[0.7,0.45,0.24]; COPPER=[0.95,0.58,0.42]
GOLD=[1.0,0.74,0.32]; SILVER=[0.96,0.95,0.92]; CHROME=[0.55,0.56,0.57]; NICKEL=[0.66,0.61,0.53]; TI=[0.54,0.5,0.45]

# ---- engraving / marking fills (most specific names first) ----
for n, c, d in [("white", [0.86,0.86,0.82], "white"), ("red", [0.6,0.03,0.02], "red"), ("yellow", [0.85,0.6,0.05], "yellow"),
                ("black", [0.02,0.02,0.02], "black"), ("orange", [0.85,0.25,0.03], "orange"), ("green", [0.05,0.4,0.1], "green"), ("blue", [0.03,0.15,0.55], "blue")]:
    add(f"paint_{n}_fill", f"{d} enamel paint filled into engravings, scale marks and lettering", ["paint", "fill", "marking", n],
        [f"paint_?{n}_?fill", f"{n}_?(fill|enamel|marking|lettering|engrav)", f"(fill|marking|lettering|engrav).*{n}"], c, 0, 0.35, [L("enamel_fill", color=c)])
add("paint_lume_fill", "pale green luminous paint for sight dots and dial marks (glows faintly)", ["paint", "fill", "marking", "emissive"],
    ["lume", "tritium", "luminous"], [0.75,0.85,0.6], 0, 0.45, [L("enamel_fill", color=[0.75,0.85,0.6], glow=0.15, dirt=0.05)])

# ---- steels ----
add("parkerized_new", "factory-fresh manganese-phosphate (parkerized) steel, lightly oiled, crisp softly rounded edges", ["metal", "steel", "coating", "firearm", "matte"],
    ["parkeriz.*new", "new.*parkeriz"], [0.055,0.06,0.055], 0.55, 0.62, [L("parkerized", oil=0.3), RE(0.0003), EW(0.1, burnish=0.6, scuff=0), GR(0.2)])
add("parkerized_worn", "service-worn parkerized steel: bright rubbed edges, scratches, grime in the corners (issued pistol / rifle look)", ["metal", "steel", "coating", "firearm", "worn"],
    ["parkeriz.*(worn|used|old)", "(worn|used|old).*parkeriz"], [0.055,0.06,0.055], 0.55, 0.62,
    [L("parkerized", mottle=0.45, oil=0.3), RE(0.0004), EW(0.5, radius=0.0009), SC(0.3, reveal=0.25), GR(0.5)])
add("parkerized_grey", "zinc-phosphate parkerizing: lighter neutral grey, dry and chalky", ["metal", "steel", "coating", "firearm", "matte"],
    ["parkeriz.*(grey|gray|zinc)", "zinc_?phosphate"], [0.13,0.135,0.13], 0.45, 0.66,
    [L("parkerized", color=[0.13,0.135,0.13], tint2=[0.14,0.13,0.115], metallic=0.45, roughness=0.66, oil=0.1), RE(0.0003), EW(0.25), GR(0.35)])
add("steel_phosphate_dark", "dark black-grey phosphate / black-oxide finish on steel small parts and bolts, slightly oily", ["metal", "steel", "coating", "firearm", "dark"],
    ["phosphate.*(dark|black)", "(dark|black).*phosphate", "manganese"], [0.03,0.032,0.032], 0.6, 0.56,
    [L("parkerized", color=[0.03,0.032,0.032], tint2=[0.036,0.032,0.028], roughness=0.56, metallic=0.6, oil=0.45, mottle=0.3), RE(0.0003), EW(0.3, radius=0.0007), GR(0.4)])
add("parkerized_steel", "standard parkerized steel with honest light wear: the default finish for military steel parts", ["metal", "steel", "coating", "firearm"],
    ["parkeriz", "phosphate"], [0.055,0.06,0.055], 0.55, 0.62,
    [L("parkerized"), RE(0.0004), EW(0.3, radius=0.0008), SC(0.15, reveal=0.2), GR(0.4)])
add("steel_blued_worn", "blued steel with holster wear: silvered edges, fine scratches, fingerprints", ["metal", "steel", "blued", "worn", "firearm"],
    ["blu(ed|ing).*(worn|used|old)", "(worn|used|old).*blu(ed|ing)"], [0.016,0.02,0.034], 1, 0.15,
    [L("blued_steel", polish=0.7, plum=0.25), RE(0.0003), EW(0.45, color=[0.5,0.5,0.52], roughness=0.22, burnish=0.7), SC(0.35, reveal=0.3, roughness=0.25), GR(0.3), FP(0.3)])
add("steel_blued_matte", "matte bead-blasted blued steel (modern service pistols, sights)", ["metal", "steel", "blued", "matte"],
    ["blu(ed|ing).*matte", "matte.*blu(ed|ing)", "^sights?$", "black_?oxide"], [0.02,0.022,0.03], 1, 0.42,
    [L("blued_steel", polish=0.15, sheen=0.3, polish_lines=0), L("sandblasted", depth=0.3, roughness=-1), RE(0.0003), EW(0.15, color=[0.45,0.45,0.47]), GR(0.25)])
add("steel_fire_blue", "bright peacock fire-blued steel for screws, pins and small parts", ["metal", "steel", "blued", "fastener"],
    ["fire_?blue", "nitre_?blue"], [0.03,0.08,0.3], 1, 0.1,
    [L("blued_steel", color=[0.03,0.08,0.3], sheen_color=[0.2,0.12,0.45], polish=0.9, plum=0.3), RE(0.0002)])
add("steel_blued", "polished hot-blued steel: deep blue-black with blue sheen (revolvers, barrels, blades)", ["metal", "steel", "blued"],
    ["blu(ed|ing)"], [0.016,0.02,0.034], 1, 0.15, [L("blued_steel"), RE(0.0003), EW(0.08, color=[0.45,0.45,0.48], scuff=0), FP(0.2)])
add("stainless_brushed", "brushed stainless steel with a linear grain", ["metal", "steel", "stainless", "brushed"],
    ["stainless.*(brush|satin)", "(brush|satin).*stainless", "(brush|satin).*steel", "steel.*(brush|satin)"], [0.6,0.6,0.6], 1, 0.3,
    [L("brushed_metal", color=[0.6,0.6,0.6]), RE(0.0003), FP(0.15)])
add("stainless_polished", "mirror-polished stainless steel with hairlines", ["metal", "steel", "stainless", "polished"],
    ["stainless.*polish", "polish.*stainless", "polish.*steel", "steel.*(polish|bright)", "^barrel$"], [0.62,0.62,0.62], 1, 0.07,
    [L("polished_metal", color=[0.62,0.62,0.62], roughness=0.07), RE(0.0003), FP(0.2)])
add("stainless_bead_blasted", "bead-blasted matte stainless steel", ["metal", "steel", "stainless", "matte"],
    ["stainless.*(blast|matte)", "(blast|matte).*stainless", "stainless"], [0.56,0.56,0.57], 1, 0.5,
    [L("sandblasted", color=[0.56,0.56,0.57], metallic=1, roughness=0.5), RE(0.0003), EW(0.15, color=[0.62,0.62,0.63], roughness=0.25)])
add("tool_steel_ground", "surface-ground hardened tool steel: fine straight grinding lines, bright", ["metal", "steel", "machined"],
    ["tool_?steel", "ground_?steel", "hardened"], [0.5,0.5,0.52], 1, 0.22,
    [L("machined", color=[0.5,0.5,0.52], mode=1, pitch=0.00006, depth=0.3, roughness=0.22), RE(0.0002), L("oil_film", amount=0.25, iridescence=0.1)])
add("steel_machined", "freshly turned / milled bare steel with visible tool marks", ["metal", "steel", "machined"],
    ["steel.*(machin|turned|milled)", "(machin|turned|milled).*steel", "steel_?bare", "bare_?steel"], STEEL, 1, 0.28,
    [L("machined", color=STEEL), RE(0.0002)])
add("steel_stamped", "cold-rolled pressed sheet steel, lightly oiled (magazine bodies, brackets, AK-style receivers)", ["metal", "steel", "sheet"],
    ["stamp", "sheet_?(steel|metal)", "^mag(azine)?$"], [0.42,0.43,0.45], 1, 0.38,
    [L("stamped_steel", color=[0.42,0.43,0.45]), RE(0.0004), SC(0.25, reveal=0, roughness=0.5), GR(0.3)])
add("steel_rusty", "neglected steel: heavy patchy rust over dark worn metal", ["metal", "steel", "rust", "worn"],
    ["rust", "corrod"], [0.3,0.3,0.31], 1, 0.45,
    [L("stamped_steel", color=[0.2,0.2,0.21], roughness=0.5, scale=0.5), RE(0.0005), L("rust", amount=0.6), GR(0.5, oily=0.1), L("dust", amount=0.25)])
add("cast_iron", "dark grey sand-cast iron with a rough pebbly skin", ["metal", "iron", "cast"],
    ["cast_?iron", "iron"], [0.17,0.17,0.18], 1, 0.6,
    [L("cast_metal", color=[0.17,0.17,0.18], roughness=0.6, size=0.0012, depth=0.7), RE(0.001), L("rust", amount=0.12, edge_bias=0.2), GR(0.3, oily=0.2)])
add("steel_galvanized", "hot-dip galvanized steel with zinc spangle", ["metal", "steel", "zinc", "coating"],
    ["galvan", "zinc_?(coat|dip)"], [0.66,0.69,0.72], 1, 0.3, [L("galvanized"), RE(0.0005)])
add("steel_case_hardened", "colour case-hardened steel: mottled straw, blue and grey temper colours", ["metal", "steel", "heat"],
    ["case_?harden"], [0.45,0.45,0.48], 1, 0.2,
    [L("polished_metal", color=[0.48,0.48,0.5], roughness=0.16), L("heat_tint", axis=[0,0,0], length=0.012, wobble=3.0, peak=0.9, amount=0.8), RE(0.0003)])

# ---- fasteners ----
add("screw_black_oxide", "black-oxide steel screws, pins and bolts with bright worn slot edges", ["metal", "steel", "fastener", "dark"],
    ["screw.*black", "black.*screw", "bolt.*black", "^screws?$", "^pins?$", "fastener"], [0.025,0.026,0.03], 1, 0.35,
    [L("blued_steel", color=[0.02,0.021,0.025], polish=0.35, sheen=0.25, polish_lines=0), RE(0.0002), EW(0.4, radius=0.0005, color=[0.5,0.5,0.52], scuff=0), GR(0.5, radius=0.0012)])
add("screw_zinc", "bright zinc-plated steel fasteners", ["metal", "steel", "fastener", "zinc"],
    ["screw.*zinc", "zinc.*(screw|plat)", "zinc"], [0.72,0.75,0.8], 1, 0.22,
    [L("polished_metal", color=[0.72,0.75,0.8], roughness=0.2, haze=0.7, scratches=0.2), RE(0.0002), GR(0.3, radius=0.001)])
add("screw_stainless", "stainless steel fasteners with a turned finish", ["metal", "steel", "fastener", "stainless"],
    ["screw.*(stainless|steel|silver)", "(stainless|steel).*screw", "bolt_?(head|steel)", "^bolts?$", "rivet"], [0.6,0.6,0.61], 1, 0.25,
    [L("machined", color=[0.6,0.6,0.61], pitch=0.00008, depth=0.25, roughness=0.24), RE(0.0002), GR(0.3, radius=0.001)])
add("spring_steel", "dark oil-tempered spring steel wire and leaf springs", ["metal", "steel", "spring"],
    ["spring"], [0.12,0.125,0.14], 1, 0.3,
    [L("blued_steel", color=[0.1,0.105,0.125], polish=0.5, sheen=0.3, plum=0.3), L("oil_film", amount=0.3, iridescence=0.15)])

# ---- aluminium ----
ANO = {"black": ([0.018,0.018,0.02], "black"), "red": ([0.5,0.02,0.02], "red"), "blue": ([0.02,0.08,0.45], "blue"),
       "gold": ([0.75,0.5,0.12], "gold / champagne"), "green": ([0.07,0.13,0.05], "olive green"), "bronze": ([0.2,0.13,0.07], "bronze")}
add("anodized_black_worn", "worn black anodized aluminium: silver aluminium showing on edges, scuffs and scratches", ["metal", "aluminium", "anodized", "worn", "black"],
    ["anodi[sz]ed.*(worn|used)", "(worn|used).*anodi[sz]ed"], [0.018,0.018,0.02], 0.9, 0.42,
    [L("anodized", fade=0.12), RE(0.0003), EW(0.45, color=[0.75,0.76,0.78], roughness=0.3, scuff=0.2), SC(0.3, color=[0.7,0.71,0.73], reveal=0.5), GR(0.4)])
add("anodized_black_matte", "matte bead-blasted black hard-anodized aluminium (mil-spec type III receivers, optics)", ["metal", "aluminium", "anodized", "matte", "black"],
    ["anodi[sz]ed.*black.*matte", "matte.*anodi[sz]ed", "anodi[sz]ed.*matte", "hard_?coat", "hard_?anodi"], [0.024,0.024,0.026], 0.85, 0.55,
    [L("anodized", color=[0.024,0.024,0.026], roughness=0.55, metallic=0.85, blast=0.7, lines=0.12), RE(0.0003), EW(0.12, color=[0.7,0.71,0.73], scuff=0), GR(0.3)])
add("anodized_grey", "dark charcoal-grey anodized aluminium, satin (grey-black receivers, magazines, lens barrels)", ["metal", "aluminium", "anodized", "grey"],
    ["anodi[sz]ed.*(grey|gray)", "(grey|gray).*anodi[sz]ed", "alumin.*(grey|gray)", "(grey|gray).*alumin"], [0.06,0.062,0.066], 0.9, 0.45,
    [L("anodized", color=[0.06,0.062,0.066], roughness=0.45, blast=0.45, lines=0.2), RE(0.0003), EW(0.15, color=[0.72,0.73,0.75], scuff=0), GR(0.3)])
add("anodized_silver", "clear (natural) anodized aluminium: pale satin silver", ["metal", "aluminium", "anodized", "silver"],
    ["anodi[sz]ed.*(silver|clear|natural)", "(silver|clear|natural).*anodi[sz]ed"], [0.75,0.76,0.77], 1, 0.38,
    [L("anodized", color=[0.75,0.76,0.77], metallic=1, roughness=0.38), RE(0.0003), FP(0.15)])
for n, (c, d) in ANO.items():
    add(f"anodized_{n}", f"{d} dyed anodized aluminium, satin with faint machining lines", ["metal", "aluminium", "anodized", n],
        [f"anodi[sz]ed.*{n}", f"{n}.*anodi[sz]ed"] + (["anodi[sz]"] if n == "black" else []), c, 0.9, 0.4, [L("anodized", color=c), RE(0.0003), EW(0.06, color=[0.75,0.76,0.78], scuff=0), FP(0.15)])
add("aluminum_machined", "bare machined aluminium with fine tool marks", ["metal", "aluminium", "machined"],
    ["alumin.*(machin|bare|raw|turned|milled)", "(machin|bare|raw).*alumin"], ALU, 1, 0.28, [L("machined", color=ALU, pitch=0.00015), RE(0.0002)])
add("aluminum_cast", "as-cast aluminium: pale grey pebbly skin", ["metal", "aluminium", "cast"],
    ["alumin.*cast", "cast.*alumin", "die_?cast"], [0.72,0.73,0.74], 1, 0.5, [L("cast_metal", color=[0.72,0.73,0.74], size=0.0005, pits=0.15), RE(0.0008), GR(0.3, oily=0.1)])
add("aluminum_brushed", "brushed aluminium with a linear satin grain", ["metal", "aluminium", "brushed"],
    ["alumin.*(brush|satin)", "(brush|satin).*alumin"], ALU, 1, 0.3, [L("brushed_metal", color=[0.88,0.89,0.9]), RE(0.0003), FP(0.15)])
add("aluminum_polished", "polished aluminium", ["metal", "aluminium", "polished"],
    ["alumin.*polish", "polish.*alumin"], ALU, 1, 0.06, [L("polished_metal", color=ALU, roughness=0.06, haze=0.4), RE(0.0003), FP(0.2)])
add("aluminum_bead_blasted", "bead-blasted bare aluminium: soft pale matte", ["metal", "aluminium", "matte"],
    ["alumin.*(blast|matte)", "alumin", "aluminium", "aluminum"], [0.8,0.81,0.82], 1, 0.5, [L("sandblasted", color=[0.8,0.81,0.82], metallic=1, roughness=0.5), RE(0.0003)])

# ---- chrome / nickel ----
add("chrome_satin", "satin (silver) chrome plate over brass or aluminium: bright fine-brushed, as on classic camera top plates and lens rings", ["metal", "chrome", "satin", "camera"],
    ["(satin|silver|matte|brush).*chrome", "chrome.*(satin|silver|matte|brush)"], [0.72,0.73,0.74], 1, 0.3,
    [L("brushed_metal", color=[0.72,0.73,0.74], roughness=0.3, anisotropy=0.35, streak_var=0.2, streak_width=0.00006), RE(0.0003), FP(0.15)])
add("chrome_worn", "chrome plate with pitting, scratches and brassing at the edges", ["metal", "chrome", "worn"],
    ["chrome.*(worn|old|pitted)", "(worn|old|pitted).*chrome"], CHROME, 1, 0.06,
    [L("polished_metal", color=CHROME, roughness=0.05, haze=0.6, scratches=0.7), RE(0.0003), EW(0.25, color=BRASS, roughness=0.3), L("rust", amount=0.12, size=0.0015, stain=0.2, edge_bias=0.2), GR(0.4)])
add("chrome", "bright mirror chrome plate (hard-chrome bolts, mounts, trim)", ["metal", "chrome", "polished"],
    ["chrome"], CHROME, 1, 0.04, [L("polished_metal", color=CHROME, roughness=0.04), RE(0.0003), FP(0.15)])
add("nickel_satin", "satin electroless nickel: warm grey, soft sheen", ["metal", "nickel", "satin"],
    ["nickel.*(satin|matte|brush)", "(satin|matte).*nickel", "electroless"], [0.62,0.58,0.51], 1, 0.32,
    [L("sandblasted", color=[0.62,0.58,0.51], metallic=1, roughness=0.32, depth=0.25), RE(0.0003), FP(0.2)])
add("nickel_polished", "bright polished nickel plate with its warm yellowish tone", ["metal", "nickel", "polished"],
    ["nickel"], NICKEL, 1, 0.05, [L("polished_metal", color=NICKEL, roughness=0.05), RE(0.0003), FP(0.25)])

# ---- brass / bronze / copper ----
add("brass_black_paint", "black-enamelled brass with brassing: paint worn through to bright brass on edges and corners (vintage cameras, binoculars, instruments)", ["metal", "brass", "paint", "worn", "camera", "black"],
    ["brass.*black", "black.*(paint|lacquer|enamel).*brass", "brassing", "black_?lacquer"], [0.012,0.012,0.013], 0, 0.22,
    [L("painted", color=[0.012,0.012,0.013], roughness=0.2, orange_peel=0.2, grain=0), RE(0.0004), EW(0.4, color=[0.85,0.64,0.28], roughness=0.25, radius=0.001, contrast=0.4, burnish=0.3, scuff=0.15), SC(0.2, color=[0.8,0.6,0.27], reveal=0.5), FP(0.3)])
add("brass_aged", "old tarnished brass: brown patina with touches of verdigris in the recesses, rubbed bright on high spots", ["metal", "brass", "aged", "patina"],
    ["brass.*(aged|old|antique|tarnish|patina)", "(aged|old|antique|tarnish).*brass"], [0.75,0.55,0.24], 1, 0.3,
    [L("polished_metal", color=[0.8,0.6,0.26], roughness=0.2, haze=0.6), RE(0.0004), L("patina", amount=0.55, coverage=0.15), EW(0.3, color=[0.9,0.7,0.33], roughness=0.2, radius=0.0012, contrast=0.2), GR(0.4, oily=0.2)])
add("brass_brushed", "brushed satin brass", ["metal", "brass", "brushed"],
    ["brass.*(brush|satin)", "(brush|satin).*brass"], BRASS, 1, 0.3, [L("brushed_metal", color=BRASS), RE(0.0003), FP(0.2)])
add("brass_cartridge", "drawn cartridge brass: bright, fine drawing lines, light handling marks", ["metal", "brass", "ammunition"],
    ["cartridge", "casing", "shell_?case", "brass_?case"], [0.87,0.67,0.32], 1, 0.2,
    [L("machined", color=[0.87,0.67,0.32], mode=1, pitch=0.00005, depth=0.2, roughness=0.18, axis=[0,1,0]), RE(0.0002), L("patina", amount=0.2, coverage=0.0, tarnish=0.5), FP(0.35)])
add("brass_polished", "polished yellow brass", ["metal", "brass", "polished"],
    ["brass"], BRASS, 1, 0.06, [L("polished_metal", color=BRASS, roughness=0.06), RE(0.0003), FP(0.25)])
add("bronze_aged", "weathered bronze: dark brown tarnish with green verdigris in the hollows (statues, hardware)", ["metal", "bronze", "aged", "patina"],
    ["bronze.*(aged|old|antique|patina|weather)", "(aged|old|antique|weather).*bronze", "verdigris"], [0.45,0.3,0.17], 1, 0.4,
    [L("cast_metal", color=[0.6,0.4,0.2], roughness=0.35, depth=0.25, pits=0.1), RE(0.0006), L("patina", amount=0.75, coverage=0.4, tarnish=1.0, tarnish_color=[0.14,0.085,0.045]), EW(0.25, color=[0.75,0.5,0.25], roughness=0.25, radius=0.0015, contrast=0.2)])
add("bronze_polished", "polished bronze, warm red-gold", ["metal", "bronze", "polished"],
    ["bronze"], BRONZE, 1, 0.1, [L("polished_metal", color=BRONZE, roughness=0.1), RE(0.0003), FP(0.2)])
add("copper_aged", "oxidised copper: dull brown-red with blue-green verdigris patches", ["metal", "copper", "aged", "patina"],
    ["copper.*(aged|old|oxidi|patina|weather)", "(aged|old|oxidi[sz]ed|weathered).*copper"], [0.6,0.33,0.22], 1, 0.4,
    [L("polished_metal", color=[0.8,0.45,0.3], roughness=0.25, haze=0.7), RE(0.0004), L("patina", amount=0.7, coverage=0.5, color=[0.22,0.55,0.48], tarnish_color=[0.22,0.09,0.05])])
add("copper_polished", "bright polished copper", ["metal", "copper", "polished"],
    ["copper"], COPPER, 1, 0.06, [L("polished_metal", color=COPPER, roughness=0.06), RE(0.0003), FP(0.25)])

# ---- gold / silver / titanium ----
add("gold_satin", "satin brushed gold", ["metal", "gold", "brushed"], ["gold.*(satin|brush|matte)", "(satin|brush|matte).*gold"], GOLD, 1, 0.28,
    [L("brushed_metal", color=GOLD, roughness=0.28, anisotropy=0.5), RE(0.0003)])
add("gold_polished", "polished yellow gold / gold plate", ["metal", "gold", "polished"], ["gold"], GOLD, 1, 0.05,
    [L("polished_metal", color=GOLD, roughness=0.05, scratches=0.25), RE(0.0003), FP(0.2)])
add("silver_tarnished", "tarnished sterling silver: yellow-grey film, black sulphide in the recesses, bright high spots", ["metal", "silver", "aged", "patina"],
    ["silver.*(tarnish|aged|old|antique)", "(tarnish|aged|old|antique).*silver"], [0.8,0.78,0.72], 1, 0.2,
    [L("polished_metal", color=SILVER, roughness=0.12, haze=0.6), RE(0.0003), L("patina", amount=0.6, color=[0.04,0.037,0.04], tarnish_color=[0.16,0.13,0.08], coverage=0.1, roughness=0.6), EW(0.3, color=SILVER, roughness=0.12, radius=0.0012, contrast=0.2)])
add("silver_polished", "polished silver: the whitest, brightest metal", ["metal", "silver", "polished"], ["silver"], SILVER, 1, 0.04,
    [L("polished_metal", color=SILVER, roughness=0.04), RE(0.0003), FP(0.25)])
add("titanium_heat_tinted", "titanium with heat-anodised straw-purple-blue colour bands (exhausts, burnt titanium hardware)", ["metal", "titanium", "heat"],
    ["titanium.*(heat|burn|blue|anodi)", "(heat|burnt).*titanium"], TI, 1, 0.3,
    [L("brushed_metal", color=TI, roughness=0.3, anisotropy=0.4), L("heat_tint", length=0.08, wobble=0.6), RE(0.0003)])
add("titanium_polished", "polished titanium, darker and warmer than steel", ["metal", "titanium", "polished"], ["titanium.*polish", "polish.*titanium"], TI, 1, 0.1,
    [L("polished_metal", color=TI, roughness=0.1), RE(0.0003), FP(0.2)])
add("titanium_bead_blasted", "bead-blasted titanium: warm grey matte", ["metal", "titanium", "matte"], ["titanium", "^ti_"], [0.46,0.43,0.4], 1, 0.48,
    [L("sandblasted", color=[0.46,0.43,0.4], metallic=1, roughness=0.48), RE(0.0003), FP(0.15)])

# ---- car paints (before generic paints) ----
for n, c, fl, d in [("red_metallic", [0.45,0.015,0.015], 0.5, "deep metallic red"), ("blue_metallic", [0.02,0.08,0.35], 0.55, "metallic blue"),
                    ("silver", [0.55,0.56,0.58], 0.9, "silver metallic"), ("black", [0.008,0.008,0.009], 0.0, "solid gloss black"),
                    ("white", [0.82,0.82,0.8], 0.0, "solid gloss white"), ("gunmetal", [0.1,0.105,0.115], 0.7, "gunmetal grey metallic"),
                    ("british_green", [0.01,0.07,0.035], 0.3, "dark racing green")]:
    key = n.split("_")[0]
    add(f"car_paint_{n}", f"automotive paint, {d}: base coat{' with metallic flakes' if fl else ''} under clear lacquer with light orange peel", ["paint", "car", "gloss", "clearcoat", key],
        [f"car_?paint.*{key}", f"{key}.*car_?paint", f"body_?paint.*{key}"] + (["car_?paint", "body_?paint", "carpaint"] if n == "red_metallic" else []), c, 0.85 * fl, 0.35 if fl else 0.3,
        [L("painted", color=c, flakes=fl, clearcoat=1, roughness=0.4 if fl else 0.3, orange_peel=0.25, grain=0, variation=0.03), L("round_edges", radius=0.0008), FP(0.1, smear=0.15)], clearcoat=1, clearcoat_roughness=0.03)

# ---- ceramic / powder coatings ----
for n, c in [("black", [0.02,0.02,0.021]), ("fde", [0.36,0.28,0.17]), ("od_green", [0.1,0.115,0.065]), ("grey", [0.2,0.21,0.22])]:
    add(f"cerakote_{n}", f"thin matte ceramic firearm coating (Cerakote-type), {n.replace('_', ' ')}, with light edge wear to the metal", ["coating", "paint", "matte", "firearm", n],
        [f"cerakote.*{n.split('_')[-1]}"] + (["cerakote", "ceramic_?coat", "dura_?coat"] if n == "black" else []), c, 0, 0.52,
        [L("painted", color=c, roughness=0.52, orange_peel=0.08, grain=0.5), RE(0.0003), EW(0.2, color=[0.5,0.5,0.52]), GR(0.25)])
add("powder_coat_wrinkle_black", "black wrinkle (crackle) powder coat as on instrument panels and vintage camera / engine covers", ["coating", "paint", "texture", "black"],
    ["wrinkle", "crackle", "crinkle"], [0.02,0.02,0.02], 0, 0.5, [L("powder_coat", color=[0.02,0.02,0.02], style=2, size=0.0013, roughness=0.5), L("round_edges", radius=0.0006), L("dust", amount=0.15)])
for n, c, r in [("black", [0.02,0.02,0.021], 0.45), ("white", [0.8,0.8,0.78], 0.4), ("grey", [0.25,0.26,0.27], 0.45)]:
    add(f"powder_coat_{n}", f"{n} powder-coated metal, satin with soft orange peel", ["coating", "paint", "satin", n],
        [f"powder.*{n}"] + (["powder_?coat"] if n == "black" else []), c, 0, r, [L("powder_coat", color=c, roughness=r), L("round_edges", radius=0.0006), EW(0.06, color=[0.5,0.5,0.52], scuff=0)])

# ---- painted metal ----
PAINTS = {"black": [0.015,0.015,0.016], "white": [0.82,0.82,0.8], "red": [0.55,0.03,0.025], "blue": [0.03,0.12,0.5], "yellow": [0.85,0.6,0.04],
          "green": [0.04,0.25,0.08], "grey": [0.25,0.26,0.27], "orange": [0.85,0.25,0.03]}
add("paint_chipped_red", "old chipped red paint on steel: chips to bare metal along edges, rust creeping from the chips", ["paint", "worn", "rust", "red"],
    ["paint.*(chip|worn|old|peel)", "(chip|worn|old|peel).*paint"], PAINTS["red"], 0, 0.35,
    [L("painted", color=PAINTS["red"], roughness=0.35, variation=0.25), RE(0.0004), EW(0.55, color=[0.3,0.3,0.31], roughness=0.45, contrast=1.0, burnish=0.1, radius=0.0012, scuff=0.3), L("rust", amount=0.3, edge_bias=1.0, radius=0.002), GR(0.4, oily=0.1)])
MIL = {"od_green": ([0.09,0.105,0.055], "olive drab"), "tan": ([0.42,0.33,0.2], "desert tan / FDE"), "navy_grey": ([0.3,0.33,0.35], "haze grey")}
for n, (c, d) in MIL.items():
    k = n.split("_")[-1]
    add(f"paint_matte_{n}", f"flat military {d} paint with light chipping to primer-grey metal", ["paint", "matte", "military", k],
        [f"paint.*matte.*{k}", f"matte.*{k}.*paint", f"paint.*{n}", f"{n}.*paint"] + (["olive", "od_?green", "military_?paint"] if n == "od_green" else ["fde.*paint", "paint.*fde"] if n == "tan" else []), c, 0, 0.62,
        [L("painted", color=c, roughness=0.62, orange_peel=0.1, grain=0.6, variation=0.2), RE(0.0004), EW(0.2, color=[0.35,0.35,0.36], roughness=0.4, contrast=0.9), GR(0.35, oily=0.1), L("dust", amount=0.15)])
for fin, r, peel in [("gloss", 0.1, 0.3), ("satin", 0.32, 0.25), ("matte", 0.6, 0.1)]:
    for n, c in PAINTS.items():
        if fin != "gloss" and n in ("yellow", "green", "orange", "blue"): continue
        gen = [f"paint.*{n}", f"{n}.*paint", f"enamel.*{n}", f"{n}.*enamel"] if fin == "satin" or (fin == "gloss" and n in ("yellow", "green", "orange", "blue")) else []
        add(f"paint_{fin}_{n}", f"{fin} {n} paint on metal", ["paint", fin, n],
            [f"paint.*{fin}.*{n}", f"{fin}.*{n}.*paint", f"paint.*{n}.*{fin}", f"{n}.*{fin}.*paint"] + gen + (["^paint(ed)?$", "paint"] if (fin, n) == ("satin", "grey") else []), c, 0, r,
            [L("painted", color=c, roughness=r, orange_peel=peel, grain=0.4 if fin == "matte" else 0.1), RE(0.0004)] + ([FP(0.25)] if fin == "gloss" else [EW(0.05, color=[0.5,0.5,0.52], scuff=0)]))

# ---- plastics / polymers ----
add("polymer_black_worn", "worn black polymer: shiny rubbed patches, pale scratches, dust in the texture", ["plastic", "polymer", "worn", "black"],
    ["(polymer|plastic).*(worn|used|old)", "(worn|used|old).*(polymer|plastic)"], [0.03,0.03,0.032], 0, 0.5,
    [L("polymer_fiber"), L("round_edges", radius=0.0006), EW(0.4, color=[-1,-1,-1], radius=0.0015, contrast=0.1, scuff=0.4), SC(0.4, color=[-1,-1,-1], reveal=0.5, roughness=0.6, width=0.00008), GR(0.3, oily=0.2), L("dust", amount=0.2)])
for n, c, d in [("black", [0.03,0.03,0.032], "black"), ("green", [0.085,0.1,0.06], "OD green"), ("fde", [0.4,0.31,0.2], "flat dark earth"), ("grey", [0.13,0.135,0.14], "wolf grey")]:
    add(f"polymer_{n}", f"{d} glass-filled nylon polymer (rifle furniture, pistol frames, tool housings): matte moulded texture with fibre flecks", ["plastic", "polymer", "firearm", n],
        [f"polymer.*{n}", f"{n}.*polymer", f"nylon.*{n}", f"furniture.*{n}"] + (["polymer.*(od|olive)"] if n == "green" else ["polymer.*(tan|earth|coyote)"] if n == "fde" else ["polymer", "nylon", "furniture", "glass_?fill"] if n == "black" else []), c, 0, 0.52,
        [L("polymer_fiber", color=c, fleck_color=[min(1, x * 2.2 + 0.2) for x in c]), L("round_edges", radius=0.0006), EW(0.12, color=[-1,-1,-1], radius=0.0012, contrast=0.1), L("dust", amount=0.1)])
add("bakelite_brown", "mottled red-brown bakelite / phenolic (AK magazines, vintage knobs and grips), semi-gloss", ["plastic", "bakelite", "vintage", "brown"],
    ["bakelite", "phenolic"], [0.2,0.06,0.025], 0, 0.25,
    [L("plastic_molded", color=[0.22,0.065,0.025], roughness=0.22, texture=0.05, gloss_var=0.4), L("noise", scale=180, color2=[0.05,0.02,0.012], amount=0.8, roughness_var=0.05), L("round_edges", radius=0.0006), SC(0.3, color=[-1,-1,-1], reveal=0.2, roughness=0.5), FP(0.3)])
add("plastic_gloss_black", "glossy black injection-moulded plastic (piano black) with fingerprints and hairlines", ["plastic", "gloss", "black"],
    ["plastic.*(gloss|shiny|piano).*black", "(gloss|shiny|piano).*black.*plastic", "black.*plastic.*gloss", "piano_?black"], [0.012,0.012,0.013], 0, 0.08,
    [L("plastic_molded", color=[0.012,0.012,0.013], roughness=0.07, texture=0, gloss_var=0.1), L("round_edges", radius=0.0005), SC(0.3, color=[-1,-1,-1], reveal=0.1, roughness=0.3, depth=0.2), FP(0.45), L("dust", amount=0.1)])
for n, c, r, tx, d in [("matte_black", [0.025,0.025,0.027], 0.5, 0.5, "matte black textured plastic"), ("abs_grey", [0.3,0.31,0.32], 0.45, 0.4, "mid-grey ABS, fine texture (equipment housings)"),
                       ("white", [0.8,0.8,0.78], 0.4, 0.3, "white ABS / polycarbonate, satin"), ("beige", [0.62,0.57,0.45], 0.45, 0.4, "aged beige ABS (retro electronics)"),
                       ("red", [0.55,0.03,0.03], 0.35, 0.25, "red satin plastic"), ("blue", [0.03,0.12,0.5], 0.35, 0.25, "blue satin plastic"), ("yellow", [0.85,0.6,0.04], 0.35, 0.25, "yellow satin plastic"),
                       ("gloss_white", [0.84,0.84,0.82], 0.1, 0.0, "glossy white plastic")]:
    k = n.split("_")[-1]
    m = {"matte_black": ["plastic.*black", "black.*plastic", "^plastic$", "plastic", "abs", "polycarbonate", "pvc", "delrin", "acetal"], "abs_grey": ["abs.*(grey|gray)", "plastic.*(grey|gray)", "(grey|gray).*plastic"],
         "white": ["plastic.*white", "white.*plastic"], "gloss_white": ["plastic.*gloss.*white", "gloss.*white.*plastic", "white.*plastic.*gloss"]}.get(n, [f"plastic.*{k}", f"{k}.*plastic"])
    add(f"plastic_{n}", d, ["plastic", k] + (["gloss"] if "gloss" in n else ["matte"] if r >= 0.45 else ["satin"]), m, c, 0, r,
        [L("plastic_molded", color=c, roughness=r, texture=tx), L("round_edges", radius=0.0005)] + ([FP(0.35)] if r < 0.2 else [L("dust", amount=0.08)]))

# ---- rubber ----
add("rubber_black_dusty", "old black rubber with heavy grey bloom and dust", ["rubber", "worn", "black"], ["rubber.*(old|dust|aged|worn)", "(old|dusty|aged|worn).*rubber"], [0.03,0.03,0.03], 0, 0.85,
    [L("rubber", bloom=0.7, roughness=0.85), L("round_edges", radius=0.0008), L("dust", amount=0.5), GR(0.3, oily=0)])
add("rubber_grey", "grey moulded rubber / silicone", ["rubber", "grey"], ["rubber.*(grey|gray)", "(grey|gray).*rubber", "silicone"], [0.2,0.2,0.21], 0, 0.7,
    [L("rubber", color=[0.2,0.2,0.21], bloom=0.15), L("round_edges", radius=0.0008)])
add("rubber_red", "red rubber (gaskets, buttons, recoil pads)", ["rubber", "red"], ["rubber.*red", "red.*rubber"], [0.4,0.03,0.025], 0, 0.7,
    [L("rubber", color=[0.4,0.03,0.025], bloom=0.2, bloom_color=[0.6,0.4,0.38]), L("round_edges", radius=0.0008)])
add("rubber_tire", "tyre rubber: very dark, matte, dusty in the low spots", ["rubber", "tyre", "black"], ["tyre", "tire"], [0.02,0.02,0.021], 0, 0.8,
    [L("rubber", roughness=0.8, bloom=0.35, texture=0.5, size=0.0006), L("round_edges", radius=0.002), L("dust", amount=0.35, cavity=0.9, cavity_radius=0.008)])
add("rubber_black", "black moulded rubber: matte with a faint bloom (grips, eyecups, armouring, O-rings, gaskets)", ["rubber", "black"], ["rubber", "elastomer", "neoprene", "o_?ring", "gasket", "eyecup"], [0.022,0.022,0.023], 0, 0.72,
    [L("rubber"), L("round_edges", radius=0.0008), L("dust", amount=0.12)])

# ---- carbon fibre ----
add("carbon_fiber_matte", "dry matte 2x2 twill carbon fibre without lacquer", ["composite", "carbon", "matte"], ["carbon.*(matte|dry|satin)", "(matte|dry).*carbon"], [0.03,0.03,0.032], 0.85, 0.4,
    [L("carbon_fiber", clearcoat=0.25, clearcoat_roughness=0.35, roughness=0.4), L("round_edges", radius=0.0005)])
add("carbon_fiber_gloss", "glossy clear-coated 2x2 twill carbon fibre", ["composite", "carbon", "gloss", "clearcoat"], ["carbon", "cfrp", "cf_?weave"], [0.03,0.03,0.032], 0.85, 0.32,
    [L("carbon_fiber"), L("round_edges", radius=0.0005), FP(0.2)], clearcoat=1, clearcoat_roughness=0.03)

# ---- generic fallbacks (keep last) ----
add("steel_satin", "generic satin steel with soft machining grain: the fallback for anything just called steel / metal", ["metal", "steel", "satin", "generic"],
    ["steel", "^metal$", "metal_?(grey|gray|generic)?$"], [0.5,0.51,0.52], 1, 0.32,
    [L("brushed_metal", color=[0.5,0.51,0.52], roughness=0.32, anisotropy=0.4, streak_var=0.25), RE(0.0003), EW(0.08, color=[0.62,0.62,0.63], roughness=0.22, scuff=0), GR(0.25)])


# ---- aliases that override the front end's plain built-ins of the same name ----
import copy
def alias(new, old, doc, match):
    e = copy.deepcopy(M[old]); e["doc"] = doc; e["match"] = match; M[new] = e
alias("parkerized", "parkerized_steel", "parkerized (manganese phosphate) steel with honest light wear; same look as parkerized_steel", ["parkeri[sz]ed", "phosphated"])
alias("brass", "brass_polished", "polished yellow brass (alias of brass_polished)", ["^brass$"])
alias("steel_polished", "stainless_polished", "bright polished steel with hairlines (alias of stainless_polished)", ["steel_?polished", "polished_?steel", "bright_?steel"])
alias("paint_black_matte", "paint_matte_black", "matte black paint on metal (alias of paint_matte_black)", ["paint_?black_?matte"])
alias("aluminum_anodized_black", "anodized_black", "black anodized aluminium, satin (alias of anodized_black)", ["alumin(i)?um_?anodi[sz]ed"])
M["anodized_grey"]["match"] += ["anodi[sz]ed.*(grey|gray).*black", "anodi[sz]ed.*black.*(grey|gray)", "alumin(i)?um.*(grey|gray)"]
M["chrome_satin"]["match"] += ["alumin(i)?um.*(satin|silver|matte|brush).*chrome"]
# short tokens that could hijack unrelated names get word boundaries
FIX = {"abs": "(^|_)abs(_|$)", "tire": "(^|_)tires?(_|$)", "tyre": "(^|_)tyres?(_|$)", "rust": "rust(y|ed)?(_|$)", "olive": "olive_?(drab|green|paint)", "iron": "(^|_)iron(_|$)",
       "spring": "(^|_)springs?(_|$)", "stamp": "stamped", "lume": "(^|_)lume(_|$)", "zinc": "(^|_)zinc(_|$)", "nylon": "(^|_)nylon", "furniture": None, "casing": "(cartridge|shell)_?casing",
       "gold": "(^|_)gold(_|$)", "silver": "(^|_)silver(_|$)", "copper": "(^|_)copper(_|$)", "bronze": "(^|_)bronze(_|$)", "carbon": "carbon_?fib(er|re)", "paint": "(^|_)paint(ed)?(_|$)",
       "manganese": "manganese_?phosph", "hardened": "hardened_?steel", "pvc": "(^|_)pvc(_|$)", "corrod": "corroded", "silicone": "(^|_)silicone", "alumin": "alumin(i)?um", "rivet": "(^|_)rivets?(_|$)"}
for k, e in M.items():
    out = []
    for rx in e["match"]:
        if rx.startswith("furniture"): continue
        rx = FIX.get(rx, rx)
        if rx and rx not in out: out.append(rx)
    e["match"] = out
keys = list(M.keys()); mv = ["chrome_satin", "chrome_worn", "chrome", "nickel_satin", "nickel_polished"]
keys = [k for k in keys if k not in mv]; i = keys.index("anodized_black_worn"); keys = keys[:i] + mv + keys[i:]
M2 = collections.OrderedDict((k, M[k]) for k in keys)
doc = ("Surface-family material presets (procs_surface): man-made hard surfaces with their wear. Each preset: doc, tags, match (lowercase regexes "
       "searched in a GLB material name), params (core material JSON without 'name'; 'procs' are the procedural layers, see `setpiece_core procs`). "
       "Resolution is done by setpiece/materials.py auto_assign: exact preset name first, otherwise the regex with the longest matched span "
       "(ties: longer regex). All radii and sizes are metres at real-world scale. Stack order used here: base finish, round_edges, edge_wear, "
       "scratches, rust/patina, grime, dust/fingerprints.")
json.dump({"_doc": doc, "materials": M2}, open(OUT_JSON, 'w'), indent=1)
print(len(M2))
