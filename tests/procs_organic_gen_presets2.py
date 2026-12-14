# second half of the organic presets (exec'd by procs_organic_gen_presets.py): hides, textiles, paper, ground
def leather(name, doc, match, base, rough=0.5, tags=(), **layer):
    add(name, doc, ["leather"] + list(tags), match, base=base, roughness=rough, specular=0.9, sheen_roughness=0.4, procs=[L("leather", **layer)])
leather("leather_black", "Black full-grain leather (straps, cases, seats): fine pebble grain, light wear", [r"leather.?black", r"black.?leather", r"^leather$", r"^(?!.*(ette|faux|brown|saddle|tan|natural|oxblood|burgundy|red|worn|old|distressed|vintage|white|cream|suede)).*leather", r"leather.?strap", r"holster"],
        [0.02, 0.019, 0.018], rough=0.45, wear=0.15, wear_color=[0.10, 0.08, 0.07], color_var=0.2)
leather("leather_brown", "Brown saddle leather: warm mid-brown, visible grain, burnished wear on edges", [r"leather.?brown", r"brown.?leather", r"saddle"],
        [0.19, 0.075, 0.032], wear=0.35, wear_color=[0.46, 0.27, 0.13], wrinkles=0.35, color_var=0.5)
leather("leather_tan", "Natural veg-tan leather: pale tan, fine grain, patina blotches", [r"leather.?tan", r"tan.?leather", r"veg.?tan", r"natural.?leather"],
        [0.50, 0.29, 0.14], rough=0.55, grain_size=0.0005, grain_depth=0.45, wear=0.25, wear_color=[0.62, 0.42, 0.24], color_var=0.6)
leather("leather_oxblood", "Oxblood / burgundy polished leather (shoes, upholstery)", [r"oxblood", r"burgundy", r"cordovan", r"red.?leather", r"leather.?red"],
        [0.16, 0.02, 0.018], rough=0.3, grain_size=0.0004, grain_depth=0.35, pores=0.25, wear=0.2, wear_color=[0.34, 0.08, 0.05], sheen=0.15)
leather("leather_worn", "Old distressed brown leather: deep creases, heavy lightened wear", [r"(worn|old|distressed|vintage).?leather", r"leather.?(worn|old)"],
        [0.13, 0.065, 0.035], rough=0.6, grain_size=0.0009, grain_depth=0.8, wrinkles=0.9, wrinkle_scale=0.014, wear=0.6, wear_color=[0.44, 0.30, 0.18], color_var=0.8)
leather("leather_white", "White / cream upholstery leather", [r"white.?leather", r"cream.?leather", r"leather.?(white|cream)"],
        [0.76, 0.73, 0.66], rough=0.5, grain_size=0.0008, wear=0.05, wear_color=[0.6, 0.55, 0.45], color_var=0.2)
def lthr(name, doc, match, base, rough=0.5, **layer):
    add(name, doc, ["leatherette", "camera", "synthetic"], match, base=base, roughness=rough, specular=1.0, procs=[L("leatherette", **layer)])
lthr("leatherette_black", "Black camera-body leatherette: fine regular pebble grain, satin", [r"leatherette", r"vulcanite", r"covering", r"grip.?cover", r"body.?cover", r"faux.?leather"],
     [0.022, 0.022, 0.023], rough=0.5, style=0, size=0.0009, depth=0.7, gloss=0.35)
lthr("leatherette_sharkskin", "Black sharkskin-pattern camera covering: elongated pointed grain", [r"sharkskin", r"shark.?skin"],
     [0.02, 0.02, 0.021], rough=0.5, style=1, size=0.0011, depth=0.8, gloss=0.4)
lthr("leatherette_diamond", "Black diamond-embossed rubberised covering / grip", [r"diamond.?(grip|cover|emboss|leatherette)"],
     [0.025, 0.025, 0.026], rough=0.6, style=2, size=0.0016, depth=0.8, gloss=0.2)
lthr("leatherette_vulcanite", "Vintage vulcanite (hard rubber) camera covering: crinkled morocco grain, slightly brown-black, dusty grooves", [r"(old|vintage).?vulcanite", r"vulcanite.?(old|vintage)", r"ebonite", r"morocco", r"hard.?rubber"],
     [0.028, 0.024, 0.021], rough=0.42, style=3, size=0.0012, depth=0.8, gloss=0.5, dust=0.25)
