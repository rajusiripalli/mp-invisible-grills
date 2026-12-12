#!/usr/bin/env python3
"""Generate the static homepage from site.config.json.

Usage:  python3 build.py

Outputs (all static files, no runtime dependency):
  index.html + dedicated pages, sitemap.xml, robots.txt, assets/css/brand.css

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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pages_data as PD  # noqa: E402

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
# Dedicated pages
# --------------------------------------------------------------------------
NAV_GROUP_ORDER = ["ig", "sn", "bn", "sp", "ch"]
CARD_PAGE = {p["card"]: p for p in PD.PAGES if p.get("card")}
STATIC_PAGES = {"about": "about.html", "gallery": "gallery.html", "faq": "faq.html", "contact": "contact.html"}


def slugify(t):
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-") or "page"


def first_sentence(t):
    m = re.match(r"(.+?[.!?])(\s|$)", t)
    return m.group(1) if m else t


def clamp(t, n=158):
    if len(t) <= n:
        return t
    cut = t[:n].rsplit(" ", 1)[0].rstrip(",;:- ")
    return cut + "..."


class Site:
    """Shared pieces (header, nav, footer, contact links) used by every page."""

    def __init__(self, c):
        self.c = c
        self.n = e(c["name"])
        self.city, self.state, self.places = e(c["city"]), e(c["state"]), e(c["places"])
        self.cslug = slugify(c["city"])
        self.tel_href = f"tel:{c['tel']}" if c["tel"] else "#contact"
        self.wa_base = f"https://wa.me/{c['wa']}" if c["wa"] else "#contact"
        self.wa_general = self.wa(f"Hello {c['name']}, I would like to enquire about invisible grills, safety nets, pigeon nets, "
                                  f"cricket nets or cloth hangers in {c['city']}. Could you share details and sample photos?")
        self.url = c["domain"] + "/" if c["domain"] else ""
        self.og_img = f"{c['domain']}/{c['og_image']}" if (c["domain"] and c["og_image"]) else ""
        self.files = {}  # slug -> filename
        for p in PD.PAGES:
            self.files[p["slug"]] = f"{p['slug']}-{self.cslug}.html"
        self.files.update(STATIC_PAGES)
        self.template = open(os.path.join(ROOT, "src", "page.template.html"), encoding="utf-8").read()
        self.home_main = open(os.path.join(ROOT, "src", "home.main.html"), encoding="utf-8").read()

    # ---- helpers ----
    def wa(self, msg):
        return f"{self.wa_base}?text={quote(msg)}" if self.c["wa"] else "#contact"

    def wa_service(self, title):
        return self.wa(f"Hello {self.c['name']}, I would like to know more about {html.unescape(title)} in {self.c['city']}. "
                       "Please share details and sample photos.")

    def fmt(self, text, escape=True):
        out = text.format(c=self.c["city"], pl=self.c["places"])
        return e(out) if escape else out

    def href(self, slug):
        return self.files[slug]

    def abs_url(self, filename):
        return f"{self.c['domain']}/{filename}" if self.c["domain"] else ""

    # ---- head ----
    def head_meta(self, title, desc, filename, schemas):
        c = self.c
        canonical = (self.url if filename == "index.html" else self.abs_url(filename))
        m = ['<meta name="robots" content="index, follow, max-image-preview:large">',
             f'<title>{e(title, quote=False)}</title>',
             f'<meta name="description" content="{e(desc)}">',
             f'<meta name="author" content="{self.n}">']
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
        if canonical:
            m.append(f'<link rel="canonical" href="{e(canonical)}">')
        m += ['<meta property="og:type" content="website">', f'<meta property="og:title" content="{e(title)}">',
              f'<meta property="og:description" content="{e(desc)}">', f'<meta property="og:site_name" content="{self.n}">',
              '<meta property="og:locale" content="en_IN">']
        if canonical:
            m.append(f'<meta property="og:url" content="{e(canonical)}">')
        if self.og_img:
            m.append(f'<meta property="og:image" content="{e(self.og_img)}">')
        m += ['<meta name="twitter:card" content="summary_large_image">', f'<meta name="twitter:title" content="{e(title)}">',
              f'<meta name="twitter:description" content="{e(desc)}">']
        if self.og_img:
            m.append(f'<meta name="twitter:image" content="{e(self.og_img)}">')
        for sch in schemas:
            m.append('<script type="application/ld+json">\n' + json.dumps(sch, indent=2, ensure_ascii=False).replace("</", "<\\/") + "\n</script>")
        return "\n".join(m)

    def business_schema(self, full=False):
        c = self.c
        s = {"@context": "https://schema.org", "@type": "HomeAndConstructionBusiness", "name": c["name"]}
        if self.url:
            s["url"] = self.url
            s["@id"] = self.url + "#business"
        if self.og_img:
            s["image"] = self.og_img
        if c["tel"]:
            s["telephone"] = c["tel"]
        if c["email"]:
            s["email"] = c["email"]
        addr = {"@type": "PostalAddress", "addressCountry": "IN"}
        if not is_ph(c["city"]):
            addr["addressLocality"] = c["city"]
        if c["state"] and not is_ph(c["state"]):
            addr["addressRegion"] = c["state"]
        if c["street"]:
            addr["streetAddress"] = c["street"]
        if c["postal"]:
            addr["postalCode"] = c["postal"]
        s["address"] = addr
        if c["lat"] is not None:
            s["geo"] = {"@type": "GeoCoordinates", "latitude": c["lat"], "longitude": c["lng"]}
        served = ([c["city"]] if not is_ph(c["city"]) else []) + c["locations"]
        if served:
            s["areaServed"] = [{"@type": "City", "name": x} for x in served]
        if full:
            s["hasOfferCatalog"] = {"@type": "OfferCatalog", "name": "Invisible grills, safety nets and related services",
                                    "itemListElement": [{"@type": "Offer", "itemOffered": {"@type": "Service", "name": p["label"]}} for p in PD.PAGES]}
        if c["social"]:
            s["sameAs"] = list(c["social"].values())
        return s

    def breadcrumb_schema(self, crumbs):
        if not self.c["domain"]:
            return []
        items = [{"@type": "ListItem", "position": i + 1, "name": name, "item": url} for i, (name, url) in enumerate(crumbs)]
        return [{"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": items}]

    def faq_schema(self, faqs):
        return {"@context": "https://schema.org", "@type": "FAQPage",
                "mainEntity": [{"@type": "Question", "name": self.fmt(q, False),
                                "acceptedAnswer": {"@type": "Answer", "text": self.fmt(a, False)}} for q, a in faqs]}

    # ---- shared fragments ----
    def shared(self):
        c, n = self.c, self.n
        if c["logo"]:
            logo_header = img(c["logo"], f"{c['name']} logo", lazy=False)
            logo_footer = img(c["logo"], f"{c['name']} logo", extra=' style="border-radius:10px;"')
        else:
            logo_header = logo_footer = f'<span class="text-logo">{n}<small>Invisible Grills &amp; Safety Nets</small></span>'

        nav = ['<li class="nav-item"><a href="index.html" class="nav-link">Home <i class="bx bx-caret-down" aria-hidden="true"></i></a>'
               f'<ul class="dropdown-menu"><li><a href="{self.href("about")}">About Us</a></li><li><a href="{self.href("gallery")}">Gallery</a></li>'
               f'<li><a href="{self.href("faq")}">FAQ\'s</a></li><li><a href="index.html#why-us">Why Choose Us</a></li></ul></li>']
        for gid in NAV_GROUP_ORDER:
            lis = "".join(f'<li><a href="{self.href(p["slug"])}">{e(p["label"])}</a></li>' for p in PD.PAGES if p["group"] == gid)
            nav.append(f'<li class="nav-item"><a href="index.html#group-{gid}" class="nav-link">{e(PD.GROUP_NAMES[gid])} '
                       f'<i class="bx bx-caret-down" aria-hidden="true"></i></a><ul class="dropdown-menu">{lis}</ul></li>')
        nav.append(f'<li class="nav-item"><a href="{self.href("contact")}" class="nav-link">Contact</a></li>')
        nav_html = "\n".join("            " + x for x in nav)

        contact = [f'            <li><i class="flaticon-phone-call" aria-hidden="true"></i><span>Phone:</span> <a href="{self.tel_href}">{e(c["phone_display"])}</a></li>']
        if c["email"]:
            contact.append(f'            <li><i class="flaticon-mail" aria-hidden="true"></i><span>Email:</span> <a href="mailto:{e(c["email"])}">{e(c["email"])}</a></li>')
        addr_parts = [x for x in [c["street"], c["city"], c["state"] if not is_ph(c["state"]) else "", c["postal"]] if x]
        contact.append('            <li><i class="flaticon-placeholder" aria-hidden="true"></i><span>Location:</span> '
                       f'<address>{e(", ".join(addr_parts))}.<br>Serving {self.places}.</address></li>')
        if c["lat"] is not None:
            contact.append(f'            <li><i class="bx bx-map" aria-hidden="true"></i><a href="{self.maps_link()}" target="_blank" rel="noopener">Get directions on Google Maps</a></li>')

        share = [f'            <a class="round-btn round-btn--call" href="{self.tel_href}" aria-label="Call {n}"><i class="bx bx-phone-call" aria-hidden="true"></i></a>',
                 f'            <a class="round-btn round-btn--wa" href="{self.wa_general}" target="_blank" rel="noopener" aria-label="WhatsApp {n}"><i class="bx bxl-whatsapp" aria-hidden="true"></i></a>']
        if c["email"]:
            share.append(f'            <a class="round-btn round-btn--mail" href="mailto:{e(c["email"])}" aria-label="Email {n}"><i class="bx bx-envelope" aria-hidden="true"></i></a>')
        icons = {"facebook": "bxl-facebook", "instagram": "bxl-instagram", "youtube": "bxl-youtube"}
        for key, link in c["social"].items():
            share.append(f'            <a class="round-btn round-btn--social" href="{e(link)}" target="_blank" rel="noopener" aria-label="{e(key.title())}"><i class="bx {icons.get(key, "bx-link-external")}" aria-hidden="true"></i></a>')

        def links(gids):
            out = []
            for gid in gids:
                lis = "\n".join(f'              <li><a href="{self.href(p["slug"])}">{e(p["label"])}</a></li>' for p in PD.PAGES if p["group"] == gid)
                out.append(f'          <h3>{e(PD.GROUP_NAMES[gid])}</h3>\n          <ul class="quick-links">\n{lis}\n          </ul>')
            return "\n".join(out)

        company = ('          <h3>Company</h3>\n          <ul class="quick-links">\n'
                   + "\n".join(f'              <li><a href="{self.href(k)}">{t}</a></li>' for k, t in
                               [("about", "About Us"), ("gallery", "Gallery"), ("faq", "FAQ's"), ("contact", "Contact Us")]) + "\n          </ul>")
        cols = []
        for body in (links(["ig", "bn"]), links(["sn"]), links(["sp", "ch"]) + "\n" + company):
            cols.append('      <div class="col-lg-3 col-sm-6">\n        <div class="single-footer-widget">\n' + body + "\n        </div>\n      </div>")
        return {
            "NAME": n, "CITY": self.city, "STATE": self.state, "PLACES": self.places, "PHONE": e(c["phone_display"]),
            "TEL_HREF": self.tel_href, "WA_GENERAL": self.wa_general, "LOGO_HEADER": logo_header, "LOGO_FOOTER": logo_footer,
            "NAV": nav_html, "FOOTER_CONTACT": "\n".join(contact), "FOOTER_SHARE": "\n".join(share),
            "FOOTER_COLUMNS": "\n".join(cols), "YEAR": str(datetime.date.today().year),
        }

    def maps_link(self):
        return f"https://www.google.com/maps?q={self.c['lat']},{self.c['lng']}"

    def ticker(self):
        names = [p["label"] for p in PD.PAGES]
        return e(", ".join(names)) + e(f" | Installation services in {self.c['places']}.")

    def render(self, main_html, head_meta, extra=None):
        ctx = dict(self.shared())
        ctx["HEAD_META"] = head_meta
        ctx["TICKER"] = self.ticker()
        ctx.update(extra or {})
        page = self.template.replace("{{MAIN}}", main_html)
        return re.sub(r"\{\{([A-Z_]+)\}\}", lambda mo: ctx[mo.group(1)], page)

    # ---------------------------------------------------------------- pages
    def page_hero(self, h1, crumbs, sub=""):
        bc = []
        for i, (label, href) in enumerate(crumbs):
            bc.append(e(label) if href is None else f'<a href="{href}">{e(label)}</a>')
        bc_html = ' <span aria-hidden="true">&rsaquo;</span> '.join(bc)
        sub_html = f'\n    <p class="page-hero__sub">{e(sub)}</p>' if sub else ""
        return (f'<section class="page-hero">\n  <div class="container">\n    <nav class="breadcrumb-nav" aria-label="Breadcrumb">{bc_html}</nav>\n'
                f'    <h1>{h1}</h1>{sub_html}\n  </div>\n</section>')

    def cta_band(self, text=None):
        text = text or f"Ready to discuss your requirement in {self.c['city']}?"
        return (f'<section class="cta-band">\n  <div class="container">\n    <h2>{e(text)}</h2>\n    <div class="cta-band__btns">\n'
                f'      <a href="{self.tel_href}" class="btn-call"><i class="bx bx-phone-call" aria-hidden="true"></i> {e(self.c["phone_display"])}</a>\n'
                f'      <a href="{self.wa_general}" target="_blank" rel="noopener" class="btn-wa"><i class="bx bxl-whatsapp" aria-hidden="true"></i> WhatsApp us</a>\n'
                '    </div>\n  </div>\n</section>')

    def faq_html(self, faqs):
        out = []
        for q, a in faqs:
            out.append(f'<details class="qa-item"><summary>{self.fmt(q)}</summary><p>{self.fmt(a)}</p></details>')
        return "\n".join(out)

    def service_page(self, p):
        c = self.c
        label, city, places = e(p["label"]), self.city, self.places
        filename = self.href(p["slug"])
        group = PD.GROUP_NAMES[p["group"]]
        title = f"{p['label']} in {c['city']} | {c['name']}"
        cands = [self.fmt(first_sentence(t), False) for t in p["intro"]] + [self.fmt(u, False) for u in p["uses"]]
        lead = next((x for x in cands if len(x) <= 105), f"Details, sample photos and advice for homes and businesses in {c['places']}.")
        call = f" Call {c['phone_display']}." if c["tel"] else ""
        desc = f"{p['label']} in {c['city']}. {lead}{call}"
        if len(desc) > 160:
            desc = clamp(desc[: -len(call)] if call else desc)
        alt = f"{p['label']} in {c['city']}"
        related = [x for x in PD.PAGES if x["group"] == p["group"] and x["slug"] != p["slug"]]
        rel_html = "\n".join(f'<li><a href="{self.href(x["slug"])}">{e(x["label"])}</a></li>' for x in related)
        steps = "\n".join(f'<li><strong>{e(t)}</strong><span>{e(d)}</span></li>' for t, d in PD.STEPS)
        wa_link = self.wa_service(p["label"])
        email_btn = (f'<a href="mailto:{e(c["email"])}" class="btn-mail"><i class="bx bx-envelope" aria-hidden="true"></i> Email us</a>' if c["email"] else "")
        main = f'''{self.page_hero(f"{label} in {city}", [("Home", "index.html"), (group, f"index.html#group-{p['group']}"), (p["label"], None)], first_sentence(self.fmt(p["intro"][0], False)))}
<section class="page-content">
  <div class="container">
    <div class="row">
      <div class="col-lg-8">
        <figure class="page-figure">{img(p["img"], alt, lazy=False)}</figure>
        <h2>{label} service across {places}</h2>
        <p>{self.fmt(p["intro"][0])}</p>
        <p>{self.fmt(p["intro"][1])}</p>
        <h2>Common uses</h2>
        <ul class="check-list">
{chr(10).join("          <li>" + self.fmt(u) + "</li>" for u in p["uses"])}
        </ul>
        <h2>What to consider before you order</h2>
        <ul class="check-list">
{chr(10).join("          <li>" + self.fmt(u) + "</li>" for u in p["consider"])}
        </ul>
        <h2>How we work</h2>
        <ol class="step-list">
{steps}
        </ol>
        <h2>Frequently asked questions</h2>
{self.faq_html(p["faqs"])}
      </div>
      <aside class="col-lg-4">
        <div class="side-card side-card--cta">
          <h2 class="side-title">Enquire about {label}</h2>
          <p>Call or message {self.n} for details, sample photos and to discuss your site in {city}.</p>
          <a href="{self.tel_href}" class="btn-call"><i class="bx bx-phone-call" aria-hidden="true"></i> {e(c["phone_display"])}</a>
          <a href="{wa_link}" target="_blank" rel="noopener" class="btn-wa"><i class="bx bxl-whatsapp" aria-hidden="true"></i> WhatsApp enquiry</a>
          {email_btn}
        </div>
        <div class="side-card">
          <h2 class="side-title">More {e(group)}</h2>
          <ul class="side-list">
{rel_html}
          </ul>
        </div>
        <div class="side-card">
          <h2 class="side-title">Areas we serve</h2>
          <p>{self.n} serves {places}.</p>
        </div>
      </aside>
    </div>
  </div>
</section>
{self.cta_band()}'''
        crumbs = [("Home", self.url), (group, f"{self.url}#group-{p['group']}"), (p["label"], self.abs_url(filename))]
        service = {"@context": "https://schema.org", "@type": "Service", "name": f"{p['label']} in {c['city']}", "serviceType": p["label"],
                   "description": desc, "provider": {"@type": "HomeAndConstructionBusiness", "name": c["name"]}}
        if c["tel"]:
            service["provider"]["telephone"] = c["tel"]
        if self.url:
            service["provider"]["@id"] = self.url + "#business"
            service["url"] = self.abs_url(filename)
        served = ([c["city"]] if not is_ph(c["city"]) else []) + c["locations"]
        if served:
            service["areaServed"] = [{"@type": "City", "name": x} for x in served]
        schemas = [service, self.faq_schema(p["faqs"])] + self.breadcrumb_schema(crumbs)
        return filename, self.render(main, self.head_meta(title, desc, filename, schemas))

    def about_page(self):
        c, city, places = self.c, self.city, self.places
        cats = []
        for gid in NAV_GROUP_ORDER:
            first = [p for p in PD.PAGES if p["group"] == gid]
            names = ", ".join(e(p["label"]) for p in first[:4]) + (" and more" if len(first) > 4 else "")
            cats.append(f'<div class="col-md-6"><div class="side-card"><h3 class="side-title"><a href="{self.href(first[0]["slug"])}">{e(PD.GROUP_NAMES[gid])}</a></h3><p>{names}.</p></div></div>')
        steps = "\n".join(f'<li><strong>{e(t)}</strong><span>{e(d)}</span></li>' for t, d in PD.STEPS)
        main = f'''{self.page_hero(f"About {self.n}", [("Home", "index.html"), ("About Us", None)], f"Invisible grills, safety nets, bird nets, sports nets and cloth hangers in {c['city']}.")}
<section class="page-content">
  <div class="container">
    <div class="row align-items-center">
      <div class="col-lg-6"><figure class="page-figure">{img("img/about/about-us.png", f"Invisible grills, safety nets and sports nets offered by {c['name']} in {c['city']}", lazy=False)}</figure></div>
      <div class="col-lg-6">
        <h2>Who we are</h2>
        <p>{self.n} supplies and installs invisible grills, safety nets, bird-control nets, sports netting and cloth hangers for homes, apartment communities, schools, sports facilities and businesses in {places}.</p>
        <p>Every opening and every ground is different, so we plan each job around the space and how it will be used instead of offering a fixed package.</p>
      </div>
    </div>
    <h2 class="mt-40">What we do</h2>
    <div class="row">{"".join(cats)}</div>
    <h2>How we work</h2>
    <ol class="step-list">
{steps}
    </ol>
    <h2>Where we work</h2>
    <p>We serve {places}. If you are nearby and your location is not listed, call or message us and we will confirm.</p>
  </div>
</section>
{self.cta_band()}'''
        title = f"About {c['name']} | Invisible Grills & Safety Nets in {c['city']}"
        desc = clamp(f"About {c['name']}: invisible grills, safety nets, pigeon nets, sports nets and cloth hangers in {c['places']}.")
        schemas = [self.business_schema()] + self.breadcrumb_schema([("Home", self.url), ("About Us", self.abs_url("about.html"))])
        return "about.html", self.render(main, self.head_meta(title, desc, "about.html", schemas))

    def gallery_page(self):
        c, city = self.c, self.city
        items, seen = [], set()
        for s in SERVICES:
            if s["img"] in seen:
                continue
            seen.add(s["img"])
            items.append((s["img"], html.unescape(s["title"])))
        for p in ["img/blog/gall2-invisible-grills.webp", "img/blog/gall1-balcony-safety-nets.webp", "img/blog/gall3-open-area-safety-nets.webp"]:
            if p not in seen:
                items.append((p, "Invisible grills and safety nets"))
        cells = []
        for path, label in items:
            alt = f"{label} in {c['city']}"
            cells.append(f'      <div class="col-lg-4 col-md-6"><figure class="gallery-item">'
                         f'<a href="{path}" data-lightbox data-alt="{e(alt)}" aria-label="View larger: {e(alt)}">{img(path, alt)}</a>'
                         f'<figcaption>{e(label)}</figcaption></figure></div>')
        main = f'''{self.page_hero(f"Invisible Grills &amp; Safety Nets Gallery in {city}", [("Home", "index.html"), ("Gallery", None)], f"Examples of the grills, nets, sports netting and hangers we offer in {c['city']}.")}
<section class="page-content">
  <div class="container">
    <p class="text-center">Tap any photo to view it larger. To see more samples for your requirement, message us on WhatsApp.</p>
    <div class="row">
{chr(10).join(cells)}
    </div>
  </div>
</section>
{self.cta_band("Want to see samples for your balcony, window or ground?")}'''
        title = f"Gallery | Invisible Grills & Safety Nets in {c['city']} | {c['name']}"
        desc = clamp(f"Photo gallery of invisible grills, balcony safety nets, pigeon nets, sports nets and cloth hangers offered by {c['name']} in {c['city']}.")
        schemas = self.breadcrumb_schema([("Home", self.url), ("Gallery", self.abs_url("gallery.html"))])
        return "gallery.html", self.render(main, self.head_meta(title, desc, "gallery.html", schemas))

    def faq_page(self):
        c, city = self.c, self.city
        main = f'''{self.page_hero(f"Frequently Asked Questions - {city}", [("Home", "index.html"), ("FAQ's", None)], f"Answers about invisible grills, safety nets, bird nets and sports nets in {c['city']}.")}
<section class="page-content">
  <div class="container">
    <div class="row justify-content-center"><div class="col-lg-9">
{self.faq_html(PD.GENERAL_FAQS)}
    </div></div>
  </div>
</section>
{self.cta_band("Still have a question?")}'''
        title = f"FAQs | Invisible Grills & Safety Nets in {c['city']} | {c['name']}"
        desc = clamp(f"Common questions about invisible grills, safety nets, pigeon nets and sports nets in {c['places']}, answered by {c['name']}.")
        schemas = [self.faq_schema(PD.GENERAL_FAQS)] + self.breadcrumb_schema([("Home", self.url), ("FAQ's", self.abs_url("faq.html"))])
        return "faq.html", self.render(main, self.head_meta(title, desc, "faq.html", schemas))

    def contact_page(self):
        c, city, places = self.c, self.city, self.places
        cards = [f'<li><i class="bx bx-phone-call" aria-hidden="true"></i><div><strong>Call</strong><a href="{self.tel_href}">{e(c["phone_display"])}</a></div></li>',
                 f'<li><i class="bx bxl-whatsapp" aria-hidden="true"></i><div><strong>WhatsApp</strong><a href="{self.wa_general}" target="_blank" rel="noopener">Send a message</a></div></li>']
        if c["email"]:
            cards.append(f'<li><i class="bx bx-envelope" aria-hidden="true"></i><div><strong>Email</strong><a href="mailto:{e(c["email"])}">{e(c["email"])}</a></div></li>')
        addr_parts = [x for x in [c["street"], c["city"], c["state"] if not is_ph(c["state"]) else "", c["postal"]] if x]
        cards.append(f'<li><i class="bx bx-map-pin" aria-hidden="true"></i><div><strong>Address</strong><address>{e(", ".join(addr_parts))}</address></div></li>')
        if c["lat"] is not None:
            cards.append(f'<li><i class="bx bx-map" aria-hidden="true"></i><div><strong>Directions</strong><a href="{self.maps_link()}" target="_blank" rel="noopener">Open in Google Maps</a></div></li>')
        options = "".join(f'<option value="{e(p["label"])}">{e(p["label"])}</option>' for p in PD.PAGES)
        main = f'''{self.page_hero(f"Contact {self.n} in {city}", [("Home", "index.html"), ("Contact", None)], f"Call or message us about invisible grills, safety nets, bird nets, sports nets or cloth hangers.")}
<section class="page-content">
  <div class="container">
    <div class="row">
      <div class="col-lg-5">
        <h2>Get in touch</h2>
        <ul class="contact-list">
{chr(10).join("          " + x for x in cards)}
        </ul>
        <p>We serve {places}.</p>
      </div>
      <div class="col-lg-7">
        <h2>Send an enquiry on WhatsApp</h2>
        <p>Fill in the details below and your message opens in WhatsApp, ready to send.</p>
        <form class="wa-form" data-wa="{e(c["wa"])}" data-business="{e(c["name"])}" data-city="{e(c["city"])}">
          <label for="wa-name">Your name</label>
          <input id="wa-name" name="name" type="text" autocomplete="name" required>
          <label for="wa-service">Service</label>
          <select id="wa-service" name="service">{options}</select>
          <label for="wa-area">Your area / locality</label>
          <input id="wa-area" name="area" type="text" autocomplete="address-level2">
          <label for="wa-msg">Message</label>
          <textarea id="wa-msg" name="message" rows="4" placeholder="Opening size, floor, any children or pets, and anything else we should know"></textarea>
          <button type="submit" class="btn-wa"><i class="bx bxl-whatsapp" aria-hidden="true"></i> Send on WhatsApp</button>
          <p class="wa-form__note" role="status" hidden></p>
        </form>
      </div>
    </div>
  </div>
</section>'''
        title = f"Contact {c['name']} | Invisible Grills & Safety Nets in {c['city']}"
        desc = clamp(f"Contact {c['name']} in {c['city']} for invisible grills, safety nets, pigeon nets, sports nets and cloth hangers." + (f" Call {c['phone_display']}." if c["tel"] else ""))
        schemas = [self.business_schema()] + self.breadcrumb_schema([("Home", self.url), ("Contact", self.abs_url("contact.html"))])
        return "contact.html", self.render(main, self.head_meta(title, desc, "contact.html", schemas))

    def home_page(self):
        c, city, places, n = self.c, self.city, self.places, self.n
        fmt_html = lambda s: s.format(c=city, pl=places)  # pre-escaped service copy

        slides = []
        for i, (t, klass, sid) in enumerate(HERO):
            tag = "h1" if i == 0 else "h2"
            slides.append(
                f'    <div class="main-slides-item {klass}">\n      <div class="container">\n        <div class="main-slides-content">\n'
                f'          <{tag} class="slide-title">{fmt_html(t)}</{tag}>\n          <div class="slides-btn">\n'
                f'            <a href="{self.tel_href}" class="btn-call"><i class="bx bx-phone-call" aria-hidden="true"></i> Contact Us</a>\n'
                f'          </div>\n        </div>\n      </div>\n    </div>')

        quick = []
        for label, path, sid in QUICK:
            page = CARD_PAGE[sid]
            href = self.href(page["slug"])
            quick.append(
                '    <div class="rg-card-box">\n      <div class="rg-card-img">\n'
                f'        <a class="rg-card-link" href="{href}">{img(path, html.unescape(label) + " in " + c["city"])}</a>\n'
                f'        <div class="rg-wa-icon"><a href="{self.tel_href}" aria-label="Call about {e(html.unescape(label))}"><i class="flaticon-phone-call" aria-hidden="true"></i></a></div>\n'
                f'      </div>\n      <div class="rg-card-body"><a class="rg-card-link" href="{href}"><h3>{label}</h3></a></div>\n    </div>')

        groups = []
        for gid, gname in GROUPS:
            cards = []
            for s in [x for x in SERVICES if x["group"] == gid]:
                alt = f"{html.unescape(s['title'])} in {c['city']}"
                page = CARD_PAGE[s["id"]]
                cards.append(
                    f'      <div class="col-lg-4 col-md-6" id="svc-{s["id"]}">\n        <article class="single-blog">\n'
                    f'          <div class="blog-image">{img(s["img"], alt)}\n'
                    f'            <div class="tag"><a href="{self.tel_href}" aria-label="Call about {e(html.unescape(s["title"]))}"><i class="flaticon-phone-call" aria-hidden="true"></i></a></div>\n          </div>\n'
                    f'          <div class="blog-content">\n            <h4><a href="{self.href(page["slug"])}">{s["title"]}</a></h4>\n            <p>{fmt_html(s["desc"])}</p>\n'
                    f'            <div class="blog-btn">\n'
                    f'              <a href="{self.href(page["slug"])}" class="btn-more">Read more</a>\n'
                    f'              <a href="{self.wa_service(s["title"])}" target="_blank" rel="noopener" class="btn-wa"><i class="bx bxl-whatsapp" aria-hidden="true"></i> Enquire</a>\n'
                    f'              <a href="{self.tel_href}" class="btn-call"><i class="bx bx-phone-call" aria-hidden="true"></i> {e(c["phone_display"])}</a>\n'
                    f'            </div>\n          </div>\n        </article>\n      </div>')
            groups.append(f'    <h3 class="service-group-title" id="group-{gid}">{gname} in {city}</h3>\n    <div class="row justify-content-center service-row">\n'
                          + "\n".join(cards) + "\n    </div>")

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
                f'                <a class="offer-btn" href="{self.tel_href}">Call {e(c["phone_display"])}</a>\n              </div>\n            </div>')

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
                f'          <a class="gallery-item__call" href="{self.tel_href}" aria-label="Call {n}"><i class="flaticon-phone-call" aria-hidden="true"></i></a>\n'
                '        </figure>\n      </div>')

        extra = {
            "HERO_SLIDES": "\n".join(slides), "QUICK_GRID": "\n".join(quick), "SERVICE_GROUPS": "\n".join(groups),
            "ACCORDION": "\n".join(acc), "GALLERY": "\n".join(gal),
            "IMG_ABOUT_MAIN": img("img/about/about-us.png", f"Invisible grills, balcony nets and sports nets installed for customers in {c['city']}"),
            "IMG_ABOUT_STRIP": img("assets/images/about/about-2.jpg", "", extra=' aria-hidden="true"'),
            "IMG_OFFER": img("img/about/footer.webp", f"Pigeon nets, balcony safety nets and invisible grills offered in {c['city']}"),
            "GALLERY_LINK": self.href("gallery"), "ABOUT_LINK": self.href("about"),
        }
        main = re.sub(r"\{\{([A-Z_]+)\}\}", lambda mo: extra.get(mo.group(1), "{{" + mo.group(1) + "}}"), self.home_main)
        title = f"Invisible Grills & Safety Nets in {c['city']} | {c['name']}"
        desc = (f"{c['name']} installs balcony invisible grills, child and pet safety nets, pigeon nets, sports nets and "
                f"cloth hangers in {c['places']}." + (f" Call {c['phone_display']}." if c["tel"] else ""))
        return "index.html", self.render(main, self.head_meta(title, desc, "index.html", [self.business_schema(full=True)]))

    def build_all(self):
        pages = dict([self.home_page(), self.about_page(), self.gallery_page(), self.faq_page(), self.contact_page()])
        for p in PD.PAGES:
            fn, content = self.service_page(p)
            pages[fn] = content
        return pages


def brand_css(c):
    primary = c["primary"] or "#136917"
    secondary = c["secondary"] or "#e8aa12"
    sec_lum = luminance(secondary)
    brand_dark = secondary if (c["secondary"] and sec_lum < 0.12) else (
        f"color-mix(in srgb, {primary} 35%, #0b0b1a)" if c["primary"] else "#221d48")
    contrast = "#1a1a1a" if sec_lum > 0.45 else "#ffffff"
    return f""":root {{
  --brand-primary: {primary};
  --brand-primary-light: color-mix(in srgb, var(--brand-primary) 80%, #ffffff);
  --brand-secondary: {secondary};
  --brand-secondary-contrast: {contrast};
  --brand-dark: {brand_dark};
  --brand-light: color-mix(in srgb, var(--brand-primary) 55%, #ffffff);
  --brand-gradient: linear-gradient(135deg, var(--brand-dark), var(--brand-primary), var(--brand-light));
}}
"""


def write(path, text):
    with open(os.path.join(ROOT, path), "w", encoding="utf-8") as fh:
        fh.write(text)


# --------------------------------------------------------------------------
# Audit
# --------------------------------------------------------------------------
OLD_TERMS = ["shyam", "bhubaneswar", "bhubaneshwar", "odisha", "cuttack", r"\bpuri\b", "9937270037",
             "shyamsafetynets", "invisiblegrillsinbhubaneswar", "bestbirdsafetynets", "loveappslab",
             "sPAzXZr1AikR3QjBVP1cwW7KmoALx9B1swcsJzTkZ-s"]


def audit(c, filenames):
    problems = []
    ids_cache = {}

    def ids_of(fn):
        if fn not in ids_cache:
            ids_cache[fn] = set(re.findall(r'\bid="([^"]+)"', open(os.path.join(ROOT, fn), encoding="utf-8").read()))
        return ids_cache[fn]

    for fn in filenames:
        page = open(os.path.join(ROOT, fn), encoding="utf-8").read()
        for r in re.findall(r'(?:src|href)="([^"]+)"', page):
            if r.startswith(("http://", "https://", "tel:", "mailto:", "data:")):
                continue
            path, _, frag = r.partition("#")
            if path:
                if not os.path.exists(os.path.join(ROOT, path.split("?")[0])):
                    problems.append(f"{fn}: missing local file {r}")
                    continue
            target = path or fn
            if frag and target.endswith(".html") and os.path.exists(os.path.join(ROOT, target)) and frag not in ids_of(target):
                problems.append(f"{fn}: broken anchor {r}")
        if c["tel"]:
            for t in re.findall(r'href="tel:([^"]+)"', page):
                if t != c["tel"]:
                    problems.append(f"{fn}: unexpected tel link {t}")
        if c["wa"]:
            for w in re.findall(r'href="https://wa\.me/(\d+)', page):
                if w != c["wa"]:
                    problems.append(f"{fn}: unexpected wa.me number {w}")
        if len(re.findall(r"<h1[ >]", page)) != 1:
            problems.append(f"{fn}: must contain exactly one <h1>")
        for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S):
            try:
                json.loads(block)
            except ValueError:
                problems.append(f"{fn}: invalid JSON-LD")
        t = re.search(r"<title>(.*?)</title>", page)
        if not t:
            problems.append(f"{fn}: missing <title>")
    titles = [re.search(r"<title>(.*?)</title>", open(os.path.join(ROOT, f), encoding="utf-8").read()).group(1) for f in filenames]
    if len(set(titles)) != len(titles):
        problems.append("duplicate <title> values across pages")

    for css in ("assets/css/site.css", "assets/css/brand.css", "assets/css/style.css", "assets/css/responsive.css"):
        txt = re.sub(r"/\*.*?\*/", "", open(os.path.join(ROOT, css), encoding="utf-8").read(), flags=re.S)
        for u in re.findall(r"url\(['\"]?([^'\")]+)", txt):
            if u.startswith(("data:", "#")):
                continue
            if u.startswith("http"):
                problems.append(f"external URL in {css}: {u[:70]}")
                continue
            if not os.path.exists(os.path.normpath(os.path.join(ROOT, os.path.dirname(css), u.split("?")[0].split("#")[0]))):
                problems.append(f"missing asset in {css}: {u}")

    pat = re.compile("|".join(OLD_TERMS), re.I)
    skip_files = {"build.py", "main.js"}  # main.js = unused vendor template script, not loaded by any page
    for dirpath, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in {".git", "node_modules", "__pycache__"}]
        for f in files:
            if f in skip_files or not f.endswith((".html", ".css", ".js", ".json", ".xml", ".txt", ".py")):
                continue
            fp = os.path.join(dirpath, f)
            hit = pat.search(open(fp, encoding="utf-8", errors="ignore").read())
            if hit:
                problems.append(f"old-client reference '{hit.group(0)}' in {os.path.relpath(fp, ROOT)}")
    for leftover in ("img/logo/shyam-logo.webp", "img/logo/favicon.png"):
        if os.path.exists(os.path.join(ROOT, leftover)):
            problems.append(f"old client's logo file still in project (unreferenced): {leftover} - delete it once the new logo is added")
    return problems


def main():
    c, warnings = load_config()
    site = Site(c)
    pages = site.build_all()
    for fn, content in pages.items():
        write(fn, content)
    write("assets/css/brand.css", brand_css(c))

    # remove pages generated by a previous run that no longer exist (e.g. after a city change)
    mpath = os.path.join(ROOT, ".build-manifest.json")
    if os.path.exists(mpath):
        for old in json.load(open(mpath)):
            if old not in pages and os.path.exists(os.path.join(ROOT, old)):
                os.remove(os.path.join(ROOT, old))
    json.dump(sorted(pages), open(mpath, "w"), indent=1)

    today = datetime.date.today().isoformat()
    if c["domain"]:
        urls = []
        for fn in sorted(pages, key=lambda f: (f != "index.html", f)):
            loc = c["domain"] + "/" if fn == "index.html" else f"{c['domain']}/{fn}"
            prio = "1.0" if fn == "index.html" else ("0.6" if fn in STATIC_PAGES.values() else "0.8")
            urls.append(f"  <url>\n    <loc>{e(loc)}</loc>\n    <lastmod>{today}</lastmod>\n    <changefreq>monthly</changefreq>\n    <priority>{prio}</priority>\n  </url>")
        write("sitemap.xml", '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "\n".join(urls) + "\n</urlset>\n")
        write("robots.txt", f"User-agent: *\nAllow: /\n\nSitemap: {c['domain']}/sitemap.xml\n")
    else:
        write("robots.txt", "User-agent: *\nAllow: /\n")
        if os.path.exists(os.path.join(ROOT, "sitemap.xml")):
            os.remove(os.path.join(ROOT, "sitemap.xml"))
        warnings.append("sitemap.xml not written (needs a valid domain); robots.txt written without a Sitemap line")

    print(f"Built {len(pages)} pages, assets/css/brand.css, robots.txt" + (", sitemap.xml" if c["domain"] else ""))
    if warnings:
        print("\nStill needed from the client config:")
        for w in warnings:
            print("  -", w)
    problems = audit(c, sorted(pages))
    print("\nAudit:", "OK - no problems found" if not problems else f"{len(problems)} problem(s)")
    for p in problems:
        print("  !", p)
    return 1 if any(not p.startswith("old client's logo") for p in problems) else 0


if __name__ == "__main__":
    sys.exit(main())
