#!/usr/bin/env python3
"""Generate the static homepage from site.config.json.

Usage:  python3 build.py

Outputs (all static files, no runtime dependency):
  index.html, sitemap.xml, robots.txt, assets/css/brand.css

Uses only the Python standard library. After building it audits the output
(missing local files, broken #anchors, leftover references to the reference
site's previous client) and prints warnings for any config value that is still
a [PLACEHOLDER].
"""
import datetime
import html
import json
import os
import re
import struct
import sys
from urllib.parse import quote

ROOT = os.path.dirname(os.path.abspath(__file__))
e = html.escape


# --------------------------------------------------------------------------
# Config helpers
# --------------------------------------------------------------------------
def is_ph(v):
    """True when a config value is empty or still a [PLACEHOLDER]."""
    return v is None or str(v).strip() == "" or re.fullmatch(r"\s*\[.*\]\s*", str(v)) is not None


def digits(s):
    return re.sub(r"\D", "", str(s or ""))


def join_places(items):
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def luminance(hex_color):
    r, g, b = (int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def load_config():
    with open(os.environ.get("SITE_CONFIG") or os.path.join(ROOT, "site.config.json"), encoding="utf-8") as fh:
        raw = json.load(fh)
    warnings = []
    c = {}
    c["name"] = raw["business_name"].strip()
    c["city"] = raw["city"].strip()
    c["state"] = raw["state"].strip()
    c["locations"] = [x.strip() for x in raw.get("service_locations", []) if not is_ph(x)]
    c["places"] = join_places([c["city"]] + c["locations"])

    dom = raw.get("domain", "").strip().rstrip("/")
    c["domain"] = dom if (not is_ph(dom) and re.match(r"https?://", dom)) else ""

    def phone_digits(v, plus):
        d = digits(v)
        if is_ph(v) or not d:
            return ""
        if not str(v).strip().startswith("+") and len(d) == 10:
            d = "91" + d  # assume India for bare 10-digit numbers
        return ("+" if plus else "") + d

    c["phone_display"] = raw["phone"].strip()
    c["tel"] = phone_digits(raw["phone"], True)
    c["wa"] = phone_digits(raw["whatsapp"], False)
    c["email"] = "" if is_ph(raw.get("email")) else raw["email"].strip()
    c["street"] = "" if is_ph(raw.get("address_street")) else raw["address_street"].strip()
    c["postal"] = "" if is_ph(raw.get("postal_code")) else raw["postal_code"].strip()
    c["geo_region"] = raw.get("geo_region", "").strip()
    if not re.fullmatch(r"[A-Z]{2}-[A-Z0-9]{1,3}", c["geo_region"]):
        c["geo_region"] = ""

    try:
        c["lat"], c["lng"] = float(raw["latitude"]), float(raw["longitude"])
        if not (-90 <= c["lat"] <= 90 and -180 <= c["lng"] <= 180):
            raise ValueError
    except (TypeError, ValueError):
        c["lat"] = c["lng"] = None

    hexre = r"#[0-9a-fA-F]{6}"
    c["primary"] = raw["brand_primary"].strip() if re.fullmatch(hexre, raw.get("brand_primary", "").strip()) else ""
    c["secondary"] = raw["brand_secondary"].strip() if re.fullmatch(hexre, raw.get("brand_secondary", "").strip()) else ""

    for key in ("logo", "favicon", "og_image"):
        p = raw.get(key, "")
        c[key] = p if p and os.path.isfile(os.path.join(ROOT, p)) else ""
    c["social"] = {k: v.strip() for k, v in raw.get("social", {}).items() if v and v.strip()}

    # Warnings for anything not supplied
    labels = {
        "business_name": "Business name", "domain": "Domain (canonical, sitemap, schema URL)", "city": "City",
        "state": "State", "phone": "Phone", "whatsapp": "WhatsApp number", "email": "Email",
        "address_street": "Street address", "postal_code": "Postal code", "latitude": "Latitude",
        "longitude": "Longitude", "brand_primary": "Primary brand colour", "brand_secondary": "Secondary brand colour",
        "geo_region": "geo.region code",
    }
    for k, label in labels.items():
        if is_ph(raw.get(k)) or (k == "domain" and not c["domain"]) or (k == "geo_region" and not c["geo_region"]):
            warnings.append(f"missing: {label} ({k})")
    if not c["locations"]:
        warnings.append("missing: service_locations (only the primary city is used)")
    if not c["logo"]:
        warnings.append(f"logo file not found ({raw.get('logo')}); a text wordmark is used until you add it")
    if not c["favicon"]:
        warnings.append(f"favicon file not found ({raw.get('favicon')}); no favicon link is emitted")
    if not c["og_image"]:
        warnings.append(f"og_image not found ({raw.get('og_image')}); no social preview image is emitted")
    return c, warnings


# --------------------------------------------------------------------------
# Image helpers (explicit width/height, never reference a missing file)
# --------------------------------------------------------------------------
def image_size(path):
    with open(path, "rb") as fh:
        d = fh.read(65536)
    if d[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", d[16:24])
    if d[:6] in (b"GIF87a", b"GIF89a"):
        return struct.unpack("<HH", d[6:10])
    if d[:4] == b"RIFF" and d[8:12] == b"WEBP":
        kind = d[12:16]
        if kind == b"VP8 ":
            return struct.unpack("<HH", d[26:30])[0] & 0x3FFF, struct.unpack("<HH", d[26:30])[1] & 0x3FFF
        if kind == b"VP8L":
            b = struct.unpack("<I", d[21:25])[0]
            return (b & 0x3FFF) + 1, ((b >> 14) & 0x3FFF) + 1
        if kind == b"VP8X":
            return 1 + int.from_bytes(d[24:27], "little"), 1 + int.from_bytes(d[27:30], "little")
    if d[:2] == b"\xff\xd8":
        i = 2
        while i < len(d) - 9:
            if d[i] != 0xFF:
                i += 1
                continue
            m = d[i + 1]
            if m in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", d[i + 5:i + 9])
                return w, h
            i += 2 + struct.unpack(">H", d[i + 2:i + 4])[0]
    return None


def img(path, alt, cls="", lazy=True, extra=""):
    full = os.path.join(ROOT, path)
    if not os.path.isfile(full):
        raise SystemExit(f"ERROR: image not found: {path}")
    size = image_size(full)
    dims = f' width="{size[0]}" height="{size[1]}"' if size else ""
    klass = f' class="{cls}"' if cls else ""
    load = ' loading="lazy" decoding="async"' if lazy else ""
    return f'<img src="{e(path)}" alt="{e(alt)}"{dims}{klass}{load}{extra}>'


# --------------------------------------------------------------------------
# Service catalogue. Image paths were checked against the local img/ folders.
# {c} = primary city, {pl} = city plus nearby service locations.
# --------------------------------------------------------------------------
SERVICES = [
    # ---- Invisible grills ----
    dict(id="ig-balcony", group="ig", title="Invisible Grills for Balcony", img="img/home-services/invisible-grill-for-balcony.webp",
         desc="Keep the view open while adding a slim barrier of tensioned stainless steel wires. We measure each balcony opening and fit the grill to suit homes and apartments in {c}."),
    dict(id="ig-window", group="ig", title="Invisible Grills for Windows", img="img/home-services/invisible-grills-windows.webp",
         desc="A fine wire grid protects a window without the heavy look of conventional bars. Sizes are matched to each frame, for houses, flats and offices in {c}."),
    dict(id="ig-staircase", group="ig", title="Invisible Grills for Staircases", img="img/our-services/invisible-grill-staircase.webp",
         desc="Fit a see-through safety barrier along open staircases and landings. A good choice when you want the stairwell to stay bright and open."),
    dict(id="ig-steel", group="ig", title="Stainless Steel Invisible Grills", img="img/home-services/stainless-steel-invisible-grills.webp",
         desc="Stainless steel wire grills suit balconies, windows and other openings where a corrosion-resistant, low-profile barrier is wanted. Ask us about wire spacing and fixing options for your site."),
    dict(id="ig-child", group="ig", title="Invisible Grills for Child Safety", img="assets/images/sliders/invisible-grill-for-child-safety.webp",
         desc="Closely spaced wires help keep curious children away from open balcony and window edges. Share the opening size and we will suggest suitable spacing."),
    dict(id="ig-pet", group="ig", title="Invisible Grills for Pet Safety", img="img/our-services/invisible-grill-pet-safety.webp",
         desc="Cats and other pets love windowsills and balcony edges. A closely spaced invisible grill lets them enjoy the view while staying indoors."),
    dict(id="ig-install", group="ig", title="Invisible Grill Installation", img="img/home-services/invisible-grills-installation.webp",
         desc="From measurement to fitting, we handle the full installation of invisible grills, planning the wire layout, fixing points and tensioning for each opening in {pl}."),
    dict(id="ig-dealers", group="ig", title="Invisible Grill Dealers", img="img/home-services/invisible-grill-for-apartments.webp",
         desc="Looking for an invisible grill dealer in {c}? We supply grill materials with fitting for individual homes as well as larger apartment requirements. Contact us with your requirement."),
    # ---- Safety nets ----
    dict(id="sn-balcony", group="sn", title="Balcony Safety Nets", img="img/home-services/balcony-safety-nets.webp",
         desc="Cover an exposed balcony with a net cut to its exact shape and fixed securely to the frame. Suitable for apartments and houses in {c}."),
    dict(id="sn-children", group="sn", title="Children Safety Nets", img="img/home-services/children-safety-nets.webp",
         desc="Reduce the risk of falls from balconies, windows and open stairwells with a net barrier sized to the opening. We install child safety nets for homes and apartments in {pl}."),
    dict(id="sn-pets", group="sn", title="Pet Safety Nets", img="img/home-services/pet-safety-nets.webp",
         desc="Keep cats and dogs safely inside with a net barrier across the balcony opening, fitted to suit the layout of your balcony."),
    dict(id="sn-grill-balcony", group="sn", title="Grill Balcony Safety Nets", img="img/home-services/grill-balcony-safety-nets.webp",
         desc="If your balcony already has a metal grill, a net across it closes the gaps that small children, pets and birds can slip through."),
    dict(id="sn-building", group="sn", title="Building Safety Nets", img="img/home-services/building-safety-nets.webp",
         desc="Netting can protect selected building openings and exposed edges in residential and commercial buildings. Share the site dimensions and we will plan the coverage."),
    dict(id="sn-construction", group="sn", title="Construction Safety Nets", img="img/home-services/construction-safety-nets.webp",
         desc="Construction sites often need netting around specific openings or work zones. Send us your project details to discuss measurements and fitting in {c}."),
    dict(id="sn-industrial", group="sn", title="Industrial Safety Nets", img="img/home-services/industrial-safety-nets.webp",
         desc="Netting can mark off work areas or cover selected openings in factories, warehouses and commercial buildings. Contact us to discuss the layout and fitting."),
    dict(id="sn-duct", group="sn", title="Duct Area Safety Nets", img="img/home-services/duct-area-safety-nets.webp",
         desc="Open ducts and shafts can be screened with netting sized to the opening, leaving room for access and maintenance. Suitable for apartments and offices."),
    dict(id="sn-open", group="sn", title="Open Area &amp; Terrace Safety Nets", img="img/home-services/open-area-safety-nets.webp",
         desc="Cover an open space such as a terrace, courtyard or shaft with netting measured for that area. We install for residential and commercial properties in {pl}."),
    dict(id="sn-staircase", group="sn", title="Staircase Safety Nets", img="img/home-services/staircase-safety-nets.webp",
         desc="Fit a net around open staircases and stairwells to close exposed gaps. Suitable for homes, apartment blocks, schools and offices."),
    dict(id="sn-glass", group="sn", title="Glass Safety Nets", img="img/home-services/glass-safety-nets.webp",
         desc="For suitable glazed areas, a fitted net adds a protective barrier while still letting light through."),
    dict(id="sn-pool", group="sn", title="Swimming Pool Safety Nets", img="img/home-services/swimming-pool-safety-nets.webp",
         desc="A pool net acts as a protective cover over suitable pools when they are not in use. Contact us to review your pool layout and fixing needs."),
    dict(id="sn-monkey", group="sn", title="Monkey Safety Nets", img="img/home-services/monkey-safety-nets.webp",
         desc="Screen balconies, windows and open areas against monkeys while keeping air flowing through the space."),
    dict(id="sn-mosquito", group="sn", title="Mosquito Nets", img="img/home-services/mosquito-nets.webp",
         desc="Keep rooms ventilated and insects out with fitted mosquito mesh for windows and doors, measured for houses and apartments in {c}."),
    # ---- Bird protection ----
    dict(id="bn-pigeon", group="bn", title="Pigeon Safety Nets", img="img/home-services/pigeon-safety-nets.webp",
         desc="Keep pigeons out of balconies, ducts and other open areas with a fitted net barrier. We handle pigeon net installation, including balcony pigeon nets and anti-bird nets, for homes and apartment buildings in {pl}."),
    dict(id="bn-spikes", group="bn", title="Bird Spikes", img="img/home-services/bird-spikes.webp",
         desc="For ledges, parapets and sills where birds settle, spikes help discourage perching. Ask us about placement and installation."),
    # ---- Sports nets ----
    dict(id="sp-box", group="sp", title="Box Cricket Net Installation", img="img/home-services/box-cricket-net.webp",
         desc="Create a defined playing area with box cricket netting made to suit your site, for turfs, academies, schools and private grounds in {pl}."),
    dict(id="sp-practice", group="sp", title="Cricket Practice Nets", img="img/home-services/cricket-practice-nets.webp",
         desc="Set up a batting or bowling lane with practice netting planned around the space you have available."),
    dict(id="sp-terrace", group="sp", title="Terrace Cricket Nets", img="img/home-services/terrace-top-nets.webp",
         desc="Make a terrace more practical for cricket practice with netting arranged around the playing area. Ask for a measured setup for suitable homes, schools and facilities."),
    dict(id="sp-ballstop", group="sp", title="Sports Ball Stop &amp; Football Nets", img="assets/images/sliders/box-cricket-net-installation.webp",
         desc="Keep balls inside the ground with ball stop netting for football, cricket and other sports. We also handle sports net installation for fields, courts and compounds in {pl}."),
    # ---- Cloth hangers ----
    dict(id="ch-balcony", group="ch", title="Balcony Cloth Hangers", img="img/home-services/balcony-cloth-hangers.webp",
         desc="Make better use of your balcony with a cloth hanger arranged to its size and layout. We measure and fit it for home drying setups in {c}."),
    dict(id="ch-pulley", group="ch", title="Pulley Cloth Hangers", img="img/home-services/pulley-cloth-hangers.webp",
         desc="A pulley hanger makes use of overhead space and lets you lower the rack to reach your laundry."),
    dict(id="ch-ceiling", group="ch", title="Ceiling Cloth Hangers", img="img/home-services/ceiling-cloths-hangers.webp",
         desc="Keep floor space clear with a ceiling-mounted drying rack suited to your balcony or utility area."),
]
BY_ID = {s["id"]: s for s in SERVICES}
GROUPS = [
    ("ig", "Invisible Grills"), ("sn", "Safety Nets"), ("bn", "Bird Protection"),
    ("sp", "Sports Nets"), ("ch", "Cloth Hangers"),
]

# Navigation: (label, service id). Several labels deliberately share a card
# (e.g. every pigeon-net variation points to the pigeon card).
NAV = [
    ("Invisible Grills", [
        ("Balcony Invisible Grills", "ig-balcony"), ("Window Invisible Grills", "ig-window"),
        ("Staircase Invisible Grills", "ig-staircase"), ("Stainless Steel Invisible Grills", "ig-steel"),
        ("Child Safety Invisible Grills", "ig-child"), ("Pet Safety Invisible Grills", "ig-pet"),
        ("Invisible Grill Installation", "ig-install"), ("Invisible Grill Dealers", "ig-dealers"),
    ]),
    ("Safety Nets", [
        ("Balcony Safety Nets", "sn-balcony"), ("Children Safety Nets", "sn-children"), ("Pet Safety Nets", "sn-pets"),
        ("Grill Balcony Safety Nets", "sn-grill-balcony"), ("Terrace Safety Nets", "sn-open"),
        ("Building Safety Nets", "sn-building"), ("Construction Safety Nets", "sn-construction"),
        ("Industrial Safety Nets", "sn-industrial"), ("Duct Area Safety Nets", "sn-duct"),
        ("Open Area Safety Nets", "sn-open"), ("Staircase Safety Nets", "sn-staircase"),
        ("Glass Safety Nets", "sn-glass"), ("Swimming Pool Safety Nets", "sn-pool"),
        ("Monkey Safety Nets", "sn-monkey"), ("Mosquito Nets", "sn-mosquito"),
    ]),
    ("Bird Nets", [
        ("Pigeon Safety Nets", "bn-pigeon"), ("Pigeon Net Installation", "bn-pigeon"),
        ("Balcony Pigeon Nets", "bn-pigeon"), ("Anti-Bird Nets", "bn-pigeon"), ("Bird Spikes", "bn-spikes"),
    ]),
    ("Sports Nets", [
        ("Cricket Practice Nets", "sp-practice"), ("Box Cricket Nets", "sp-box"), ("Terrace Cricket Nets", "sp-terrace"),
        ("Football Ball Stop Nets", "sp-ballstop"), ("Sports Ball Stop Nets", "sp-ballstop"),
        ("Sports Nets Installation", "sp-ballstop"),
    ]),
    ("Cloth Hangers", [
        ("Balcony Cloth Hangers", "ch-balcony"), ("Pulley Cloth Hangers", "ch-pulley"), ("Ceiling Cloth Hangers", "ch-ceiling"),
    ]),
]

# Hero slides: (title, CSS class that selects the background in style.css, service id)
HERO = [
    ("Invisible Grills for Balconies in {c}", "item-two3", "ig-balcony"),
    ("Box Cricket Net Installation in {c}", "item-6", "sp-box"),
    ("Invisible Grill Installation in {c}", "item-two1", "ig-install"),
    ("Balcony Safety Nets in {c}", "", "sn-balcony"),
    ("Balcony Cloth Hangers in {c}", "item-two11", "ch-balcony"),
    ("Pigeon Safety Nets in {c}", "item-two", "bn-pigeon"),
    ("Invisible Grills for Child &amp; Pet Safety in {c}", "item-two2", "ig-child"),
    ("Children Safety Nets in {c}", "item-three", "sn-children"),
    ("Building Safety Nets in {c}", "item-4", "sn-building"),
    ("Cricket Practice Nets in {c}", "item-5", "sp-practice"),
]

# "Our Services" quick grid: (label, image, service id)
QUICK = [
    ("Balcony Invisible Grills", "img/our-services/invisible-grill-balcony.webp", "ig-balcony"),
    ("Box Cricket Nets", "img/our-services/box-cricket-net-installation.webp", "sp-box"),
    ("Balcony Safety Nets", "img/our-services/balcony-safety-nets.webp", "sn-balcony"),
    ("Balcony Cloth Hangers", "img/our-services/cloth-hangers-for-balcony-pulley-dry.jpg", "ch-balcony"),
    ("Cricket Nets", "img/our-services/cricket-nets.webp", "sp-practice"),
    ("Window Invisible Grills", "img/our-services/invisible-grill-windows.webp", "ig-window"),
    ("Pigeon &amp; Bird Nets", "img/our-services/pigeon-nets.webp", "bn-pigeon"),
    ("Staircase Invisible Grills", "img/our-services/invisible-grill-staircase.webp", "ig-staircase"),
    ("Stainless Steel Invisible Grills", "img/our-services/ss-invisible-grill.webp", "ig-steel"),
    ("Pet Safety Invisible Grills", "img/our-services/invisible-grill-pet-safety.webp", "ig-pet"),
    ("Building Safety Nets", "img/our-services/building-safety-nets.webp", "sn-building"),
    ("Bird Spikes", "img/our-services/bird-spikes.webp", "bn-spikes"),
]


# --------------------------------------------------------------------------
# Builders
# --------------------------------------------------------------------------
def build(c):
    n, city, state, places = e(c["name"]), e(c["city"]), e(c["state"]), e(c["places"])
    fmt = lambda s: s.format(c=city, pl=places)  # service copy contains pre-escaped entities
    tel_href = f"tel:{c['tel']}" if c["tel"] else "#contact"
    wa_base = f"https://wa.me/{c['wa']}" if c["wa"] else "#contact"

    def wa(msg):
        return f"{wa_base}?text={quote(msg)}" if c["wa"] else "#contact"

    wa_general = wa(f"Hello {c['name']}, I would like to enquire about invisible grills, safety nets, pigeon nets, "
                    f"cricket nets or cloth hangers in {c['city']}. Could you share details and sample photos?")

    def wa_service(title):
        plain = html.unescape(title)
        return wa(f"Hello {c['name']}, I would like to know more about {plain} in {c['city']}. Please share details and sample photos.")

    def anchor(sid):
        return f"#svc-{sid}"

    # ---- logo ----
    if c["logo"]:
        logo_header = img(c["logo"], f"{c['name']} logo", lazy=False)
        logo_footer = img(c["logo"], f"{c['name']} logo", extra=' style="border-radius:10px;"')
    else:
        wordmark = f'<span class="text-logo">{n}<small>Invisible Grills &amp; Safety Nets</small></span>'
        logo_header = logo_footer = wordmark

    # ---- head meta + schema ----
    title = f"Invisible Grills & Safety Nets in {c['city']} | {c['name']}"
    desc = (f"{c['name']} installs balcony invisible grills, child and pet safety nets, pigeon nets, sports nets and "
            f"cloth hangers in {c['places']}." + (f" Call {c['phone_display']}." if c["tel"] else ""))
    url = c["domain"] + "/" if c["domain"] else ""
    og_img = f"{c['domain']}/{c['og_image']}" if (c["domain"] and c["og_image"]) else ""
    m = ['<meta name="robots" content="index, follow, max-image-preview:large">',
         f'<title>{e(title, quote=False)}</title>',
         f'<meta name="description" content="{e(desc)}">',
         f'<meta name="author" content="{n}">']
    if c["geo_region"]:
        m.append(f'<meta name="geo.region" content="{e(c["geo_region"])}">')
    if not is_ph(c["city"]):
        place = c["city"] + (", " + c["state"] if not is_ph(c["state"]) else "")
        m.append(f'<meta name="geo.placename" content="{e(place)}">')
    if c["lat"] is not None:
        m.append(f'<meta name="geo.position" content="{c["lat"]};{c["lng"]}">')
        m.append(f'<meta name="ICBM" content="{c["lat"]}, {c["lng"]}">')
    if c["primary"]:
        m.append(f'<meta name="theme-color" content="{c["primary"]}">')
    if c["favicon"]:
        m.append(f'<link rel="icon" href="{e(c["favicon"])}">')
        m.append(f'<link rel="apple-touch-icon" href="{e(c["favicon"])}">')
    if url:
        m.append(f'<link rel="canonical" href="{e(url)}">')
    m += ['<meta property="og:type" content="website">',
          f'<meta property="og:title" content="{e(title)}">',
          f'<meta property="og:description" content="{e(desc)}">',
          f'<meta property="og:site_name" content="{n}">',
          '<meta property="og:locale" content="en_IN">']
    if url:
        m.append(f'<meta property="og:url" content="{e(url)}">')
    if og_img:
        m.append(f'<meta property="og:image" content="{e(og_img)}">')
    m += ['<meta name="twitter:card" content="summary_large_image">',
          f'<meta name="twitter:title" content="{e(title)}">',
          f'<meta name="twitter:description" content="{e(desc)}">']
    if og_img:
        m.append(f'<meta name="twitter:image" content="{e(og_img)}">')

    schema = {"@context": "https://schema.org", "@type": "HomeAndConstructionBusiness", "name": c["name"]}
    if url:
        schema["url"] = url
        schema["@id"] = url + "#business"
    if og_img:
        schema["image"] = og_img
    if c["tel"]:
        schema["telephone"] = c["tel"]
    if c["email"]:
        schema["email"] = c["email"]
    addr = {"@type": "PostalAddress", "addressCountry": "IN"}
    if not is_ph(c["city"]):
        addr["addressLocality"] = c["city"]
    if c["state"] and not is_ph(c["state"]):
        addr["addressRegion"] = c["state"]
    if c["street"]:
        addr["streetAddress"] = c["street"]
    if c["postal"]:
        addr["postalCode"] = c["postal"]
    schema["address"] = addr
    if c["lat"] is not None:
        schema["geo"] = {"@type": "GeoCoordinates", "latitude": c["lat"], "longitude": c["lng"]}
    served = ([c["city"]] if not is_ph(c["city"]) else []) + c["locations"]
    if served:
        schema["areaServed"] = [{"@type": "City", "name": x} for x in served]
    schema["description"] = desc
    schema["hasOfferCatalog"] = {
        "@type": "OfferCatalog", "name": "Invisible grills, safety nets and related services",
        "itemListElement": [{"@type": "Offer", "itemOffered": {"@type": "Service", "name": html.unescape(s["title"])}} for s in SERVICES],
    }
    if c["social"]:
        schema["sameAs"] = list(c["social"].values())
    m.append('<script type="application/ld+json">\n' + json.dumps(schema, indent=2, ensure_ascii=False).replace("</", "<\\/") + "\n</script>")
    head_meta = "\n".join(m)

    # ---- ticker ----
    names = [html.unescape(x["title"]) for x in SERVICES]
    ticker = e(", ".join(names)) + e(f" | Installation services in {c['places']}.")

    # ---- navigation ----
    nav = []
    nav.append('<li class="nav-item"><a href="index.html" class="nav-link">Home <i class="bx bx-caret-down" aria-hidden="true"></i></a>'
               '<ul class="dropdown-menu"><li><a href="#about">About Us</a></li><li><a href="#gallery">Gallery</a></li>'
               '<li><a href="#why-us">Why Choose Us</a></li></ul></li>')
    for label, items in NAV:
        lis = "".join(f'<li><a href="{anchor(sid)}">{e(t)}</a></li>' for t, sid in items)
        nav.append(f'<li class="nav-item"><a href="#services" class="nav-link">{e(label)} <i class="bx bx-caret-down" aria-hidden="true"></i></a>'
                   f'<ul class="dropdown-menu">{lis}</ul></li>')
    nav.append('<li class="nav-item"><a href="#contact" class="nav-link">Contact</a></li>')
    nav_html = "\n".join("            " + x for x in nav)

    # ---- hero ----
    slides = []
    for i, (t, klass, sid) in enumerate(HERO):
        tag = "h1" if i == 0 else "h2"
        slides.append(
            f'    <div class="main-slides-item {klass}">\n      <div class="container">\n        <div class="main-slides-content">\n'
            f'          <{tag} class="slide-title">{fmt(t)}</{tag}>\n          <div class="slides-btn">\n'
            f'            <a href="{tel_href}" class="btn-call"><i class="bx bx-phone-call" aria-hidden="true"></i> Contact Us</a>\n'
            f'          </div>\n        </div>\n      </div>\n    </div>')
    hero_html = "\n".join(slides)

    # ---- quick grid ----
    quick = []
    for label, path, sid in QUICK:
        quick.append(
            '    <div class="rg-card-box">\n      <div class="rg-card-img">\n'
            f'        <a class="rg-card-link" href="{anchor(sid)}">{img(path, html.unescape(label) + " in " + c["city"])}</a>\n'
            f'        <div class="rg-wa-icon"><a href="{tel_href}" aria-label="Call about {e(html.unescape(label))}"><i class="flaticon-phone-call" aria-hidden="true"></i></a></div>\n'
            f'      </div>\n      <div class="rg-card-body"><a class="rg-card-link" href="{anchor(sid)}"><h3>{label}</h3></a></div>\n    </div>')
    quick_html = "\n".join(quick)

    # ---- service groups ----
    groups = []
    for gid, gname in GROUPS:
        cards = []
        for s in [x for x in SERVICES if x["group"] == gid]:
            alt = f"{html.unescape(s['title'])} in {c['city']}"
            cards.append(
                f'      <div class="col-lg-4 col-md-6" id="svc-{s["id"]}">\n        <article class="single-blog">\n'
                f'          <div class="blog-image">{img(s["img"], alt)}\n'
                f'            <div class="tag"><a href="{tel_href}" aria-label="Call about {e(html.unescape(s["title"]))}"><i class="flaticon-phone-call" aria-hidden="true"></i></a></div>\n          </div>\n'
                f'          <div class="blog-content">\n            <h4>{s["title"]}</h4>\n            <p>{fmt(s["desc"])}</p>\n'
                f'            <div class="blog-btn">\n'
                f'              <a href="{wa_service(s["title"])}" target="_blank" rel="noopener" class="btn-wa"><i class="bx bxl-whatsapp" aria-hidden="true"></i> Enquire</a>\n'
                f'              <a href="{tel_href}" class="btn-call"><i class="bx bx-phone-call" aria-hidden="true"></i> {e(c["phone_display"])}</a>\n'
                f'            </div>\n          </div>\n        </article>\n      </div>')
        groups.append(f'    <h3 class="service-group-title">{gname} in {city}</h3>\n    <div class="row justify-content-center service-row">\n'
                      + "\n".join(cards) + "\n    </div>")
    service_groups = "\n".join(groups)

    # ---- accordion ----
    why = [
        ("img/maintenance.png", "Site Measurement &amp; Planning",
         "Tell us which area you want to secure and how it will be used. We review the opening and its measurements with you to suggest a suitable grill or net option."),
        ("img/medal.png", "Materials Matched to the Job",
         "Balcony grills, bird nets and sports enclosures each need different materials and fittings. We explain the options for your site so you can choose with confidence."),
        ("img/value.png", f"Local Service in {places}",
         f"We serve homes, apartments, businesses and sports facilities in {places}. Call or message us to discuss your requirement."),
    ]
    acc = []
    for i, (p, t, d) in enumerate(why):
        on = i == 0
        acc.append(
            '            <div class="accordion-item">\n'
            f'              <div class="accordion-title{" active" if on else ""}" role="button" tabindex="0" aria-expanded="{"true" if on else "false"}">\n'
            f'                <i>{img(p, "", extra=' style="height:50px;width:auto;"')}</i>\n                <h3>{t}</h3>\n              </div>\n'
            f'              <div class="accordion-content{" show" if on else ""}">\n                <p>{d}</p>\n'
            f'                <a class="offer-btn" href="{tel_href}">Call {e(c["phone_display"])}</a>\n              </div>\n            </div>')
    accordion = "\n".join(acc)

    # ---- gallery ----
    gallery_items = [
        ("img/blog/gall2-invisible-grills.webp", f"Invisible grills fitted on a balcony, an example of our work offered in {c['city']}"),
        ("img/blog/gall1-balcony-safety-nets.webp", f"Balcony safety net installation example for {c['city']} apartments"),
        ("img/blog/gall3-open-area-safety-nets.webp", f"Open area safety net installation example for {c['city']} buildings"),
    ]
    gal = []
    for p, alt in gallery_items:
        gal.append(
            '      <div class="col-lg-4 col-md-6">\n        <figure class="gallery-item">\n'
            f'          <a href="{p}" data-lightbox data-alt="{e(alt)}" aria-label="View larger: {e(alt)}">{img(p, alt)}</a>\n'
            f'          <a class="gallery-item__call" href="{tel_href}" aria-label="Call {n}"><i class="flaticon-phone-call" aria-hidden="true"></i></a>\n'
            '        </figure>\n      </div>')
    gallery = "\n".join(gal)

    # ---- footer ----
    contact = [f'            <li><i class="flaticon-phone-call" aria-hidden="true"></i><span>Phone:</span> <a href="{tel_href}">{e(c["phone_display"])}</a></li>']
    if c["email"]:
        contact.append(f'            <li><i class="flaticon-mail" aria-hidden="true"></i><span>Email:</span> <a href="mailto:{e(c["email"])}">{e(c["email"])}</a></li>')
    addr_parts = [x for x in [c["street"], c["city"], c["state"] if not is_ph(c["state"]) else "", c["postal"]] if x]
    contact.append('            <li><i class="flaticon-placeholder" aria-hidden="true"></i><span>Location:</span> '
                   f'<address>{e(", ".join(addr_parts))}.<br>Serving {places}.</address></li>')
    maps_link = f"https://www.google.com/maps?q={c['lat']},{c['lng']}" if c["lat"] is not None else ""
    if maps_link:
        contact.append(f'            <li><i class="bx bx-map" aria-hidden="true"></i><a href="{maps_link}" target="_blank" rel="noopener">Get directions on Google Maps</a></li>')

    share = [f'            <a class="round-btn round-btn--call" href="{tel_href}" aria-label="Call {n}"><i class="bx bx-phone-call" aria-hidden="true"></i></a>',
             f'            <a class="round-btn round-btn--wa" href="{wa_general}" target="_blank" rel="noopener" aria-label="WhatsApp {n}"><i class="bx bxl-whatsapp" aria-hidden="true"></i></a>']
    if c["email"]:
        share.append(f'            <a class="round-btn round-btn--mail" href="mailto:{e(c["email"])}" aria-label="Email {n}"><i class="bx bx-envelope" aria-hidden="true"></i></a>')
    icons = {"facebook": "bxl-facebook", "instagram": "bxl-instagram", "youtube": "bxl-youtube"}
    for key, link in c["social"].items():
        share.append(f'            <a class="round-btn round-btn--social" href="{e(link)}" target="_blank" rel="noopener" aria-label="{e(key.title())}"><i class="bx {icons.get(key, "bx-link-external")}" aria-hidden="true"></i></a>')

    def links(group_ids):
        out = []
        for gid in group_ids:
            gname = dict(GROUPS)[gid]
            lis = "\n".join(f'              <li><a href="{anchor(s["id"])}">{s["title"]}</a></li>' for s in SERVICES if s["group"] == gid)
            out.append(f'          <h3>{gname}</h3>\n          <ul class="quick-links">\n{lis}\n          </ul>')
        return "\n".join(out)

    cols = []
    for ids in (["ig", "bn"], ["sn"], ["sp", "ch"]):
        cols.append('      <div class="col-lg-3 col-sm-6">\n        <div class="single-footer-widget">\n' + links(ids) + "\n        </div>\n      </div>")

    # ---- about / offer images ----
    ctx = {
        "HEAD_META": head_meta, "TICKER": ticker, "NAME": n, "CITY": city, "STATE": state, "PLACES": places,
        "PHONE": e(c["phone_display"]), "TEL_HREF": tel_href, "WA_GENERAL": wa_general,
        "LOGO_HEADER": logo_header, "LOGO_FOOTER": logo_footer, "NAV": nav_html, "HERO_SLIDES": hero_html,
        "QUICK_GRID": quick_html, "SERVICE_GROUPS": service_groups, "ACCORDION": accordion, "GALLERY": gallery,
        "FOOTER_CONTACT": "\n".join(contact), "FOOTER_SHARE": "\n".join(share), "FOOTER_COLUMNS": "\n".join(cols),
        "YEAR": str(datetime.date.today().year),
        "IMG_ABOUT_MAIN": img("img/about/about-us.png", f"Invisible grills, balcony nets and sports nets installed for customers in {c['city']}"),
        "IMG_ABOUT_STRIP": img("assets/images/about/about-2.jpg", "", extra=' aria-hidden="true"'),
        "IMG_OFFER": img("img/about/footer.webp", f"Pigeon nets, balcony safety nets and invisible grills offered in {c['city']}"),
    }
    with open(os.path.join(ROOT, "src", "index.template.html"), encoding="utf-8") as fh:
        page = fh.read()
    page = re.sub(r"\{\{([A-Z_]+)\}\}", lambda mo: ctx[mo.group(1)], page)

    # ---- brand.css ----
    primary = c["primary"] or "#136917"
    secondary = c["secondary"] or "#e8aa12"
    sec_lum = luminance(secondary)
    brand_dark = secondary if (c["secondary"] and sec_lum < 0.12) else (
        f"color-mix(in srgb, {primary} 35%, #0b0b1a)" if c["primary"] else "#221d48")
    contrast = "#1a1a1a" if sec_lum > 0.45 else "#ffffff"
    brand_css = f""":root {{
  --brand-primary: {primary};
  --brand-primary-light: color-mix(in srgb, var(--brand-primary) 80%, #ffffff);
  --brand-secondary: {secondary};
  --brand-secondary-contrast: {contrast};
  --brand-dark: {brand_dark};
  --brand-light: color-mix(in srgb, var(--brand-primary) 55%, #ffffff);
  --brand-gradient: linear-gradient(135deg, var(--brand-dark), var(--brand-primary), var(--brand-light));
}}
"""
    return page, brand_css


def write(path, text):
    with open(os.path.join(ROOT, path), "w", encoding="utf-8") as fh:
        fh.write(text)


# --------------------------------------------------------------------------
# Audit
# --------------------------------------------------------------------------
OLD_TERMS = ["shyam", "bhubaneswar", "bhubaneshwar", "odisha", "cuttack", r"\bpuri\b", "9937270037",
             "shyamsafetynets", "invisiblegrillsinbhubaneswar", "bestbirdsafetynets", "loveappslab",
             "sPAzXZr1AikR3QjBVP1cwW7KmoALx9B1swcsJzTkZ-s"]


def audit(c):
    problems = []
    with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as fh:
        page = fh.read()

    ids = set(re.findall(r'\bid="([^"]+)"', page))
    refs = re.findall(r'(?:src|href)="([^"]+)"', page)
    for r in refs:
        if r.startswith(("http://", "https://", "tel:", "mailto:", "data:")):
            continue
        if r.startswith("#"):
            if r != "#" and r[1:] not in ids:
                problems.append(f"broken anchor: {r}")
            continue
        path = r.split("#")[0].split("?")[0]
        if path and not os.path.exists(os.path.join(ROOT, path)):
            problems.append(f"missing local file: {r}")
    for css in ("assets/css/site.css", "assets/css/brand.css", "assets/css/style.css", "assets/css/responsive.css"):
        txt = open(os.path.join(ROOT, css), encoding="utf-8").read()
        txt = re.sub(r"/\*.*?\*/", "", txt, flags=re.S)
        for u in re.findall(r"url\(['\"]?([^'\")]+)", txt):
            if u.startswith(("http", "data:", "#")):
                if u.startswith("http"):
                    problems.append(f"external URL in {css}: {u[:70]}")
                continue
            target = os.path.normpath(os.path.join(ROOT, os.path.dirname(css), u.split("?")[0].split("#")[0]))
            if not os.path.exists(target):
                problems.append(f"missing asset in {css}: {u}")
    if c["tel"]:
        for t in re.findall(r'href="tel:([^"]+)"', page):
            if t != c["tel"]:
                problems.append(f"unexpected tel link: {t}")
    if c["wa"]:
        for w in re.findall(r'href="https://wa\.me/(\d+)', page):
            if w != c["wa"]:
                problems.append(f"unexpected wa.me number: {w}")
    if len(re.findall(r"<h1[ >]", page)) != 1:
        problems.append("page must contain exactly one <h1>")

    pat = re.compile("|".join(OLD_TERMS), re.I)
    skip_dirs = {".git", "node_modules"}
    skip_files = {"build.py", "main.js"}  # main.js = unused vendor template script, not loaded by the page
    for dirpath, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for f in files:
            if f in skip_files or not f.endswith((".html", ".css", ".js", ".json", ".xml", ".txt")):
                continue
            fp = os.path.join(dirpath, f)
            txt = open(fp, encoding="utf-8", errors="ignore").read()
            hit = pat.search(txt)
            if hit:
                problems.append(f"old-client reference '{hit.group(0)}' in {os.path.relpath(fp, ROOT)}")
    for leftover in ("img/logo/shyam-logo.webp", "img/logo/favicon.png"):
        if os.path.exists(os.path.join(ROOT, leftover)):
            problems.append(f"old client's logo file still in project (unreferenced): {leftover} - delete it once the new logo is added")
    return problems


def main():
    c, warnings = load_config()
    page, brand_css = build(c)
    write("index.html", page)
    write("assets/css/brand.css", brand_css)

    today = datetime.date.today().isoformat()
    if c["domain"]:
        write("sitemap.xml", '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
              f'  <url>\n    <loc>{e(c["domain"])}/</loc>\n    <lastmod>{today}</lastmod>\n    <changefreq>monthly</changefreq>\n    <priority>1.0</priority>\n  </url>\n</urlset>\n')
        write("robots.txt", f"User-agent: *\nAllow: /\n\nSitemap: {c['domain']}/sitemap.xml\n")
    else:
        write("robots.txt", "User-agent: *\nAllow: /\n")
        sm = os.path.join(ROOT, "sitemap.xml")
        if os.path.exists(sm):
            os.remove(sm)
        warnings.append("sitemap.xml not written (needs a valid domain); robots.txt written without a Sitemap line")

    print("Built index.html, assets/css/brand.css, robots.txt" + (", sitemap.xml" if c["domain"] else ""))
    if warnings:
        print("\nStill needed from the client config:")
        for w in warnings:
            print("  -", w)
    problems = audit(c)
    print("\nAudit:", "OK - no problems found" if not problems else f"{len(problems)} problem(s)")
    for p in problems:
        print("  !", p)
    return 1 if any(not p.startswith("old client's logo") for p in problems) else 0


if __name__ == "__main__":
    sys.exit(main())
