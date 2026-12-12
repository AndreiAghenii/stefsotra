"""Pre-render the site as real HTML, one file per page per language.

Why this exists
---------------
Everything on this site is drawn by JavaScript from JSON. That is fine for a person
with a browser and useless for a search engine: the HTML a crawler downloads is an
empty <div>. Google will execute JavaScript, eventually and unreliably. Yandex --
which handles a large share of Russian-language search in Moldova -- largely will not,
and neither will most link previews.

So the content is written out as static HTML at build time: headings, prices, sizes,
descriptions, internal links, structured data. The JavaScript then attaches to the page
that is already there rather than replacing it.

URLs
----
    /                       /ru/                  /en/            home
    /c/<category>/          /ru/c/<category>/     ...             category
    /g/<group>/             ...                                   group
    /p/<handle>/            ...                                   product
    /about/ /delivery/ /partners/ /returns/ /warranty/ /contact/   company

Every page declares hreflang alternates for the other two languages, so Google serves
the Romanian page to a Romanian searcher and the Russian page to a Russian one instead
of picking one and treating the others as duplicates.

    python3 scripts/build_static.py
"""
import html
import json
import os
import datetime
import hashlib
import re
import shutil
import unicodedata
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, 'data')
SITE = 'https://www.stefsotra.md'      # the host Vercel serves: the apex 308s to www,
                                       # so canonicals must name www or every page
                                       # declares a canonical that redirects elsewhere

# <lastmod> has to mean something or Google stops reading it. Writing today's date on all
# 483 URLs at every build is the usual way to make it meaningless. Instead each page's HTML
# is hashed as it is written and compared with data/lastmod.json from the previous build:
# a page whose bytes did not change keeps the date it already had.
PAGE_HASH = {}
PAGE_IMAGES = {}

LANGS = ['ro', 'ru', 'en']
PREFIX = {'ro': '', 'ru': '/ru', 'en': '/en'}

# Search terms people in Moldova actually type, per language. These go in the meta
# description and the page intro -- not stuffed into hidden text, which earns a penalty
# rather than a ranking.
# Russian inflects: "Молдова" standing alone in a title, "в Молдове" inside a sentence.
# Using one form for both produced titles that read as broken Russian.
GEO = {'ro': 'Moldova', 'ru': 'Молдова', 'en': 'Moldova'}
GEO_IN = {'ro': 'Moldova', 'ru': 'Молдове', 'en': 'Moldova'}
# Romanian and Russian keep the local spellings. English uses "Chisinau", which is the
# ordinary English spelling of the city and is also what someone types when their keyboard
# has no Romanian diacritics -- Google printed "Missing: chisinau" under our own result for
# "furtun chisinau" while ranking the page, because the plain form appeared nowhere on it.
CITY = {'ro': 'Chișinău', 'ru': 'Кишинёве', 'en': 'Chisinau'}
CITY_ASCII = 'Chisinau'
CURRENCY = 'lei'

STR = {l: json.load(open(os.path.join(ROOT, 'i18n', l + '.json'), encoding='utf-8'))
       for l in LANGS}
CAT = json.load(open(os.path.join(DATA, 'products.json'), encoding='utf-8'))
PAGES = json.load(open(os.path.join(DATA, 'pages.json'), encoding='utf-8'))
REVIEWS = json.load(open(os.path.join(DATA, 'reviews.json'), encoding='utf-8'))
FITMENT = json.load(open(os.path.join(DATA, 'fitment.json'), encoding='utf-8'))

# Synthetic reviews exist for one legitimate reason: seeing how the section lays out with
# thirty of them on a page, which an empty file cannot show. They must never reach a
# visitor. Two rules enforce that, and they are deliberately hard to get around:
#
#   1. A production build REFUSES to start if any entry in data/reviews.json carries
#      "synthetic": true. Not a warning -- the build stops.
#   2. data/reviews.staging.json is read only with STEFSOTRA_PREVIEW=1, and a preview
#      build stamps every page with a banner and noindex, so a screenshot of it can never
#      be mistaken for the live site and a stray deploy of one cannot be indexed.
#
# Publishing invented reviews is unlawful under the EU Omnibus Directive and Moldovan
# consumer-protection law, and Google treats fake review markup as spam.
PREVIEW = os.environ.get('STEFSOTRA_PREVIEW') == '1'


def _reject_synthetic(reviews, where):
    bad = [(h, r.get('name', '?')) for h, rs in reviews.get('products', {}).items()
           for r in rs if r.get('synthetic')]
    if bad:
        raise SystemExit(
            'REFUSING TO BUILD: %d review(s) in %s are marked "synthetic": true.\n'
            '  first: %s / %s\n'
            '  Synthetic reviews belong in data/reviews.staging.json, which is only read\n'
            '  by a preview build (STEFSOTRA_PREVIEW=1) and is never published.'
            % (len(bad), where, bad[0][0], bad[0][1]))


_reject_synthetic(REVIEWS, 'data/reviews.json')

if PREVIEW:
    try:
        _staging = json.load(open(os.path.join(DATA, 'reviews.staging.json'),
                                  encoding='utf-8'))
        REVIEWS.setdefault('products', {}).update(_staging.get('products', {}))
        print('PREVIEW BUILD: %d staging reviews merged in. DO NOT DEPLOY THIS BUILD.'
              % sum(len(v) for v in _staging.get('products', {}).values()))
    except (OSError, ValueError) as _e:
        print('preview mode, but data/reviews.staging.json could not be read: %s' % _e)
CONTACT = PAGES['_contact']
VERIFY = CONTACT.get('verify', {}) or {}

BY_HANDLE = {p['handle']: p for p in CAT['products']}

# data/fitment.json records which vehicles a part is an exact fit for, by OE number. It
# was written for the vehicle finder and read by nothing else, so none of it reached the
# HTML: "Mercedes-Benz" appeared nowhere on the Sprinter page -- only "Sprinter" -- and
# three of the nine KAMAZ models it covers, 53212, 65115 and 43118, appeared nowhere on
# the site at all. The other six were present only by accident, because an OE code like
# 53205-1170245 happens to contain the model number. Someone searching a make and model
# is the most ready-to-buy visitor this shop gets; the words have to be on the page.
FITS = {}
for _f in FITMENT['entries']:
    _mk = FITS.setdefault(_f['handle'], {})
    _md = _mk.setdefault(_f['make'], {'models': [], 'oe': []})
    for _m in _f['models']:
        if _m not in _md['models']:
            _md['models'].append(_m)
    if _f['oe'] not in _md['oe']:
        _md['oe'].append(_f['oe'])
# Truck model names are numbers, so a plain string sort reads as nonsense: 4308, 43118,
# 5320. Sort on the leading digits where there are any.
def _natural(x):
    m = re.match(r'(\d+)', x)
    return (0, int(m.group(1)), x) if m else (1, 0, x.lower())


for _v in FITS.values():
    for _d in _v.values():
        _d['models'].sort(key=_natural)
        _d['oe'].sort(key=_natural)
CAT_OF = {}
for g in CAT['groups']:
    for c in g['categories']:
        CAT_OF[c['key']] = g['key']


# ---------------------------------------------------------------------- URL slugs
#
# Every competitor ranking above us for "furtun chisinau" does so with a Romanian URL --
# supraten.md/furtunuri-..., volta.md/irigare/furtune, profmet.md/272-furtunuri -- while
# ours said /c/silicone-hose/. The category and group addresses are now the page's own
# name in the page's own language: /c/furtun-din-silicon/, /ru/c/силиконовые-шланги/.
#
# Once a slug is published it is permanent. The build assigns one the first time it sees a
# key and then leaves it alone for good, even if the label it came from is later reworded,
# because a URL that moves on its own is a URL that breaks other people's links. To rename
# one deliberately: edit "now" in data/slugs.json and push the old value onto "was", and
# the next build will 301 the old address to the new one.
# Addresses stay ASCII. A Cyrillic slug percent-encodes into
# /ru/c/%D1%85%D0%BE%D0%BC%D1%83%D1%82%D1%8B/ the moment anyone pastes it, and Vercel
# matches redirects against that encoded form -- a rule written in literal Cyrillic never
# fires, which build_catalogue.py had already found the hard way. Same BGN/PCGN table it
# uses on the handles, so the two agree.
FOLD = {'ă': 'a', 'â': 'a', 'î': 'i', 'ș': 's', 'ş': 's', 'ț': 't', 'ţ': 't',
        'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'yo', 'ж': 'zh',
        'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o',
        'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u', 'ф': 'f', 'х': 'kh', 'ц': 'ts',
        'ч': 'ch', 'ш': 'sh', 'щ': 'shch', 'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e',
        'ю': 'yu', 'я': 'ya'}


def slugify(text, limit=60):
    out = ''.join(FOLD.get(c, c) for c in (text or '').lower())
    out = re.sub(r'[^a-z0-9]+', '-', out.replace('×', 'x'))
    out = re.sub(r'-+', '-', out).strip('-')
    if len(out) > limit:
        out = out[:limit]
        if '-' in out:
            out = out[:out.rfind('-')]
    return out.strip('-')


# Five products left Shopify with Cyrillic handles. build_catalogue.py transliterates
# them as the feed is read, so nothing downstream sees them any more -- but the original
# addresses are indexed and linked, and the redirect that protected them lived in a
# vercel.json this build now overwrites. They are kept here, pointed at wherever the
# product lives today, so the rule survives every rebuild.
RETIRED_HANDLES = {
    'kapralon-grafitonapolnennyy':
        'капралон-графитонаполненный',
    'polipropilen-listovoy-5-mm-10-mm-15mm-20mm-25mm-30mm-40mm-50mm-60mm-70mm-listy-1000kh2000-mm-tvyordost-75':
        'полипропилен-листовой-5-мм-10-мм-15мм-20мм-25мм-30мм-40мм-50мм-60мм-70мм-листы-1000х2000-мм-твёрдость-75',
    'poluretan-v-sterzhnyakh-20-mm-30-mm-40-mm-50-mm-60-mm-70-mm-80-mm-90-mm-100mm':
        'полуретан-в-стержнях-20-мм-30-мм-40-мм-50-мм-60-мм-70-мм-80-мм-90-мм-100мм',
    'silikonovyy-shnur-5-mm-10-mm-15-mm-20-mm':
        'силиконовый-шнур-5-мм-10-мм-15-мм-20-мм',
    'tekstolit-v-listakh2-mm-3-mm-4-mm-5-mm-6-mm-7-mm-10-mm-12-mm-15-mm-20-mm-30-mm-razmer-lista-1000kh2000-mm':
        'текстолит-в-листах2-мм-3-мм-4-мм-5-мм-6-мм-7-мм-10-мм-12-мм-15-мм-20-мм-30-мм-размер-листа-1000х2000-мм',
}

SLUG_PATH = os.path.join(DATA, 'slugs.json')
try:
    SLUGS = json.load(open(SLUG_PATH, encoding='utf-8'))
except (OSError, ValueError):
    SLUGS = {}


def slug_for(kind, key, lang, label):
    """The published slug for one key in one language, assigned once and then fixed."""
    me = '%s/%s' % (kind, key)
    rec = SLUGS.setdefault(me, {'now': {}, 'was': {}})
    if not rec['now'].get(lang):
        want = slugify(label) or key
        # An address is taken if another page lives there now, and equally if another page
        # *used* to live there: its old address has to stay a redirect source, and a slug
        # that is both a source and a target makes a chain. Two products hit this -- the
        # English name of "cement-discharge-hose2" slugifies to the old handle of a
        # different hose. Falling back to the key is always safe: handles are unique, and
        # a page whose new address equals its old one needs no redirect at all.
        taken = set()
        for k, r in SLUGS.items():
            if not k.startswith(kind + '/') or k == me:
                continue
            taken.add(k.split('/', 1)[1])                    # its original handle or key
            taken.add(r['now'].get(lang))
            taken.update(r.get('was', {}).get(lang, []))
        if want in taken:
            want = key if key not in taken else '%s-%s' % (want, key)
        rec['now'][lang] = want
    return rec['now'][lang]


def t(lang, key, **vars):
    s = STR[lang].get(key, key)
    for k, v in vars.items():
        s = s.replace('{' + k + '}', str(v))
    return s


def nd(lang, n):
    """The number with Romanian's "de" attached when the noun after it needs one.

    Romanian counts "19 dimensiuni" but "20 de dimensiuni", and the noun is part of the
    i18n string rather than of the number, so the particle travels with the number:
    "în {n} dimensiuni" is fed "19" or "20 de". Nothing is added for ru and en.
    """
    if lang == 'ro' and n != 1 and not (n == 0 or 1 <= n % 100 <= 19):
        return '%d de' % n
    return '%d' % n


def count(lang, n, kind='product'):
    """"17 produse", "1 produs", "54 de produse" -- and the Russian three-way split.

    Romanian and Russian do not pluralise the way English does, and nothing here did it
    at all: the one-product category read "1 produse" and the Russian "1 товаров". The
    forms live in i18n as singular|plural (ro, en) or singular|paucal|plural (ru).
    """
    forms = STR[lang].get('plur.' + kind, kind).split('|')
    if lang == 'ru':
        # 1, 21, 31 take the singular; 2-4 the paucal; 11-14 and the rest the plural.
        last, tens = n % 10, n % 100
        i = 0 if (last == 1 and tens != 11) else \
            1 if (2 <= last <= 4 and not 12 <= tens <= 14) else 2
        return '%d %s' % (n, forms[i])
    if lang == 'ro':
        if n == 1:
            return '1 %s' % forms[0]
        # Romanian inserts "de" from twenty up: 19 produse, but 20 de produse.
        return '%d %s%s' % (n, '' if n == 0 or 1 <= n % 100 <= 19 else 'de ', forms[1])
    return '%d %s' % (n, forms[0] if n == 1 else forms[1])


def cpath(lang, key):
    """A category's path in one language, e.g. /c/furtun-din-silicon/."""
    return '/c/%s/' % slug_for('c', key, lang, cat_label(lang, key))


def gpath(lang, key):
    return '/g/%s/' % slug_for('g', key, lang, group_label(lang, key))


def ppath(lang, prod):
    """A product's path in one language, e.g. /p/reductie-camlock-tip-aa/."""
    return '/p/%s/' % slug_for('p', prod['handle'], lang, name(lang, prod))


def ppaths(prod):
    return {l: ppath(l, prod) for l in LANGS}


def cpaths(key):
    """{lang: path} -- what the canonical and the hreflang set are built from."""
    return {l: cpath(l, key) for l in LANGS}


def gpaths(key):
    return {l: gpath(l, key) for l in LANGS}


def cat_label(lang, key):
    return STR[lang].get('cat.' + key, key.replace('-', ' '))


def group_label(lang, key):
    return STR[lang].get('grp.' + key, key)


def e(s):
    return html.escape(str(s if s is not None else ''), quote=True)


def money(n, lang=None, unit=None):
    if not n:
        return t(lang or 'ro', 'prod.onRequest')
    """Whole Moldovan lei, spaced thousands. `lang` is accepted and ignored: the currency
    label is written the same way in all three languages. `unit` appends /m for the
    products that are cut from a roll -- see UNIT_BY_CATEGORY in build_catalogue.py."""
    out = '{:,}'.format(int(round(n))).replace(',', ' ') + ' ' + CURRENCY
    if unit == 'm':
        out += t(lang or 'ro', 'unit.m')
    return out


def strip_tags(s, limit=None):
    s = re.sub(r'<[^>]+>', ' ', s or '')
    s = html.unescape(s)
    s = re.sub(r'\s+', ' ', s).strip()
    if limit and len(s) > limit:
        s = s[:limit].rsplit(' ', 1)[0] + '…'
    return s


# Google renders roughly 70 characters of a title and roughly 160 of a description, and
# cuts the rest off mid-word. A page whose description is cut at "Livrare in Chisin" reads
# as careless in the one place a customer decides whether to click, so both are trimmed
# here, on a word boundary, before they are written.
TITLE_MAX = 70
DESC_MAX = 165


def clamp(text, limit):
    if len(text) <= limit:
        return text
    cut = text[:limit - 1].rstrip()
    sp = cut.rfind(' ')
    if sp > limit * 0.6:
        cut = cut[:sp]
    return cut.rstrip(' ,.;:-–—·') + '…'


def mat_label(lang, m):
    """A material in the page's language.

    The catalogue stores these as the English words the Shopify feed used -- silicone,
    aluminium, polypropylene -- and i18n has carried mat.* translations for all three
    since the beginning, but only summary() ever used them. The specification table and
    the size labels printed the raw value, so a Romanian product page read
    "Material: silicone" under a Romanian heading.
    """
    return STR[lang].get('mat.' + m, m) if m else m


def dim_label(d, lang='ro'):
    if d.get('default'):
        return ''          # Shopify's "Default Title" placeholder: not a size
    bits = []
    if d.get('id_mm') is not None and d.get('id2_mm') is not None:
        bits.append('Ø%g → %g mm' % (d['id_mm'], d['id2_mm']))
    elif d.get('id_mm') is not None:
        bits.append('Ø%g mm' % d['id_mm'])
    if d.get('clamp_min') is not None:
        bits.append('%g–%g mm' % (d['clamp_min'], d['clamp_max']))
    if d.get('dn') is not None:
        bits.append('DN%s' % d['dn'])
    for k in ('thread', 'material', 'designation'):
        if d.get(k):
            bits.append(mat_label(lang, d[k]) if k == 'material' else d[k])
    if d.get('oe'):
        bits.append('OE ' + d['oe'])
    if d.get('group'):
        bits.insert(0, d['group'])
    if not bits and d.get('raw') and not d.get('default'):
        bits.append(d['raw'])
    return ' · '.join(bits)