lthr("bookcloth_red", "Red book cloth / embossed cover material", [r"book.?cloth", r"book.?cover", r"buckram"], [0.30, 0.03, 0.03], rough=0.65, style=0, size=0.0005, depth=0.5, gloss=0.1)
add("suede_tan", "Tan suede / nubuck with brushed nap marks", ["leather", "textile", "soft"], [r"suede", r"nubuck", r"alcantara", r"chamois"],
    base=[0.42, 0.27, 0.15], roughness=0.95, specular=0.3, sheen_roughness=0.35, procs=[L("suede")])
def fabric(name, doc, match, base, rough=0.85, tags=(), **layer):
    add(name, doc, ["textile", "fabric"] + list(tags), match, base=base, roughness=rough, specular=0.5, sheen_roughness=0.4, procs=[L("fabric_weave", **layer)])
fabric("linen_natural", "Natural linen: plain weave, slubby undyed flax", [r"linen", r"flax", r"^fabric$", r"^(?!.*(black|military|olive|book)).*(fabric|cloth|textile|drape)"], [0.62, 0.55, 0.42],
       style=0, thread_size=0.0005, color_var=0.6, fuzz=0.4, sheen=0.2)
fabric("cotton_white", "White cotton shirting: fine plain weave", [r"cotton", r"shirt", r"bed.?sheet", r"muslin"], [0.80, 0.80, 0.78], style=0, thread_size=0.00025, depth=0.4, color_var=0.15, fuzz=0.5, sheen=0.25)
fabric("canvas", "Heavy cotton canvas / duck: basket weave, ecru", [r"^(?!.*(olive|military)).*canvas", r"tarp", r"sailcloth"], [0.56, 0.50, 0.38], style=2, thread_size=0.0007, depth=0.8, color_var=0.4, fuzz=0.3, sheen=0.1)
fabric("canvas_olive", "Olive-drab military canvas", [r"olive.?(canvas|drab|cloth)", r"military.?(canvas|cloth|fabric)", r"od.?green"], [0.13, 0.14, 0.07], style=2, thread_size=0.0007, depth=0.8, color_var=0.4, fuzz=0.3, sheen=0.1)
fabric("denim", "Indigo denim: 2/2 twill, blue warp over white weft", [r"denim", r"jeans", r"twill"], [0.035, 0.07, 0.19], style=1, thread_size=0.0005, depth=0.7,
       weft_color=[0.62, 0.64, 0.66], weft_mix=1.0, color_var=0.5, fuzz=0.3, sheen=0.15)
fabric("wool_suiting_grey", "Charcoal wool suiting: fine twill, soft and fuzzy", [r"wool", r"suiting", r"tweed", r"flannel"], [0.07, 0.07, 0.075], style=1, thread_size=0.0004, depth=0.5,
       weft_color=[0.13, 0.13, 0.14], weft_mix=1.0, color_var=0.5, fuzz=0.8, sheen=0.5)
fabric("burlap", "Burlap / hessian: coarse open plain weave jute", [r"burlap", r"hessian", r"jute", r"sack"], [0.42, 0.30, 0.16], rough=0.95, style=0, thread_size=0.0018, depth=1.0, color_var=0.8, fuzz=0.6, sheen=0.1)
fabric("satin_ivory", "Ivory silk satin: smooth glossy floats", [r"satin.?(fabric|cloth|silk)", r"(^|_)silk($|_)"], [0.78, 0.72, 0.60], rough=0.35, style=3, thread_size=0.0002, depth=0.3, color_var=0.1, fuzz=0.0, sheen=0.6)
fabric("backdrop_black", "Black cotton stage / photo backdrop cloth (duvetyne-like)", [r"backdrop", r"duvetyne", r"black.?(cloth|fabric)", r"curtain"], [0.012, 0.012, 0.013], rough=0.95, style=1, thread_size=0.0004, depth=0.5, color_var=0.2, fuzz=1.0, sheen=0.3)
add("felt_green", "Green wool felt / baize (display tables, case linings)", ["textile", "soft"], [r"^(?!.*gr[ae]y).*felt", r"baize"], base=[0.03, 0.16, 0.07], roughness=1.0, specular=0.2, sheen_roughness=0.5, procs=[L("felt")])
add("felt_grey", "Grey industrial wool felt", ["textile", "soft"], [r"gr[ae]y.?felt", r"felt.?gr[ae]y"], base=[0.22, 0.22, 0.22], roughness=1.0, specular=0.2, sheen_roughness=0.5, procs=[L("felt", color_var=0.5)])
add("velvet_red", "Deep red velvet (museum drapes, jewellery trays): strong sheen, crushed pile marks", ["textile", "soft", "sheen"], [r"^(?!.*black).*velvet", r"velour", r"plush"],
    base=[0.16, 0.008, 0.012], roughness=1.0, specular=0.1, sheen_roughness=0.3, procs=[L("velvet", sheen_tint=[1.0, 0.45, 0.4])])
