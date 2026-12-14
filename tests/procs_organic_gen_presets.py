"""Generates setpiece/data/materials_organic.json (organic material presets). Run: python3 tests/procs_organic_gen_presets.py"""
import json, os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
M = {}
def add(name, doc, tags, match, **params):
    M[name] = {"doc": doc, "tags": tags, "match": match, "params": params}
def L(type, **kw):
    d = {"type": type}; d.update(kw); return d

# ---------------------------------------------------------------- marbles
SSS_MARBLE = [0.0028, 0.0022, 0.0017]   # diffuse mean free path (Burley), tuned on a 0.6 m bust: soft terminators, crisp carving
def marble(name, doc, match, base, rough=0.45, sub=0.6, sss=SSS_MARBLE, tags=(), **layer):
    add(name, doc, ["stone", "marble", "sss"] + list(tags), match, base=base, roughness=rough, specular=1.0, ior=1.49,
        subsurface=sub, sss_radius=sss, procs=[L("marble", **layer)])
marble("marble_carrara", "Statuary Carrara / Luna marble for sculpture: warm white, faint grey veins, softly polished high points",
       [r"^marble_carrara$", r"^marble$", r"statuario", r"white.?marble", r"^(?!.*(nero|black|giallo|yellow|siena|verde|green|serpentin|rosso|red|pentel|parian|calacat|gr[ae]y|bardiglio|brown|emperador|base|socle|plinth|pedestal|aged|antique|old|patina|weathered)).*carrara", r"^(?!.*(nero|black|giallo|yellow|siena|verde|green|serpentin|rosso|red|pentel|parian|calacat|gr[ae]y|bardiglio|brown|emperador|base|socle|plinth|pedestal|aged|antique|old|patina|weathered)).*marble"], [0.83, 0.81, 0.77],
       vein_color=[0.36, 0.38, 0.42], vein_amount=0.5, vein_scale=0.11, vein_fine=0.5, cloud_amount=0.5, polish=0.55, tags=["sculpture", "white"])
marble("marble_carrara_aged", "Antique Carrara marble: yellowed patina, dust in the recesses, weathering pits, dulled polish",
       [r"marble.*(aged|antique|old|patina|weathered)", r"(aged|antique|old).*marble"], [0.80, 0.77, 0.71], rough=0.5,
       vein_amount=0.42, vein_scale=0.10, vein_fine=0.5, cloud_amount=0.45, polish=0.35, patina=0.6, pits=0.5, tags=["sculpture", "aged"])
marble("marble_carrara_base", "Carrara 'ordinario' for socles and plinths: greyer ground, more veining, honed polish",
       [r"^marble_carrara_base$", r"marble.*(base|socle|plinth|pedestal)", r"(base|socle|plinth|pedestal).*marble"], [0.74, 0.74, 0.73], rough=0.4,
       vein_amount=0.55, vein_scale=0.09, vein_width=1.3, vein_fine=0.7, cloud_amount=0.55, cloud_color=[0.50, 0.53, 0.58], polish=0.75, seed=3, tags=["architecture"])
marble("marble_calacatta", "Calacatta: bright white ground with bold grey-gold veins",
       [r"calacatta", r"calacata"], [0.86, 0.85, 0.82], rough=0.35,
       vein_color=[0.36, 0.33, 0.27], vein_amount=0.75, vein_scale=0.22, vein_width=2.2, vein_fine=0.6, cloud_amount=0.15, polish=0.85, tags=["architecture", "white"])
marble("marble_nero", "Nero Marquina: black marble with crisp white calcite veins", [r"nero", r"marquina", r"black.?marble", r"marble.?black"],
       [0.018, 0.018, 0.02], rough=0.3, sub=0.0, vein_color=[0.85, 0.85, 0.83], vein_amount=0.55, vein_scale=0.14, vein_width=0.6, vein_fine=0.6, warp=1.3,
       cloud_color=[0.07, 0.07, 0.08], cloud_amount=0.4, polish=0.9, sparkle=0.2, tags=["black"])
