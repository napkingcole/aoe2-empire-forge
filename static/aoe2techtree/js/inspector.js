/*
 * The tech tree's side panel: click a unit, building or tech to see its stats
 * and edit them.  Shift-click still toggles a node on or off.
 *
 * Edits live in two maps that mirror the draft keys the build reads
 * (civ_overrides._apply_unit_edits / _apply_tech_edits):
 *   unit_edits {unit id: {hp, attack, melee, pierce, range, min_range, reload, speed, los, reflect,
 *                         train, cost: {food, wood, stone, gold}, bonus: {cls: n},
 *                         armour: {cls: n | "immune"}}}
 *   tech_edits {tech id: {cost: {...}, time}}
 * Base values come from /api/builder/node-info (the DAT, Britons template).
 * Like the on/off state, edits are saved to the draft as they are made.
 */
(function () {
    const RES = ['food', 'wood', 'stone', 'gold'];
    const RES_LABEL = { food: 'Food', wood: 'Wood', stone: 'Stone', gold: 'Gold' };
    const SHORT = 32767;
    // The Monastery, or the Fortified Church that is it upgraded (#186).
    const _RANGED_CLASSES = new Set([0, 44, 36, 23]);     // archers, gunners, cav archers, mounted gunners
    const _monastery = id => (window._ttHome ? window._ttHome(id) : id) === 104;

    // field, label, step, min, max, which nodes show it
    const STAT_FIELDS = [
        ['hp',     'Hit points',    1,    1,      SHORT, () => true],
        ['attack', 'Attack',        1,    0,      SHORT, i => i.fights],
        ['melee',  'Melee armour',  1,   -SHORT,  SHORT, () => true],
        ['pierce', 'Pierce armour', 1,   -SHORT,  SHORT, () => true],
        // A Monk converts and heals from its range (Block Printing adds 3).
        ['range',  'Range',         0.5,  0,      100,   i => i.fights || i.monk],
        // #135: shown once the unit has a range of its own (Skirmisher 1, Mangonel 3).
        ['min_range', 'Minimum range', 0.5, 0,    100,   i => i.fights && (i.range > 0 || i.min_range > 0)],
        ['reload', 'Reload time',   0.05, 0.1,    100,   i => i.fights],
        // #148: seconds into the attack animation before the shot (Archer 0.35,
        // Cavalry Archer 0.91); at most the animation's length (attack_delay_max).
        ['attack_delay', 'Attack delay (s)', 0.01, 0, 10, i => i.fights && i.range > 0 && i.attack_delay != null],
        // #189: chance a shot hits (Archer 80; Thumb Ring makes it 100).
        ['accuracy', 'Accuracy %', 1, 0, 100, i => i.fights && i.range > 0 && i.accuracy != null],
        // #181: how fast its shot flies (an arrow 7, a Mangonel's rock 4.5).
        ['proj_speed', 'Projectile speed', 0.5, 0.5, 50, i => i.fights && i.range > 0 && i.proj_speed != null],
        // #193: more damage the more hurt the target (Kona, War Dog: 100); 0 = none.
        ['injured_bonus', 'Vs injured %', 5, 0, 300, i => i.fights && i.injured_bonus != null],
        ['speed',  'Speed',         0.01, 0,      10,    i => i.moves],
        ['los',    'Line of sight', 1,    0,      100,   () => true],
        // Population taken (#121): 0.5 as the Karambit Warrior, 2 as the Sannahya.
        ['pop',    'Population',    0.5,  0,      100,   i => i.pop != null],
        // #138: % of melee damage sent back to the attacker (Lamellar Armor: 25).
        ['reflect', 'Reflects melee %', 1, 0,  100,   i => i.kind === 'unit'],
        // #139: seconds a Monk needs before it can convert this unit (War Elephant: 2).
        ['convert_resist', 'Conversion delay (s)', 1, 0, 100, i => i.kind === 'unit' && !i.no_convert],
    ];
    // The whole meaning, on hover, where the label is short to keep the rows even.
    const STAT_TIPS = {
        reflect: 'Melee damage reflected back to the attacker, in percent (Lamellar Armor: 25)',
        convert_resist: 'Seconds a Monk must spend before it can convert this unit (War Elephant: 2)',
        attack_delay: 'Seconds into the attack animation before the shot leaves',
        min_range: 'Minimum range: too close and it can\'t attack',
        accuracy: 'Chance each shot hits its target, in percent (Archer: 80)',
        injured_bonus: 'Deals more damage the more hurt its target is, up to this much more (Kona, War Dog: 100). 0 takes it away',
        proj_speed: 'How fast its shots fly: faster is harder to dodge (an arrow: 7, a Mangonel\'s rock: 4.5)',
    };
    // The game's stat icons (static/icons/properties, as on the review step).
    const STAT_ICON = { hp: 'heart', attack: 'attack', melee: 'armor', pierce: 'pierce_armor',
                        range: 'range', min_range: 'range', reload: 'reload_time', attack_delay: 'reload_time', speed: 'speed',
                        accuracy: 'fa-solid fa-crosshairs', proj_speed: 'fa-solid fa-angles-right',
                        injured_bonus: 'fa-solid fa-droplet',
                        los: 'line_of_sight', pop: 'fa-solid fa-people-group', reflect: 'fa-solid fa-rotate-left',
                        convert_resist: 'fa-solid fa-hand-sparkles' };
    const statIcon = f => STAT_ICON[f].startsWith('fa-')
        ? `<i class="${STAT_ICON[f]}" style="font-size:.8rem;opacity:.8"></i>`
        : `<img src="/static/icons/properties/${STAT_ICON[f]}.png" alt="">`;

    let edits = { unit_edits: {}, tech_edits: {}, added_lines: [], building_upgrades: [] };
    let panel = null;
    let current = null;          // { item, element_height }
    const infoCache = {};        // "kind:id" -> node-info response (a promise)
    const unitNames = {};        // unit id -> name, for "From the Knight edit"
    const upgradeOf = {};        // unit id -> upgrade tech id (learned from node-info)
    const stepsCache = {};       // unit id -> /api/builder/tree-steps response (a promise)
    let lastFill = null;         // { body, inf, kind } — what treeChanged() refills

    const clone = o => JSON.parse(JSON.stringify(o || {}));
    const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

    function kindOf(item) {
        return item.use_type === 'Tech' ? 'tech' : item.use_type === 'Building' ? 'building' : 'unit';
    }

    function datQuery() {
        const p = window.getDatPath ? window.getDatPath() : '';
        return p ? `&dat_path=${encodeURIComponent(p)}` : '';
    }

    async function info(kind, id) {
        const key = `${kind}:${id}`;
        if (!infoCache[key]) {
            infoCache[key] = fetch(`/api/builder/node-info?kind=${kind}&id=${id}${datQuery()}`)
                .then(r => r.json())
                .then(r => { if (kind !== 'tech' && r && r.name) unitNames[id] = r.name; return r; })
                .catch(() => ({ status: 'error' }));
        }
        return infoCache[key];
    }

    // ── edit bookkeeping ────────────────────────────────────────────────────
    // An added line's tier is keyed "a<line>.<tier>" and its upgrade
    // "a<line>.<tier>u" (added_lines.py); its edits live on the line itself,
    // so the same panel code edits a tier as it edits a vanilla unit.
    const ADDED_KEY = /^a(\d+)\.(\d+)(u?)$/;
    function addedRef(id) {
        const m = ADDED_KEY.exec(String(id));
        if (!m) return null;
        const line = edits.added_lines.find(l => l.id === +m[1]);
        const tier = line && line.tiers[+m[2]];
        return tier ? { line, n: +m[2], tier, up: !!m[3] } : null;
    }

    // A unique unit's tier (#202): "uu.0" / "uu.1" (its Elite), "su.*" for the
    // second; its Elite upgrade "uu.1u".  Its edits live on the draft's unique
    // unit (builder.js window.efUU), so the same panel code edits it.
    const UU_KEY = /^(uu|su)\.([01])(u?)$/;
    function uuRef(id) {
        const m = UU_KEY.exec(String(id));
        return m ? { slot: m[1] === 'su' ? 'second_uu' : 'unique_unit', n: +m[2], up: !!m[3] } : null;
    }
    const uuKey = (slot, n) => `${slot === 'second_uu' ? 'su' : 'uu'}.${n}`;

    function unitEdit(id) {
        const uref = uuRef(id);
        if (uref) return window.efUU ? window.efUU.tierEdit(uref.slot, uref.n) : {};
        const ref = addedRef(id);
        if (ref) return Object.assign({}, ref.tier.edits || {}, ref.tier.name ? { name: ref.tier.name } : {});
        return edits.unit_edits[String(id)] || {};
    }

    // A renamed unit's name (civ_overrides._apply_unit_names), or '' for the
    // game's.  The tree's labels and tooltip read it too (main.js _nodeName).
    // The civ's unique unit (the Castle's UniqueUnit node) is named on its own
    // wizard step; regional units share the node type and can be renamed.
    function canRename(item) {
        if (item.uu) return item.uu.n === 0;              // the Elite is "Elite <name>"
        return kindOf(item) === 'unit'
            && !(item.node_type === 'UniqueUnit' && /_82$/.test(item.id));
    }
    function nameOf(item) {
        if (item.uu) return window.efUU ? window.efUU.name(item.uu.slot, item.uu.n) : '';   // the pane's name row: uu tiers
        if (item.added) return tierName(item.node_id);
        return canRename(item) ? (unitEdit(item.node_id).name || '') : '';
    }
    function techEdit(id) {
        const uref = uuRef(id);
        if (uref) return window.efUU ? window.efUU.upgrade(uref.slot) : {};
        const ref = addedRef(id);
        if (ref) return ref.tier.upgrade || {};
        return edits.tech_edits[String(id)] || {};
    }

    function setUnitField(id, field, value) {
        const uref = uuRef(id);
        if (uref) { window.efUU?.setTierField(uref.slot, uref.n, field, value); return; }
        const ref = addedRef(id);
        if (ref) {
            if (field === 'name') ref.tier.name = value || '';
            else {
                const e = Object.assign({}, ref.tier.edits);
                if (value === null || value === undefined) delete e[field];
                else e[field] = value;
                if (Object.keys(e).length) ref.tier.edits = e;
                else delete ref.tier.edits;
            }
            return;
        }
        const k = String(id);
        const e = Object.assign({}, edits.unit_edits[k]);
        if (value === null || value === undefined) delete e[field];
        else e[field] = value;
        if (Object.keys(e).length) edits.unit_edits[k] = e;
        else delete edits.unit_edits[k];
    }

    function setTechField(id, field, value) {
        const uref = uuRef(id);
        if (uref) { window.efUU?.setUpgrade(uref.slot, field, value); return; }
        const ref = addedRef(id);
        if (ref) {
            const e = Object.assign({}, ref.tier.upgrade);
            if (value === null || value === undefined) delete e[field];
            else e[field] = value;
            if (Object.keys(e).length) ref.tier.upgrade = e;
            else delete ref.tier.upgrade;
            return;
        }
        const k = String(id);
        const e = Object.assign({}, edits.tech_edits[k]);
        if (value === null || value === undefined) delete e[field];
        else e[field] = value;
        if (Object.keys(e).length) edits.tech_edits[k] = e;
        else delete edits.tech_edits[k];
    }

    // Every unit's ancestors and upgrade tech, loaded once (/api/builder/tree-lines)
    // so a node changed through its line is marked before it is ever opened.
    let lines = { before: {}, upgrade: {} };
    const known = {};            // node id -> [item, element_height], for redecorate()

    function loadLines() {
        const dat = window.getDatPath ? window.getDatPath() : '';
        fetch('/api/builder/tree-lines?dat_path=' + encodeURIComponent(dat))
            .then(r => r.json())
            .then(r => {
                if (r.status !== 'ok') return;
                lines = r;
                // A tree line's later units are drawn at its other buildings
                // once the tree knows the line ("Also train at").
                if (Object.values(edits.unit_edits).some(e => (e.also_at || []).length)) window._ttRelayout?.();
                else redecorate();
            })
            .catch(() => {});
    }

    // Edited = its own edit, its upgrade tech's, or a cost / train time it
    // inherits from an edited ancestor (the build's _flow_down).
    function isEdited(item) {
        if (item.add) return false;
        if (item.added) {
            const ref = addedRef(item.node_id);
            if (!ref) return false;
            const repUp = ref.line.replaces != null && ref.n === 0 ? lines.upgrade[ref.line.replaces] : undefined;
            return !!(ref.tier.edits || ref.tier.upgrade || (repUp !== undefined && edits.tech_edits[String(repUp)]));
        }
        const kind = kindOf(item);
        if (kind === 'tech') return !!edits.tech_edits[String(item.node_id)];
        if (edits.unit_edits[String(item.node_id)]) return true;
        const up = upgradeOf[item.node_id] ?? lines.upgrade[item.node_id];
        if (up !== undefined && edits.tech_edits[String(up)]) return true;
        return (lines.before[item.node_id] || []).some(a => {
            const e = unitEdit(a);
            return e.cost !== undefined || e.train !== undefined;
        });
    }

    function costEqual(a, b) {
        return RES.every(r => (a[r] || 0) === (b[r] || 0));
    }

    function costText(c) {
        const parts = RES.filter(r => c[r]).map(r => `${c[r]} ${RES_LABEL[r].toLowerCase()}`);
        return parts.length ? parts.join(', ') : 'free';
    }

    // The cost a unit really gets: its own edit, else the latest edited
    // ancestor's (the build's _flow_down), else the game's.
    function effectiveCost(inf) {
        const own = unitEdit(inf.id).cost;
        if (own) return { cost: own, from: null };
        for (const anc of inf.line_before || []) {
            const c = unitEdit(anc).cost;
            if (c) return { cost: c, from: anc };
        }
        return { cost: inf.cost, from: undefined };
    }

    function effectiveTrain(inf) {
        const own = unitEdit(inf.id).train;
        if (own !== undefined) return { train: own, from: null };
        for (const anc of inf.line_before || []) {
            const t = unitEdit(anc).train;
            if (t !== undefined) return { train: t, from: anc };
        }
        return { train: inf.train, from: undefined };
    }

    function clamp(v, lo, hi, step) {
        if (!Number.isFinite(v)) return null;
        v = Math.min(Math.max(v, lo), hi);
        return step >= 1 ? Math.round(v) : Math.round(v * 1000) / 1000;
    }

    // ── tree decoration ─────────────────────────────────────────────────────
    function decorate(item, element_height) {
        known[item.id] = [item, element_height];
        window._ttRelabel?.(item, element_height);
        lookImage(item);
        linkBadge(item, element_height);
        const id = `${item.id}_edited`;
        document.getElementById(id)?.remove();
        if (!isEdited(item)) return;
        const group = document.getElementById(item.id);
        if (!group) return;
        const ns = 'http://www.w3.org/2000/svg';
        const dot = document.createElementNS(ns, 'circle');
        dot.setAttribute('id', id);
        dot.setAttribute('class', 'tt-edited-dot');
        dot.setAttribute('cx', item.x + element_height - 7);
        dot.setAttribute('cy', item.y + 7);
        dot.setAttribute('r', 5);
        // Below the overlay, so clicks still reach the node.
        const overlay = document.getElementById(`${item.id}_overlay`);
        group.insertBefore(dot, overlay);
    }

    // A unit wearing another civ's or unit's look shows that picture on the tree.
    function lookImage(item) {
        if (item.added || item.add || kindOf(item) !== 'unit') return;
        const img = document.getElementById(`${item.id}_img`);
        if (!img) return;
        const skin = unitEdit(item.node_id).skin;
        const wear = unitEdit(item.node_id).appearance;
        if (!img.dataset.own) img.dataset.own = img.getAttribute('href') || img.getAttribute('xlink:href') || '';
        const set = url => { img.setAttribute('href', url); img.setAttributeNS('http://www.w3.org/1999/xlink', 'href', url); };
        if (!skin && wear != null) return set(lookImg(wear, unitEdit(item.node_id).appearance_civ));
        if (!skin) {
            if ((img.getAttribute('href') || '') !== img.dataset.own) set(img.dataset.own);
            return;
        }
        info('unit', item.node_id).then(inf => {
            const s = (inf && inf.skins || []).find(x => x.civ === unitEdit(item.node_id).skin);
            if (s) set(skinIcon(item.node_id, s));
        });
    }

    // "Also train at": a chain at the bottom left of every node of the unit.
    function linkBadge(item, element_height) {
        const id = `${item.id}_linked`;
        document.getElementById(id)?.remove();
        if (!(item.linked || hasAlsoAt(item))) return;
        const group = document.getElementById(item.id);
        if (!group) return;
        const ns = 'http://www.w3.org/2000/svg';
        const g = document.createElementNS(ns, 'g');
        g.setAttribute('id', id);
        g.setAttribute('class', 'tt-link-badge');
        const cx = item.x + 8, cy = item.y + element_height - 8;
        g.innerHTML = `<title>${item.linked ? `Also trained here: the same unit as at the ${esc(item.linked.homeName)}`
            : 'Also trained at another building'}</title>
            <circle cx="${cx}" cy="${cy}" r="7"></circle>
            <g transform="rotate(-45 ${cx} ${cy})">
                <rect x="${cx - 5.5}" y="${cy - 2}" width="6" height="4" rx="2"></rect>
                <rect x="${cx - 0.5}" y="${cy - 2}" width="6" height="4" rx="2"></rect></g>`;
        group.insertBefore(g, document.getElementById(`${item.id}_overlay`));
    }

    function redecorate() {
        for (const [item, eh] of Object.values(known)) decorate(item, eh);
    }

    function markSelected(item) {
        document.querySelectorAll('.node.tt-selected').forEach(n => n.classList.remove('tt-selected'));
        document.querySelectorAll('.node.tt-twin').forEach(n => n.classList.remove('tt-twin'));
        if (item) document.getElementById(item.id)?.classList.add('tt-selected');
        // The same unit drawn at its other buildings ("Also train at").
        if (item && item.node_id !== undefined && (item.use_type === 'Unit')) {
            for (const [other] of Object.values(known)) {
                if (other.id !== item.id && other.use_type === 'Unit' && String(other.node_id) === String(item.node_id)
                        && (other.linked || item.linked)) {
                    document.getElementById(other.id)?.classList.add('tt-twin');
                }
            }
        }
    }

    // ── "with cards" and "fully upgraded" ───────────────────────────────────
    // The server builds the civ once per set of cards (~15 s, started when the
    // tech tree step opens), with every tree tech switched on, and sends each
    // unit's tech steps tagged with the tree tech they come from.  They replay
    // here onto whatever is typed, minus the techs the live tree has off, so
    // the numbers follow every edit and every click instantly.
    function stepsRequest(id) {
        return fetch('/api/builder/tree-steps', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ draft: window.getDraft ? window.getDraft() : {},
                                   dat_path: window.getDatPath ? window.getDatPath() : '', id }),
        }).then(r => r.json()).catch(() => ({ status: 'error' }));
    }

    function steps(id) {
        if (!stepsCache[id]) {
            stepsCache[id] = stepsRequest(id).then(r => {   // don't keep a failure
                if (!r || r.status !== 'ok') delete stepsCache[id];
                return r;
            });
        }
        return stepsCache[id];
    }

    function replay(v, list) {
        for (const s of list) {
            v = s.op === 'set' ? s.v : s.op === 'add' ? v + s.v : v * s.v;
            if (s.r === 'round') v = Math.round(v);
            else if (s.r === 'trunc') v = Math.trunc(v);
        }
        return v;
    }

    const fmt = v => String(Math.round(v * 100) / 100);
    const stepText = s => `${s.op === 'set' ? '= ' + fmt(s.v) : s.op === 'add' ? (s.v >= 0 ? '+' : '−') + fmt(Math.abs(s.v))
        : '×' + fmt(s.v)}  ${s.source}${s.card ? ' (card)' : ''}`;

    // One stat: "→ 40 with cards · 52 fully upgraded", each part only when it
    // changes something.  Not focusable, so Tab skips it.
    function fuLine(now, list, cardList = list.filter(s => s.card), wc, full) {
        if (wc === undefined) wc = replay(now, cardList);
        if (full === undefined) full = replay(now, list);
        const parts = [];
        if (fmt(wc) !== fmt(now)) parts.push(`<b>${fmt(wc)}</b> with cards`);
        if (fmt(full) !== fmt(wc)) parts.push(`<b>${fmt(full)}</b> fully upgraded`);
        return { html: parts.length ? '→ ' + parts.join(' · ') : '', title: list.map(stepText).join('\n') };
    }

    function setFu(el, line) {
        el.innerHTML = line.html;
        el.title = line.html ? line.title : '';
    }

    // A step from a tree tech counts while that tech is ticked, or while a
    // ticked node needs it — the build keeps such a prerequisite (the Hand
    // Cannoneer keeps Chemistry).  `needs` comes with every steps answer.
    function liveTechs(needs) {
        const on = new Set(_localtree.techs);
        const add = k => (needs[k] || []).forEach(t => on.add(t));
        _localtree.techs.forEach(t => add('t' + t));
        _localtree.units.concat(_localtree.buildings).forEach(u => add('u' + u));
        return on;
    }

    async function fillUpgrades(body, inf, kind) {
        lastFill = { body, inf, kind };
        const status = body.querySelector('#tt-insp-fu-status');
        const res = await steps(inf.id);
        if (!current || !body.isConnected) return;
        if (!res || res.status !== 'ok') {
            if (status) status.textContent = '';
            return;
        }
        if (status) status.textContent = '';
        const on = liveTechs(res.needs || {});
        const live = list => list.filter(s => !s.node || on.has(s.node));
        const all = live(res.steps || []);
        const of = key => all.filter(s => s.key === key);
        const e = unitEdit(inf.id);

        body.querySelectorAll('[data-fu]').forEach(el => {
            const key = el.dataset.fu;
            if (key === 'train') {
                const now = effectiveTrain(inf).train;
                const t = of('train'), rate = res.train || { rate: 1, steps: [] };
                rate.steps = live(rate.steps);
                const card = l => l.filter(s => s.card);
                const wc = replay(now, card(t)) / replay(rate.rate, card(rate.steps));
                const full = replay(now, t) / replay(rate.rate, rate.steps);
                setFu(el, fuLine(now, t.concat(rate.steps), null, wc, full));
            } else if (key === 'cost') {
                const now = effectiveCost(inf).cost;
                const calc = pick => Object.fromEntries(RES.map(r =>
                    [r, replay(now[r] || 0, pick(of(`cost:${r}`)))]));
                const wc = calc(l => l.filter(s => s.card)), full = calc(l => l);
                const list = RES.flatMap(r => of(`cost:${r}`).map(s => Object.assign({}, s,
                    { source: `${RES_LABEL[r]}: ${s.source}` })));
                const parts = [];
                if (!costEqual(wc, now)) parts.push(`<b>${esc(costText(wc))}</b> with cards`);
                if (!costEqual(full, wc)) parts.push(`<b>${esc(costText(full))}</b> fully upgraded`);
                setFu(el, { html: parts.length ? '→ ' + parts.join(' · ') : '', title: list.map(stepText).join('\n') });
            } else if (key.startsWith('bonus:')) {
                const cls = key.slice(6);
                const base = (inf.bonus || []).find(b => String(b.cls) === cls);
                const now = (e.bonus && e.bonus[cls] !== undefined) ? e.bonus[cls] : (base ? base.amount : 0);
                setFu(el, fuLine(now, of(key)));
            } else {
                const now = e[key] !== undefined ? e[key] : inf[key];
                if (now === undefined || now === null) return;
                setFu(el, fuLine(now, of(key)));
            }
        });
    }

    // ── "+ Add Unit" lines ──────────────────────────────────────────────────
    const AGE_NAMES = ['Dark Age', 'Feudal Age', 'Castle Age', 'Imperial Age'];
    // Every military unit in the player's game, grouped (/api/builder/unit-catalog),
    // and the AI's unit lines (roles, /api/builder/add-unit-options).
    // failed: why it couldn't load ('no_dat', or the error's text); the picker says so.
    let catalog = { byId: {}, units: [], roles: [], loaded: false, failed: null };
    const lineInfoCache = {};     // "base:role" -> /api/builder/added-line-info
    const lookCache = {};         // base -> the looks it may wear

    // One of the app's unit lists.  Anything but status "ok" throws, so no
    // caller keeps a failed answer or waits for one that won't come.
    async function catalogJson(url) {
        const res = await fetch(url);
        const r = await res.json().catch(() => ({}));
        if (r.status !== 'ok') throw new Error(r.status === 'no_dat' ? 'no_dat' : r.error || `error ${res.status}`);
        return r;
    }

    function loadCatalog() {
        if (catalog.loading) return;
        catalog.loading = true;
        catalog.failed = null;
        Promise.all([
            catalogJson('/api/builder/unit-catalog?' + datQuery().slice(1)),
            catalogJson('/api/builder/add-unit-options?building=-1' + datQuery()),
        ]).then(([units, opts]) => {
            catalog.loading = false;
            catalog.units = units.units;
            for (const u of units.units) if (!u.skin) catalog.byId[u.id] = u;   // a Chronicles version shares its unit's id
            // A base saved before the catalog had it (or one it now dedupes away).
            for (const b of (opts.other || [])) if (!catalog.byId[b.id]) catalog.byId[b.id] = Object.assign({ art: true }, b);
            catalog.roles = opts.roles || [];
            catalog.loaded = true;
            // Labels and pictures of added lines come from here.
            if (edits.added_lines.length) window._ttRelayout?.();
        }).catch(e => {
            catalog.loading = false;
            if (!catalog.loaded) catalog.failed = e.message || 'unknown error';
        });
    }

    // What the picker shows instead of units when they couldn't be loaded.
    function catalogFailHtml(why, retry) {
        const say = why === 'no_dat'
            ? `Empire Forge can't find your game file, so it has no units to list. In step 1, set the path to
               <code>empires2_x2_p1.dat</code>, then try again.`
            : `Empire Forge couldn't read your game's units. Check that the app is still running, then try again.
               <div class="text-muted mt-1">${esc(why)}</div>`;
        return `<div class="small" role="alert" style="grid-column:1/-1">${say}
            ${retry ? '<div class="mt-2"><button type="button" class="btn btn-sm btn-outline-secondary" id="tt-pick-retry">Try again</button></div>' : ''}</div>`;
    }

    function looksFor(base) {
        if (!lookCache[base]) {
            lookCache[base] = catalogJson(`/api/builder/unit-catalog?look_for=${base}${datQuery()}`)
                .then(r => r.units || []).catch(() => { delete lookCache[base]; return []; });
        }
        return lookCache[base];
    }

    const suggestCache = {};
    // The game's own units a "+" can add as themselves (added_lines.real_units),
    // every building's, loaded once; the tree redraws when they arrive.
    // With them, the game's own units that take a line's place
    // (added_lines.real_replacements: the Savar for the Paladin).
    let realList = null, realLoading = null, realReps = [];
    function realUnits() {
        if (realList) return realList;
        if (!realLoading) {
            realLoading = catalogJson(`/api/builder/unit-catalog?real_for=all${datQuery()}`)
                .then(r => {
                    realList = r.real || [];
                    realReps = r.replacements || [];
                    if (realList.length || realReps.length) window._ttRelayout?.();
                    return realList;
                }).catch(() => { realLoading = null; return []; });      // asked again next time
        }
        return [];
    }
    function realReplacements() {
        realUnits();
        return realReps;
    }
    // The game's units that can take this unit's place, not already picked.
    async function replacementsFor(nodeId) {
        realUnits();
        if (!realList) await realLoading;
        return realReps.filter(r => r.replaces.includes(nodeId) && !_localtree.units.includes(r.base));
    }
    // A replacement in: its units into the tree, the ones it replaces out.
    function pickReplacement(r) {
        window._ttSetTreeUnits?.(r.units, r.replaces);
        current = null;
        mount(panel);
    }
    async function realFor(building) {
        realUnits();
        const all = realList || await realLoading;
        return (all || []).filter(r => r.building === building);
    }
    function addReal(r) {
        window._ttSetTreeUnits?.(r.units, []);
    }

    // tier: for a tier of an added line, which has no tree node to leave the
    // game's own upgrades to (added_lines.suggested_upgrades).
    function suggestionsFor(from, tier = false) {
        const key = `${from}${tier ? ':tier' : ''}`;
        if (!suggestCache[key]) {
            suggestCache[key] = catalogJson(`/api/builder/unit-catalog?suggest_for=${from}${tier ? '&tier=1' : ''}${datQuery()}`)
                .then(r => r.suggested || []).catch(() => { delete suggestCache[key]; return []; });
        }
        return suggestCache[key];
    }

    function lineInfo(base, role, from) {
        const key = `${base}:${role ?? ''}:${from ?? ''}`;
        if (!lineInfoCache[key]) {
            lineInfoCache[key] = fetch(`/api/builder/added-line-info?base=${base}`
                    + (role !== null && role !== undefined ? `&role=${role}` : '')
                    + (from !== null && from !== undefined ? `&from=${from}` : '') + datQuery())
                .then(r => r.json()).catch(() => ({ status: 'error' }));
        }
        return lineInfoCache[key];
    }

    function baseName(id) { return (catalog.byId[id] || {}).name || `unit ${id}`; }
    function baseIcon(id) { return (catalog.byId[id] || {}).icon; }
    // A unit's picture: the tree's own art when it has some, else the game's
    // icon read from the player's install (heroes, scenario units).
    function unitImage(id) {
        const u = catalog.byId[id];
        if (u && u.art) return `${_imgroot}/Unit/${u.icon}.png`;
        return `/api/unit-icon/${id}?${datQuery().slice(1)}`;
    }
    // added_lines.tier_bases: the unit each tier copies — its own, else the
    // tier before's (Norse Warrior, Berserk, Elite Berserk).
    function tierBases(line) {
        const out = [];
        let cur = line.base;
        for (const t of line.tiers) { if (t.base != null) cur = t.base; out.push(cur); }
        return out;
    }
    function tierBase(line, n) { return tierBases(line)[n ?? 0]; }
    // The first tier of the run copying the same unit as tier n.
    function runStart(bases, n) {
        let s = n;
        while (s > 0 && bases[s - 1] === bases[n]) s--;
        return s;
    }
    function runLength(bases, n) {
        const s = runStart(bases, n);
        let e = s;
        while (e + 1 < bases.length && bases[e + 1] === bases[s]) e++;
        return e - s + 1;
    }
    // What a line's nodes show: its look's picture when it wears one.
    // A tier may wear its own look (the Halberdier after a Heavy Pikeman); a
    // tier of another unit wears that unit's, not the line's look.
    // A Chronicles civ's version of a unit (#145, added_lines.chronicles_versions):
    // the catalog row a line with `skin` takes its names and pictures from.
    function skinRow(id, civ) {
        return civ ? (catalog.units || []).find(u => u.id === id && u.skin === civ) : null;
    }
    // A line's unit as the line shows it: its Chronicles name when it has one
    // (the build names it from the game: "Mangonel", not "Mangonel (Achaemenids)").
    function lineUnitName(line, id) {
        const r = skinRow(id, line.skin);
        return r ? r.name.replace(` (${line.skin})`, '') : baseName(id);
    }
    // A look: a unit, or one civ's version of it (appearance_civ, #159: the
    // Gastraphetoros is the Athenians' Hand Cannoneer).
    function lookEntry(id, civ) {
        return civ ? (catalog.units || []).find(u => u.id === id && u.skin === civ) : catalog.byId[id];
    }
    function lookName(id, civ) { const r = lookEntry(id, civ); return r ? r.name : `unit ${id}`; }
    function lookImg(id, civ) {
        const r = civ ? lookEntry(id, civ) : null;
        return r ? `/api/unit-icon/${id}?civ=${r.civ_index}&${datQuery().slice(1)}` : unitImage(id);
    }
    function looksHave(looks, id, civ) { return looks.some(l => l.id === id && (l.skin || null) === (civ || null)); }
    function lineImage(line, n) {
        const t = n != null ? line.tiers[n] : null;
        const own = t ? t.appearance : null;
        const b = tierBase(line, n);
        const civ = line.skin ? (catalog.units || []).find(u => u.skin === line.skin) : null;
        if (own == null && civ && (b !== line.base || line.appearance == null)) {
            return `/api/unit-icon/${b}?civ=${civ.civ_index}&${datQuery().slice(1)}`;
        }
        if (own != null) return lookImg(own, t.appearance_civ);
        return b === line.base && line.appearance != null ? lookImg(line.appearance, line.appearance_civ) : unitImage(b);
    }
    function tierIcon(line, n) { return baseIcon(tierBase(line, n)); }

    // added_lines.default_names: tier 1 the base's (or tier 1's own) name,
    // the last "Elite …", any between "Veteran …" / "Heavy …".
    // A line of Monks climbs added_lines.HOLY_LADDER instead (#139).
    const HOLY_LADDER = ['Acolyte', 'Monk', 'Enlightened Monk', 'Ascended Monk'];
    function defaultNames(stem, n) {
        if (HOLY_LADDER.includes(stem) && n <= HOLY_LADDER.length) return HOLY_LADDER.slice(0, n);
        if (n === 1) return [stem];
        const mid = ['Veteran', 'Heavy'].slice(0, n - 2);
        return [stem, ...mid.map(m => `${m} ${stem}`), `Elite ${stem}`];
    }
    // added_lines.extension_names: the next title the unit hasn't got —
    // Halberdier -> Elite Halberdier, Elite Skirmisher -> Imperial Skirmisher.
    const EXTEND_PREFIXES = ['Elite', 'Imperial', 'Royal', 'Legendary'];
    function extensionNames(fromName, n) {
        if (HOLY_LADDER.includes(fromName)) {
            const rest = HOLY_LADDER.slice(HOLY_LADDER.indexOf(fromName) + 1);
            if (rest.length >= n) return rest.slice(0, n);
        }
        const words = fromName.split(' ');
        const stem = words.filter(w => !EXTEND_PREFIXES.includes(w)).join(' ') || fromName;
        const free = EXTEND_PREFIXES.filter(p => !words.includes(p));
        const out = free.slice(0, n).map(p => `${p} ${stem}`);
        for (let i = free.length + 1; out.length < n; i++) out.push(`${stem} ${i}`);
        return out;
    }
    function defaultTierName(ref) {
        const { line, n } = ref;
        // A tier of another unit starts a run of its own, named for that unit.
        const bases = tierBases(line);
        const k0 = runLength(bases, 0);
        if (n >= k0) {
            const s = runStart(bases, n);
            return defaultNames(line.tiers[s].name || lineUnitName(line, bases[s]), runLength(bases, n))[n - s];
        }
        if (line.replaces != null) return line.tiers[0].name || baseName(line.base);
        if (line.from != null) {
            // Named for its unit when that isn't the one extended (Houfnice).
            const first = line.tiers[0].name || (line.base !== line.from ? baseName(line.base) : '');
            if (first) return n ? extensionNames(first, k0 - 1)[n - 1] : first;
            return extensionNames(baseName(line.from), k0)[n];
        }
        const stem = line.tiers[0].name || lineUnitName(line, line.base);
        return defaultNames(stem, k0)[n];
    }
    function tierName(key) {
        const ref = addedRef(key);
        return ref ? (ref.tier.name || defaultTierName(ref)) : '';
    }
    // What the tree's hover shows for a tier: the base with every edit up to
    // this tier carried on (as renderAdded), the line's description or the
    // base's, and for a later tier the upgrade into it.
    async function addedTip(key) {
        const ref = addedRef(key);
        if (!ref) return null;
        const { line, n, tier } = ref;
        const [base, defs] = await Promise.all([info('unit', tierBase(line, n)), lineInfo(line.base, line.role, line.from)]);
        if (!base || base.status !== 'ok') return { name: tierName(key), desc: line.description || '' };
        const carried = {};
        for (let i = runStart(tierBases(line), n); i <= n; i++) Object.assign(carried, line.tiers[i].edits || {});
        const stat = f => carried[f] !== undefined ? carried[f] : base[f];
        let upgrade = null;
        if (n || line.from != null) {
            const def = tierUpgradeDefault(defs, line, n);
            const own = tier.upgrade || {};
            upgrade = {
                cost: own.cost || (def && def.cost) || null,
                time: own.time !== undefined ? own.time : def && def.time,
            };
        }
        return {
            name: tierName(key),
            replaces: line.replaces != null && n === 0 ? baseName(line.replaces) : null,
            after: line.replaces != null && n > 0 ? tierName(`a${line.id}.0`) : null,
            age: tier.age, n, of: line.tiers.length,
            cost: Object.assign({ food: 0, wood: 0, stone: 0, gold: 0 }, base.cost, carried.cost || {}),
            hp: stat('hp'), attack: base.fights ? stat('attack') : null,
            melee: stat('melee'), pierce: stat('pierce'),
            range: base.fights ? stat('range') : null,
            desc: line.description || base.desc || '',
            upgrade,
        };
    }

    // The default upgrade for tier n: its age's, and for a second tier in one
    // age that age's second (added-line-info upgrades_seq; the build agrees).
    function tierUpgradeDefault(defs, line, n) {
        if (!defs || defs.status !== 'ok') return null;
        const age = line.tiers[n].age;
        const same = line.tiers.slice(0, n).filter(t => t.age === age).length;
        const seq = (defs.upgrades_seq || {})[String(age)] || [];
        return seq[Math.min(same, seq.length - 1)] || defs.upgrades[String(age)] || null;
    }

    function tierItemId(line, n) { return `Unit_a${line.id}_${n}_${line.building}`; }

    // A line changed shape (a tier, an age, the base): save, redraw the tree,
    // and open `selectId` (a tier's tree id) once it is drawn.
    function relayout(selectId) {
        if (selectId) current = { item: { id: selectId }, element_height: current?.element_height };
        window._ttCommit?.();
        window._ttRelayout?.();
    }

    // ── "Also train at" (added_lines.apply_also_train_at) ───────────────────
    // The same unit from more buildings, Anarchy-style.  A tree line keeps it
    // on its first unit (the Knight for the whole Knight line), an added line
    // on the line; the tree draws the unit again there (main.js
    // _applyAlsoTrainAt) as a linked node, which opens this same unit.
    function lineHead(id) {
        const b = lines.before[id] || [];
        return b.length ? b[b.length - 1] : +id;
    }
    function lineOf(head) {
        return [head, ...Object.keys(lines.before).filter(k => (lines.before[k] || []).includes(head)).map(Number)];
    }
    // {list, home, set(list), monk: offer "Counts as a Monk", asMonk, setMonk} for a node.
    function alsoAtOf(item) {
        const ref = item.added ? addedRef(item.node_id) : null;
        if (ref) {
            const { line } = ref;
            if (line.from != null || line.replaces != null) return null;     // it follows its unit
            return {
                list: line.also_at || [], home: line.building, whole: null,
                set(v) {
                    if (v.length) line.also_at = v; else delete line.also_at;
                    if (!_monastery(line.building) && !v.some(_monastery)) delete line.as_monk;
                },
                monk: tierBases(line).some(b => (catalog.byId[b] || {}).cls !== 18),
                asMonk: line.as_monk !== false,
                setMonk(on) { if (on) delete line.as_monk; else line.as_monk = false; },
            };
        }
        if (kindOf(item) !== 'unit' || item.use_type !== 'Unit' || item.uu) return null;
        const head = lineHead(item.node_id);
        const e = unitEdit(head);
        return {
            list: e.also_at || [], home: item.linked ? item.linked.home : item.building_id, head,
            whole: lineOf(head).length > 1 ? baseName(head) : null,
            set(v) {
                setUnitField(head, 'also_at', v.length ? v : null);
                if (!v.some(_monastery)) setUnitField(head, 'as_monk', null);
            },
            monk: true, asMonk: e.as_monk !== false,
            setMonk(on) { setUnitField(head, 'as_monk', on ? null : false); },
        };
    }
    function hasAlsoAt(item) {
        const a = item.add || item.uu || item.bupgrade ? null : alsoAtOf(item);
        return !!(a && a.list.length);
    }
    function alsoAtHtml(item) {
        const a = alsoAtOf(item);
        const offer = a && window._ttAlsoBuildings ? window._ttAlsoBuildings(a.home) : [];
        if (!a || (!offer.length && !a.list.length)) return '';
        const names = Object.fromEntries(offer.map(b => [b.id, b.name]));
        const nameOf = id => names[id] || baseName(id);
        const free = offer.filter(b => !a.list.includes(b.id));
        const ref = item.added ? addedRef(item.node_id) : null;
        const homeName = window._ttBuildingName?.(a.home) || 'its own building';
        return `<div class="tt-insp-section">Also train at</div>
            ${a.list.length ? `<div class="tt-insp-chips">${a.list.map(id => `<span class="tt-insp-chip">
                <i class="fa-solid fa-link"></i>${esc(nameOf(id))}
                <button type="button" class="tt-insp-x" data-also-drop="${id}" title="Not trained at the ${esc(nameOf(id))}">×</button></span>`).join('')}</div>` : ''}
            ${free.length ? `<div class="tt-insp-bonus-add"><select id="tt-also-add">
                <option value="">${a.list.length ? 'And at…' : 'Add a building…'}</option>
                ${free.map(b => `<option value="${b.id}">${esc(b.name)}</option>`).join('')}</select></div>` : ''}
            <div class="tt-insp-note">The same unit, not a copy: its upgrades, bonuses and anything you change here
                reach it at every building${a.whole ? `, and the whole ${esc(a.whole)} line goes along` : ''}.
                ${ref ? 'Its upgrades can be researched at each one too, as the Elite Konnik is at the Krepost.'
                      : `Its upgrades stay at ${window._ttBuildingName?.(a.home) ? 'the ' : ''}${esc(homeName)}: they are the game's own, shared with every civ.`}</div>
            ${a.list.some(_monastery) && a.monk ? `<label class="tt-insp-include">
                <input type="checkbox" id="tt-also-as-monk" ${a.asMonk ? 'checked' : ''}>
                <span>Counts as a Monk</span></label>
            <div class="tt-insp-note">Gets the Monks' HP, speed and armour upgrades: Sanctity, Fervor, Orthodoxy and civ bonuses,
                as the Warrior Priest does, wherever it is trained. Not the ones for converting, such as Block Printing's range.</div>` : ''}`;
    }
    function wireAlsoAt(item) {
        const a = alsoAtOf(item);
        if (!a) return;
        const back = item.linked ? item.linked.homeId : item.id;
        panel.querySelector('#tt-also-add')?.addEventListener('change', e => {
            if (!e.target.value) return;
            a.set([...a.list, +e.target.value]);
            relayout(back);
        });
        panel.querySelectorAll('[data-also-drop]').forEach(b => b.addEventListener('click', () => {
            a.set(a.list.filter(x => x !== +b.dataset.alsoDrop));
            relayout(back);
        }));
        panel.querySelector('#tt-also-as-monk')?.addEventListener('change', e => {
            a.setMonk(e.target.checked);
            later();
        });
    }
    // A linked node says whose it is.
    function linkedNote(item) {
        if (!item.linked) return '';
        return `<div class="tt-insp-linked"><i class="fa-solid fa-link"></i><div>The same unit as at the
            <b>${esc(item.linked.homeName)}</b>: anything you change here changes it there too.</div></div>`;
    }

    // preset: a suggested upgrade (added_lines.suggested_upgrades) — its name,
    // stats, upgrade price and look go into the tier as ordinary edits.
    function addLine(building, age, base, from, replaces, preset) {
        const id = Math.max(0, ...edits.added_lines.map(l => l.id)) + 1;
        const line = { id, building, base, role: null, appearance: null, tiers: [{ age, name: '' }] };
        if (preset) {
            const t = line.tiers[0];
            if (preset.source === 'card') t.name = preset.name;
            if (preset.edits) t.edits = clone(preset.edits);
            if (preset.upgrade) t.upgrade = clone(preset.upgrade);
            if (preset.appearance != null) line.appearance = preset.appearance;
            if (preset.skin) line.skin = preset.skin;           // a Chronicles civ's version (#145)
        }
        if (from != null) line.from = from;
        if (replaces != null) line.replaces = replaces;
        edits.added_lines.push(line);
        relayout(tierItemId(line, 0));
    }

    // ── Your units (#150) ───────────────────────────────────────────────────
    // Added lines and line edits saved outside any civ (unit_library.py), to
    // add to another civ's tree.  A civ takes a copy, as it does a card.
    let savedUnits = null;                       // promise of the library's entries
    function loadSaved(force) {
        if (!savedUnits || force) {
            savedUnits = fetch('/api/unit-library').then(r => r.json()).then(r => r.units || []).catch(() => []);
        }
        return savedUnits;
    }
    async function saveUnit(entry, btn) {
        const was = btn.innerHTML;
        btn.disabled = true;
        const r = await fetch('/api/unit-library', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                     body: JSON.stringify(entry) }).catch(() => null);
        loadSaved(true);
        btn.innerHTML = r && r.ok ? '<i class="fa-solid fa-check me-1"></i>Saved to your units' : 'Couldn\'t save it';
        setTimeout(() => { if (btn.isConnected) { btn.innerHTML = was; btn.disabled = false; } }, 2500);
    }
    function lineEntry(line) {
        const { id, ...rest } = clone(line);
        return { kind: 'line', name: tierName(`a${line.id}.0`), line: rest };
    }
    // A saved line into this tree: where the "+" was (`building`), tier 1 in
    // `age` and the tiers after it keeping their distance, an age holding two
    // at most (civ_schema.norm_added_lines).
    function addSavedLine(entry, building, age, from, replaces) {
        const line = clone(entry.line);
        line.id = Math.max(0, ...edits.added_lines.map(l => l.id)) + 1;
        line.building = building;
        delete line.from; delete line.replaces;
        if (from != null) line.from = from;
        if (replaces != null) line.replaces = replaces;
        const shift = age - line.tiers[0].age;
        const per = {};
        line.tiers = line.tiers.map(t => ({ ...t, age: Math.min(4, Math.max(1, t.age + shift)) }))
            .filter(t => (per[t.age] = (per[t.age] || 0) + 1) <= 2);
        edits.added_lines.push(line);
        relayout(tierItemId(line, 0));
    }
    function savedSub(entry) {
        const ages = entry.line.tiers.map(t => AGE_NAMES[t.age - 1].replace(/ Age$/, ''));
        return `${entry.line.tiers.length} tier${entry.line.tiers.length === 1 ? '' : 's'} · ${ages.join(' → ')}`;
    }
    // A game line's changes as one entry: every unit's edits and its upgrade's.
    function editsEntry(id) {
        const ch = lineChanges(id);
        const units = lineUnits(id);
        const before = lines.before || {};
        const root = units.find(u => !(before[u] || []).length) ?? +id;
        return { kind: 'edits', name: `${baseName(root)} line`, unit: root,
                 unit_edits: Object.fromEntries(ch.unitKeys.map(k => [k, clone(edits.unit_edits[k])])),
                 tech_edits: Object.fromEntries(ch.techKeys.map(k => [k, clone(edits.tech_edits[k])])) };
    }
    function editsSummary(entry) {
        const n = Object.keys(entry.unit_edits).length, t = Object.keys(entry.tech_edits).length;
        return [n ? `${n} unit${n === 1 ? '' : 's'}` : '', t ? `${t} upgrade${t === 1 ? '' : 's'}` : ''].filter(Boolean).join(', ');
    }

    // ── The unit picker window ──────────────────────────────────────────────
    // One large window, like the wizard's unique-unit and hero pickers: every
    // military unit in the game, by group and kind, with a search.
    const GROUPS = [
        ['here', 'Trained here'], ['all', 'All'], ['standard', 'Standard'], ['regional', 'Regional'],
        ['unique', 'Unique'], ['chronicles', 'Chronicles'], ['scenario', 'Scenario'], ['hero', 'Heroes'],
    ];
    const GROUP_BADGE = { regional: ['R', 'vanilla'], unique: ['U', 'custom'], chronicles: ['C', 'chronicles'],
                          scenario: ['S', 'scenario'], hero: ['H', 'hero'] };
    const badge = g => GROUP_BADGE[g] ? `<span class="uu-badge uu-badge-${GROUP_BADGE[g][1]}">${GROUP_BADGE[g][0]}</span>` : '';
    const KINDS = [
        ['all', 'All kinds'], ['infantry', 'Infantry', [6, 35]], ['archers', 'Archers & gunpowder', [0, 36, 44]],
        ['cavalry', 'Cavalry', [12, 23, 47]], ['siege', 'Siege', [13, 55]], ['monks', 'Monks', [18]],
        ['ships', 'Ships', [2, 20, 21, 22]],
    ];
    // What the Castle's "+" offers: siege weapons and scorpions (the Kind filter's "Siege").
    let pickerEl = null, pickerModal = null;
    const pickerState = { group: null, kind: 'all', q: '' };

    function pickerShell() {
        // The wizard's unit preview lives in its <main>, which is hidden while
        // the tree is full screen: it opened at zero size, backdrop only.
        window._ttEnsureStyles?.();             // outside the tree too: the starting scout (#134)
        const preview = document.getElementById('modal-unit-preview');
        if (preview && preview.parentElement !== document.body) document.body.appendChild(preview);
        if (pickerEl) return pickerEl;
        pickerEl = document.createElement('div');
        pickerEl.className = 'modal fade tt-unit-picker';
        pickerEl.tabIndex = -1;
        pickerEl.setAttribute('aria-hidden', 'true');
        pickerEl.innerHTML = `<div class="modal-dialog modal-xl modal-dialog-centered modal-dialog-scrollable modal-fullscreen-lg-down">
            <div class="modal-content">
                <div class="modal-header">
                    <div><h5 class="modal-title" id="tt-pick-title"></h5>
                        <div class="small text-muted" id="tt-pick-sub"></div></div>
                    <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
                </div>
                <div class="modal-body">
                    <div class="d-flex flex-wrap align-items-center gap-2 mb-2">
                        <input type="search" id="tt-pick-search" class="form-control form-control-sm"
                            style="max-width:16rem" placeholder="Search units" aria-label="Search units" autocomplete="off">
                        <select id="tt-pick-kind" class="form-select form-select-sm" style="max-width:13rem" aria-label="Kind">
                            ${KINDS.map(([k, label]) => `<option value="${k}">${label}</option>`).join('')}</select>
                        <span id="tt-pick-count" class="text-muted small"></span>
                    </div>
                    <div id="tt-pick-saved" class="tt-pick-suggest mb-3" hidden>
                        <div class="tt-pick-suggest-head d-flex align-items-center gap-2">Your units
                            <span class="ms-auto"></span>
                            <button type="button" class="btn btn-sm btn-link p-0" id="tt-pick-saved-import">
                                <i class="fa-solid fa-file-import me-1"></i>Import a file…</button>
                            <a class="btn btn-sm btn-link p-0" id="tt-pick-saved-all" href="/api/unit-library/export">
                                <i class="fa-solid fa-download me-1"></i>Download all</a>
                            <a class="btn btn-sm btn-link p-0" href="/builder/units" target="_blank" rel="noopener">Manage your units</a>
                            <input type="file" accept=".json,application/json" id="tt-pick-saved-file" hidden></div>
                        <div class="tt-pick-saved-msg small text-muted" id="tt-pick-saved-msg"></div>
                        <div class="uu-grid tt-pick-grid" id="tt-pick-saved-grid"></div>
                    </div>
                    <div id="tt-pick-suggest" class="tt-pick-suggest mb-3" hidden>
                        <div class="tt-pick-suggest-head">Suggested</div>
                        <div class="uu-grid tt-pick-grid" id="tt-pick-suggest-grid"></div>
                    </div>
                    <div class="btn-group btn-group-sm flex-wrap mb-3" role="group" id="tt-pick-groups"></div>
                    <div class="uu-grid tt-pick-grid" id="tt-pick-grid"></div>
                </div>
                <div class="modal-footer small text-muted justify-content-start" id="tt-pick-foot">
                    ${badge('regional')} Regional · ${badge('unique')} Unique · ${badge('chronicles')} Chronicles ·
                    ${badge('scenario')} Scenario · ${badge('hero')} Hero<span class="tt-pick-heronote"> (trains like any unit here: no hero rules)</span> ·
                    Press <i class="fa-solid fa-play mx-1"></i> to see one move.
                </div>
            </div></div>`;
        document.body.appendChild(pickerEl);
        pickerModal = new bootstrap.Modal(pickerEl);
        pickerEl.addEventListener('show.bs.modal', () => document.body.classList.add('tt-picker-open'));
        pickerEl.addEventListener('hidden.bs.modal', () => document.body.classList.remove('tt-picker-open'));
        return pickerEl;
    }

    function cardStats(u) {
        const parts = [`<i class="fa-solid fa-heart"></i> ${u.hp}`];
        if (u.attack) parts.push(`<i class="fa-solid fa-khanda"></i> ${u.attack}`);
        parts.push(`<i class="fa-solid fa-shield-halved"></i> ${u.ma}/${u.pa}`);
        if (u.range >= 1) parts.push(`<i class="fa-solid fa-bullseye"></i> ${Math.round(u.range * 10) / 10}`);
        return parts.join(' ');
    }

    // opts: {title, sub, building, pool (looks) | null, current, ownLook, onPick(id|null)}
    async function openUnitPicker(opts) {
        const el = pickerShell();
        if (!catalog.loaded) loadCatalog();
        el.querySelector('#tt-pick-title').textContent = opts.title;
        el.querySelector('#tt-pick-sub').textContent = opts.sub || '';
        el.querySelector('.tt-pick-heronote').hidden = !!opts.pool;
        const grid = el.querySelector('#tt-pick-grid');
        const search = el.querySelector('#tt-pick-search');
        const kindSel = el.querySelector('#tt-pick-kind');
        const groupsEl = el.querySelector('#tt-pick-groups');
        const loading = text => { grid.innerHTML = typeof _loaderHtml === 'function' ? _loaderHtml(text) : text; };
        grid.hidden = false;
        loading('Loading units…');
        pickerModal.show();
        let picked = false;
        el.addEventListener('hidden.bs.modal', () => { if (!picked) opts.onCancel?.(); }, { once: true });

        let pool = opts.pool ? await opts.pool : null;
        // No looks may mean the request failed: then the catalog's did too.
        for (let n = 1; !(pool && pool.length) && !catalog.loaded; n++) {
            if (catalog.failed) {
                grid.innerHTML = catalogFailHtml(catalog.failed, !opts.pool);
                const again = await new Promise(done => {
                    grid.querySelector('#tt-pick-retry')?.addEventListener('click', () => done(true));
                    el.addEventListener('hidden.bs.modal', () => done(false), { once: true });
                });
                if (!again) return;
                loadCatalog();
                loading('Loading units…');
                n = 1;
            }
            if (n === 30) loading('Still reading your game. The first time can take a minute…');
            await new Promise(r => setTimeout(r, 300));
            if (!el.classList.contains('show')) return;
        }
        // The Dock trains ships only, and no other building trains them.
        const naval = (window._ttHome?.(opts.building) ?? opts.building) === 45;   // the Harbor is the Dock
        const units = opts.realOnly ? [] : (pool || catalog.units).filter(u => opts.pool || u.naval === naval)
            .filter(u => !opts.classes || opts.classes.includes(u.cls));
        groupsEl.hidden = grid.hidden = !!opts.realOnly;
        search.hidden = kindSel.hidden = !!opts.realOnly;
        el.querySelector('#tt-pick-count').hidden = !!opts.realOnly;
        const here = opts.building != null ? units.filter(u => (u.at || []).includes(opts.building)) : [];
        const groups = GROUPS.filter(([g]) => g === 'all' || (g === 'here' ? here.length
            : units.some(u => u.group === g)));
        if (!groups.some(([g]) => g === pickerState.group)) pickerState.group = here.length ? 'here' : 'all';
        // Open where the unit to keep is (a Berserk tier at the Barracks: All).
        if (opts.first != null) pickerState.group = here.some(u => u.id === opts.first) ? 'here' : 'all';
        if (opts.pool) pickerState.group = 'all';

        groupsEl.innerHTML = groups.map(([g, label]) => {
            const n = g === 'here' ? here.length : g === 'all' ? units.length : units.filter(u => u.group === g).length;
            return `<button type="button" class="btn btn-outline-secondary" data-group="${g}">${label} <span class="opacity-50">${n}</span></button>`;
        }).join('');
        const draw = () => {
            groupsEl.querySelectorAll('[data-group]').forEach(b => b.classList.toggle('active', b.dataset.group === pickerState.group));
            const q = search.value.trim().toLowerCase();
            const kind = KINDS.find(k => k[0] === kindSel.value);
            const list = (pickerState.group === 'here' ? here : pickerState.group === 'all' ? units
                : units.filter(u => u.group === pickerState.group))
                .filter(u => !q || u.name.toLowerCase().includes(q))
                .filter(u => !kind[2] || kind[2].includes(u.cls))
                .sort((a, b) => (b.id === opts.first) - (a.id === opts.first));
            el.querySelector('#tt-pick-count').textContent = `${list.length} unit${list.length === 1 ? '' : 's'}`;
            const own = (opts.ownLook ? `<div class="uu-card${(opts.ownSelected ?? opts.current == null) ? ' selected' : ''}" data-pick="">
                    ${typeof _previewBtnHtml === 'function' ? _previewBtnHtml(opts.ownLook, 'Its own look') : ''}
                    <img class="uu-card-icon" src="${unitImage(opts.ownLook)}" alt="">
                    <div class="uu-card-name">${esc(opts.ownLabel || 'Its own look')}</div></div>` : '')
                // Other civs' own versions of the unit (the Palintonon), first.
                + (opts.skins || []).filter(k => !q || k.name.toLowerCase().includes(q)).map(k => `
                    <div class="uu-card${k.civ === opts.currentSkin ? ' selected' : ''}" data-skin-pick="${esc(k.civ)}" title="${esc(k.title)}">
                    ${typeof _previewBtnHtml === 'function' ? _previewBtnHtml(opts.ownLook, k.name, k.civ_index) : ''}
                    <img class="uu-card-icon" src="${esc(k.img)}" alt="" loading="lazy">
                    <div class="uu-card-name">${esc(k.name)}</div>
                    <div class="tt-pick-stats">${esc(k.sub)}</div></div>`).join('');
            grid.innerHTML = own + list.map(u => `<div class="uu-card${u.id === opts.current && (u.skin || null) === (opts.currentCiv || null) ? ' selected' : ''}" data-pick="${u.id}"
                    ${u.skin ? `data-skin="${esc(u.skin)}"` : ''} title="${esc(u.name)}${u.skin ? ` — the ${esc(u.skin)}' version` : ''}">
                    ${typeof _previewBtnHtml === 'function' ? _previewBtnHtml(u.id, u.name, u.skin ? u.civ_index : null) : ''}
                    ${badge(u.group)}
                    <img class="uu-card-icon" src="${u.skin ? `/api/unit-icon/${u.id}?civ=${u.civ_index}&${datQuery().slice(1)}`
                        : unitImage(u.id)}" alt="" loading="lazy">
                    <div class="uu-card-name">${esc(u.name)}</div>
                    <div class="tt-pick-stats">${cardStats(u)}</div>
                </div>`).join('') || (own ? '' : `<div class="text-muted small fst-italic">${units.length
                    ? 'No units match.' : opts.pool ? 'No other look fits this unit\'s kind and size.' : 'Point Empire Forge at your game (step 1) to list its units.'}</div>`);
            if (typeof _wirePreviewButtons === 'function') _wirePreviewButtons(grid);
            grid.querySelectorAll('[data-skin-pick]').forEach(card => card.addEventListener('click', () => {
                picked = true;
                pickerModal.hide();
                opts.onSkin(card.dataset.skinPick);
            }));
            grid.querySelectorAll('[data-pick]').forEach(card => card.addEventListener('click', () => {
                picked = true;
                pickerModal.hide();
                const id = card.dataset.pick === '' ? null : +card.dataset.pick;
                // A Chronicles civ's version: a copy of the unit in that civ's art and name (#145).
                if (card.dataset.skin) return opts.onPick(id, { skin: card.dataset.skin });
                // The game's own upgrade into this unit brings its price, picked here or
                // above; a unit the game has as its own line is added as itself.
                opts.onPick(id, sug.find(p => (p.source === 'game' || p.source === 'real') && p.base === id));
            }));
        };
        groupsEl.querySelectorAll('[data-group]').forEach(b => b.addEventListener('click', () => {
            pickerState.group = b.dataset.group;
            draw();
        }));
        const sugEl = el.querySelector('#tt-pick-suggest');
        const sug = opts.suggested ? await opts.suggested : [];
        sugEl.hidden = !sug.length;
        sugEl.querySelector('.tt-pick-suggest-head').textContent = opts.suggestTitle || 'Suggested';
        const sugGrid = el.querySelector('#tt-pick-suggest-grid');
        const price = c => Object.entries(c || {}).map(([r, a]) => `${a}${r[0]}`).join(' ');
        sugGrid.innerHTML = sug.map((p, i) => {
            const u = catalog.byId[p.base] || {};
            const st = Object.assign({ hp: u.hp, attack: u.attack, ma: u.ma, pa: u.pa, range: u.range },
                p.edits ? { hp: p.edits.hp ?? u.hp, attack: p.edits.attack ?? u.attack,
                            ma: p.edits.melee ?? u.ma, pa: p.edits.pierce ?? u.pa } : {});
            const why = p.source === 'card' ? 'As the bonus card made it'
                : p.replaces ? `The game's own ${esc(p.name)}, in the line's place`
                : p.source === 'real' ? `The game's own ${esc(p.name)}${p.elite != null ? ', with its Elite upgrade' : ''}`
                : `The game's own ${esc(p.tech || p.name)} upgrade`;
            return `<div class="uu-card" data-suggest="${i}" title="${why}">
                ${typeof _previewBtnHtml === 'function' ? _previewBtnHtml(p.appearance ?? p.base, p.name) : ''}
                <img class="uu-card-icon" src="${unitImage(p.appearance ?? p.base)}" alt="" loading="lazy">
                <div class="uu-card-name">${esc(p.name)}</div>
                <div class="tt-pick-stats">${cardStats(st)}</div>
                <div class="tt-pick-stats">${p.replaces ? 'Takes the line\'s place'
                    : p.source === 'real' ? `${AGE_NAMES[(p.age || 1) - 1]}${p.elite != null ? ' · Elite' : ''}`
                    : `Upgrade ${price(p.upgrade && p.upgrade.cost)}`}</div>
            </div>`;
        }).join('');
        if (typeof _wirePreviewButtons === 'function') _wirePreviewButtons(sugGrid);
        sugGrid.querySelectorAll('[data-suggest]').forEach(card => card.addEventListener('click', () => {
            picked = true;
            pickerModal.hide();
            opts.onPick(sug[+card.dataset.suggest].base, sug[+card.dataset.suggest]);
        }));
        await drawSaved(el, opts, () => { picked = true; pickerModal.hide(); });
        search.value = '';
        search.oninput = draw;
        kindSel.value = 'all';
        kindSel.onchange = draw;
        draw();
        setTimeout(() => search.focus({ preventScroll: true }), 200);
    }

    // The picker's "Your units" strip: the saved lines `opts.saved` accepts
    // here, each added whole by `opts.onSaved`; download, delete and import
    // manage the library.  Hidden where a saved line can't go (a tier, a look).
    async function drawSaved(el, opts, close) {
        const box = el.querySelector('#tt-pick-saved');
        box.hidden = !opts.saved;
        if (!opts.saved) return;
        const grid = box.querySelector('#tt-pick-saved-grid');
        const msg = box.querySelector('#tt-pick-saved-msg');
        msg.textContent = '';
        const all = await loadSaved();
        const fit = all.filter(e => e.kind === 'line' && opts.saved(e));
        box.querySelector('#tt-pick-saved-all').hidden = !all.length;
        grid.innerHTML = fit.map(e => {
            const look = e.line.appearance ?? e.line.base;
            return `<div class="uu-card tt-pick-saved-card" data-saved="${esc(e.id)}" title="${esc(e.line.description || e.name)}">
                ${typeof _previewBtnHtml === 'function' ? _previewBtnHtml(look, e.name) : ''}
                <img class="uu-card-icon" src="${unitImage(look)}" alt="" loading="lazy">
                <div class="uu-card-name">${esc(e.name || baseName(e.line.base))}</div>
                <div class="tt-pick-stats">${esc(savedSub(e))}</div>
                <div class="tt-pick-saved-tools">
                    <a href="/api/unit-library/export?ids=${encodeURIComponent(e.id)}" data-tool title="Download to share"
                        aria-label="Download to share"><i class="fa-solid fa-download"></i></a>
                    <button type="button" data-tool data-del title="Delete from your units" aria-label="Delete from your units">
                        <i class="fa-solid fa-trash"></i></button></div>
            </div>`;
        }).join('') || `<div class="text-muted small fst-italic" style="grid-column:1/-1">${all.length
            ? 'None of your saved units fit here.' : 'Save a line from its panel ("Save to your units"), or import one someone shared.'}</div>`;
        if (typeof _wirePreviewButtons === 'function') _wirePreviewButtons(grid);
        grid.querySelectorAll('[data-saved]').forEach(card => {
            const entry = fit.find(e => e.id === card.dataset.saved);
            card.addEventListener('click', ev => {
                if (ev.target.closest('[data-tool]')) return;
                close();
                opts.onSaved(entry);
            });
            const del = card.querySelector('[data-del]');
            del.addEventListener('click', async () => {
                // Two clicks rather than confirm(), as the custom bonus library.
                if (!del.dataset.armed) {
                    del.dataset.armed = '1';
                    del.innerHTML = '<span class="small">Delete?</span>';
                    setTimeout(() => { if (del.isConnected) { delete del.dataset.armed; del.innerHTML = '<i class="fa-solid fa-trash"></i>'; } }, 3000);
                    return;
                }
                await fetch(`/api/unit-library/${encodeURIComponent(entry.id)}`, { method: 'DELETE' }).catch(() => null);
                loadSaved(true);
                drawSaved(el, opts, close);
            });
        });
        const file = box.querySelector('#tt-pick-saved-file');
        box.querySelector('#tt-pick-saved-import').onclick = () => file.click();
        file.onchange = async () => {
            const f = file.files[0];
            file.value = '';
            if (!f) return;
            const fd = new FormData();
            fd.append('file', f);
            const r = await fetch('/api/unit-library/import', { method: 'POST', body: fd })
                .then(x => x.json()).catch(() => ({ error: 'Couldn\'t read that file.' }));
            loadSaved(true);
            await drawSaved(el, opts, close);
            msg.textContent = r.error || [r.added ? `Added ${r.added} unit${r.added === 1 ? '' : 's'}.` : 'Nothing new in that file.',
                r.skipped ? `${r.skipped} already saved.` : '', r.invalid ? `${r.invalid} couldn't be read.` : ''].filter(Boolean).join(' ');
        };
    }

    // The "+" under the last unit of a line: add tiers after it (an extension).
    // Its first tier starts in the next age (the same one in the Imperial Age),
    // a copy of that unit unless another is picked.
    function extend(item) {
        const ref = addedRef(item.node_id);
        if (ref) return addTier(ref, item.added);            // an added line: one more tier
        if (kindOf(item) === 'building') return addBuildingUpgrade(item);
        const from = item.node_id;
        const fromName = (window._ttNodeName ? window._ttNodeName(item) : baseName(from)).replace(/\n/g, ' ');
        const age = Math.min(4, (item.age_id || 1) + 1);
        openUnitPicker({
            title: `Add an upgrade after the ${fromName}`,
            sub: `The ${fromName} upgrades into it in the ${AGE_NAMES[age - 1]} (you can change the age next). `
                + `Pick the ${fromName} itself to make a stronger copy of it, like the Imperial Skirmisher.`,
            building: item.building_id, current: from, first: from,
            suggested: suggestionsFor(from),
            saved: e => e.line.from === from && e.line.building === item.building_id,
            onSaved: e => addSavedLine(e, item.building_id, Math.max(e.line.tiers[0].age, item.age_id || 1), from, null),
            onPick: (base, preset) => preset && preset.replaces ? pickReplacement(preset)
                : addLine(item.building_id, age, base, from, null, preset),
        });
    }

    // An upgrade after a building (#141, added_lines.BUILDING_UPGRADES):
    // Revetments under the Palisade Wall, Fort Walls after it.  Its node is
    // always in the tree, crossed out until switched on; on, it takes its
    // suggested price (and the one it comes after, if that is off) and opens
    // its panel.
    async function addBuildingUpgrade(item, open = true) {
        const inf = await info('building', item.node_id);
        const up = inf && inf.status === 'ok' ? (inf.building_upgrades || [])[0] : null;
        if (!up || edits.building_upgrades.some(b => b.id === up.id)) return;
        const before = up.after && Object.values(window._ttBuildingUpgrades || {}).find(s => s.id === up.after);
        if (before && !edits.building_upgrades.some(b => b.id === up.after)) {
            await addBuildingUpgrade({ node_id: Number(Object.keys(window._ttBuildingUpgrades)
                .find(k => window._ttBuildingUpgrades[k] === before)) }, false);
        }
        edits.building_upgrades.push({ id: up.id, age: up.age, cost: { ...up.cost }, time: up.time });
        if (open) relayout(`Building_${up.to}_${up.to}`);
    }
    // Off, with every upgrade that comes after it.
    function removeBuildingUpgrade(id) {
        const after = new Set([id]);
        for (const s of Object.values(window._ttBuildingUpgrades || {})) if (after.has(s.after)) after.add(s.id);
        edits.building_upgrades = edits.building_upgrades.filter(b => !after.has(b.id));
    }
    // Shift-click on its node (main.js _toggleNode): on at its suggested price, or off.
    function toggleBuildingUpgrade(bup) {
        if (edits.building_upgrades.some(b => b.id === bup.id)) {
            removeBuildingUpgrade(bup.id);
            relayout();
        } else addBuildingUpgrade({ node_id: bup.from });
    }
    // What it does, for its panel.
    const buildingUpgradeNote = up => up.game
        ? `The game's own ${esc(up.tech || '')}, which no civilization in the game has: researched at the ${esc(up.where || 'Town Center')}, ${esc(up.summary || '')}.`
        : `${esc(up.tech || '')}, researched at the ${esc(up.where || 'Town Center')}: ${esc(up.summary || '')}. The ${esc(up.name || '')} is the game's, unused by any civilization.`;

    // Off: what it would do, and a button to add it.
    function renderBuildingUpgradeOff(item) {
        info('building', item.bupgrade.from).then(inf => {
            if (!current || current.item !== item) return;
            const up = (inf && inf.building_upgrades || []).find(u => u.id === item.bupgrade.id) || {};
            const price = Object.entries(up.cost || {}).map(([r, a]) => `${a} ${r}`).join(', ');
            panel.innerHTML = `<div class="tt-insp-head">
                    <img class="tt-insp-icon" src="${_imgroot}/Building/${item.picture_index}.png" alt="">
                    <div>
                        <div class="tt-insp-title">${esc(item.name)}</div>
                        <div class="tt-insp-kind">Upgrade after the ${esc(inf && inf.name || '')} · not in this civ</div>
                    </div>
                </div>
                <div class="tt-insp-note">${buildingUpgradeNote(up)}
                    ${price ? `It costs ${esc(price)}${up.time ? ` and takes ${up.time} s` : ''}; you can change that once it's added.` : ''}</div>
                <button type="button" class="tt-insp-reset" id="tt-bu-add">Add this upgrade</button>`;
            panel.querySelector('#tt-bu-add').addEventListener('click', () => addBuildingUpgrade({ node_id: item.bupgrade.from }));
        });
    }

    function renderBuildingUpgrade(item) {
        const bu = edits.building_upgrades.find(b => b.id === item.bupgrade.id);
        if (!bu) return renderBuildingUpgradeOff(item);
        const focused = focusKey(document.activeElement);
        const scrollTop = panel.scrollTop;
        info('building', item.bupgrade.from).then(inf => {
            if (!current || current.item !== item) return;
            const up = (inf && inf.building_upgrades || []).find(u => u.id === bu.id) || {};
            // A card that retired into it arrives as a bare {id}: the game's age, price and time.
            if (bu.age == null) bu.age = up.age;
            if (bu.cost == null) bu.cost = { ...(up.cost || {}) };
            if (bu.time == null) bu.time = up.time;
            const ages = [1, 2, 3, 4].map(a => `<option value="${a}" ${a === bu.age ? 'selected' : ''}>${AGE_NAMES[a - 1]}${a === up.age ? ' (suggested)' : ''}</option>`);
            panel.innerHTML = `<div class="tt-insp-head">
                    <img class="tt-insp-icon" src="${_imgroot}/Building/${item.picture_index}.png" alt="">
                    <div>
                        <div class="tt-insp-title">${esc(item.name)}</div>
                        <div class="tt-insp-kind">Added upgrade after the ${esc(inf && inf.name || '')} · ${AGE_NAMES[bu.age - 1]}</div>
                    </div>
                </div>
                <div class="tt-insp-note">${buildingUpgradeNote(up)}</div>
                <div class="tt-insp-row"><label class="tt-insp-label" for="tt-bu-age">Researched from</label>
                    <select id="tt-bu-age">${ages.join('')}</select></div>
                <div class="tt-insp-section">Research</div>
                ${costBlock('tt-bu-cost', bu.cost, up.cost || {})}
                <div class="tt-insp-row">${label('tt-bu-time', 'Research time', up.time, bu.time !== up.time)}
                    ${numInput({ id: 'tt-bu-time', value: bu.time, base: up.time, step: 1, min: 1, max: SHORT })}</div>
                <button type="button" class="tt-insp-reset" id="tt-bu-remove">Remove this upgrade</button>
                <div id="tt-insp-body"><div class="tt-insp-loading">Loading stats…</div></div>`;
            panel.querySelector('#tt-bu-age').addEventListener('change', e => { bu.age = +e.target.value; relayout(item.id); });
            panel.querySelectorAll('.tt-insp-cost input[data-res]').forEach(inp => inp.addEventListener('change', () => {
                const v = Math.max(0, Math.round(+inp.value || 0));
                if (v) bu.cost[inp.dataset.res] = v; else delete bu.cost[inp.dataset.res];
                window._ttCommit?.(); later();
            }));
            panel.querySelector('#tt-bu-time').addEventListener('change', e => {
                bu.time = Math.max(1, Math.round(+e.target.value || up.time || 40));
                window._ttCommit?.(); later();
            });
            panel.querySelector('#tt-bu-remove').addEventListener('click', () => {
                removeBuildingUpgrade(bu.id);
                delete edits.unit_edits[String(item.bupgrade.to)];       // its wall's edits go with it
                current = null; mount(panel); relayout();
            });
            panel.scrollTop = scrollTop;
            restoreFocus(focused);
            upgradeStats(item, scrollTop, focused);
        });
    }
    // The wall it gives, edited as any building (the user, 2026-12-04): its
    // numbers are the ones the upgrade sets (app.py's upgraded_wall), and the
    // build writes the edits after it (civ_overrides.apply_civ_with_overrides).
    async function upgradeStats(item, scrollTop, focused) {
        const inf = await info('building', item.bupgrade.to);
        if (!current || current.item !== item) return;
        const body = panel.querySelector('#tt-insp-body');
        if (!body) return;
        if (!inf || inf.status !== 'ok') {
            body.innerHTML = inf && inf.status === 'no_dat'
                ? '<div class="tt-insp-note">Point Empire Forge at your game (step 1) to see and edit stats.</div>' : '';
            return;
        }
        // Its age is the research's, and what it needs is the research.
        const shown = { ...inf, needs: null };
        body.innerHTML = unitBody(shown, 'building');
        wire(body, shown, 'building');
        redecorate();
        panel.scrollTop = scrollTop;
        restoreFocus(focused);
        fillUpgrades(body, shown, 'building');
    }

    // Replace a unit an upgrade gives (Paladin) with another: the vanilla
    // upgrade stays, and a hidden tech after it turns the result into ours.
    function replace(item) {
        const name = (window._ttNodeName ? window._ttNodeName(item) : baseName(item.node_id)).replace(/\n/g, ' ');
        // A line's first unit (the Cavalry Archer) only the game's own can replace.
        const realOnly = item.node_type !== 'UnitUpgrade';
        openUnitPicker({
            title: `Replace the ${name}`,
            sub: realOnly ? `The game's own unit that takes the ${name}'s line, as its civilization has it.`
                : `The game's own units above take its place as themselves. Any other: researching the ${name} `
                + `upgrade gives a copy of it instead, and the button takes its name. The button keeps the `
                + `${name}'s picture: the game can't change a technology's picture for one civilization.`,
            building: item.building_id,
            suggested: replacementsFor(item.node_id),
            suggestTitle: 'The game\'s own',
            realOnly,
            saved: realOnly ? null : e => e.line.replaces === item.node_id && e.line.building === item.building_id,
            onSaved: e => addSavedLine(e, item.building_id, item.age_id || 1, null, item.node_id),
            onPick: (base, preset) => preset && preset.replaces ? pickReplacement(preset)
                : addLine(item.building_id, item.age_id || 1, base, null, item.node_id),
        });
    }

    // The "+" was clicked (item.add), or a line's base is being changed (item.rebase).
    function renderPicker(item) {
        const ctx = item.add;
        const line = ctx.line ? edits.added_lines.find(l => l.id === ctx.line) : null;
        const siegeOnly = typeof _SIEGE_ONLY_BUILDINGS !== 'undefined' && _SIEGE_ONLY_BUILDINGS.has(ctx.building);
        const back = () => {
            const again = line && known[tierItemId(line, ctx.n || 0)];
            if (again) select(again[0], again[1]);
            else { current = null; markSelected(null); mount(panel); }
        };
        // A later tier changes only its own unit (and the tiers after it that
        // don't pick one); tier 1 changes the line's base.
        const rebaseTitle = line && ctx.n ? 'Change this tier\'s unit' : 'Change the base unit';
        const rebaseNote = line && line.tiers.length > 1
            ? (ctx.n ? 'This tier, and the tiers after it that don\'t pick their own, copy this unit, with its own stats.'
                : 'The first tier, and the tiers after it that don\'t pick their own, copy this unit; your edits stay.')
            : 'Every tier is a copy of this unit; your edits stay.';
        panel.innerHTML = `<div class="tt-insp-head"><div>
                <div class="tt-insp-title">${line ? rebaseTitle : siegeOnly ? 'A second unique unit' : 'Add a unit'}</div>
                <div class="tt-insp-kind">${esc(ctx.buildingName || '')} · ${AGE_NAMES[ctx.age - 1]}</div>
            </div></div>
            <div class="tt-insp-note">${line
                ? rebaseNote
                : siegeOnly
                ? 'The Castle trains a second unique unit beside your first. Pick a standard one, ready-made with its Elite upgrade, or build your own from any unit, with as many upgrades as you like. Either way, bonuses for unique units reach it.'
                : 'Pick a unit. A regional one joins as the game\'s own; any other becomes a new line, copied, starting in this age, that you can add tiers to, rename and change.'}</div>
            ${siegeOnly && !line ? '<button type="button" class="tt-insp-reset" id="tt-pick-uu2">Pick a Standard Unique Unit…</button>' : ''}
            <button type="button" class="tt-insp-reset" id="tt-pick-open">${siegeOnly && !line ? 'Build a Unique Unit…' : 'Choose a unit…'}</button>`;
        panel.querySelector('#tt-pick-uu2')?.addEventListener('click', () => window.efUU?.pick('second_uu'));
        // Saved new lines (not upgrades or replacements), ships at the Dock only.
        const savedFits = line ? null : e => e.line.from == null && e.line.replaces == null
            && !!(catalog.byId[e.line.base] || {}).naval === ((window._ttHome?.(ctx.building) ?? ctx.building) === 45);
        // Here too, not only in the window: one click puts a saved line in.
        if (savedFits) loadSaved().then(all => {
            const fit = all.filter(e => e.kind === 'line' && savedFits(e));
            if (!fit.length || !current || current.item !== item) return;
            const box = document.createElement('div');
            box.innerHTML = `<div class="tt-insp-section">Your units</div>` + fit.map(e => `
                <button type="button" class="tt-insp-reset tt-insp-saved" data-saved="${esc(e.id)}" title="${esc(e.line.description || '')}">
                    ${esc(e.name || baseName(e.line.base))}<span class="tt-insp-saved-sub">${esc(savedSub(e))}</span></button>`).join('');
            box.querySelectorAll('[data-saved]').forEach(b => b.addEventListener('click', () => {
                const entry = fit.find(e => e.id === b.dataset.saved);
                pickerModal?.hide();
                addSavedLine(entry, ctx.building, ctx.age, null, null);
            }));
            panel.appendChild(box);
        });
        const open = () => openUnitPicker({
            title: line ? rebaseTitle : siegeOnly ? 'Build a unique unit: start from any unit' : `Add a unit to the ${ctx.buildingName || 'building'}`,
            sub: line ? rebaseNote
                : siegeOnly ? `Starting in the ${AGE_NAMES[ctx.age - 1]}: a copy you can change, with tiers after it. Heroes train like any unit here, without hero rules.`
                : `Starting in the ${AGE_NAMES[ctx.age - 1]}. The units above are added as the game's own, with their Elite upgrade; any other is a copy you can change. Heroes train like any unit here, without hero rules.`,
            building: ctx.building, current: line ? tierBase(line, ctx.n) : null,
            suggested: line || siegeOnly ? null : realFor(ctx.building).then(rs => rs.filter(r => !_localtree.units.includes(r.base))),
            suggestTitle: 'Regional units here',
            saved: savedFits,
            onSaved: e => addSavedLine(e, ctx.building, ctx.age, null, null),
            classes: null,
            onCancel: line ? back : null,
            onPick: (base, preset) => {
                if (!line && preset && preset.source === 'real') {
                    addReal(preset);
                    current = null;
                    mount(panel);
                    return;
                }
                if (line && ctx.n) {
                    const tier = line.tiers[ctx.n];
                    if (base == null) return back();
                    if (base === tierBase(line, ctx.n - 1)) delete tier.base;
                    else tier.base = base;
                    looksFor(base).then(looks => {
                        if (tier.appearance != null && !looksHave(looks, tier.appearance, tier.appearance_civ)) {
                            delete tier.appearance;
                            delete tier.appearance_civ;
                            relayout(tierItemId(line, ctx.n));
                        }
                    });
                    relayout(tierItemId(line, ctx.n));
                } else if (line) {
                    line.base = base;
                    // A Chronicles version picked, or a plain unit (#145).
                    if (preset && preset.skin) line.skin = preset.skin; else delete line.skin;
                    // A look must fit the new base's kind and size; the build drops one that doesn't.
                    looksFor(base).then(looks => {
                        if (line.appearance != null && !looksHave(looks, line.appearance, line.appearance_civ)) {
                            line.appearance = null;
                            delete line.appearance_civ;
                            relayout(tierItemId(line, ctx.n || 0));
                        }
                    });
                    relayout(tierItemId(line, ctx.n || 0));
                } else {
                    addLine(ctx.building, ctx.age, base, null, null, preset && preset.skin ? preset : null);
                }
            },
        });
        panel.querySelector('#tt-pick-open').addEventListener('click', open);
        // The Castle asks first: a second unique unit, or any other unit.
        if (!(siegeOnly && !line)) open();
    }

    // Do these tier ages fit the column?  Each age has two rows (one where the
    // building itself sits), tiers never go back an age, and an extension
    // starts beside or below its unit (main.js _applyAddedLines).
    function agesFit(line, added, ages) {
        const bRow = added.buildingRow ?? -1;
        const rowOf = a => { const r = (a - 1) * 2; return r <= bRow ? bRow + 1 : r; };
        const minAge = added.fromAge || added.buildingAge || 1;
        // A replacement's tier 1 sits on the unit it replaced.
        let prev = line.from != null ? (added.fromRow ?? 0) - 1
            : line.replaces != null ? (added.repRow ?? 0) - 1 : -1;
        for (let i = 0; i < ages.length; i++) {
            const a = ages[i];
            if (a < minAge || (i && a < ages[i - 1])) return false;
            const r = Math.max(rowOf(a), prev + 1);
            if (r > (a - 1) * 2 + 1) return false;
            prev = r;
        }
        return true;
    }
    // The ages a new last tier could take, the next age first.
    function addableAges(line, added) {
        if ((line.replaces != null && !added.repEnds) || line.tiers.length >= 4) return [];
        const last = line.tiers[line.tiers.length - 1].age;
        const ages = line.tiers.map(t => t.age);
        return [last, last + 1, last + 2, last + 3].filter(a => a <= 4 && agesFit(line, added, [...ages, a]));
    }
    // The tree's hover "+" on a line's last tier (main.js _canExtend).
    function canAddTier(key) {
        const ref = addedRef(key);
        const it = known[tierItemId(ref?.line || {}, ref?.n)];
        return !!(ref && it && ref.n === ref.line.tiers.length - 1 && addableAges(ref.line, it[0].added).length);
    }
    function addTier(ref, added) {
        const ages = addableAges(ref.line, added);
        if (!ages.length) return;
        const last = ref.line.tiers[ref.line.tiers.length - 1].age;
        pickTier(ref.line, ages.find(a => a > last) ?? ages[0]);
    }
    // A new last tier: the same unit again (an "Elite …" copy, edits carried
    // on), the game's own upgrade out of it (Elite Berserk, at its price), or
    // any unit, copied with its own stats.
    function pickTier(line, age) {
        const last = line.tiers.length - 1;
        const prev = tierBase(line, last);
        const prevName = tierName(`a${line.id}.${last}`);
        openUnitPicker({
            title: `Add a tier after the ${prevName}`,
            sub: `The ${prevName} upgrades into it in the ${AGE_NAMES[age - 1]}. Pick the ${baseName(prev)} to `
                + `continue the same unit, your changes carried on; any other unit is copied with its own stats.`,
            building: line.building, current: prev, first: prev,
            suggested: suggestionsFor(prev, true).then(list => list.filter(p => !p.replaces && p.source !== 'real')),
            suggestTitle: `The game's upgrades after the ${baseName(prev)}`,
            onPick: (base, preset) => {
                if (base == null) return;
                const t = { age, name: '' };
                if (base !== prev) t.base = base;
                if (preset) {
                    if (preset.source === 'card') t.name = preset.name;
                    if (preset.edits) t.edits = clone(preset.edits);
                    if (preset.upgrade) t.upgrade = clone(preset.upgrade);
                    if (preset.appearance != null) t.appearance = preset.appearance;
                }
                line.tiers.push(t);
                relayout(tierItemId(line, line.tiers.length - 1));
            },
        });
    }

    function lineSection(ref, item, defs, repAges) {
        const { line, n } = ref;
        const last = line.tiers.length - 1;
        const tiers = line.tiers.map((t, i) => {
            const ages = [];
            for (let a = 1; a <= 4; a++) {
                const trial = line.tiers.map((x, j) => j === i ? a : x.age);
                if (a === t.age || agesFit(line, item.added, trial)) {
                    ages.push(`<option value="${a}" ${a === t.age ? 'selected' : ''}>${AGE_NAMES[a - 1]}</option>`);
                }
            }
            // A replacement's tier 1 takes the replaced unit's age: moving it
            // moves the game's upgrade ("Available from"), and it goes with the
            // Undo button, not on its own.
            const fixed = i === 0 && line.replaces != null;
            const repSel = fixed && repAges && repAges.opts.length > 1
                ? `<select data-rep-age title="Available from: moves the game's ${esc(item.added.replacesName || '')} upgrade"
                    class="${repAges.own != null ? 'is-edited' : ''}">${repAges.opts.join('')}</select><span></span>`
                : `<span class="tt-insp-base">${AGE_NAMES[t.age - 1]}</span><span></span>`;
            return `<div class="tt-insp-tier${i === n ? ' is-current' : ''}">
                <button type="button" class="tt-insp-link tt-insp-tier-name" data-goto="${i}">${esc(tierName(`a${line.id}.${i}`))}</button>
                ${fixed ? repSel : `
                <select data-age="${i}" title="Age">${ages.join('')}</select>
                <button type="button" class="tt-insp-x" data-drop="${i}"
                    title="${line.tiers.length === 1 ? 'Remove this line' : 'Remove this tier'}">×</button>`}
            </div>`;
        }).join('');
        const addAges = addableAges(line, item.added).sort((a, b) => a - b)
            .map(a => `<option value="${a}">${AGE_NAMES[a - 1]}</option>`);
        const roleName = id => (catalog.roles.find(r => r.id === id) || {}).name;
        const auto = defs && defs.default_role != null ? roleName(defs.default_role) || `line ${defs.default_role}` : null;
        const roles = catalog.roles.map(r => `<option value="${r.id}" ${r.id === line.role ? 'selected' : ''}>${esc(r.name)}</option>`).join('');
        const swap = line.replaces != null;
        const was = swap ? (item.added.replacesName || baseName(line.replaces)) : '';
        return `<div class="tt-insp-line">
            <div class="tt-insp-section">${swap ? 'Replacement' : line.from != null ? 'Added upgrade' : 'Added line'}</div>
            ${swap ? `<div class="tt-insp-row tt-insp-baserow"><span class="tt-insp-label">Replaces</span>
                <span class="tt-insp-basename">${esc(was)}</span></div>` : ''}
            ${line.from != null ? `<div class="tt-insp-row tt-insp-baserow"><span class="tt-insp-label">Upgrades from</span>
                <span class="tt-insp-basename">${esc(item.added.fromName || baseName(line.from))}</span></div>` : ''}
            <div class="tt-insp-row tt-insp-baserow"><span class="tt-insp-label">${line.tiers.length > 1 ? 'This tier copies' : 'Copy of'}</span>
                <span class="tt-insp-basename">${esc(baseName(tierBase(line, n)))}</span>
                <button type="button" class="tt-insp-link" id="tt-line-base">change</button></div>
            ${swap ? `<div class="tt-insp-note">Researching the ${esc(was)} upgrade gives this unit instead, and the
                button takes its name. The button keeps the ${esc(was)}'s picture: the game can't change a
                technology's picture for one civilization. The computer player gets it too, since it still
                researches the ${esc(was)} upgrade.</div>` : ''}
            ${swap && line.tiers.length === 1 && !addAges.length && !(repAges && repAges.opts.length > 1) ? '' : `
            <div class="tt-insp-tiers">${tiers}</div>
            ${addAges.length ? `<div class="tt-insp-bonus-add"><select id="tt-line-add">
                <option value="">Add a tier in…</option>${addAges.join('')}</select></div>` : ''}
            ${swap && line.tiers.length === 1 && !addAges.length ? '' : `<div class="tt-insp-note">${line.from != null
                ? `Each tier is researched at the ${esc(item.added.fromName || '')}'s upgrade button, after the one before, and takes over its train button.`
                : swap ? `Each tier after it gets its own upgrade, one row below the unit's button, after the ${esc(was)} upgrade.`
                : 'Each tier after the first gets its own upgrade, one row below the unit\'s button.'}
                A stat you change carries on to later tiers of the same unit unless they set their own; a tier of another unit starts from that unit's stats.</div>`}`}
            <div class="tt-insp-row"><label class="tt-insp-label" for="tt-line-desc">Description</label>
                <textarea class="tt-insp-num tt-insp-text tt-insp-desc" id="tt-line-desc" rows="3" maxlength="300"
                    placeholder="The ${esc(baseName(line.base))}'s own description">${esc(line.description || '')}</textarea></div>
            <div class="tt-insp-row"><label class="tt-insp-label" for="tt-line-role">Computer player trains it as</label>
                <select id="tt-line-role"><option value="">${auto ? `Automatic: ${esc(auto)}` : 'Automatic (no line found; the computer player won\'t train it)'}</option>${roles}</select></div>
            ${line.tiers.length > 1 ? `<div class="tt-insp-note">The computer player trains the first tier only: it researches just the upgrades it knows by name.</div>` : ''}
            ${_monastery(line.building) && tierBases(line).some(b => (catalog.byId[b] || {}).cls !== 18) ? `<label class="tt-insp-include">
                <input type="checkbox" id="tt-line-as-monk" ${line.as_monk === false ? '' : 'checked'}>
                <span>Counts as a Monk</span></label>
            <div class="tt-insp-note">Gets the Monks' HP, speed and armour upgrades: Sanctity, Fervor, Orthodoxy and civ bonuses,
                as the Warrior Priest does. Not the ones for converting, such as Block Printing's range.</div>` : ''}
            ${alsoAtHtml(item)}
            <div class="tt-insp-row tt-insp-baserow"><span class="tt-insp-label">${line.tiers.length < 2 ? 'Appearance'
                    : tierBases(line).every(b => b === line.base) ? 'Appearance (every tier)' : `Appearance (the ${esc(baseName(line.base))} tiers)`}</span>
                <span class="tt-insp-basename">${line.appearance == null ? 'Its own'
                    : esc(lookName(line.appearance, line.appearance_civ))}</span>
                <button type="button" class="tt-insp-link" id="tt-line-look">change</button></div>
            ${line.tiers.length > 1 ? (() => {
                const own = line.tiers[n].appearance;
                const sameUnit = tierBase(line, n) === line.base;
                return `<div class="tt-insp-row tt-insp-baserow"><span class="tt-insp-label">This tier's look</span>
                <span class="tt-insp-basename">${own == null ? (sameUnit ? 'The same as every tier' : 'Its own')
                    : esc(lookName(own, line.tiers[n].appearance_civ))}</span>
                <button type="button" class="tt-insp-link" id="tt-tier-look">change</button></div>`;
            })() : ''}
            ${keepProjectileBox((line.appearance != null || line.tiers.some(t => t.appearance != null))
                && tierBases(line).some(b => _RANGED_CLASSES.has((catalog.byId[b] || {}).cls)),
                line.keep_projectile, 'tt-line-keep-proj')}
            <button type="button" class="tt-insp-reset" id="tt-line-save"><i class="fa-solid fa-bookmark me-1"></i>Save to your units</button>
            <button type="button" class="tt-insp-reset" id="tt-line-remove">${swap ? `Undo: back to the ${esc(was)}` : 'Remove this line'}</button>
        </div>`;
    }

    // A Monk tier's look (#139): a whole Monk skin, as the identity step's —
    // the Monk, its relic carrier and its corpse (civ_appender.monk_skin_units).
    function monkLookRow(tier, skins) {
        return `<div class="tt-insp-row"><label class="tt-insp-label" for="tt-tier-monk">This tier's Monk look</label>
                <select id="tt-tier-monk"><option value="">The civilization's own</option>${skins.map(o =>
                    `<option value="${o.value}" ${o.value === tier.monk_skin ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}</select></div>
            <div class="tt-insp-note">The whole Monk: robes, walk, its convert and heal animations, carrying a relic, and the body it leaves.</div>`;
    }

    function wireLine(ref, item) {
        const { line, n } = ref;
        const goto = i => {
            const again = known[tierItemId(line, i)];
            if (again) select(again[0], again[1]);
        };
        panel.querySelectorAll('[data-goto]').forEach(b => b.addEventListener('click', () => goto(+b.dataset.goto)));
        panel.querySelectorAll('select[data-age]').forEach(sel => sel.addEventListener('change', () => {
            line.tiers[+sel.dataset.age].age = +sel.value;
            relayout(tierItemId(line, n));
        }));
        panel.querySelectorAll('[data-drop]').forEach(b => b.addEventListener('click', () => {
            const i = +b.dataset.drop;
            if (line.tiers.length === 1) return removeLine(line);
            // The tier after keeps the unit it copied (Elite Berserk stays one
            // when the Berserk before it goes).
            const keep = tierBase(line, i + 1);
            line.tiers.splice(i, 1);
            const next = line.tiers[i];
            if (next && !i) {                       // the new first tier's unit is the line's base
                line.base = keep;
                delete next.base;
            } else if (next && tierBase(line, i) !== keep) next.base = keep;
            relayout(tierItemId(line, Math.min(n, line.tiers.length - 1)));
        }));
        const add = panel.querySelector('#tt-line-add');
        add?.addEventListener('change', () => {
            if (!add.value) return;
            const age = +add.value;
            add.value = '';
            pickTier(line, age);
        });
        panel.querySelector('#tt-line-role')?.addEventListener('change', e => {
            line.role = e.target.value === '' ? null : +e.target.value;
            later();
        });
        panel.querySelector('#tt-line-keep-proj')?.addEventListener('change', e => {
            if (e.target.checked) line.keep_projectile = true; else delete line.keep_projectile;
            later();
        });
        panel.querySelector('#tt-line-as-monk')?.addEventListener('change', e => {
            if (e.target.checked) delete line.as_monk; else line.as_monk = false;
            later();
        });
        panel.querySelector('#tt-line-desc')?.addEventListener('change', e => {
            line.description = e.target.value.replace(/\s+/g, ' ').trim().slice(0, 300);
            later();
        });
        panel.querySelector('#tt-line-look')?.addEventListener('click', () => openUnitPicker({
            title: 'Choose a look',
            sub: `Units of the same kind and size as the ${baseName(line.base)}, so the art fits. The last tier wears the look's Elite when it has one.`,
            pool: looksFor(line.base), current: line.appearance, currentCiv: line.appearance_civ, ownLook: line.base,
            onPick: (id, extra) => {
                line.appearance = id;
                if (id != null && extra && extra.skin) line.appearance_civ = extra.skin;
                else delete line.appearance_civ;
                relayout(tierItemId(line, n));
            },
        }));
        panel.querySelector('#tt-tier-look')?.addEventListener('click', () => openUnitPicker({
            title: `Choose a look for the ${tierName(`a${line.id}.${n}`)}`,
            sub: `Units of the same kind and size as the ${baseName(tierBase(line, n))}, so the art fits. Only this tier wears it.`,
            pool: looksFor(tierBase(line, n)), current: line.tiers[n].appearance ?? null,
            currentCiv: line.tiers[n].appearance_civ,
            ownLook: tierBase(line, n) === line.base ? line.appearance ?? line.base : tierBase(line, n),
            ownLabel: tierBase(line, n) === line.base ? 'Same as every tier' : 'Its own look',
            onPick: (id, extra) => {
                const t = line.tiers[n];
                if (id == null) delete t.appearance;
                else t.appearance = id;
                if (id != null && extra && extra.skin) t.appearance_civ = extra.skin;
                else delete t.appearance_civ;
                relayout(tierItemId(line, n));
            },
        }));
        panel.querySelector('#tt-line-base')?.addEventListener('click', () => {
            select({ id: '__rebase', add: { building: line.building, age: line.tiers[0].age,
                     buildingName: item.added.buildingName, line: line.id, n } }, current.element_height);
        });
        const sv = panel.querySelector('#tt-line-save');
        sv?.addEventListener('click', () => saveUnit(lineEntry(line), sv));
        const rm = panel.querySelector('#tt-line-remove');
        rm?.addEventListener('click', () => {
            if (rm.dataset.armed) return removeLine(line);
            rm.dataset.armed = '1';
            rm.textContent = line.replaces != null ? 'Click again to undo the replacement' : 'Click again to remove the whole line';
        });
    }

    function removeLine(line) {
        edits.added_lines = edits.added_lines.filter(l => l !== line);
        current = null;
        window._ttCommit?.();
        window._ttRelayout?.();
        mount(panel);
    }

    async function renderAdded(item) {
        const ref = addedRef(item.node_id);
        if (!ref) { current = null; return mount(panel); }
        const focused = focusKey(document.activeElement);
        const scrollTop = panel.scrollTop;
        const { line, n, tier } = ref;
        const key = item.node_id;
        // A replacement's first tier rides the replaced unit's own upgrade
        // (the Paladin tech for a unit in the Paladin's place): its price and
        // age are that vanilla tech's, edited as on the unit it replaced.
        const replacing = line.replaces != null && n === 0;
        const [base, defs, rep] = await Promise.all([info('unit', tierBase(line, n)), lineInfo(line.base, line.role, line.from),
                                                     line.replaces != null ? info('unit', line.replaces) : null]);
        if (!current || current.item !== item) return;
        const t0 = line.replaces != null ? (n === 0 ? item : (known[tierItemId(line, 0)] || [])[0]) : null;
        const repAges = t0 && t0.replaced_node && rep && rep.status === 'ok' ? ageOptions(t0.replaced_node, rep, 'unit') : null;
        panel.innerHTML = `<div class="tt-insp-head">
                <img class="tt-insp-icon" src="${lineImage(line, n)}" alt="">
                <div>
                    <div class="tt-insp-title">${esc(tierName(key))}</div>
                    <div class="tt-insp-kind">${line.replaces != null && n === 0 ? `Replaces the ${esc(item.added.replacesName || '')}`
                        : line.replaces != null ? `Upgrade after the ${esc(tierName(`a${line.id}.0`))} · tier ${n + 1} of ${line.tiers.length}`
                        : `${line.from != null ? `Added upgrade after the ${esc(item.added.fromName || '')}` : 'Added unit'}`
                          + ` · tier ${n + 1} of ${line.tiers.length}`} · ${AGE_NAMES[tier.age - 1]}</div>
                </div>
            </div>
            ${linkedNote(item)}
            ${lineSection(ref, item, defs && defs.status === 'ok' ? defs : null, repAges)}
            ${base && base.status === 'ok' && base.monk_skins ? monkLookRow(tier, base.monk_skins) : ''}
            <div id="tt-insp-body"></div>`;
        wireLine(ref, item);
        wireAlsoAt(item);
        if (base && base.status === 'ok' && base.monk_skins) {
            // A Monk's look is a whole Monk skin, not another unit's (they
            // don't fit: APPEARANCE_KINDS), so its rows give way to the skin,
            // which goes where they were, above "Remove this line".
            for (const id of ['#tt-line-look', '#tt-tier-look']) panel.querySelector(id)?.closest('.tt-insp-row')?.remove();
            const rm = panel.querySelector('#tt-line-remove');
            const row = panel.querySelector('#tt-tier-monk')?.closest('.tt-insp-row');
            if (rm && row) rm.before(row, row.nextElementSibling);
        }
        panel.querySelector('#tt-tier-monk')?.addEventListener('change', e => {
            if (e.target.value === '') delete tier.monk_skin;
            else tier.monk_skin = +e.target.value;
            relayout(item.id);
        });
        // The replacement's age is the replaced unit's: moving it moves the
        // game's upgrade and its tree node (civ_overrides._apply_age_moves),
        // which the replacement is drawn on.
        panel.querySelector('select[data-rep-age]')?.addEventListener('change', e => {
            const v = +e.target.value;
            setUnitField(line.replaces, 'age', v === rep.age_move.age ? null : v);
            line.tiers[0].age = v;
            for (const t of line.tiers) if (t.age < v) t.age = v;     // ages never go back
            relayout(item.id);
        });
        const body = panel.querySelector('#tt-insp-body');
        if (!base || base.status !== 'ok') {
            body.innerHTML = `<div class="tt-insp-note">${base && base.status === 'no_dat'
                ? 'Point Empire Forge at your game (step 1) to see and edit stats.' : 'This unit has no stats to edit.'}</div>`;
            return;
        }
        // The tier starts as its unit with every earlier tier's edits of that
        // unit carried on (added_lines._flowed_edits), so its boxes show what
        // it will be.
        const carried = {};
        for (let i = runStart(tierBases(line), n); i < n; i++) Object.assign(carried, line.tiers[i].edits || {});
        const inf = clone(base);
        inf.id = key;
        inf.name = defaultTierName(ref);
        for (const [f] of STAT_FIELDS) if (carried[f] !== undefined) inf[f] = carried[f];
        if (carried.train !== undefined) inf.train = carried.train;
        if (carried.builds !== undefined) { inf.builds = carried.builds; inf.builds_carried = true; }   // #207
        if (carried.cost) inf.cost = Object.assign({ food: 0, wood: 0, stone: 0, gold: 0 }, carried.cost);
        if (carried.armour) {
            const a = Object.assign({}, inf.armours || {});
            for (const [c, v] of Object.entries(carried.armour)) { if (v === 'immune') delete a[c]; else a[c] = v; }
            inf.armours = a;
        }
        if (carried.bonus) {
            const b = Object.fromEntries((inf.bonus || []).map(x => [String(x.cls), x.amount]));
            Object.assign(b, carried.bonus);
            inf.bonus = Object.entries(b).map(([cls, amount]) => ({ cls: +cls, amount }));
        }
        inf.line_before = [];
        inf.line_after = [];
        inf.forms = 1;
        const up = tierUpgradeDefault(defs, line, n);
        const repOk = replacing && rep && rep.status === 'ok';
        inf.upgrade = repOk ? (rep.upgrade ? Object.assign({}, rep.upgrade, { name: tierName(key) }) : null)
            : (n || line.from != null) && up ? {
                id: `${key}u`, name: tierName(key), any: true,
                cost: Object.assign({ food: 0, wood: 0, stone: 0, gold: 0 }, up.cost),
                time: up.time,
            } : null;
        unitNames[key] = tierName(key);
        if (repOk && inf.upgrade) inf.upgrade.note = `The game's ${item.added?.replacesName || baseName(line.replaces)} upgrade, under this `
            + 'unit\'s name. Its price can only be scaled: it can\'t gain a resource the game\'s doesn\'t cost.';
        body.innerHTML = unitBody(inf, 'unit');
        const status = body.querySelector('#tt-insp-fu-status');
        if (status) status.textContent = '';
        wire(body, inf, 'unit');
        redecorate();
        panel.scrollTop = scrollTop;
        restoreFocus(focused);
    }

    // ── rendering ───────────────────────────────────────────────────────────
    function mount(el) {
        window.efUU?.unmount();          // before the panel's contents go
        panel = el;
        if (window.getDatPath) stepsRequest(null);       // start the build now
        loadLines();
        if (!catalog.loaded) loadCatalog();
        panel.innerHTML = `<div class="tt-insp-empty">
            <div class="tt-insp-empty-title">Inspector</div>
            Click a unit, building or tech to see its stats and edit it.
            <div class="tt-insp-hint">Shift-click a node to turn it on or off without opening it.</div>
        </div>`;
    }

    function select(item, element_height) {
        current = { item, element_height };
        markSelected(item);
        render();
    }

    function includeRow(item) {
        let note = '';
        let locked = false;
        if (item.use_type === 'Building' && HARD_ALWAYS_ON_BUILDINGS.has(item.node_id)) {
            locked = true;
            note = 'Every civ has a Town Center.';
        }
        const on = _isSelected(item);
        return `<label class="tt-insp-include${locked ? ' is-locked' : ''}">
            <input type="checkbox" id="tt-insp-include" ${on ? 'checked' : ''} ${locked ? 'disabled' : ''}>
            <span>${on ? 'In this civ' : 'Not in this civ'}</span>
        </label>${note ? `<div class="tt-insp-note">${esc(note)}</div>` : ''}`;
    }

    // A replacement (the Savar on the Paladin's node) isn't on or off: undoing
    // it gives the line back (main.js _toggleNode).
    function undoRow(item, name) {
        const was = item.real.restore[item.real.units.indexOf(item.node_id)] ?? item.real.restore[0];
        return `<div class="tt-insp-note">The game's own ${esc(String(name).replace(/\n/g, ' '))}, in this line's place.</div>
            <button type="button" class="tt-insp-reset" id="tt-insp-undo">Undo: back to the ${esc(baseName(was))}</button>`;
    }

    function numInput(attrs) {
        const { id, value, base, step, min, max, disabled, title } = attrs;
        return `<input type="number" class="tt-insp-num${value !== undefined && value !== null ? ' is-edited' : ''}"
            id="${id}" step="${step}" min="${min}" max="${max}"
            placeholder="${esc(base)}" value="${value ?? ''}" ${disabled ? 'disabled' : ''}
            ${title ? `title="${esc(title)}"` : ''}>`;
    }

    function costBlock(prefix, shown, base, opts = {}) {
        // shown: the values in the boxes; base: the game's; opts.only: resources allowed
        return `<div class="tt-insp-cost">${RES.map(r => {
            const allowed = !opts.only || opts.only.includes(r);
            return `<label class="tt-insp-res${allowed ? '' : ' is-off'}" title="${allowed ? RES_LABEL[r]
                    : `This tech doesn't cost ${r}, and an edit can only scale a cost it already has.`}">
                <img src="/static/aoe2techtree/img/${r}.png" alt="">
                <span class="tt-insp-res-name">${RES_LABEL[r]}</span>
                <input type="number" class="tt-insp-num${(shown[r] || 0) !== (base[r] || 0) ? ' is-edited' : ''}"
                    data-res="${r}" id="${prefix}-${r}" min="0" max="${SHORT}" step="1"
                    value="${allowed ? (shown[r] || 0) : ''}" ${allowed ? '' : 'disabled'}>
            </label>`;
        }).join('')}</div>`;
    }

    // Every edit redraws the panel, which would drop keyboard focus.  So
    // redraws wait a tick (a Tab has moved focus on by then), and the box that
    // had focus gets it back afterwards.
    function focusKey(el) {
        if (!panel || !el || !panel.contains(el)) return null;
        if (el.id) return `#${el.id}`;
        if (el.dataset.cls !== undefined) return `input[data-cls="${el.dataset.cls}"]`;
        if (el.dataset.remove !== undefined) return `[data-remove="${el.dataset.remove}"]`;
        return null;
    }

    function restoreFocus(key) {
        const el = key && panel.querySelector(key);
        if (!el || el.disabled) return;
        el.focus({ preventScroll: true });
        if (el.tagName === 'INPUT' && el.type === 'number') el.select();
    }

    function later() { setTimeout(render, 0); window._ttCommit?.(); }

    // The Castle's unique units (#202): the tree's own unit pane, one tier per
    // tile, read as the mod builds the unit (node-info ?uu=) and edited on the
    // draft's unique unit (builder.js window.efUU).  Its description, traits
    // and "Save to your units" are the Unique Unit step's own panels, moved in.
    function uuInfo(km, n) {
        const key = `uu:${km}:${n}`;
        if (!infoCache[key]) {
            infoCache[key] = fetch(`/api/builder/node-info?kind=unit&id=0&uu=${km}&tier=${n}${datQuery()}`)
                .then(r => r.json()).catch(() => ({ status: 'error' }));
        }
        return infoCache[key];
    }

    async function renderUU(item) {
        const u = window.efUU;
        if (!u) return mount(panel);
        const { slot, n } = item.uu;
        const chosen = u.has(slot), second = slot === 'second_uu';
        const focused = focusKey(document.activeElement);
        const scrollTop = panel.scrollTop;
        const key = uuKey(slot, n), baseKey = uuKey(slot, 0);
        panel.innerHTML = `<div class="tt-insp-head">
                <img class="tt-insp-icon" src="${esc(u.image(slot))}" alt="">
                <div>
                    <div class="tt-insp-title">${esc(u.name(slot, n))}</div>
                    <div class="tt-insp-kind">${second ? 'Second unique unit' : 'Unique unit'} · Castle${n ? ' · its Elite upgrade' : ''}</div>
                </div>
            </div>
            <div class="tt-insp-note">${second
                ? 'Trained at the Castle beside your first unique unit, its Elite upgrade below it. Unique techs and cards for "the unique unit", like Anarchy, reach both.'
                : 'Your civilization\'s own unit, trained at the Castle, its Elite upgrade below it in the Imperial Age.'}</div>
            <button type="button" class="tt-insp-reset" id="tt-uu-pick">${chosen ? 'Change unit…' : 'Choose a unit…'}</button>
            ${second ? '<button type="button" class="tt-insp-reset" id="tt-uu-remove">Remove the second unique unit</button>' : ''}
            ${chosen && n === 1 ? `<label class="tt-insp-include"><input type="checkbox" id="tt-uu-no-elite" ${u.noElite(slot) ? 'checked' : ''}>
                <span>No Elite upgrade</span></label>` : ''}
            <div id="tt-insp-body"></div>
            <div id="tt-uu-host" class="tt-uu-host"></div>`;
        panel.querySelector('#tt-uu-pick').addEventListener('click', () => u.pick(slot));
        const rm = panel.querySelector('#tt-uu-remove');
        rm?.addEventListener('click', () => {
            if (!rm.dataset.armed) {
                rm.dataset.armed = '1';
                rm.textContent = 'Click again to remove it';
                return;
            }
            u.remove(slot);
        });
        panel.querySelector('#tt-uu-no-elite')?.addEventListener('change', () => { u.toggleElite(slot); later(); });
        if (!chosen) return;
        u.mount(panel.querySelector('#tt-uu-host'), slot);
        const base = await uuInfo(u.km(slot), n);
        if (!current || current.item !== item) return;      // clicked elsewhere meanwhile
        const body = panel.querySelector('#tt-insp-body');
        if (!base || base.status !== 'ok') {
            body.innerHTML = `<div class="tt-insp-note">${base && base.status === 'no_dat'
                ? 'Point Empire Forge at your game (step 1) to see and edit stats.'
                : n ? 'This unit has no Elite of its own to edit.' : 'This unit has no stats to edit.'}</div>`;
            return;
        }
        const inf = clone(base);
        inf.unit = base.id;                                  // the game unit, for its looks
        inf.id = key;
        unitNames[baseKey] = u.name(slot, 0);
        if (n === 1) {
            // Cost, train time and what it builds come down from the base, as
            // down a tree line (civ_overrides._uu_tier_edits).
            inf.line_before = [baseKey];
            const b = u.tierEdit(slot, 0);
            if (b.builds !== undefined && u.tierEdit(slot, 1).builds === undefined) {
                inf.builds = b.builds;
                inf.builds_carried = true;
            }
            const up = base.upgrade || { cost: { food: 0, wood: 0, stone: 0, gold: 0 }, time: 0 };
            inf.upgrade = { id: `${key}u`, name: u.name(slot, 1), any: true,
                            cost: Object.assign({ food: 0, wood: 0, stone: 0, gold: 0 }, up.cost), time: up.time,
                            note: base.upgrade ? '' : 'Built with the mod: leave it empty for the standard price.' };
        }
        body.innerHTML = unitBody(inf, 'unit');
        const status = body.querySelector('#tt-insp-fu-status');
        if (status) status.textContent = '';
        wire(body, inf, 'unit');
        redecorate();
        panel.scrollTop = scrollTop;
        restoreFocus(focused);
    }

    // The Castle's "+" once it has its extra unit.
    function renderCastleFull() {
        panel.innerHTML = `<div class="tt-insp-head"><div>
                <div class="tt-insp-title">What if I want more?</div>
                <div class="tt-insp-kind">Castle</div>
            </div></div>
            <div class="tt-insp-note">A civilization trains two units of its own at the Castle: its unique unit and one
                more, its second unique unit, standard or built from any unit. Both fit on the Castle's first page without moving
                anything players already know.</div>
            <div class="tt-insp-note">Want a third? Add it to another building with its <b>+</b>. It gets its own
                upgrades, and you can tell the computer player how to use it.</div>
            <div class="tt-insp-note">Need more at the Castle itself? That means rearranging the Castle: shared
                technologies like Conscription and Hoardings would move to its second page as copies, and the computer
                player likely wouldn't research them. You can do it yourself with a script after the build:
                <a href="https://empireforge.app/extend/" target="_blank" rel="noopener">Extend your mod</a>.</div>`;
    }

    async function render() {
        if (!panel || !current) return;
        window.efUU?.unmount();          // the unique-unit panels survive a redraw
        const { item } = current;
        if (item.uu) return renderUU(item);
        if (item.add && item.add.full) return renderCastleFull();
        if (item.add) return renderPicker(item);
        if (item.added) return renderAdded(item);
        if (item.bupgrade) return renderBuildingUpgrade(item);
        const focused = focusKey(document.activeElement);
        const scrollTop = panel.scrollTop;
        const kind = kindOf(item);
        const name = nameOf(item) || ((typeof formatName === 'function' && data.strings)
            ? formatName(data.strings[item.name_string_id] || item.name) : item.name);
        const icon = item.image_url || (typeof _imgroot === 'string' && item.picture_index !== undefined
            ? `${_imgroot}/${item.use_type}/${item.picture_index}.png` : '');
        panel.innerHTML = `<div class="tt-insp-head">
                ${icon ? `<img class="tt-insp-icon" src="${esc(icon)}" alt="">` : ''}
                <div>
                    <div class="tt-insp-title">${esc(String(name).replace(/\n/g, ' '))}</div>
                    <div class="tt-insp-kind">${kind === 'tech' ? 'Technology' : kind === 'building' ? 'Building' : 'Unit'}</div>
                </div>
            </div>
            ${item.linked ? linkedNote(item) : item.real && item.real.restore ? undoRow(item, name) : includeRow(item)}
            ${window._ttCanExtend?.(item) ? `<button type="button" class="tt-insp-reset" id="tt-insp-extend"
                title="A further upgrade for this line, like the Imperial Skirmisher">Add an upgrade after it…</button>` : ''}
            ${window._ttCanReplace?.(item) ? `<button type="button" class="tt-insp-reset" id="tt-insp-replace"
                title="Its upgrade gives another unit instead, like the Savar for the Paladin">Replace with another unit…</button>` : ''}
            ${_isSelected(item) ? alsoAtHtml(item) : ''}
            <div id="tt-insp-body"><div class="tt-insp-loading">Loading stats…</div></div>`;
        wireAlsoAt(item);
        panel.querySelector('#tt-insp-extend')?.addEventListener('click', () => extend(item));
        panel.querySelector('#tt-insp-replace')?.addEventListener('click', () => replace(item));
        const undo = panel.querySelector('#tt-insp-undo');
        undo?.addEventListener('click', () => {
            if (!undo.dataset.armed) {
                undo.dataset.armed = '1';
                undo.textContent = 'Click again to undo the replacement';
                return;
            }
            _toggleNode(item, current.element_height);
            _treeChanged();
            later();
        });
        panel.querySelector('#tt-insp-include')?.addEventListener('change', () => {
            _toggleNode(item, current.element_height);
            _treeChanged();
            later();
        });

        const inf = await info(kind, item.node_id);
        if (!current || current.item !== item) return;      // clicked elsewhere meanwhile
        const body = panel.querySelector('#tt-insp-body');
        if (!inf || inf.status === 'no_dat') {
            body.innerHTML = `<div class="tt-insp-note">Point Empire Forge at your game (step 1) to see and edit stats.</div>`;
            return;
        }
        if (inf.status !== 'ok') {
            body.innerHTML = `<div class="tt-insp-note">This node has no stats to edit.</div>`;
            return;
        }
        if (inf.upgrade) upgradeOf[item.node_id] = inf.upgrade.id;
        // Names for the "From the Knight edit" notes.
        await Promise.all((inf.line_before || []).map(a => info('unit', a)));
        if (!current || current.item !== item) return;
        body.innerHTML = ageRow(item, inf, kind) + (kind === 'tech' ? techBody(inf) : unitBody(inf, kind));
        body.querySelector('#tt-insp-age')?.addEventListener('change', async e => {
            const v = +e.target.value;
            const was = kind === 'building' ? (unitEdit(item.node_id).age ?? gameAgeOf(inf)) : null;
            (kind === 'tech' ? setTechField : setUnitField)(item.node_id, 'age', v === gameAgeOf(inf) ? null : v);
            // Back to the game's age: nothing to list, so no opt-out to keep.
            if (v === gameAgeOf(inf)) (kind === 'tech' ? setTechField : setUnitField)(item.node_id, 'show_bonus', null);
            // A building moved later takes the units and techs moved earlier
            // with it, as many ages (none ends up before it).
            if (kind === 'building' && v > was) await shiftContents(item, (own, game) => Math.max(v, own + v - was));
            relayout(item.id);
        });
        body.querySelector('#tt-insp-age-bonus')?.addEventListener('change', e => {
            (kind === 'tech' ? setTechField : setUnitField)(item.node_id, 'show_bonus', e.target.checked ? null : false);
            window._ttCommit?.();
        });
        body.querySelector('#tt-insp-shift')?.addEventListener('click', async () => {
            const own = unitEdit(item.node_id).age;
            if (own == null) return;
            const n = gameAgeOf(inf) - own;
            await shiftContents(item, (_, game) => Math.max(own, game - n), true);
            relayout(item.id);
        });
        wire(body, inf, kind);
        redecorate();
        panel.scrollTop = scrollTop;
        restoreFocus(focused);
        if (kind !== 'tech') fillUpgrades(body, inf, kind);
    }

    // A moved building's units and techs (the user, 2026-11-18: a Feudal
    // University with Castle techs was no use).  `to(own, game)` gives each
    // one's new age from its edited and its game age; `all` includes the ones
    // not yet moved, else only those already earlier than the game's.  One
    // that can't move (available from the start, tangled requirements) stays.
    async function shiftContents(building, to, all = false) {
        for (const kid of window._ttItemsOf?.(building.node_id) || []) {
            const k = kindOf(kid);
            const ki = await info(k, kid.node_id);
            const mv = ki && ki.status === 'ok' ? ki.age_move : null;
            if (!mv || !mv.ok) continue;
            const own = (k === 'tech' ? techEdit(kid.node_id) : unitEdit(kid.node_id)).age;
            if (own == null && !all) continue;
            const age = to(own ?? mv.age, mv.age);
            (k === 'tech' ? setTechField : setUnitField)(kid.node_id, 'age', age < mv.age ? age : null);
        }
    }

    // "Available from": an age earlier than the game's, down to its building's
    // and the unit or tech before it (civ_overrides._apply_age_moves) — or, for
    // a unit or building, later, up to the Imperial Age (Mahazona, 2026-12-08:
    // the Elephant Archer in Imperial; add_unit_need with the age's tech).
    function gameAgeOf(inf) {
        return inf.age_move && inf.age_move.ok ? inf.age_move.age : (inf.game_age || 1);
    }
    function ageOptions(item, inf, kind) {
        const mv = inf.age_move && inf.age_move.ok ? inf.age_move : null;
        const later = kind !== 'tech' && inf.age_later && !addedRef(item.node_id);
        if (!mv && !later) return null;
        const game = mv ? mv.age : (inf.game_age || 1);
        const own = (kind === 'tech' ? techEdit(item.node_id) : unitEdit(item.node_id)).age;
        const lo = mv ? Math.min(game, window._ttMinAge ? window._ttMinAge(item) : 1) : game;
        const hi = later ? 4 : game;
        const opts = [];
        for (let a = lo; a <= hi; a++) {
            opts.push(`<option value="${a}" ${a === (own ?? game) ? 'selected' : ''}>${AGE_NAMES[a - 1]}${a === game ? ' (the game\'s)' : ''}</option>`);
        }
        return { opts, own, game };
    }
    function ageRow(item, inf, kind) {
        const ao = ageOptions(item, inf, kind);
        if (!ao) return '';
        const { opts, own } = ao;
        const n = kind === 'building' && own != null ? Math.max(0, gameAgeOf(inf) - own) : 0;
        return `<div class="tt-insp-row"><label class="tt-insp-label" for="tt-insp-age">Available from</label>
            <select id="tt-insp-age" class="${own != null ? 'is-edited' : ''}" ${opts.length < 2 ? 'disabled' : ''}
                title="${opts.length < 2 ? 'Its building, or what comes before it, isn\'t available any earlier' : ''}">${opts.join('')}</select></div>`
            // #149: a move is listed among the civ bonuses in game ("Gillnets
            // available in Feudal Age") unless unticked; only the opt-out is saved.
            + (own != null && !addedRef(item.node_id) ? `<label class="tt-insp-include">
                <input type="checkbox" id="tt-insp-age-bonus"
                       ${(kind === 'tech' ? techEdit(item.node_id) : unitEdit(item.node_id)).show_bonus === false ? '' : 'checked'}>
                <span>Show as a civ bonus in-game</span></label>` : '')
            + (n > 0 ? `<button type="button" class="tt-insp-reset" id="tt-insp-shift"
                title="Each of its units and techs ${n} age${n > 1 ? 's' : ''} earlier than the game's, none before the building">Move its units and techs up ${n} age${n > 1 ? 's' : ''}</button>` : '');
    }

    // "Also needs" (#144): a tech it waits for, as the Hand Cannoneer waits for
    // Chemistry (civ_overrides._apply_node_needs).  The techs are the custom
    // bonus composer's list.
    let needTechs = null;
    function loadNeedTechs() {
        if (!needTechs) needTechs = fetch('/api/builder/custom-bonus/catalog').then(r => r.json())
            .then(c => c.techs || []).catch(() => []);
        return needTechs;
    }
    // An added line's first tier may wait for a tech too (#161): its own
    // hidden "available" tech takes the requirement.  Not an upgrade's tiers:
    // they come from researching (an extension, a replacement, tiers after 1).
    function addedNeeds(inf) {
        const ref = addedRef(inf.id);
        return ref && !ref.up && ref.n === 0 && ref.line.from == null && ref.line.replaces == null
            ? { ok: true } : null;
    }
    function needsRow(inf, e) {
        if (!inf.needs.ok) {
            return `<div class="tt-insp-row"><span class="tt-insp-label">Also needs</span>
                <div class="tt-insp-note">Not for this one: ${esc(inf.needs.why)}.</div></div>`;
        }
        loadNeedTechs().then(list => {
            const sel = panel && panel.querySelector('#tt-insp-needs');
            if (!sel || sel.dataset.filled) return;
            sel.dataset.filled = '1';
            [...sel.options].filter(o => o.textContent === '…').forEach(o => o.remove());
            sel.insertAdjacentHTML('beforeend', list.map(t =>
                `<option value="${t.id}" ${t.id === e.needs ? 'selected' : ''}>${esc(t.name)}</option>`).join(''));
        });
        return `<div class="tt-insp-row"><label class="tt-insp-label" for="tt-insp-needs">Also needs</label>
            <select id="tt-insp-needs" class="${e.needs != null ? 'is-edited' : ''}">
                <option value="">Nothing more (the game's)</option>
                ${e.needs != null ? `<option value="${e.needs}" selected>…</option>` : ''}</select></div>
            <div class="tt-insp-note">It becomes available only once this is researched, as the Hand Cannoneer waits for Chemistry.</div>`;
    }

    // A charge on any unit (#137), as the unique unit's (civ_overrides.write_charge):
    // a charge attack (the Comitatenses'), or a dodge — one melee hit (the Iron
    // Pagoda, every 40 s) or projectiles (the Shrivamsha Rider, 5, one per 4 s).
    const CHARGE_KINDS = { attack: 'Charge attack', melee: 'Ignores one melee hit', ranged: 'Dodges projectiles' };
    const DODGE_SECS = { melee: 40, ranged: 4 };
    const DODGE_STORED = { melee: 1, ranged: 5 };     // #158: the most it holds
    function chargeOf(e) { return e.charge_pool != null ? 'attack' : e.defense_charge || ''; }
    function chargeSection(inf, e) {
        const game = inf.charge;
        const gameLabel = !game ? 'None' : game.kind === 'attack' ? `Charge attack (+${game.pool})`
            : game.kind === 'other' ? 'Its own special charge' : CHARGE_KINDS[game.kind];
        const mine = chargeOf(e);
        const opts = Object.entries(CHARGE_KINDS).filter(([k]) => k !== 'attack' || inf.fights)
            .map(([k, l]) => `<option value="${k}" ${k === mine ? 'selected' : ''}>${l}</option>`).join('');
        const fields = mine === 'attack' ? `
            <div class="tt-insp-row">${label('tt-insp-charge_pool', 'Bonus damage', game && game.kind === 'attack' ? game.pool : '',
                                             !!(game && game.kind === 'attack'))}
                ${numInput({ id: 'tt-insp-charge_pool', value: e.charge_pool, base: 10, step: 1, min: 1, max: 1000 })}</div>
            <div class="tt-insp-row">${label('tt-insp-charge_rate', 'Recharge per second', game && game.kind === 'attack' ? game.rate : '',
                                             !!(game && game.kind === 'attack'))}
                ${numInput({ id: 'tt-insp-charge_rate', value: e.charge_rate, base: 0.25, step: 0.05, min: 0.01, max: 100 })}</div>`
            : mine ? `
            <div class="tt-insp-row">${label('tt-insp-defense_recharge', 'Seconds per charge', game && game.kind === mine ? game.secs : '',
                                             !!(game && game.kind === mine))}
                ${numInput({ id: 'tt-insp-defense_recharge', value: e.defense_recharge, base: DODGE_SECS[mine], step: 1, min: 0.5, max: 600 })}</div>
            <div class="tt-insp-row">${label('tt-insp-defense_stored', 'Charges stored', game && game.kind === mine ? game.pool : '',
                                             !!(game && game.kind === mine))}
                ${numInput({ id: 'tt-insp-defense_stored', value: e.defense_stored, base: DODGE_STORED[mine], step: 1, min: 1, max: 100 })}</div>` : '';
        return `<div class="tt-insp-section">Charge</div>
            <div class="tt-insp-row"><label class="tt-insp-label" for="tt-insp-charge">Charge</label>
                <select id="tt-insp-charge" class="${mine ? 'is-edited' : ''}"><option value="">The game's: ${esc(gameLabel)}</option>${opts}</select></div>
            ${fields}
            ${mine && game ? `<div class="tt-insp-note">A unit has one charge: this replaces its own (${esc(gameLabel)}).</div>` : ''}`;
    }

    // #155: the form a unit switches into (the Ratha's melee mode, the
    // Immortal's ranged one).  The stats above reach it as the same difference;
    // a number set here is its own instead (civ_overrides._apply_unit_edits).
    const FORM_FIELDS = ['attack', 'range', 'min_range', 'reload', 'attack_delay'];
    function formSection(inf, e) {
        const sw = inf.switch, own = e.form || {};
        const rows = STAT_FIELDS.filter(([f]) => FORM_FIELDS.includes(f) && STAT_FIELDS.find(r => r[0] === f)[5](sw))
            .map(([f, nm, step, min, max]) => {
                const id = `tt-insp-form-${f}`;
                return `<div class="tt-insp-row">${label(id, nm, sw[f], own[f] !== undefined)}
                    <div class="tt-insp-group"><span class="tt-insp-addon" aria-hidden="true">${statIcon(f)}</span>
                    ${numInput({ id, value: own[f], base: sw[f], step, min, max: statMax(sw, f, max) })}</div></div>`;
            }).join('');
        if (!rows) return '';
        return `<div class="tt-insp-section">Its other form: ${esc(sw.name)}</div>
            <div class="tt-insp-note">It switches into this. Your changes above reach it as the same difference;
                a number set here is its own instead.</div>
            <div class="tt-insp-grid">${rows}</div>`;
    }

    // #160: stats gained on reaching each age, as the Scout and Camel Scout
    // grow (civ_overrides.write_age_gains; civ_schema.AGE_GAIN_FIELDS).
    const GAIN_FIELDS = [['hp', 'HP', 1000, () => true], ['attack', 'Attack', 50, i => i.fights],
                         ['melee', 'Melee armor', 20, () => true], ['pierce', 'Pierce armor', 20, () => true],
                         ['range', 'Range', 5, i => i.fights && i.range > 0], ['los', 'Line of sight', 10, () => true]];
    function gainsSection(inf, e) {
        const own = e.age_gains || {};
        const rows = GAIN_FIELDS.filter(([, , , show]) => show(inf)).map(([f, nm, max]) => {
            const id = `tt-insp-gain-${f}`;
            return `<div class="tt-insp-row">${label(id, `+ ${nm}`, '', false)}
                <div class="tt-insp-group"><span class="tt-insp-addon" aria-hidden="true">${statIcon(f)}</span>
                ${numInput({ id, value: own[f], base: 0, step: 1, min: 0, max })}</div></div>`;
        }).join('');
        return `<div class="tt-insp-section">Each age reached</div>
            <div class="tt-insp-note">Gained on reaching the Feudal, Castle and Imperial Age, as the Scout Cavalry
                grows (+2 attack in Feudal). Three ages at +10 HP is +30 HP in the Imperial Age.</div>
            <div class="tt-insp-grid">${rows}</div>`;
    }

    // #165: resources villagers may drop off here (civ_overrides.write_drop_off).
    const DROP_RES = [['food', 'Food'], ['wood', 'Wood'], ['gold', 'Gold'], ['stone', 'Stone']];
    function dropSection(inf, e) {
        const game = new Set(inf.drop_off || []), mine = new Set(e.drop_off || []);
        return `<div class="tt-insp-section">Drop-off</div>
            <div class="tt-insp-note">Villagers can bring these here, as they bring wood to a Lumber Camp.</div>
            <div class="tt-insp-drop">${DROP_RES.map(([r, nm]) => `<label class="tt-insp-include">
                <input type="checkbox" data-drop="${r}" ${game.has(r) || mine.has(r) ? 'checked' : ''}
                       ${game.has(r) ? 'disabled title="The game\'s own"' : ''}>
                <img src="/static/aoe2techtree/img/${r}.png" alt="" style="width:16px;height:16px"> <span>${nm}</span></label>`).join('')}</div>`;
    }

    // A field's most: the attack delay can't pass its animation's last frame.
    const statMax = (inf, f, max) => f === 'attack_delay' && inf.attack_delay_max != null ? inf.attack_delay_max : max;

    function label(id, nm, base, edited, tip) {
        return `<label class="tt-insp-label" for="${id}"${tip ? ` title="${esc(tip)}"` : ''}><span class="tt-insp-label-text">${esc(nm)}</span>
            <span class="tt-insp-base">${edited ? `game: ${esc(base)}` : ''}</span></label>`;
    }

    function unitBody(inf, kind) {
        const e = unitEdit(inf.id);
        const rows = STAT_FIELDS.filter(f => f[5](inf)).map(([f, nm, step, min, max]) => {
            const id = `tt-insp-${f}`;
            max = statMax(inf, f, max);
            return `<div class="tt-insp-row">${label(id, nm, inf[f], e[f] !== undefined, STAT_TIPS[f])}
                <div class="tt-insp-group"><span class="tt-insp-addon" aria-hidden="true">
                    ${statIcon(f)}</span>
                ${numInput({ id, value: e[f], base: inf[f], step, min, max })}</div>
                <div class="tt-insp-fu" data-fu="${f}"></div></div>`;
        }).join('');

        const tr = effectiveTrain(inf);
        const trainName = kind === 'building' ? 'Build time' : 'Train time';
        const trainNote = tr.from ? `<div class="tt-insp-note">From the ${esc(lineName(tr.from))} edit.</div>` : '';

        const ec = effectiveCost(inf);
        const costNote = ec.from
            ? `<div class="tt-insp-note">From the ${esc(lineName(ec.from))} edit. Change it here to give this tier its own.</div>`
            : '';
        const lineNote = (inf.line_after || []).length
            ? `<div class="tt-insp-note">Cost and ${trainName.toLowerCase()} carry on to later upgrades unless they have their own.</div>`
            : '';

        const notes = [];
        if (kind === 'building' && inf.forms > 1)
            notes.push('Buildings gain hit points and armour each age. Your change is added to every age\'s value.');
        else if (inf.forms > 1)
            notes.push(`This unit has ${inf.forms} forms in the game (${inf.id === 83 ? 'one per villager task' : 'packed, carrying and so on'}); the change reaches all of them.`);

        const nameRow = kind === 'unit' && current && canRename(current.item) ? `
            <div class="tt-insp-row tt-insp-name-row">${label('tt-insp-name', 'Name', inf.name, e.name !== undefined)}
                <input type="text" class="tt-insp-num tt-insp-text${e.name ? ' is-edited' : ''}" id="tt-insp-name"
                    maxlength="40" autocomplete="off" spellcheck="false"
                    placeholder="${esc(inf.name)}" value="${esc(e.name || '')}"></div>` : '';

        return `
            ${nameRow}
            ${kind === 'unit' && !addedRef(inf.id) ? lookRow(inf) : ''}
            ${kind === 'unit' && (inf.builds != null || inf.can_build) && inf.builds !== 199 ? buildsRow(inf, e) : ''}
            ${kind === 'building' && inf.id === 1665 ? donjonRow() : ''}
            ${notes.map(n => `<div class="tt-insp-note">${esc(n)}</div>`).join('')}
            <div class="tt-insp-section">Stats <span class="tt-insp-fu-status" id="tt-insp-fu-status">working out upgrades…</span></div>
            <div class="tt-insp-grid">${rows}
                <div class="tt-insp-row">${label('tt-insp-train', trainName, inf.train, e.train !== undefined)}
                    ${numInput({ id: 'tt-insp-train', value: e.train, base: tr.train, step: 1, min: 1, max: SHORT })}
                    <div class="tt-insp-fu" data-fu="train"></div></div>
            </div>${trainNote}
            ${kind === 'unit' && inf.switch ? formSection(inf, e) : ''}
            ${kind === 'unit' ? gainsSection(inf, e) : ''}
            ${kind === 'building' && inf.drop_off ? dropSection(inf, e) : ''}
            ${kind === 'unit' ? `<label class="tt-insp-include">
                <input type="checkbox" id="tt-insp-no-convert" ${e.no_convert || inf.no_convert ? 'checked' : ''}
                       ${inf.no_convert ? 'disabled title="The game\'s own: this unit can\'t be converted"' : ''}>
                <span>Cannot be converted</span></label>` : ''}
            ${addedNeeds(inf) ? needsRow({ ...inf, needs: addedNeeds(inf) }, e) : !addedRef(inf.id) && inf.needs ? needsRow(inf, e) : ''}
            ${kind === 'unit' ? chargeSection(inf, e) : ''}
            ${inf.fights ? bonusSection(inf) : ''}
            ${kind === 'unit' && window.ArmourClasses ? '<div id="tt-insp-armour"></div>' : ''}
            <div class="tt-insp-section">Cost ${e.cost ? '<button type="button" class="tt-insp-link" id="tt-insp-cost-reset">use the game\'s</button>' : ''}</div>
            ${costBlock('tt-insp-cost', ec.cost, inf.cost)}
            <div class="tt-insp-fu" data-fu="cost"></div>
            <div class="tt-insp-error" id="tt-insp-cost-error"></div>
            ${costNote}${lineNote}
            ${inf.upgrade ? upgradeSection(inf.upgrade) : ''}
            ${(Object.keys(e).length || (inf.upgrade && edits.tech_edits[String(inf.upgrade.id)]))
                ? '<button type="button" class="tt-insp-reset" id="tt-insp-reset">Reset everything on this unit</button>' : ''}
            ${kind === 'unit' && !addedRef(inf.id) && !uuRef(inf.id) && lineChanges(inf.id).many
                ? '<button type="button" class="tt-insp-reset" id="tt-insp-line-reset">Reset this line</button>' : ''}
            ${kind === 'unit' && !addedRef(inf.id) && !uuRef(inf.id) ? '<div id="tt-insp-lib"></div>' : ''}`;
    }

    // "Reset this line": the game's line this unit is in (Militia to Champion),
    // as the game has it.  Clears every unit's edits and its upgrade's, and
    // removes the added units hanging off it: upgrades after it and
    // replacements in it.  What's ticked stays — that's the tree, a separate
    // choice (the user, 2026-11-20).
    function lineUnits(id) {
        const before = lines.before || {};
        const out = new Set([+id, ...(before[id] || []).map(Number)]);
        for (let grew = true; grew;) {
            grew = false;
            for (const [u, anc] of Object.entries(before)) {
                if (!out.has(+u) && anc.some(a => out.has(+a))) { out.add(+u); grew = true; }
            }
        }
        return [...out];
    }
    function lineChanges(id) {
        const units = lineUnits(id);
        const own = new Set(units);
        const unitKeys = units.map(String).filter(k => edits.unit_edits[k]);
        const techKeys = units.map(u => lines.upgrade[u]).filter(t => t != null && edits.tech_edits[String(t)]).map(String);
        const added = edits.added_lines.filter(l => own.has(l.from) || own.has(l.replaces));
        const edited = units.filter(u => edits.unit_edits[String(u)]
            || (lines.upgrade[u] != null && edits.tech_edits[String(lines.upgrade[u])])).length;
        const total = unitKeys.length + techKeys.length + added.length;
        // Only worth a button of its own when it does more than this unit's reset.
        const many = total > 0 && (units.length > 1 || added.length > 0)
            && total > (edits.unit_edits[String(id)] ? 1 : 0) + (techKeys.includes(String(lines.upgrade[id])) ? 1 : 0);
        return { unitKeys, techKeys, added, edited, many };
    }

    // Look: another civ's own version of this unit, its art and its name on
    // the same unit (civ_overrides._apply_unit_skins) — the Palintonon is the
    // Athenians' Trebuchet.
    const skinName = s => s.name.replace(/\s*\(.*\)$/, '');
    const civList = cs => cs.length > 2 ? `${cs[0]} and ${cs.length - 1} more` : cs.join(' and ');
    function skinIcon(id, s) {
        return `/api/unit-icon/${id}?civ=${s.civ_index}${datQuery()}`;
    }
    function lookRow(inf) {
        const skins = inf.skins || [];
        if (!skins.length && !inf.looks) return '';
        const e = unitEdit(inf.id);
        const skin = e.skin && skins.find(s => s.civ === e.skin);
        const wear = e.appearance != null ? lookName(e.appearance, e.appearance_civ) : null;
        const now = skin ? `${skinName(skin)} (${civList(skin.civs)})` : wear || 'Its own';
        const img = skin ? skinIcon(inf.id, skin) : e.appearance != null ? lookImg(e.appearance, e.appearance_civ) : null;
        return `<div class="tt-insp-lookrow"><span class="tt-insp-label">Look</span>
                ${img ? `<img class="tt-insp-lookimg" src="${esc(img)}" alt="">` : ''}
                <span class="tt-insp-basename">${esc(now)}</span>
                <button type="button" class="tt-insp-link" id="tt-insp-look">change</button></div>
                ${keepProjectileBox(e.appearance != null && !skin && inf.range > 0, e.keep_projectile, 'tt-insp-keep-proj')}`;
    }

    // #200: under another ranged kind's look (a bow on a gun, the Gastraphetoros
    // on an archer) the unit fires the look's shot unless this is ticked.
    function keepProjectileBox(show, on, id) {
        return show ? `<label class="tt-insp-include" title="Under a look of the other ranged kind (a bow or a gun), the unit fires the look's projectile. Tick to keep its own.">
                <input type="checkbox" id="${id}" ${on ? 'checked' : ''}> Keep its own projectile</label>` : '';
    }

    // #194: the one building a builder unit puts up (the Serjeant's Donjon):
    // any building in this civ's tree, or its own.  A soldier with none may be
    // given one (2.8.0); -1 is "nothing", the game's.
    function buildsRow(inf, e) {
        const own = inf.builds ?? -1;
        const cur = e.builds ?? own;
        const name = id => window._ttBuildingName?.(id) || `building ${id}`;
        const whose = inf.builds_carried ? 'the tier before' : "the game's";
        const opts = [{ id: own, name: own < 0 ? `Nothing (${whose})` : `${name(own)} (${whose})` },
                      ...(window._ttTreeBuildings?.() || []).filter(b => b.id !== own)];
        return `<div class="tt-insp-row"><label class="tt-insp-label" for="tt-insp-builds">Builds</label>
            <select id="tt-insp-builds" class="${e.builds != null ? 'is-edited' : ''}"
                title="The building it can put up, with its own button">${opts.map(o =>
                `<option value="${o.id}" ${o.id === cur ? 'selected' : ''}>${esc(o.name)}</option>`).join('')}</select></div>`;
    }

    // 2.8.0: when the Donjon trains the unique units (civ_appender.
    // _donjon_uu_feudal).  The Serjeant is Feudal there whatever this says.
    function donjonRow() {
        const cur = window.efCiv?.get('donjon_uu') || '';
        const opts = [['', 'From the Castle Age'], ['feudal', 'From the Feudal Age'],
                      ['feudal_weaker', 'From the Feudal Age, weaker until the Castle Age']];
        return `<div class="tt-insp-row"><label class="tt-insp-label" for="tt-insp-donjon-uu">Unique units</label>
            <select id="tt-insp-donjon-uu" class="${cur ? 'is-edited' : ''}"
                title="When the Donjon trains your unique units. Weaker: a third less HP, half the armour and 37.5% less attack until the Castle Age, as the Sicilians' Serjeant">${opts.map(([v, t]) =>
                `<option value="${v}" ${v === cur ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select></div>`;
    }

    function pickLook(inf) {
        const skins = inf.skins || [];
        const e = unitEdit(inf.id);
        const own = inf.name.replace(/\s*\(.*\)$/, '');
        // The name follows a civ's version, unless the player named it themselves.
        const autoName = () => { const n = unitEdit(inf.id).name; return !n || skins.some(s => skinName(s) === n); };
        openUnitPicker({
            title: `Choose a look for the ${own}`,
            sub: 'Another civilization\'s own version of it (its art and name), or another unit of the same kind '
                + 'and size. It stays the same unit, so its upgrades and bonuses still reach it.',
            // Its own unit's civ versions are the skins above, not looks.
            pool: inf.looks ? looksFor(inf.unit ?? inf.id).then(ls => ls.filter(l => !(l.skin && l.id === (inf.unit ?? inf.id)))) : Promise.resolve([]),
            current: e.skin ? null : e.appearance, currentCiv: e.skin ? null : e.appearance_civ, ownLook: inf.unit ?? inf.id,
            ownSelected: !e.skin && e.appearance == null, currentSkin: e.skin || null,
            skins: skins.map(s => ({ civ: s.civ, civ_index: s.civ_index, name: skinName(s), sub: civList(s.civs),
                                     title: s.civs.join(', '), img: skinIcon(inf.id, s) })),
            onSkin: civ => {
                const auto = autoName();
                setUnitField(inf.id, 'appearance', null);
                setUnitField(inf.id, 'appearance_civ', null);
                setUnitField(inf.id, 'skin', civ);
                const s = skins.find(x => x.civ === civ);
                // A same-name version (the Chronicles civs' Battering Ram) keeps the unit's own name.
                if (auto) setUnitField(inf.id, 'name', s && skinName(s) !== own ? skinName(s) : null);
                later();
            },
            onPick: (id, extra) => {
                if (autoName()) setUnitField(inf.id, 'name', null);
                setUnitField(inf.id, 'skin', null);
                setUnitField(inf.id, 'appearance', id);
                setUnitField(inf.id, 'appearance_civ', id != null && extra && extra.skin ? extra.skin : null);
                later();
            },
        });
    }

    function lineName(uid) {
        return unitNames[uid] || `unit ${uid}`;
    }

    function bonusSection(inf) {
        const e = unitEdit(inf.id).bonus || {};
        const base = Object.fromEntries((inf.bonus || []).map(b => [String(b.cls), b.amount]));
        const shown = Object.assign({}, base, e);
        const names = Object.fromEntries((inf.bonus_classes || []).map(c => [String(c.cls), c.name]));
        const rows = Object.entries(shown).filter(([, a]) => a > 0).map(([cls, amount]) => `
            <div class="tt-insp-bonus">
                <span>+ vs ${esc(names[cls] || `class ${cls}`)}</span>
                <input type="number" class="tt-insp-num${e[cls] !== undefined ? ' is-edited' : ''}" data-cls="${cls}"
                    min="0" max="${SHORT}" step="1" value="${amount}">
                <button type="button" class="tt-insp-x" data-remove="${cls}" title="Remove">×</button>
                <div class="tt-insp-fu" data-fu="bonus:${cls}"></div>
            </div>`).join('');
        const options = (inf.bonus_classes || []).filter(c => !(shown[String(c.cls)] > 0))
            .map(c => `<option value="${c.cls}">${esc(c.name)}</option>`).join('');
        return `<div class="tt-insp-section">Bonus damage</div>
            ${rows || '<div class="tt-insp-note">None.</div>'}
            <div class="tt-insp-bonus-add">
                <select id="tt-insp-bonus-cls"><option value="">Add bonus vs…</option>${options}</select>
                <input type="number" class="tt-insp-num" id="tt-insp-bonus-amt" min="1" max="${SHORT}" step="1" placeholder="+">
                <button type="button" class="tt-insp-add" id="tt-insp-bonus-add">Add</button>
            </div>`;
    }

    function techCostBlock(prefix, tech) {
        const e = techEdit(tech.id);
        const shown = Object.assign({}, tech.cost, e.cost || {});
        // A vanilla tech's edit can only scale what it costs; an added line's
        // upgrade is our own tech and may cost anything (up to three).
        const only = tech.any ? null : RES.filter(r => tech.cost[r] > 0);
        return `${costBlock(prefix, shown, tech.cost, { only })}
            <div class="tt-insp-error" id="${prefix}-error"></div>
            <div class="tt-insp-row">${label(`${prefix}-time`, 'Research time', tech.time, e.time !== undefined)}
                ${numInput({ id: `${prefix}-time`, value: e.time, base: tech.time, step: 1, min: 0, max: SHORT,
                             disabled: !tech.time })}</div>`;
    }

    function upgradeSection(up) {
        return `<div class="tt-insp-section">Upgrade: ${esc(up.name)}</div>
            ${techCostBlock('tt-insp-up', up)}
            ${up.note ? `<div class="tt-insp-note">${esc(up.note)}</div>` : ''}`;
    }

    function techBody(inf) {
        const free = !RES.some(r => inf.cost[r] > 0);
        return `<div class="tt-insp-section">Research</div>
            ${free && !inf.time ? '<div class="tt-insp-note">Free and instant in the game; nothing to scale.</div>' : techCostBlock('tt-insp-tech', inf)}
            ${edits.tech_edits[String(inf.id)] ? '<button type="button" class="tt-insp-reset" id="tt-insp-reset">Reset this tech</button>' : ''}`;
    }

    // ── input wiring ────────────────────────────────────────────────────────
    function wire(body, inf, kind) {
        const rerender = later;

        if (kind === 'tech') {
            wireTechCost(body, 'tt-insp-tech', inf);
        } else {
            body.querySelector('#tt-insp-look')?.addEventListener('click', () => pickLook(inf));
            body.querySelector('#tt-insp-donjon-uu')?.addEventListener('change', ev => {
                window.efCiv?.set('donjon_uu', ev.target.value || null);
                ev.target.classList.toggle('is-edited', !!ev.target.value);
                window._ttRelayout?.();                      // the unique units' tiles move an age
            });
            body.querySelector('#tt-insp-builds')?.addEventListener('change', ev => {
                const v = +ev.target.value;
                setUnitField(inf.id, 'builds', v === (inf.builds ?? -1) ? null : v);
                rerender();
            });
            body.querySelector('#tt-insp-keep-proj')?.addEventListener('change', ev => {
                setUnitField(inf.id, 'keep_projectile', ev.target.checked || null);
                rerender();
            });
            const nm = body.querySelector('#tt-insp-name');
            nm?.addEventListener('change', () => {
                const v = nm.value.replace(/\s+/g, ' ').trim().slice(0, 40);
                setUnitField(inf.id, 'name', v && v !== inf.name ? v : null);
                rerender();
            });
            for (const [f, , step, min, max] of STAT_FIELDS) {
                const el = body.querySelector(`#tt-insp-${f}`);
                if (!el) continue;
                el.addEventListener('change', () => {
                    const v = el.value === '' ? null : clamp(parseFloat(el.value), min, statMax(inf, f, max), step);
                    setUnitField(inf.id, f, v === inf[f] ? null : v);
                    rerender();
                });
            }
            for (const [f, , step, min, max] of STAT_FIELDS) {
                const el = FORM_FIELDS.includes(f) && body.querySelector(`#tt-insp-form-${f}`);
                if (!el) continue;
                el.addEventListener('change', () => {
                    const form = Object.assign({}, unitEdit(inf.id).form);
                    const v = el.value === '' ? null : clamp(parseFloat(el.value), min, statMax(inf.switch, f, max), step);
                    if (v === null || v === inf.switch[f]) delete form[f]; else form[f] = v;
                    setUnitField(inf.id, 'form', Object.keys(form).length ? form : null);
                    rerender();
                });
            }
            body.querySelectorAll('[data-drop]').forEach(el => el.addEventListener('change', () => {
                const drop = [...body.querySelectorAll('[data-drop]')]
                    .filter(x => x.checked && !x.disabled).map(x => x.dataset.drop);
                setUnitField(inf.id, 'drop_off', drop.length ? drop : null);
                rerender();
            }));
            for (const [f, , max] of GAIN_FIELDS) {
                const el = body.querySelector(`#tt-insp-gain-${f}`);
                if (!el) continue;
                el.addEventListener('change', () => {
                    const gains = Object.assign({}, unitEdit(inf.id).age_gains);
                    const v = el.value === '' ? 0 : clamp(parseFloat(el.value), 0, max, 1);
                    if (!v) delete gains[f]; else gains[f] = v;
                    setUnitField(inf.id, 'age_gains', Object.keys(gains).length ? gains : null);
                    rerender();
                });
            }
            body.querySelector('#tt-insp-needs')?.addEventListener('change', ev => {
                setUnitField(inf.id, 'needs', ev.target.value === '' ? null : +ev.target.value);
                rerender();
            });
            // #137: a charge attack or a dodge.  One charge per unit, so a pick
            // clears the other kind's fields.
            body.querySelector('#tt-insp-charge')?.addEventListener('change', ev => {
                for (const f of ['charge_pool', 'charge_rate', 'defense_charge', 'defense_recharge', 'defense_stored']) setUnitField(inf.id, f, null);
                const k = ev.target.value;
                if (k === 'attack') setUnitField(inf.id, 'charge_pool', 10);
                else if (k) setUnitField(inf.id, 'defense_charge', k);
                rerender();
            });
            for (const [f, lo, hi] of [['charge_pool', 1, 1000], ['charge_rate', 0.01, 100], ['defense_recharge', 0.5, 600], ['defense_stored', 1, 100]]) {
                body.querySelector(`#tt-insp-${f}`)?.addEventListener('change', ev => {
                    const v = ev.target.value === '' ? null : Math.min(hi, Math.max(lo, parseFloat(ev.target.value)));
                    setUnitField(inf.id, f, f === 'charge_pool' && v == null ? 10 : v);
                    rerender();
                });
            }
            // #139: can't be converted, as the unique unit's trait.
            body.querySelector('#tt-insp-no-convert')?.addEventListener('change', ev => {
                setUnitField(inf.id, 'no_convert', ev.target.checked ? true : null);
                rerender();
            });
            const tr = body.querySelector('#tt-insp-train');
            tr?.addEventListener('change', () => {
                const v = tr.value === '' ? null : clamp(parseFloat(tr.value), 1, SHORT, 1);
                setUnitField(inf.id, 'train', v);
                rerender();
            });

            // Cost: the four boxes are the complete cost, so any change commits
            // all four — unless that needs more resource slots than the unit has.
            // An emptied box is that resource unedited (inherited or the game's), not 0.
            const err = body.querySelector('#tt-insp-cost-error');
            body.querySelectorAll('[id^="tt-insp-cost-"][data-res]').forEach(el => {
                el.addEventListener('change', () => {
                    const without = effectiveCost(Object.assign({}, inf, { id: -1 })).cost;
                    const cost = {};
                    body.querySelectorAll('[id^="tt-insp-cost-"][data-res]').forEach(x => {
                        const r = x.dataset.res;
                        cost[r] = x.value.trim() === '' ? (without[r] || 0)
                            : clamp(parseFloat(x.value), 0, SHORT, 1) || 0;
                    });
                    const used = RES.filter(r => cost[r] > 0).length;
                    if (used > inf.cost_slots) {
                        err.textContent = `This unit can cost at most ${inf.cost_slots} resource${inf.cost_slots === 1 ? '' : 's'}`
                            + ' (each unit has three cost slots, and one holds its population).';
                        return;
                    }
                    err.textContent = '';
                    // Back to what it would get anyway (inherited or the game's): drop the edit.
                    setUnitField(inf.id, 'cost', costEqual(cost, without) ? null : cost);
                    rerender();
                });
            });
            body.querySelector('#tt-insp-cost-reset')?.addEventListener('click', () => {
                setUnitField(inf.id, 'cost', null);
                rerender();
            });

            // Bonus damage
            const setBonus = (cls, amount) => {
                const e = Object.assign({}, unitEdit(inf.id).bonus || {});
                const base = (inf.bonus || []).find(b => String(b.cls) === String(cls));
                if ((base ? base.amount : 0) === amount) delete e[cls];
                else e[cls] = amount;
                setUnitField(inf.id, 'bonus', Object.keys(e).length ? e : null);
                rerender();
            };
            body.querySelectorAll('.tt-insp-bonus input[data-cls]').forEach(el => {
                el.addEventListener('change', () => setBonus(el.dataset.cls, clamp(parseFloat(el.value || '0'), 0, SHORT, 1) || 0));
            });
            body.querySelectorAll('[data-remove]').forEach(b => {
                b.addEventListener('click', () => setBonus(b.dataset.remove, 0));
            });
            body.querySelector('#tt-insp-bonus-add')?.addEventListener('click', () => {
                const cls = body.querySelector('#tt-insp-bonus-cls').value;
                const amt = clamp(parseFloat(body.querySelector('#tt-insp-bonus-amt').value), 1, SHORT, 1);
                if (cls !== '' && amt) setBonus(cls, amt);
            });

            if (inf.upgrade) wireTechCost(body, 'tt-insp-up', inf.upgrade);

            // Advanced: armour classes (static/js/armour_classes.js).
            const arm = body.querySelector('#tt-insp-armour');
            if (arm) {
                const dat = window.getDatPath ? window.getDatPath() : '';
                window.ArmourClasses.load(dat).then(classes => {
                    if (!arm.isConnected || !classes.length) return;
                    const e = unitEdit(inf.id);
                    window.ArmourClasses.render(arm, {
                        classes, prefix: 'tt-insp-ac', game: inf.armours || {}, edits: e.armour,
                        melee: e.melee ?? inf.melee, pierce: e.pierce ?? inf.pierce,
                        onChange: m => { setUnitField(inf.id, 'armour', m); rerender(); },
                        onStat: f => { const box = body.querySelector(`#tt-insp-${f}`);
                                       box?.scrollIntoView({ block: 'center', behavior: 'smooth' }); box?.focus(); },
                    });
                });
            }
        }

        const lineReset = body.querySelector('#tt-insp-line-reset');
        lineReset?.addEventListener('click', () => {
            const ch = lineChanges(inf.id);
            if (!lineReset.dataset.armed) {
                const parts = [];
                const n = ch.edited;
                if (n) parts.push(`undoes your changes to ${n} unit${n === 1 ? '' : 's'}`);
                if (ch.added.length) parts.push(`removes ${ch.added.map(l => tierName(`a${l.id}.0`)).join(', ')}`);
                lineReset.dataset.armed = '1';
                lineReset.textContent = `Click again: ${parts.join(' and ')}`;
                return;
            }
            for (const k of ch.unitKeys) delete edits.unit_edits[k];
            for (const k of ch.techKeys) delete edits.tech_edits[k];
            const gone = new Set(ch.added);
            if (gone.size) {
                edits.added_lines = edits.added_lines.filter(l => !gone.has(l));
                relayout(current && current.item.id);
            } else rerender();
        });
        const lib = body.querySelector('#tt-insp-lib');
        if (lib) fillLibRow(lib, inf);
        body.querySelector('#tt-insp-reset')?.addEventListener('click', () => {
            const ref = addedRef(inf.id);
            const uref = uuRef(inf.id);
            if (uref) window.efUU?.resetTier(uref.slot, uref.n);
            else if (ref) {
                delete ref.tier.edits;
                delete ref.tier.upgrade;
                // A replacement's upgrade is the game's own tech (renderAdded).
                if (inf.upgrade && typeof inf.upgrade.id === 'number') delete edits.tech_edits[String(inf.upgrade.id)];
            } else if (kind === 'tech') delete edits.tech_edits[String(inf.id)];
            else {
                delete edits.unit_edits[String(inf.id)];
                if (inf.upgrade) delete edits.tech_edits[String(inf.upgrade.id)];
            }
            rerender();
        });
    }

    // A game line's changes, saved (#150): "Save this line's changes", and
    // any saved for this line to put on it in their place.
    async function fillLibRow(box, inf) {
        const units = new Set(lineUnits(inf.id));
        const mine = (await loadSaved()).filter(e => e.kind === 'edits' && units.has(e.unit));
        if (!box.isConnected) return;
        const ch = lineChanges(inf.id);
        box.innerHTML = `${ch.edited ? `<button type="button" class="tt-insp-reset" id="tt-insp-lib-save">
                <i class="fa-solid fa-bookmark me-1"></i>Save this line's changes to your units</button>` : ''}
            ${mine.length ? `<div class="tt-insp-row"><label class="tt-insp-label" for="tt-insp-lib-pick">Your saved changes</label>
                <select id="tt-insp-lib-pick"><option value="">Put saved changes on this line…</option>${mine.map(e =>
                    `<option value="${esc(e.id)}">${esc(e.name)} (${esc(editsSummary(e))})</option>`).join('')}</select></div>
            <div class="tt-insp-note">They take the place of this line's changes; upgrades and replacements you added stay.</div>` : ''}`;
        const sv = box.querySelector('#tt-insp-lib-save');
        sv?.addEventListener('click', () => saveUnit(editsEntry(inf.id), sv));
        box.querySelector('#tt-insp-lib-pick')?.addEventListener('change', ev => {
            const e = mine.find(x => x.id === ev.target.value);
            if (!e) return;
            for (const k of ch.unitKeys) delete edits.unit_edits[k];
            for (const k of ch.techKeys) delete edits.tech_edits[k];
            for (const [k, v] of Object.entries(e.unit_edits)) if (units.has(+k)) edits.unit_edits[k] = clone(v);
            const ups = new Set([...units].map(u => lines.upgrade[u]).filter(t => t != null).map(String));
            for (const [k, v] of Object.entries(e.tech_edits)) if (ups.has(k)) edits.tech_edits[k] = clone(v);
            later();
        });
    }

    function wireTechCost(body, prefix, tech) {
        body.querySelectorAll(`[id^="${prefix}-"][data-res]`).forEach(el => {
            el.addEventListener('change', () => {
                const cost = {};
                body.querySelectorAll(`[id^="${prefix}-"][data-res]`).forEach(x => {
                    const r = x.dataset.res;          // emptied = the game's, not 0
                    if (!x.disabled) cost[r] = x.value.trim() === '' ? (tech.cost[r] || 0)
                        : clamp(parseFloat(x.value), 0, SHORT, 1) || 0;
                });
                const err = body.querySelector(`#${prefix}-error`);
                if (tech.any && RES.filter(r => cost[r] > 0).length > 3) {
                    if (err) err.textContent = 'A tech can cost at most three resources.';
                    return;
                }
                if (err) err.textContent = '';
                setTechField(tech.id, 'cost', costEqual(cost, tech.cost) ? null : cost);
                later();
            });
        });
        const t = body.querySelector(`#${prefix}-time`);
        t?.addEventListener('change', () => {
            const v = t.value === '' ? null : clamp(parseFloat(t.value), 0, SHORT, 1);
            setTechField(tech.id, 'time', v === tech.time ? null : v);
            later();
        });
    }

    // The tree changed (and is already saved): refilter the open unit's steps.
    function treeChanged() {
        const f = lastFill && lastFill.body.isConnected ? lastFill : null;
        if (f) fillUpgrades(f.body, f.inf, f.kind);
    }

    window.ttInspector = {
        nameOf,
        treeChanged,
        mount,
        select,
        decorate,
        refresh: () => { if (current) render(); },
        // Open this node once the tree is redrawn (a second unique unit just picked).
        focus(id) { if (current) current = { item: { id }, element_height: current.element_height }; },
        rebind(items, element_height) {
            if (!current) return;
            const again = items.find(i => i.id === current.item.id);
            if (again) select(again, element_height);
            else { current = null; mount(panel); }
        },
        addedLines: () => edits.added_lines,
        lineOf,
        // The unit picker for other steps (#134: any unit as the starting
        // scout): every land unit in the game, by group, with a search.
        pickUnit: opts => openUnitPicker({ building: null, ...opts }),
        // A unit's name from the picker's catalog, once loaded (a promise).
        async unitName(id) {
            if (!catalog.loaded) loadCatalog();
            for (let i = 0; i < 100 && !catalog.loaded && !catalog.failed; i++) await new Promise(r => setTimeout(r, 300));
            return (catalog.byId[id] || {}).name || null;
        },
        buildingUpgrades: () => edits.building_upgrades,
        toggleBuildingUpgrade,
        realUnits,
        realReplacements,
        addedTip,
        extend,
        canAddTier,
        tierName,
        baseIcon,
        tierIcon,
        lineImage,
        unitImage,
        load(e) {
            edits = { unit_edits: clone(e && e.unit_edits), tech_edits: clone(e && e.tech_edits),
                      added_lines: Array.isArray(e && e.added_lines) ? JSON.parse(JSON.stringify(e.added_lines)) : [],
                      building_upgrades: Array.isArray(e && e.building_upgrades) ? JSON.parse(JSON.stringify(e.building_upgrades)) : [] };
            current = null;
            for (const k of Object.keys(known)) delete known[k];             // a new drawing
            for (const k of Object.keys(stepsCache)) delete stepsCache[k];   // the draft may have changed
        },
        edits: () => clone(edits),
    };
})();