add("velvet_black", "Black velvet display cloth: near-total absorption with a faint grazing sheen", ["textile", "soft", "sheen", "black"], [r"black.?velvet", r"velvet.?black", r"flock"],
    base=[0.006, 0.006, 0.007], roughness=1.0, specular=0.05, sheen_roughness=0.3, procs=[L("velvet", sheen=0.5, sheen_tint=[0.6, 0.6, 0.65])])
add("paper_white", "White uncoated paper: slight fibre tooth and formation", ["paper"], [r"^paper$", r"^(?!.*(backdrop|seamless|old|sand|kraft)).*paper", r"(^|_)page"], base=[0.82, 0.81, 0.78], roughness=0.85, specular=0.5,
    subsurface=0.2, sss_radius=[0.0006, 0.0006, 0.0005], procs=[L("paper")])
add("paper_backdrop", "Seamless photo-studio backdrop paper, neutral light grey", ["paper", "studio", "ground"], [r"seamless", r"backdrop.?paper", r"paper.?backdrop", r"^cyc$", r"cyclorama"], base=[0.62, 0.62, 0.62], roughness=0.9, specular=0.4,
    procs=[L("paper", fiber_amount=0.2, mottle=0.08)])
add("paper_parchment", "Aged parchment / laid paper: yellowed, cloudy, laid lines", ["paper", "aged"], [r"parchment", r"vellum", r"old.?paper", r"manuscript"], base=[0.72, 0.60, 0.40], roughness=0.8, specular=0.5,
    procs=[L("paper", fiber_amount=0.7, mottle=1.0, fleck_amount=0.2, fleck_color=[0.35, 0.22, 0.1], rib_spacing=0.001, rib_amount=0.5)])
add("cardboard", "Brown kraft corrugated cardboard: coarse fibres, flecks, faint flute ribs along X", ["paper", "packaging"], [r"cardboard", r"kraft", r"carton"], base=[0.46, 0.33, 0.19], roughness=0.9, specular=0.4,
    procs=[L("cardboard")])
add("cork", "Natural cork sheet: tan granules with dark pits", ["wood", "soft"], [r"cork"], base=[0.50, 0.34, 0.19], roughness=0.9, specular=0.4, procs=[L("cork")])
add("bark", "Rough furrowed tree bark (oak / pine) with lichen", ["nature", "wood"], [r"^(?!.*birch).*(^|_)bark", r"tree.?trunk", r"(^|_)log($|_)"], base=[0.20, 0.15, 0.11], roughness=0.95, procs=[L("bark")])
add("bark_birch", "Smooth-plated pale bark with dark fissures (birch-like)", ["nature", "wood"], [r"birch.?bark"], base=[0.72, 0.70, 0.64], roughness=0.8,
    procs=[L("bark", furrow_color=[0.04, 0.035, 0.03], plate_size=0.05, elongation=0.35, depth=0.002, flake=0.3, lichen_amount=0.05)])
add("moss", "Thick green moss carpet", ["nature", "ground"], [r"^moss", r"moss$", r"lichen"], base=[0.07, 0.13, 0.025], roughness=0.95, procs=[L("moss")])
add("stone_mossy", "Weathered grey limestone partly overgrown with moss on tops and in crevices", ["nature", "stone", "ground"], [r"mossy", r"moss.?stone", r"garden.?stone", r"ruin"], base=[0.40, 0.39, 0.35], roughness=0.9,
    procs=[L("limestone", bed_color=[0.30, 0.29, 0.25], fleck_amount=0.1), L("moss", coverage=0.45)])
add("soil", "Dark brown garden soil with clods and a few stones", ["ground", "nature"], [r"^(?!.*dry).*(soil|dirt|earth)", r"(^|_)mud($|_)", r"^ground$"], base=[0.10, 0.065, 0.04], roughness=0.95, procs=[L("soil")])
add("soil_dry", "Dry pale dusty earth with scattered stones", ["ground", "nature"], [r"dry.?(soil|earth|dirt)", r"dusty.?ground", r"desert.?floor"], base=[0.36, 0.27, 0.18], roughness=1.0,
    procs=[L("soil", stone_color=[0.45, 0.40, 0.33], stone_color2=[0.28, 0.22, 0.16], stone_amount=0.25, wetness=0.0)])