marble("marble_giallo", "Giallo antico (Numidian yellow): golden-yellow marble with rosy clouds and thin red-brown veins",
       [r"giallo", r"yellow.?marble", r"marble.?yellow", r"numidian", r"siena"], [0.78, 0.56, 0.24], rough=0.4, sub=0.5, sss=[0.0028, 0.0017, 0.0008],
       vein_color=[0.42, 0.14, 0.08], vein_amount=0.5, vein_scale=0.10, vein_width=1.2, vein_fine=0.7, cloud_color=[0.74, 0.40, 0.26],
       cloud_amount=0.55, cloud_scale=0.08, polish=0.75, tags=["yellow"])
marble("marble_rosso", "Rosso antico / Rosso Levanto: deep red marble with white and dark veins", [r"rosso", r"red.?marble", r"marble.?red", r"porphyry"],
       [0.36, 0.06, 0.045], rough=0.35, sub=0.25, sss=[0.0025, 0.0009, 0.0006], vein_color=[0.80, 0.74, 0.70], vein_amount=0.45, vein_scale=0.11,
       vein_width=1.3, vein_fine=0.8, cloud_color=[0.16, 0.03, 0.03], cloud_amount=0.6, cloud_scale=0.07, polish=0.85, tags=["red"])
marble("marble_verde", "Verde antico / serpentine: dark green marble with pale green and white veining", [r"verde", r"serpentin", r"green.?marble", r"marble.?green"],
       [0.035, 0.11, 0.065], rough=0.35, sub=0.3, sss=[0.0012, 0.0024, 0.0012], vein_color=[0.62, 0.74, 0.62], vein_amount=0.7, vein_scale=0.07,
       vein_width=1.6, vein_fine=0.9, cloud_color=[0.012, 0.035, 0.022], cloud_amount=0.7, cloud_scale=0.05, warp=1.5, polish=0.9, tags=["green"])
marble("marble_pentelic", "Pentelic marble (Parthenon): fine white marble with a warm honey tone and almost no veins",
       [r"pentel", r"parian", r"greek.?marble", r"thasos"], [0.84, 0.80, 0.71], rough=0.5, sub=0.75, sss=[0.0036, 0.0028, 0.0020],
       vein_color=[0.55, 0.52, 0.44], vein_amount=0.12, vein_scale=0.2, vein_fine=0.3, cloud_color=[0.74, 0.66, 0.50], cloud_amount=0.35,
       grain_size=0.0009, sparkle=0.8, polish=0.4, tags=["sculpture", "white"])
marble("marble_grey", "Bardiglio grey marble: blue-grey ground with darker streaks", [r"gr[ae]y.?marble", r"marble.?gr[ae]y", r"bardiglio"],
       [0.40, 0.42, 0.45], rough=0.35, sub=0.3, vein_color=[0.14, 0.15, 0.17], vein_amount=0.7, vein_scale=0.08, vein_width=2.0,
       cloud_color=[0.24, 0.26, 0.30], cloud_amount=0.7, polish=0.8, tags=["grey"])
marble("marble_emperador", "Emperador brown marble: chocolate ground with a net of light veins", [r"emperador", r"brown.?marble", r"marble.?brown"],
       [0.17, 0.10, 0.06], rough=0.3, sub=0.15, vein_color=[0.70, 0.58, 0.42], vein_amount=0.8, vein_scale=0.05, vein_width=1.2, vein_fine=1.0,
       cloud_color=[0.08, 0.045, 0.03], cloud_amount=0.6, cloud_scale=0.06, warp=1.6, polish=0.9, tags=["brown"])

# ---------------------------------------------------------------- other stone
add("alabaster", "Alabaster: milky, strongly translucent white stone with faint honey veins", ["stone", "sss", "sculpture"], [r"alabaster"],
    base=[0.86, 0.82, 0.74], roughness=0.3, ior=1.52, subsurface=0.95, sss_radius=[0.022, 0.015, 0.009], procs=[L("alabaster")])