def range_label(p):
    ids = [v['dims']['id_mm'] for v in p['variants'] if v['dims'].get('id_mm') is not None]
    out = []
    if ids:
        lo, hi = min(ids), max(ids)
        out.append('Ø%g mm' % lo if lo == hi else 'Ø%g–%g mm' % (lo, hi))
    if p['attrs'].get('angle'):
        out.append('%s°' % p['attrs']['angle'])
    if len(p['variants']) > 1:
        out.append('%d×' % len(p['variants']))
    return ' · '.join(out)


# ---------------------------------------------------------------- page shell

# ---------------------------------------------------------------- asset fingerprints
# The scripts and the stylesheet were served from fixed names -- /assets/js/app.js --
# with Cache-Control: max-age=86400. The file behind that name changed on nearly every
# deploy, so for a day afterwards a returning visitor ran the previous build's JavaScript
# against the current build's pages and data. That is how a site that is correct in the
# repository breaks for a real person, and no amount of checking the repository finds it.
#
# Each file is therefore published under a name containing a hash of its contents, in
# assets/build/, where it can be cached for a year because that name only ever means that
# one file. The originals stay where they are, still served and still editable by hand,
# so a page from before this change keeps working.
ASSET_URLS = {}


def asset_url(rel):
    """Publish assets/<rel> under a content-addressed name and return its URL."""
    if rel in ASSET_URLS:
        return ASSET_URLS[rel]
    src = os.path.join(ROOT, 'assets', rel)
    with open(src, 'rb') as f:
        raw = f.read()
    # app.js names assistant.js itself, to fetch it on first use. That reference has to
    # become the fingerprinted one before app.js is hashed, or app.js would point at the
    # mutable name and the whole point would be lost.
    if rel.endswith('.js'):
        text = raw.decode('utf-8')
        if '/assets/js/assistant.js' in text:
            text = text.replace('/assets/js/assistant.js', asset_url('js/assistant.js'))
            raw = text.encode('utf-8')
    digest = hashlib.sha1(raw).hexdigest()[:10]
    stem, ext = os.path.splitext(os.path.basename(rel))
    name = '%s.%s%s' % (stem, digest, ext)
    out_dir = os.path.join(ROOT, 'assets', 'build')
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, name), 'wb') as f:
        f.write(raw)
    ASSET_URLS[rel] = '/assets/build/' + name
    return ASSET_URLS[rel]


def head(lang, title, desc, path, image=None, jsonld=None, noindex=False,
         og_type='website', extra_meta=''):
    """<head> for one page, including the hreflang set and structured data."""
    # `path` is either one path shared by every language, or {lang: path} once the
    # languages stopped sharing a slug. Each language's alternate has to name that
    # language's own address or the hreflang set points at pages that do not exist.
    paths = path if isinstance(path, dict) else {l: path for l in LANGS}
    # A noindex page -- the 404 -- gets neither: its address is whatever was mistyped,
    # so a canonical and an hreflang set could only name URLs that do not exist.
    if noindex:
        alts = ''
    else:
        alts = ''.join(
            '<link rel="alternate" hreflang="%s" href="%s%s%s">' % (l, SITE, PREFIX[l], paths[l])
            for l in LANGS)
        alts += '<link rel="alternate" hreflang="x-default" href="%s%s">' % (SITE, paths['ro'])
    canonical = SITE + PREFIX[lang] + paths[lang]
    # 1.91:1 preview card. A square product photo was being cropped through the middle
    # by every chat app; these are drawn by scripts/build_og.py.
    img = image or (SITE + '/assets/img/og-default.png')
    blocks = ''.join(
        '<script type="application/ld+json">%s</script>' %
        json.dumps(b, ensure_ascii=False, separators=(',', ':'))
        for b in (jsonld or []))

    return (
        '<!doctype html>\n<html lang="%s">\n<head>\n' % lang +
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        '<title>%s</title>\n' % e(title) +
        '<meta name="description" content="%s">\n' % e(desc) +
        ('<meta name="robots" content="noindex,follow">\n' if noindex else
         '<meta name="robots" content="index,follow,max-image-preview:large">\n') +
        # Ownership proof for the webmaster consoles. Each is emitted only once a token
        # is filled in data/pages.json -> _contact.verify, so an unconfigured site does
        # not ship an empty meta. Bing's console is what Yahoo results are served from.
        ''.join('<meta name="%s" content="%s">\n' % (nm, e(VERIFY[k]))
                for k, nm in (('google', 'google-site-verification'),
                              ('bing', 'msvalidate.01'),
                              ('yandex', 'yandex-verification'))
                if VERIFY.get(k)) +
        ('' if noindex else '<link rel="canonical" href="%s">\n' % e(canonical)) +
        alts + '\n'
        '<meta property="og:type" content="%s">\n' % og_type +
        '<meta property="og:site_name" content="Stefsotra">\n'
        '<meta property="og:title" content="%s">\n' % e(title) +
        '<meta property="og:description" content="%s">\n' % e(desc) +
        '<meta property="og:url" content="%s">\n' % e(canonical) +
        '<meta property="og:image" content="%s">\n' % e(img) +
        '<meta property="og:image:width" content="1200">\n'
        '<meta property="og:image:height" content="630">\n'
        '<meta property="og:image:alt" content="%s">\n' % e(title) +
        '<meta property="og:locale" content="%s">\n' % {'ro': 'ro_MD', 'ru': 'ru_MD', 'en': 'en_US'}[lang] +
        '<meta name="twitter:card" content="summary_large_image">\n' +
        extra_meta +
        '<meta name="theme-color" content="#bf2c2c">\n'
        '<link rel="icon" href="/favicon.ico" sizes="32x32">\n'
        '<link rel="icon" href="/assets/img/favicon.svg" type="image/svg+xml">\n'
        '<link rel="apple-touch-icon" href="/assets/img/apple-touch-icon.png">\n'
        '<link rel="manifest" href="/site.webmanifest">\n'

        '<link rel="stylesheet" href="%s">\n' % asset_url('css/app.css') +
        blocks +
        '\n</head>\n<body>\n')


def preview_banner():
    """Stamped on every page of a preview build so it cannot be mistaken for the site."""
    if not PREVIEW:
        return ''
    return ('<div style="background:#b00;color:#fff;font:700 13px/1.5 system-ui;'
            'padding:8px 16px;text-align:center">PREVIEW BUILD — contains synthetic '
            'reviews for layout testing. Not for deployment.</div>')


def skip_link(lang):
    """The first focusable thing on the page.

    It has to come before the announce strip, not just before the header: that strip
    carries two links of its own, so a skip link inside the header was the third stop and
    a keyboard user tabbed through the banner before reaching it.
    """
    return '<a class="skip" href="#main">%s</a>' % e(t(lang, 'nav.skip'))


def announce_html(lang):
    """The company is for sale: said once at the top of every page, in red."""
    px = PREFIX[lang]
    # Escape the sentence first, then drop the two links in: the copy is translatable,
    # the markup around it is not.
    line = e(t(lang, 'biz.bar'))
    line = line.replace('{form}', '<a href="%s/contact/">%s</a>'
                        % (px, e(t(lang, 'biz.form'))))
    line = line.replace('{phone}', '<a href="tel:%s">%s</a>'
                        % (e(CONTACT['phone_href']), e(CONTACT['phone'])))
    # <aside>, not <div>: it is the only thing on the page that sat outside every
    # landmark, so a screen reader walking the landmarks never reached it.
    return ('<aside class="announce" aria-label="%s"><div class="wrap">%s</div></aside>'
            % (e(t(lang, 'a11y.notice')), line))


def lang_links(lang, named=False):
    """The language switch. {PATH} is replaced by the caller with this page's path in
    each language -- a Romanian page's "ru" link has to carry the Russian slug.

    hreflang and lang are both set: hreflang tells a crawler what it will find at the
    other end, lang tells a screen reader to pronounce the Romanian name in Romanian rather
    than reading it as English.
    """
    return ''.join(
        '<a href="%s%s" data-lang="%s" hreflang="%s" lang="%s"%s>%s</a>'
        % (PREFIX[l], '{PATH}', l, l, l, ' aria-current="true"' if l == lang else '',
           e(t(l, 'lang.name')) if named else l)
        for l in LANGS)


def header_html(lang, current=''):
    """The navigation, written out rather than injected, so a crawler can follow it.

    The logo is logo-400.png, not logo.png. The full-size file is 1620x395 and 30 KB and
    was being drawn at 123x30 in this header and 107x26 in the footer -- thirteen times
    wider than any screen asks for, above the fold, on all 489 pages. The 400px copy is
    4 KB, still better than 3x on a phone, and is generated by scripts/build_logo.py.
    logo.png stays: it is what the Organization markup and the preview cards point at,
    and both want the large one."""
    px = PREFIX[lang]
    mega = ''
    for g in CAT['groups']:
        items = ''.join(
            '<li><a href="%s%s">%s<span>%d</span></a></li>' %
            (px, cpath(lang, c['key']), e(cat_label(lang, c['key'])), c['count'])
            for c in g['categories'])
        mega += ('<div class="mega-col"><a class="mega-h" href="%s%s">%s</a><ul>%s</ul></div>'
                 % (px, gpath(lang, g['key']), e(group_label(lang, g['key'])), items))
    total = sum(len(p['variants']) for p in CAT['products'])
    mega += ('<div class="mega-col mega-cta"><a class="mega-h" href="%s/catalog.html">%s</a>'
             '<p class="small muted">%s</p>'
             '<a class="btn ghost small-btn" href="%s/vehicle.html">%s</a></div>'
             % (px, e(t(lang, 'nav.catalog')), e(t(lang, 'nav.allIn', n=CAT['count'])),
                px, e(t(lang, 'nav.vehicle'))))

    links = ''.join(
        '<a href="%s%s"%s>%s</a>' % (px, url, ' aria-current="page"' if url == current else '',
                                     e(t(lang, key)))
        for url, key in [('/vehicle.html', 'nav.vehicle')])

    langs = lang_links(lang)

    return (
        '<header class="site"><div class="wrap bar">'
        '<a class="logo" href="%s/"><img src="/assets/img/logo-400.png" alt="STEFSOTRA" width="400" height="98"></a>'
        '<nav class="main" id="mainnav" aria-label="%s">'
        '<button type="button" class="menu-trigger" id="prodBtn" aria-expanded="false">%s<i></i></button>'
        '%s</nav>'
        '<form class="hsearch" action="%s/search.html" method="get" role="search" aria-label="%s">'
        '<input type="search" name="q" aria-label="%s" placeholder="%s">'
        '<button type="submit" aria-label="%s">⌕</button></form>'
        '<div class="bar-end">'
        '<a class="iconbtn cartlink" href="%s/cart.html" aria-label="%s"><span aria-hidden="true">🛒</span>'
        '<span class="lbl">%s</span><span class="badge" data-cart-badge style="display:none">0</span></a>'
        '<div class="langs">%s</div>'
        '<button class="menu-btn" type="button" aria-label="%s">☰</button>'
        '</div></div>'
        '<div class="mega" id="mega" hidden><div class="wrap mega-in">%s</div></div>'
        '</header>\n'
        % (px, e(t(lang, 'a11y.navMain')), e(t(lang, 'nav.products')), links,
           px, e(t(lang, 'nav.search')),
           e(t(lang, 'nav.search')), e(t(lang, 'srch.ph')), e(t(lang, 'srch.go')),
           px, e(t(lang, 'nav.cart')), e(t(lang, 'nav.cart')),
           langs, e(t(lang, 'nav.menu')), mega))


def footer_html(lang, path):
    px = PREFIX[lang]
    cols = [
        ('nav.products', [('/catalog.html', 'nav.catalog'), ('/vehicle.html', 'nav.vehicle'),
                          ('/search.html', 'srch.h1')]),
        ('foot.company', [('/about/', 'nav.about'), ('/partners/', 'nav.partners'),
                          ('/contact/', 'nav.contact')]),
        ('foot.help', [('/delivery/', 'nav.delivery'), ('/returns/', 'nav.returns'),
                       ('/warranty/', 'nav.warranty')]),
    ]
    colhtml = ''.join(
        # h2, not h3: these are the footer's own sections, and on a sparse page -- the
        # search page, the vehicle finder, the 404 -- an h3 here followed an h1 with
        # nothing between, which is a skipped level on every one of them.
        '<div><h2>%s</h2><ul>%s</ul></div>' %
        (e(t(lang, title)), ''.join('<li><a href="%s%s">%s</a></li>' % (px, u, e(t(lang, k)))
                                    for u, k in links))
        for title, links in cols)

    # Every group linked from the footer of every page: a small, honest internal link
    # graph that lets a crawler reach all 17 categories from anywhere on the site.
    catlinks = ' · '.join(
        '<a href="%s%s">%s</a>' % (px, cpath(lang, c['key']), e(cat_label(lang, c['key'])))
        for g in CAT['groups'] for c in g['categories'])

    c = CONTACT
    return (
        '<footer class="site"><div class="wrap foot">'
        '<div class="foot-brand"><img src="/assets/img/logo-400.png" alt="STEFSOTRA" class="foot-logo" '
        'width="400" height="98" loading="lazy" decoding="async">'
        '<p class="small">%s</p>'
        '%s'
        '<p class="small"><a href="mailto:%s">%s</a></p>%s%s</div>%s</div>'
        '<div class="wrap foot-cats small">%s</div>'
        '<div class="wrap foot-langs small"><span>%s</span>'
        '<div class="langs">%s</div></div>'
        '<div class="wrap foot-legal small"><span>© 2026 STEFSOTRA · '
        '<a href="https://www.stefsotra.md">stefsotra.md</a></span>'
        '<span class="madeby"><a href="https://aggento.com" target="_blank" '
        'rel="noopener">%s</a></span></div>'
        '</footer>\n'
        % (e(t(lang, 'site.tagline')),
           phone_links('<p class="small"><a href="tel:%s">%s</a></p>'),
           e(c['email']), e(c['email']),
           ('<p class="small"><a href="%s" target="_blank" rel="noopener">%s</a></p>'
            % (e(c.get('maps', '')), e(c['address']))) if c.get('address') else '',
           # Opening hours on every page, not only on /contact/. For a trade counter this
           # is the question a visitor asks before the price, and Google reads it too.
           ('<p class="small hours">%s</p>' % hours_html(lang, ' · ')
            ) if c.get('opening_hours') else '',
           colhtml, catlinks,
           e(t(lang, 'foot.lang')), lang_links(lang, named=True),
           e(t(lang, 'foot.by'))))


def i18n_urls():
    """The translation bundles, fingerprinted like the scripts.

    app.js fetches one of these on every page -- 12 to 18 KB -- and the name was fixed
    with a one-hour cache, so it was the last asset that could go stale against freshly
    fingerprinted code, and the last one a repeat visitor had to revalidate. Published
    under a content-addressed name and cached for a year like the rest; the map below
    tells app.js which name to ask for, and it falls back to /i18n/<lang>.json if the map
    is not there.
    """
    if not I18N_URLS:
        for l in LANGS:
            src = os.path.join(ROOT, 'i18n', l + '.json')
            with open(src, 'rb') as f:
                raw = f.read()
            digest = hashlib.sha1(raw).hexdigest()[:10]
            name = 'i18n-%s.%s.json' % (l, digest)
            out_dir = os.path.join(ROOT, 'assets', 'build')
            os.makedirs(out_dir, exist_ok=True)
            with open(os.path.join(out_dir, name), 'wb') as f:
                f.write(raw)
            I18N_URLS[l] = '/assets/build/' + name
    return I18N_URLS


I18N_URLS = {}


def contact_js():
    return ('<script>window.__I18N=%s;window.__CONTACT=%s;</script>'
            % (json.dumps(i18n_urls(), ensure_ascii=False, separators=(',', ':')),
               json.dumps(
                   {k: CONTACT.get(k, '') for k in
                    ('email', 'phone', 'phone_href', 'phone2', 'phone2_href', 'address',
                     'maps', 'review_url', 'viber', 'whatsapp')},
                   ensure_ascii=False, separators=(',', ':'))))



def pslug_js(lang):
    """Product slugs for this language, for the pages that draw their own tiles.

    Only the four interactive pages need it -- everywhere else the tiles are written by
    the build and already carry the right address. About 4 KB next to a catalogue those
    pages were already fetching 441 KB of.
    """
    return '<script>window.__PSLUG=%s;</script>' % json.dumps(
        {p['handle']: slug_for('p', p['handle'], lang, name(lang, p))
         for p in CAT['products']}, ensure_ascii=False, separators=(',', ':'))


def gslug_js(lang):
    """Group slugs for this language. The catalogue and basket pages draw their own
    category cards in the browser and used to build /g/<key>/ by hand, which stopped
    being an address the day the slugs became Romanian."""
    return '<script>window.__GSLUG=%s;</script>' % json.dumps(
        {g['key']: slug_for('g', g['key'], lang, group_label(lang, g['key']))
         for g in CAT['groups']}, ensure_ascii=False, separators=(',', ':'))