add("sand", "Beach / desert sand with wind ripples", ["ground", "nature"], [r"^sand$", r"(^|_)sand($|_)(?!.*(flat|fine|raked))", r"dune", r"beach"], base=[0.62, 0.50, 0.33], roughness=0.9, procs=[L("sand")])
add("sand_flat", "Fine pale raked sand without ripples (display stages, zen gardens)", ["ground", "nature", "studio"], [r"sand.?(flat|fine|raked)"], base=[0.70, 0.62, 0.48], roughness=0.9,
    procs=[L("sand", ripple_length=0.0, dunes=0.1, grain_size=0.0003)])
add("gravel", "Grey mixed gravel / river pebbles", ["ground", "nature"], [r"gravel", r"pebbles", r"shingle", r"ballast"], base=[0.10, 0.09, 0.08], roughness=0.8, procs=[L("gravel")])
add("asphalt", "Road asphalt: dark binder, grey aggregate, slight glints", ["ground", "urban"], [r"^(?!.*wet).*(asphalt|tarmac)", r"(^|_)road($|_)", r"bitumen"], base=[0.025, 0.025, 0.027], roughness=0.85, procs=[L("asphalt")])
add("asphalt_wet", "Wet asphalt with glossy damp patches", ["ground", "urban"], [r"wet.?(asphalt|road|tarmac)"], base=[0.018, 0.018, 0.02], roughness=0.7, procs=[L("asphalt", wetness=0.8)])
add("snow", "Fresh snow: bright, soft, sparkling, blue-tinted hollows", ["ground", "nature", "sss"], [r"snow"], base=[0.90, 0.91, 0.93], roughness=0.85, specular=0.6, ior=1.31,
    subsurface=0.9, sss_radius=[0.010, 0.014, 0.018], procs=[L("snow")])
add("ice", "Clear lake ice with frost patches, fractures and bubbles", ["ground", "nature", "transmissive"], [r"(^|_)ice($|_)", r"frozen"], base=[0.92, 0.96, 0.98], roughness=0.06, ior=1.31, transmission=0.92,
    absorption_color=[0.55, 0.80, 0.90], absorption_dist=0.4, procs=[L("ice")])
add("water_pond", "Calm pond / pool water surface with light ripples (put it on a plane above a darker floor)", ["ground", "nature", "transmissive", "water"], [r"^water", r"water$", r"pond", r"(^|_)pool", r"(^|_)lake"], base=[1, 1, 1], roughness=0.02, ior=1.333,
    transmission=1.0, absorption_color=[0.30, 0.62, 0.66], absorption_dist=1.5, procs=[L("water_surface", wave_length=0.35, wave_height=0.004, ripple_height=0.0006)])
add("water_sea", "Open sea surface: larger wave trains and wind chop, deep blue-green", ["ground", "nature", "transmissive", "water"], [r"(^|_)sea($|_)", r"sea.?water", r"ocean"], base=[1, 1, 1], roughness=0.03, ior=1.34,
    transmission=1.0, absorption_color=[0.08, 0.32, 0.42], absorption_dist=2.0, procs=[L("water_surface", wave_length=4.0, wave_height=0.18, ripple_length=0.15, ripple_height=0.006, spread=0.8)])
add("skin_light", "Simple light skin with pores and subsurface (mannequins, hands)", ["organic", "sss"], [r"^(?!.*(dark|shark)).*skin", r"flesh"], base=[0.62, 0.42, 0.32], roughness=0.45, specular=0.9, ior=1.4,
    subsurface=0.8, sss_radius=[0.0037, 0.0014, 0.0007], procs=[L("skin")])
add("skin_dark", "Simple dark skin with pores and subsurface", ["organic", "sss"], [r"dark.?skin", r"skin.?dark"], base=[0.16, 0.085, 0.055], roughness=0.42, specular=1.0, ior=1.4,
    subsurface=0.6, sss_radius=[0.0030, 0.0011, 0.0006], procs=[L("skin", blotch=0.15, blotch_color=[0.22, 0.07, 0.05])])
fabric("webbing_black", "Black nylon webbing (slings, camera straps): tight basket weave with a synthetic sheen", [r"webbing", r"nylon.?(strap|sling)", r"(^|_)sling($|_)", r"camera.?strap"], [0.018, 0.018, 0.02], rough=0.55,
       tags=["synthetic", "black"], style=2, thread_size=0.0009, depth=0.9, color_var=0.15, fuzz=0.05, sheen=0.35)