add("onyx_honey", "Honey onyx: translucent banded amber/brown/white stone", ["stone", "sss", "banded"], [r"onyx", r"agate"],
    base=[0.82, 0.66, 0.38], roughness=0.15, ior=1.55, subsurface=0.85, sss_radius=[0.02, 0.011, 0.004], procs=[L("onyx")])
add("jade", "Nephrite jade: mottled green translucent stone, waxy polish", ["stone", "sss", "green"], [r"jade", r"nephrite"],
    base=[0.12, 0.36, 0.17], roughness=0.2, ior=1.61, subsurface=0.85, sss_radius=[0.004, 0.011, 0.005], procs=[L("jade")])
add("granite_grey", "Grey granite, polished: white feldspar, grey quartz, black mica", ["stone", "granite"], [r"^granite$", r"^(?!.*(black|pink|red|flamed|rough|paving)).*granite"],
    base=[0.62, 0.61, 0.59], roughness=0.5, procs=[L("granite")])
add("granite_black", "Absolute black granite / gabbro, polished, with fine glinting crystals", ["stone", "granite", "black"], [r"black.?granite", r"granite.?black", r"gabbro", r"basalt"],
    base=[0.03, 0.03, 0.032], roughness=0.4, procs=[L("granite", color2=[0.09, 0.09, 0.10], color3=[0.008, 0.008, 0.01], grain_size=0.0015, color2_amount=0.35, dark_amount=0.3, polish=0.92, sparkle=0.8)])
add("granite_pink", "Pink/red granite (Aswan, Balmoral): salmon feldspar, grey quartz, black mica", ["stone", "granite", "red"], [r"pink.?granite", r"red.?granite", r"granite.?(pink|red)", r"aswan"],
    base=[0.60, 0.30, 0.22], roughness=0.5, procs=[L("granite", grain_size=0.005, color2=[0.50, 0.48, 0.47], color2_amount=0.28, dark_amount=0.14, polish=0.85)])
add("granite_flamed", "Flamed (rough) grey granite paving", ["stone", "granite", "ground"], [r"granite.?(flamed|rough|paving)"],
    base=[0.48, 0.47, 0.46], roughness=0.85, procs=[L("granite", polish=0.0, sparkle=0.3), L("sandstone", bed_amount=0, grain_size=0.0015, grain_amount=0.1, grain_bump=1.0, fleck_amount=0)])
add("travertine", "Roman travertine, honed, open pores: cream stone with tan beds", ["stone", "architecture"], [r"^(?!.*(filled|polished)).*travertin"],
    base=[0.74, 0.66, 0.53], roughness=0.55, procs=[L("travertine")])
add("travertine_filled", "Travertine with filled pores, polished (floors, cladding)", ["stone", "architecture"], [r"travertin.*(filled|polished)"],
    base=[0.74, 0.66, 0.53], roughness=0.5, procs=[L("travertine", pore_fill=1.0, polish=0.8)])
add("limestone", "Pale buff limestone (Portland / Indiana): fine grain, soft bedding, shell flecks", ["stone", "architecture"], [r"limestone", r"portland.?stone", r"^stone$", r"^stone_", r"_stone$"],
    base=[0.70, 0.66, 0.56], roughness=0.8, procs=[L("limestone")])
add("sandstone", "Warm buff sandstone with visible bedding and sandy grain", ["stone", "architecture"], [r"^(?!.*red).*sandstone", r"brownstone"],
    base=[0.66, 0.50, 0.33], roughness=0.9, procs=[L("sandstone")])
add("sandstone_red", "Red sandstone (Agra / Old Red): iron-rich beds", ["stone", "red"], [r"red.?sandstone", r"sandstone.?red"],
    base=[0.50, 0.20, 0.12], roughness=0.9, procs=[L("sandstone", bed_color=[0.36, 0.11, 0.07], bed_amount=0.6, fleck_color=[0.75, 0.6, 0.45])])