def page(lang, path, title, desc, body, image=None, jsonld=None, noindex=False,
         current='', scripts='', og_type='website', extra_meta=''):
    title, desc = clamp(title, TITLE_MAX), clamp(desc, DESC_MAX)
    paths = path if isinstance(path, dict) else {l: path for l in LANGS}
    own = paths[lang]
    doc = (head(lang, title, desc, paths, image, jsonld, noindex or PREVIEW,
                og_type, extra_meta) +
           skip_link(lang) + preview_banner() + announce_html(lang) +
           # the language switcher must point at the other language's slug, not this one's
           header_html(lang, current).replace('{PATH}', '{LANGPATH}') +
           '<main id="main">' + body + '</main>' +
           footer_html(lang, own).replace('{PATH}', '{LANGPATH}') +
           contact_js() + gslug_js(lang) +
           # assistant.js is not here on purpose: app.js draws the button and fetches
           # the script on the first press, so the 16 KB is not on the path of a visit
           # that never opens it -- which is nearly all of them.
           '<script src="%s"></script>' % asset_url('js/app.js') +
           '<script src="%s"></script>' % asset_url('js/static.js') + scripts +
           '\n</body>\n</html>\n')
    # {LANGPATH} is per-language: the "ru" button on a Romanian page has to carry the
    # Russian slug for the same page, which is no longer the Romanian one.
    for l in LANGS:
        doc = doc.replace('href="%s{LANGPATH}" data-lang="%s"' % (PREFIX[l], l),
                          'href="%s%s" data-lang="%s"' % (PREFIX[l], paths[l], l))
    doc = doc.replace('{LANGPATH}', own)
    out = os.path.join(ROOT, (PREFIX[lang] + own).lstrip('/'), 'index.html')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        f.write(doc)
    url = SITE + PREFIX[lang] + own
    PAGE_HASH[url] = hashlib.sha1(doc.encode('utf-8')).hexdigest()
    return url


# ---------------------------------------------------------------- structured data

SCHEMA_DAY = {'Mo': 'Monday', 'Tu': 'Tuesday', 'We': 'Wednesday', 'Th': 'Thursday',
              'Fr': 'Friday', 'Sa': 'Saturday', 'Su': 'Sunday'}


def org_ld(lang='ro'):
    # HardwareStore rather than Organization: it is a LocalBusiness subtype, so the shop
    # is eligible for local results, which a bare Organization is not. Everything that
    # consumed this as an Organization still works -- HardwareStore inherits from it.
    # No geo or openingHours here on purpose: CONTACT carries no coordinates and its
    # hours field is empty, and invented values in structured data are worse than none.
    d = {
        '@context': 'https://schema.org', '@type': 'HardwareStore',
        'name': 'Stefsotra', 'url': SITE, 'logo': SITE + '/assets/img/logo.png',
        # In the language of the page carrying it. No priceRange: the catalogue spans
        # 5 to 53 907 lei, which is true and tells a reader nothing, and a narrower
        # figure would be a guess dressed up as data.
        'description': {
            'ro': 'Furtun din silicon și PVC, cuplaje Camlock, Storz, Guillemin și Bauer, '
                  'coliere, garnituri și materiale tehnice. Tăiem la dimensiune. Livrare '
                  'în Chișinău și în toată Moldova.',
            'ru': 'Силиконовые и ПВХ шланги, соединения Camlock, Storz, Guillemin и Bauer, '
                  'хомуты, прокладки и технические материалы. Режем по размеру. Доставка '
                  'по Кишинёву и всей Молдове.',
            'en': 'Silicone and PVC hose, Camlock, Storz, Guillemin and Bauer couplings, '
                  'clamps, gaskets and technical materials. Cut to size. Delivery in '
                  'Chisinau and across Moldova.',
        }[lang],
        'image': SITE + '/assets/img/logo.png',
        # Google matches a Business Profile to a website by the name, address and phone
        # agreeing on both. The listing is "FURTUNE.MD - Stefsotra S.R.L"; the site brands
        # itself "Stefsotra". Declaring the other names it trades under is what lets the
        # two be recognised as one business rather than two.
        'legalName': CONTACT.get('legal_name', ''),
        'alternateName': [n for n in (CONTACT.get('gbp_name'), CONTACT.get('legal_name'))
                          if n],
        # schema.org takes a list here. Google reads the first, so the landline leads,
        # matching the Google Business listing; the mobile is published alongside it.
        'telephone': ([CONTACT['phone'], CONTACT['phone2']] if CONTACT.get('phone2')
                      else CONTACT['phone']),
        'email': CONTACT['email'],
        'currenciesAccepted': 'MDL',
        # Both spellings of the city. This is the service area stated in structured data,
        # not visible text, and "Chisinau" is a real name for the same place -- it is what
        # the postal form, the Google Maps link below and an English speaker all use.
        'areaServed': [{'@type': 'City', 'name': 'Chișinău'},
                       {'@type': 'City', 'name': CITY_ASCII},
                       {'@type': 'Country', 'name': 'Moldova'}],
    }
    # For a trade counter, opening hours and coordinates are most of what decides whether
    # the shop appears in the local pack at all. Both are emitted the moment the data
    # exists in data/pages.json and stay absent until then -- a guessed pair of coordinates
    # puts the pin in the wrong street, and guessed hours send someone to a closed door.
    for k in ('legalName', 'alternateName'):
        if not d.get(k):
            d.pop(k, None)
    if CONTACT.get('hours'):
        d['openingHours'] = CONTACT['hours']
    if CONTACT.get('opening_hours'):
        # [["Mo","Tu","We","Th","Fr"], "09:00", "18:00"] per row. dayOfWeek takes the
        # schema.org DayOfWeek names -- "Monday", not the two-letter code, which belongs
        # to the older openingHours string form and is not parsed here. Both times equal
        # is how a day closed is spelled.
        d['openingHoursSpecification'] = [
            {'@type': 'OpeningHoursSpecification',
             'dayOfWeek': [SCHEMA_DAY[c] for c in row[0]],
             'opens': row[1], 'closes': row[2]}
            for row in CONTACT['opening_hours']]
    if CONTACT.get('geo'):
        d['geo'] = {'@type': 'GeoCoordinates',
                    'latitude': CONTACT['geo'][0], 'longitude': CONTACT['geo'][1]}
    if CONTACT.get('same_as'):
        d['sameAs'] = CONTACT['same_as']
    if CONTACT.get('price_range'):
        d['priceRange'] = CONTACT['price_range']
    if CONTACT.get('address'):
        d['address'] = {
            '@type': 'PostalAddress',
            'streetAddress': CONTACT.get('street', CONTACT['address']),
            'postalCode': CONTACT.get('postal_code', ''),
            'addressLocality': CONTACT.get('locality', 'Chișinău'),
            'addressCountry': CONTACT.get('country', 'MD'),
        }
        d['hasMap'] = CONTACT.get('maps', '')
    return d


def sales_phone(lang):
    """The sales number as a button for the call-us band. Empty when none is configured."""
    if not CONTACT.get('phone2'):
        return ''
    return ('<a class="btn ghost ask-tel" href="tel:%s" aria-label="%s %s">%s</a>'
            % (e(CONTACT['phone2_href']), e(t(lang, 'ct.phone')),
               e(CONTACT['phone2']), e(CONTACT['phone2'])))


DAY_ORDER = ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su']


def day_range(lang, days):
    """"Lun–Vin" for a run of consecutive days, "Sâm" for one, commas between runs."""
    idx = sorted(DAY_ORDER.index(d) for d in days if d in DAY_ORDER)
    runs, start, prev = [], None, None
    for i in idx + [None]:
        if start is None:
            start = prev = i
            continue
        if i is not None and i == prev + 1:
            prev = i
            continue
        a, b = t(lang, 'day.' + DAY_ORDER[start].lower()), t(lang, 'day.' + DAY_ORDER[prev].lower())
        runs.append(a if start == prev else '%s–%s' % (a, b))
        start = prev = i
    return ', '.join(runs)


def hours_rows(lang):
    """[(days, times)] for display. Both times equal means closed that day."""
    out = []
    for days, opens, closes in CONTACT.get('opening_hours') or []:
        when = t(lang, 'day.closed') if opens == closes else '%s–%s' % (opens, closes)
        out.append((day_range(lang, days), when))
    return out


def hours_html(lang, sep='<br>'):
    return sep.join('%s %s' % (e(d), e(w)) for d, w in hours_rows(lang))


def phone_links(fmt, sep=''):
    """Both numbers, landline first, each wrapped in `fmt` with (href, text).

    The mobile is the sales line and the landline is what the Google listing and the trade
    directories carry, so the landline stays first: a visitor comparing the two sees the
    same order in both places. Everything degrades to one number if phone2 is cleared.
    """
    out = [fmt % (e(CONTACT['phone_href']), e(CONTACT['phone']))]
    if CONTACT.get('phone2'):
        out.append(fmt % (e(CONTACT['phone2_href']), e(CONTACT['phone2'])))
    return sep.join(out)


def crumbs_ld(lang, items):
    return {'@context': 'https://schema.org', '@type': 'BreadcrumbList',
            'itemListElement': [
                {'@type': 'ListItem', 'position': i + 1, 'name': name,
                 'item': SITE + PREFIX[lang] + url}
                for i, (name, url) in enumerate(items)]}


def brand_name(vendor):
    v = (vendor or '').strip()
    return 'Stefsotra' if v.lower().replace('-shop', '') in ('stefsotra', '') else v


def product_ld(lang, p):
    prices = [v['price'] for v in p['variants'] if v['price']]
    d = {
        '@context': 'https://schema.org', '@type': 'Product',
        'name': p.get('title_' + lang) or p['title'],
        'alternateName': p['title'],
        'description': strip_tags(summary(lang, p), 300),
        'category': cat_label(lang, p['category']),
        'brand': {'@type': 'Brand', 'name': brand_name(p['vendor'])},
        'url': SITE + PREFIX[lang] + ppath(lang, p),
    }
    if p['images']:
        # Absolute, because structured data is read away from the page that carried it:
        # a crawler has no base to resolve "/assets/..." against, and an image it cannot
        # fetch is the one field Google needs for a product result. These were relative
        # on all 390 product pages.
        d['image'] = [SITE + u for u in p['images'][:4]]
    skus = [v['sku'] for v in p['variants'] if v.get('sku')]
    if skus:
        d['sku'] = skus[0]
    fits = fitment_ld(p)
    if fits:
        d['isAccessoryOrSparePartFor'] = fits
    # No aggregateRating: there are no reviews yet, and inventing one is both against
    # Google's structured-data policy and against consumer law here.
    if not prices:
        # No price yet: say nothing rather than publish a zero, which Google would show
        # as free and which would be a false offer.
        return d
    d['offers'] = {
        '@type': 'AggregateOffer', 'priceCurrency': 'MDL',
        'unitText': 'metre' if p.get('unit') == 'm' else 'piece',
        'lowPrice': min(prices), 'highPrice': max(prices),
        'offerCount': len(p['variants']),
        'availability': 'https://schema.org/InStock' if any(v['available'] for v in p['variants'])
                        else 'https://schema.org/PreOrder',
        'seller': {'@type': 'Organization', 'name': 'Stefsotra'},
        'hasMerchantReturnPolicy': RETURN_POLICY,
        'shippingDetails': SHIPPING_CHISINAU,
    }
    return d


# Google flags a Product offer with no return and no delivery terms, and the two blocks
# it wants are on the site already in prose: /returns/ says 30 days for a refund with the
# customer sending the item back, /delivery/ says a flat 200 lei by courier in Chișinău.
# Only those two are stated here. Delivery outside Chișinău is quoted per address and
# delivery time is confirmed when the request is answered, so neither is asserted: a made-up
# handling time in structured data is a promise the shop has not made.
RETURN_POLICY = {
    '@type': 'MerchantReturnPolicy',
    'applicableCountry': 'MD',
    'returnPolicyCategory': 'https://schema.org/MerchantReturnFiniteReturnWindow',
    'merchantReturnDays': 30,
    'returnMethod': 'https://schema.org/ReturnByMail',
    'returnFees': 'https://schema.org/ReturnShippingFees',
    'refundType': 'https://schema.org/FullRefund',
}

SHIPPING_CHISINAU = {
    '@type': 'OfferShippingDetails',
    'shippingDestination': {'@type': 'DefinedRegion', 'addressCountry': 'MD',
                            'addressRegion': 'Chișinău'},
    'shippingRate': {'@type': 'MonetaryAmount', 'value': 200, 'currency': 'MDL'},
}


def faq_ld(faq):
    return {'@context': 'https://schema.org', '@type': 'FAQPage',
            'mainEntity': [{'@type': 'Question', 'name': x['q'],
                            'acceptedAnswer': {'@type': 'Answer', 'text': x['a']}}
                           for x in faq]}


# ---------------------------------------------------------------- shared blocks

PLACEHOLDER_ART = {'hoses': '<path d="M14 34c0-9 7-16 16-16h20c9 0 16 7 16 16v12c0 9-7 16-16 16H30c-9 0-16-7-16-16z"/><path d="M14 40h56M22 24v32M58 24v32"/>', 'couplings': '<circle cx="40" cy="40" r="22"/><circle cx="40" cy="40" r="12"/><path d="M18 40h-8M70 40h-8M40 18v-8M40 70v-8"/>', 'sealing': '<circle cx="40" cy="40" r="24"/><circle cx="40" cy="40" r="17"/><path d="M40 16v8M31 17l3 8M49 17l-3 8"/>', 'materials': '<path d="M12 30h44v28H12z"/><path d="M20 22h44v28"/><path d="M28 14h44v28"/>', 'vehicle': '<ellipse cx="40" cy="40" rx="26" ry="16"/><ellipse cx="40" cy="40" rx="18" ry="9"/><path d="M14 40h52"/>', 'other': '<rect x="16" y="20" width="48" height="40" rx="4"/><path d="M16 34h48"/>'}


def placeholder(lang, prod):
    """Drawn stand-in for a product we have no photograph of.

    A blank grey box reads as a broken image. An outline of the right kind of part,
    with the product's own name under it, reads as what it is: a real product we have
    not photographed yet. It is never another product's photo -- borrowing one is how
    the original catalogue ended up with 41 images showing the wrong item.
    """
    # the category is more specific than the group, so it wins where we have art for it
    art = (PLACEHOLDER_ART.get(prod['category'])
           or PLACEHOLDER_ART.get('tw' if prod['category'] == 'tw-coupling' else '')
           or PLACEHOLDER_ART.get(prod['group'], PLACEHOLDER_ART['other']))
    return ('<div class="ph none"><svg class="phart" viewBox="0 0 80 80" aria-hidden="true" '
            'fill="none" stroke="currentColor" stroke-width="2.5" stroke-linejoin="round" '
            'stroke-linecap="round">%s</svg><span class="phname">%s</span>'
            '<span class="phnote">%s</span></div>'
            % (art, e(name(lang, prod)), e(t(lang, 'ph.none'))))


# The manufacturer copy is Shopify's, and some of it was pasted out of a Word document:
# the seven Camlock descriptions each open with their own <h1>, which gave those pages two
# first-level headings, the second one in Russian on the Romanian page. Every heading
# inside the description is pushed two levels down so the product name stays the only h1,
# and align="..." is dropped with it -- it is a presentational attribute the stylesheet
# already overrides, and it was the only thing forcing centred text into a left-aligned page.
_H_IN_DESC = re.compile(r'<(/?)h([1-6])\b([^>]*)>', re.I)
_ALIGN = re.compile(r'\s+align="[^"]*"', re.I)


def _reheading(body):
    """Push the description's headings under the page's, without skipping a level.

    This used to add two to every level, which keeps the product name the only h1 but
    breaks the order whenever the Shopify copy does not start at h1: a description whose
    first heading is an h3 became an h5 directly under the page's h2, and 87 pages
    skipped two levels. Shifting by the shallowest heading present puts that one at h3 --
    the first level free below the h2 this block sits under -- and keeps the rest at their
    relative depth.

    align="..." goes with it: a presentational attribute the stylesheet already overrides,
    and the only thing forcing centred text into a left-aligned page.
    """
    levels = [int(m.group(2)) for m in _H_IN_DESC.finditer(body or '')]
    shift = (3 - min(levels)) if levels else 0

    def one(m):
        return '<%sh%d%s>' % (m.group(1),
                              min(max(int(m.group(2)) + shift, 3), 6),
                              _ALIGN.sub('', m.group(3)))
    return _H_IN_DESC.sub(one, body or '')


def body_lang(p):
    """Which language the manufacturer's description is actually written in.

    The Shopify copy arrived in English for most products and Russian for the camlocks,
    and nothing recorded which. Without that, the "not yet translated" notice below was
    shown on every page lacking a translation -- including the English page of an English
    description, where it told the reader that English text was untranslated. 130 pages
    were claiming it.
    """
    txt = re.sub(r'<[^>]+>', ' ', p.get('body_html') or '')
    cyr = len(re.findall(r'[\u0410-\u044f\u0401\u0451]', txt))
    lat = len(re.findall(r'[A-Za-z]', txt))
    return 'ru' if cyr > lat else 'en'


def desc_html(lang, p):
    """Description in the page's language. Falls back to the original whenever a
    translation is absent or was held back by the verifier in
    translate_descriptions.py -- an English description beats a wrong number."""
    return _reheading(p.get('body_' + lang) or p['body_html'])


