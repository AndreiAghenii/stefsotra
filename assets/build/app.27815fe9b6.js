/* Shared core: data loading, i18n, cart, formatting, header.
   No framework and no build step -- this has to stay editable by someone who is not
   a developer. Everything hangs off window.S. */
(function () {
  'use strict';

  var LANGS = ['ro', 'ru', 'en'];
  var LS_LANG = 'stefsotra.lang';
  var LS_CART = 'stefsotra.cart';

  var S = window.S = {
    lang: 'ro',
    t: {},
    catalogue: null,
    vehicles: null,
    fitment: null,
    pages: null
  };

  /* ------------------------------------------------------------------ i18n */

  // Language is decided by the URL: / is Romanian, /ru/ and /en/ are the others. Each
  // language therefore has its own indexable address, which is what lets Google serve
  // the Russian page to a Russian searcher instead of treating it as a duplicate.
  // localStorage only carries the preference across to the interactive pages, which
  // live at a single URL.
  //
  // Romanian is the default for everyone. The browser language is deliberately not
  // consulted: this is a Moldovan shop, and a visitor arriving with an English browser
  // should still land on the state language until they choose otherwise.
  S.detectLang = function () {
    var m = location.pathname.match(/^\/(ru|en)(\/|$)/);
    if (m) return m[1];
    var saved = localStorage.getItem(LS_LANG);
    return (saved && LANGS.indexOf(saved) >= 0) ? saved : 'ro';
  };

  // The same page in another language: strip any prefix, then add the new one.
  S.langUrl = function (lang) {
    // A pre-rendered page's address in another language cannot be derived from this
    // one's: the slug is the page's own name, so /c/coliere/ is /ru/c/хомуты/, not
    // /ru/c/coliere/. The header already carries the real address for each language,
    // written by the build; read it rather than guess. The JS-rendered tool pages have
    // no per-language slug, so swapping the prefix is still right for them.
    var a = document.querySelector('header.site .langs [data-lang="' + lang + '"]');
    var href = a && a.getAttribute('href');
    if (href) return href + location.search;
    var p = location.pathname.replace(/^\/(ru|en)(?=\/|$)/, '') || '/';
    return (lang === 'ro' ? '' : '/' + lang) + p + location.search;
  };

  // Group addresses are the group's own name in the page's language now, so a key is no
  // longer a path. build_static.py inlines the map for whichever language this page is.
  S.productUrl = function (handle) {
    var m = window.__PSLUG || {};
    return S.url('/p/' + encodeURIComponent(m[handle] || handle) + '/');
  };

  S.groupUrl = function (key) {
    var m = window.__GSLUG || {};
    return S.url('/g/' + encodeURIComponent(m[key] || key) + '/');
  };

  // Every internal link goes through here so the language prefix is never dropped.
  S.url = function (path) {
    return (S.lang === 'ro' ? '' : '/' + S.lang) + path;
  };

  S.setLang = function (lang) {
    localStorage.setItem(LS_LANG, lang);
    var url = S.langUrl(lang);
    if (url === location.pathname + location.search) location.reload();
    else location.href = url;
  };

  // Translate. Missing keys return the key itself so gaps are visible rather than blank.
  S.t = function (key, vars) {
    var s = (S.strings && S.strings[key]) != null ? S.strings[key] : key;
    if (vars) Object.keys(vars).forEach(function (k) {
      s = s.replace('{' + k + '}', vars[k]);
    });
    return s;
  };

  /* "17 produse", "1 produs", "54 de produse", and the Russian three-way split.
     Romanian and Russian do not pluralise the way English does, and this used to be a
     plain "{n} produse", so a category with one product read "1 produse" and the
     Russian "1 товаров". Mirrors count() in scripts/build_static.py -- the forms are
     the same i18n strings, so the static page and the filtered count agree. */
  /* Romanian counts "19 dimensiuni" but "20 de dimensiuni". The noun lives in the i18n
     string, so the particle travels with the number. Mirrors nd() in build_static.py. */
  S.nd = function (n) {
    n = Number(n) || 0;
    if (S.lang === 'ro' && n !== 1 && !(n === 0 || (n % 100 >= 1 && n % 100 <= 19))) {
      return n + ' de';
    }
    return String(n);
  };

  S.count = function (n, kind) {
    var forms = S.t('plur.' + (kind || 'product')).split('|');
    n = Number(n) || 0;
    if (S.lang === 'ru') {
      var last = n % 10, tens = n % 100;
      return n + ' ' + forms[(last === 1 && tens !== 11) ? 0
        : (last >= 2 && last <= 4 && !(tens >= 12 && tens <= 14)) ? 1 : 2];
    }
    if (S.lang === 'ro') {
      if (n === 1) return '1 ' + forms[0];
      // Romanian inserts "de" from twenty up: 19 produse, but 20 de produse.
      var de = (n === 0 || (n % 100 >= 1 && n % 100 <= 19)) ? '' : 'de ';
      return n + ' ' + de + forms[1];
    }
    return n + ' ' + forms[n === 1 ? 0 : 1];
  };

  S.applyStatic = function (root) {
    (root || document).querySelectorAll('[data-t]').forEach(function (el) {
      el.textContent = S.t(el.getAttribute('data-t'));
    });
    (root || document).querySelectorAll('[data-t-ph]').forEach(function (el) {
      el.setAttribute('placeholder', S.t(el.getAttribute('data-t-ph')));
    });
  };

  // Category and group names live in the i18n files under cat.* / grp.*, so a category
  // key that has no translation yet still renders as something readable.
  S.catLabel = function (key) {
    var s = S.t('cat.' + key);
    return s === 'cat.' + key ? key.replace(/-/g, ' ') : s;
  };
  S.groupLabel = function (key) {
    var s = S.t('grp.' + key);
    return s === 'grp.' + key ? key : s;
  };

  /* ------------------------------------------------------------------ data */

  function json(url) {
    return fetch(url).then(function (r) {
      if (!r.ok) throw new Error(url + ' -> ' + r.status);
      return r.json();
    });
  }

  // Loads only what a page asks for, so the vehicle tree isn't fetched on the cart page.
  S.load = function (what) {
    S.lang = S.detectLang();
    document.documentElement.lang = S.lang;
    // The fingerprinted bundle when the page names one, so a repeat visit can take it
    // from cache for a year instead of revalidating 12-18 KB on every page.
    var i18n = (window.__I18N && window.__I18N[S.lang]) || ('/i18n/' + S.lang + '.json');
    var jobs = [json(i18n).then(function (d) { S.strings = d; })];
    // The JS-rendered pages build their menu from the catalogue's group index and their
    // footer from the contact block, so they need both whatever else they asked for. The
    // pre-rendered pages already have menu and footer in their HTML and skip this.
    if (!S.prerendered) ['catalogue', 'pages'].forEach(function (k) {
      if (what.indexOf(k) < 0) what = what.concat([k]);
    });
    if (what.indexOf('catalogue') >= 0)
      jobs.push(json('/data/catalogue.json').then(function (d) { S.catalogue = d; }));
    if (what.indexOf('reviews') >= 0)
      jobs.push(json('/data/reviews.json').then(function (d) { S.reviews = d; })
                .catch(function () { S.reviews = { products: {} }; }));
    if (what.indexOf('vehicles') >= 0)
      jobs.push(json('/data/vehicles.json').then(function (d) { S.vehicles = d; }));
    if (what.indexOf('fitment') >= 0)
      jobs.push(json('/data/fitment.json').then(function (d) { S.fitment = d; }));
    if (what.indexOf('pages') >= 0)
      jobs.push(json('/data/pages.json').then(function (d) { S.pages = d; }));
    return Promise.all(jobs);
  };

  // Fetched once, only when something actually needs the full catalogue.
  var catPromise = null;
  S.ensureCatalogue = function () {
    if (S.catalogue) return Promise.resolve(S.catalogue);
    if (!catPromise) catPromise = json('/data/catalogue.json').then(function (d) {
      S.catalogue = d; return d;
    });
    return catPromise;
  };

  // Where every request goes. The value comes from data/pages.json; the pre-rendered
  // pages carry it inline as window.__CONTACT because they never fetch that file. The
  // literal is only a last resort so a form can never lose its destination.
  S.contact = function () {
    return (window.__CONTACT) || S.pagesContact ||
           { email: 'stefsotra@mail.ru', phone: '+373 (22) 55-39-54', phone_href: '+37322553954',
             phone2: '+373 69 12 72 12', phone2_href: '+37369127212' };
  };

  // A mailto with the whole request already written out. This is the fallback when
  // Netlify is unreachable, and a visible option in its own right -- some customers
  // would simply rather send an email.
  S.mailto = function (subject, body) {
    return 'mailto:' + S.contact().email +
      '?subject=' + encodeURIComponent(subject) +
      '&body=' + encodeURIComponent(body);
  };

  /* Order hand-off channels.

     This is a request for quotation, not a checkout, so the order has to reach the shop
     some other way. /api/submit emails it when RESEND_API_KEY and FORM_TO are set; when
     they are not it answers 501 and the only route left was location.href = 'mailto:'.
     On a phone with no mail account that does nothing at all, and the page still told
     the customer their mail app had opened -- so the order was simply lost.

     Viber and WhatsApp take the whole order as prefilled text in one tap, which is how
     trade orders actually move in Moldova. Each one appears only once its number is set
     in data/pages.json, so an unanswered channel is never offered. */
  S.chats = function (body) {
    var c = S.contact();
    var out = [];
    var msg = encodeURIComponent(body);
    if (c.viber) {
      // Viber cannot carry the text, so it is copied for pasting into the chat.
      out.push({ kind: 'viber', url: 'viber://chat?number=' + encodeURIComponent(c.viber),
                 label: S.t('cart.viber'), paste: true });
    }
    if (c.whatsapp) {
      out.push({ kind: 'whatsapp', label: S.t('cart.whatsapp'),
                 url: 'https://wa.me/' + String(c.whatsapp).replace(/[^0-9]/g, '') +
                      '?text=' + msg });
    }
    return out;
  };

  /* Hand an undeliverable submission back to the customer in a form they can send.

     Both the basket and the contact form post to /api/submit. When it answers 501 --
     which it does whenever no delivery is configured -- the old code fired a mailto: at
     the browser and then told the customer it had worked. On a phone with no mail
     account nothing happens at all, so the message was lost and the customer was shown
     a success notice anyway. Nothing here claims success: it shows the text, and every
     way of sending it that this shop actually has. */
  S.handoff = function (mount, labels, subject, body) {
    var c = S.contact();
    var chats = S.chats(body);
    var id = 'ho' + Math.random().toString(36).slice(2, 8);

    mount.innerHTML =
      '<div class="note"><strong>' + S.esc(labels.head) + '</strong>' +
      '<p>' + S.esc(labels.intro) + '</p>' +
      '<label class="small muted" for="' + id + '">' + S.esc(labels.label) + '</label>' +
      '<textarea id="' + id + '" class="ordertext" rows="9" readonly></textarea>' +
      '<div class="handoff-acts">' +
        chats.map(function (ch) {
          return '<a class="btn" data-chat="' + ch.kind + '"' +
                 (ch.paste ? ' data-paste="1"' : '') +
                 ' href="' + S.esc(ch.url) + '">' + S.esc(ch.label) + '</a>';
        }).join('') +
        '<a class="btn' + (chats.length ? ' ghost' : '') + '" href="' +
          S.esc(S.mailto(subject, body)) + '">' + S.esc(S.t('cart.byEmail')) + '</a>' +
        '<a class="btn ghost" href="tel:' + S.esc(c.phone2_href || c.phone_href) + '">' +
          S.esc(S.t('cart.call', { p: c.phone2 || c.phone })) + '</a>' +
        '<button type="button" class="btn ghost" data-copy>' + S.esc(S.t('cart.copy')) +
        '</button>' +
      '</div>' +
      '<p class="small muted" data-note>' + S.esc(labels.keep || '') + '</p></div>';

    // Assigned, never interpolated: this is whatever the customer typed.
    var ta = document.getElementById(id);
    ta.value = body;

    function copy() {
      ta.select();
      var done = false;
      try { done = document.execCommand('copy'); } catch (e) { /* older browser */ }
      if (navigator.clipboard) {
        navigator.clipboard.writeText(body).catch(function () { /* already selected */ });
        done = true;
      }
      if (done) mount.querySelector('[data-note]').textContent = S.t('cart.copied');
    }
    mount.querySelector('[data-copy]').addEventListener('click', copy);
    // Viber carries no prefilled text, so put the message on the clipboard on the way.
    mount.querySelectorAll('[data-paste]').forEach(function (a) {
      a.addEventListener('click', copy);
    });

    mount.hidden = false;
    mount.scrollIntoView({ block: 'nearest' });
  };

  S.byHandle = function (handle) {
    if (!S.catalogue) return null;
    return S.catalogue.products.filter(function (p) { return p.handle === handle; })[0];
  };

  /* ------------------------------------------------------------------ cart
     Held in localStorage. This is a request for quotation, so there is no
     payment, no stock reservation and no server round-trip until submit. */

  S.cart = {
    read: function () {
      try { return JSON.parse(localStorage.getItem(LS_CART)) || []; }
      catch (e) { return []; }
    },
    write: function (items) {
      localStorage.setItem(LS_CART, JSON.stringify(items));
      S.cart.paint();
      window.dispatchEvent(new CustomEvent('cart:change'));
    },
    add: function (handle, variantTitle, qty) {
      var items = S.cart.read();
      var hit = items.filter(function (i) {
        return i.handle === handle && i.variant === variantTitle;
      })[0];
      if (hit) hit.qty += (qty || 1);
      else items.push({ handle: handle, variant: variantTitle, qty: qty || 1 });
      S.cart.write(items);
    },
    setQty: function (idx, qty) {
      var items = S.cart.read();
      if (!items[idx]) return;
      if (qty <= 0) items.splice(idx, 1); else items[idx].qty = qty;
      S.cart.write(items);
    },
    remove: function (idx) {
      var items = S.cart.read();
      items.splice(idx, 1);
      S.cart.write(items);
    },
    clear: function () { S.cart.write([]); },
    count: function () {
      return S.cart.read().reduce(function (n, i) { return n + i.qty; }, 0);
    },
    paint: function () {
      var n = S.cart.count();
      document.querySelectorAll('[data-cart-badge]').forEach(function (el) {
        el.textContent = n;
        el.style.display = n ? '' : 'none';
      });
    }
  };

  /* ------------------------------------------------------------------ search */

  /* Fold a query the way build_static.py folded the search keys it is matched against:
     lowercase, drop the Romanian diacritics almost nobody types, and treat the one
     optional Cyrillic pair as optional. "reductie" has to reach "Reducție". The two
     implementations have to agree -- see fold() in scripts/build_static.py. */
  S.fold = function (s) {
    s = String(s == null ? '' : s).toLowerCase()
      .replace(/\u0219/g, 's').replace(/\u021b/g, 't').replace(/\u0451/g, '\u0435');
    return s.normalize ? s.normalize('NFD').replace(/[\u0300-\u036f]/g, '') : s;
  };

  /* Words that would match on nothing, or on everything. The units matter most: a
     title writes its sizes as "50 mm" only sometimes, so requiring "mm" threw away
     "furtun 38 mm" and "\u0448\u043b\u0430\u043d\u0433 38 \u043c\u043c" entirely. Dropping them here rather than in
     one page's matcher is what keeps the catalogue and the search page in step. */
  var STOP = {};
  ('de la si cu in pe un nu al ai ca se mai ' +
   '\u0438 \u0432 \u043d\u0430 \u043f\u043e \u0438\u0437 \u0437\u0430 \u043d\u0435 \u043e\u0442 \u0434\u043e \u0441\u043e \u043e\u0431 \u0442\u043e \u0435\u0435 \u0438\u0445 ' +
   'of to in on at by is or an as no it we do the and for ' +
   'mm cm bar buc set \u043c\u043c \u0441\u043c \u0448\u0442 \u0431\u0430\u0440 grad grade deg \u0433\u0440\u0430\u0434\u0443\u0441 ' +
   'inch inches tol toli \u0434\u044e\u0438\u043c \u0434\u044e\u0439\u043c \u0434\u044e\u0439\u043c\u0430 \u0434\u044e\u0438\u043c\u0430').split(' ')
    .forEach(function (w) { STOP[w] = 1; });

  // Folded query words worth matching on. Punctuation is dropped so `camlock 2"` and
  // `colier 8-14` behave. A single letter is noise; a single digit is a size.
  S.terms = function (text) {
    return S.fold(text).split(/[^0-9a-z\u0400-\u04ff]+/).filter(function (t) {
      if (!t || STOP[t]) return false;
      return t.length > 1 || /[0-9]/.test(t);
    });
  };

  /* One product's search key: every language's title, its category and group names in
     all three, its tags, trade synonyms, variant titles and SKUs -- folded. Built at
     build time into catalogue.json as `k`; the fallback keeps an older cached
     catalogue searchable rather than silently matching nothing. */
  /* Does this key carry that term? A long term matches anywhere, which is what lets a
     stem reach every inflection and "38" reach "\u00d838-100". A two-letter term has to
     start a word: the thread code "bk" sits inside "patrubki" and "trubka", so as a
     substring it made the TW blind cap the thirty-ninth result for its own name. */
  S.hasTerm = function (hay, t) {
    if (t.length > 2) return hay.indexOf(t) >= 0;
    for (var i = hay.indexOf(t); i >= 0; i = hay.indexOf(t, i + 1)) {
      if (i === 0 || hay.charAt(i - 1) === ' ') return true;
    }
    return false;
  };

  S.hay = function (p) {
    if (p._k == null) {
      p._k = p.k || S.fold([p.title, p.title_ro, p.title_ru, p.title_en, p.category,
        p.group, (p.tags || []).join(' '),
        (p.variants || []).map(function (v) { return v.title + ' ' + v.sku; }).join(' ')
      ].join(' '));
    }
    return p._k;
  };

  /* ------------------------------------------------------------------ format */

  // Prices are whole Moldovan lei -- see MDL_PER_FEED_USD in build_catalogue.py for
  // how they are derived. Thousands are spaced, which is the local convention, and the
  // currency label is the same in all three languages: these are Moldovan lei. `unit`
  // appends /m for the products cut from a roll -- see UNIT_BY_CATEGORY in
  // build_catalogue.py for which categories those are.
  S.money = function (n, unit) {
    // A product with no price says so. "0 lei" reads as free.
    if (!Number(n)) return S.t('prod.onRequest');
    return Math.round(Number(n)).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ' ') + ' lei' +
           (unit === 'm' ? S.t('unit.m') : '');
  };

  // Human-readable dimensions, e.g. "Ø38 mm · aluminium" or "50 → 32 mm".
  S.dimLabel = function (dims) {
    if (!dims || dims.default) return '';
    var bits = [];
    if (dims.id_mm != null && dims.id2_mm != null) bits.push('Ø' + dims.id_mm + ' → ' + dims.id2_mm + ' mm');
    else if (dims.id_mm != null) bits.push('Ø' + dims.id_mm + ' mm');
    if (dims.clamp_min != null) bits.push(dims.clamp_min + '–' + dims.clamp_max + ' mm');
    if (dims.dn != null) bits.push('DN' + dims.dn);
    if (dims.thread) bits.push(dims.thread);
    if (dims.oe) bits.push('OE ' + dims.oe);
    if (dims.material) bits.push(S.matLabel(dims.material));
    if (dims.group) bits.unshift(dims.group);
    if (dims.designation) bits.push(dims.designation);
    if (!bits.length && dims.raw && !dims.default) bits.push(dims.raw);
    return bits.join(' · ');
  };

  // The range of sizes a product covers, for the catalogue tile.
  S.rangeLabel = function (p) {
    var ids = p.variants.map(function (v) { return v.dims.id_mm; })
                        .filter(function (x) { return x != null; });
    var out = [];
    if (ids.length) {
      var lo = Math.min.apply(null, ids), hi = Math.max.apply(null, ids);
      out.push(lo === hi ? 'Ø' + lo + ' mm' : 'Ø' + lo + '–' + hi + ' mm');
    }
    if (p.attrs.angle) out.push(p.attrs.angle + '°');
    if (p.variants.length > 1) out.push(p.variants.length + '×');
    return out.join(' · ');
  };

  // Drawn stand-in for a product with no photograph -- see placeholder() in
  // build_static.py for why this is never another product's picture.
  var PH_ART = {"hoses": "<path d=\"M14 34c0-9 7-16 16-16h20c9 0 16 7 16 16v12c0 9-7 16-16 16H30c-9 0-16-7-16-16z\"/><path d=\"M14 40h56M22 24v32M58 24v32\"/>", "couplings": "<circle cx=\"40\" cy=\"40\" r=\"22\"/><circle cx=\"40\" cy=\"40\" r=\"12\"/><path d=\"M18 40h-8M70 40h-8M40 18v-8M40 70v-8\"/>", "sealing": "<circle cx=\"40\" cy=\"40\" r=\"24\"/><circle cx=\"40\" cy=\"40\" r=\"17\"/><path d=\"M40 16v8M31 17l3 8M49 17l-3 8\"/>", "materials": "<path d=\"M12 30h44v28H12z\"/><path d=\"M20 22h44v28\"/><path d=\"M28 14h44v28\"/>", "vehicle": "<ellipse cx=\"40\" cy=\"40\" rx=\"26\" ry=\"16\"/><ellipse cx=\"40\" cy=\"40\" rx=\"18\" ry=\"9\"/><path d=\"M14 40h52\"/>", "other": "<rect x=\"16\" y=\"20\" width=\"48\" height=\"40\" rx=\"4\"/><path d=\"M16 34h48\"/>"};
  S.placeholder = function (p) {
    return '<div class="ph none">' +
      '<svg class="phart" viewBox="0 0 80 80" aria-hidden="true" fill="none" stroke="currentColor" ' +
      'stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round">' +
      (PH_ART[p.group] || PH_ART.other) + '</svg>' +
      '<span class="phname">' + S.esc(S.name(p)) + '</span>' +
      '<span class="phnote">' + S.esc(S.t('ph.none')) + '</span></div>';
  };

  // Product name in the current language, falling back to the English original.
  /* A material in the current language. The catalogue stores the English word the
     Shopify feed used; i18n carries mat.silicone, mat.aluminium and mat.polypropylene.
     Mirrors mat_label() in scripts/build_static.py. */
  S.matLabel = function (m) {
    if (!m) return m;
    var k = 'mat.' + m;
    var v = S.t(k);
    return v === k ? m : v;
  };

  S.name = function (p) {
    return p['title_' + S.lang] || p.title;
  };

  // There is deliberately no S.body(): the descriptions are not in the catalogue the
  // browser fetches. Product pages are pre-rendered with their description already in
  // the HTML, and shipping four languages of prose to the catalogue page cost 350 KB
  // that nothing read. See write_browser_catalogue() in scripts/build_static.py.

  S.img = function (p) {
    return p.images && p.images.length ? p.images[0] : null;
  };

  S.esc = function (s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };

  /* --------------------------------------------------------------- product tile
     One renderer for every grid on the site, so a change to the card shape lands
     everywhere at once. Each card carries its own add-to-request control: a single
     size is added straight away, several sizes open a picker on the card itself so
     the customer never has to leave the listing. */

  /* One tile photograph, preferring the resized WebP written by scripts/build_images.py.
     Mirrors photo() in scripts/build_static.py. The original JPEG stays in the <img>, so
     a browser without WebP support, and a photograph with no variants, both still work.
     The sizes value is the one the pre-rendered tiles use, so the two agree. */
  S.photo = function (src, alt, srcset) {
    var img = '<img loading="lazy" src="' + S.esc(src) + '" alt="' + S.esc(alt) + '">';
    if (!srcset) return img;
    return '<picture><source type="image/webp" srcset="' + S.esc(srcset) +
      '" sizes="(max-width: 640px) 45vw, 300px">' + img + '</picture>';
  };

  S.tile = function (p) {
    var img = S.img(p);
    var one = p.variants.length === 1;
    return '<article class="tile" data-h="' + S.esc(p.handle) + '">' +
      '<a class="tile-link" href="' + S.productUrl(p.handle) + '">' +
        (img ? '<div class="ph">' + S.photo(img, S.name(p), p.img_srcset) + '</div>'
             : S.placeholder(p)) +
        '<div class="meta">' +
          '<div class="name">' + S.esc(S.name(p)) + '</div>' +
          '<div class="dims">' + S.esc(S.rangeLabel(p)) + '</div>' +
          '<div class="price">' +
            (p.price_min === p.price_max ? S.money(p.price_min, p.unit)
              : '<small>' + S.esc(S.t('cat.from')) + '</small> ' + S.money(p.price_min, p.unit)) +
          '</div>' +
        '</div>' +
      '</a>' +
      '<div class="tile-add">' +
        (one ? '' :
          '<select class="tile-size" aria-label="' + S.esc(S.t('prod.variants')) + '">' +
            '<option value="">' + S.esc(S.t('prod.choose')) + '</option>' +
            p.variants.map(function (v) {
              var lbl = S.dimLabel(v.dims);
              return '<option value="' + S.esc(v.title) + '">' +
                (lbl ? S.esc(lbl) + ' — ' : '') + S.money(v.price, p.unit) + '</option>';
            }).join('') +
          '</select>') +
        '<button type="button" class="btn tile-btn"' +
          (one ? ' data-v="' + S.esc(p.variants[0].title) + '"' : '') + '>' +
          S.esc(S.t('prod.add')) + '</button>' +
      '</div>' +
    '</article>';
  };

  // Delegated once per page: works for grids that are re-rendered on every filter change.
  S.wireTiles = function (root) {
    (root || document).addEventListener('click', function (e) {
      var btn = e.target.closest('.tile-btn');
      if (!btn) return;
      e.preventDefault();
      var card = btn.closest('.tile');
      var sel = card.querySelector('.tile-size');
      var variant = sel ? sel.value : btn.dataset.v;
      if (!variant) {                     // several sizes and none chosen yet
        sel.focus();
        sel.classList.add('needs');
        setTimeout(function () { sel.classList.remove('needs'); }, 1200);
        return;
      }
      S.cart.add(card.dataset.h, variant, 1);
      btn.textContent = S.t('prod.added') + ' ✓';
      btn.classList.add('added');
      setTimeout(function () {
        btn.textContent = S.t('prod.add');
        btn.classList.remove('added');
      }, 1500);
    });
  };

  /* ------------------------------------------------------------------ chrome */

  // Grouped menu. A flat list of 17 categories is no more usable than one bucket of
  // 114 products, so products hang under five groups and everything else -- vehicle
  // search, company pages -- sits beside it rather than inside it.
  function productsMenu() {
    var groups = (S.catalogue && S.catalogue.groups) || [];
    return '<div class="mega" id="mega" hidden><div class="wrap mega-in">' +
      groups.map(function (g) {
        return '<div class="mega-col">' +
          '<a class="mega-h" href="catalog.html?group=' + encodeURIComponent(g.key) + '">' +
            S.esc(S.groupLabel(g.key)) + '</a>' +
          '<ul>' + g.categories.map(function (c) {
            return '<li><a href="catalog.html?cat=' + encodeURIComponent(c.key) + '">' +
              S.esc(S.catLabel(c.key)) + '<span>' + c.count + '</span></a></li>';
          }).join('') + '</ul></div>';
      }).join('') +
      '<div class="mega-col mega-cta">' +
        '<a class="mega-h" href="' + S.url('/catalog.html') + '">' + S.esc(S.t('nav.catalog')) + '</a>' +
        '<p class="small muted">' + S.esc(S.t('nav.allIn', { n: S.catalogue ? S.catalogue.count : '' })) + '</p>' +
        '<a class="btn ghost small-btn" href="' + S.url('/vehicle.html') + '">' + S.esc(S.t('nav.vehicle')) + '</a>' +
      '</div>' +
    '</div></div>';
  }

  // The company pages sit in the footer, by request. The header carries only what a
  // shopper is here to do: find a product, find one for their vehicle, search, order.
  S.header = function (current) {

    var langs = LANGS.map(function (l) {
      return '<button type="button" data-lang="' + l + '"' +
             (l === S.lang ? ' aria-current="true"' : '') + '>' + l + '</button>';
    }).join('');

    var onCat = current === '/catalog.html';
    // The same red strip the pre-rendered pages carry -- see announce_html() in
    // scripts/build_static.py. Escape the sentence, then drop the two links in.
    var c = S.contact();
    var bar = S.esc(S.t('biz.bar'))
      .replace('{form}', '<a href="' + S.url('/contact/') + '">' + S.esc(S.t('biz.form')) + '</a>')
      .replace('{phone}', '<a href="tel:' + S.esc(c.phone_href) + '">' + S.esc(c.phone) + '</a>');

    return '<div class="announce"><div class="wrap">' + bar + '</div></div>' +
      '<header class="site">' +
      '<div class="wrap bar">' +
        '<a class="logo" href="' + S.url('/') + '"><img src="/assets/img/logo-400.png" alt="STEFSOTRA" width="400" height="98"></a>' +
        '<nav class="main" id="mainnav">' +
          '<button type="button" class="menu-trigger" id="prodBtn" aria-expanded="false"' +
            (onCat ? ' aria-current="page"' : '') + '>' +
            S.esc(S.t('nav.products')) + '<i></i></button>' +
          '<a href="' + S.url('/vehicle.html') + '"' + (current === '/vehicle.html' ? ' aria-current="page"' : '') +
            '>' + S.esc(S.t('nav.vehicle')) + '</a>' +
        '</nav>' +
        '<form class="hsearch" action="' + S.url('/search.html') + '" method="get" role="search"' +
          ' aria-label="' + S.esc(S.t('nav.search')) + '">' +
          '<input type="search" name="q" aria-label="' + S.esc(S.t('nav.search')) + '" placeholder="' +
            S.esc(S.t('srch.ph')) + '">' +
          '<button type="submit" aria-label="' + S.esc(S.t('srch.go')) + '">⌕</button>' +
        '</form>' +
        '<div class="bar-end">' +
          '<a class="iconbtn cartlink" href="' + S.url('/cart.html') + '"' + (current === '/cart.html' ? ' aria-current="page"' : '') + '>' +
            '<span aria-hidden="true">🛒</span><span class="lbl">' + S.esc(S.t('nav.cart')) + '</span>' +
            '<span class="badge" data-cart-badge style="display:none">0</span></a>' +
          '<div class="langs">' + langs + '</div>' +
          '<button class="menu-btn" type="button" aria-label="' + S.esc(S.t('nav.menu')) + '">☰</button>' +
        '</div>' +
      '</div>' +
      productsMenu() +
    '</header>';
  };

  S.footer = function () {
    var c = (S.pagesContact || {});
    var cols = [
      ['nav.products', [['/catalog.html', 'nav.catalog'], ['/vehicle.html', 'nav.vehicle'],
                        ['/search.html', 'srch.h1']]],
      ['foot.company', [['/about/', 'nav.about'], ['/partners/', 'nav.partners'],
                        ['/contact/', 'nav.contact']]],
      ['foot.help', [['/delivery/', 'nav.delivery'], ['/returns/', 'nav.returns'],
                     ['/warranty/', 'nav.warranty']]]
    ].map(function (col) {
      return '<div><h3>' + S.esc(S.t(col[0])) + '</h3><ul>' + col[1].map(function (l) {
        return '<li><a href="' + S.url(l[0]) + '">' + S.esc(S.t(l[1])) + '</a></li>';
      }).join('') + '</ul></div>';
    }).join('');

    return '<footer class="site"><div class="wrap foot">' +
      '<div class="foot-brand">' +
        '<img src="/assets/img/logo-400.png" alt="STEFSOTRA" class="foot-logo" width="400" height="98" loading="lazy" decoding="async">' +
        '<p class="small">' + S.esc(S.t('site.tagline')) + '</p>' +
        (c.phone ? '<p class="small"><a href="tel:' + S.esc(c.phone_href) + '">' + S.esc(c.phone) + '</a></p>' : '') +
        (c.phone2 ? '<p class="small"><a href="tel:' + S.esc(c.phone2_href) + '">' + S.esc(c.phone2) + '</a></p>' : '') +
        (c.email ? '<p class="small"><a href="mailto:' + S.esc(c.email) + '">' + S.esc(c.email) + '</a></p>' : '') +
        (c.address ? '<p class="small"><a href="' + S.esc(c.maps || '#') +
          '" target="_blank" rel="noopener">' + S.esc(c.address) + '</a></p>' : '') +
      '</div>' + cols +
    '</div><div class="wrap foot-legal small">' +
      '<span>© ' + new Date().getFullYear() + ' STEFSOTRA · ' +
      '<a href="https://www.stefsotra.md">stefsotra.md</a></span>' +
      '<span class="madeby"><a href="https://aggento.com" target="_blank" rel="noopener">' +
      S.esc(S.t('foot.by')) + '</a></span></div></footer>';
  };

  /* ------------------------------------------------------- assistant loading
     assistant.js is 16 KB and most visits never open it, so the page ships the button
     and fetches the script on the first click. The floating button and the in-page
     "ask" buttons are wired here, where they cost nothing; everything behind them --
     the panel, the chat, and the query parser search.html uses -- arrives on demand.

     S.aiReady() resolves once S.assistant exists and is mounted, so any caller can
     simply wait for it:  S.aiReady().then(function () { S.assistant.send(q); }). */

  var aiPending = null;

  S.aiReady = function () {
    // search.html ships the script eagerly because it needs the query parser, so the
    // object can already be here unmounted. mount() is a no-op once the panel exists.
    if (S.assistant) { S.assistant.mount(); return Promise.resolve(S.assistant); }
    if (!aiPending) {
      aiPending = new Promise(function (resolve, reject) {
        var el = document.createElement('script');
        el.src = '/assets/build/assistant.96fd895fe0.js';
        el.onload = function () {
          if (!S.assistant) { aiPending = null; reject(new Error('assistant.js loaded but empty')); return; }
          S.assistant.mount();
          resolve(S.assistant);
        };
        // Let a failed fetch be retried on the next click rather than wedging for good.
        el.onerror = function () { aiPending = null; reject(new Error('assistant.js unreachable')); };
        document.head.appendChild(el);
      });
    }
    return aiPending;
  };

  // One delegated handler covers the floating button, the buttons the builder writes
  // into the home and company pages, and anything rendered after load.
  function wireAssistant() {
    if (document.querySelector('.ai-fab')) return;
    // Established earlier in this visit that the endpoint is not configured.
    try {
      if (sessionStorage.getItem('stefsotra.ai') === 'off') return;
    } catch (e) { /* private mode: just draw it */ }
    document.body.insertAdjacentHTML('beforeend',
      '<button type="button" class="ai-fab" data-ai-open aria-label="' +
      S.esc(S.t('ai.open')) + '">\u2726</button>');
    document.addEventListener('click', function (ev) {
      var b = ev.target.closest && ev.target.closest('[data-ai-open]');
      if (!b) return;
      S.aiReady().then(function (a) { a.open(); }).catch(function () {});
    });
  }

  S.chrome = function (current) {
    if (S.pages && S.pages._contact) S.pagesContact = S.pages._contact;
    if (!document.querySelector('header.site')) {
      document.body.insertAdjacentHTML('afterbegin', S.header(current));
      document.body.insertAdjacentHTML('beforeend', S.footer());
    }

    document.querySelectorAll('[data-lang]').forEach(function (b) {
      b.addEventListener('click', function (e) {
        // On a pre-rendered page these are real links and must stay real links, so a
        // crawler can follow them; clicking one only needs to record the preference.
        if (b.tagName === 'A') { localStorage.setItem(LS_LANG, b.getAttribute('data-lang')); return; }
        e.preventDefault();
        S.setLang(b.getAttribute('data-lang'));
      });
    });

    buildDrawer();

    // Products mega-menu: hover on pointer devices, click everywhere (and on touch,
    // where hover would otherwise make it impossible to close).
    var btn = document.getElementById('prodBtn');
    var mega = document.getElementById('mega');
    if (btn && mega) {
      var open = function (v) {
        // Closing with focus still inside the panel would leave focus on nothing and
        // send the next Tab back to the top of the page. Hand it to the trigger.
        var inside = !v && mega.contains(document.activeElement);
        mega.hidden = !v;
        btn.setAttribute('aria-expanded', String(v));
        if (inside) btn.focus();
      };
      btn.addEventListener('click', function (e) {
        e.stopPropagation();
        open(mega.hidden);
      });
      document.addEventListener('click', function (e) {
        if (!mega.hidden && !mega.contains(e.target)) open(false);
      });
      document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && !mega.hidden) open(false);
      });

      /* The panel is a child of the header, not of the nav the button sits in, because
         it is drawn full width -- so the tab order ran from the button through the
         vehicle link, the search box and the basket before it ever reached the
         twenty-four categories the button had just opened. Bridge the two ends
         instead of moving the panel. */
      btn.addEventListener('keydown', function (e) {
        if (e.key !== 'Tab' || e.shiftKey || mega.hidden) return;
        var first = mega.querySelector('a[href]');
        if (first) { e.preventDefault(); first.focus(); }
      });
      mega.addEventListener('keydown', function (e) {
        if (e.key !== 'Tab' || !e.shiftKey) return;
        if (document.activeElement === mega.querySelector('a[href]')) {
          e.preventDefault();
          btn.focus();
        }
      });
    }

    var q = document.querySelector('.hsearch input');
    if (q) q.value = new URLSearchParams(location.search).get('q') || '';

    S.cart.paint();
    S.wireTiles(document);
    wireAssistant();
  };


  /* --------------------------------------------------------------- mobile menu
     On a phone the old menu was the desktop bar stacked vertically: two items, one of
     which opened a mega-menu inside it. You could not reach a category without two
     taps into a panel that was never designed to be there.

     This is a proper drawer instead -- search, then the product groups as an accordion,
     then the vehicle finder, the company pages, the language switch and the phone
     number. It is built once here from the mega-menu already in the page, so the
     pre-rendered pages and the JavaScript pages get the same thing without a second
     implementation to keep in step. */

  function buildDrawer() {
    var btn = document.querySelector('.menu-btn');
    var mega = document.getElementById('mega');
    if (!btn || document.getElementById('drawer')) return;

    var groups = mega ? [].slice.call(mega.querySelectorAll('.mega-col')).filter(function (c) {
      return !c.classList.contains('mega-cta');
    }) : [];

    var acc = groups.map(function (col, i) {
      var head = col.querySelector('.mega-h');
      var items = [].slice.call(col.querySelectorAll('li a')).map(function (a) {
        return '<li><a href="' + a.getAttribute('href') + '">' + a.innerHTML + '</a></li>';
      }).join('');
      return '<details class="dgroup"' + (i === 0 ? ' open' : '') + '>' +
        '<summary>' + S.esc(head.textContent) + '</summary>' +
        '<ul>' + items + '<li class="all"><a href="' + head.getAttribute('href') + '">' +
        S.esc(S.t('home.seeAll')) + ' →</a></li></ul></details>';
    }).join('');

    var pages = [['/vehicle.html', 'nav.vehicle'], ['/about/', 'nav.about'],
                 ['/delivery/', 'nav.delivery'], ['/partners/', 'nav.partners'],
                 ['/returns/', 'nav.returns'], ['/warranty/', 'nav.warranty'],
                 ['/contact/', 'nav.contact']]
      .map(function (l) {
        return '<a href="' + S.url(l[0]) + '">' + S.esc(S.t(l[1])) + '</a>';
      }).join('');

    var langs = LANGS.map(function (l) {
      return '<a href="' + S.langUrl(l) + '" data-lang="' + l + '"' +
             (l === S.lang ? ' aria-current="true"' : '') + '>' + l + '</a>';
    }).join('');

    var c = S.contact();

    document.body.insertAdjacentHTML('beforeend',
      '<div class="drawer-back" id="drawerBack" hidden></div>' +
      '<aside class="drawer" id="drawer" hidden role="dialog" aria-modal="true"' +
        ' aria-label="' + S.esc(S.t('nav.menu')) + '">' +
        '<header>' +
          '<a class="logo" href="' + S.url('/') + '"><img src="/assets/img/logo-400.png" alt="STEFSOTRA" width="400" height="98"></a>' +
          '<button type="button" class="ai-x" id="drawerClose" aria-label="' + S.esc(S.t('nav.close')) + '">✕</button>' +
        '</header>' +
        '<form class="drawer-search" action="' + S.url('/search.html') + '" method="get" role="search"' +
          ' aria-label="' + S.esc(S.t('a11y.searchMenu')) + '">' +
          '<input type="search" name="q" placeholder="' + S.esc(S.t('srch.ph')) + '" aria-label="' + S.esc(S.t('srch.go')) + '">' +
          '<button class="btn" type="submit">' + S.esc(S.t('srch.go')) + '</button>' +
        '</form>' +
        '<nav class="drawer-body" aria-label="' + S.esc(S.t('nav.menu')) + '">' +
          '<p class="dlabel">' + S.esc(S.t('nav.products')) + '</p>' + acc +
          '<p class="dlabel">' + S.esc(S.t('foot.company')) + '</p>' +
          '<div class="dlinks">' + pages + '</div>' +
        '</nav>' +
        '<footer>' +
          (c.address ? '<a class="draddr small" href="' + S.esc(c.maps || '#') +
            '" target="_blank" rel="noopener">' + S.esc(c.address) + '</a>' : '') +
          '<div class="drrow">' +
            '<a class="btn" href="tel:' + S.esc(c.phone_href) + '">' + S.esc(c.phone) + '</a>' +
            (c.phone2 ? '<a class="btn" href="tel:' + S.esc(c.phone2_href) + '">' + S.esc(c.phone2) + '</a>' : '') +
            '<div class="langs">' + langs + '</div>' +
          '</div>' +
        '</footer>' +
      '</aside>');

    var drawer = document.getElementById('drawer');
    var back = document.getElementById('drawerBack');
    var lastFocus = null;
    function open(v) {
      if (v) lastFocus = document.activeElement;
      drawer.hidden = !v;
      back.hidden = !v;
      document.body.classList.toggle('noscroll', v);
      btn.setAttribute('aria-expanded', String(v));
      if (v) {
        drawer.querySelector('input').focus();
      } else if (lastFocus && lastFocus.focus) {
        // Back to the button that opened it, so closing the drawer does not send a
        // keyboard user to the top of the page to find their place again.
        lastFocus.focus();
        lastFocus = null;
      }
    }

    /* The drawer covers the page and the page behind it does not scroll, but Tab still
       walked straight out of it and on through a navigation nobody could see. Keep the
       focus ring inside while it is open -- offsetParent skips the links folded away in
       a closed <details>. */
    drawer.addEventListener('keydown', function (e) {
      if (e.key !== 'Tab') return;
      var f = [].slice.call(drawer.querySelectorAll(
        'a[href],button:not([disabled]),input:not([disabled]),select,textarea,summary,' +
        '[tabindex]:not([tabindex="-1"])'
      )).filter(function (el) { return el.offsetParent !== null; });
      if (!f.length) return;
      var edge = e.shiftKey ? f[0] : f[f.length - 1];
      if (document.activeElement === edge) {
        e.preventDefault();
        (e.shiftKey ? f[f.length - 1] : f[0]).focus();
      }
    });
    btn.setAttribute('aria-expanded', 'false');
    btn.addEventListener('click', function () { open(drawer.hidden); });
    back.addEventListener('click', function () { open(false); });
    document.getElementById('drawerClose').addEventListener('click', function () { open(false); });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && !drawer.hidden) open(false);
    });
    drawer.querySelectorAll('[data-lang]').forEach(function (a) {
      a.addEventListener('click', function () {
        localStorage.setItem(LS_LANG, a.getAttribute('data-lang'));
      });
    });
  }

  S.fail = function (err) {
    console.error(err);
    var m = document.querySelector('main') || document.body;
    m.innerHTML = '<div class="wrap"><div class="note warn"><strong>Data could not be loaded.</strong>' +
      '<br>If you opened this file directly, run a local server instead: ' +
      '<code>python3 -m http.server</code><br><span class="small">' + S.esc(err.message) +
      '</span></div></div>';
  };
})();