add("slate", "Riven dark grey slate (roofing, flooring, plinths)", ["stone", "dark"], [r"slate", r"schist"],
    base=[0.085, 0.09, 0.10], roughness=0.55, procs=[L("slate")])
add("concrete", "Smooth cast concrete: mottled grey, bug holes, faint stains", ["concrete", "architecture"], [r"^concrete$", r"^(?!.*(board|form|polish|ground|floor|dark|old|weathered|dirty)).*concrete", r"cement", r"beton"],
    base=[0.48, 0.47, 0.45], roughness=0.8, procs=[L("concrete")])
add("concrete_board_formed", "Board-formed concrete: horizontal plank lines and tone steps (boards stack along Z)", ["concrete", "architecture"], [r"concrete.?(board|form)", r"beton.?brut"],
    base=[0.45, 0.44, 0.42], roughness=0.85, procs=[L("concrete", form_spacing=0.12, form_amount=0.7, pinholes=0.6, stain_amount=0.35)])
add("concrete_polished", "Polished / ground concrete floor with exposed aggregate", ["concrete", "ground"], [r"concrete.?(polish|ground|floor)", r"terrazzo"],
    base=[0.50, 0.49, 0.47], roughness=0.25, procs=[L("concrete", aggregate_amount=0.9, aggregate_size=0.01, pinholes=0.1, grain_bump=0.0, stain_amount=0.05)])
add("concrete_dark", "Dark weathered concrete with heavy staining", ["concrete", "dark"], [r"concrete.?(dark|old|weathered|dirty)"],
    base=[0.26, 0.26, 0.25], roughness=0.85, procs=[L("concrete", mottle=0.8, stain_amount=0.6, pinholes=0.6)])
add("plaster_white", "White gypsum plaster, hand-trowelled, matte", ["plaster", "wall"], [r"^(?!.*(rough|venetian)).*plaster", r"gypsum", r"gesso", r"stucco", r"wall.?white", r"white.?wall"],
    base=[0.82, 0.81, 0.78], roughness=0.85, procs=[L("plaster")])
add("plaster_venetian", "Venetian polished plaster (marmorino): burnished, cloudy warm grey", ["plaster", "wall"], [r"venetian", r"marmorino", r"tadelakt"],
    base=[0.55, 0.52, 0.47], roughness=0.5, procs=[L("plaster", trowel_amount=0.15, mottle=0.7, mottle_color=[0.40, 0.37, 0.33], burnish=0.9, grain_amount=0.1, pits=0.02)])
add("plaster_rough", "Rough rustic lime render", ["plaster", "wall"], [r"lime.?render", r"rough.?plaster", r"lime.?wash"],
    base=[0.74, 0.70, 0.62], roughness=0.95, procs=[L("plaster", trowel_amount=1.0, trowel_scale=0.2, grain_size=0.0012, grain_amount=1.0, pits=0.4, burnish=0.0)])
add("terracotta", "Unglazed terracotta: orange fired clay with fire marks and grog", ["ceramic", "clay"], [r"terra.?cotta", r"clay", r"earthenware", r"brick"],
    base=[0.56, 0.24, 0.13], roughness=0.8, procs=[L("terracotta")])
add("ceramic_bisque", "White unglazed bisque / matte porcelain", ["ceramic"], [r"bisque", r"biscuit", r"unglazed"],
    base=[0.84, 0.83, 0.80], roughness=0.7, subsurface=0.3, sss_radius=[0.002, 0.0017, 0.0014],
    procs=[L("terracotta", mottle=0.1, mottle_color=[0.7, 0.68, 0.64], grain_size=0.0003, grain_amount=0.25, pits=0.05, trowel_amount=0.05)])

# ---------------------------------------------------------------- woods
def wood(name, doc, match, base, late, rough=0.6, tags=(), extra=None, **layer):
    p = dict(base=base, roughness=rough, specular=0.8, procs=[L("wood", late_color=late, **layer)])
    if extra: p.update(extra)
    add(name, doc, ["wood"] + list(tags), match, **p)