def summary(lang, p):
    """A description in the page's language, assembled from verified data.

    The prose descriptions came from Shopify in English (and Russian for the camlocks),
    and translating 145,000 characters of them needs a model -- see
    translate_descriptions.py. Until that has been run the page would show Romanian
    headings above English text.

    This fills the gap without a translation risk: every sentence is built from a field
    that is already checked -- the parsed dimensions, the angle, the wall thickness, the
    temperature range read out of the source text, the price. Nothing here is invented
    and nothing is machine-translated, so it is correct in every language from the start.
    """
    out = []
    n = len(p['variants'])
    out.append(t(lang, 'sum.is' if n > 1 else 'sum.is1', name=name(lang, p), n=nd(lang, n)))

    ids = [v['dims']['id_mm'] for v in p['variants'] if v['dims'].get('id_mm') is not None]
    if ids:
        d = ('%g mm' % min(ids)) if min(ids) == max(ids) else ('%g–%g mm' % (min(ids), max(ids)))
        out.append(t(lang, 'sum.dia', d=d))
    clamps = [v['dims'] for v in p['variants'] if v['dims'].get('clamp_min') is not None]
    if clamps:
        lo = min(c['clamp_min'] for c in clamps)
        hi = max(c['clamp_max'] for c in clamps)
        out.append(t(lang, 'sum.clamp', d='%g–%g mm' % (lo, hi)))

    if p['attrs'].get('angle'):
        out.append(t(lang, 'sum.angle', a=p['attrs']['angle']))
    mat = p['attrs'].get('material')
    if mat:
        out.append(t(lang, 'sum.material', m=STR[lang].get('mat.' + mat, mat)))
    if p['spec'].get('wall_mm'):
        out.append(t(lang, 'sum.wall', w=p['spec']['wall_mm']))
    if p['spec'].get('temperature'):
        out.append(t(lang, 'sum.temp', t=p['spec']['temperature']))
    if p['spec'].get('max_pressure'):
        out.append(t(lang, 'sum.press', p=p['spec']['max_pressure']))
    if p['spec'].get('standards'):
        out.append(t(lang, 'sum.std', s=', '.join(p['spec']['standards'])))

    out.append(t(lang, 'sum.price', p=money(p['price_min'], lang, p['unit'])))
    if p['group'] == 'hoses':
        out.append(t(lang, 'sum.cut'))
    out.append(t(lang, 'sum.deliver'))
    return ' '.join(out)


def name(lang, p):
    """The product's name in the page's language, falling back to the English original."""
    return p.get('title_' + lang) or p['title']


# Resized WebP copies written by scripts/build_images.py, with each variant's true pixel
# width. Absent until that has been run, and the markup below then degrades to the plain
# <img> it emitted before, so the site still builds on a clean checkout.
try:
    with open(os.path.join(DATA, 'images.json'), encoding='utf-8') as _f:
        IMG_VARIANTS = json.load(_f)
except (IOError, ValueError):
    IMG_VARIANTS = {}


def srcset_for(src):
    """"x-400.webp 400w, x-800.webp 800w" for one photograph, or '' if it has no copies."""
    return ', '.join('%s %dw' % (v['src'], v['w']) for v in IMG_VARIANTS.get(src) or [])


def photo(src, alt, sizes, lazy=True, priority=False, extra=''):
    """One photograph, preferring a resized WebP.

    The original JPEG stays in the <img>, so a browser without WebP support and a
    photograph with no variants yet both still work. width/height are left at the
    1200x1200 the markup has always declared: every container these sit in is square with
    object-fit: contain, so the attributes only matter before the stylesheet lands, and
    changing them would be a layout change for no byte saving.
    """
    img = ('<img src="%s" alt="%s" width="1200" height="1200"%s%s%s>'
           % (e(src), e(alt),
              ' loading="lazy"' if lazy else '',
              ' fetchpriority="high" decoding="async"' if priority else '',
              extra))
    ss = srcset_for(src)
    if not ss:
        return img
    return ('<picture><source type="image/webp" srcset="%s" sizes="%s">%s</picture>'
            % (e(ss), e(sizes), img))


# What each slot is actually rendered at, so the browser picks the right copy.
SZ_TILE = '(max-width: 640px) 45vw, 300px'
SZ_CARD = '200px'
SZ_HERO = '(max-width: 900px) 40vw, 300px'
SZ_MAIN = '(max-width: 900px) 92vw, 520px'
SZ_THUMB = '62px'


def tile(lang, p):
    px = PREFIX[lang]
    img = p['images'][0] if p['images'] else None
    one = len(p['variants']) == 1
    sizes = '' if one else (
        '<select class="tile-size" aria-label="%s"><option value="">%s</option>%s</select>'
        % (e(t(lang, 'prod.variants')), e(t(lang, 'prod.choose')),
           ''.join('<option value="%s">%s</option>'
                   % (e(v['title']),
                      e(('%s — %s' % (dim_label(v['dims'], lang), money(v['price'], lang, p['unit'])))
                        if dim_label(v['dims'], lang) else money(v['price'], lang, p['unit'])))
                   for v in p['variants'])))
    price = (money(p['price_min'], lang, p['unit']) if p['price_min'] == p['price_max']
             else '<small>%s</small> %s' % (e(t(lang, 'cat.from')), money(p['price_min'], lang, p['unit'])))
    return (
        '<article class="tile" data-h="%s"><a class="tile-link" href="%s%s">'
        '%s<div class="meta"><div class="name">%s</div><div class="dims">%s</div>'
        '<div class="price">%s</div></div></a>'
        '<div class="tile-add">%s<button type="button" class="btn tile-btn"%s>%s</button></div></article>'
        % (e(p['handle']), px, ppath(lang, p),
           ('<div class="ph">%s</div>'
            % photo(img, name(lang, p), SZ_TILE)) if img else
           placeholder(lang, p),
           e(name(lang, p)), e(range_label(p)), price, sizes,
           (' data-v="%s"' % e(p['variants'][0]['title'])) if one else '',
           e(t(lang, 'prod.add'))))


def crumb_html(lang, items):
    px = PREFIX[lang]
    parts = []
    for i, (name, url) in enumerate(items):
        last = i == len(items) - 1
        parts.append(e(name) if last else '<a href="%s%s">%s</a>' % (px, url, e(name)))
    return '<p class="small crumb">' + ' › '.join(parts) + '</p>'


# ---------------------------------------------------------------- the pages

def build_home(lang):
    px = PREFIX[lang]
    variants = sum(len(p['variants']) for p in CAT['products'])
    # The city belongs in the title, not only in the description. Google ranked the home
    # page for "furtun chisinau" and then printed "Missing: chisinau" under the result,
    # because "Chișinău" appeared in the body but never in the title. Moldova stays in
    # the description, which still carries the national queries.
    title = {
        'ro': 'Furtunuri, cuplaje și cauciuc tehnic în Chișinău | Stefsotra',
        'ru': 'Промышленные шланги и соединения в Кишинёве | Stefsotra',
        'en': 'Industrial hoses and couplings in Chisinau | Stefsotra',
    }[lang]
    desc = {
        'ro': 'Furtun din silicon și PVC, cuplaje Camlock, Storz, Guillemin și Bauer, coliere '
              'și materiale tehnice. %s în %s, prețuri în lei. Livrare în '
              'Chișinău și în toată Moldova.'
              % (count(lang, CAT['count']), count(lang, variants, 'size')),
        'ru': 'Силиконовые и ПВХ шланги, соединения Camlock, Storz, Guillemin и Bauer, хомуты '
              'и технические материалы. %s, %s, цены в леях. Доставка по '
              'Кишинёву и Молдове.'
              % (count(lang, CAT['count']), count(lang, variants, 'size')),
        'en': 'Silicone and PVC hose, Camlock, Storz, Guillemin and Bauer couplings, clamps and '
              'technical materials. %s in %s, priced in lei. Delivery in Chisinau '
              'and across Moldova.'
              % (count(lang, CAT['count']), count(lang, variants, 'size')),
    }[lang]

    # Four products that look different from each other. Filtering only by category put
    # the KAMAZ and the Sprinter hose side by side, and they share one photograph -- see
    # scripts/image_signatures.py. Pick on the picture, not on the product record.
    picks, seen_sig, seen_cat = [], [], set()
    for p in CAT['products']:
        if not p['images'] or p['category'] not in ('silicone-hose', 'camlock', 'storz',
                                                    'industrial-hose', 'pvc-hose', 'clamp'):
            continue
        sig = p.get('img_sig')
        if sig and any(bin(int(sig, 16) ^ int(s2, 16)).count('1') <= 6 for s2 in seen_sig):
            continue
        if p['category'] in seen_cat:
            continue
        picks.append(p)
        seen_cat.add(p['category'])
        if sig:
            seen_sig.append(sig)
        if len(picks) == 4:
            break
    art = ''.join(
        '<a class="hero-tile t%d" href="%s%s" title="%s">%s</a>'
        % (i, px, ppath(lang, p), e(p['title']),
           photo(p['images'][0], p['title'], SZ_HERO,
                 lazy=(i != 0), priority=(i == 0)))
        for i, p in enumerate(picks))

    gcards = ''
    for g in CAT['groups']:
        img = next((p['images'][0] for p in CAT['products']
                    if p['group'] == g['key'] and p['images']), None)
        gcards += (
            '<a class="gcard" href="%s%s">%s<span class="gcard-t">%s<i>%s</i></span>'
            '<span class="gcard-list small muted">%s</span></a>'
            % (px, gpath(lang, g['key']),
               photo(img, '', SZ_CARD) if img else '<span class="gcard-ph"></span>',
               e(group_label(lang, g['key'])), e(count(lang, g['count'])),
               ' · '.join(e(cat_label(lang, c['key'])) for c in g['categories'][:4])))

    featured = sorted([p for p in CAT['products'] if p['images']],
                      key=lambda p: -len(p['variants']))[:8]

    body = (
        '<section class="hero"><div class="wrap hero-in"><div class="hero-copy">'
        '<p class="kicker">%s</p><h1>%s</h1><p class="lead">%s</p>'
        '<div class="hero-btns"><a class="btn" href="%s/catalog.html">%s</a>'
        '<a class="btn ghost" href="%s/vehicle.html">%s</a></div>'
        '<form class="hero-search" action="%s/search.html" method="get" role="search" aria-label="%s">'
        '<input type="search" name="q" placeholder="%s" aria-label="%s">'
        '<button class="btn" type="submit">%s</button></form>'
        '</div><div class="hero-art">%s</div></div></section>'
        % (e(t(lang, 'home.kicker')), e(t(lang, 'home.heroH1')),
           e(t(lang, 'home.heroSub', n=nd(lang, CAT['count']), v=nd(lang, variants))),
           px, e(t(lang, 'home.heroCta')), px, e(t(lang, 'home.heroAlt')),
           px, e(t(lang, 'a11y.searchHero')),
           e(t(lang, 'srch.ph')), e(t(lang, 'srch.go')), e(t(lang, 'srch.go')), art) +

        '<div class="trust"><div class="wrap trust-in">%s</div></div>'
        % ''.join('<div><span aria-hidden="true">✓</span>%s</div>' % e(t(lang, k))
                  for k in ('home.trust1', 'home.trust2', 'home.trust3', 'home.trust4')) +

        '<div class="wrap">'
        '<section class="home-sec"><div class="sec-head"><h2>%s</h2>'
        '<a class="small" href="%s/catalog.html">%s →</a></div><div class="cards">%s</div></section>'
        % (e(t(lang, 'home.cats')), px, e(t(lang, 'home.seeAll')), gcards) +

        '<section class="home-sec"><div class="sec-head"><h2>%s</h2>'
        '<a class="small" href="%s/catalog.html">%s →</a></div><div class="grid">%s</div></section>'
        % (e(t(lang, 'home.popular')), px, e(t(lang, 'home.seeAll')),
           ''.join(tile(lang, p) for p in featured)) +

        # "Ask the assistant or call us" and then no number to call. The sales line goes
        # here, as a real tel: link, so a phone taps it and a desktop can read it off.
        '<section class="home-sec ask"><div><h2>%s</h2><p class="muted">%s</p></div>'
        '<div class="ask-actions">%s'
        '<button class="btn" type="button" data-ai-open>%s ✦</button></div></section>'
        % (e(t(lang, 'home.askH')), e(t(lang, 'home.askP')), sales_phone(lang),
           e(t(lang, 'nav.assistant'))) +
        '</div>')

    # No SearchAction. It only ever fed the sitelinks search box, which Google removed
    # from results in November 2024; the markup is harmless but it has not done anything
    # for two years, and shipping it on three pages implies otherwise. What WebSite is
    # still read for is the site name, which is what alternateName is here to steer:
    # the shop trades under FURTUNE.MD as well.
    site_ld = {'@context': 'https://schema.org', '@type': 'WebSite', 'url': SITE,
               'name': 'Stefsotra', 'inLanguage': lang,
               'alternateName': ['FURTUNE.MD', 'Stefsotra S.R.L']}
    return page(lang, '/', title, desc, body,
                jsonld=[org_ld(lang), site_ld])


# -------------------------------------------------------------- category Q&A
# A category page used to be a heading, a line of lead text and a grid of tiles. On the
# small categories that was the whole page -- garnituri was 101 words for one product --
# and a page with nothing to read ranks for nothing and answers nobody.
#
# Every answer below is read off the catalogue or off the delivery policy in
# data/pages.json. Nothing here is written by hand per category, so nothing can claim a
# size, a price or a term the shop does not actually have.
#
# Note on markup: this section deliberately carries no FAQPage JSON-LD. Google stopped
# showing FAQ rich results for commercial sites in 2023 and withdrew the feature
# altogether in May 2026, so the schema would be dead weight on 51 pages. The value is
# in the text being on the page, where a featured snippet and a plain reader can reach it.

def cat_facts(prods):
    """The things a category page is allowed to say about itself."""
    V = [v for p in prods for v in p['variants']]
    ids = sorted({v['dims']['id_mm'] for v in V if v['dims'].get('id_mm')})
    dn = sorted({v['dims']['dn'] for v in V if v['dims'].get('dn')})
    cl = [(v['dims']['clamp_min'], v['dims']['clamp_max'])
          for v in V if v['dims'].get('clamp_min') and v['dims'].get('clamp_max')]
    priced = [p['price_min'] for p in prods if p['price_min'] > 0]
    nice = lambda x: ('%g' % float(x))
    return {
        'n': len(prods), 'sizes': len(V),
        'lo': min(priced) if priced else 0,
        'dia': (nice(ids[0]), nice(ids[-1]), len(ids)) if ids else None,
        'dn': (nice(dn[0]), nice(dn[-1])) if dn else None,
        'clamp': (nice(min(a for a, b in cl)), nice(max(b for a, b in cl))) if cl else None,
        'metre': any(p['unit'] == 'm' for p in prods),
    }


# The delivery answer repeats what /delivery/ already says, in the same words: courier in
# the capital at a flat rate, post to the regions for small parcels, or collection.
# The delivery answer repeats what /delivery/ already says, in the same words: courier in
# the capital at a flat rate, post to the regions for small parcels, or collection.
#
# The phrasing is constrained by grammar. A category label goes in as it stands, so every
# question has to read correctly with "Furtun PVC", "Coliere" and "Силиконовые шланги"
# alike: Romanian takes the label after a preposition ("de %s", "pentru %s") where no
# definite article is needed, and Russian only where the accusative matches the nominative
# -- which it does for these, all being inanimate. The Russian size question drops the
# label rather than guess a genitive the data cannot give us; the heading above it already
# says which category this is.
CAT_QA = {
    'size': {
        'ro': ('Ce dimensiuni de %(label)s aveți în stoc?',
               'În stoc: %(prod)s, %(siz)s. %(range)s '
               'Dacă dimensiunea de care aveți nevoie nu apare în listă, întrebați-ne.'),
        'ru': ('Какие размеры есть в наличии?',
               'В наличии: %(prod)s, %(siz)s. %(range)s '
               'Если нужного размера нет в списке, спросите нас.'),
        'en': ('What sizes of %(label)s are in stock?',
               'In stock: %(prod)s, %(siz)s. %(range)s '
               'If the size you need is not listed, ask us.'),
    },
    'price': {
        'ro': ('De la cât pornesc prețurile pentru %(label)s?',
               'De la %(lo)s. Prețul final îl confirmăm când răspundem la cerere: comanda '
               'de pe acest site este o cerere de ofertă, nu o plată, și nu se plătește online.'),
        'ru': ('Какая цена на %(label)s?',
               'От %(lo)s. Окончательную цену подтверждаем при ответе на заявку: заказ на '
               'этом сайте — это запрос цены, а не оплата, и онлайн оплатить нельзя.'),
        'en': ('What is the price of %(label)s?',
               'From %(lo)s. We confirm the final price when we answer your request: an order '
               'on this site is a request for a quote, not a payment, and nothing is paid online.'),
    },
    'cut': {
        'ro': ('Tăiați la lungimea de care am nevoie?',
               'Da. Tăiem la dimensiunea cerută fără cost suplimentar — scrieți lungimea '
               'în cerere și o pregătim așa.'),
        'ru': ('Режете по нужной мне длине?',
               'Да. Режем по заданному размеру без доплаты — укажите длину в заявке, '
               'и мы подготовим её так.'),
        'en': ('Will you cut it to the length I need?',
               'Yes. We cut to the length you ask for at no extra cost — put the length in '
               'your request and we will prepare it that way.'),
    },
    'delivery': {
        'ro': ('Livrați %(label)s în toată Moldova?',
               'Da. Curier în Chișinău: %(ship)s, indiferent de mărimea comenzii. În regiuni '
               'prin poștă pentru colete sub 5 kg, tariful depinde de adresă. Pentru comenzi '
               'mari livrăm direct la obiect. Puteți și ridica personal — sunați înainte ca '
               'să pregătim comanda.'),
        'ru': ('Доставляете %(label)s по всей Молдове?',
               'Да. Курьер в Кишинёве: %(ship)s независимо от размера заказа. В регионы — '
               'почтой для посылок до 5 кг, тариф зависит от адреса. Для крупных заказов '
               'везём прямо на объект. Можно и забрать самому — позвоните заранее, '
               'чтобы мы подготовили заказ.'),
        'en': ('Do you deliver %(label)s across Moldova?',
               'Yes. Courier in Chisinau: %(ship)s whatever the order size. To the regions by '
               'post for parcels under 5 kg, with the rate depending on the address. Large '
               'orders go straight to site. You can also collect in person — call ahead so '
               'we have the order ready.'),
    },
}

