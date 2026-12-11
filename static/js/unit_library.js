// Your Units page (#150): the unit library (unit_library.py) — rename, delete,
// share.  Units are made and used in a civ (the tree editor, the unique-unit
// panel); this page only looks after the saved copies.
(function () {
  const AGES = ["Dark", "Feudal", "Castle", "Imperial"];
  const TABS = {
    new:   { hint: "New lines for any building, added from the tree's \"+ Add Unit\" window.",
             empty: "No new lines yet. In a civ's tech tree, add a unit with \"+ Add Unit\", then use \"Save to your units\" on its panel." },
    after: { hint: "Upgrades after one of the game's units, and units in an upgrade's place. Each is offered on that same unit.",
             empty: "No upgrades or replacements yet. Add one from the \"+\" under a unit, or its Replace button, then save it from its panel." },
    edits: { hint: "Your changes to the game's own lines: stats, names, looks, upgrade prices. Put them back from a line's panel (\"Your saved changes\").",
             empty: "No line changes yet. Change a game line in the tech tree, then use \"Save this line's changes to your units\" on its panel." },
    uu:    { hint: "Unique units with your changes, offered at the top of the unique-unit picker for either slot.",
             empty: "No unique units yet. Pick and customise one in a civ, then use \"Save to your units\" on its panel." },
  };
  // civ_schema._UNIT_EDIT_FIELDS and friends, as a reader would say them.
  const FIELD = {
    name: "name", hp: "HP", attack: "attack", melee: "melee armour", pierce: "pierce armour",
    range: "range", min_range: "minimum range", accuracy: "accuracy", proj_speed: "projectile speed", injured_bonus: "damage vs injured", reload: "reload", speed: "speed", los: "line of sight",
    train: "train time", cost: "cost", bonus: "bonus damage", armour: "armour classes", age: "age",
    skin: "look", appearance: "look", no_convert: "can't be converted", needs: "needs a tech",
    defense_charge: "dodge", charge_pool: "charge", charge_rate: "charge", pop: "population",
    reflect: "damage reflection", blast: "blast",
  };
  // builder.js _UA_TOP_FLAGS; the rest of advanced_flags are their settings.
  const UU_FLAG = {
    no_convert: "can't be converted", trample: "trample", ignores_armor: "ignores armour",
    regen_hp: "regenerates", bonus_dmg_resist: "resists bonus damage", charge_pool: "charge attack",
    defense_charge: "dodge", dot_damage: "damage over time", slow_pct: "slows its target",
  };

  const list = document.getElementById("ul-list");
  const status = document.getElementById("ul-status");
  let library = [], tab = "new";
  let units = {}, uus = {};                        // unit id -> catalog row; km_idx -> UU catalog row

  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const say = (msg, kind = "muted") => { status.className = `small mb-3 text-${kind}`; status.textContent = msg; };
  const unitName = id => units[id]?.name || `unit ${id}`;
  const uNaval = id => !!units[id]?.naval;          // a saved ship goes back in at the Dock only
  function unitImage(id) {
    const u = units[id];
    return u?.art ? `/static/aoe2techtree/img/Unit/${u.icon}.png` : `/api/unit-icon/${id}`;
  }
  function tabOf(e) {
    if (e.kind === "uu") return "uu";
    if (e.kind === "edits") return "edits";
    return e.line.from != null || e.line.replaces != null ? "after" : "new";
  }
  try { tab = localStorage.getItem("ul-tab") || tab; } catch { /* private window */ }
  if (!TABS[tab]) tab = "new";

  // ── What each entry shows ──────────────────────────────────────────────────
  function lineView(e) {
    const l = e.line;
    let prev = l.base;
    const tiers = l.tiers.map((t, i) => {
      if (i && t.base != null) prev = t.base;
      return `<span class="ul-age">${AGES[t.age - 1]}</span> ${esc(t.name || unitName(i ? prev : l.base))}`;
    }).join(" <span class='text-muted'>→</span> ");
    const where = l.replaces != null ? `In place of the ${esc(unitName(l.replaces))}`
                : l.from != null ? `After the ${esc(unitName(l.from))}` : "";
    const changed = l.tiers.filter(t => t.edits && Object.keys(t.edits).length).length;
    const bits = [where, `${l.tiers.length} tier${l.tiers.length === 1 ? "" : "s"}`,
                  changed ? `${changed} with changed stats` : ""].filter(Boolean);
    const use = l.replaces != null ? `In a civ's tech tree, press Replace on the ${esc(unitName(l.replaces))}: it's under "Your units".`
              : l.from != null ? `In a civ's tech tree, press the "+" under the ${esc(unitName(l.from))}: it's under "Your units".`
              : `In a civ's tech tree, press "+ Add Unit" at any building${uNaval(l.base) ? " (a ship: the Dock)" : ""}: it's under "Your units".`;
    return { icon: unitImage(l.appearance ?? l.base), sub: bits.join(" · "), body: tiers, title: l.description || "", use };
  }
  function editsView(e) {
    const rows = Object.entries(e.unit_edits).map(([id, ed]) => {
      const f = [...new Set(Object.keys(ed).map(k => FIELD[k] || k.replace(/_/g, " ")))];
      return `<div><span class="fw-semibold">${esc(ed.name ? `${ed.name} (${unitName(id)})` : unitName(id))}</span>: ${esc(f.join(", "))}</div>`;
    });
    const t = Object.keys(e.tech_edits).length;
    if (t) rows.push(`<div class="text-muted">${t} upgrade${t === 1 ? "" : "s"} with a new price or research time</div>`);
    const n = Object.keys(e.unit_edits).length;
    return { icon: unitImage(e.unit), sub: `The ${esc(unitName(e.unit))} line · ${[n ? `${n} unit${n === 1 ? "" : "s"}` : "", t ? `${t} upgrade${t === 1 ? "" : "s"}` : ""].filter(Boolean).join(", ")}`,
             body: rows.join(""),
             use: `In a civ's tech tree, click any unit of the ${esc(unitName(e.unit))} line: "Your saved changes" on its panel.` };
  }
  function uuView(e) {
    const u = e.uu, base = uus[u.km_idx];
    const n = Object.keys(u.overrides || {}).length;
    const flags = Object.keys(u.advanced_flags || {}).filter(k => UU_FLAG[k]).map(k => UU_FLAG[k]);
    const bits = [n ? `${n} stat change${n === 1 ? "" : "s"}` : "", u.elite_upgrade ? "own Elite upgrade price" : "",
                  u.appearance != null ? "another unit's look" : "", flags.length ? flags.join(", ") : ""].filter(Boolean);
    return { icon: u.appearance != null ? `/api/unit-icon/${u.appearance}` : (base?.icon || `/api/unit-icon/0`),
             sub: `Based on the ${esc(base?.name || `unit #${u.km_idx}`)}${base?.retired ? " (retired: no longer offered)" : ""}`,
             body: esc(bits.join(" · ") || "Its own stats"), title: u.description || "",
             use: "In a civ's Unique Unit step, or its second unique unit: at the top of the picker." };
  }
  const VIEW = { line: lineView, edits: editsView, uu: uuView };

  // ── Drawing ────────────────────────────────────────────────────────────────
  function draw() {
    document.querySelectorAll("#ul-tabs .cb-tab").forEach(b => {
      b.classList.toggle("active", b.dataset.tab === tab);
      b.setAttribute("aria-selected", b.dataset.tab === tab);
      const n = library.filter(e => tabOf(e) === b.dataset.tab).length;
      b.querySelector(".ul-n").textContent = n ? `(${n})` : "";
    });
    document.getElementById("ul-tab-hint").textContent = TABS[tab].hint;
    const shown = library.filter(e => tabOf(e) === tab);
    if (!shown.length) {
      list.innerHTML = `<div class="text-muted small fst-italic py-3">${TABS[tab].empty}</div>`;
      return;
    }
    list.innerHTML = shown.map(e => {
      const v = VIEW[e.kind](e);
      return `<div class="ul-row" data-id="${esc(e.id)}"${v.title ? ` title="${esc(v.title)}"` : ""}>
        <img class="ul-icon" src="${v.icon}" alt="" loading="lazy">
        <div class="ul-main">
          <div class="ul-name fw-semibold">${esc(e.name || "Unnamed")}</div>
          <div class="ul-sub small text-muted">${v.sub}</div>
          <div class="ul-body small">${v.body}</div>
          <div class="ul-use small text-muted"><i class="fa-solid fa-arrow-right-to-bracket me-1"></i>${v.use}</div>
        </div>
        <div class="cb-card-actions ul-actions">
          <a class="btn btn-sm btn-link" href="/api/unit-library/export?ids=${encodeURIComponent(e.id)}" title="Download to share" aria-label="Download to share"><i class="fa-solid fa-download"></i></a>
          <button type="button" class="btn btn-sm btn-link ul-rename" title="Rename" aria-label="Rename"><i class="fa-solid fa-pen"></i></button>
          <button type="button" class="btn btn-sm btn-link cb-remove ul-remove" title="Delete" aria-label="Delete"><i class="fa-solid fa-trash"></i></button>
        </div>
      </div>`;
    }).join("");
    list.querySelectorAll(".ul-icon").forEach(img => { img.onerror = () => { img.onerror = null; img.style.visibility = "hidden"; }; });
    list.querySelectorAll(".ul-row").forEach(row => {
      const entry = library.find(e => e.id === row.dataset.id);
      row.querySelector(".ul-rename").addEventListener("click", () => rename(row, entry));
      const del = row.querySelector(".ul-remove");
      del.addEventListener("click", async () => {
        // Two clicks rather than confirm(), as the custom bonus library.
        if (!del.dataset.armed) {
          del.dataset.armed = "1";
          del.innerHTML = `<span class="small">Delete?</span>`;
          setTimeout(() => { if (del.isConnected) { delete del.dataset.armed; del.innerHTML = `<i class="fa-solid fa-trash"></i>`; } }, 3000);
          return;
        }
        await fetch(`/api/unit-library/${encodeURIComponent(entry.id)}`, { method: "DELETE" });
        say("Deleted. Civs that already use it keep their copy.");
        await refresh();
      });
    });
  }

  function rename(row, entry) {
    const box = row.querySelector(".ul-name");
    box.innerHTML = `<input type="text" class="form-control form-control-sm" maxlength="40" aria-label="Name" value="${esc(entry.name)}">`;
    const input = box.querySelector("input");
    input.focus();
    input.select();
    let done = false;
    const finish = async keep => {
      if (done) return;
      done = true;
      const name = input.value.trim();
      if (keep && name && name !== entry.name) {
        const r = await fetch("/api/unit-library", { method: "POST", headers: { "Content-Type": "application/json" },
                                                       body: JSON.stringify({ ...entry, name }) }).catch(() => null);
        if (!r || !r.ok) say("Couldn't rename it.", "danger");
        return refresh();
      }
      draw();
    };
    input.addEventListener("keydown", ev => {
      if (ev.key === "Enter") finish(true);
      if (ev.key === "Escape") finish(false);
    });
    input.addEventListener("blur", () => finish(true));
  }

  async function refresh() {
    const res = await (await fetch("/api/unit-library")).json().catch(() => ({}));
    library = res.units || [];
    if (res.path) document.getElementById("ul-path").textContent = res.path;
    document.getElementById("ul-count").textContent =
      library.length ? `${library.length} unit${library.length === 1 ? "" : "s"}` : "";
    document.getElementById("ul-export-all").classList.toggle("disabled", !library.length);
    draw();
  }

  document.querySelectorAll("#ul-tabs .cb-tab").forEach(b => b.addEventListener("click", () => {
    tab = b.dataset.tab;
    try { localStorage.setItem("ul-tab", tab); } catch { /* private window */ }
    draw();
  }));

  const fileInput = document.getElementById("ul-import-file");
  document.getElementById("ul-import").addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", async () => {
    const f = fileInput.files[0];
    fileInput.value = "";
    if (!f) return;
    const form = new FormData();
    form.append("file", f);
    const res = await fetch("/api/unit-library/import", { method: "POST", body: form });
    const body = await res.json().catch(() => ({ error: "Couldn't read that file." }));
    if (!res.ok || body.error) return say(body.error || "Import failed.", "danger");
    const bits = [`${body.added} added`];
    if (body.skipped) bits.push(`${body.skipped} already in your library`);
    if (body.invalid) bits.push(`${body.invalid} couldn't be read`);
    say(`Imported ${f.name}: ${bits.join(", ")}.`, body.added ? "success" : "muted");
    await refresh();
  });

  // Names and pictures come from the player's game; the list draws without them
  // first ("unit 74") and again once they're in.
  refresh();
  fetch("/api/builder/uu/catalog").then(r => r.json()).then(rows => {
    uus = Object.fromEntries((rows || []).map(u => [u.km_idx, u]));
    draw();
  }).catch(() => {});
  fetch("/api/builder/unit-catalog").then(r => r.json()).then(r => {
    // A Chronicles version (the Levy) shares its unit's id; the game's own row names it.
    units = Object.fromEntries((r.units || []).filter(u => !u.skin).map(u => [u.id, u]));
    draw();
  }).catch(() => {});
})();