SATIN = {"clearcoat_roughness": 0.22}; GLOSS = {"clearcoat_roughness": 0.04}
wood("walnut", "American black walnut, satin lacquer: chocolate brown with darker streaks, semi-open pores",
     [r"^walnut$", r"^wood$", r"^(?!.*(oil|stock|grip)).*walnut", r"^(?!.*(oak|maple|sycamore|cherry|mahogany|sapele|ebony|pine|spruce|birch|beech|alder|rosewood|teak|weathered|barn|drift|old|gr[ae]y|pallet|ply|cork|bark|raw|black|piano|oil|stock|grip)).*wood"], [0.20, 0.115, 0.062], [0.075, 0.040, 0.022], extra=SATIN,
     ring_width=0.0035, ring_contrast=0.6, pore_amount=0.5, pore_size=0.0003, figure=0.35, color_var=0.8, lacquer=0.7)
wood("walnut_oiled", "Oiled walnut (gun stocks, tool handles): deep warm brown, open pores, soft sheen",
     [r"walnut.*(oil|stock|grip)", r"(oil|stock|grip).*walnut", r"oiled.?wood", r"wood.?(grip|stock)", r"(grip|stock).?wood", r"gun.?stock"], [0.21, 0.12, 0.065], [0.075, 0.040, 0.022],
     ring_width=0.003, ring_contrast=0.6, pore_amount=0.55, pore_size=0.0003, figure=0.5, color_var=0.85, oil=1.0, grain_bump=0.7)
wood("oak", "European oak, satin: straw-tan, ring-porous with strong grain and ray flecks", [r"^oak$", r"^(?!.*(raw|natural|unfinished|dark|fumed|stained|bog)).*oak"], [0.50, 0.36, 0.20], [0.30, 0.19, 0.09], extra=SATIN,
     ring_width=0.003, ring_contrast=0.6, pore_amount=0.8, pore_size=0.0004, ray_amount=0.7, figure=0.15, lacquer=0.5)
wood("oak_raw", "Raw sanded oak: pale, matte, open pores", [r"oak.?(raw|natural|unfinished)", r"raw.?wood"], [0.56, 0.42, 0.26], [0.36, 0.24, 0.12], rough=0.75,
     ring_width=0.003, ring_contrast=0.55, pore_amount=0.8, pore_size=0.0004, ray_amount=0.7, figure=0.1, grain_bump=1.0)
wood("oak_dark", "Fumed / stained dark oak, oiled", [r"(dark|fumed|stained|bog).?oak", r"oak.?dark"], [0.14, 0.085, 0.045], [0.06, 0.035, 0.02],
     ring_width=0.003, ring_contrast=0.6, pore_amount=0.8, pore_size=0.0004, ray_amount=0.5, figure=0.15, oil=0.8)
wood("maple", "Hard maple, satin: pale cream, tight diffuse-porous grain, light curl", [r"^(?!.*(curly|flame|fiddleback|figured)).*maple", r"sycamore"], [0.72, 0.56, 0.36], [0.56, 0.40, 0.23], extra=SATIN,
     ring_width=0.002, ring_contrast=0.35, pore_amount=0.05, figure=0.5, color_var=0.3, lacquer=0.6)
wood("maple_curly", "Curly / fiddleback maple under gloss lacquer (instrument backs): strong chatoyant stripes", [r"(curly|flame|fiddleback|figured).?maple"],
     [0.66, 0.44, 0.20], [0.52, 0.32, 0.13], extra=GLOSS, ring_width=0.002, ring_contrast=0.3, pore_amount=0.03, figure=1.0, color_var=0.3, lacquer=1.0)