# The size sentence, which is the only part that varies with what the category measures.
CAT_RANGE = {
    'dia': {'ro': 'Diametrul interior merge de la %(a)s la %(b)s mm, în %(k)s.',
            'ru': 'Внутренний диаметр — от %(a)s до %(b)s мм, %(k)s.',
            'en': 'Inner diameters run from %(a)s to %(b)s mm, across %(k)s.'},
    'dn': {'ro': 'Dimensiunile nominale merg de la DN%(a)s la DN%(b)s.',
           'ru': 'Номинальные размеры — от DN%(a)s до DN%(b)s.',
           'en': 'Nominal sizes run from DN%(a)s to DN%(b)s.'},
    'clamp': {'ro': 'Intervalul de strângere acoperit este de la %(a)s la %(b)s mm.',
              'ru': 'Диапазон зажима — от %(a)s до %(b)s мм.',
              'en': 'The clamping range covered is %(a)s to %(b)s mm.'},
}


def label_in_sentence(label):
    """The label mid-sentence. Lowercase the first letter, but not an acronym: "Furtun
    PVC" becomes "furtun PVC", and "ПВХ шланги" is left as it is."""
    if len(label) > 1 and label[1].isupper():
        return label
    return label[0].lower() + label[1:]


def cat_faq(lang, label, prods):
    """Four questions at most, and only the ones the data can answer."""
    f = cat_facts(prods)
    rng = ''
    for k in ('dia', 'dn', 'clamp'):
        if not f[k]:
            continue
        v = f[k]
        if k == 'dia':
            # With a single diameter there is no range to state and the plural would be
            # wrong, so say only the span.
            if v[2] < 2:
                rng = CAT_RANGE['dn'][lang] % {'a': v[0], 'b': v[1]} if False else ''
                rng = {'ro': 'Diametrul interior este de %s mm.' % v[0],
                       'ru': 'Внутренний диаметр — %s мм.' % v[0],
                       'en': 'The inner diameter is %s mm.' % v[0]}[lang]
            else:
                rng = CAT_RANGE['dia'][lang] % {'a': v[0], 'b': v[1],
                                                'k': count(lang, v[2], 'dia')}
        else:
            rng = CAT_RANGE[k][lang] % {'a': v[0], 'b': v[1]}
        break
    fill = {'label': label_in_sentence(label),
            'prod': count(lang, f['n'], 'product'),
            'siz': count(lang, f['sizes'], 'size'),
            'lo': money(f['lo'], lang), 'range': rng,
            # one source of truth with the Offer shipping details further up
            'ship': money(SHIPPING_CHISINAU['shippingRate']['value'], lang)}
    keys = ['size', 'price'] + (['cut'] if f['metre'] else []) + ['delivery']
    out = []
    for k in keys:
        q, a = CAT_QA[k][lang]
        out.append((q % fill, ' '.join((a % fill).split())))
    return out


def cat_faq_html(lang, label, prods):
    qa = cat_faq(lang, label, prods)
    return ('<section class="catfaq"><h2>%s</h2><div class="faq">%s</div></section>'
            % (e(t(lang, 'pg.faqH')),
               ''.join('<details><summary>%s</summary><p>%s</p></details>'
                       % (e(q), e(a)) for q, a in qa)))


def build_category(lang, key):
    px = PREFIX[lang]
    prods = [p for p in CAT['products'] if p['category'] == key]
    label = cat_label(lang, key)
    priced = [p['price_min'] for p in prods if p['price_min'] > 0]
    lo = min(priced) if priced else 0
    sizes = sum(len(p['variants']) for p in prods)
    # Romanian and Russian agree the noun with the number, so the counts are rendered
    # rather than interpolated: a one-product category used to read "1 produse".
    nprod, nsize = count(lang, len(prods)), count(lang, sizes, 'size')
    grp = CAT_OF.get(key, '')

    title = {
        'ro': '%s Chișinău — %s, de la %s | Stefsotra' % (label, nprod, money(lo, lang)),
        'ru': '%s Кишинёв — %s, от %s | Stefsotra' % (label, nprod, money(lo, lang)),
        'en': '%s in Chisinau — %s from %s | Stefsotra' % (label, nprod, money(lo, lang)),
    }[lang]
    desc = {
        'ro': '%s pe stoc la Stefsotra: %s, %s, preț de la %s. Livrare în %s '
              'și în toată Moldova, tăiere la dimensiune fără cost.'
              % (label, nprod, nsize, money(lo, lang), CITY[lang]),
        'ru': '%s в наличии в Stefsotra: %s, %s, цена от %s. Доставка по %s '
              'и всей Молдове, резка по размеру бесплатно.'
              % (label, nprod, nsize, money(lo, lang), CITY[lang]),
        'en': '%s in stock at Stefsotra: %s, %s, from %s. Delivery in %s and '
              'across Moldova, cut to size free of charge.'
              % (label, nprod, nsize, money(lo, lang), CITY[lang]),
    }[lang]

    siblings = [c['key'] for c in next(g for g in CAT['groups'] if g['key'] == grp)['categories']]
    related = ''.join(
        '<a class="chip%s" href="%s%s">%s</a>' % (' on' if k == key else '', px, cpath(lang, k),
                                                      e(cat_label(lang, k)))
        for k in siblings)

    body = ('<div class="pagehead"><div class="wrap">%s<h1>%s</h1><p class="lead">%s</p></div></div>'
            '<div class="wrap"><nav class="chips sibs">%s</nav>'
            '<p class="muted small">%s</p><div class="grid">%s</div>'
            '<p style="margin-top:26px"><a class="btn ghost" href="%s/catalog.html">%s</a></p>'
            '%s</div>'
            % (crumb_html(lang, [(t(lang, 'nav.home'), '/'),
                                 (group_label(lang, grp), gpath(lang, grp)), (label, '')]),
               e(label), e(desc.split('.')[0] + '.'), related,
               e(count(lang, len(prods))),
               ''.join(tile(lang, p) for p in prods), px, e(t(lang, 'cat.all')),
               cat_faq_html(lang, label, prods)))

    lst = {'@context': 'https://schema.org', '@type': 'ItemList',
           'name': label, 'numberOfItems': len(prods),
           # name(), not p['title']: the raw title is the English one from Shopify, so the
           # Romanian page was listing "Silicone Hoses for KAMAZ / MAZ" in its structured
           # data while the page itself said something else.
           'itemListElement': [{'@type': 'ListItem', 'position': i + 1,
                                'name': name(lang, p),
                                'url': SITE + PREFIX[lang] + ppath(lang, p)}
                               for i, p in enumerate(prods)]}
    crumb = crumbs_ld(lang, [(t(lang, 'nav.home'), '/'),
                             (group_label(lang, grp), gpath(lang, grp)),
                             (label, cpath(lang, key))])
    return page(lang, cpaths(key), title, desc, body,
                jsonld=[lst, crumb])


def build_group(lang, g):
    px = PREFIX[lang]
    prods = [p for p in CAT['products'] if p['group'] == g['key']]
    label = group_label(lang, g['key'])
    lo = min(p['price_min'] for p in prods)
    sizes = sum(len(p['variants']) for p in prods)
    priced = [p['price_min'] for p in prods if p['price_min'] > 0]
    lo = min(priced) if priced else 0
    nprod, nsize = count(lang, len(prods)), count(lang, sizes, 'size')
    title = {
        'ro': '%s Chișinău — %s, de la %s | Stefsotra',
        'ru': '%s Кишинёв — %s, от %s | Stefsotra',
        'en': '%s in Chisinau — %s from %s | Stefsotra',
    }[lang] % (label, nprod, money(lo, lang))
    desc = {
        'ro': '%s la Stefsotra Chișinău: %s în %s, preț de la %s. %s. '
              'Tăiem la dimensiune fără cost, livrare în Chișinău și în toată Moldova.',
        'ru': '%s в Stefsotra, Кишинёв: %s, %s, цена от %s. %s. '
              'Режем по размеру бесплатно, доставка по Кишинёву и всей Молдове.',
        'en': '%s at Stefsotra in Chisinau: %s in %s, from %s. %s. '
              'Cut to size free of charge, delivery in Chișinău and across Moldova.',
    }[lang] % (label, nprod, nsize, money(lo, lang),
               ', '.join(cat_label(lang, c['key']) for c in g['categories']))

    cards = ''.join(
        '<a class="gcard" href="%s%s">%s<span class="gcard-t">%s<i>%s</i></span></a>'
        % (px, cpath(lang, c['key']),
           photo(next((p['images'][0] for p in CAT['products']
                       if p['category'] == c['key'] and p['images']), ''), '', SZ_CARD)
           if any(p['images'] for p in CAT['products'] if p['category'] == c['key'])
           else '<span class="gcard-ph"></span>',
           e(cat_label(lang, c['key'])), e(count(lang, c['count'])))
        for c in g['categories'])

    # Every product in the group, not a sample of eight. Sixty-four couplings in one
    # undifferentiated wall would be worse than a sample, so they are laid out under
    # their category with a jump list at the top.
    sections = ''
    for c in g['categories']:
        in_cat = [p for p in prods if p['category'] == c['key']]
        if not in_cat:
            continue
        sections += ('<section class="home-sec" id="c-%s">'
                     '<div class="sec-head"><h2>%s</h2>'
                     '<a class="small" href="%s%s">%s →</a></div>'
                     '<p class="muted small">%s</p><div class="grid">%s</div></section>'
                     % (c['key'], e(cat_label(lang, c['key'])), px, cpath(lang, c['key']),
                        e(t(lang, 'nav.allIn', n=c['count'])),
                        e(count(lang, len(in_cat))),
                        ''.join(tile(lang, p) for p in in_cat)))

    jump = '<nav class="chips sibs">' + ''.join(
        '<a class="chip" href="#c-%s">%s <span>%d</span></a>' % (c['key'], e(cat_label(lang, c['key'])), c['count'])
        for c in g['categories'] if any(p['category'] == c['key'] for p in prods)) + '</nav>'

    # The group page is the one that answers "furtunuri Chișinău" -- the whole category,
    # not one kind of hose -- and it is what the competitors rank with. It had no prose
    # of its own and no ItemList; both were on the narrower category pages only.
    body = ('<div class="pagehead"><div class="wrap">%s<h1>%s</h1><p class="lead">%s</p></div></div>'
            '<div class="wrap">%s<p class="muted small">%s</p><div class="cards">%s</div>%s%s</div>'
            % (crumb_html(lang, [(t(lang, 'nav.home'), '/'), (label, '')]),
               e(label), e(desc), jump, e(count(lang, len(prods))), cards, sections,
               cat_faq_html(lang, label, prods)))
    lst = {'@context': 'https://schema.org', '@type': 'ItemList',
           'name': label, 'numberOfItems': len(prods),
           'itemListElement': [{'@type': 'ListItem', 'position': i + 1,
                                'name': name(lang, q),
                                'url': SITE + PREFIX[lang] + ppath(lang, q)}
                               for i, q in enumerate(prods)]}
    return page(lang, gpaths(g['key']), title, desc, body,
                jsonld=[lst, crumbs_ld(lang, [(t(lang, 'nav.home'), '/'),
                                              (label, gpath(lang, g['key']))])])


def build_product(lang, p):
    px = PREFIX[lang]
    label = cat_label(lang, p['category'])
    rng = range_label(p)
    price = (money(p['price_min'], lang, p['unit']) if p['price_min'] == p['price_max']
             else '%s %s – %s' % (t(lang, 'cat.from'), money(p['price_min'], lang, p['unit']),
                                 money(p['price_max'], lang, p['unit'])))

    nm = name(lang, p)
    title = '%s — %s | Stefsotra %s' % (nm, rng or label, GEO[lang])
    if len(title) > 68:
        title = '%s | Stefsotra %s' % (nm, GEO[lang])
    body_txt = strip_tags(summary(lang, p), 90)
    desc = {
        'ro': '%s. %s. Preț de la %s, %s pe stoc. %sLivrare în %s și în toată Moldova.',
        'ru': '%s. %s. Цена от %s, %s в наличии. %sДоставка по %s и всей Молдове.',
        'en': '%s. %s. From %s, %s in stock. %sDelivery in %s and across Moldova.',
    }[lang] % (nm, rng or label, money(p['price_min'], lang, p['unit']),
               count(lang, len(p['variants']), 'size'),
               body_txt + '. ' if body_txt else '', CITY[lang])

    imgs = p['images']
    # The photograph is the largest thing on the page and it is what the browser measures
    # as the LCP, so it is fetched at high priority rather than in queue order. The alt was
    # the English product title on all three languages; it is the page's own name for the
    # product now, which is both what a screen reader should read out and what Google Images
    # matches a Romanian or Russian query against.
    size_only = ' · '.join(x for x in (rng or '').split(' · ') if not x.endswith('×'))
    alt_txt = '%s — %s' % (nm, size_only) if size_only else nm
    gallery = (
        # The main photograph is the page's LCP. It is also swapped by static.js when a
        # thumbnail is pressed, and a <source> wins over the <img> it wraps -- so each
        # thumbnail carries its own srcset and the swap copies it across. Without that the
        # gallery would keep showing the first photograph's WebP whatever was pressed.
        '<div class="main"><picture><source id="mainSrc" type="image/webp" '
        'srcset="%s" sizes="%s"><img id="mainImg" src="%s" alt="%s" width="1200" '
        'height="1200" fetchpriority="high" decoding="async"></picture></div>'
        % (e(srcset_for(imgs[0])), e(SZ_MAIN), e(imgs[0]), e(alt_txt)) +
        ('<div class="thumbs">%s</div>' % ''.join(
            '<button type="button" data-i="%d" aria-pressed="%s" data-srcset="%s">%s</button>'
            % (i, 'true' if i == 0 else 'false', e(srcset_for(u)),
               photo(u, ('%s %d' % (nm, i + 1)) if i else alt_txt, SZ_THUMB))
            for i, u in enumerate(imgs))
         if len(imgs) > 1 else '')
    ) if imgs else ('<div class="main ph none">%s</div>'
                    % placeholder(lang, p).replace('<div class="ph none">', '').replace('</div>', ''))

    rows = []
    ids = [v['dims']['id_mm'] for v in p['variants'] if v['dims'].get('id_mm') is not None]
    if ids:
        rows.append((t(lang, 'cat.diameter'),
                     '%g mm' % min(ids) if min(ids) == max(ids) else '%g–%g mm' % (min(ids), max(ids))))
    rows.append((t(lang, 'prod.category'), label))
    for key, val in (('prod.material', mat_label(lang, p['attrs'].get('material'))),
                     ('prod.angle', '%s°' % p['attrs']['angle'] if p['attrs'].get('angle') else None),
                     ('prod.length', '%s mm' % p['attrs']['length_mm'] if p['attrs'].get('length_mm') else None),
                     ('prod.wall', '%s mm' % p['spec']['wall_mm'] if p['spec'].get('wall_mm') else None),
                     ('prod.temp', p['spec'].get('temperature')),
                     ('prod.pressure', p['spec'].get('max_pressure')),
                     ('prod.standards', ', '.join(p['spec']['standards']) if p['spec'].get('standards') else None)):
        if val:
            rows.append((t(lang, key), val))
    spec = '<table class="spec">%s</table>' % ''.join(
        '<tr><th>%s</th><td>%s</td></tr>' % (e(k), e(v)) for k, v in rows)

    one = len(p['variants']) == 1
    unnamed = one and p['variants'][0]['dims'].get('default')
    def vlabel(v):
        lbl = dim_label(v['dims'], lang)
        if lbl:
            return '%s — %s' % (lbl, money(v['price'], lang, p['unit']))
        return money(v['price'], lang, p['unit'])

    opts = ('' if one else '<option value="">%s</option>' % e(t(lang, 'prod.choose'))) + ''.join(
        '<option value="%d">%s</option>' % (i, e(vlabel(v)))
        for i, v in enumerate(p['variants']))

    # A plain list of every size, in the HTML. This is what makes "Ø38 mm silicone hose"
    # findable at all -- the sizes are the search terms, and inside a <select> alone they
    # carry much less weight.
    sizetable = '' if unnamed else '<details class="sizelist"%s><summary>%s (%d)</summary><ul>%s</ul></details>' % (
        ' open' if len(p['variants']) <= 12 else '',
        e(t(lang, 'prod.variants')), len(p['variants']),
        ''.join('<li><span>%s</span><b>%s</b>%s</li>'
                % (e(dim_label(v['dims'], lang)), e(money(v['price'], lang, p['unit'])),
                   ('<i>%s %s</i>' % (e(t(lang, 'prod.sku')), e(v['sku']))) if v.get('sku') else '')
                for v in p['variants']))

    goes_with = accessories_for(p)
    related = similar_for(p, exclude={x['handle'] for x in goes_with})

    body = (
        '<div class="wrap">' +
        crumb_html(lang, [(t(lang, 'nav.home'), '/'),
                          (group_label(lang, p['group']), gpath(lang, p['group'])),
                          (label, cpath(lang, p['category'])), (nm, '')]) +
        '<div class="pdp"><div class="gallery">%s</div><div>' % gallery +
        '<h1>%s</h1>%s<p class="price big">%s</p>%s'
        % (e(nm), ('<p class="altname small muted">%s</p>' % e(p['title'])) if nm != p['title'] else '',
           e(price),
           ('<p class="small muted perm">%s</p>' % e(t(lang, 'unit.perM'))) if p['unit'] == 'm' else '') +
        ('<div class="field" style="margin-top:20px"><label for="variant">%s</label>'
         '<select id="variant">%s</select></div>' % (e(t(lang, 'prod.variants')), opts)
         if not unnamed else
         '<select id="variant" hidden>%s</select>' % opts) +
        '<p class="muted small" id="selInfo" style="margin:-6px 0 12px"></p>' +
        # Hose is cut from a roll, so the thing a customer actually chooses is a length.
        # A slider with a number beside it: the slider is quick on a phone, the box is
        # exact, and the running total updates as either moves.
        ('<div class="lenpick"><label for="metres">%s</label>'
         '<div class="lenrow">'
         '<input type="range" id="metres" min="1" max="100" step="1" value="1">'
         '<div class="lennum"><input type="number" id="metresN" min="1" max="9999" step="1"'
         ' value="1" aria-label="%s">'
         '<span>m</span></div></div>'
         '<p class="chips lenquick">%s</p>'
         '<p class="small muted">%s</p></div>'
         % (e(t(lang, 'prod.metres')), e(t(lang, 'prod.metres')),
            ''.join('<button type="button" class="size-chip" data-m="%d">%d m</button>' % (m, m)
                    for m in (5, 10, 20, 50, 100)),
            e(t(lang, 'prod.cutNote'))) if p['unit'] == 'm' else '') +
        '<button class="btn" id="add" style="width:100%%" data-add>%s</button>'
        '<ul class="reassure">%s</ul>' % (
            e(t(lang, 'prod.choose')),
            ''.join('<li>%s</li>' % e(t(lang, k))
                    for k in ('prod.noPay', 'prod.cut'))) +
        '<h2 style="margin-top:26px">%s</h2>%s</div></div>' % (e(t(lang, 'prod.spec')), spec) +
        fitment_html(lang, p) +
        sizetable +
        ('<div class="desc"><h2>%s</h2><p class="summary">%s</p></div>'
         % (e(t(lang, 'prod.summary')), e(summary(lang, p)))) +
        # The manufacturer's own copy is long, and until it has been translated it is in
        # another language than the rest of the page. It stays in the HTML so search
        # engines still read it, but it is folded away behind a summary so the page
        # leads with the specification a customer came for.
        ('<details class="desc orig"%s><summary>%s</summary>%s%s</details>'
         # The prose inside is often not this page's language. Saying so lets a screen
         # reader switch voice instead of reading English with Romanian phonetics, and
         # stops the block arguing with the page's own lang attribute.
         % ((' lang="%s"' % body_lang(p)) if not p.get('body_' + lang)
            and body_lang(p) != lang else '',
            e(t(lang, 'prod.origDesc')),
            # Only a genuine mismatch is worth flagging: no translation AND the
            # source is in some other language than this page.
            ('<p class="small muted">%s</p>' % e(t(lang, 'prod.origNote')))
            if not p.get('body_' + lang) and body_lang(p) != lang else '',
            desc_html(lang, p)) if p['body_html'] else '') +
        review_block(lang, p) +
        ('<section style="margin-top:40px"><h2>%s</h2><div class="grid">%s</div></section>'
         % (e(t(lang, 'prod.goesWith')), ''.join(tile(lang, x) for x in goes_with))
         if goes_with else '') +
        ('<section style="margin-top:40px"><h2>%s</h2><div class="grid">%s</div></section>'
         % (e(t(lang, 'prod.related')), ''.join(tile(lang, x) for x in related)) if related else '') +
        '</div>')

    embed = ('<script>window.__PRODUCT=%s;</script>'
             % json.dumps({'handle': p['handle'], 'unit': p['unit'],
                           'variants': [{'title': v['title'], 'price': v['price'],
                                         'sku': v.get('sku', '')} for v in p['variants']],
                           'images': p['images']}, ensure_ascii=False, separators=(',', ':')))

    PAGE_IMAGES['p/%s' % p['handle']] = p['images'][:4]
    og_extra = (
        '<meta property="product:price:amount" content="%g">\n'
        '<meta property="product:price:currency" content="MDL">\n'
        '<meta property="product:availability" content="%s">\n'
        % (p['price_min'],
           'in stock' if any(v['available'] for v in p['variants']) else 'preorder')
    ) if p['price_min'] else ''
    # A preload for the photograph the page is about. The browser finds it in <head>
    # instead of waiting for the stylesheet and the gallery markup below it.
    if imgs:
        # It has to name the file the page will actually use. Once the gallery became a
        # <picture>, this was preloading the JPEG and then the browser fetched the WebP as
        # well: two downloads, and the LCP later than before the preload existed.
        # imagesrcset/imagesizes must match the <source> exactly or the same thing happens.
        ss = srcset_for(imgs[0])
        if ss:
            og_extra += ('<link rel="preload" as="image" type="image/webp" '
                         'imagesrcset="%s" imagesizes="%s" fetchpriority="high">\n'
                         % (e(ss), e(SZ_MAIN)))
        else:
            og_extra += ('<link rel="preload" as="image" href="%s" fetchpriority="high">\n'
                         % e(imgs[0]))

    return page(lang, ppaths(p), title, desc, body,
                image=SITE + '/assets/og/%s.png' % p['handle'],
                og_type='product', extra_meta=og_extra,
                jsonld=[product_ld(lang, p),
                        # Google prints the breadcrumb under the result, and the last crumb
                        # was the English product title on the Romanian and Russian pages.
                        crumbs_ld(lang, [(t(lang, 'nav.home'), '/'),
                                         (label, cpath(lang, p['category'])),
                                         (nm, ppath(lang, p))])],
                scripts=embed)


def fitment_html(lang, p):
    """"Fits" section: the make, every model it covers, and the OE cross-references."""
    fits = FITS.get(p['handle'])
    if not fits:
        return ''
    rows = ''.join(
        '<li><b>%s</b>%s</li>'
        % (e(mk), (' — ' + e(', '.join(d['models']))) if d['models'] else '')
        for mk, d in sorted(fits.items()))
    oe = sorted({o for d in fits.values() for o in d['oe']})
    return (
        '<section class="fitment"><h2>%s</h2><ul class="fitlist">%s</ul>'
        '<p class="small"><b>%s:</b> <span class="oelist">%s</span></p>'
        '<p class="small muted">%s <a href="%s/vehicle.html">%s →</a></p></section>'
        % (e(t(lang, 'prod.fits')), rows,
           e(t(lang, 'prod.fitsOe')), e(', '.join(oe)),
           e(t(lang, 'prod.fitsNote')), PREFIX[lang], e(t(lang, 'prod.fitsCta'))))


def fitment_ld(p):
    """schema.org Vehicle entries for the Product this part fits."""
    fits = FITS.get(p['handle'])
    if not fits:
        return None
    out = []
    for mk, d in sorted(fits.items()):
        for md in (d['models'] or [None]):
            v = {'@type': 'Vehicle', 'manufacturer': {'@type': 'Organization', 'name': mk},
                 'name': '%s %s' % (mk, md) if md else mk}
            if md:
                v['model'] = md
            out.append(v)
    return out


def google_review_cta(lang, compact=False):
    """The ask that actually moves the needle.

    The shop that owns the top of "furtun chisinau" does so from a Business Profile with
    thousands of reviews, not from its HTML -- that is the box Google puts above the
    organic results. Reviews there can only come from customers who were asked, so the ask
    goes where a satisfied customer already is: on the contact page, next to the on-site
    review form, and on the screen that confirms an order has been sent.

    Nothing renders until _contact.review_url holds the Business Profile's own
    "write a review" link. There is no default and no placeholder.
    """
    url = CONTACT.get('review_url')
    if not url:
        return ''
    if compact:
        return ('<p class="small"><a href="%s" target="_blank" rel="noopener">%s →</a></p>'
                % (e(url), e(t(lang, 'rev.googleH'))))
    return ('<div class="sidecard greview"><h3>%s</h3><p class="small">%s</p>'
            '<a class="btn ghost small-btn" href="%s" target="_blank" rel="noopener">%s</a></div>'
            % (e(t(lang, 'rev.googleH')), e(t(lang, 'rev.googleP')),
               e(url), e(t(lang, 'rev.googleCta'))))


def review_block(lang, p):
    rs = REVIEWS.get('products', {}).get(p['handle'], [])
    items = ''.join(
        '<article class="review"><span class="stars sm">%s</span><b>%s</b>'
        '<time class="small muted">%s</time><p>%s</p></article>'
        % (''.join('<i class="%s">★</i>' % ('on' if i <= r['rating'] else '') for i in range(1, 6)),
           e(r['name']), e(r.get('date', '')), e(r['text']))
        for r in rs)
    form = (
        '<details class="revform"><summary>%s</summary>'
        '<form name="product-review" method="POST" data-netlify="true" netlify-honeypot="company" id="rf">'
        '<input type="hidden" name="form-name" value="product-review">'
        '<input type="hidden" name="handle" value="%s">'
        '<p hidden><label>company <input name="company"></label></p>'
        '<div class="field"><label id="rlab">%s</label>'
        '<div class="starpick" role="group" aria-labelledby="rlab">%s'
        '<input type="hidden" name="rating" id="rval" value="5"></div></div>'
        '<div class="field"><label for="rname">%s</label>'
        '<input id="rname" name="name" type="text" required></div>'
        '<div class="field"><label for="rtext">%s</label>'
        '<textarea id="rtext" name="text" rows="4" required></textarea></div>'
        '<button class="btn" type="submit">%s</button></form>'
        '<p class="note ok" id="rok" hidden>%s</p></details>'
        % (e(t(lang, 'rev.write')), e(p['handle']), e(t(lang, 'rev.rating')),
           ''.join('<button type="button" data-r="%d" aria-label="%d">★</button>' % (i, i)
                   for i in range(1, 6)),
           e(t(lang, 'ct.name')), e(t(lang, 'rev.text')),
           e(t(lang, 'rev.submit')), e(t(lang, 'rev.pending'))))
    return ('<section id="reviews" class="reviews"><h2>%s</h2>%s%s%s</section>'
            % (e(t(lang, 'rev.h')),
               items or '<p class="muted">%s %s</p>' % (e(t(lang, 'rev.none')), e(t(lang, 'rev.first'))),
               form, google_review_cta(lang, compact=True)))


def build_content(lang, slug, url):
    d = PAGES[slug].get(lang) or PAGES[slug]['ro']
    px = PREFIX[lang]
    variants = sum(len(p['variants']) for p in CAT['products'])

    parts = []
    if d.get('lead'):
        parts.append('<p class="lead">%s</p>' % e(d['lead']))
    if d.get('stats'):
        parts.append('<div class="statrow">%s</div>' % ''.join(
            '<div class="stat"><b>%s</b><span>%s</span></div>' % (e(s['v']), e(s['l']))
            for s in d['stats']))
    parts += ['<p>%s</p>' % e(x) for x in d.get('body', [])]
    if d.get('cards'):
        if d.get('cardsTitle'):
            parts.append('<h2>%s</h2>' % e(d['cardsTitle']))
        parts.append('<div class="infocards">%s</div>' % ''.join(
            '<div class="infocard"><h3>%s</h3><p>%s</p></div>' % (e(x['t']), e(x['p']))
            for x in d['cards']))
    if d.get('steps'):
        if d.get('stepsTitle'):
            parts.append('<h2>%s</h2>' % e(d['stepsTitle']))
        parts.append('<ol class="flowsteps">%s</ol>' % ''.join(
            '<li><b></b><div><h3>%s</h3><p>%s</p></div></li>' % (e(x['t']), e(x['p']))
            for x in d['steps']))
    if d.get('list'):
        if d.get('listTitle'):
            parts.append('<h2>%s</h2>' % e(d['listTitle']))
        parts.append('<ul class="ticks">%s</ul>' % ''.join('<li>%s</li>' % e(x) for x in d['list']))
    if d.get('faq'):
        if d.get('faqTitle'):
            parts.append('<h2>%s</h2>' % e(d['faqTitle']))
        parts.append('<div class="faq">%s</div>' % ''.join(
            '<details><summary>%s</summary><p>%s</p></details>' % (e(x['q']), e(x['a']))
            for x in d['faq']))
    if d.get('cta'):
        parts.append('<p class="lead" style="margin-top:26px">%s <a href="%s/contact/">%s →</a></p>'
                     % (e(d['cta']), px, e(t(lang, 'nav.contact'))))

    others = [('/about/', 'nav.about'), ('/delivery/', 'nav.delivery'),
              ('/partners/', 'nav.partners'), ('/returns/', 'nav.returns'),
              ('/warranty/', 'nav.warranty'), ('/contact/', 'nav.contact')]
    side = (
        '<div class="sidecard"><h3>%s</h3><p class="small">%s</p>'
        '%s<a class="small" href="mailto:%s">%s</a>'
        '<button type="button" class="btn ghost small-btn" data-ai-open>%s ✦</button></div>'
        '<div class="sidecard"><h3>%s</h3><ul class="sidelinks">%s</ul></div>'
        % (e(t(lang, 'pg.help')), e(t(lang, 'pg.helpText')),
           phone_links('<a class="bigphone" href="tel:%s">%s</a>'),
           e(CONTACT['email']), e(CONTACT['email']),
           e(t(lang, 'nav.assistant')), e(t(lang, 'pg.more')),
           ''.join('<li><a href="%s%s">%s</a></li>' % (px, u, e(t(lang, k)))
                   for u, k in others if u != url)))

    body = (
        '<div class="pagehead"><div class="wrap">%s<h1>%s</h1></div></div>'
        '<div class="wrap pagebody"><article class="prose">%s</article>'
        '<aside class="pageside">%s</aside></div>'
        '<div class="wrap"><section class="home-sec ask"><div><h2>%s</h2>'
        '<p class="muted">%s</p></div><div class="ask-actions">%s'
        '<a class="btn" href="%s/catalog.html">%s</a></div></section></div>'
        % (crumb_html(lang, [(t(lang, 'nav.home'), '/'), (d['title'], '')]),
           e(d['title']), ''.join(parts), side,
           e(t(lang, 'pg.ctaH')), e(t(lang, 'pg.ctaP', n=nd(lang, CAT['count']), v=nd(lang, variants))),
           sales_phone(lang), px, e(t(lang, 'nav.catalog'))))

    title = '%s | Stefsotra %s' % (d['title'], GEO[lang])
    desc = strip_tags(d.get('lead', '') + ' ' + (d.get('body') or [''])[0], 158)
    ld = [org_ld(lang), crumbs_ld(lang, [(t(lang, 'nav.home'), '/'), (d['title'], url)])]
    if d.get('faq'):
        ld.append(faq_ld(d['faq']))
    return page(lang, url, title, desc, body, jsonld=ld, current=url)


def build_contact(lang):
    px = PREFIX[lang]
    c = CONTACT
    addr = ('<a href="%s" target="_blank" rel="noopener">%s</a>'
            '<span class="maplink"><a href="%s" target="_blank" rel="noopener">%s</a></span>'
            % (e(c['maps']), e(c['address']), e(c['maps']), e(t(lang, 'ct.openMap')))) \
           if c.get('address') else '<span class="muted">%s</span>' % e(t(lang, 'ct.noAddr'))

    facts = ''.join(
        '<div class="fact"><span class="small muted">%s</span><div>%s</div></div>' % (e(k), v)
        for k, v in [
            (t(lang, 'ct.phone'), phone_links('<a href="tel:%s">%s</a>', '<br>')),
            (t(lang, 'ct.email'), '<a href="mailto:%s">%s</a>' % (e(c['email']), e(c['email']))),
            (t(lang, 'ct.address'), addr),
        ] + ([(t(lang, 'ct.hours'), hours_html(lang))] if c.get('opening_hours')
             else [(t(lang, 'ct.hours'), e(c['hours']))] if c.get('hours') else []))

    flow = '<ol class="flowsteps">%s</ol>' % ''.join(
        '<li><b></b><div><h3>%s</h3></div></li>' % e(t(lang, k))
        for k in ('flow.1', 'flow.2', 'flow.3', 'flow.4'))

    form = (
        '<form name="contact" method="POST" data-netlify="true" netlify-honeypot="company" id="cf">'
        '<input type="hidden" name="form-name" value="contact">'
        '<p hidden><label>company <input name="company"></label></p><div class="row">'
        '<div class="field"><label for="name">%s</label><input id="name" name="name" type="text" required></div>'
        '<div class="field"><label for="phone">%s</label><input id="phone" name="phone" type="tel" required></div>'
        '</div><div class="field"><label for="email">%s</label>'
        '<input id="email" name="email" type="email"></div>'
        '<div class="field"><label for="message">%s</label>'
        '<textarea id="message" name="message" rows="5" required></textarea></div>'
        '<button class="btn" type="submit">%s</button></form>'
        '<p class="note ok" id="ok" hidden>%s</p>%s'
        % (e(t(lang, 'ct.name')), e(t(lang, 'cart.phone')), e(t(lang, 'ct.email')),
           e(t(lang, 'ct.msg')), e(t(lang, 'ct.send')), e(t(lang, 'ct.sent')),
           # Under the form, the same offer the order form makes: not everyone wants to
           # type their question into a box and wait.
           ('<p class="small muted" style="margin-top:10px">%s</p>'
            % t(lang, 'form.orCall',
                p='<a href="tel:%s">%s</a>' % (e(c['phone2_href']), e(c['phone2'])))
            ) if c.get('phone2') else ''))

    body = (
        '<div class="pagehead"><div class="wrap">%s<h1>%s</h1><p class="lead">%s</p></div></div>'
        '<div class="wrap"><div class="contact-grid">'
        '<div class="contact-facts">%s</div>'
        '<div class="contact-form"><h2>%s</h2><p class="note">%s</p>%s%s</div></div>'
        '<section class="home-sec"><h2>%s</h2>%s</section></div>'
        % (crumb_html(lang, [(t(lang, 'nav.home'), '/'), (t(lang, 'ct.h1'), '')]),
           e(t(lang, 'ct.h1')), e(t(lang, 'ct.lead')), facts,
           e(t(lang, 'ct.formH')), e(t(lang, 'ct.biz')), form, google_review_cta(lang),
           e(t(lang, 'flow.h')), flow))

    title = '%s — Stefsotra %s | %s' % (t(lang, 'ct.h1'), GEO[lang], CONTACT['phone'])
    desc = {'ro': 'Contactează Stefsotra: telefon %s, e-mail %s. Furnizor de furtunuri industriale '
                  'și cauciuc tehnic în Chișinău și în toată Moldova.',
            'ru': 'Свяжитесь с Stefsotra: телефон %s, эл. почта %s. Поставщик промышленных шлангов '
                  'и резинотехнических изделий в Кишинёве и по всей Молдове.',
            'en': 'Contact Stefsotra: phone %s, email %s. Supplier of industrial hoses and '
                  'technical rubber goods in Chișinău and across Moldova.'}[lang] \
           % (CONTACT['phone'], CONTACT['email'])
    return page(lang, '/contact/', title, desc, body,
                jsonld=[org_ld(lang), crumbs_ld(lang, [(t(lang, 'nav.home'), '/'),
                                                   (t(lang, 'ct.h1'), '/contact/')])],
                current='/contact/')