wood("cherry", "American cherry, satin: warm reddish brown, fine smooth grain", [r"cherry"], [0.44, 0.21, 0.10], [0.30, 0.12, 0.055], extra=SATIN,
     ring_width=0.003, ring_contrast=0.45, pore_amount=0.12, pore_size=0.0002, figure=0.3, color_var=0.5, lacquer=0.6)
wood("mahogany", "Mahogany, gloss lacquer: deep red-brown with ribbon figure", [r"mahogany", r"sapele"], [0.30, 0.11, 0.05], [0.17, 0.055, 0.028], extra=GLOSS,
     ring_width=0.004, ring_contrast=0.35, pore_amount=0.45, pore_size=0.00028, figure=0.7, color_var=0.5, lacquer=0.9)
wood("ebony", "Ebony, polished: near-black with faint brown streaks", [r"ebony", r"black.?wood", r"grenadilla"], [0.022, 0.018, 0.016], [0.010, 0.008, 0.007], rough=0.35,
     ring_width=0.002, ring_contrast=0.5, pore_amount=0.25, pore_size=0.0002, figure=0.15, color_var=0.9, oil=0.6)
wood("pine", "Pine / spruce softwood, raw: yellow-cream with wide amber latewood bands", [r"pine", r"spruce", r"(^|_)fir($|_)", r"softwood", r"plywood", r"lumber", r"crate"],
     [0.70, 0.52, 0.28], [0.50, 0.28, 0.10], rough=0.7, ring_width=0.006, ring_contrast=0.85, ring_wobble=0.8, pore_amount=0.0, figure=0.1, color_var=0.4, grain_bump=0.6)
wood("birch", "Birch, satin: pale, even, fine-textured", [r"^(?!.*bark).*birch", r"beech", r"(^|_)ash($|_)", r"alder"], [0.70, 0.58, 0.40], [0.58, 0.45, 0.28], extra=SATIN,
     ring_width=0.0025, ring_contrast=0.3, pore_amount=0.1, pore_size=0.0002, ray_amount=0.2, figure=0.25, color_var=0.3, lacquer=0.5)
wood("rosewood", "Rosewood, oiled: dark purple-brown with black ink lines", [r"rosewood", r"palisander", r"cocobolo", r"wenge"], [0.19, 0.075, 0.045], [0.02, 0.012, 0.012],
     ring_width=0.0045, ring_contrast=0.8, ring_wobble=1.3, pore_amount=0.45, pore_size=0.00035, figure=0.3, color_var=1.0, oil=1.0)
wood("teak", "Teak, oiled: golden brown, coarse open grain", [r"teak", r"iroko", r"decking"], [0.38, 0.23, 0.10], [0.21, 0.12, 0.05],
     ring_width=0.004, ring_contrast=0.6, pore_amount=0.6, pore_size=0.0004, figure=0.25, color_var=0.6, oil=0.8)
wood("wood_weathered", "Weathered silver-grey barn wood: eroded grain ridges and drying checks", [r"weathered.?wood", r"barn", r"drift.?wood", r"old.?wood", r"gr[ae]y.?wood", r"pallet"],
     [0.52, 0.40, 0.26], [0.30, 0.20, 0.11], rough=0.9, ring_width=0.005, ring_contrast=0.8, ring_wobble=0.9, pore_amount=0.2, figure=0.0, color_var=0.6, weathering=0.9, grain_bump=1.0)
wood("wood_black_lacquer", "Black piano-lacquered wood (grain barely visible)", [r"piano", r"black.?lacquer"], [0.012, 0.012, 0.013], [0.006, 0.006, 0.007], extra=GLOSS, rough=0.3,
     ring_width=0.003, ring_contrast=0.3, pore_amount=0.2, figure=0.0, lacquer=1.0, grain_bump=0.1)

exec(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "procs_organic_gen_presets2.py")).read()) if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "procs_organic_gen_presets2.py")) else None

out = os.path.join(ROOT, "setpiece", "data", "materials_organic.json")
with open(out, "w") as f:
    json.dump({"materials": M}, f, indent=1)
print(len(M), "presets ->", out)