# ------------------------------------------------------------------ tool pages

# catalog / search / vehicle / cart are drawn in the browser, so they used to be copied
# byte for byte to /, /ru/ and /en/. That left twelve URLs carrying the same empty shell,
# every one of them lang="ro", with no canonical, no hreflang, no description and no
# header a crawler could read. Google had three identical addresses per tool and no
# instruction about which to keep. They are now built like every other page: one head per
# language, a self-referencing canonical, the hreflang set, and the real header and footer
# so the navigation is in the HTML rather than assembled by JavaScript after load.
TOOLS = {
    'catalog.html': {
        'current': '/catalog.html', 'index': True, 'h1': 'cat.h1',
        'seed': {'<h1 id="h1">&nbsp;</h1>': '<h1 id="h1">%(h1)s</h1>'},
        'title': {
            'ro': 'Catalog — %(prod)s tehnice din cauciuc | Stefsotra Chișinău',
            'ru': 'Каталог — %(prod)s из технической резины | Stefsotra Кишинёв',
            'en': 'Catalogue — %(prod)s in technical rubber | Stefsotra Chisinau',
        },
        'desc': {
            'ro': 'Filtrează după diametru, material, unghi și tip de cuplaj. %(prod)s în '
                  '%(siz)s, prețuri în lei. Livrare în Chișinău și în toată Moldova.',
            'ru': 'Фильтр по диаметру, материалу, углу и типу соединения. %(prod)s, '
                  '%(siz)s, цены в леях. Доставка по Кишинёву и всей Молдове.',
            'en': 'Filter by diameter, material, angle and coupling type. %(prod)s in '
                  '%(siz)s, priced in lei. Delivery in Chișinău and across Moldova.',
        }},
    'vehicle.html': {
        'current': '/vehicle.html', 'index': True, 'h1': 'veh.h1',
        'seed': {'<div class="wrap" id="root"></div>':
                 '<div class="wrap" id="root"><h1>%(h1)s</h1><p class="lead">%(lead)s</p></div>'},
        'title': {
            'ro': 'Caută piese după vehicul — furtunuri de silicon | Stefsotra',
            'ru': 'Подбор по автомобилю — силиконовые шланги | Stefsotra',
            'en': 'Find parts by vehicle — silicone hoses | Stefsotra',
        },
        'desc': {
            'ro': 'Alege marca, modelul și motorul și vezi furtunurile și piesele care se '
                  'potrivesc. Stoc în Chișinău, livrare în toată Moldova.',
            'ru': 'Выберите марку, модель и двигатель и посмотрите подходящие шланги и детали. '
                  'Склад в Кишинёве, доставка по всей Молдове.',
            'en': 'Pick the make, model and engine and see the hoses and parts that fit. '
                  'Stock in Chișinău, delivery across Moldova.',
        }},
    # A results page and a basket. Neither has content of its own, and an indexed search
    # page is the classic way to fill an index with near-duplicates, so both say noindex.
    # "follow" so the links on them still pass through.
    'search.html': {
        # The only page that needs assistant.js up front: its query parser lives there.
        'current': '', 'index': False, 'h1': 'srch.h1', 'ai': True,
        'seed': {'<div class="wrap jsfill" id="root"></div>':
                 '<div class="wrap jsfill" id="root"><h1>%(h1)s</h1><p class="lead">%(lead)s</p></div>'},
        'title': {'ro': 'Căutare | Stefsotra', 'ru': 'Поиск | Stefsotra',
                  'en': 'Search | Stefsotra'},
        'desc': {l: strip_tags(STR[l].get('srch.lead', '')) for l in LANGS}},
    'cart.html': {
        'current': '', 'index': False, 'h1': 'cart.h1',
        'seed': {'<h1 data-t="cart.h1">&nbsp;</h1>': '<h1 data-t="cart.h1">%(h1)s</h1>'},
        'title': {'ro': 'Cererea ta | Stefsotra', 'ru': 'Ваша заявка | Stefsotra',
                  'en': 'Your request | Stefsotra'},
        'desc': {l: strip_tags(STR[l].get('cart.note', '')) for l in LANGS}},
}



# app.js walks [data-t] and [data-t-ph] on load and writes the translated string in.
# Until it runs, the template ships "&nbsp;" -- so the catalogue's own field labels were
# blank in the HTML, and arrived a moment after first paint. Two costs: a crawler and a
# reader without JavaScript saw an unlabelled form, and the text landing late pushed the
# controls below it down the page, which is a layout shift on the main browse page.
#
# The build knows every one of these strings, so it writes them in. app.js then sets the
# same text on the same elements, so nothing on screen changes and nothing is duplicated.
# Keys carrying a {placeholder} are left alone: those need values only the page has.
_DT = re.compile(r'(<(\w+)\b[^>]*\bdata-t="([^"]+)"[^>]*>)&nbsp;(</\2>)')
_DTPH = re.compile(r'<input\b[^>]*\bdata-t-ph="([^"]+)"[^>]*>')


def fill_static_text(lang, markup):
    def text(m):
        v = STR[lang].get(m.group(3))
        if not v or '{' in v:
            return m.group(0)
        return m.group(1) + e(v) + m.group(4)

    def ph(m):
        v = STR[lang].get(m.group(1))
        if not v or '{' in v or 'placeholder=' in m.group(0):
            return m.group(0)
        return m.group(0)[:-1] + ' placeholder="%s">' % e(v)

    return _DTPH.sub(ph, _DT.sub(text, markup))


def build_tool(lang, filename):
    """One interactive tool page, wrapped in the same chrome as every other page."""
    spec = TOOLS[filename]
    path = '/' + filename
    variants = sum(len(p['variants']) for p in CAT['products'])
    fill = {'n': CAT['count'], 'v': variants,
            'prod': count(lang, CAT['count']), 'siz': count(lang, variants, 'size')}
    fmt = lambda x: x % fill if '%(' in x else x
    title = clamp(fmt(spec['title'][lang]), TITLE_MAX)
    desc = clamp(fmt(spec['desc'][lang]), DESC_MAX)
    body = open(os.path.join(ROOT, 'templates', filename), encoding='utf-8').read()
    # These two pages draw themselves, so what a crawler was served was an empty <h1> on
    # the catalogue and no <h1> at all on the vehicle finder. Both headings are seeded
    # into the HTML in the page's own language, in the element the page's JavaScript
    # rewrites a moment later with the same text -- so nothing on screen changes, and the
    # heading is there for whatever does not run the script.
    for marker, seed in spec.get('seed', {}).items():
        assert marker in body, (filename, marker)
        body = body.replace(marker, seed % {'h1': e(t(lang, spec['h1'])), 'lead': e(desc)}, 1)
    # The fragment is markup followed by the page's own script, and that script calls into
    # app.js the moment it runs, so app.js has to be emitted between the two rather than
    # after both. Split at the first <script and the footer goes in the gap as well.
    cut = body.find('<script')
    markup, inline = (body[:cut], body[cut:]) if cut >= 0 else (body, '')
    markup = fill_static_text(lang, markup)

    jsonld = [crumbs_ld(lang, [(t(lang, 'nav.home'), '/'), (title.split(' — ')[0].split(' | ')[0], path)])] \
        if spec['index'] else None
    doc = (head(lang, title, desc, path, None, jsonld, noindex=not spec['index']) +
           skip_link(lang) + preview_banner() + announce_html(lang) +
           header_html(lang, spec['current']).replace('{PATH}', path) +
           markup +
           footer_html(lang, path).replace('{PATH}', path) +
           contact_js() + gslug_js(lang) + pslug_js(lang) +
           '<script src="%s"></script>' % asset_url('js/app.js') +
           ('<script src="%s"></script>' % asset_url('js/assistant.js')
            if spec.get('ai') else '') +
           '\n' + inline +
           '\n</body>\n</html>\n')
    out = os.path.join(ROOT, PREFIX[lang].lstrip('/'), filename)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        f.write(doc)
    url = SITE + PREFIX[lang] + path
    PAGE_HASH[url] = hashlib.sha1(doc.encode('utf-8')).hexdigest()
    return url


SYNONYMS = {}
_syn = os.path.join(DATA, 'search_synonyms.json')
if os.path.exists(_syn):
    with open(_syn, encoding='utf-8') as f:
        SYNONYMS = json.load(f)


def fold(s):
    """Lowercase and strip the accents a buyer leaves off the keyboard.

    Half the Romanian titles in the catalogue carry diacritics -- "Reducție",
    "Garnitură", "Plăci" -- and almost nobody types them. Before this, "reductie"
    matched none of the fifteen reducers and "garnitura" none of the six gaskets. The
    Cyrillic fold is only the one pair Russian itself treats as optional.
    """
    s = s.lower().replace('\u0219', 's').replace('\u021b', 't').replace('\u0451', '\u0435')
    s = unicodedata.normalize('NFD', s)
    return ''.join(c for c in s if unicodedata.category(c) != 'Mn')


def _by_handle(h):
    return next((x for x in CAT['products'] if x['handle'] == h), None)


# The part a customer forgets. Every coupling family is sold with its own gasket, and a
# hose is useless without something to clamp it -- but they live in different categories,
# so "similar products" could never show them. Keyed on the canonical English handles,
# which are stable; the tags are not (camlock-gasket carries no `gasket` tag at all).
GASKETS = {'camlock': 'camlock-gasket', 'storz': 'storz-gasket',
           'guillemin': 'guillemin-gasket', 'bauer': 'bauer-gasket',
           'tw-coupling': 'tw-coupling-gasket'}
UNIVERSAL_GASKET = 'universal-gasket'
HOSE_EXTRAS = ['hose-clamps', 'heavy-duty-clamp', 'hose-head']


def check_accessory_handles():
    """Fail the build if a pairing points at a product that is gone.

    Silently dropping the section would be worse: nobody would notice the shop had
    stopped offering the gasket with the coupling.
    """
    want = set(GASKETS.values()) | {UNIVERSAL_GASKET} | set(HOSE_EXTRAS)
    missing = sorted(w for w in want if not _by_handle(w))
    if missing:
        raise SystemExit('build_static.py: accessory handle(s) not in the catalogue: '
                         + ', '.join(missing))


def accessories_for(p):
    """What genuinely goes with this product, across category boundaries."""
    h, cat, out = p['handle'], p['category'], []
    is_gasket = h in set(GASKETS.values()) or h == UNIVERSAL_GASKET

    if is_gasket:
        # Looking at a gasket: show what it seals, not more gaskets.
        out = [x for x in CAT['products']
               if x['category'] == cat and x['handle'] != h][:4]
    elif p['group'] == 'couplings':
        for cand in (GASKETS.get(cat), UNIVERSAL_GASKET):
            x = _by_handle(cand) if cand else None
            if x and x['handle'] != h and x not in out:
                out.append(x)
    elif p['group'] == 'hoses':
        for cand in HOSE_EXTRAS:
            x = _by_handle(cand)
            if x and x['handle'] != h and x not in out:
                out.append(x)
    return out[:4]


def similar_for(p, exclude=()):
    """Neighbours inside the category, starting from this product and wrapping round.

    Taking the first five in catalogue order showed the same five on all nineteen
    Camlock pages, which is five internal links the whole category shares and nothing a
    customer had not already seen.
    """
    peers = [x for x in CAT['products'] if x['category'] == p['category']]
    i = next((n for n, x in enumerate(peers) if x['handle'] == p['handle']), 0)
    rotated = peers[i + 1:] + peers[:i]

    # Top up from the group where the category is thin. Clamps are a category of two, so
    # that page offered a single neighbour, and shaft seals -- the only product in their
    # category -- were linked to by nothing on the whole site.
    if len(rotated) < 5:
        have = {x['handle'] for x in rotated} | {p['handle']}
        rotated += [x for x in CAT['products']
                    if x['group'] == p['group'] and x['handle'] not in have]

    seen, out = set(), []
    for x in rotated:
        if x['handle'] in exclude or x['handle'] in seen or x['handle'] == p['handle']:
            continue
        seen.add(x['handle'])
        out.append(x)
        if len(out) == 5:
            break
    return out


def search_key(p):
    """Everything one product can be searched by, folded and de-duplicated.

    Built here rather than in the browser so the fold runs once per product per build
    instead of once per keystroke, and so Romanian, Russian and English all reach the
    same product: a Chisinau buyer switching languages mid-sentence is the normal case,
    not the exception. The browser only has to fold the query.
    """
    parts = [p.get('title') or '']
    for lang in LANGS:
        parts.append(p.get('title_' + lang) or '')
    cat, grp = p.get('category') or '', p.get('group') or ''
    parts += [cat, grp]
    # Category labels, but not group labels. A group label is too broad to search by:
    # "Coliere si etansari" made every rubber cord a hit for "colier". Every generic
    # word worth having out of those labels is in the grp synonyms instead.
    for lang in LANGS:
        if cat:
            parts.append(t(lang, 'cat.' + cat))
    parts += p.get('tags') or []
    parts.append(SYNONYMS.get('cat', {}).get(cat, ''))
    parts.append(SYNONYMS.get('grp', {}).get(grp, ''))
    parts.append(SYNONYMS.get('handle', {}).get(p.get('handle') or '', ''))
    attrs = p.get('attrs') or {}
    # The angle too: the catalogue page has no angle parser, it just matches words, so
    # without this "furtun silicon 38 mm 90 grade" found the elbows on the search page
    # and nothing at all on the catalogue.
    for k in ('material', 'thread', 'type', 'angle'):
        if attrs.get(k):
            parts.append(str(attrs[k]))
    for v in p.get('variants') or []:
        parts += [v.get('title') or '', v.get('sku') or '']
        for k in ('material', 'thread'):
            if (v.get('dims') or {}).get(k):
                parts.append(str(v['dims'][k]))
    seen, words = set(), []
    for w in fold(' '.join(parts)).split():
        w = w.strip('.,;:()[]{}"\'\u00b7\u2013\u2014')
        if w and w not in seen:
            seen.add(w)
            words.append(w)
    return ' '.join(words)


def write_browser_catalogue():
    """The catalogue as the browser needs it, without the prose.

    data/products.json is the build's source of truth and carries every description in
    up to four languages -- 350 KB of the 595 KB. The browser never shows any of it: the
    product pages are pre-rendered with their description already in the HTML, and the
    only client-side reader was S.body(), which nothing ever called. But the catalogue,
    search, basket and vehicle pages all fetch the file to filter and price products, so
    every one of those visits was pulling the prose down for nothing -- and translating
    the descriptions made it 2.4x worse, from 436 KB to 595 KB.

    So the pages fetch this instead. Dropped: the four body fields and img_sig, which is
    build tooling. Everything the client reads is kept, including the per-language titles,
    which it looks up dynamically as title_<lang>.
    """
    drop = ('body_html', 'body_ro', 'body_ru', 'body_en', 'img_sig')
    slim = dict(CAT)
    out = []
    for p in CAT['products']:
        q = {k: v for k, v in p.items() if k not in drop}
        # The catalogue, search, vehicle and basket pages draw their own tiles in
        # JavaScript, so the server-side <picture> never reaches them. Carrying the first
        # photograph's srcset here lets S.tile() emit the same thing without fetching the
        # whole image manifest: the catalogue page was still pulling 1.2 MB of full-size
        # JPEGs while every pre-rendered page had dropped to a tenth of that.
        ss = srcset_for(p['images'][0]) if p.get('images') else ''
        if ss:
            q['img_srcset'] = ss
        # Precomputed search key -- see search_key(). The browser folds the query and
        # looks in here, so a word in any of the three languages, a category name, a
        # trade synonym or an SKU all find the product.
        q['k'] = search_key(p)
        out.append(q)
    slim['products'] = out
    # A synonym on a handle that no longer exists is dead weight nobody would notice,
    # and a renamed handle silently loses its trade vocabulary. Fail instead.
    known = {p['handle'] for p in CAT['products']}
    stale = sorted(set(SYNONYMS.get('handle', {})) - known)
    if stale:
        raise SystemExit('data/search_synonyms.json: handle(s) not in the catalogue: '
                         + ', '.join(stale))
    out = os.path.join(DATA, 'catalogue.json')
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(slim, f, ensure_ascii=False, separators=(',', ':'))
    return os.path.getsize(out)


def prune_build_assets(keep):
    """Drop fingerprinted files this build did not produce.

    Every change to app.js leaves the previous hash behind, so without this the directory
    grows by a copy of the whole front end on each edit. The deploy is atomic -- the new
    HTML and the new assets go live together -- and the HTML is not cached long, so there
    is no window where a served page still asks for a name that has just gone.
    """
    out_dir = os.path.join(ROOT, 'assets', 'build')
    if not os.path.isdir(out_dir):
        return 0
    wanted = {os.path.basename(u) for u in keep}
    gone = 0
    for name in os.listdir(out_dir):
        if name not in wanted:
            os.remove(os.path.join(out_dir, name))
            gone += 1
    return gone


def write_indexnow_key():
    """Publish /<key>.txt so Bing and Yandex will accept an IndexNow submission.

    The engines fetch this file and compare its contents with the key in the payload;
    without it every submission is refused with 403. Nothing is written until a key
    exists -- see scripts/indexnow.py --new-key.
    """
    path = os.path.join(DATA, 'indexnow.json')
    if not os.path.exists(path):
        return None
    with open(path, encoding='utf-8') as f:
        key = (json.load(f).get('key') or '').strip()
    if not key:
        return None
    with open(os.path.join(ROOT, key + '.txt'), 'w', encoding='utf-8') as f:
        f.write(key + '\n')
    return key


def build_404():
    """One 404 page that speaks whichever language the address was in.

    Vercel serves a single /404.html for every unmatched path, and this was built in
    Romanian only -- so a Russian visitor following a dead link was told "Pagina nu
    există" in a language they may not read. The page is still Romanian in the HTML, so
    it is right without JavaScript and for the crawler, and the three translations travel
    with it: the prefix of the address that missed says which to show, and that is known
    before anything is fetched.
    """
    lang = 'ro'
    alt = {l: {'h': t(l, 'nf.h'), 'p': t(l, 'nf.p'), 'cta': t(l, 'nf.cta'),
               'href': PREFIX[l] + '/catalog.html'} for l in LANGS}
    body = ('<div class="wrap" style="padding:60px 20px;text-align:center">'
            '<h1 id="nfH">%s</h1><p class="lead" id="nfP" style="margin:0 auto 22px">%s</p>'
            '<a class="btn" id="nfCta" href="/catalog.html">%s</a></div>'
            '<script>(function(){var A=%s;'
            'var m=location.pathname.match(/^\\/(ru|en)(\\/|$)/);var l=m?m[1]:"ro";'
            'if(l==="ro")return;var a=A[l];if(!a)return;'
            'document.documentElement.lang=l;'
            'document.getElementById("nfH").textContent=a.h;'
            'document.title=a.h+" | Stefsotra";'
            'document.getElementById("nfP").textContent=a.p;'
            'var c=document.getElementById("nfCta");c.textContent=a.cta;c.href=a.href;'
            '})();</script>'
            % (e(t(lang, 'nf.h')), e(t(lang, 'nf.p')), e(t(lang, 'nf.cta')),
               json.dumps(alt, ensure_ascii=False, separators=(',', ':'))))
    doc = (head(lang, t(lang, 'nf.h') + ' | Stefsotra', t(lang, 'nf.p'), '/404.html', noindex=True) +
           skip_link(lang) + announce_html(lang) +
           header_html(lang).replace('{PATH}', '/') + '<main id="main">' + body + '</main>' +
           footer_html(lang, '/').replace('{PATH}', '/') +
           contact_js() +
           '<script src="%s"></script>' % asset_url('js/app.js') +
           '<script src="%s"></script></body></html>' % asset_url('js/static.js'))
    with open(os.path.join(ROOT, '404.html'), 'w', encoding='utf-8') as f:
        f.write(doc)


# ---------------------------------------------------------------- main

def write_vercel_json(rules):
    """The config the site is actually served from.

    trailingSlash matters more than it looks. Every canonical, hreflang and sitemap entry
    this build writes ends in a slash, and Vercel's default is to strip it -- which would
    point all 483 canonicals at addresses that redirect. Setting it true makes the server
    agree with what the HTML claims. cleanUrls stays off for the same reason: the four
    tool pages are canonicalised as /catalog.html, not /catalog.

    Headers here replace the ones in netlify.toml, which Vercel never reads, so the build
    inputs under /templates, /scripts, /data and /i18n have been crawlable all along.
    """
    # No host rule here. The apex already 308s to www at the platform, which is why SITE
    # names www; a www-to-apex rule would fight it and loop.
    redirects = []
    for line in rules:
        src, dst, _ = line.split()
        redirects.append({'source': src, 'destination': dst, 'statusCode': 301})

    def hdr(source, **kv):
        return {'source': source,
                'headers': [{'key': k.replace('_', '-'), 'value': v} for k, v in kv.items()]}

    cfg = {
        '$schema': 'https://openapi.vercel.sh/vercel.json',
        'trailingSlash': True,
        'cleanUrls': False,
        # The assistant reads the catalogue index off disk at runtime. Vercel bundles only
        # what a function requires, and this is opened with fs, so it has to be named.
        'functions': {'api/assistant.js': {'includeFiles': 'data/index.txt'}},
        'redirects': redirects,
        'headers': [
            hdr('/templates/(.*)', X_Robots_Tag='noindex, nofollow'),
            hdr('/scripts/(.*)', X_Robots_Tag='noindex, nofollow'),
            hdr('/i18n/(.*)', X_Robots_Tag='noindex',
                Cache_Control='public, max-age=3600'),
            hdr('/data/(.*)', X_Robots_Tag='noindex',
                Cache_Control='public, max-age=3600'),
            # A fingerprinted name means exactly one file for ever, so it can be
            # held for a year. Listed before the general rule, which stays at a day
            # for the photographs, whose names are not content-addressed.
            hdr('/assets/build/(.*)',
                Cache_Control='public, max-age=31536000, immutable'),
            hdr('/assets/(.*)', Cache_Control='public, max-age=86400'),
            # One rule for everything, rather than two that both match /(.*).
            # No Content-Security-Policy: the pages carry inline scripts (the contact
            # block, the slug maps, each tool page's own script), and a policy strict
            # enough to be worth having needs per-page hashes -- a bigger change than it
            # looks, and one that breaks the site if it is got wrong.
            hdr('/(.*)', X_Content_Type_Options='nosniff',
                Referrer_Policy='strict-origin-when-cross-origin',
                Strict_Transport_Security='max-age=63072000; includeSubDomains; preload',
                X_Frame_Options='SAMEORIGIN',
                Permissions_Policy='camera=(), microphone=(), geolocation=(), payment=()'),
        ],
    }
    # Vercel caps vercel.json at 1024 redirects. Fail loudly rather than deploy a file
    # the platform will reject or silently truncate.
    assert len(redirects) <= 1024, 'too many redirects for vercel.json: %d' % len(redirects)
    with open(os.path.join(ROOT, 'vercel.json'), 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write('\n')


def main():
    # Check the cross-category pairings before anything is written, so a renamed or
    # withdrawn accessory stops the build rather than quietly emptying the section.
    check_accessory_handles()

    # Wipe previously generated trees so a removed product cannot linger as a live URL.
    for d in ('p', 'c', 'g', 'ru', 'en', 'about', 'delivery', 'partners', 'returns',
              'warranty', 'contact'):
        shutil.rmtree(os.path.join(ROOT, d), ignore_errors=True)
    for f in TOOLS:
        try:
            os.remove(os.path.join(ROOT, f))
        except FileNotFoundError:
            pass

    urls = []
    for lang in LANGS:
        urls.append((build_home(lang), lang, '/'))
        for g in CAT['groups']:
            urls.append((build_group(lang, g), lang, 'g/%s' % g['key']))
            for c in g['categories']:
                urls.append((build_category(lang, c['key']), lang,
                             'c/%s' % c['key']))
        for p in CAT['products']:
            urls.append((build_product(lang, p), lang, 'p/%s' % p['handle']))
        for slug, url in (('about', '/about/'), ('delivery', '/delivery/'),
                          ('partners', '/partners/'), ('returns', '/returns/'),
                          ('warranty', '/warranty/')):
            urls.append((build_content(lang, slug, url), lang, url))
        urls.append((build_contact(lang), lang, '/contact/'))
    build_404()

    # The interactive tools live at one address per language. They are built, not copied:
    # see TOOLS above for why. Only the two with content of their own go in the sitemap.
    tool_urls = []
    for lang in LANGS:
        for tool in TOOLS:
            loc = build_tool(lang, tool)
            if TOOLS[tool]['index']:
                tool_urls.append((loc, lang, '/' + tool))

    # sitemap, with the hreflang set repeated on every entry as Google requires
    by_path = {}
    for loc, lang, path in urls + tool_urls:
        by_path.setdefault(path, {})[lang] = loc
    # lastmod: today only for the pages whose HTML actually changed since the last build.
    # A missing or unreadable store means a first build -- everything is dated today, which
    # is true, because everything was just written.
    store_path = os.path.join(DATA, 'lastmod.json')
    try:
        store = json.load(open(store_path, encoding='utf-8'))
    except (OSError, ValueError):
        store = {}
    today = datetime.date.today().isoformat()
    fresh = {}
    for url, h in PAGE_HASH.items():
        prev = store.get(url)
        fresh[url] = {'h': h, 'd': prev['d'] if prev and prev.get('h') == h else today}
    with open(store_path, 'w', encoding='utf-8') as f:
        json.dump(fresh, f, ensure_ascii=False, indent=0, sort_keys=True)

    entries = []
    for path, locs in by_path.items():
        # The three languages no longer share a category or group path, so those group by
        # a language-neutral key ("c/silicone-hose") instead. Everything else still groups
        # by its path, which is the same in all three.
        prio = ('1.0' if path == '/' else
                '0.9' if path.startswith('c/') else
                '0.8' if path.startswith('p/') else
                '0.7' if path.startswith('g/') else
                '0.6' if path.endswith('.html') else '0.7')
        # Product photographs are a real share of the traffic for parts like these: someone
        # searches an image of a Camlock type and lands on the page that sells it. Naming
        # them here means Google Images does not have to render the page to find them, and
        # that the ones sitting behind the gallery are seen at all.
        # Absolute: the sitemaps protocol has no base to resolve a path against, so a
        # relative <image:loc> is simply invalid and the entry is discarded. All 684 of
        # them were relative, which meant the image sitemap had never done anything.
        imgs = ''.join('<image:image><image:loc>%s</image:loc></image:image>'
                       % e(u if u.startswith('http') else SITE + u)
                       for u in PAGE_IMAGES.get(path, []))
        for lang, loc in locs.items():
            alts = ''.join('<xhtml:link rel="alternate" hreflang="%s" href="%s"/>' % (l, u)
                           for l, u in locs.items())
            alts += '<xhtml:link rel="alternate" hreflang="x-default" href="%s"/>' % locs['ro']
            entries.append('<url><loc>%s</loc>%s<lastmod>%s</lastmod>%s'
                           '<changefreq>weekly</changefreq><priority>%s</priority></url>'
                           % (loc, alts, fresh[loc]['d'], imgs, prio))

    # The slug assignments, so the next build reuses them rather than inventing new URLs.
    with open(SLUG_PATH, 'w', encoding='utf-8') as f:
        json.dump(SLUGS, f, ensure_ascii=False, indent=1, sort_keys=True)

    # Every address the site ever published, pointed at the one it uses now. The old
    # key-based URLs (/c/silicone-hose/) are indexed and linked; without these they would
    # 404 the moment this deploys. A rule whose source equals its target is skipped --
    # English slugs often match the key exactly, and a redirect to itself is a loop.
    #
    # These are emitted twice, from this one list: vercel.json, which is what actually
    # serves the site, and _redirects, which is the portable form Netlify and Cloudflare
    # Pages both read. netlify.toml is not read by anything today -- see the README.
    rules = []
    # The addresses the old Shopify storefront used. They are still linked and bookmarked,
    # and have been 404ing since the move, because the file that held them was never read
    # by the host the site actually runs on.
    for src, dst in (('/product.html', '/catalog.html'),
                     ('/about.html', '/about/'), ('/contact.html', '/contact/'),
                     ('/delivery.html', '/delivery/'), ('/partners.html', '/partners/'),
                     ('/returns.html', '/returns/'), ('/warranty.html', '/warranty/'),
                     ('/pages/about-us', '/about/'), ('/pages/delivery', '/delivery/'),
                     ('/pages/contact', '/contact/'), ('/pages/partners', '/partners/'),
                     ('/pages/return-policy', '/returns/'),
                     ('/pages/warranty-plicy', '/warranty/')):
        rules.append('%s %s 301' % (src, dst))
    # The Cyrillic addresses those five products were published under, sent straight to
    # where each one lives now -- one hop, not a chain through the transliterated handle.
    for handle, old_handle in sorted(RETIRED_HANDLES.items()):
        prod = BY_HANDLE.get(handle)
        if not prod:
            continue
        for lang in LANGS:
            src = '%s/p/%s/' % (PREFIX[lang], old_handle)
            dst = PREFIX[lang] + ppath(lang, prod)
            rules.append('%s %s 301' % (src, dst))
            # Vercel matches the raw request path, so a source written in literal Cyrillic
            # never fires: the browser sends %D0%BA%D0%B0%D0%BF... Both forms are listed.
            enc = '%s/p/%s/' % (PREFIX[lang], urllib.parse.quote(old_handle))
            if enc != src:
                rules.append('%s %s 301' % (enc, dst))

    # /products/<shopify handle> went to /p/<handle>/, which is no longer an address.
    # Written out per product so it lands on the final URL in one hop instead of two.
    for prod in CAT['products']:
        rules.append('/products/%s %s 301' % (prod['handle'], ppath('ro', prod)))
    for rec_key, rec in sorted(SLUGS.items()):
        kind, key = rec_key.split('/', 1)
        olds = {key} | {v for v in rec.get('was', {}).get('__all__', [])}
        for lang in LANGS:
            new_path = '%s/%s/%s/' % (PREFIX[lang], kind, rec['now'][lang])
            for old_slug in sorted(olds | set(rec.get('was', {}).get(lang, []))):
                src = '%s/%s/%s/' % (PREFIX[lang], kind, old_slug)
                if src != new_path:
                    rules.append('%s %s 301' % (src, new_path))
    with open(os.path.join(ROOT, '_redirects'), 'w', encoding='utf-8') as f:
        f.write('# Generated by scripts/build_static.py -- do not edit.\n'
                '# Portable form, read by Netlify and Cloudflare Pages. The site runs on\n'
                '# Vercel, which reads vercel.json instead; both come from one list.\n'
                + '\n'.join(rules) + '\n')
    write_vercel_json(rules)
    print('%d redirect rules' % len(rules))

    with open(os.path.join(ROOT, 'sitemap.xml'), 'w', encoding='utf-8') as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
                'xmlns:xhtml="http://www.w3.org/1999/xhtml" '
                'xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">\n' +
                '\n'.join(entries) + '\n</urlset>\n')

    # Disallow and noindex do not combine: a page a crawler is forbidden to fetch is a
    # page whose noindex tag it never reads, so it can stay in the index as a bare URL.
    # /search.html and /cart.html carry noindex in the HTML and are therefore left
    # crawlable here on purpose, so the tag is actually seen and obeyed.
    #
    # The filtered views of the catalogue (/catalog.html?cat=...) are the one place the
    # site can generate unbounded near-duplicate URLs. They are not blocked either --
    # every one of them carries a canonical pointing back at /catalog.html, and a blocked
    # URL is a canonical Google never gets to read. Yandex is named separately because it
    # is a large share of Russian-language search in Moldova and it does read Clean-param,
    # which folds those query strings onto one address at the crawler instead.
    with open(os.path.join(ROOT, 'robots.txt'), 'w', encoding='utf-8') as f:
        f.write('User-agent: *\n'
                'Allow: /\n\n'
                'User-agent: Yandex\n'
                'Allow: /\n'
                'Clean-param: q&cat&group&sort&dia&clamp&angle&material&type\n\n'
                'Sitemap: %s/sitemap.xml\n' % SITE)

    dropped = prune_build_assets(list(ASSET_URLS.values()) + list(i18n_urls().values()))
    if dropped:
        print('pruned %d stale fingerprinted asset(s)' % dropped)

    slim = write_browser_catalogue()
    full = os.path.getsize(os.path.join(DATA, 'products.json'))
    print('browser catalogue %d KB (from %d KB of source)' % (slim // 1024, full // 1024))

    key = write_indexnow_key()
    if key:
        print('IndexNow key published at /%s.txt' % key)

    print('%d pages, %d URLs in the sitemap' % (len(urls), len(entries)))
    print('  %d products x %d languages' % (CAT['count'], len(LANGS)))
    print('  %d categories, %d groups' % (sum(len(g['categories']) for g in CAT['groups']),
                                          len(CAT['groups'])))


if __name__ == '__main__':
    main()
