/**
 * builder.js — wizard state management for the New Civ builder.
 *
 * Draft is persisted to localStorage under EF_DRAFT_KEY so users can
 * close and reopen the tab without losing work.
 */

const EF_DRAFT_KEY = "ef_builder_draft";
const TOTAL_STEPS  = 9;
const DRAFT_VER    = 4;   // keep in sync with civ_schema._DRAFT_VER

// ── Draft helpers ─────────────────────────────────────────────────────────────

// Each tab edits its own copy (sessionStorage is per tab and survives reloads),
// so two civs open side by side no longer overwrite each other (issue #51).
// localStorage keeps the last-saved draft from any tab: it seeds a tab that has
// no copy yet, which is how a draft survives closing the browser, and how Edit
// Civ / the KM converter hand one over.
function loadDraft() {
  let raw = null;
  try { raw = sessionStorage.getItem(EF_DRAFT_KEY); } catch {}
  if (raw === null) {
    try { raw = localStorage.getItem(EF_DRAFT_KEY); } catch {}
  }
  try { return JSON.parse(raw || "{}"); }
  catch { return {}; }
}

function saveDraft() {
  const json = JSON.stringify(draft);
  try { sessionStorage.setItem(EF_DRAFT_KEY, json); } catch {}
  localStorage.setItem(EF_DRAFT_KEY, json);
  // Every change lands here, so the command meter recounts from here (deferred:
  // the first saves run while this file is still loading).
  setTimeout(() => window.efMeter?.changed(), 0);
}

let draft = loadDraft();
// Edit Civ writes a saved .civbuilder.json straight into localStorage without
// going through to_draft, which is what normally stamps _draftVer. A `format`
// key means from_draft wrote this file, so it is already in the current shape
// and the migrations below would destroy live data: v2 empties both UTs'
// effects, and on a file old enough to predate the `mode` key v4 then reads
// that emptied list and files the UT as "vanilla".
// civ_schema.to_draft stamps _DRAFT_VER for saved files too; this keeps the
// browser door consistent with it. A future migration that must reach saved
// files belongs in to_draft/normalize, not here.
if (draft.format && !draft._draftVer) draft._draftVer = DRAFT_VER;
// Migrate old single team_bonus → team_bonuses array
if (draft.team_bonus && !draft.team_bonuses) {
  draft.team_bonuses = [draft.team_bonus];
  delete draft.team_bonus;
  saveDraft();
}
if (!draft.team_bonuses) draft.team_bonuses = [];
// v2: UT effects now use UT slot IDs (0-59), not civ bonus IDs. Clear old effects.
if ((draft._draftVer || 0) < 2) {
  if (draft.castle_ut)   draft.castle_ut.effects   = [];
  if (draft.imperial_ut) draft.imperial_ut.effects = [];
  draft._draftVer = 2;
  saveDraft();
}
// v3: Multiplier scaling changed from command-duplication to mathematical
// (d**N for EC_MULTIPLY, d*N for EC_ADD). Existing bonus/UT choices are still
// valid; no data to clear — just stamp the new version.
if ((draft._draftVer || 0) < 3) {
  draft._draftVer = 3;
  saveDraft();
}
// v4: UT panels now have mode ("vanilla"/"custom"). Old drafts that already have
// a UT built via the effects picker are "custom"; brand-new ones default to "vanilla".
if ((draft._draftVer || 0) < 4) {
  if (draft.castle_ut && !draft.castle_ut.mode) {
    draft.castle_ut.mode = draft.castle_ut.effects?.length ? "custom" : "vanilla";
  }
  if (draft.imperial_ut && !draft.imperial_ut.mode) {
    draft.imperial_ut.mode = draft.imperial_ut.effects?.length ? "custom" : "vanilla";
  }
  draft._draftVer = 4;
  saveDraft();
}
// #202: a unique unit is edited in the tech tree's own unit pane, one tier per
// tile, its edits in the tree's shape: edits = {base: {...}, elite: {...}}.  An
// old draft's (or a saved file's, which Edit Civ hands over as it is) per-tier
// overrides, builds and pane-covered traits move there.  Idempotent, so it
// runs every load; civ_schema.migrate_uu is the same, for every other door.
const _UU_OLD_STATS = ["hp", "attack", "melee", "pierce", "range", "min_range", "reload", "attack_delay",
                       "speed", "train", "pop", "reflect"];
const _UU_OLD_FLAG_FIELDS = ["no_convert", "age_gains", "charge_pool", "charge_rate",
                             "defense_charge", "defense_recharge", "defense_stored"];
function _uuMigrate(uu) {
  if (!uu || typeof uu !== "object") return false;
  const ov = uu.overrides || {}, flags = uu.advanced_flags || {};
  const moving = Object.keys(ov).length || uu.builds != null || _UU_OLD_FLAG_FIELDS.some(f => flags[f] != null);
  if (!moving) return false;
  const old = { base: {}, elite: {} };
  for (const tier of ["base", "elite"]) {
    for (const f of _UU_OLD_STATS) if (ov[`${f}_${tier}`] != null && ov[`${f}_${tier}`] !== "") old[tier][f] = +ov[`${f}_${tier}`];
    if (ov[`bonus_${tier}`] && typeof ov[`bonus_${tier}`] === "object") old[tier].bonus = ov[`bonus_${tier}`];
    if (ov[`armour_${tier}`] && typeof ov[`armour_${tier}`] === "object") old[tier].armour = ov[`armour_${tier}`];
  }
  const cost = {};
  for (const r of ["food", "wood", "stone", "gold"]) if (ov[`cost_${r}`] != null && ov[`cost_${r}`] !== "") cost[r] = +ov[`cost_${r}`];
  if (Object.keys(cost).length) old.base.cost = Object.assign({ food: 0, wood: 0, stone: 0, gold: 0 }, cost);
  if (Number.isInteger(uu.builds) && uu.builds >= 0) old.base.builds = uu.builds;
  for (const f of _UU_OLD_FLAG_FIELDS) {
    if (flags[f] != null && flags[f] !== false) { old.base[f] = flags[f]; old.elite[f] = flags[f]; }
    delete flags[f];
  }
  const edits = uu.edits || {};
  for (const tier of ["base", "elite"]) {
    const e = Object.assign(old[tier], edits[tier] || {});
    if (Object.keys(e).length) edits[tier] = e; else delete edits[tier];
  }
  delete uu.overrides;
  delete uu.builds;
  if (!Object.keys(flags).length) delete uu.advanced_flags;
  if (Object.keys(edits).length) uu.edits = edits; else delete uu.edits;
  return true;
}
if ([_uuMigrate(draft.unique_unit), _uuMigrate(draft.second_uu)].some(Boolean)) saveDraft();
// Cards retired into the tree, the hero panel or a Look (card 51 Longboats,
// the unit unlocks, the hero cards, ...) are converted by _retireCards in
// init(), by the server's retired_cards — the same code every build runs.
let currentStep = 1;
let maxStep     = 1;  // highest step ever reached — gates nav dot clicks

// ── Step navigation ───────────────────────────────────────────────────────────

function showStep(n) {
  // Step 5 (Unique Unit) moved onto the tech tree's Castle (2026-11-13): its
  // panel stays as the panels' parking spot, and the steps go round it.
  if (n === 5) n = currentStep > 5 ? 4 : 6;
  document.querySelectorAll(".wizard-panel").forEach(p => p.classList.add("d-none"));
  document.getElementById(`panel-${n}`).classList.remove("d-none");

  maxStep = Math.max(maxStep, n);

  document.querySelectorAll(".wizard-step").forEach(dot => {
    const s = parseInt(dot.dataset.step, 10);
    dot.classList.toggle("active",    s === n);
    dot.classList.toggle("completed", s !== n && s <= maxStep);
  });

  // Step-specific side effects — fired regardless of navigation direction
  if (n === 5) {
    renderUUGrid();
    // Kick off stats load if not already done (covers direct nav-dot jumps and
    // loaded drafts where the user never passed through step 4 via Next).
    if (!_uuCatalogHasStats) {
      const statsNotice = document.getElementById("uu-stats-loading");
      if (statsNotice) statsNotice.classList.remove("d-none");
      loadUUCatalog()
        .then(() => {
          renderUUGrid();
          if (statsNotice) statsNotice.classList.add("d-none");
          const selIdx = draft.unique_unit?.km_idx;
          if (selIdx != null) {
            const u = _uuCatalog.find(u => u.km_idx === selIdx);
            if (u) populateUUOverrides(u);
          }
        })
        .catch(console.error);
    }
  }
  if (n === 1) renderScene();      // a card picked since (460) can change it
  if (n === 2) { warmTreeSteps(); updateUUSummary(); }
  if (n === 6 || n === 7) initUTPanel(n);

  const btnPrev = document.getElementById("btn-prev");
  const btnNext = document.getElementById("btn-next");
  btnPrev.disabled = (n === 1);

  if (n === TOTAL_STEPS) {
    btnNext.style.display = 'none';
    populateReview();
    renderButtonLayout();
    if (_fu) _fuRender();       // shows "changed since this preview" if it has
  } else {
    btnNext.style.display = '';
    btnNext.innerHTML = 'Next <i class="fa-solid fa-arrow-right ms-1"></i>';
    btnNext.disabled  = false;
  }

  document.getElementById("step-counter").textContent = `Step ${n > 5 ? n - 1 : n} of ${TOTAL_STEPS - 1}`;
  currentStep = n;

  if (n === 8) loadHeroCatalog().then(() => { renderHeroGrid(); _heroRefreshUI(); });

  // Scroll to top of wizard area on step change
  document.getElementById(`panel-${n}`).scrollIntoView({ behavior: "smooth", block: "start" });
}

document.getElementById("btn-prev").addEventListener("click", () => {
  if (currentStep > 1) showStep(currentStep - 1);
});

document.getElementById("btn-next").addEventListener("click", async () => {
  if (!validateStep(currentStep)) return;
  try {
    if (currentStep === 2) await loadBonusCatalog();
    if (currentStep === 5 || currentStep === 6) await loadBonusCatalog();

    if (currentStep === 4) {
      // showStep(5) handles renderUUGrid() and loadUUCatalog() with the loading notice
      showStep(currentStep + 1);
      return;
    }

    if (currentStep < TOTAL_STEPS) showStep(currentStep + 1);
  } catch (err) {
    console.error("btn-next error:", err);
    if (currentStep < TOTAL_STEPS) showStep(currentStep + 1);
  }
});

// Clicking any visited dot lets you jump to it
document.querySelectorAll(".wizard-step").forEach(dot => {
  dot.addEventListener("click", () => {
    const target = parseInt(dot.dataset.step, 10);
    if (target !== currentStep && target <= maxStep) showStep(target);
  });
});

// ── Validation ────────────────────────────────────────────────────────────────

function validateStep(n) {
  if (n === 1) {
    const name = document.getElementById("civ-name").value.trim();
    if (!name) {
      document.getElementById("civ-name").classList.add("is-invalid");
      document.getElementById("civ-name").focus();
      return false;
    }
    document.getElementById("civ-name").classList.remove("is-invalid");

    if (!draft.architecture) {
      showArchError(true);
      return false;
    }
    showArchError(false);
  }
  if (n === 2) {
    if (!draft.unique_unit || draft.unique_unit.km_idx == null) {
      showUUError(true);
      return false;
    }
    showUUError(false);
  }
  if (n === 8) {
    // A hero with no name gets no custom strings, and the DAT keeps the base
    // unit's vanilla ones.  Playable, but never what the user intended.
    const hu = draft.hero_unit;
    if (hu && hu.base_unit_id != null && !(hu.name || "").trim()) {
      const el = document.getElementById("hero-name");
      el?.classList.add("is-invalid");
      el?.focus();
      return false;
    }
    document.getElementById("hero-name")?.classList.remove("is-invalid");
  }
  if (n === 6 || n === 7) {
    const { key, prefix } = UT_STEPS[n];
    const ut = draft[key] || {};
    // A pick fills the name in (_utChange); only a UT of library cards alone,
    // or one the player cleared, can arrive here without one.
    const utName = document.getElementById(`${prefix}-name`)?.value.trim() || ut.name || "";
    if (!utName) {
      const el = document.getElementById(`${prefix}-name`);
      el?.classList.add("is-invalid");
      el?.focus();
      return false;
    }
    document.getElementById(`${prefix}-name`)?.classList.remove("is-invalid");
  }
  return true;
}

function showUUError(show) {
  updateUUSummary(show);
}

// The Tech Tree step's line about the unique units, chosen on the tree's Castle.
function updateUUSummary(error = false) {
  const el = document.getElementById("uu-summary");
  if (!el) return;
  const one = slot => {
    const u = window.efUU?.unit(slot);
    if (!u) return "";
    return `<span class="d-inline-flex align-items-center gap-2 me-3">
      <img src="${window.efUU.image(slot)}" alt="" style="width:28px;height:28px;object-fit:contain;border-radius:4px;">
      <span><span class="fw-semibold">${_esc(window.efUU.name(slot, 0))}</span>
      <span class="text-muted small">${slot === "second_uu" ? "second unique unit" : "unique unit"}</span></span></span>`;
  };
  const have = one("unique_unit") + one("second_uu");
  el.innerHTML = have
    ? `<div class="small">${have}<span class="text-muted">Change them at the Castle in the tech tree.</span></div>`
    : `<div class="small ${error ? "text-danger fw-semibold" : "text-muted"}">
        <i class="fa-solid fa-hand-fist me-1"></i>Choose your unique unit: open the tech tree and click the
        unique-unit tile at the Castle. You can add a second one there too.</div>`;
}

function showArchError(show) {
  let err = document.getElementById("arch-error");
  if (!err && show) {
    err = document.createElement("div");
    err.id = "arch-error";
    err.className = "text-danger small mt-1";
    err.textContent = "Please select an architecture set.";
    document.querySelector(".scene-controls")?.after(err);
  }
  if (err) err.style.display = show ? "" : "none";
}

// ── Step 1: identity inputs → draft ──────────────────────────────────────────

document.getElementById("civ-name").addEventListener("input", e => {
  draft.alias = e.target.value.trim();
  saveDraft();
});

document.getElementById("civ-tagline").addEventListener("input", e => {
  draft.tagline = e.target.value.trim();
  saveDraft();
});

// Share description (#57): only the View Civ card reads it — never the build.
document.getElementById("civ-share-desc")?.addEventListener("input", e => {
  const v = e.target.value.trim();
  if (v) draft.share_description = v; else delete draft.share_description;
  saveDraft();
});

document.getElementById("building-ages-select")?.addEventListener("change", e => {
  const v = e.target.value;
  if (v === "custom") {
    // Start from what it was, so "Custom…" tweaks the preset rather than resetting it.
    _setBuildingAges(_buildingAgePlan(draft.building_ages) || [1, 2, 3, 4]);
    _showBuildingAgesCustom(true);
  } else {
    if (v) draft.building_ages = v; else delete draft.building_ages;
    _showBuildingAgesCustom(false);
  }
  saveDraft();
  renderScene();
});
document.querySelectorAll("#building-ages-custom select[data-age]").forEach(sel => sel.addEventListener("change", () => {
  _setBuildingAges([1, 2, 3, 4].map(a => +document.getElementById(`building-age-${a}`).value));
  saveDraft();
  renderScene();
}));

document.getElementById("voice-select").addEventListener("change", e => {
  draft.language = parseInt(e.target.value, 10);
  saveDraft();
  playVoiceSample();
});

// ── Emblem upload ─────────────────────────────────────────────────────────────

document.getElementById("emblem-file").addEventListener("change", e => {
  const file = e.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = ev => {
    draft.emblem = ev.target.result; // data URI
    saveDraft();
    renderEmblemPreview(ev.target.result);
  };
  reader.readAsDataURL(file);
});

function renderEmblemPreview(dataUri) {
  const preview = document.getElementById("emblem-preview");
  const wrap    = document.getElementById("emblem-preview-wrap");
  const clearBtn = document.getElementById("emblem-clear");
  preview.src = dataUri;
  wrap.classList.remove("d-none");
  clearBtn.classList.remove("d-none");
}

function clearEmblem() {
  delete draft.emblem;
  saveDraft();
  document.getElementById("emblem-preview").src = "";
  document.getElementById("emblem-preview-wrap").classList.add("d-none");
  document.getElementById("emblem-clear").classList.add("d-none");
  document.getElementById("emblem-file").value = "";
}

// ── Identity scene ────────────────────────────────────────────────────────────
// The scene is both preview and picker: each building/unit is a button that
// opens a grid overlay.  The select row underneath drives the same state, so
// the whole thing stays keyboard- and screen-reader-reachable.
//
// Art lives in static/img/scene/, written by scripts/import_km_art.py.  Where a
// slot has no art yet the tile renders as a labelled placeholder rather than a
// broken image.

const DEFAULT_ARCHITECTURE = 2;   // Western European — matches civ_appender's default

// Label for the "-1" entry on defaultable slots.  A slot can override it with
// `defaultLabel` when the long form would wrap (the Monk uses just "Default").
const DEFAULT_OPTION_LABEL = "— Architecture Default —";

// Every slot's art is drawn from the player's game (/api/scene-art,
// game_sprites.scene_still): the game's own sprites, all at one scale, and a
// civ a patch adds has art at once.  The pictures in static/img/scene are the
// fallback for when the game isn't found yet.  The pickers show the same art.
function _sceneArt(slot, value) {
  return `/api/scene-art/${slot}/${value}${_artQuery()}`;
}

// monk_skin -1 ("architecture default") has no art of its own; draw European.
// NB: in-game the default actually follows the architecture set, so this is
// only literally right for European architectures — the caption still says
// "Architecture Default" rather than claiming the civ picked European.
const MONK_DEFAULT_VALUE = 1;

let _sceneNames    = {};   // KM display names, indexed by ART index
let _archRepCivs   = {};   // architecture value -> civ option value, from meta
let _sceneArtIndex = {};   // civ option value -> KM art index (they diverge past 44)

function _archRep(archValue) {
  const v = _archRepCivs[String(archValue)];
  return v === undefined ? null : v;
}

/** KM art index for a civ option value, or null when he shipped no art for it. */
function _artIdx(civValue) {
  const a = _sceneArtIndex[String(civValue)];
  return a === undefined ? null : a;
}

// wonder/castle hold -1 for "— Architecture Default —"; the scene still has to
// draw something, so resolve that to the civ the architecture borrows from.
function _effectiveCivValue(raw, archValue) {
  return (typeof raw === "number" && raw >= 0) ? raw : _archRep(archValue);
}

// Building Age Art (#146; civ_schema.BUILDING_AGE_LOOKS): which age's art
// the buildings wear in each age, [Dark, Feudal, Castle, Imperial].  A preset
// by name, or a custom list of four ages.
const _BUILDING_AGE_LOOKS = {
  keep_dark:            [[1, 1, 1, 1], "Keep their Dark Age look"],
  keep_feudal:          [[1, 2, 2, 2], "Keep their Feudal Age look"],
  keep_castle:          [[1, 2, 3, 3], "Keep their Castle Age look"],
  feudal_from_start:    [[2, 2, 2, 2], "Feudal Age look from the start"],
  castle_from_feudal:   [[1, 3, 3, 3], "Castle Age look from the Feudal Age"],
  castle_from_start:    [[3, 3, 3, 3], "Castle Age look from the start"],
  imperial_from_castle: [[1, 2, 4, 4], "Imperial Age look from the Castle Age"],
  imperial_from_feudal: [[1, 4, 4, 4], "Imperial Age look from the Feudal Age"],
  imperial_from_start:  [[4, 4, 4, 4], "Imperial Age look from the start"],
};
const _AGE_WORDS = ["Dark", "Feudal", "Castle", "Imperial"];
function _buildingAgePlan(v) {
  if (typeof v === "string") return _BUILDING_AGE_LOOKS[v]?.[0] || null;
  if (Array.isArray(v) && v.length === 4 && v.every(a => Number.isInteger(a) && a >= 1 && a <= 4)) {
    return v.join() === "1,2,3,4" ? null : v;
  }
  return null;
}
// A plan into the draft: a preset's name when it is one (as civ_schema saves it).
function _setBuildingAges(plan) {
  const key = Object.keys(_BUILDING_AGE_LOOKS).find(k => _BUILDING_AGE_LOOKS[k][0].join() === plan.join());
  if (plan.join() === "1,2,3,4") delete draft.building_ages;
  else draft.building_ages = key || plan.slice();
}
function _showBuildingAgesCustom(on) {
  const box = document.getElementById("building-ages-custom");
  if (!box) return;
  box.hidden = !on;
  const plan = _buildingAgePlan(draft.building_ages) || [1, 2, 3, 4];
  plan.forEach((a, i) => { const sel = document.getElementById(`building-age-${i + 1}`); if (sel) sel.value = String(a); });
}
// In words, as civ_schema.building_ages_text says it.
function _buildingAgesText(v) {
  const plan = _buildingAgePlan(v);
  if (!plan) return "";
  const key = Object.keys(_BUILDING_AGE_LOOKS).find(k => _BUILDING_AGE_LOOKS[k][0].join() === plan.join());
  if (key) return _BUILDING_AGE_LOOKS[key][1];
  return plan.map((a, i) => a === i + 1 ? null : `${_AGE_WORDS[a - 1]} Age art in the ${_AGE_WORDS[i]} Age`)
    .filter(Boolean).join(", ");
}
// The scene draws the Town Center as the civ has it in the Castle Age.
const _TC_SCENE_SLOT = { 1: "architecture_dark", 2: "architecture_feudal", 3: "architecture", 4: "architecture_imperial" };

// #157: the Villager, King and Trade Cart pickers, from the meta or the
// unit-skins request.  The Villager's default is just "Default": every
// architecture has the same one.
function _populateUnitSkins(skins) {
  window._metaUnitSkins = skins;
  for (const k of ["villager_skin", "king_skin", "trade_cart_skin"])
    populateSelect(SCENE_SLOTS[k].select, skins[k] || [], draft[k], SCENE_SLOTS[k].defaultLabel || DEFAULT_OPTION_LABEL);
}

function _unitSkinSlots() {
  const out = {};
  for (const [key, label, select, plain] of [["villager_skin", "Villager", "villager-select", true],
                                              ["king_skin", "King", "king-select"],
                                              ["trade_cart_skin", "Trade Cart", "cart-select"]]) {
    const opts = () => (window._metaUnitSkins || {})[key] || [];
    out[key] = {
      title:   `Select ${label}`,
      select,
      options: opts,
      get:     () => draft[key],
      set:     v => { if (v < 0) delete draft[key]; else draft[key] = v; },
      art:     v => _sceneArt(key, v),
      name:    v => opts().find(o => o.value === v)?.name || `#${v}`,
      caption: v => `${out[key].name(v)} ${label}`,
      defaultable: true,
      resolveDefault: () => { const c = _archRep(draft.architecture ?? DEFAULT_ARCHITECTURE); return c === null ? null : c + 1; },
      defaultCaption: plain ? `Default ${label}` : `Architecture Default ${label}`,
      ...(plain ? { defaultLabel: "Default" } : {}),
    };
  }
  return out;
}

const SCENE_SLOTS = {
  architecture: {
    title:   "Select Architecture Set",
    select:  "arch-select",
    options: () => window._metaArchitectures || [],
    get:     () => draft.architecture ?? DEFAULT_ARCHITECTURE,
    set:     v => { draft.architecture = v; },
    // The Town Center in the art the civ has in the Castle Age (#146).
    art:      v => _sceneArt(_TC_SCENE_SLOT[(_buildingAgePlan(draft.building_ages) || [1, 2, 3, 4])[2]], v),
    fallback: v => `/static/img/scene/arch/tc_${v}.webp`,
    name:    v => (window._metaArchitectures || []).find(o => o.value === v)?.label || `#${v}`,
    caption: v => `${SCENE_SLOTS.architecture.name(v)} architecture`,
  },
  wonder: {
    title:   "Select Wonder",
    select:  "wonder-select",
    options: () => window._metaCivs || [],
    get:     () => draft.wonder,
    set:     v => { draft.wonder = v; },
    art:      v => _sceneArt("wonder", v),
    fallback: v => { const a = _artIdx(v); return a === null ? null : `/static/img/scene/wonders/wonder_${a}.webp`; },
    // KM names the wonder itself ("Hagia Sophia (Byzantines)"), which is far
    // more use than the civ name alone.
    name:    v => { const a = _artIdx(v); return (a !== null && _sceneNames.wonders?.[a]) || _civLabel(v); },
    caption: v => SCENE_SLOTS.wonder.name(v),
    defaultable: true,
  },
  castle: {
    title:   "Select Castle",
    select:  "castle-select",
    options: () => window._metaCivs || [],
    get:     () => draft.castle,
    set:     v => { draft.castle = v; },
    art:      v => _sceneArt("castle", v),
    fallback: v => { const a = _artIdx(v); return a === null ? null : `/static/img/scene/castles/castle_${a}.webp`; },
    // KM's castle names are just "<Civ> Castle" and carry some stale civ names
    // (Hindustani, Polish), so the live civ label is the better label here.
    name:    _civLabel,
    caption: v => `${_civLabel(v)} Castle`,
    defaultable: true,
    // Card 460 builds every Castle as the campaign Wooden Fort, so the scene
    // shows that over the pick (the pick still sets the civ's other castle data).
    override: () => _hasCivBonus(WOODEN_CASTLES_CARD)
      ? { src: _sceneArt("building", WOODEN_FORT_UNIT), label: "Wooden Castle (bonus card)" }
      : null,
  },
  monastery_skin_building: {
    title:   "Select Monastery",
    select:  "monastery-select",
    options: () => window._metaMonasteries || [],
    get:     () => draft.monastery_skin_building,
    set:     v => { if (v < 0) delete draft.monastery_skin_building; else draft.monastery_skin_building = v; },
    art:     v => _sceneArt("monastery_skin_building", v),
    name:    v => (window._metaMonasteries || []).find(o => o.value === v)?.label || `#${v}`,
    // A scenario building (#198) is named as itself: "Pagan Shrine", not "... Monastery".
    caption: v => (window._metaMonasteries || []).find(o => o.value === v)?.scenario
      ? SCENE_SLOTS.monastery_skin_building.name(v)
      : `${SCENE_SLOTS.monastery_skin_building.name(v)} Monastery`,
    defaultable: true,
    // The architecture's own Monastery (its representative civ, a DAT index).
    resolveDefault: () => { const c = _archRep(draft.architecture ?? DEFAULT_ARCHITECTURE); return c === null ? null : c + 1; },
    defaultCaption: "Architecture Default Monastery",
  },
  monk_skin: {
    title:   "Select Monk",
    select:  "monk-select",
    options: () => window._metaMonks || [],
    get:     () => draft.monk_skin,
    set:     v => { if (v < 0) delete draft.monk_skin; else draft.monk_skin = v; },
    art:      v => _sceneArt("monk_skin", v),
    fallback: v => `/static/img/scene/monks/monk_${v}.webp`,
    name:    v => (window._metaMonks || []).find(o => o.value === v)?.label || "Default",
    caption: v => `${SCENE_SLOTS.monk_skin.name(v)} Monk`,
    defaultable: true,
    resolveDefault:  () => MONK_DEFAULT_VALUE,
    // Short enough to stay on one line in a picker tile and the select.
    defaultLabel:    "Default",
    defaultCaption:  "Default Monk",
  },
  // #157: Villager, King and Trade Cart looks, by DAT civ index
  // (civ_appender.UNIT_SKIN_AXES); the architecture's by default.
  ..._unitSkinSlots(),
  // The rally flag (#87): a civ's resource 73, by DAT index.  It waves left of
  // the Monk (game_sprites.SCENE_MOVING), and beside its select (_drawFlagPreview).
  waypoint_flag: {
    title:   "Select Waypoint Flag",
    select:  "flag-select",
    options: () => window._metaFlags || [],
    get:     () => draft.waypoint_flag,
    set:     v => { if (v < 0) delete draft.waypoint_flag; else draft.waypoint_flag = v; },
    art:     v => _sceneArt("waypoint_flag", v),
    name:    v => (window._metaFlags || []).find(o => o.value === v)?.label || `#${v}`,
    caption: v => `${SCENE_SLOTS.waypoint_flag.name(v)} Flag`,
    defaultable: true,
    resolveDefault: () => { const c = _archRep(draft.architecture ?? DEFAULT_ARCHITECTURE); return c === null ? null : c + 1; },
    defaultCaption: "Architecture Default Flag",
  },
  starting_scout: {
    title:   "Select Starting Scout",
    select:  "scout-select",
    // The game's four, then any other unit the draft starts with (#134).
    options: () => {
      const base = window._metaScouts || [];
      const v = draft.starting_scout;
      return v != null && !base.some(o => o.value === v)
        ? [...base, { value: v, label: SCENE_SLOTS.starting_scout.name(v), example: "your pick" }] : base;
    },
    get:     () => draft.starting_scout ?? 448,
    set:     v => { draft.starting_scout = v; },
    art:      v => _sceneArt("starting_scout", v),
    fallback: v => `/static/img/scene/scouts/scout_${v}.webp`,
    name:    v => (window._metaScouts || []).find(o => o.value === v)?.label || _scoutNames[v] || `Unit ${v}`,
    label:   v => SCENE_SLOTS.starting_scout.caption(v),
    // A name of its own (_scoutCustomSet) beside the unit's.
    caption: v => { const own = draft.unit_edits?.[String(v)]?.name, n = SCENE_SLOTS.starting_scout.name(v);
                    return own ? `${own} (${n})` : n; },
  },
};

// Any unit as the starting scout (#134): names of picks outside the game's
// four, from the tree's unit catalog (inspector.js unitName).
const _scoutNames = {};

async function _learnScoutName(v) {
  if (v == null || (window._metaScouts || []).some(o => o.value === v) || _scoutNames[v]) return;
  const name = await window.ttInspector?.unitName?.(v);
  if (name) {
    _scoutNames[v] = name;
    populateScoutSelect(window._metaScouts || [], draft.starting_scout);
    renderScene();
  }
}

// The tree's unit picker, for the scout: any land unit, owned or not.
function pickAnyScout() {
  window.ttInspector?.pickUnit({
    title: "Choose a starting scout",
    sub: "Any land unit, even one your civilization can't train — the Incas start with a Champi Runner. It is the one unit you start with beside your Villagers.",
    current: draft.starting_scout ?? 448,
    onPick: (id, preset) => {
      if (id == null) return;
      if (preset && preset.skin) return;       // a Chronicles version is a line's look, not a unit of its own
      const row = (window._metaScouts || []).find(o => o.value === id);
      if (!row) window.ttInspector.unitName(id).then(n => { if (n) { _scoutNames[id] = n; populateScoutSelect(window._metaScouts || [], id); renderScene(); } });
      setSceneValue("starting_scout", id);
      populateScoutSelect(window._metaScouts || [], id);
    },
  });
}

const WOODEN_CASTLES_CARD = 460;
const WOODEN_FORT_UNIT    = 2600;

function _hasCivBonus(id) {
  return (draft.bonuses || []).some(b => Number(b.id ?? b[0]) === id);
}

function _civLabel(v) {
  return (window._metaCivs || []).find(o => o.value === v)?.label || `#${v}`;
}

/** True when a defaultable slot is sitting on "— Architecture Default —". */
function _isDefaulted(key) {
  const slot = SCENE_SLOTS[key];
  if (!slot.defaultable) return false;
  const raw = slot.get();
  return !(typeof raw === "number" && raw >= 0);
}

/** A slot's fallback may be a plain path or a function of the value. */
function _resolveFallback(fb, value) {
  return typeof fb === "function" ? fb(value) : fb;
}

/** Value actually drawn for a slot, after resolving "architecture default". */
function _sceneDrawValue(key) {
  const slot = SCENE_SLOTS[key];
  const raw  = slot.get();
  if (!slot.defaultable) return raw;
  if (slot.resolveDefault) {
    return (typeof raw === "number" && raw >= 0) ? raw : slot.resolveDefault();
  }
  return _effectiveCivValue(raw, draft.architecture ?? DEFAULT_ARCHITECTURE);
}

function renderScene() {
  for (const key of Object.keys(SCENE_SLOTS)) {
    const slot = SCENE_SLOTS[key];
    const btn  = document.querySelector(`.scene-slot[data-slot="${key}"]`);
    const img  = document.getElementById(`scene-img-${key}`);
    if (!btn || !img) continue;

    const value = _sceneDrawValue(key);
    const blank = (value === null || value === undefined);
    const over  = slot.override?.();
    const src   = over ? over.src : blank ? null : slot.art(value);
    // A slot on "architecture default" may borrow art without claiming the
    // civ actually chose it — the Monk draws European but stays captioned
    // "Architecture Default", since in-game the default follows architecture.
    const label = over ? over.label
                : blank ? ""
                : (_isDefaulted(key) && slot.defaultCaption) ? slot.defaultCaption
                : (slot.label || slot.name)(value);

    btn.title = `${slot.title.replace(/^Select /, "")}: ${label || "not set"}`;
    btn.setAttribute("aria-label", btn.title);

    // Exposed for per-item CSS tuning, e.g. the Mesoamerican Monk's tall
    // headdress:  .scene-slot--monk[data-value="15"] img { ... }
    if (blank) btn.removeAttribute("data-value");
    else       btn.dataset.value = String(value);

    // Art we haven't imported yet (tc_12, the three South American civs, every
    // Monk skin) shows a labelled placeholder rather than a broken image.
    const markEmpty = () => {
      img.style.display = "none";
      btn.classList.add("is-empty");
      let span = btn.querySelector(".scene-empty-label");
      if (!span) {
        span = document.createElement("span");
        span.className = "scene-empty-label";
        btn.appendChild(span);
      }
      span.textContent = label || "—";
    };

    if (src) {
      // A slot may name a stand-in to try before giving up — the Monk uses the
      // generic icon for skins whose art hasn't been captured yet.
      let usedFallback = false;
      img.onerror = () => {
        // An override has no bundled stand-in: a stone castle captioned
        // "Wooden Castle" would be wrong, the labelled placeholder isn't.
        const fb = over ? null : _resolveFallback(slot.fallback, value);
        if (fb && !usedFallback) {
          usedFallback = true;
          delete img.dataset.game;
          img.src = fb;
          return;
        }
        btn.classList.remove("is-loading");
        markEmpty();
        _sizeScene();
      };
      img.onload = () => {
        btn.classList.remove("is-loading");
        delete img.dataset.rw;
        delete img.dataset.rh;
        if (!usedFallback) {
          img.dataset.game = "1";
          _awaitSceneAnimation(img, src);
        }
        _sizeScene();
      };
      // The hammering Villager stands beside the slot while its art loads
      // (alone on a first load; beside the old picture on a change).
      // Already showing this art (or its animation): leave it be.
      const showing = img.getAttribute("src") && _sameSceneArt(img.src, src);
      if (!showing) {
        if (!btn.querySelector(".scene-loader")) {
          btn.insertAdjacentHTML("beforeend",
            '<img class="scene-loader" src="/static/img/villager-building.webp" alt="" aria-hidden="true">');
        }
        btn.classList.add("is-loading");
        // Reserve the building's footprint while it renders, so the Villager
        // works where it will stand (sizes from the sprite headers).
        delete img.dataset.rw;
        delete img.dataset.rh;
        if (src.startsWith("/api/scene-art/")) {
          fetch(`${src.split("?")[0]}/size${_datQuery()}`).then(r => r.json()).then(sz => {
            if (!_sameSceneArt(img.src, src) || !btn.classList.contains("is-loading") || !sz.w) return;
            img.dataset.rw = sz.w;
            img.dataset.rh = sz.h;
            _sizeScene();
          }).catch(() => {});
        }
        img.src = src;
      }
      img.alt = label;
      img.style.display = "";
      btn.classList.remove("is-empty");
      btn.querySelector(".scene-empty-label")?.remove();
    } else {
      markEmpty();
    }

    // Keep the paired select in sync (draft may have been restored or changed
    // from the picker).
    const sel = document.getElementById(slot.select);
    if (sel) {
      const raw = slot.get();
      const want = (raw === undefined || raw === null) ? (slot.defaultable ? -1 : String(_sceneDrawValue(key))) : String(raw);
      if (sel.value !== want) sel.value = want;
    }
  }
  updateSceneCaption();
}

// The game's sprites share one scale, so the scene draws them all at one —
// and that scale comes from the stage's width alone, never from what is
// picked: fitting the row to its contents made a wide wonder or a tall castle
// shrink the Town Center to a miniature (the user, 2026-11-30).  The budget
// is the widest Town Center, Castle and Monastery in the game (844, 876 and
// 756 x the Monastery boost, measured 2026-11-30) plus _SCENE_WONDER_W for
// the wonder, so the three always fit at the same size.  Everything is drawn
// at that one scale, the wonder too: one wider than the room the others leave
// runs off the stage's left edge, as its spire is clipped at the top past
// _SCENE_WONDER_H (the user's idea, 2026-10-23) — shrinking it instead made
// it change size whenever another building changed (the user, 2026-11-30).
// The units are drawn at that scale times --scene-unit-boost (scene.css).
// Buildings come at _SCENE_BUILDING_SCALE of the sprite
// (game_sprites.SCENE_BUILDING_SCALE), so their natural size is divided by
// it.  Bundled fallback pictures keep scene.css's own sizes.
const _SCENE_WIDEST = { architecture: 844, castle: 876, monastery_skin_building: 756 };
const _SCENE_WONDER_W = 750, _SCENE_WONDER_H = 300, _SCENE_MAX_SCALE = 0.5;
const _SCENE_BUILDING_SCALE = 0.5;
const _SCENE_BUILDINGS = ["wonder", "architecture", "monastery_skin_building", "castle"];
function _sizeScene() {
  const stage = document.getElementById("identity-scene");
  if (!stage || !stage.clientWidth) return;
  const imgOf = k => document.getElementById(`scene-img-${k}`);
  // A slot still loading counts at its reserved size (renderScene).
  const reserved = img => !img.naturalWidth && img.dataset.rw;
  const shown = img => img && img.style.display !== "none" && (img.naturalWidth || reserved(img));
  const raw = (img, dim) => reserved(img) ? +img.dataset[dim === "naturalWidth" ? "rw" : "rh"] : img[dim];
  const nat = (img, dim) => raw(img, dim) / (_SCENE_BUILDINGS.some(k => imgOf(k) === img) ? _SCENE_BUILDING_SCALE : 1);
  const buildings = _SCENE_BUILDINGS.map(imgOf).filter(shown);
  const game = buildings.filter(i => i.dataset.game || reserved(i));
  const row = stage.querySelector(".scene-row");
  const gap = parseFloat(getComputedStyle(row).columnGap) || 0;
  const pad = parseFloat(getComputedStyle(stage).paddingLeft) + parseFloat(getComputedStyle(stage).paddingRight);
  const others = buildings.filter(i => !i.dataset.game).reduce((w, i) => w + i.clientWidth, 0);
  const avail = stage.clientWidth - pad - gap * Math.max(0, buildings.length - 1) - others;
  // The Monastery is a small building beside a Town Center and a Castle, so
  // it may be drawn larger (--scene-monastery-boost, scene.css).
  const css = getComputedStyle(stage);
  const monasteryBoost = parseFloat(css.getPropertyValue("--scene-monastery-boost")) || 1;
  const factor = img => img === imgOf("monastery_skin_building") ? monasteryBoost : 1;
  const budget = _SCENE_WONDER_W + Object.entries(_SCENE_WIDEST)
    .reduce((w, [key, px]) => w + px * factor(imgOf(key)), 0);
  let k = Math.min(_SCENE_MAX_SCALE, avail / budget);
  if (!(k > 0)) k = _SCENE_MAX_SCALE;
  // How far the row runs past the stage at that scale: the wonder (first in
  // the row) gives it up at the left edge.
  const overflow = Math.max(0, Math.round(game.reduce((w, i) => w + nat(i, "naturalWidth") * factor(i) * k, 0) - avail));
  const boost = parseFloat(css.getPropertyValue("--scene-unit-boost")) || 2.25;
  const size = (img, scale) => {
    if (!img) return;
    const slot = img.closest(".scene-slot");
    if (reserved(img)) {
      // Nothing to draw yet: hold the spot the building will take.
      slot.style.minWidth = `${Math.round(nat(img, "naturalWidth") * scale)}px`;
      slot.style.minHeight = `${Math.round(Math.min(nat(img, "naturalHeight") * scale,
                                                   img === imgOf("wonder") ? _SCENE_WONDER_H : Infinity))}px`;
      return;
    }
    slot.style.minWidth = slot.style.minHeight = "";
    if (img.dataset.game && img.naturalWidth) {
      img.style.width = `${Math.round(nat(img, "naturalWidth") * scale)}px`;
      img.style.height = "auto";
      img.style.maxHeight = "none";
    } else {
      img.style.width = img.style.height = img.style.maxHeight = "";
    }
  };
  _SCENE_BUILDINGS.forEach(key => size(imgOf(key), k * factor(imgOf(key))));
  ["monk_skin", "starting_scout", "villager_skin", "king_skin", "trade_cart_skin"].forEach(key => size(imgOf(key), k * boost));   // the flag: 60px (scene.css)
  // The wonder's slot stops at the stage's top edge and hides the rest
  // (scene.css .is-clipped keeps the base, so only the top of a spire goes).
  // That edge is where the stage's min-height (scene.css, 580px: the user
  // wanted more of each wonder, 2026-11-30) puts it above the row: the
  // stage minus what stands below the row's foot (the units, the caption).
  // Never under _SCENE_WONDER_H (a phone's shorter stage), and higher when
  // another building is taller still: a fixed clip below a 330px Eastern
  // European Castle left a strip of grass above the spire (the user).
  const wonder = imgOf("wonder");
  const slot = wonder?.closest(".scene-slot");
  if (slot) {
    const tallest = _SCENE_BUILDINGS.filter(key => key !== "wonder").map(imgOf).filter(shown)
      .reduce((h, img) => Math.max(h, img.closest(".scene-slot").offsetHeight), 0);
    const below = stage.getBoundingClientRect().bottom - row.getBoundingClientRect().bottom;
    const room = (parseFloat(css.minHeight) || 0) - below;
    const top = Math.floor(Math.max(_SCENE_WONDER_H, tallest, room));
    const clip = wonder.dataset.game && wonder.naturalWidth && nat(wonder, "naturalHeight") * k > top;
    slot.classList.toggle("is-clipped", Boolean(clip));
    slot.style.height = clip ? `${top}px` : "";
    slot.style.marginLeft = overflow ? `-${overflow}px` : "";
  }
}
window.addEventListener("resize", () => _sizeScene());

// A moving building (the Tupi waterfall, the Central Asian shrine) takes the
// server a minute to render, so it first answers with the still and marks it
// X-Scene-Still; ask again every 10 s and swap the animation in when it's ready.
// Only a building that came back as a still is ever reloaded: reloading every
// building once it loaded (a plain one answers without the header too) left
// each address with a &t=, so the next change to any slot no longer matched
// and every slot showed its Villager again (the user found it, 2026-10-23).
function _awaitSceneAnimation(img, src) {
  clearTimeout(img._animTimer);
  if (src.includes("&t=") || !_SCENE_BUILDINGS.some(k => img.id === `scene-img-${k}`)) return;
  let wasStill = false;
  const ask = () => fetch(src, { method: "HEAD", cache: "no-store" }).then(r => {
    if (!_sameSceneArt(img.src, src)) return;                     // the slot moved on
    if (r.headers.get("X-Scene-Still")) {
      wasStill = true;
      img._animTimer = setTimeout(ask, 10000);
    } else if (wasStill) {
      img.src = `${src}&t=${Date.now()}`;
    }
  }).catch(() => {});
  ask();
}

/** Same art, ignoring the &t= that swapping in an animation adds. */
function _sameSceneArt(a, b) {
  const strip = u => { const x = new URL(u, location.href); x.searchParams.delete("t"); return x.href; };
  return strip(a) === strip(b);
}

function updateSceneCaption(key) {
  const el = document.getElementById("scene-caption");
  if (!el) return;
  if (key && SCENE_SLOTS[key]) {
    const slot = SCENE_SLOTS[key];
    const v = _sceneDrawValue(key);
    const over = slot.override?.();
    el.textContent = over ? over.label
                   : (v === null || v === undefined) ? ""
                   : (_isDefaulted(key) && slot.defaultCaption) ? slot.defaultCaption
                   : slot.caption(v);
    return;
  }
  const arch = _sceneDrawValue("architecture");
  el.textContent = arch ? `${SCENE_SLOTS.architecture.name(arch)} architecture` : "";
}

/** Highlight one slot and dim the rest — driven by hovering/focusing a control. */
function spotlightSlot(key) {
  const stage = document.getElementById("identity-scene");
  if (!stage) return;
  stage.querySelectorAll(".scene-slot").forEach(s => {
    s.classList.toggle("is-active", s.dataset.slot === key);
  });
  stage.classList.toggle("is-spotlit", Boolean(key));
  updateSceneCaption(key);
}

function setSceneValue(key, value) {
  SCENE_SLOTS[key].set(value);
  saveDraft();
  renderScene();
  _drawFlagPreview();          // its default follows the architecture
  if (key === "starting_scout") _scoutCustomDraw();
}

// ── The starting unit's name and stats ────────────────────────────────────────
// Whatever unit it is (#134), as unit_edits on that unit — the tree side
// panel's own fields (civ_overrides._apply_unit_edits / _apply_unit_names), so
// the tree shows the same values.  Every one of that unit the civ has takes
// them: the one it starts with and any it trains.
const _SCOUT_FIELDS = [
  { key: "name",   label: "Name", text: true },
  { key: "hp",     label: "HP",            min: 1 },
  { key: "attack", label: "Attack",        min: 0, fights: true },
  { key: "melee",  label: "Melee armour",  fights: true },
  { key: "pierce", label: "Pierce armour", fights: true },
  { key: "speed",  label: "Speed",         min: 0.1, step: 0.05 },
  { key: "los",    label: "Line of sight", min: 1 },
];
const _scoutInfo = {};                    // unit id -> node-info (the game's values)

async function _scoutCustomDraw() {
  const box = document.getElementById("scout-custom");
  const btn = document.getElementById("scout-custom-btn");
  if (!box || !btn) return;
  const id = draft.starting_scout ?? 448;
  const ed = draft.unit_edits?.[String(id)] || {};
  btn.classList.toggle("active", _SCOUT_FIELDS.some(f => ed[f.key] != null));
  if (box.hidden) return;
  if (!_scoutInfo[id]) {
    document.getElementById("scout-custom-fields").innerHTML =
      '<div class="col-12 small text-muted fst-italic">Loading its stats from your game…</div>';
    const q = _datQuery() ? `${_datQuery()}&` : "?";
    _scoutInfo[id] = await fetch(`/api/builder/node-info${q}kind=unit&id=${id}`).then(r => r.json()).catch(() => ({}));
    if ((draft.starting_scout ?? 448) !== id) return;       // picked another meanwhile
  }
  const info = _scoutInfo[id];
  const name = info.name || SCENE_SLOTS.starting_scout.name(id);
  document.getElementById("scout-custom-title").textContent = `Starting unit: ${name}`;
  const icon = document.getElementById("scout-custom-icon");
  icon.src = info.icon || `/api/unit-icon/${id}${_datQuery()}`;
  document.getElementById("scout-custom-note").textContent =
    `Blank keeps the game's value. Changes every ${name} this civilization has — the one it starts with and any it trains — and show in the tech tree's panel too.`;
  const fields = _SCOUT_FIELDS.filter(f => !f.fights || info.fights !== false);
  document.getElementById("scout-custom-fields").innerHTML = fields.map(f => {
    const def = f.key === "name" ? name : info[f.key];
    const val = ed[f.key] ?? "";
    return `<div class="${f.text ? "col-12 col-md-4" : "col-6 col-md-2"}">
      <label class="form-label small mb-0" for="scout-f-${f.key}">${f.label}</label>
      <input id="scout-f-${f.key}" data-key="${f.key}" class="form-control form-control-sm"
        ${f.text ? 'type="text" maxlength="40"' : `type="number" step="${f.step || 1}"${f.min != null ? ` min="${f.min}"` : ""}`}
        placeholder="${_esc(def == null ? "" : String(def))}" value="${_esc(String(val))}" autocomplete="off">
    </div>`;
  }).join("");
  document.querySelectorAll("#scout-custom-fields input").forEach(inp => {
    inp.addEventListener("input", () => _scoutCustomSet(id, inp.dataset.key, inp.value));
  });
}

function _scoutCustomSet(id, key, raw) {
  const f = _SCOUT_FIELDS.find(x => x.key === key);
  let v = f.text ? raw.trim() : (raw === "" ? null : Number(raw));
  if (v === "" || (typeof v === "number" && isNaN(v))) v = null;
  if (typeof v === "number" && f.min != null && v < f.min) v = f.min;
  draft.unit_edits = draft.unit_edits || {};
  const ed = draft.unit_edits[String(id)] || (draft.unit_edits[String(id)] = {});
  if (v == null) delete ed[key];
  else ed[key] = v;
  if (!Object.keys(ed).length) delete draft.unit_edits[String(id)];
  saveDraft();
  renderScene();                           // the caption carries its name
  document.getElementById("scout-custom-btn")?.classList.toggle("active", _SCOUT_FIELDS.some(x => ed[x.key] != null));
}

document.getElementById("scout-custom-btn")?.addEventListener("click", () => {
  const box = document.getElementById("scout-custom");
  box.hidden = !box.hidden;
  document.getElementById("scout-custom-btn").setAttribute("aria-expanded", String(!box.hidden));
  _scoutCustomDraw();
});
document.getElementById("scout-custom-reset")?.addEventListener("click", () => {
  const id = String(draft.starting_scout ?? 448);
  const ed = draft.unit_edits?.[id];
  if (ed) {
    for (const f of _SCOUT_FIELDS) delete ed[f.key];
    if (!Object.keys(ed).length) delete draft.unit_edits[id];
    saveDraft();
    renderScene();
  }
  _scoutCustomDraw();
});

// ── Picker overlay ────────────────────────────────────────────────────────────

let _scenePickerModal = null;

function openScenePicker(key) {
  const slot = SCENE_SLOTS[key];
  const grid = document.getElementById("scene-picker-grid");
  document.getElementById("scene-picker-title").textContent = slot.title;
  grid.innerHTML = "";

  const current = slot.get();
  const items = [];
  if (slot.defaultable) {
    items.push({ value: -1, label: slot.defaultLabel || DEFAULT_OPTION_LABEL });
  }
  items.push(...slot.options());
  // Any other unit (#134): the last tile opens the full unit picker.
  if (key === "starting_scout") items.push({ value: "pick", label: "Any unit…" });

  items.forEach(opt => {
    if (opt.value === "pick") {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "scene-picker-item scene-picker-item--any";
      card.innerHTML = `<i class="fa-solid fa-magnifying-glass fa-2x my-3" aria-hidden="true"></i>
        <div class="scene-picker-label">${opt.label}</div>`;
      card.addEventListener("click", () => { _scenePickerModal?.hide(); pickAnyScout(); });
      grid.appendChild(card);
      return;
    }
    const drawVal = (opt.value < 0)
      ? (slot.resolveDefault ? slot.resolveDefault()
                             : _effectiveCivValue(-1, draft.architecture ?? DEFAULT_ARCHITECTURE))
      : opt.value;
    const src = (drawVal === null || drawVal === undefined) ? null : slot.art(drawVal);

    const card = document.createElement("button");
    card.type = "button";
    card.className = "scene-picker-item" + (current === opt.value ? " selected" : "");
    const name = opt.value < 0 ? opt.label : slot.name(opt.value);
    const fb = _resolveFallback(slot.fallback, drawVal) || "";
    card.innerHTML =
      (src ? `<img src="${src}" alt="" loading="lazy" data-fb="${fb}"
                   onerror="if(this.dataset.fb){this.src=this.dataset.fb;this.dataset.fb='';}
                            else{this.style.visibility='hidden';}">` : "") +
      `<div class="scene-picker-label">${name}</div>`;
    card.addEventListener("click", () => {
      setSceneValue(key, opt.value);
      _scenePickerModal?.hide();
    });
    grid.appendChild(card);
  });

  if (!_scenePickerModal) {
    _scenePickerModal = new bootstrap.Modal(document.getElementById("modal-scene-picker"));
  }
  _scenePickerModal.show();
  grid.querySelector(".scene-picker-item.selected")?.scrollIntoView({ block: "center" });
}

// ── Voice sample ──────────────────────────────────────────────────────────────

let _voiceAudio = null;

/** Play a villager clip for the selected voice set, if one has been imported. */
function playVoiceSample() {
  const value = draft.language ?? 0;
  const btn   = document.getElementById("voice-play");
  if (!btn) return;

  if (_voiceAudio) { _voiceAudio.pause(); _voiceAudio = null; }

  const audio = new Audio(`/static/audio/voice/${value}.mp3`);
  _voiceAudio = audio;
  btn.classList.add("is-playing");
  const done = () => { btn.classList.remove("is-playing"); if (_voiceAudio === audio) _voiceAudio = null; };
  audio.addEventListener("ended", done);
  audio.addEventListener("error", () => {
    done();
    btn.title = "No voice sample imported yet — see scripts/import_voice_samples.py";
  });
  audio.play().catch(done);   // autoplay refusal is not an error worth surfacing
}

// ── Scene wiring ──────────────────────────────────────────────────────────────

// The chosen flag, or the architecture's, drawn from the game beside its select.
function _drawFlagPreview() {
  const img = document.getElementById("flag-preview");
  if (!img) return;
  const slot = SCENE_SLOTS.waypoint_flag;
  const v = slot.get() ?? slot.resolveDefault();
  if (v == null) { img.removeAttribute("src"); return; }
  img.onerror = () => { img.style.visibility = "hidden"; };
  img.onload = () => { img.style.visibility = ""; };
  img.src = slot.art(v);
}

function bindScene() {
  document.querySelectorAll(".scene-slot").forEach(btn => {
    btn.addEventListener("click", () => openScenePicker(btn.dataset.slot));
  });

  for (const [key, slot] of Object.entries(SCENE_SLOTS)) {
    const sel = document.getElementById(slot.select);
    if (!sel) continue;
    sel.addEventListener("change", e => {
      if (e.target.value === "pick") {               // the scout's "Any unit…" (#134)
        populateScoutSelect(window._metaScouts || [], draft.starting_scout);
        return pickAnyScout();
      }
      setSceneValue(key, parseInt(e.target.value, 10));
    });
    const on  = () => spotlightSlot(key);
    const off = () => spotlightSlot(null);
    sel.addEventListener("mouseenter", on);
    sel.addEventListener("mouseleave", off);
    sel.addEventListener("focus", on);
    sel.addEventListener("blur", off);
  }

  document.getElementById("voice-play")?.addEventListener("click", playVoiceSample);
}

// ── Populate selects ──────────────────────────────────────────────────────────

// `labelFor` lets the wonder/castle selects show what the thing *is*
// ("Hagia Sophia (Byzantines)") rather than only whose it is.
function populateSelect(id, options, currentValue, defaultLabel, labelFor) {
  const sel = document.getElementById(id);
  sel.innerHTML = "";
  if (defaultLabel !== null) {
    const def = document.createElement("option");
    def.value = -1;
    def.textContent = defaultLabel;
    sel.appendChild(def);
  }
  options.forEach(opt => {
    const o = document.createElement("option");
    o.value = opt.value;
    o.textContent = labelFor ? labelFor(opt) : opt.label;
    if (opt.value === currentValue) o.selected = true;
    sel.appendChild(o);
  });
  if (defaultLabel !== null && (currentValue === undefined || currentValue === null)) {
    sel.value = -1;
  }
}

function populateVoiceSelect(options, currentValue) {
  _voiceOptions = options;
  const sel = document.getElementById("voice-select");
  sel.innerHTML = "";
  options.forEach(opt => {
    const o = document.createElement("option");
    o.value = opt.value;
    o.textContent = opt.label;
    if (opt.value === currentValue) o.selected = true;
    sel.appendChild(o);
  });
  if (currentValue === undefined || currentValue === null) sel.value = 0;
}

// Starting scout has no "default" entry — Scout Cavalry (448) is the default,
// and it's a real choice in its own right, so it's just the first option.
function populateScoutSelect(options, currentValue) {
  const sel = document.getElementById("scout-select");
  sel.innerHTML = "";
  // The game's four, the draft's own pick when it is another unit, then
  // "Any unit…", which opens the picker (#134).
  if (currentValue != null && !options.some(o => o.value === currentValue)) {
    options = [...options, { value: currentValue, label: SCENE_SLOTS.starting_scout.name(currentValue), example: "your pick" }];
    _learnScoutName(currentValue);
  }
  options = [...options, { value: "pick", label: "Any unit…" }];
  options.forEach(opt => {
    const o = document.createElement("option");
    o.value = opt.value;
    o.textContent = opt.example ? `${opt.label} — ${opt.example}` : opt.label;
    if (opt.value === currentValue) o.selected = true;
    sel.appendChild(o);
  });
  if (currentValue === undefined || currentValue === null) sel.value = 448;
}

// ── Review panel ──────────────────────────────────────────────────────────────

function _costStr(cost) {
  const parts = [];
  if (cost?.food)  parts.push(`${cost.food}<span class="ms-1" style="color:#e07b54;">F</span>`);
  if (cost?.wood)  parts.push(`${cost.wood}<span class="ms-1" style="color:#8a6c3e;">W</span>`);
  if (cost?.stone) parts.push(`${cost.stone}<span class="ms-1" style="color:#9ca3af;">S</span>`);
  if (cost?.gold)  parts.push(`${cost.gold}<span class="ms-1" style="color:#fca311;">G</span>`);
  return parts.length ? parts.join(" / ") : "Free";
}

function _reviewRow(label, value) {
  return `<tr><td class="text-muted small pe-3" style="white-space:nowrap;width:1%">${label}</td><td class="small">${value}</td></tr>`;
}

// "View & share" (#57): the share page reads the draft from localStorage —
// a new tab doesn't inherit this one's sessionStorage reliably.
document.addEventListener("click", e => {
  if (!e.target.closest("#btn-view-share")) return;
  try {
    localStorage.setItem("ef_share_civ", JSON.stringify(draft));
  } catch (err) {
    alert("Couldn't hand the civ to the share page (browser storage is blocked). Save the civ and open the file there instead.");
    return;
  }
  window.open("/civ/view?from=builder", "_blank");
});

function populateReview() {
  const el = document.getElementById("review-content");

  // ── Identity ────────────────────────────────────────────────────────────
  const archName = (window._metaArchitectures || [])
    .find(a => a.value === draft.architecture)?.label || `#${draft.architecture}`;

  const civs = window._metaCivs || [];
  const castleName  = draft.castle  != null && draft.castle  >= 0
    ? (civs.find(c => c.value === draft.castle)?.label  || `#${draft.castle}`)
    : "Architecture Default";
  const wonderName  = draft.wonder  != null && draft.wonder  >= 0
    ? (civs.find(c => c.value === draft.wonder)?.label  || `#${draft.wonder}`)
    : "Architecture Default";
  const voiceName = draft.language != null
    ? (_voiceOptions.find(v => v.value === draft.language)?.label || `Voice #${draft.language}`)
    : "Default (Britons)";
  const scoutName = SCENE_SLOTS.starting_scout.name(draft.starting_scout ?? 448);
  const monasteryName = draft.monastery_skin_building != null && draft.monastery_skin_building >= 0
    ? ((window._metaMonasteries || []).find(m => m.value === draft.monastery_skin_building)?.label
       || `#${draft.monastery_skin_building}`)
    : "Architecture Default";
  const flagName = draft.waypoint_flag != null && draft.waypoint_flag >= 0
    ? ((window._metaFlags || []).find(f => f.value === draft.waypoint_flag)?.label || `#${draft.waypoint_flag}`)
    : "Architecture Default";
  const monkName = draft.monk_skin != null && draft.monk_skin >= 0
    ? ((window._metaMonks || []).find(m => m.value === draft.monk_skin)?.label
       || `#${draft.monk_skin}`)
    : "Architecture Default";

  const identityRows = [
    _reviewRow("Name",         draft.alias || "<em class='text-danger'>Not set</em>"),
    _reviewRow("Tagline",      draft.tagline ? `${_esc(draft.tagline)} civilization` : "<em class='text-muted'>None</em>"),
    _reviewRow("Architecture", draft.architecture ? archName : "<em class='text-danger'>Not set</em>"),
    _reviewRow("Building Age Art", _esc(_buildingAgesText(draft.building_ages) || "Change with each age")),
    _reviewRow("Castle Skin",  castleName),
    _reviewRow("Wonder Skin",  wonderName),
    _reviewRow("Voice",        voiceName),
    _reviewRow("Starting Scout", scoutName),
    _reviewRow("Monastery",    monasteryName),
    _reviewRow("Monk Skin",    monkName),
    _reviewRow("Waypoint Flag", flagName),
    _reviewRow("Emblem",       draft.emblem ? "&#10003; Uploaded" : "<em class='text-muted'>None</em>"),
  ].join("");

  // ── Tech Tree ───────────────────────────────────────────────────────────
  const treeHtml = draft.tree?.units
    ? `${draft.tree.units.length} units &nbsp;·&nbsp; ${draft.tree.buildings.length} buildings &nbsp;·&nbsp; ${draft.tree.techs.length} techs`
    : "<em class='text-muted'>Not configured (full tree will be used)</em>";

  // ── Bonuses ─────────────────────────────────────────────────────────────
  const bonusItems = [
    ...(draft.bonuses || []).map(b => {
      const label = (_bonusCatalog.find(c => c.id === b.id) || {}).label || `Bonus #${b.id}`;
      return `<li class="small">${label}${b.multiplier > 1 ? ` <span class='text-muted'>×${b.multiplier}</span>` : ""}</li>`;
    }),
    ...(draft.custom_bonuses || []).map(c =>
      `<li class="small">${cbEsc(cbCardText(c))} <span class='text-muted'>(custom)</span></li>`),
  ].join("") || "<li class='text-muted small fst-italic'>None</li>";

  const tbs = draft.team_bonuses || [];
  const tbItems = [
    ...tbs.map(tb => {
      const lbl = (_teamCatalog.find(c => c.id === tb.id) || {}).label || `Bonus #${tb.id}`;
      return `<li class="small">${lbl}</li>`;
    }),
    ...(draft.custom_team_bonuses || []).map(c =>
      `<li class="small">${cbEsc(cbCardText(c))} <span class='text-muted'>(custom)</span></li>`),
  ];
  const tbLabel = tbItems.length
    ? `<ul class="mb-0 ps-3">${tbItems.join("")}</ul>`
    : "<em class='text-muted'>None</em>";

  // ── Hero Unit ───────────────────────────────────────────────────────────
  let heroHtml = "<em class='text-muted'>None</em>";
  if (draft.hero_unit?.base_unit_id != null) {
    const hid   = draft.hero_unit.base_unit_id;
    const base  = _HERO_NAMES[hid] || `Unit #${hid}`;
    const disp  = draft.hero_unit.name || base;
    const sub   = draft.hero_unit.name ? `<div class="text-muted" style="font-size:.7rem;">base: ${base}</div>` : "";
    const fls   = [];
    if (draft.hero_unit.flags?.regen_hp) fls.push("Enhanced Regen");
    const flStr = fls.length ? `<div class="text-muted small mt-1">${fls.join(" &middot; ")}</div>` : "";
    heroHtml = `<div class="fw-semibold small">${disp}</div>${sub}${flStr}`;
  }

  // ── UU ──────────────────────────────────────────────────────────────────
  let uuHtml = "<em class='text-danger'>Not set</em>";
  for (const slot of ["unique_unit", "second_uu"]) {
    const uu = draft[slot];
    if (uu?.km_idx == null) continue;
    if (slot === "unique_unit") uuHtml = "";
    const base     = _uuCatalog.find(u => u.km_idx === uu.km_idx);
    const baseName = base?.name || `Unit #${uu.km_idx}`;
    const iconSrc  = base?.icon || UU_PLACEHOLDER;
    const override = uu.name;
    const display  = override || baseName;
    const lookId   = uu.appearance;
    const lookName = lookId == null ? null
      : (_HERO_NAMES[lookId] || _uuCatalog.find(u => u.preview_unit === lookId)?.name
         || _uuLooks.looks.find(l => l.id === lookId)?.name || `Unit #${lookId}`);
    const subtitle = (override ? `<div class="text-muted" style="font-size:.7rem;">base: ${baseName}</div>` : "")
      + (lookName ? `<div class="text-muted" style="font-size:.7rem;">looks like: ${_esc(lookName)}</div>` : "");
    const _uuRevImg = `<img ${slot === "unique_unit" ? 'id="uu-review-icon" ' : ""}src="${iconSrc}" style="width:32px;height:32px;object-fit:contain;background:oklch(from var(--body-bg) calc(l+0.06) c h);border-radius:4px;">`;
    uuHtml += `<div class="d-flex align-items-center gap-2${slot === "second_uu" ? " mt-2" : ""}">${_uuRevImg}<div><div>${display}</div>${subtitle}</div></div>`;
  }

  // ── UT helper ───────────────────────────────────────────────────────────
  function utSection(key, label) {
    const ut = draft[key];
    if (!ut?.name) return `<div class="text-muted small fst-italic">Not set</div>`;
    const own = key === "castle_ut" ? "castle" : "imperial";
    const fx = [
      ...(ut.effects || []).map(e => {
        // Each pick from its own pool — the ids clash between them.
        const tier = e.tier === "castle" || e.tier === "imperial" ? e.tier : own;
        const lbl = (_utCatalogOf(tier).find(c => c.id === e.id) || {}).label || `Effect #${e.id}`;
        const from = tier !== own ? ` <span class='text-muted'>(${tier === "castle" ? "Castle" : "Imperial"} Age tech)</span>` : "";
        return `<li class="small">${lbl}${e.multiplier > 1 ? ` ×${e.multiplier}` : ""}${from}</li>`;
      }),
      // Library cards apply only with mode "custom", as the build reads them;
      // _utChange derives the mode, so a UT holding cards always has it.
      ...(ut.mode === "custom" ? (ut.custom_bonuses || []) : []).map(c =>
        `<li class="small">${cbEsc(cbCardText(c))} <span class='text-muted'>(custom)</span></li>`),
    ].join("") || "<li class='text-muted small fst-italic'>No effects</li>";
    return `
      <div class="fw-semibold small">${ut.name}</div>
      <div class="small text-muted">${_costStr(ut.cost)} &nbsp;·&nbsp; ${ut.time ?? 60}s</div>
      <ul class="mb-0 mt-1 ps-3">${fx}</ul>`;
  }

  el.innerHTML = `
    <div class="row g-3">
      <div class="col-md-6">
        <div class="card h-100">
          <div class="card-header small fw-semibold"><i class="fa-solid fa-id-badge me-1" style="color:var(--accent-2)"></i>Identity</div>
          <div class="card-body p-2"><table class="w-100"><tbody>${identityRows}</tbody></table></div>
        </div>
      </div>
      <div class="col-md-6">
        <div class="card h-100">
          <div class="card-header small fw-semibold"><i class="fa-solid fa-diagram-project me-1" style="color:var(--accent-2)"></i>Tech Tree</div>
          <div class="card-body p-2 small">${treeHtml}</div>
        </div>
      </div>
      <div class="col-md-6">
        <div class="card h-100">
          <div class="card-header small fw-semibold"><i class="fa-solid fa-shield-halved me-1" style="color:var(--accent-2)"></i>Bonuses</div>
          <div class="card-body p-2"><ul class="mb-0 ps-3">${bonusItems}</ul></div>
        </div>
      </div>
      <div class="col-md-6">
        <div class="card h-100">
          <div class="card-header small fw-semibold"><i class="fa-solid fa-people-group me-1" style="color:var(--accent-2)"></i>Team Bonuses</div>
          <div class="card-body p-2 small">${tbLabel}</div>
        </div>
      </div>
      <div class="col-12">
        <div class="card" style="border-color: ${draft.dat_path ? 'oklch(from var(--body-bg) calc(l + 0.18) c h)' : '#dc3545'}">
          <div class="card-body p-2 d-flex align-items-center gap-2 small">
            <i class="fa-solid fa-folder-open" style="color:var(--accent-2)"></i>
            <span class="fw-semibold me-2">DAT File:</span>
            ${draft.dat_path
              ? `<span class="font-monospace text-success" style="font-size:.75rem;">${draft.dat_path}</span>`
              : `<span class="text-danger">Not set — go back to Step 1 and enter your DAT file path.</span>`}
          </div>
        </div>
      </div>
      <div class="col-md-3">
        <div class="card h-100">
          <div class="card-header small fw-semibold"><i class="fa-solid fa-hand-fist me-1" style="color:var(--accent-2)"></i>Unique Unit${draft.second_uu?.km_idx != null ? "s" : ""}</div>
          <div class="card-body p-2">${uuHtml}</div>
        </div>
      </div>
      <div class="col-md-3">
        <div class="card h-100">
          <div class="card-header small fw-semibold"><i class="fa-solid fa-star me-1" style="color:var(--accent-2)"></i>Hero Unit</div>
          <div class="card-body p-2">${heroHtml}</div>
        </div>
      </div>
      <div class="col-md-3">
        <div class="card h-100">
          <div class="card-header small fw-semibold"><i class="fa-solid fa-chess-rook me-1" style="color:var(--accent-2)"></i>Castle UT</div>
          <div class="card-body p-2">${utSection("castle_ut", "Castle UT")}</div>
        </div>
      </div>
      <div class="col-md-3">
        <div class="card h-100">
          <div class="card-header small fw-semibold"><i class="fa-solid fa-crown me-1" style="color:var(--accent-2)"></i>Imperial UT</div>
          <div class="card-body p-2">${utSection("imperial_ut", "Imperial UT")}</div>
        </div>
      </div>
    </div>
    <details class="mt-3">
      <summary class="small text-muted">Raw draft JSON</summary>
      <pre class="build-log mt-2" style="font-size:.7rem;max-height:200px;overflow:auto">${JSON.stringify(draft, (k, v) => k === "emblem" ? "[image data]" : v, 2)}</pre>
    </details>
  `;

  // Wire onerror for review UU icon via JS (avoids inline HTML quote-escaping issues)
  const revUUImg = document.getElementById("uu-review-icon");
  if (revUUImg) revUUImg.onerror = () => { revUUImg.onerror = null; revUUImg.src = UU_PLACEHOLDER; };

  // Populate replace-civ dropdown from meta (if not already done)
  _populateReplaceCivSelect();
}

function _populateReplaceCivSelect() {
  const sel = document.getElementById("replace-civ-select");
  if (!sel || sel.dataset.populated) return;
  const civs = window._metaCivs || [];
  if (!civs.length) return;
  sel.innerHTML = "";
  // Standard pick list — skip Chronicles civs (value ≥ 52 correspond to newer DLC slots)
  civs.forEach(c => {
    const o = document.createElement("option");
    o.value       = c.label;
    o.textContent = c.label;
    if (c.label === "Goths") o.selected = true;
    sel.appendChild(o);
  });
  sel.dataset.populated = "1";
}

// ── Export JSON ───────────────────────────────────────────────────────────────

// An empty tree is a legal-looking state that produces a badly broken civ: the
// DAT keeps almost everything trainable while the per-civ layout JSON marks all
// 170 nodes NotAvailable, so in-game the tech tree screen reads as blank while
// the units are still buildable.  Refuse to save it rather than let someone
// discover that after a build.
function _treeIsEmpty() {
  const t = draft.tree || {};
  return !(t.units || []).length
      && !(t.buildings || []).length
      && !(t.techs || []).length;
}

document.getElementById("btn-export-json").addEventListener("click", async () => {
  if (_treeIsEmpty()) {
    alert("This civilization has an empty tech tree, so it would build with "
        + "everything disabled.\n\nGo to Step 2 (Tech Tree), open the tree "
        + "editor and pick a starting template, then save again.");
    showStep(2);
    return;
  }
  const btn = document.getElementById("btn-export-json");
  btn.disabled = true;
  btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin me-2"></i>Saving…';

  try {
    const res = await fetch("/api/builder/export", {
      method:  "POST",
      headers: {"Content-Type": "application/json"},
      body:    JSON.stringify({ draft }),
    });
    if (!res.ok) {
      const data = await res.json();
      alert(data.error || "Export failed.");
      return;
    }
    const blob     = await res.blob();
    const cd       = res.headers.get("Content-Disposition") || "";
    const match    = cd.match(/filename="?([^";]+)/);
    const filename = match
      ? match[1]
      : `${(draft.alias || "custom_civ").toLowerCase().replace(/[^a-z0-9_-]/g, "_")}.civbuilder.json`;
    const url = URL.createObjectURL(blob);
    const a   = document.createElement("a");
    a.href     = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  } catch (e) {
    alert(`Network error: ${e.message}`);
  } finally {
    btn.disabled = false;
    btn.innerHTML = '<i class="fa-solid fa-file-export me-2"></i>Save Civilization';
  }
});

// ── Start Fresh ───────────────────────────────────────────────────────────────

(function _initStartFresh() {
  const params = new URLSearchParams(window.location.search);
  if (!params.has("fresh")) return;
  const existing = draft.alias || (draft.bonuses || []).length || draft.unique_unit;
  if (!existing) return;
  // Clean ?fresh from URL immediately so a bookmark/refresh doesn't re-show the modal
  history.replaceState(null, "", window.location.pathname);
  const modal = new bootstrap.Modal(document.getElementById("modal-start-fresh"));
  modal.show();
  document.getElementById("btn-confirm-fresh").addEventListener("click", () => {
    localStorage.removeItem(EF_DRAFT_KEY);
    try { sessionStorage.removeItem(EF_DRAFT_KEY); } catch {}
    draft = { bonuses: [], team_bonuses: [] };
    modal.hide();
    location.reload();
  });
})();

// ── Hero Unit (Step 7) ────────────────────────────────────────────────────────

// ── Hero catalog ─────────────────────────────────────────────────────────────
// Read from the player's DAT (heroes.py via /api/builder/heroes): every hero the
// game can place, ~215 of them, with stats from the DAT.  The hand-written part
// — faction, abilities the stats don't show — is static/data/hero_notes.json.
// Until 2026-10-22 this was a hand-typed list of 30.
let _HERO_CATALOG = [];
let _HERO_NAMES = {};
let _heroCatalogFor = null;     // the dat_path the catalog was loaded for

function _datQuery() {
  return draft.dat_path ? `?dat_path=${encodeURIComponent(draft.dat_path)}` : "";
}

// Rendered art (previews, the scene) also names the server's art version, so a
// browser never shows art it cached before the renderer changed.
function _artQuery() {
  const v = `v=${encodeURIComponent(window._artVersion || "")}`;
  const q = _datQuery();
  return q ? `${q}&${v}` : `?${v}`;
}

// ── Unit previews ─────────────────────────────────────────────────────────────
// How a unit looks in the game, rendered by the server from the player's own
// sprites (game_sprites.py): a still on hover, and Idle / Move / Attack in a
// window from each card's play button.
// civ: that civ's own version of the unit (a Look: the Athenians' Palintonon).
function _previewSrc(unitId, kind = "still", civ = null) {
  return `/api/unit-preview/${unitId}/${kind}${_artQuery()}${civ != null ? `&civ=${civ}` : ""}`;
}

function _previewImgHtml(unitId) {
  if (unitId == null) return "";
  return `<div class="pop-preview"><img src="${_previewSrc(unitId)}" alt="" onerror="this.parentNode.remove()"></div>`;
}

function _previewBtnHtml(unitId, name, civ = null) {
  if (unitId == null) return "";
  return `<button type="button" class="unit-preview-btn" data-preview-unit="${unitId}" data-preview-name="${_esc(name)}"
            ${civ != null ? `data-preview-civ="${civ}"` : ""}
            title="See it in the game" aria-label="Preview ${_esc(name)}"><i class="fa-solid fa-play"></i></button>`;
}

function _wirePreviewButtons(container) {
  container.querySelectorAll(".unit-preview-btn").forEach(btn => {
    btn.addEventListener("click", e => {
      e.stopPropagation();                 // the card's own click selects it
      openUnitPreview(parseInt(btn.dataset.previewUnit, 10), btn.dataset.previewName,
                      btn.dataset.previewCiv != null ? parseInt(btn.dataset.previewCiv, 10) : null);
    });
  });
}

// The loader: a Villager hammering at a foundation, beside what is loading
// (.ef-loader in plaster.css; its size is --ef-loader-size).
function _loaderHtml(text, center = false) {
  return `<div class="ef-loader${center ? " ef-loader-center" : ""}" role="status">
    <img src="/static/img/villager-building.webp" alt=""><span>${_esc(text)}</span></div>`;
}

let _previewModal = null;
let _groundRaf = null;

// Scroll the grass under a walking unit at its real speed, opposite to where it
// faces (south-west, so the ground slides up-right).  One tile is ~46 px on
// screen at standard sprite scale (54 was the first guess; the user tuned it
// 15% slower by eye, 2026-10-22); the window shows sprites at 1.5x their own.
const _TILE_PX = 46, _NORMAL_SPEED = 1.7;
// A ship's wake (game_sprites' "A ship's wake"): the game's own particle puffs,
// back and front together as its "Combined Wake", dropped at the hull every
// _WAKE_EVERY ms and left on the water as it scrolls away, each playing its
// frames once while it fades.  The rate is by eye: the game doesn't say.
const _WAKE_EVERY = 110;
const _wakeStrips = {};
function _wakeStrip(part) {
  if (!_wakeStrips[part]) {
    const im = new Image();
    im.src = `/api/wake/${part}${_artQuery()}`;
    _wakeStrips[part] = im;
  }
  return _wakeStrips[part];
}
function _wakeCanvas(stage) {
  let c = stage.querySelector("canvas.unit-preview-wake");
  if (!c) {
    c = document.createElement("canvas");
    c.className = "unit-preview-wake";
    c.setAttribute("aria-hidden", "true");
    stage.prepend(c);
  }
  const dpr = window.devicePixelRatio || 1;
  c.width = Math.round(stage.clientWidth * dpr);
  c.height = Math.round(stage.clientHeight * dpr);
  const ctx = c.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return ctx;
}
function _clearWake(stage) {
  const c = stage && stage.querySelector("canvas.unit-preview-wake");
  if (c) c.getContext("2d").clearRect(0, 0, c.width, c.height);
}
function _stopGround() {
  if (_groundRaf) cancelAnimationFrame(_groundRaf);
  _groundRaf = null;
}
function _startGround(stage, img, meta, wake = null) {
  _stopGround();
  if (!meta || !(meta.speed > 0)) return;
  let x = 0, y = 0, last = null, sinceDrop = _WAKE_EVERY;
  const ctx = wake ? _wakeCanvas(stage) : null;
  const puffs = [];
  const step = t => {
    if (last != null && img.naturalWidth) {
      const shown = img.clientWidth / img.naturalWidth;        // the window's own scale
      const pxPerSec = meta.speed * _NORMAL_SPEED * _TILE_PX * meta.scale * shown;
      const d = pxPerSec * (t - last) / 1000 / Math.SQRT2;
      x += d; y -= d;
      stage.style.backgroundPosition = `${x.toFixed(1)}px ${y.toFixed(1)}px`;
      if (ctx) {
        sinceDrop += t - last;
        if (sinceDrop >= _WAKE_EVERY) {
          sinceDrop = 0;
          const sr = stage.getBoundingClientRect(), ir = img.getBoundingClientRect();
          const at = [ir.left - sr.left + wake.anchor[0] * shown, ir.top - sr.top + wake.anchor[1] * shown];
          for (const part of ["back", "front"]) {
            const p = wake[part], life = p.life[0] + Math.random() * (p.life[1] - p.life[0]);
            puffs.push({ part, p, at, gx: x, gy: y, born: t, life: life * 1000 / _NORMAL_SPEED });
          }
        }
        ctx.clearRect(0, 0, stage.clientWidth, stage.clientHeight);
        for (let i = puffs.length - 1; i >= 0; i--) {
          const f = puffs[i], age = t - f.born, strip = _wakeStrip(f.part);
          if (age >= f.life) { puffs.splice(i, 1); continue; }
          if (!strip.naturalHeight) continue;
          const n = Math.max(1, Math.round(strip.naturalWidth / strip.naturalHeight));
          const src = strip.naturalHeight, frame = Math.min(n - 1, Math.floor(age / f.life * n));
          const sec = age * _NORMAL_SPEED / 1000, left = (f.life - age) * _NORMAL_SPEED / 1000;
          let alpha = f.p.alpha[0] + (f.p.alpha[1] - f.p.alpha[0]) * (age / f.life);
          if (f.p.fade_in > 0) alpha *= Math.min(1, sec / f.p.fade_in);
          if (f.p.fade_out > 0) alpha *= Math.min(1, left / f.p.fade_out);
          const size = src * f.p.scale * meta.scale * shown;
          ctx.globalAlpha = Math.max(0, Math.min(1, alpha));
          ctx.drawImage(strip, frame * src, 0, src, src,
            f.at[0] + (x - f.gx) - size / 2, f.at[1] + (y - f.gy) - size / 2, size, size);
        }
        ctx.globalAlpha = 1;
      }
    }
    last = t;
    _groundRaf = requestAnimationFrame(step);
  };
  _groundRaf = requestAnimationFrame(step);
}

function openUnitPreview(unitId, name, civ = null) {
  const el = document.getElementById("modal-unit-preview");
  if (!el) return;
  // Out of <main>, which is hidden while the tree is full screen (the unique
  // unit's picker and looks open from there): it opened as a backdrop only.
  if (el.parentElement !== document.body) document.body.appendChild(el);
  _previewModal = _previewModal || new bootstrap.Modal(el);
  el.querySelector(".modal-title").textContent = name || "";
  const img = el.querySelector("#unit-preview-img");
  const status = el.querySelector("#unit-preview-status");
  const stage = el.querySelector(".unit-preview-stage");
  const civQ = civ != null ? `&civ=${civ}` : "";
  const meta = fetch(`/api/unit-preview/${unitId}/meta${_datQuery()}`).then(r => r.json()).catch(() => null);
  // A ship sails on water; the ground waits for the answer rather than
  // flashing grass first.
  stage.classList.remove("water");
  stage.classList.add("ground-pending");
  meta.then(m => {
    stage.classList.toggle("water", !!(m && m.water));
    stage.classList.remove("ground-pending");
  });
  const wake = meta.then(m => m && m.water
    ? fetch(`/api/unit-preview/${unitId}/wake${_artQuery()}${civQ}`).then(r => r.json()).catch(() => null)
    : null).then(w => w && w.anchor && w.anchor.length ? w : null);
  el.addEventListener("hidden.bs.modal", () => { _stopGround(); _clearWake(stage); }, { once: true });
  const show = kind => {
    _stopGround();
    _clearWake(stage);
    stage.style.backgroundPosition = "0 0";
    el.querySelectorAll("[data-preview-kind]").forEach(b =>
      b.classList.toggle("active", b.dataset.previewKind === kind));
    status.innerHTML = _loaderHtml("Rendering from your game…", true);
    status.classList.remove("d-none");
    img.classList.add("d-none");
    // A ship's idle is one still frame: it rides the swell instead
    // (.ship-bob, the user's idea 2026-11-11).
    img.classList.remove("ship-bob");
    meta.then(m => img.classList.toggle("ship-bob", kind === "idle" && !!(m && m.water)));
    img.onload = async () => {
      // 1.5x, the same for every unit so sizes compare as in the game (the
      // sprites are sharp enough), capped to the window.  Without the
      // Enhanced Graphics pack the sprites have half the pixels (meta.scale
      // 1, not 2), so they are drawn twice as large to match.
      const m = await meta;
      const pack = 2 / ((m && m.scale) || 2);
      img.style.width = `${Math.min(img.naturalWidth * 1.5 * pack, 440)}px`;
      status.classList.add("d-none");
      img.classList.remove("d-none");
      if (kind === "walk") Promise.all([meta, wake]).then(([m, w]) => {
        if (w) ["back", "front"].forEach(_wakeStrip);
        _startGround(stage, img, m, w);
      });
    };
    img.onerror = () => { status.textContent = "This animation isn't in your game files."; };
    img.src = _previewSrc(unitId, kind, civ);
  };
  el.querySelectorAll("[data-preview-kind]").forEach(b => { b.onclick = () => show(b.dataset.previewKind); });
  show("idle");
  _previewModal.show();
}

async function loadHeroCatalog() {
  const key = draft.dat_path || "";
  if (_heroCatalogFor === key && _HERO_CATALOG.length) return;
  try {
    const data = await (await fetch(`/api/builder/heroes${_datQuery()}`)).json();
    _HERO_CATALOG = data.heroes || [];
    _HERO_NAMES = Object.fromEntries(_HERO_CATALOG.map(h => [h.id, h.name]));
    _heroCatalogFor = key;
  } catch (e) {
    console.warn("Could not load the hero catalog:", e);
  }
}

const _HERO_PLACEHOLDER = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Crect width='64' height='64' rx='6' fill='%231e293b'/%3E%3Ctext x='32' y='44' text-anchor='middle' font-size='28' fill='%2364748b'%3E%E2%9B%B9%3C/text%3E%3C/svg%3E";

let _heroFilter = "all";
let _heroSearch = "";

function _heroId() { return draft.hero_unit?.base_unit_id ?? null; }

function _heroSetSelected(id) {
  if (!id) {
    draft.hero_unit = null;
  } else if (id !== _heroId()) {
    // Default the name to the catalog's display name rather than "".  An unnamed
    // hero gets no custom strings written, and the build then falls back to the
    // unit's vanilla name — so the field must never be silently blank.
    const _heroCat = _HERO_CATALOG.find(h => h.id === id);
    draft.hero_unit = {
      base_unit_id: id,
      name:         (_heroCat && _heroCat.name) ? _heroCat.name : "",
      description:  "",
      overrides:    {},
      flags:        {},
    };
  } else {
    draft.hero_unit = null;  // click selected card to deselect
  }
  _heroRefreshUI();
  saveDraft();
}

function _heroSave() {
  const hu = draft.hero_unit;
  if (!hu) return;
  const g = s => document.getElementById(s);
  const numOrNull = v => { const n = parseFloat(v); return v === "" || isNaN(n) ? null : n; };

  hu.name        = (g("hero-name")?.value        || "").trim();
  hu.description = (g("hero-description")?.value || "").trim();

  const ov = {};
  for (const [elId, key] of [
    ["hero-ov-hp", "hp"], ["hero-ov-speed", "speed"], ["hero-ov-attack", "attack"],
    ["hero-ov-melee", "melee_armor"], ["hero-ov-pierce", "pierce_armor"], ["hero-ov-train", "train_time"],
    ["hero-ov-range", "range"], ["hero-ov-reload", "reload"], ["hero-ov-accuracy", "accuracy"], ["hero-ov-los", "los"],
  ]) {
    const v = numOrNull(g(elId)?.value ?? "");
    if (v !== null) ov[key] = v;
  }
  hu.overrides = ov;
  hu.flags = { regen_hp: g("hero-flag-regen")?.checked || false };
  saveDraft();
}

function renderHeroGrid(filter) {
  if (filter !== undefined) _heroFilter = filter;
  const q = _heroSearch.trim().toLowerCase();
  const heroes = _HERO_CATALOG.filter(h =>
    (_heroFilter === "all" || h.category === _heroFilter || h.kind === _heroFilter) &&
    (!q || h.name.toLowerCase().includes(q) || (h.faction || "").toLowerCase().includes(q)));
  const curId = _heroId();
  const container = document.getElementById("hero-grid");
  if (!container) return;
  const count = document.getElementById("hero-count");
  if (count) count.textContent = _HERO_CATALOG.length ? `${heroes.length} of ${_HERO_CATALOG.length}` : "";

  container.innerHTML = heroes.map(h => {
    const sel = h.id === curId ? ' selected' : '';
    return `<div class="hero-grid-card${sel}" data-hero-id="${h.id}" title="${_esc(h.name)}">
      <div class="hero-card-inner">
        ${_previewBtnHtml(h.id, h.name)}
        <img class="hero-card-img" src="/api/unit-icon/${h.id}${_datQuery()}" loading="lazy" data-fallback="/static/icons/heroes/${h.id}.webp">
        <div class="hero-card-name">${_esc(h.name)}</div>
        ${h.faction ? `<div class="hero-card-faction">${_esc(h.faction)}</div>` : ""}
      </div>
    </div>`;
  }).join("") ||
    (_HERO_CATALOG.length
      ? `<div class="text-muted small fst-italic">No heroes match.</div>`
      : `<div class="text-muted small fst-italic">Heroes are read from your game — point Empire Forge at it in step 1.</div>`);

  // Wire onerror via JS to avoid single-quote escaping issues in inline HTML attributes
  _wirePreviewButtons(container);
  // The game's icon, else the picture we used to ship for the original 30,
  // else the placeholder.
  container.querySelectorAll(".hero-grid-card img").forEach(img => {
    img.onerror = () => {
      if (img.dataset.fallback) { img.src = img.dataset.fallback; delete img.dataset.fallback; }
      else { img.onerror = null; img.src = _HERO_PLACEHOLDER; }
    };
  });

  const popup = _getHeroPopup();

  container.querySelectorAll(".hero-grid-card").forEach(el => {
    const id   = parseInt(el.dataset.heroId, 10);
    const hero = _HERO_CATALOG.find(h => h.id === id);

    el.addEventListener("click", () => _heroSetSelected(id));

    if (hero?.stats) {
      el.addEventListener("mouseenter", e => {
        popup.innerHTML = _buildHeroPopupHTML(hero);
        popup.style.display = "block";
        _positionTooltip(popup, e);
      });
      el.addEventListener("mousemove",  e => _positionTooltip(popup, e));
      el.addEventListener("mouseleave", () => { popup.style.display = "none"; });
    }
  });
}

// ── Hero popup ────────────────────────────────────────────────────────────────
let _heroPopupEl = null;
function _getHeroPopup() {
  if (!_heroPopupEl) _heroPopupEl = document.getElementById("hero-stat-popup");
  return _heroPopupEl;
}

function _buildHeroPopupHTML(hero) {
  const s = hero.stats;
  const catLabel = hero.category === "multiplayer" ? "Multiplayer" : "Campaign";
  const typeLine = [hero.faction, catLabel].filter(Boolean).join(" &middot; ");

  const row = (label, val) =>
    `<div class="pop-row"><span class="pop-label">${label}</span><span class="pop-val">${val}</span></div>`;

  const rows = [];

  rows.push(row("Cost", "500 Food, 500 Gold"));
  rows.push(row("HP",   s.hp));
  rows.push(row("Speed", s.speed > 0 ? s.speed : "Immobile"));
  if (s.attack > 0 || s.range == null) {
    rows.push(row("Attack", s.attack));
  }
  rows.push(row("Armor (M/P)", `${s.ma}/${s.pa}`));
  if (s.range) rows.push(row("Range", s.range));
  rows.push(row("Reload", `${s.reload}s`));

  if (s.bonuses?.length) {
    const bonRows = s.bonuses.map(([cls, amt]) =>
      `<div class="pop-bonus-row"><span class="pop-bonus-name">vs ${cls}</span><span class="pop-bonus-val">+${amt}</span></div>`
    );
    rows.push(`<div class="pop-section-label">Bonuses</div>${bonRows.join("")}`);
  }

  if (s.specials?.length) {
    const spRows = s.specials.map(t => `<div class="pop-trait">${t}</div>`).join("");
    rows.push(`<div class="pop-section-label">Special</div>${spRows}`);
  }

  return `${_previewImgHtml(hero.id)}<div class="pop-name">${_esc(hero.name)}</div>
          <div class="pop-type">${typeLine}</div>
          ${rows.join("")}`;
}

function _heroRefreshUI() {
  const id = _heroId();
  const hu = draft.hero_unit || {};
  const g  = s => document.getElementById(s);

  // Update card highlights without full re-render
  document.querySelectorAll(".hero-grid-card").forEach(el => {
    el.classList.toggle("selected", parseInt(el.dataset.heroId, 10) === id);
  });

  // Filter button active state
  document.querySelectorAll("#hero-filter-group button").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.filter === _heroFilter);
  });

  // Banner + customize panel
  const banner  = g("hero-selected-banner");
  const labelEl = g("hero-selected-label");
  const panel   = g("hero-customize-panel");
  if (id) {
    if (labelEl) labelEl.textContent = _HERO_NAMES[id] || `Unit #${id}`;
    banner?.classList.remove("d-none");
    panel?.classList.remove("d-none");
  } else {
    banner?.classList.add("d-none");
    panel?.classList.add("d-none");
  }

  // Populate customization fields
  if (g("hero-name"))        g("hero-name").value        = hu.name        || "";
  if (g("hero-description")) g("hero-description").value = hu.description || "";
  const ov = hu.overrides || {};
  if (g("hero-ov-hp"))    g("hero-ov-hp").value    = ov.hp           ?? "";
  if (g("hero-ov-speed")) g("hero-ov-speed").value = ov.speed        ?? "";
  if (g("hero-ov-attack"))g("hero-ov-attack").value= ov.attack       ?? "";
  if (g("hero-ov-melee")) g("hero-ov-melee").value = ov.melee_armor  ?? "";
  if (g("hero-ov-pierce"))g("hero-ov-pierce").value= ov.pierce_armor ?? "";
  if (g("hero-ov-train")) g("hero-ov-train").value = ov.train_time   ?? "";
  for (const k of ["range", "reload", "accuracy", "los"]) if (g(`hero-ov-${k}`)) g(`hero-ov-${k}`).value = ov[k] ?? "";
  const fl = hu.flags || {};
  if (g("hero-flag-regen")) g("hero-flag-regen").checked = !!fl.regen_hp;
}

// Search
document.getElementById("hero-search")?.addEventListener("input", e => {
  _heroSearch = e.target.value;
  renderHeroGrid();
  _heroRefreshUI();
});

// Filter buttons
document.querySelectorAll("#hero-filter-group button").forEach(btn => {
  btn.addEventListener("click", () => {
    renderHeroGrid(btn.dataset.filter);
    _heroRefreshUI();
  });
});

// Clear button
document.getElementById("hero-clear-btn").addEventListener("click", () => {
  _heroSetSelected(null);
});

// Stat + flag fields
["hero-name","hero-description","hero-ov-hp","hero-ov-speed",
 "hero-ov-attack","hero-ov-melee","hero-ov-pierce","hero-ov-train",
 "hero-ov-range","hero-ov-reload","hero-ov-accuracy","hero-ov-los"].forEach(id => {
  document.getElementById(id)?.addEventListener("input", _heroSave);
});
document.getElementById("hero-flag-regen")?.addEventListener("change", _heroSave);

// ── Bonuses ───────────────────────────────────────────────────────────────────

// Category definitions — first keyword match wins (order matters)
const _UT_CATEGORIES = [
  { key: 'infantry',  icon: 'fa-shield' },
  { key: 'cavalry',   icon: 'fa-horse' },
  { key: 'archers',   icon: 'fa-bullseye' },
  { key: 'siege',     icon: 'fa-bomb' },
  { key: 'naval',     icon: 'fa-anchor' },
  { key: 'monk',      icon: 'fa-cross' },
  { key: 'gunpowder', icon: 'fa-fire' },
  { key: 'economy',   icon: 'fa-coins' },
  { key: 'building',  icon: 'fa-chess-rook' },
  { key: 'unique',    icon: 'fa-star' },
];

const _BONUS_CATEGORIES = [
  { key: 'naval',    icon: 'fa-anchor',       kw: ['fire ship','warship','galley','ship','dock','transport','naval','fishing'] },
  { key: 'monk',     icon: 'fa-cross',        kw: ['monk','relic','convert','heal','monastery'] },
  { key: 'cost',     icon: 'fa-arrow-down',   kw: ['cost','cheaper','free','discount','-50%','-25%','-20%','-15%','-10%','-5%'] },
  { key: 'economy',  icon: 'fa-coins',        kw: ['farm','food','wood','gold','stone','trade','market','gather','mining','lumber','mill','shepherd','berry','forage','hunt','herd'] },
  { key: 'speed',    icon: 'fa-bolt',         kw: ['faster','speed','rate','quickly','work rate','move'] },
  { key: 'combat',   icon: 'fa-shield-halved',kw: ['hit point','attack','armor','pierce','melee','damage','resist','bonus damage','line of sight','range','accuracy','reload','fire rate'] },
  { key: 'research', icon: 'fa-flask',        kw: ['research','blacksmith','university','technology','tech','age','upgrade'] },
  { key: 'building', icon: 'fa-chess-rook',   kw: ['castle','tower','wall','krepost','fortif','stone defense','palisade','wonder','house','settlement'] },
  { key: 'unlock',   icon: 'fa-lock-open',    kw: ['unlock','can recruit','can train','can build','can upgrade','replaces','recruitable','is available','be trained','be recruited','be built'] },
  // Chronicles unit unlocks (cards flagged "chronicles" that unlock a unit).
  // No keywords: only _classifyBonus puts a card here.
  { key: 'chronicles', icon: 'fa-landmark',   kw: [] },
  { key: 'general',  icon: 'fa-shield',       kw: [] },
];

// Manually override auto-classification by bonus id: { 42: 'economy', 99: 'combat', ... }
const _BONUS_CAT_OVERRIDES = {
  // combat
   17: 'combat',  102: 'combat',  172: 'combat',  333: 'combat', 243: 'combat', 255: 'combat', 256: 'combat', 260: 'combat', 340: 'combat', 354: 'combat', 369: 'combat', 377: 'combat',
   T11: 'combat', T25: 'combat',
  // economy
   21: 'building', 132: 'economy', 140: 'building', 86: 'economy', 98: 'economy', 110: 'economy', 139: 'economy', 295: 'economy', 339: 'economy',
   T14: 'economy',
  // naval
  227: 'naval',
  // monks
  T58: 'monks',
  // cost
  54: 'cost', 146: 'cost',
  // research
  223: 'combat',  261: 'research', 136: 'research', 239: 'research', T3: 'research', T23: 'research', T27: 'research',
  // speed
  17: 'speed', 37: 'speed', 334: 'speed', 54: 'speed',
  // building
  267: 'building', 367: 'building', 371: 'building', 374: 'building', 400: 'building',
  //general
  80: 'general', 8: 'general', 25: 'general', 26: 'general', 62:'general', 213: 'general', 215: 'general', 224: 'general', 346: 'general', 372: 'general',
  T19: 'general', T33: 'general', T42: 'general', T62: 'general',
  // unlock — unit/building availability bonuses
   43: 'unlock',   50: 'unlock',   51: 'unlock',   52: 'unlock',
   53: 'unlock',   61: 'unlock',   68: 'unlock',   69: 'unlock',
   93: 'unlock',   99: 'unlock',  103: 'unlock',
  109: 'unlock',  193: 'unlock',  209: 'unlock',  213: 'unlock',
  221: 'unlock',  247: 'unlock',  252: 'unlock',  223: 'unlock',
  270: 'unlock',  282: 'unlock',  283: 'unlock',  286: 'unlock',
  287: 'unlock',  297: 'unlock',  298: 'unlock',   91: 'unlock',
  299: 'unlock',  300: 'unlock',  307: 'unlock',  308: 'unlock',
  309: 'unlock',  310: 'unlock',  314: 'unlock',  316: 'unlock',
  317: 'unlock',  318: 'unlock',  322: 'unlock',  329: 'unlock',
  330: 'unlock',  332: 'unlock',  337: 'unlock',  343: 'unlock',
  348: 'unlock',  352: 'unlock',  355: 'unlock',  356: 'unlock',
  360: 'unlock',  361: 'unlock',  72: 'unlock', 280: 'unlock',
  // Regional / second unique unit unlocks (civ_appender._UNLOCK_UNIT_BONUSES).
  // Explicit so a label mentioning "Archery Range" can't fall through to
  // 'combat' on the 'range' keyword before the 'unlock' rule is reached.
  405: 'unlock',  406: 'unlock',  407: 'unlock',  408: 'unlock',
  409: 'unlock',  410: 'unlock',  411: 'unlock',  412: 'unlock',
  413: 'unlock',  414: 'unlock',  415: 'unlock',  416: 'unlock',
  417: 'unlock',
  // Dragon Ships replace the Fire Ship line. 'naval' is the FIRST category
  // tested, so "Fire Ships…" matched it long before the 'replaces' keyword
  // could reach 'unlock'. It is a unit unlock, not a naval stat bonus.
  362: 'unlock',  402: 'unlock',
  T1: 'unlock', T16: 'unlock', T35: 'unlock', T72: 'unlock', T73: 'unlock'
};

function _classifyBonus(id, label) {
  // A card can name its own category (the Palintonon skin sits under the
  // Chronicles banner without being an Unlock card).  Data next to the card,
  // rather than another id in the table below.
  const own = _cardOverrides[String(id)]?.category;
  if (own) return _BONUS_CATEGORIES.find(c => c.key === own) || _BONUS_CATEGORIES.at(-1);
  if (_BONUS_CAT_OVERRIDES[id]) {
    return _BONUS_CATEGORIES.find(c => c.key === _BONUS_CAT_OVERRIDES[id])
        || _BONUS_CATEGORIES.at(-1);
  }
  // Every unlock card is an unlock, whatever its label happens to say.  The
  // keyword pass below is first-match-wins and `research` matches on "age",
  // which every one of these labels ends with ("… Barracks, Feudal Age") — so
  // a new unlock card lands under Research unless someone remembers to add it
  // to _BONUS_CAT_OVERRIDES by hand.  Bonus 428 did exactly that.
  // _unlockBonusUnits comes from /api/builder/meta, so this tracks
  // civ_appender._UNLOCK_UNIT_BONUSES automatically and the hardcoded 405-417
  // entries above are now belt-and-braces rather than load-bearing.
  if (_isUnlockBonus(id)) {
    // Units from the Chronicles civs get their own purple banner, as do the
    // Chronicles bonuses (their card data names the category, above).
    const key = _cardOverrides[String(id)]?.chronicles ? 'chronicles' : 'unlock';
    return _BONUS_CATEGORIES.find(c => c.key === key) || _BONUS_CATEGORIES.at(-1);
  }
  const lower = label.toLowerCase();
  for (const cat of _BONUS_CATEGORIES) {
    if (cat.kw.some(kw => lower.includes(kw))) return cat;
  }
  return _BONUS_CATEGORIES.at(-1);
}

// ── 3-zone bonus card parsing ─────────────────────────────────────────────────

const _WHO_ICONS = {
  archer:     { fa: 'fa-person-military-rifle', label: 'Archer' },
  infantry:   { fa: 'fa-person-walking',        label: 'Infantry' },
  cavalry:    { fa: 'fa-horse',                 label: 'Cavalry' },
  villager:   { fa: 'fa-person-digging',        label: 'Villager' },
  monk:       { fa: 'fa-person-praying',        label: 'Monk' },
  siege:      { fa: 'fa-fire-flame-curved',     label: 'Siege' },
  ship:       { fa: 'fa-anchor',               label: 'Naval' },
  farm:       { fa: 'fa-wheat-awn',            label: 'Farm' },
  wood:       { fa: 'fa-tree',                 label: 'Wood' },
  gold:       { fa: 'fa-coins',               label: 'Gold' },
  stone:      { fa: 'fa-mountain',            label: 'Stone' },
  castle:     { fa: 'fa-chess-rook',          label: 'Castle' },
  tower:      { fa: 'fa-tower-observation',   label: 'Tower' },
  wall:       { fa: 'fa-border-all',          label: 'Wall' },
  monastery:  { fa: 'fa-church',              label: 'Monastery' },
  town_center:{ fa: 'fa-city',                label: 'Town Center' },
  market:     { fa: 'fa-store',               label: 'Market' },
  university: { fa: 'fa-microscope',          label: 'Research' },
  default:    { fa: 'fa-shield',              label: 'Units' },
};

const _ATTR_ICONS = {
  hp:           { fa: 'fa-heart',          label: 'HP',       color: '#ef4444' },
  attack:       { fa: 'fa-hand-fist',      label: 'Attack',   color: '#f59e0b' },
  attack_speed: { fa: 'fa-bolt',           label: 'Atk Spd',  color: '#f59e0b' },
  armor:        { fa: 'fa-shield-halved',  label: 'Armor',    color: '#818cf8' },
  speed:        { fa: 'fa-gauge-high',     label: 'Speed',    color: '#38bdf8' },
  cost:         { fa: 'fa-tag',           label: 'Cost',     color: '#34d399' },
  train:        { fa: 'fa-stopwatch',      label: 'Train',    color: '#a78bfa' },
  research:     { fa: 'fa-flask',          label: 'Research', color: '#f97316' },
  los:          { fa: 'fa-eye',           label: 'LOS',      color: '#22d3ee' },
  range:        { fa: 'fa-bullseye',       label: 'Range',    color: '#4ade80' },
  rate:         { fa: 'fa-gauge-high',     label: 'Rate',     color: '#38bdf8' },
  healing:      { fa: 'fa-kit-medical',    label: 'Healing',  color: '#4ade80' },
  capacity:     { fa: 'fa-boxes-stacked', label: 'Capacity', color: '#94a3b8' },
  default:      { fa: 'fa-star',          label: 'Bonus',    color: '#94a3b8' },
};

function _extractBonusValue(label) {
  const s = label.toLowerCase();
  if (/\bfree\b|\bcosts?\s+0\b|\bno[\s-]cost\b|\binstantly\b/.test(s)) return 'FREE';
  // "Can build / recruit / train / upgrade / available" — availability bonuses have no quantity
  if (/\bcan\s+(build|recruit|train|upgrade)\b|\bavailable\s+in\b|\breplaces\b/.test(s)) return 'CAN';
  // Match "2x" (letter x) as well as "2×" (multiplication sign)
  if (/\bdouble[ds]?\b|\btwice\b|2[x×]|[x×]2/.test(s)) return '2×';
  const spct = s.match(/([+-]\d+)%/);
  if (spct) return spct[1] + '%';
  const wpct = s.match(/(\d+)%\s+(?:faster|cheaper)/);
  if (wpct) return (/cheaper/.test(s) ? '-' : '+') + wpct[1] + '%';
  const bpct = s.match(/(\d+)%/);
  if (bpct) {
    const n = bpct[1];
    if (/faster|more|increased|higher|extra|bonus|additional/.test(s)) return '+' + n + '%';
    if (/cheaper|less|reduc|fewer|discount|lower/.test(s)) return '-' + n + '%';
    return n + '%';
  }
  // Signed integer
  const sint = s.match(/([+-]\d+)/);
  if (sint) return sint[1];
  // Unsigned integer — bare positive number (e.g. "Houses support 10 population")
  const uint = s.match(/\b(\d+)\b/);
  if (uint) return '+' + uint[1];
  if (/imperial\s+age/.test(s)) return 'Imp.';
  if (/castle\s+age/.test(s)) return 'Castle';
  if (/feudal\s+age/.test(s)) return 'Feudal';
  return '?';
}

function _extractBonusEntity(label) {
  // Strip age phrases before matching so "Castle Age" doesn't map to entity 'castle',
  // "Imperial Age" doesn't bleed into other checks, etc.
  const s = label.toLowerCase()
    .replace(/\b(dark|feudal|castle|imperial)\s+age\b/g, '')
    .replace(/\b(dark|feudal|castle|imperial)\b(?=\s*[,;.])/g, '');
  const map = [
    // Ranged units — most-specific first to avoid "archer" stealing "cavalry archer"
    [['cavalry archer','mounted archer','elephant archer'],              'archer'],
    [['hand cannoneer','slinger','arbalest','longbow','skirmisher','crossbow'], 'archer'],
    [['foot archer','archer'],                                           'archer'],
    [['thumb ring','parthian','ballistics'],                             'archer'],
    // Gunpowder (distinct icon bucket — falls back to siege if no gunpowder key)
    [['gunpowder','hand cannon','cannon','bombard cannon','culverin'],   'siege'],
    // Infantry — plural forms listed explicitly (spearman≠spearmen as substrings)
    [['halberdier','pikeman','pikemen','spearman','spearmen'],          'infantry'],
    [['champion','militia','man-at-arms','infantry','foot soldier','swordsman','swordsmen','grenadier','legionary'], 'infantry'],
    [['shock infantry'],                                                 'infantry'],
    [['barracks','soldier','melee'],                                     'infantry'],
    // Cavalry
    [['war chariot','steppe lancer','fire lancer'],                      'cavalry'],
    [['war elephant','battle elephant','elephant'],                      'cavalry'],
    [['shrivamsha','raider','camel','knight','paladin','cavalier','hussar','light cavalry','mounted'], 'cavalry'],
    [['cavalry','stable','husbandry'],                                   'cavalry'],
    // Monk
    [['monk','convert','relic','missionar','warrior priest'],            'monk'],
    // Siege — compound forms before standalone 'siege'
    [['trebuchet','mangonel','scorpion','battering ram','petard','bombard'], 'siege'],
    [['siege tower'],                                                    'siege'],
    [['siege workshop','siege'],                                         'siege'],
    // Siege — extended
    [['explosive'],                                                      'siege'],
    // Naval
    [['fire ship','demolition ship','longboat','galley','warship','transport ship'], 'ship'],
    [['ship','dock','fleet','naval','navy'],                             'ship'],
    // Economic
    [['folwark','livestock','herd animal','forage','sheep','farm','mill','harvest','crop'], 'farm'],
    [['forager','hunter','herder'],                                      'villager'],
    [['villager','shepherd','builder','worker','lumberjack','miner','fisher','repair'], 'villager'],
    // Buildings & generic techs
    [['age up','advanc'],                                                'town_center'],
    [['loom','population','tcs'],                                        'town_center'],
    [['town center'],                                                    'town_center'],
    [['technolog'],                                                      'university'],
    [['monastery'],                                                      'monastery'],
    [['donjon'],                                                         'castle'],
    [['feitoria'],                                                       'market'],
    [['castle','krepost'],                                               'castle'],
    [['outpost','tower'],                                                'tower'],
    [['wall','palisade','fortif'],                                       'wall'],
    [['house'],                                                          'town_center'],
    [['caravanseri','caravanserai','market','trade','caravan'],          'market'],
    [['university','blacksmith'],                                        'university'],
    [['military building'],                                              'castle'],
    [['military'],                                                       'castle'],
    [['building','structure'],                                           'castle'],
    // Resources
    [['lumber','lumberjack','tree'],                                     'wood'],
    [['gold','mining'],                                                  'gold'],
    [['stone'],                                                          'stone'],
    [['food','wood','resource'],                                         'farm'],
    // Healing — last so more specific entity matches win first
    [['heal'],                                                           'monk'],
  ];
  for (const [kws, key] of map) {
    if (kws.some(k => s.includes(k))) return key;
  }
  return 'general';
}

function _extractBonusAttr(label) {
  const s = label.toLowerCase();
  // Compound checks first — order matters
  if (s.includes('heal')) return 'healing';
  if (s.includes('attack') && /faster|speed|rate/.test(s)) return 'attack_speed';
  if (s.includes('fire rate') || s.includes('reload')) return 'attack_speed';
  const map = [
    [['hit point','health point','health'],                              'hp'],
    [['pierce armor','melee armor','armor','armour'],                   'armor'],
    [['attack damage','bonus damage','attack'],                         'attack'],
    [['line of sight'],                                                  'los'],
    [['range'],                                                          'range'],
    [['movement speed','move speed'],                                    'speed'],
    [['work rate','gather rate','work faster','production rate'],        'rate'],
    [['train time','training time','creation time','train faster','creat'], 'train'],
    [['research time','research speed','researched faster','researched in'], 'research'],
    [['tech','upgrade','technology','technologies'],                     'research'],
    [['cost','cheaper','discount'],                                      'cost'],
    [['carry capacity','garrison'],                                      'capacity'],
    [['speed','faster'],                                                 'speed'],
  ];
  for (const [kws, key] of map) {
    if (kws.some(k => s.includes(k))) return key;
  }
  return 'default';
}

// ── Type detection ────────────────────────────────────────────────────────────

function _isMultiEffect(label) {
  return label.includes(';');
}

function _isAgeScaled(label) {
  // Require that at least 2 age keywords each have a value (with %) preceding
  // them within 40 chars — so "in Castle and Imperial Age" (no values) doesn't
  // trigger this, but "+5% Dark, +10% Feudal" does.
  const s = label.toLowerCase();
  const ages = ['dark','feudal','castle','imperial'];
  let matched = 0;
  for (const age of ages) {
    const idx = s.indexOf(age);
    if (idx === -1) continue;
    const before = s.slice(Math.max(0, idx - 40), idx);
    if (/[+-]?\d+%/.test(before)) matched++;
  }
  return matched >= 2;
}

// Find the percentage value immediately preceding each age keyword (within 40 chars).
function _extractAgeValues(label) {
  const s = label.toLowerCase();
  const AGE_ABBREV = { dark: 'D', feudal: 'F', castle: 'C', imperial: 'I' };
  const order = ['dark','feudal','castle','imperial'];
  const results = [];
  for (const age of order) {
    const idx = s.indexOf(age);
    if (idx === -1) continue;
    const before = s.slice(Math.max(0, idx - 40), idx);
    const matches = before.match(/[+-]?\d+%/g);
    if (matches) results.push({ age, abbrev: AGE_ABBREV[age], value: matches[matches.length - 1] });
  }
  return results;
}

function _parseBonusCard(id, label) {
  const ov = _cardOverrides[String(id)];

  if (ov?.hidden)          return { type: 'hidden' };
  if (ov?.type === 'desc') {
    const lines = ov.lines || label.split(';').map(s => s.trim()).filter(Boolean);
    return _applyCardOverride({ type: 'desc', lines, entityKey: _extractBonusEntity(label) }, ov, label);
  }

  const _makeDesc = lbl => ({
    type:      'desc',
    lines:     lbl.split(';').map(s => s.trim()).filter(Boolean),
    entityKey: _extractBonusEntity(lbl),
  });

  let p;
  if (_isMultiEffect(label)) {
    const clauses = label.split(';').map(s => s.trim()).filter(Boolean);
    const isComplex = clauses.some(c => _isAgeScaled(c));
    if (isComplex && !ov) return _makeDesc(label);

    const effects = clauses.map(clause => ({
      value:     _extractBonusValue(clause),
      entityKey: _extractBonusEntity(clause),
      attrKey:   _extractBonusAttr(clause),
    }));

    if (
      effects.length === 2 &&
      effects[0].value     === effects[1].value &&
      effects[0].attrKey   === effects[1].attrKey &&
      effects[0].entityKey !== effects[1].entityKey
    ) {
      p = {
        type:      'dual',
        value:     effects[0].value,
        attrKey:   effects[0].attrKey,
        entityKey: effects[0].entityKey,
        entity2:   effects[1].entityKey,
      };
    } else {
      p = isComplex ? _makeDesc(label) : { type: 'multi', effects };
    }
  } else if (_isAgeScaled(label)) {
    p = {
      type:      'progression',
      ageValues: _extractAgeValues(label),
      entityKey: _extractBonusEntity(label),
      attrKey:   _extractBonusAttr(label),
    };
  } else {
    p = {
      type:      'value',
      value:     _extractBonusValue(label),
      entityKey: _extractBonusEntity(label),
      attrKey:   _extractBonusAttr(label),
    };
  }

  return _applyCardOverride(p, ov, label);
}

// ── Card inner HTML ───────────────────────────────────────────────────────────
// SVG paths — drop files at these locations:
//   /static/icons/units/{entityKey}.png   — large unit silhouette (top-left)
//   /static/icons/units/{entityKey}_sm.svg — small WHO icon (footer)
//   /static/icons/attrs/{attrKey}.svg      — attribute icon
//   /static/icons/ages/{age}.svg           — age badge (dark/feudal/castle/imperial)

// `extra`: markup appended to the card body (the full text the condensed
// views show).
function _renderBonusCardInner(p, cat, mult, extra = '') {
  const catLabel  = cat.key.charAt(0).toUpperCase() + cat.key.slice(1);
  const err = `onerror="this.style.display='none'"`;

  const multWidget = p.noMultiplier ? '' : `<div class="multiplier">
        <button class="multiplier-circle" data-mult="${mult}" title="Multiplier">
          <span class="multiplier-amount">×${mult}</span>
        </button>
      </div>`;

  const header = `
    <div class="card-header">
      <div>
        <i class="fa-solid ${cat.icon}"></i>
        <span class="bonus-type">${catLabel}</span>
      </div>
      ${multWidget}
    </div>`;

  const whoInfo        = _WHO_ICONS[p.entityKey] || _WHO_ICONS.default;
  const displayAttrKey = p.type === 'multi' ? (p.effects[0]?.attrKey || 'default') : p.attrKey;
  const attrInfo       = _ATTR_ICONS[displayAttrKey] || _ATTR_ICONS.default;
  const displayVal     = p.type === 'progression' ? (p.ageValues[0]?.value || '?')
                       : p.type === 'multi'       ? (p.effects[0]?.value   || '?')
                       : p.value;

  const valueLabel  = _renderTokens(displayVal        || '?');
  const attrLabel   = _renderTokens(p.attrOverride    || attrInfo.label);
  const footerLabel = _renderTokens(p.footerOverride  || whoInfo.label);

  const mainIconSrc = p.iconOverride
    ? `/static/icons/units/${p.iconOverride}`
    : `/static/icons/units/${p.entityKey}.png`;

  const whoCell = `<div class="card-who">
    <span class="card-who-label">${footerLabel}</span>
  </div>`;

  // ── Desc card (icon optional + stacked free-text lines) ─────────────────
  if (p.type === 'desc') {
    const lines   = p.lines || [p.label || ''];
    const hasIcon = p.entityKey && p.entityKey !== 'default';
    const whoInfo = _WHO_ICONS[p.entityKey] || _WHO_ICONS.default;
    const iconSrc = p.iconOverride
      ? `/static/icons/units/${p.iconOverride}`
      : `/static/icons/units/${p.entityKey}.png`;
    const linesHtml = lines.map(l => `<li class="desc-line">${_renderTokens(l)}</li>`).join('');
    return `${header}
    <div class="card-body">
      ${hasIcon ? `<img class="card-icon" src="${iconSrc}" alt="${whoInfo.label}" ${err}>` : ''}
      <ul class="card-desc-lines">${linesHtml}</ul>
      ${whoCell}
      ${extra}
    </div>`;
  }

  // ── Dual layout (two side-by-side icons) ──────────────────────────────────
  if (p.type === 'dual') {
    const who2Info      = _WHO_ICONS[p.entity2] || _WHO_ICONS.default;
    const dualAttr      = _ATTR_ICONS[p.attrKey] || _ATTR_ICONS.default;
    const dualAttrLabel = _renderTokens(p.attrOverride || dualAttr.label);
    const icon1Src = p.iconOverride  ? `/static/icons/units/${p.iconOverride}`  : `/static/icons/units/${p.entityKey}.png`;
    const icon2Src = p.icon2Override ? `/static/icons/units/${p.icon2Override}` : `/static/icons/units/${p.entity2}.png`;
    const dualWho = p.footerOverride
      ? `<div class="card-who"><span class="card-who-label">${footerLabel}</span></div>`
      : `<div class="card-who">
          <span class="card-who-label">${whoInfo.label}</span>
          <span class="card-who-sep">+</span>
          <span class="card-who-label">${who2Info.label}</span>
        </div>`;
    return `${header}
    <div class="card-body">
      <div class="card-icon-row">
        <img class="card-icon" src="${icon1Src}" alt="${whoInfo.label}" ${err}>
        <img class="card-icon" src="${icon2Src}" alt="${who2Info.label}" ${err}>
      </div>
      <div class="card-heading">${valueLabel}</div>
      <div class="card-stat">${dualAttrLabel}</div>
      ${dualWho}
      ${extra}
    </div>`;
  }

  // ── Progression layout ────────────────────────────────────────────────────
  if (p.type === 'progression' && p.ageValues?.length) {
    const ROMAN    = { dark: 'I', feudal: 'II', castle: 'III', imperial: 'IV' };
    const leadText = _renderTokens(p.leadOverride || `${whoInfo.label} ${attrInfo.label.toLowerCase()}:`);
    const ageItems = p.ageValues.map(av => `
        <div class="age">
          <div class="bc-age-badge bc-age-${av.age}">
            <span class="bc-age-roman">${ROMAN[av.age] || ''}</span>
          </div>
          <div class="bc-age-text">${av.value}</div>
        </div>`).join('');
    let progIconHtml;
    if (p.entity2) {
      const who2Info  = _WHO_ICONS[p.entity2] || _WHO_ICONS.default;
      const icon2Src  = p.icon2Override ? `/static/icons/units/${p.icon2Override}` : `/static/icons/units/${p.entity2}.png`;
      progIconHtml = `<div class="card-icon-row">
        <img class="card-icon" src="${mainIconSrc}" alt="${whoInfo.label}" ${err}>
        <img class="card-icon" src="${icon2Src}" alt="${who2Info.label}" ${err}>
      </div>`;
    } else {
      progIconHtml = `<img class="card-icon" src="${mainIconSrc}" alt="${whoInfo.label}" ${err}>`;
    }
    return `${header}
    <div class="card-body">
      ${progIconHtml}
      <div class="card-heading">${attrLabel}</div>
      <div class="card-prog-label">${leadText}</div>
      <div class="age-bonus-table">${ageItems}</div>
      ${whoCell}
      ${extra}
    </div>`;
  }

  // ── Value / Multi layout ──────────────────────────────────────────────────
  return `${header}
    <div class="card-body">
      <img class="card-icon" src="${mainIconSrc}" alt="${whoInfo.label}" ${err}>
      <div class="card-heading">${valueLabel}</div>
      <div class="card-stat">${attrLabel}</div>
      ${whoCell}
      ${extra}
    </div>`;
}

// Shared event wiring: card click toggle + multiplier cycle button
function _wireBonusGridEvents(grid, toggleFn, getDraftEntry) {
  grid.querySelectorAll(".bonus-card").forEach(el => {
    el.addEventListener("click", e => {
      if (e.target.closest(".multiplier-circle")) return;
      toggleFn(parseInt(el.dataset.bonusId, 10));
    });
    el.querySelector(".multiplier-circle")?.addEventListener("click", e => {
      e.stopPropagation();
      const b = getDraftEntry(parseInt(el.dataset.bonusId, 10));
      if (!b) return; // only cycle when selected
      const next = (b.multiplier || 1) >= 10 ? 1 : (b.multiplier || 1) + 1;
      b.multiplier = next;
      e.currentTarget.dataset.mult = next;
      e.currentTarget.querySelector(".multiplier-amount").textContent = "×" + next;
      saveDraft();
    });
  });
}

let _bonusCatalog      = [];   // [{id, label}]
let _teamCatalog       = [];
let _retiredCards      = { civ: {}, team: {} };  // {id: {label, successor}}, not offered
let _utOverrides      = { castle: {}, imperial: {} };
let _utCards           = { castle: {}, imperial: {} };  // {tier: {id: {icon, category}}}
let _bonusCardNodes    = new Map();  // id → DOM element
let _teamCardNodes     = new Map();  // id → DOM element
let _bonusCatFilter    = new Set();  // active category keys; empty = all
let _teamCatFilter     = new Set();
let _cutCatFilter      = new Set();  // castle UT category filter
let _iutCatFilter      = new Set();  // imperial UT category filter
let _voiceOptions      = [];   // [{value, label}] stored from meta for review lookup
let _castleUtCatalog   = [];   // [{id, label}] — UT slot IDs for castle UT effects
let _imperialUtCatalog = [];   // [{id, label}] — UT slot IDs for imperial UT effects
let _cardOverrides     = {};   // {id: override} from bonus_cards.json

// ── Resource / inline-icon token renderer ────────────────────────────────────
const _TOKEN_ICONS = {
  food:         '/static/icons/resources/food.png',
  wood:         '/static/icons/resources/wood.png',
  gold:         '/static/icons/resources/gold.png',
  stone:        '/static/icons/resources/stone.png',
  relic:        '/static/icons/resources/relic.png',
  heart:        '/static/icons/properties/heart.png',
  heartplus:    '/static/icons/properties/heartplus.png',
  plus:         '/static/icons/properties/plus.png',
  reload:       '/static/icons/properties/reload_time.png',
  workrate:     '/static/icons/properties/work_rate.png',
  armor:        '/static/icons/properties/armor.png',
  pierce_armor: '/static/icons/properties/pierce_armor.png',
  attack:       '/static/icons/properties/attack.png',
  pierce_attack:'/static/icons/properties/pierce_attack.png',
  speed:        '/static/icons/properties/speed.png',
  blast_radius: '/static/icons/properties/blast_radius.png',
  range:        '/static/icons/properties/range.png'
};
function _renderTokens(str) {
  if (!str) return str;
  return str.replace(/\[(\w+)\]/g, (_, tok) => {
    const src = _TOKEN_ICONS[tok];
    return src
      ? `<img class="resource-icon icon-${tok}" src="${src}" alt="${tok}">`
      : `[${tok}]`;
  });
}

// Apply bonus_cards.json override fields onto a parsed card object.
function _applyCardOverride(p, ov, label) {
  if (!ov) return p;
  if (ov.type)    p.type      = ov.type;
  if (ov.entity)  p.entityKey = ov.entity;
  if (ov.entity2) p.entity2   = ov.entity2;
  // Auto-promote: if entity2 is set and type hasn't been explicitly locked, use dual layout
  if (p.entity2 && p.type === 'value') p.type = 'dual';
  if (ov.heading !== undefined) p.value = ov.heading;
  if (ov.stat)        p.attrOverride   = ov.stat;
  if (ov.description) p.footerOverride = ov.description;
  if (ov.prog_label)  p.leadOverride   = ov.prog_label;
  if (ov.icon)    p.iconOverride   = ov.icon;
  if (ov.icon2)   p.icon2Override  = ov.icon2;
  if (ov.lines)   p.lines          = ov.lines;
  if (ov.multiplier === false) p.noMultiplier = true;
  if (ov.chronicles)  p.chronicles     = true;
  // For progression: use explicit ages if provided, otherwise (re)extract from label
  if (p.type === 'progression') {
    p.ageValues = ov.ages || p.ageValues || _extractAgeValues(label);
  }
  return p;
}

async function loadBonusCatalog() {
  if (_bonusCatalog.length) return;
  try {
    const [catalogRes, cardsRes, teamCardsRes] = await Promise.all([
      fetch("/api/builder/bonuses/catalog"),
      fetch("/static/data/bonus_cards.json"),
      fetch("/static/data/team_bonus_cards.json"),
    ]);
    const data = await catalogRes.json();
    _bonusCatalog = data.civ;
    _teamCatalog  = data.team;
    _retiredCards = data.retired || { civ: {}, team: {} };
    _cardOverrides = {
      ...await cardsRes.json(),
      ...await teamCardsRes.json(),
    };
  } catch (e) {
    console.warn("Could not load bonus catalog:", e);
  }
}

// One load, shared: callers that arrive while it is in flight wait on it
// rather than each fetching and pushing another copy of the catalog.
let _utCatalogLoad = null;
function loadUTCatalog() {
  return _utCatalogLoad ||= _loadUTCatalog();
}

async function _loadUTCatalog() {
  try {
    const [catalogRes, overridesRes, cardsRes] = await Promise.all([
      fetch("/api/builder/ut/catalog"),
      fetch("/static/data/ut_overrides.json"),
      fetch("/static/data/ut_cards.json"),
    ]);
    const d = await catalogRes.json();
    _castleUtCatalog.push(...d.castle);
    _imperialUtCatalog.push(...d.imperial);
    const ov = await overridesRes.json();
    _utOverrides = { castle: ov.castle || {}, imperial: ov.imperial || {} };
    const cards = await cardsRes.json();
    _utCards = { castle: cards.castle || {}, imperial: cards.imperial || {} };
  } catch (e) {
    console.warn("Could not load UT catalog:", e);
    _utCatalogLoad = null;                 // let a later call try again
  }
}


// ── Where a card comes from (#95) ───────────────────────────────────────────
// /api/builder/card-sources: the civ each vanilla bonus, team bonus and unique
// tech is taken from, read from the player's game (app._card_sources).  A card
// from one civ wears its emblem bottom-left (the Chronicles helmet keeps
// bottom-right), says so in its tooltip, and answers the Civilization filter.
let _cardSources = null;
async function loadCardSources() {
  if (_cardSources) return _cardSources;
  try {
    _cardSources = await (await fetch("/api/builder/card-sources")).json();
  } catch (e) {
    _cardSources = { civs: {}, civ: {}, team: {}, castle: {}, imperial: {} };
  }
  return _cardSources;
}

// kind: "civ", "team", "castle" or "imperial".  A card can come from more
// than one civ (Caravanserai: the Hindustanis and the Persians).
// {slot: "2 31" (data-src-civ), civs: [{name, emblem}], name: "Hindustanis and Persians"} or null.
function _cardSource(kind, id) {
  const civs = (_cardSources?.[kind]?.[String(id)] || [])
    .map(s => ({ slot: String(s), ..._cardSources.civs[String(s)] })).filter(c => c.name);
  if (!civs.length) return null;
  const names = civs.map(c => c.name);
  return { slot: civs.map(c => c.slot).join(' '), civs,
           name: names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names.at(-1)}` : names[0] };
}

function _srcMatches(slots, civs) {
  return !!slots && slots.split(' ').some(s => civs.has(s));
}

function _civBadge(src) {
  return src
    ? `<span class="civ-badge">${src.civs.map(c => `<img src="/api/civ-emblem/${c.emblem}" alt="${_esc(c.name)}" loading="lazy" onerror="this.remove()">`).join('')}</span>`
    : '';
}

// What the condensed views show in place of the card face: the full text the
// tooltip has (which those views turn off), and the source civ — its emblem
// inline there, since the corner badges sit out those views.
function _cardSourceLine(src) {
  return src
    ? `<span class="card-fulltext-src">${src.civs.map(c => `<img src="/api/civ-emblem/${c.emblem}" alt="" loading="lazy" onerror="this.remove()">`).join('')}${_esc(src.name)}</span>`
    : '';
}

function _cardFullText(text, src) {
  return `<div class="card-fulltext">${_renderTokens(_esc(text))}${_cardSourceLine(src)}</div>`;
}

// Cards ported from the Chronicles civs carry a small helmet badge.  Both card
// renderers (the bulk grid and _makeBonusCardEl) must call this.  Its
// explanation is in the card's tooltip (_bonusTipAttrs), not a title.
function _chroniclesBadge(p) {
  return p.chronicles
    ? `<img class="chronicles-badge" src="/static/gladiator-helmet.png" alt="Chronicles">`
    : '';
}

// The hover tooltip (tooltip.js) for a vanilla bonus card: the category as
// its heading, the full bonus text below — the card face has room for only a
// shortened version.  Replaces the card's old `title`.
function _bonusTipLines(c, p, src) {
  return [c.label,
          ...(src ? [`From the ${src.name}.`] : []),
          ...(p.chronicles ? ["From the Chronicles civilizations."] : [])];
}

function _bonusTipAttrs(c, cat, p, team, src) {
  const catLabel = cat.key.charAt(0).toUpperCase() + cat.key.slice(1);
  return `data-tip-title="${_esc(`${catLabel} · ${team ? "Team bonus" : "Civilization bonus"}`)}" data-tip="${_esc(_bonusTipLines(c, p, src).join("\n"))}"`
       + (src ? ` data-src-civ="${src.slot}"` : '');
}

function _makeBonusCardEl(c, mult, isSelected, toggleFn, getDraftEntry, prefix = '') {
  const idStr = prefix + c.id;  // e.g. '' + 5 = '5', or 'T' + 5 = 'T5'
  const cat = _classifyBonus(idStr, c.label);
  const p   = _parseBonusCard(idStr, c.label);
  if (p.type === 'hidden') return null;
  const typeClass = p.type !== 'value' ? ` ${p.type}-bonus` : '';
  const el = document.createElement('div');
  el.className       = `bonus-card${isSelected ? ' selected' : ''}${typeClass}`;
  el.dataset.bonusId = idStr;
  el.dataset.cat     = cat.key;
  el.style.cssText   = `--cat-color:var(--cat-${cat.key});`;
  el.dataset.tipTitle = `${cat.key.charAt(0).toUpperCase() + cat.key.slice(1)} · ${prefix === 'T' ? "Team bonus" : "Civilization bonus"}`;
  const src = _cardSource(prefix === 'T' ? 'team' : 'civ', c.id);
  el.dataset.tip      = _bonusTipLines(c, p, src).join("\n");
  if (src) el.dataset.srcCiv = src.slot;
  el.innerHTML       = `${_renderBonusCardInner(p, cat, mult, _cardFullText(c.label, src))}${_chroniclesBadge(p)}${_civBadge(src)}<div class="card-shadow"></div><div class="top-corners"></div><div class="bottom-corners"></div>`;
  // Use c.id directly in closures — no need to parse data-bonus-id
  el.addEventListener('click', e => {
    if (e.target.closest('.multiplier-circle')) return;
    toggleFn(c.id);
  });
  el.querySelector('.multiplier-circle')?.addEventListener('click', e => {
    e.stopPropagation();
    const b = getDraftEntry(c.id);
    if (!b) return;
    const next = (b.multiplier || 1) >= 10 ? 1 : (b.multiplier || 1) + 1;
    b.multiplier = next;
    e.currentTarget.dataset.mult = next;
    e.currentTarget.querySelector('.multiplier-amount').textContent = '×' + next;
    saveDraft();
  });
  return el;
}

const _rootStyle = getComputedStyle(document.documentElement);

// The Previous/Next bar is position: sticky at the bottom.  It is stuck while
// the spot it would otherwise occupy (the sentinel right after it) is below
// the window, and .is-sticky lets the CSS style that state.  An observer
// rather than a scroll listener: it also catches a step change that makes the
// page shorter or longer without any scrolling.
function _watchStickyNav() {
  const nav = document.querySelector('.bottom-nav');
  const sentinel = document.querySelector('.bottom-nav-sentinel');
  if (!nav || !sentinel || !('IntersectionObserver' in window)) return;
  new IntersectionObserver(([e]) => {
    const below = e.boundingClientRect.top > (e.rootBounds ? e.rootBounds.bottom : window.innerHeight);
    nav.classList.toggle('is-sticky', !e.isIntersecting && below);
  }).observe(sentinel);
}

// searchId: the page's search box.  When given, a "Clear filters" button
// follows the pills and resets both (the civ and team bonus pages).
// The Civilization filter's ticked civ slots, per category filter (one per
// list), so _cardVisible and the UT grid find it from what they already hold.
const _civFilters = new WeakMap();
function _civFilterFor(catFilter) {
  if (!_civFilters.has(catFilter)) _civFilters.set(catFilter, new Set());
  return _civFilters.get(catFilter);
}

// The Civilization chip: a checklist of the civs this list's cards come from
// (kinds: which _cardSources tables), with a search box and Clear.  Ticked
// civs combine as "any of these".
function _civFilterPill(kinds, civs, filterFn) {
  const wrap = document.createElement('div');
  wrap.className = 'civ-filter';
  const pill = document.createElement('button');
  pill.type = 'button';
  pill.className = 'cat-pill civ-filter-pill';
  pill.setAttribute('aria-haspopup', 'true');
  pill.setAttribute('aria-expanded', 'false');
  const label = () => {
    pill.innerHTML = `<i class="fa-solid fa-flag"></i> Civilization${civs.size ? ` (${civs.size})` : ''} <i class="fa-solid fa-caret-down"></i>`;
    pill.classList.toggle('active', civs.size > 0);
  };
  label();
  const menu = document.createElement('div');
  menu.className = 'civ-filter-menu';
  menu.hidden = true;
  wrap.append(pill, menu);

  const build = () => {
    const slots = new Set(kinds.flatMap(k => Object.values(_cardSources?.[k] || {}).flat().map(String)));
    const list = [...slots].map(s => ({ slot: s, ...(_cardSources.civs[s] || {}) }))
      .filter(c => c.name).sort((a, b) => a.name.localeCompare(b.name));
    menu.innerHTML = `<input type="search" class="form-control form-control-sm civ-filter-search" placeholder="Find a civilization…" aria-label="Find a civilization">
      <div class="civ-filter-list">${list.map(c => `
        <label class="civ-filter-item" data-name="${_esc(c.name.toLowerCase())}">
          <input type="checkbox" value="${c.slot}"${civs.has(c.slot) ? ' checked' : ''}>
          <img src="/api/civ-emblem/${c.emblem}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">
          <span>${_esc(c.name)}</span>
        </label>`).join('') || '<div class="text-muted small p-2">No civilizations found.</div>'}</div>
      <button type="button" class="btn btn-sm btn-link civ-filter-clear">Clear</button>`;
    menu.querySelector('.civ-filter-search').addEventListener('input', e => {
      const q = e.target.value.trim().toLowerCase();
      menu.querySelectorAll('.civ-filter-item').forEach(it => { it.hidden = !!q && !it.dataset.name.includes(q); });
    });
    menu.querySelectorAll('input[type=checkbox]').forEach(cb => cb.addEventListener('change', () => {
      if (cb.checked) civs.add(cb.value); else civs.delete(cb.value);
      label();
      filterFn();
    }));
    menu.querySelector('.civ-filter-clear').addEventListener('click', () => {
      civs.clear();
      menu.querySelectorAll('input[type=checkbox]').forEach(cb => { cb.checked = false; });
      label();
      filterFn();
    });
  };
  const close = () => {
    menu.hidden = true;
    pill.setAttribute('aria-expanded', 'false');
    document.removeEventListener('mousedown', outside, true);
    document.removeEventListener('keydown', onKey);
  };
  const outside = e => { if (!wrap.contains(e.target)) close(); };
  const onKey = e => { if (e.key === 'Escape') { close(); pill.focus(); } };
  pill.addEventListener('click', async () => {
    if (!menu.hidden) return close();
    await loadCardSources();
    build();
    menu.hidden = false;
    pill.setAttribute('aria-expanded', 'true');
    document.addEventListener('mousedown', outside, true);
    document.addEventListener('keydown', onKey);
    menu.querySelector('.civ-filter-search').focus();
  });
  wrap.refresh = label;
  return wrap;
}

// civKinds: the _cardSources tables this list's cards come from — adds the
// Civilization chip.  Every bar ends with the card view switch (card_views.js).
function _renderCatPills(containerId, filterSet, filterFn, categories = _BONUS_CATEGORIES, searchId = null, civKinds = null) {
  const container = document.getElementById(containerId);
  if (!container) return;
  container.innerHTML = '';
  for (const cat of categories) {
    const pill = document.createElement('button');
    pill.className = 'cat-pill';
    // Resolve to actual hex so relative color syntax (hsl(from ...)) works in CSS
    const resolvedColor = _rootStyle.getPropertyValue(`--cat-${cat.key}`).trim()
                       || `var(--cat-${cat.key})`;
    pill.style.setProperty('--pill-bg', resolvedColor);
    pill.dataset.cat = cat.key;
    pill.innerHTML = `<i class="fa-solid ${cat.icon}"></i> ${cat.key.charAt(0).toUpperCase() + cat.key.slice(1)}`;
    pill.addEventListener('click', () => {
      if (filterSet.has(cat.key)) {
        filterSet.delete(cat.key);
        pill.classList.remove('active');
      } else {
        filterSet.add(cat.key);
        pill.classList.add('active');
      }
      filterFn();
    });
    container.appendChild(pill);
  }
  const civPill = civKinds ? _civFilterPill(civKinds, _civFilterFor(filterSet), filterFn) : null;
  if (civPill) container.appendChild(civPill);
  if (searchId || civPill) {
    const clear = document.createElement('button');
    clear.type = 'button';
    clear.className = 'cat-pill-clear';
    clear.innerHTML = '<i class="fa-solid fa-xmark"></i> Clear filters';
    clear.addEventListener('click', () => {
      filterSet.clear();
      _civFilterFor(filterSet).clear();
      container.querySelectorAll('.cat-pill.active').forEach(p => p.classList.remove('active'));
      civPill?.refresh();
      const search = searchId && document.getElementById(searchId);
      if (search) search.value = '';
      filterFn();
    });
    container.appendChild(clear);
  }
  if (window.efCardViewSwitch) container.appendChild(efCardViewSwitch());
}

function _updateBonusDivider(selSection, divider) {
  if (!divider || !selSection) return;
  const hasVisible = Array.from(selSection.children).some(el => el.style.display !== 'none');
  divider.style.display = hasVisible ? '' : 'none';
}

// Build the HTML string for all cards in a catalog, split by selected/available.
// idPrefix is '' for civ bonuses, 'T' for team bonuses (namespaces data-bonus-id).
function _buildGridHtml(catalog, selIds, bonuses, q, idPrefix) {
  let selHtml = '', availHtml = '', anyVisible = false;
  const all = [
    ...catalog.filter(c => selIds.has(c.id)),
    ...catalog.filter(c => !selIds.has(c.id)),
  ];
  for (const c of all) {
    const idStr  = idPrefix + c.id;
    const cat    = _classifyBonus(idStr, c.label);
    const p      = _parseBonusCard(idStr, c.label);
    if (p.type === 'hidden') continue;
    const b         = bonuses.find(b => b.id === c.id);
    const sel       = selIds.has(c.id);
    const mult      = b ? b.multiplier : 1;
    const visible   = !q || c.label.toLowerCase().includes(q);
    if (visible) anyVisible = true;
    const typeClass = p.type !== 'value' ? ` ${p.type}-bonus` : '';
    const styleAttr = `--cat-color:var(--cat-${cat.key})${visible ? '' : ';display:none'}`;
    const src = _cardSource(idPrefix === 'T' ? 'team' : 'civ', c.id);
    const html = `<div class="bonus-card${sel ? ' selected' : ''}${typeClass}" data-bonus-id="${idStr}" data-cat="${cat.key}" style="${styleAttr}" ${_bonusTipAttrs(c, cat, p, idPrefix === 'T', src)}>${_renderBonusCardInner(p, cat, mult, _cardFullText(c.label, src))}${_chroniclesBadge(p)}${_civBadge(src)}<div class="card-shadow"></div><div class="top-corners"></div><div class="bottom-corners"></div></div>`;
    if (sel) selHtml += html;
    else availHtml += html;
  }
  return { selHtml, availHtml, anyVisible };
}

// Wire click and multiplier events on already-created .bonus-card DOM nodes.
// parseId converts data-bonus-id string back to the integer used by toggleFn/getDraftEntry.
function _wireGridEvents(container, nodeMap, toggleFn, getDraftEntry, parseId) {
  container.querySelectorAll('.bonus-card').forEach(el => {
    const id = parseId(el.dataset.bonusId);
    nodeMap.set(id, el);
    el.addEventListener('click', e => {
      if (e.target.closest('.multiplier-circle')) return;
      toggleFn(id);
    });
    el.querySelector('.multiplier-circle')?.addEventListener('click', e => {
      e.stopPropagation();
      const b = getDraftEntry(id);
      if (!b) return;
      const next = (b.multiplier || 1) >= 10 ? 1 : (b.multiplier || 1) + 1;
      b.multiplier = next;
      e.currentTarget.dataset.mult = next;
      e.currentTarget.querySelector('.multiplier-amount').textContent = '×' + next;
      saveDraft();
    });
  });
}

// Cards an older civ still carries that the picker no longer offers (issue
// #78): withdrawn, superseded, or inert on this DAT.  The grid is drawn from
// the catalog, so without this they were invisible but stayed in the file.
// Superseded ones still build, so nothing is removed until the player says so.
function _renderRetiredNotice(grid, key, catalog, isDerived, rerender) {
  if (!catalog.length) return;           // catalog failed to load: everything would look retired
  // Not offered, or offered but hidden by its card override (the server lists both).
  const known = key === 'bonuses' ? _retiredCards.civ : _retiredCards.team;
  const offered = new Set(catalog.map(c => c.id));
  const retired = (draft[key] || []).filter(b =>
    !isDerived(b.id) && (!offered.has(b.id) || String(b.id) in known));
  if (!retired.length) return;
  const remove = ids => {
    draft[key] = (draft[key] || []).filter(b => !ids.includes(b.id));
    saveDraft();
    rerender();
  };
  const box = document.createElement('div');
  box.className = 'alert alert-warning py-2 small mb-3 retired-cards';
  box.innerHTML = `<div class="mb-1"><i class="fa-solid fa-box-archive"></i>
    This civ carries ${retired.length === 1 ? 'a card' : `${retired.length} cards`}
    Empire Forge no longer offers. Click one to remove it.
    <button type="button" class="btn btn-sm btn-link p-0 ms-1 align-baseline retired-all">Remove all</button></div>`;
  for (const b of retired) {
    const r = known[String(b.id)] || {};
    const chip = document.createElement('button');
    chip.type = 'button';
    chip.className = 'btn btn-sm btn-outline-secondary me-1 mb-1';
    chip.innerHTML = `${_esc(r.label || `Bonus #${b.id}`)} <i class="fa-solid fa-xmark"></i>`;
    chip.title = r.successor === 'the tech tree' ? 'Now chosen in the tech tree'
               : r.successor ? `Replaced by: ${r.successor}` : 'No longer offered';
    chip.addEventListener('click', () => remove([b.id]));
    box.appendChild(chip);
  }
  box.querySelector('.retired-all').addEventListener('click', () => remove(retired.map(b => b.id)));
  grid.prepend(box);
}

function _buildGridSkeleton(grid) {
  grid.innerHTML = '';
  const selSection   = document.createElement('div');
  selSection.className = 'bonus-section bonus-section-selected';
  const divider = document.createElement('div');
  divider.className = 'bonus-section-divider';
  divider.textContent = 'Available';
  const availSection = document.createElement('div');
  availSection.className = 'bonus-section bonus-section-available';
  const emptyMsg = document.createElement('div');
  emptyMsg.className = 'bonus-empty-state text-muted small fst-italic';
  emptyMsg.textContent = 'No bonuses match your search.';
  emptyMsg.style.display = 'none';
  grid.append(selSection, divider, availSection, emptyMsg);
  return { selSection, divider, availSection, emptyMsg };
}

function renderBonusGrid() {
  const grid = document.getElementById("bonus-grid");
  if (!grid) return;

  const bonuses = draft.bonuses || [];
  const selIds  = new Set(bonuses.map(b => b.id));
  const q       = (document.getElementById("bonus-search")?.value || "").toLowerCase();

  _bonusCardNodes.clear();
  const { selSection, divider, availSection, emptyMsg } = _buildGridSkeleton(grid);

  const { selHtml, availHtml, anyVisible } = _buildGridHtml(_bonusCatalog, selIds, bonuses, q, '');
  selSection.innerHTML   = selHtml;
  availSection.innerHTML = availHtml;

  _wireGridEvents(grid, _bonusCardNodes, toggleCivBonus,
    id => (draft.bonuses || []).find(b => b.id === id),
    idStr => parseInt(idStr, 10));
  _renderRetiredNotice(grid, 'bonuses', _bonusCatalog, _isUnlockBonus, renderBonusGrid);

  emptyMsg.style.display = anyVisible ? 'none' : '';
  _updateBonusDivider(selSection, divider);
  _updateBonusCountBadge();
}

function _cardVisible(el, id, catalog, q, catFilter) {
  const c = catalog.find(c => c.id === id);
  const textMatch = !q || (c && c.label.toLowerCase().includes(q));
  const catMatch  = catFilter.size === 0 || catFilter.has(el.dataset.cat);
  const civs      = _civFilterFor(catFilter);
  return textMatch && catMatch && (civs.size === 0 || _srcMatches(el.dataset.srcCiv, civs));
}

function _filterBonusGrid(q) {
  const grid = document.getElementById("bonus-grid");
  if (!grid) return;
  const selSection = grid.querySelector('.bonus-section-selected');
  const divider    = grid.querySelector('.bonus-section-divider');
  const emptyMsg   = grid.querySelector('.bonus-empty-state');
  if (!selSection) { renderBonusGrid(); return; }
  let anyVisible = false;
  _bonusCardNodes.forEach((el, id) => {
    const visible = _cardVisible(el, id, _bonusCatalog, q, _bonusCatFilter);
    el.style.display = visible ? '' : 'none';
    if (visible) anyVisible = true;
  });
  if (emptyMsg) emptyMsg.style.display = anyVisible ? 'none' : '';
  _updateBonusDivider(selSection, divider);
}

function _updateBonusCountBadge() {
  const badge = document.getElementById("bonus-count-badge");
  if (!badge) return;
  const n = (draft.bonuses || []).length;
  badge.textContent = n > 0 ? `${n} selected` : '';
  badge.style.background = n > 0
    ? 'oklch(from var(--accent-2) l c h / 0.18)'
    : 'oklch(from var(--body-bg) calc(l + 0.2) c h)';
  badge.style.color = n > 0 ? 'var(--accent-2)' : 'var(--body-text)';
}

// ── Custom bonuses (picked from the library) ─────────────────────────────────
// Cards are made on /builder/custom-bonuses; here the civ picks them.  The civ
// stores a COPY of each card (same id), so a shared civ file builds anywhere.
// That leaves two states worth surfacing: the library card changed after the
// civ copied it, and the civ carries a card this library has never seen (it
// came in with someone else's civ).
//
// A card has three homes: the civ's own bonuses (step 3), its team bonus (step
// 4, #54) and a Build Custom unique tech (steps 6/7, #75).  The last two refuse
// some cards (cbTeamProblem / cbUtProblem — the build enforces the same); those
// show greyed out with the reason, and can still be unticked if a civ has one.
let _cbLibrary = [];

const CB_HOMES = {
  civ: {
    listId: "cb-pick-list",
    read:  () => draft.custom_bonuses || [],
    write: a => { draft.custom_bonuses = a; },
    problem: () => "",
  },
  team: {
    listId: "cb-team-pick-list",
    read:  () => draft.custom_team_bonuses || [],
    write: a => { draft.custom_team_bonuses = a; },
    problem: c => cbTeamProblem(c),
  },
  castle: {
    listId: "cut-cb-pick-list",
    read:  () => draft.castle_ut?.custom_bonuses || [],
    write: a => _utChange(6, ut => { ut.custom_bonuses = a; }),
    problem: c => cbUtProblem(c),
    full:  () => _utUsed(draft.castle_ut) >= MAX_UT_EFFECTS,
  },
  imperial: {
    listId: "iut-cb-pick-list",
    read:  () => draft.imperial_ut?.custom_bonuses || [],
    write: a => _utChange(7, ut => { ut.custom_bonuses = a; }),
    problem: c => cbUtProblem(c),
    full:  () => _utUsed(draft.imperial_ut) >= MAX_UT_EFFECTS,
  },
};

async function renderCustomBonusPicker(reload = true) {
  await cbLoadCatalog();
  if (reload) _cbLibrary = await cbLoadLibrary();
  _renderAllCardHomes();
}

function _renderAllCardHomes() {
  for (const key of Object.keys(CB_HOMES)) _renderCardHome(key);
}

// One card, one home: a bonus picked in one place can't be picked in another
// (the team bonus also applies to us, so a civ + team bonus would fire twice).
// Elsewhere it shows greyed with where it is and a "Move here" button.  The
// build enforces the same rule (civ_appender.card_homes), in this order.
const CB_HOME_ORDER  = ["civ", "team", "castle", "imperial"];
const CB_HOME_LABELS = { civ: "civ bonuses", team: "team bonus", castle: "Castle UT", imperial: "Imperial UT" };

// Same card: library id, or content for a card with none (civ_appender's card_key).
function _cbSameCopy(a, b) {
  return a.id || b.id ? a.id === b.id : cbSameCard(a, b);
}

// The other home holding this card, earliest first, or null.
function _cbHomeOf(card, exceptKey) {
  return CB_HOME_ORDER.find(k => k !== exceptKey && CB_HOMES[k].read().some(p => _cbSameCopy(p, card))) || null;
}

function _renderCardHome(key) {
  const home = CB_HOMES[key];
  const list = document.getElementById(home.listId);
  if (!list) return;
  const picked = home.read();
  const libIds = new Set(_cbLibrary.map(c => c.id));

  // Each library bonus is drawn as a bonus card (cbCardHtml).  A refused card
  // says why, and so does every unticked card once the home is full; ticked
  // cards stay clickable either way, so they can always be removed.
  const full = () => home.full?.();
  const cardHtml = (card, state) => {
    const sel = state !== "available";
    const elsewhere = _cbHomeOf(card, key);
    const refused = home.problem(card);
    let why = "", move = false;
    if (!sel) {
      if (refused) {
        // Unable to move: it can't go here at all.
        why = elsewhere ? `${refused} It stays in your ${CB_HOME_LABELS[elsewhere]}.` : refused;
      } else if (elsewhere) {
        why = full() ? `In use in your ${CB_HOME_LABELS[elsewhere]}. This tech is full — remove one to move it here.`
                     : `In use in your ${CB_HOME_LABELS[elsewhere]}.`;
        move = !full();
      } else if (full()) {
        why = `This tech already holds ${MAX_UT_EFFECTS} techs and custom bonuses — remove one to add this.`;
      }
    } else if (refused) {
      why = refused;
    } else if (elsewhere && CB_HOME_ORDER.indexOf(elsewhere) < CB_HOME_ORDER.indexOf(key)) {
      // A duplicate from before this rule (or a hand-edited file): the build
      // keeps the earlier one, so say which, and let it be unticked here.
      why = `Also in your ${CB_HOME_LABELS[elsewhere]} — only that one is built. Untick one.`;
    }
    const off = !!why && !sel;
    const actions = move
      ? `<div class="cb-card-move"><button type="button" class="btn btn-sm btn-outline-secondary cb-move" data-from="${elsewhere}">Move here</button></div>`
      : {
      stale:   `<button type="button" class="btn btn-sm btn-link cb-refresh" title="Use the library's current version">Library version changed · update</button>`,
      foreign: `<button type="button" class="btn btn-sm btn-link cb-adopt" title="Add it to your library">Save to library</button>`,
    }[state] || "";
    return cbCardHtml(card, {
      selected: sel, off, why: off || (sel && why) ? why : "", actions,
      extraClass: move ? "cb-card--moveable" : "",
      attrs: `data-id="${cbEsc(card.id || "")}" role="button" tabindex="${off ? -1 : 0}" aria-pressed="${sel}"${off ? ' aria-disabled="true"' : ""}`,
    });
  };

  const sel = [], avail = [];
  for (const card of _cbLibrary) {
    const mine = picked.find(p => p.id === card.id);
    if (mine) sel.push(cardHtml(mine, cbSameCard(mine, card) ? "selected" : "stale"));
    else avail.push(cardHtml(card, "available"));
  }
  for (const card of picked) {
    if (!card.id || !libIds.has(card.id)) sel.push(cardHtml(card, "foreign"));
  }
  // Picks move to the front; _flipCards slides each card from where it was.
  _flipCards(list, () => {
    list.innerHTML = sel.length || avail.length
      ? sel.join("") + avail.join("")
      : `<div class="text-muted small fst-italic">Your library is empty — create a bonus to use it here.</div>`;
  });
  const count = document.getElementById(`${home.listId}-count`);
  if (count) {
    count.textContent = _cbLibrary.length || picked.length
      ? `${picked.length ? `${picked.length} selected` : "none selected"} · ${_cbLibrary.length} in your library`
      : "";
  }

  // A change here can change what the other homes may take, so redraw them all.
  const save = arr => { home.write(arr); saveDraft(); _renderAllCardHomes(); };
  list.querySelectorAll(".cb-card[data-id]").forEach(el => {
    const id = el.dataset.id;
    const toggle = () => {
      const arr = [...home.read()];
      const at = arr.findIndex(p => (p.id || "") === id);
      if (at >= 0) arr.splice(at, 1);
      else {
        const card = _cbLibrary.find(c => c.id === id);
        if (!card || home.problem(card) || home.full?.() || _cbHomeOf(card, key)) return;
        arr.push(JSON.parse(JSON.stringify(card)));
      }
      save(arr);
    };
    el.addEventListener("click", e => { if (!e.target.closest("button")) toggle(); });
    el.addEventListener("keydown", e => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); toggle(); } });
    el.querySelector(".cb-move")?.addEventListener("click", () => {
      // Out of its old home, into this one — one click instead of two steps.
      const card = _cbLibrary.find(c => c.id === id);
      const from = CB_HOMES[el.querySelector(".cb-move").dataset.from];
      if (!card || !from || home.problem(card) || home.full?.()) return;
      from.write(from.read().filter(p => !_cbSameCopy(p, card)));
      save([...home.read(), JSON.parse(JSON.stringify(card))]);
    });
    el.querySelector(".cb-refresh")?.addEventListener("click", () => {
      const arr = [...home.read()];
      arr[arr.findIndex(p => p.id === id)] = JSON.parse(JSON.stringify(_cbLibrary.find(c => c.id === id)));
      save(arr);
    });
    el.querySelector(".cb-adopt")?.addEventListener("click", async () => {
      const arr = [...home.read()];
      const at = arr.findIndex(p => (p.id || "") === id);
      arr[at] = await cbSaveToLibrary(arr[at]);      // may have gained an id
      save(arr);
      renderCustomBonusPicker();                      // the other homes see the new library card
    });
  });
}

// Slide re-drawn cards from their old place to their new one ("FLIP": note
// where each card is, re-draw, then play each moved card back from its old
// spot).  Cards are matched by data-id, so a full innerHTML re-render works.
// Skipped when the section is folded away or the player asks for less motion.
const _REDUCED_MOTION = window.matchMedia?.("(prefers-reduced-motion: reduce)");

function _flipCards(container, redraw) {
  const animate = container.offsetParent !== null && !_REDUCED_MOTION?.matches
    && typeof Element.prototype.animate === "function";
  const before = new Map();
  if (animate) {
    container.querySelectorAll("[data-id]").forEach(el => before.set(el.dataset.id, el.getBoundingClientRect()));
  }
  redraw();
  if (!animate) return;
  container.querySelectorAll("[data-id]").forEach(el => {
    const was = before.get(el.dataset.id);
    if (!was) return;
    const now = el.getBoundingClientRect();
    const dx = was.left - now.left, dy = was.top - now.top;
    if (Math.abs(dx) < 1 && Math.abs(dy) < 1) return;
    el.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "none" }],
               { duration: 250, easing: "cubic-bezier(.2, .7, .3, 1)" });
  });
}

// The custom-bonus sections fold (<details data-fold>).  Open or closed is
// remembered per section on this browser; without storage they just open.
function _wireCardFolds() {
  document.querySelectorAll("details.cb-fold[data-fold]").forEach(d => {
    const key = `ef.cbFold.${d.dataset.fold}`;
    try { if (localStorage.getItem(key) === "closed") d.open = false; } catch (e) { /* storage off */ }
    d.addEventListener("toggle", () => {
      try { localStorage.setItem(key, d.open ? "open" : "closed"); } catch (e) { /* storage off */ }
    });
  });
}

function wireCustomBonusPicker() {
  _wireCardFolds();
  renderCustomBonusPicker();
  // The library is edited in another tab; pick up changes on return.
  window.addEventListener("focus", () => renderCustomBonusPicker());
}

// ── "Unlock ..." bonuses ─────────────────────────────────────────────────────
// These are derived from the tech tree, never stored on their own: a draft whose
// tree contains Bolas Rider has bonus 405, and one that doesn't, doesn't.  That
// makes switching tech-tree templates self-correcting — swapping the Mapuche
// layout for the Muisca one drops 405 and adds 409 with no bookkeeping, because
// there is no independent state to reconcile.  The map is served by
// /api/builder/meta so it can't drift from civ_appender._UNLOCK_UNIT_BONUSES.
let _unlockBonusUnits = {};   // {bonusId: [unitId, ...]}
let _retiredCardIds   = new Set();  // retired_cards.RETIRED
let _cardOnlyUnits    = new Set();  // every unlock card's units, retired or not

// A draft carrying a retired unit card (saved before, Edit Civ, a KM import)
// gets it moved to its home: the unit into the tree, a hero card into the hero
// panel, the Palintonon to a Look.  One server call, so the wizard and the
// build convert the same way.
async function _retireCards() {
  // ...and a draft from before the tree held replacements gets its one-time
  // tree cleanup (retired_cards.TREE_VERSION), once.
  if ((draft.tree_version || 1) >= (window._treeVersion || 3)
      && !(draft.bonuses || []).some(b => _retiredCardIds.has(Number(b.id ?? b[0])))) return;
  try {
    const res = await fetch('/api/builder/retire-cards', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ draft, dat_path: draft.dat_path || null }),
    });
    const out = await res.json();
    if (!res.ok || !out.draft) return;
    Object.assign(draft, out.draft);
    (out.notes || []).forEach(n => console.info('[EF] ' + n));
    saveDraft();
  } catch (e) {
    console.warn('Could not convert retired cards:', e);
  }
}
let _unlockReplaces   = {};   // {bonusId: [unitId, ...]} units the card's unit replaces

function _isUnlockBonus(id) {
  return Object.prototype.hasOwnProperty.call(_unlockBonusUnits, String(id));
}

// Recompute the unlock entries in draft.bonuses from draft.tree.units.
// Returns true if anything changed.
function _deriveUnlockBonuses() {
  const treeUnits = new Set(draft.tree?.units || []);
  const before = (draft.bonuses || []).map(b => b.id).join(",");

  const want = new Set();
  for (const [bid, units] of Object.entries(_unlockBonusUnits)) {
    if (units.some(u => treeUnits.has(u))) want.add(Number(bid));
  }
  draft.bonuses = (draft.bonuses || [])
    .filter(b => !_isUnlockBonus(b.id) || want.has(b.id));
  for (const bid of want) {
    if (!draft.bonuses.some(b => b.id === bid)) {
      draft.bonuses.push({ id: bid, multiplier: 1 });
    }
  }
  return before !== draft.bonuses.map(b => b.id).join(",");
}

// Clicking an Unlock card edits the tree instead of the bonus list — the card
// and the tree node are two doors onto the same fact, so neither is a dead end.
function _toggleUnlockBonus(id) {
  if (!draft.tree) draft.tree = { units: [], buildings: [], techs: [] };
  if (!draft.tree.units) draft.tree.units = [];
  const units = _unlockBonusUnits[String(id)] || [];
  const has   = units.some(u => draft.tree.units.includes(u));

  // A replacement unit (Scythian Horse Archer) takes the replaced line out of
  // the tree while it is picked, and gives it back when it is dropped — the
  // build enforces the same rule, so the tree never shows a unit it won't get.
  const replaced = (_unlockReplaces[String(id)] || []).map(Number);
  if (has) {
    draft.tree.units = draft.tree.units.filter(u => !units.includes(u));
    for (const u of replaced) {
      if (!draft.tree.units.includes(u)) draft.tree.units.push(u);
    }
  } else {
    for (const u of units) {
      if (!draft.tree.units.includes(u)) draft.tree.units.push(u);
    }
    draft.tree.units = draft.tree.units.filter(u => !replaced.includes(u));
  }
  _deriveUnlockBonuses();
  saveDraft();
  updateTreeSummary();
  _moveBonusCard(id, !has);
}

function toggleCivBonus(id) {
  if (_isUnlockBonus(id)) { _toggleUnlockBonus(id); return; }
  if (!draft.bonuses) draft.bonuses = [];
  const idx = draft.bonuses.findIndex(b => b.id === id);
  const isNowSelected = idx === -1;

  if (isNowSelected) {
    // Selecting a unique ship from the exclusive group: deselect the others
    if (_EXCLUSIVE_SHIP_GROUP.has(id)) {
      const evicted = draft.bonuses
        .filter(b => _EXCLUSIVE_SHIP_GROUP.has(b.id) && b.id !== id)
        .map(b => b.id);
      draft.bonuses = draft.bonuses.filter(b => !_EXCLUSIVE_SHIP_GROUP.has(b.id) || b.id === id);
      evicted.forEach(eid => _moveBonusCard(eid, false));
      if (evicted.length) {
        showToast(
          "Only one unique ship (Turtle Ship, Longboat, or Caravel) may be selected — " +
          "your previous selection has been removed. " +
          "You can also add the Thirisadai alongside any of these."
        );
      }
    }
    draft.bonuses.push({ id, multiplier: 1 });
  } else {
    draft.bonuses.splice(idx, 1);
  }
  saveDraft();
  _moveBonusCard(id, isNowSelected);
}

function _moveBonusCard(id, isSelected) {
  const grid = document.getElementById("bonus-grid");
  if (!grid) return;
  const el = _bonusCardNodes.get(id);
  if (!el) { renderBonusGrid(); return; }
  const selSection   = grid.querySelector('.bonus-section-selected');
  const availSection = grid.querySelector('.bonus-section-available');
  const divider      = grid.querySelector('.bonus-section-divider');
  if (!selSection || !availSection) { renderBonusGrid(); return; }

  el.classList.toggle('selected', isSelected);

  if (isSelected) {
    const circle = el.querySelector('.multiplier-circle');
    if (circle) {
      circle.dataset.mult = 1;
      circle.querySelector('.multiplier-amount').textContent = '×1';
    }
    selSection.appendChild(el);
  } else {
    const catalogIdx = _bonusCatalog.findIndex(c => c.id === id);
    const insertBefore = Array.from(availSection.querySelectorAll('.bonus-card')).find(card => {
      return _bonusCatalog.findIndex(c => c.id === parseInt(card.dataset.bonusId, 10)) > catalogIdx;
    });
    availSection.insertBefore(el, insertBefore || null);
  }

  _updateBonusDivider(selSection, divider);
  _updateBonusCountBadge();
}

function renderTeamBonusGrid() {
  const grid = document.getElementById("team-bonus-grid");
  if (!grid) return;

  const tbs    = draft.team_bonuses || [];
  const selIds = new Set(tbs.map(b => b.id));
  const q      = (document.getElementById("team-bonus-search")?.value || "").toLowerCase();

  _teamCardNodes.clear();
  const { selSection, divider, availSection, emptyMsg } = _buildGridSkeleton(grid);

  const { selHtml, availHtml, anyVisible } = _buildGridHtml(_teamCatalog, selIds, tbs, q, 'T');
  selSection.innerHTML   = selHtml;
  availSection.innerHTML = availHtml;

  _wireGridEvents(grid, _teamCardNodes, toggleTeamBonus,
    id => (draft.team_bonuses || []).find(b => b.id === id),
    idStr => parseInt(idStr.replace(/^T/, ''), 10));
  _renderRetiredNotice(grid, 'team_bonuses', _teamCatalog, () => false, renderTeamBonusGrid);

  emptyMsg.style.display = anyVisible ? 'none' : '';
  _updateBonusDivider(selSection, divider);
}

function _filterTeamBonusGrid(q) {
  const grid = document.getElementById("team-bonus-grid");
  if (!grid) return;
  const selSection = grid.querySelector('.bonus-section-selected');
  const divider    = grid.querySelector('.bonus-section-divider');
  const emptyMsg   = grid.querySelector('.bonus-empty-state');
  if (!selSection) { renderTeamBonusGrid(); return; }
  let anyVisible = false;
  _teamCardNodes.forEach((el, id) => {
    const visible = _cardVisible(el, id, _teamCatalog, q, _teamCatFilter);
    el.style.display = visible ? '' : 'none';
    if (visible) anyVisible = true;
  });
  if (emptyMsg) emptyMsg.style.display = anyVisible ? 'none' : '';
  _updateBonusDivider(selSection, divider);
}

function toggleTeamBonus(id) {
  if (!draft.team_bonuses) draft.team_bonuses = [];
  const idx = draft.team_bonuses.findIndex(b => b.id === id);
  const isNowSelected = idx === -1;
  if (isNowSelected) {
    draft.team_bonuses.push({ id, multiplier: 1 });
  } else {
    draft.team_bonuses.splice(idx, 1);
  }
  saveDraft();
  _moveTeamBonusCard(id, isNowSelected);
}

function _moveTeamBonusCard(id, isSelected) {
  const grid = document.getElementById("team-bonus-grid");
  if (!grid) return;
  const el = _teamCardNodes.get(id);
  if (!el) { renderTeamBonusGrid(); return; }
  const selSection   = grid.querySelector('.bonus-section-selected');
  const availSection = grid.querySelector('.bonus-section-available');
  const divider      = grid.querySelector('.bonus-section-divider');
  if (!selSection || !availSection) { renderTeamBonusGrid(); return; }

  el.classList.toggle('selected', isSelected);

  if (isSelected) {
    const circle = el.querySelector('.multiplier-circle');
    if (circle) {
      circle.dataset.mult = 1;
      circle.querySelector('.multiplier-amount').textContent = '×1';
    }
    selSection.appendChild(el);
  } else {
    const catalogIdx = _teamCatalog.findIndex(c => c.id === id);
    const insertBefore = Array.from(availSection.querySelectorAll('.bonus-card')).find(card => {
      const cardId = parseInt(card.dataset.bonusId.replace(/^T/, ''), 10);
      return _teamCatalog.findIndex(c => c.id === cardId) > catalogIdx;
    });
    availSection.insertBefore(el, insertBefore || null);
  }

  _updateBonusDivider(selSection, divider);
}

// ── Unique Technologies (Castle + Imperial) ───────────────────────────────────

// One budget per UT, shared by catalog picks and library cards (_utUsed).
const MAX_UT_EFFECTS = 5;

function _utUsed(ut) {
  return (ut?.effects || []).length + (ut?.custom_bonuses || []).length;
}

// Maps wizard step → { draft key, input prefix }
const UT_STEPS = {
  6: { key: "castle_ut",   prefix: "cut" },
  7: { key: "imperial_ut", prefix: "iut" },
};

// Vanilla tech costs loaded from DAT (keyed by km_idx string)
let _castleUtCosts   = {};
let _imperialUtCosts = {};
let _utCostsLoaded   = false;

async function loadUTCosts() {
  if (_utCostsLoaded) return;
  const datPath = draft.dat_path || "";
  if (!datPath) return;
  try {
    const r = await fetch(`/api/builder/ut/costs?dat_path=${encodeURIComponent(datPath)}`);
    const d = await r.json();
    _castleUtCosts   = d.castle   || {};
    _imperialUtCosts = d.imperial || {};
    _utCostsLoaded   = true;
  } catch (e) {
    console.warn("Could not load UT costs:", e);
  }
}

function _utDraft(step) {
  const { key } = UT_STEPS[step];
  if (!draft[key]) draft[key] = { mode: "vanilla", cost: { food: 0, wood: 0, stone: 0, gold: 0 }, time: 60, effects: [] };
  return draft[key];
}

function _formatCostStr(cost, time) {
  const RES = { food: "F", wood: "W", stone: "S", gold: "G" };
  const parts = Object.entries(cost || {})
    .filter(([, v]) => v > 0)
    .map(([r, v]) => `${v}${RES[r]}`);
  return parts.length
    ? `${parts.join(" ")}${time > 0 ? ` · ${time}s` : ""}`
    : "";
}

function _updateUTCostPreview(step) {
  const { key, prefix } = UT_STEPS[step];
  const ut = draft[key] || {};
  const str = _formatCostStr(ut.cost, ut.time);
  const el  = document.getElementById(`${prefix}-cost-preview`);
  if (el) el.textContent = str ? `Cost: ${str}` : "";
}

// ── UT picks: one grid over both preset pools ─────────────────────────────────
// A UT is a list of presets, {id, tier, multiplier}, plus library cards.  The
// two pools number their techs independently — castle 25 is Nomads, imperial
// 25 is Drill — so a pick is always id AND tier (civ_appender.UT_SLOT_TIER);
// either slot may hold either pool's presets.  One preset and no cards is that
// tech as it is in the game (mode "vanilla"); anything more stacks into one
// (mode "custom"), which is also what lets the build apply library cards
// (civ_appender.get_ut_cards).  The mode is derived, never chosen.

const _utTierFilter = { 6: "all", 7: "all" };     // which pool the grid shows

function _utOwnTier(step)     { return step === 6 ? "castle" : "imperial"; }
function _utCatalogOf(tier)   { return tier === "castle" ? _castleUtCatalog : _imperialUtCatalog; }
function _utPreset(tier, id)  { return _utCatalogOf(tier).find(t => t.id === id); }
function _utCostOf(tier, id)  { return (tier === "castle" ? _castleUtCosts : _imperialUtCosts)[String(id)] || null; }

// Every pick gets its pool; a draft from before the merge has none (its slot's
// own), and may hold a vanilla pick only in vanilla_km_idx.
function _utNormalize(step) {
  const ut = draft[UT_STEPS[step].key];
  if (!ut) return;
  if (!Array.isArray(ut.effects)) ut.effects = [];
  if (!ut.effects.length && ut.vanilla_km_idx != null) ut.effects = [{ id: ut.vanilla_km_idx, multiplier: 1 }];
  const own = _utOwnTier(step);
  for (const e of ut.effects) {
    if (e.tier !== "castle" && e.tier !== "imperial") e.tier = own;
    if (!e.multiplier) e.multiplier = 1;
  }
  delete ut.vanilla_km_idx;
}

// What the picks would fill in: the first pick's name and cost; its own
// description when it stands alone, otherwise every pick's and card's text.
function _utAutoText(ut) {
  const picks = ut.effects || [];
  const cards = ut.custom_bonuses || [];
  const first = picks[0] ? _utPreset(picks[0].tier, picks[0].id) : null;
  const desc = picks.length === 1 && !cards.length
    ? (first?.desc || "")
    : [...picks.map(e => _utPreset(e.tier, e.id)?.desc), ...cards.map(cbCardText)].filter(Boolean).join("; ");
  return { name: first?.name || "", desc, cost: picks[0] ? _utCostOf(picks[0].tier, picks[0].id) : null };
}

function _utSameCost(ut, c) {
  if (!c) return false;
  const cost = ut.cost || {};
  return ["food", "wood", "stone", "gold"].every(r => (cost[r] || 0) === (c.cost[r] || 0)) && (ut.time ?? 60) === c.time;
}

// Change a UT's picks or cards.  Name, description and cost follow the picks
// only while they still hold what the picks last filled in — anything the
// player typed stays.  So no state is stored: "filled in by us" is "equal to
// what the picks before this change would have filled in".
function _utChange(step, mutate) {
  const ut = _utDraft(step);
  _utNormalize(step);
  const before = _utAutoText(ut);
  mutate(ut);
  const after = _utAutoText(ut);
  if (!ut.name || ut.name === before.name) ut.name = after.name;
  if (!ut.description || ut.description === before.desc) ut.description = after.desc;
  const zero = !["food", "wood", "stone", "gold"].some(r => (ut.cost || {})[r] > 0);
  if (after.cost && (zero || _utSameCost(ut, before.cost))) {
    ut.cost = { ...after.cost.cost };
    ut.time = after.cost.time;
  }
  const nCards = (ut.custom_bonuses || []).length;
  ut.mode = ut.effects.length === 1 && !nCards ? "vanilla" : (ut.effects.length || nCards ? "custom" : "vanilla");
  saveDraft();
  _utFillForm(step);
  renderUTGrid(step);
  renderUTGrid(step === 6 ? 7 : 6);       // its picks are greyed out there
  _updateUTCostPreview(step);
  _renderCardHome(step === 6 ? "castle" : "imperial");
}

function _utFillForm(step) {
  const { prefix } = UT_STEPS[step];
  const ut = draft[UT_STEPS[step].key] || {};
  const set = (id, v) => { const el = document.getElementById(id); if (el && el !== document.activeElement) el.value = v; };
  set(`${prefix}-name`, ut.name || "");
  set(`${prefix}-desc`, ut.description || "");
  ["food", "wood", "stone", "gold"].forEach(r => set(`${prefix}-${r}`, (ut.cost || {})[r] ?? 0));
  set(`${prefix}-time`, ut.time ?? 60);
}

// A tech picked in the other unique tech, by that slot's name ("" if not):
// picking it twice would run its effect twice, so each tech goes in one.
function _utTakenBy(step, tier, id) {
  const ut = draft[UT_STEPS[step].key];
  const picked = (ut?.effects || []).some(e => e.id === id && (e.tier || _utOwnTier(step)) === tier)
    || (!ut?.effects?.length && ut?.vanilla_km_idx === id && tier === _utOwnTier(step));
  return picked ? (step === 6 ? "Castle Age unique tech" : "Imperial Age unique tech") : "";
}

function _utToggle(step, tier, id) {
  const { prefix } = UT_STEPS[step];
  const ut = _utDraft(step);
  _utNormalize(step);
  const at = ut.effects.findIndex(e => e.id === id && e.tier === tier);
  if (at < 0 && _utTakenBy(step === 6 ? 7 : 6, tier, id)) return;
  const limit = document.getElementById(`${prefix}-limit`);
  if (at < 0 && _utUsed(ut) >= MAX_UT_EFFECTS) {
    // Inline, not alert(): a browser dialog blocks the page.
    if (limit) {
      limit.textContent = `A unique tech can hold at most ${MAX_UT_EFFECTS} techs and custom bonuses combined — remove one first.`;
      limit.classList.remove("d-none");
    }
    return;
  }
  limit?.classList.add("d-none");
  _utChange(step, u => {
    if (at >= 0) u.effects.splice(at, 1);
    else u.effects.push({ id, tier, multiplier: 1 });
  });
}

// ── UT vanilla grid ───────────────────────────────────────────────────────────

// Singleton floating tooltip for UT cards
let _utTooltipEl = null;
function _getUTTooltip() {
  if (!_utTooltipEl) {
    _utTooltipEl = document.createElement("div");
    _utTooltipEl.id = "ut-card-tooltip";
    document.body.appendChild(_utTooltipEl);
  }
  return _utTooltipEl;
}

function renderUTGrid(step) {
  const { prefix, key } = UT_STEPS[step];
  const grid = document.getElementById(`${prefix}-vanilla-grid`);
  if (!grid) return;
  if (!_castleUtCatalog.length && !_imperialUtCatalog.length) {
    grid.innerHTML = _loaderHtml("Loading…");
    return;
  }

  const own   = _utOwnTier(step);
  const other = own === "castle" ? "imperial" : "castle";
  const q     = (document.getElementById(`${prefix}-vanilla-search`)?.value || "").toLowerCase();
  const catFilter  = own === "castle" ? _cutCatFilter : _iutCatFilter;
  const tierFilter = _utTierFilter[step];
  const picks = (draft[key] || {}).effects || [];
  const otherStep = step === 6 ? 7 : 6;

  const cardHtml = (t, tier, pick, takenBy = "") => {
    const card     = _utCards[tier][String(t.id)] || {};
    const cat      = _UT_CATEGORIES.find(c => c.key === card.category) || _UT_CATEGORIES.at(-1);
    const catLabel = cat.key.charAt(0).toUpperCase() + cat.key.slice(1);
    const iconHtml = card.icon
      ? `<img class="card-icon" src="/static/icons/units/${card.icon}" alt="${catLabel}" onerror="this.style.display='none'">`
      : '';
    const noMult = (_utOverrides[tier] || {})[String(t.id)]?.multiplier === false;
    const mult   = pick?.multiplier || 1;
    const multWidget = (pick && !noMult)
      ? `<div class="multiplier"><button class="multiplier-circle" data-mult="${mult}" title="Multiplier — click to raise"><span class="multiplier-amount">×${mult}</span></button></div>`
      : '';
    // A tech from the other age says so: it takes effect in THIS age.
    // Every card shows its own age's icon, on both steps, so the two pools
    // read the same; the tooltip says what a pick from the other age means.
    const ageName = tier === "castle" ? "Castle" : "Imperial";
    const tierBadge = `<img class="ut-tier-badge" src="/static/icons/units/${tier}_age.png" alt="${ageName} Age tech">`;
    const cost = _utCostOf(tier, t.id);
    const src  = _cardSource(tier, t.id);
    const tip = [
      t.desc,
      cost ? `Research cost: ${_formatCostStr(cost.cost, cost.time)}` : "",   // the tech's, not what it changes
      tier === own ? `${ageName} Age tech.`
                   : `Originally ${tier === "imperial" ? "an" : "a"} ${ageName} Age tech — here it takes effect when this tech is researched.`,
      src ? `From the ${src.name}.` : "",
      takenBy ? `Already in your ${takenBy} — a tech can be picked once.` : "",
    ].filter(Boolean).join("\n");
    return `<div class="bonus-card${pick ? ' selected' : ''}${takenBy ? ' ut-taken' : ''}" data-ut-id="${t.id}" data-ut-tier="${tier}" data-cat="${cat.key}"${src ? ` data-src-civ="${src.slot}"` : ''}
      style="--cat-color:var(--cat-${cat.key})" data-tip-title="${_esc(t.name)}" data-tip="${_esc(tip)}" role="button" tabindex="${takenBy ? -1 : 0}" aria-pressed="${!!pick}"${takenBy ? ' aria-disabled="true"' : ''}>
      <div class="card-header">
        <div><i class="fa-solid ${cat.icon}"></i><span class="bonus-type">${catLabel}</span>${tierBadge}</div>
        ${multWidget}
      </div>
      <div class="card-body">
        ${iconHtml}
        <div class="ut-card-name">${t.name}</div>
        <div class="card-who"><span class="card-who-label">${t.desc}</span></div>
        <div class="card-fulltext"><strong>${_esc(t.name)}</strong> ${_renderTokens(_esc(t.desc))}${_cardSourceLine(src)}</div>
      </div>
      ${_civBadge(src)}
      <div class="card-shadow"></div><div class="top-corners"></div><div class="bottom-corners"></div>
    </div>`;
  };

  // Picks first, in pick order and regardless of filters, so they never hide.
  const selHtml = picks.map(e => {
    const t = _utPreset(e.tier, e.id);
    return t ? cardHtml(t, e.tier, e) : "";
  }).join("");
  let availHtml = "", shown = 0;
  for (const tier of [own, other]) {
    if (tierFilter !== "all" && tierFilter !== tier) continue;
    for (const t of _utCatalogOf(tier)) {
      if (picks.some(e => e.id === t.id && e.tier === tier)) continue;
      const cat = (_UT_CATEGORIES.find(c => c.key === (_utCards[tier][String(t.id)] || {}).category) || _UT_CATEGORIES.at(-1)).key;
      if (q && !t.name.toLowerCase().includes(q) && !t.desc.toLowerCase().includes(q)) continue;
      if (catFilter.size && !catFilter.has(cat)) continue;
      const civs = _civFilterFor(catFilter);
      if (civs.size && !_srcMatches(_cardSource(tier, t.id)?.slot, civs)) continue;
      availHtml += cardHtml(t, tier, null, _utTakenBy(otherStep, tier, t.id));
      shown++;
    }
  }

  grid.innerHTML =
    (selHtml ? `<div class="bonus-section bonus-section-selected">${selHtml}</div><div class="bonus-section-divider">Available</div>` : "")
    + `<div class="bonus-section">${availHtml}</div>`
    + (shown ? "" : '<div class="text-muted small fst-italic py-2">No technologies match.</div>');
  const count = document.getElementById(`${prefix}-count`);
  const used = _utUsed(draft[key]);
  if (count) count.textContent = used ? `${used} of ${MAX_UT_EFFECTS} picked` : "";

  grid.querySelectorAll('.bonus-card[data-ut-id]:not(.ut-taken)').forEach(el => {
    const toggle = () => _utToggle(step, el.dataset.utTier, parseInt(el.dataset.utId, 10));
    el.addEventListener('click', e => { if (!e.target.closest('.multiplier-circle')) toggle(); });
    el.addEventListener('keydown', e => {
      if ((e.key === " " || e.key === "Enter") && !e.target.closest('.multiplier-circle')) { e.preventDefault(); toggle(); }
    });
  });
  grid.querySelectorAll('.multiplier-circle').forEach(btn => {
    btn.addEventListener('click', e => {
      e.stopPropagation();
      const el   = btn.closest('.bonus-card');
      const pick = (_utDraft(step).effects || []).find(x =>
        x.id === parseInt(el.dataset.utId, 10) && x.tier === el.dataset.utTier);
      if (!pick) return;
      pick.multiplier = (pick.multiplier || 1) >= 10 ? 1 : (pick.multiplier || 1) + 1;
      saveDraft();
      btn.dataset.mult = pick.multiplier;
      btn.querySelector('.multiplier-amount').textContent = '×' + pick.multiplier;
    });
  });
}

function _positionTooltip(el, e) {
  const margin = 12;
  const tw = el.offsetWidth, th = el.offsetHeight;
  let x = e.clientX + margin, y = e.clientY + margin;
  if (x + tw > window.innerWidth)  x = e.clientX - tw - margin;
  if (y + th > window.innerHeight) y = e.clientY - th - margin;
  el.style.left = `${x}px`;
  el.style.top  = `${y}px`;
}

function _esc(s) {
  return (s || "").replace(/"/g, "&quot;").replace(/</g, "&lt;");
}

// ── Fully-upgraded stats (step 9) ─────────────────────────────────────────────
// On demand only: the server builds the civ into a copy of the DAT and
// simulates a Post-Imperial start (fu_stats.py), so every number is read from
// what the mod would contain, not added up from card text.  Two panes: unit
// lines grouped by where they train, and one unit's stat card whose rows open
// into the steps that produced them.

// var, not let: showStep() can reach _fuRender while this file is still
// loading (a draft restored on step 9), before a `let` would exist.
var _fu = null;            // { data, snapshot, selected, query }
var _fuReq = 0;

const _FU_ICONS = {
  hp: "heart", attack: "attack", melee_armor: "armor", pierce_armor: "pierce_armor",
  range: "range", reload: "reload_time", speed: "speed", accuracy: "accuracy", los: "line_of_sight",
};
const _FU_RES = { 0: "food", 1: "wood", 2: "stone", 3: "gold" };

function _fuNum(v, key) {
  if (v === null || v === undefined) return "—";
  if (key === "speed" || key === "reload") return (Math.round(v * 100) / 100).toString();
  return (Math.round(v * 10) / 10).toString();
}

function _fuStep(s, key) {
  let amt;
  if (s.op === "add") amt = (s.amount >= 0 ? "+" : "−") + _fuNum(Math.abs(s.amount), key);
  else if (s.op === "multiply") amt = "×" + (Math.round(s.amount * 1000) / 1000);
  else amt = "= " + _fuNum(s.amount, key);
  return `<li><span class="fu-step-amt">${amt}</span> ${_esc(s.source)}</li>`;
}

// A stat with no steps is a plain row; one with steps opens into them.
function _fuRowHtml(head, base, steps, key, keepBase = false) {
  if (!steps.length) {
    return `<div class="fu-row fu-row-plain">${head}<span class="fu-base">${keepBase ? base : "unchanged"}</span></div>`;
  }
  return `<details class="fu-row">
    <summary>${head}<span class="fu-base">${base}</span></summary>
    <ol class="fu-steps">${steps.map(s => _fuStep(s, key)).join("")}</ol>
  </details>`;
}

function _fuStatRow(st) {
  const icon = _FU_ICONS[st.key];
  const kind = st.kind ? ` <span class="fu-kind">${st.kind}</span>` : "";
  const mixed = st.mixed
    ? `<span class="fu-mixed" title="Built from both additions and multiplications. The game applies them in research order, and that order isn't confirmed for a Post-Imperial start, so treat this value as approximate.">
         <i class="fa-solid fa-triangle-exclamation"></i></span>` : "";
  const head = `
    ${icon ? `<img class="fu-icon" src="/static/icons/properties/${icon}.png" alt="">` : `<span class="fu-icon"></span>`}
    <span class="fu-label">${st.label}${kind}</span>
    <span class="fu-value">${_fuNum(st.value, st.key)}${mixed}</span>`;
  return _fuRowHtml(head, `base ${_fuNum(st.base, st.key)}`, st.steps, st.key);
}

function _fuCardHtml(u) {
  const rows = u.stats.map(_fuStatRow).join("");
  const bonus = u.bonus.length
    ? `<div class="fu-section"><div class="fu-section-title">Bonus damage</div>
         ${u.bonus.map(b => _fuRowHtml(
           `<span class="fu-icon"></span><span class="fu-label">vs ${_esc(b.name)}</span>
            <span class="fu-value">+${b.value}</span>`,
           `base +${b.base}`, b.steps, "bonus")).join("")}</div>` : "";
  const cost = u.cost && Object.keys(u.cost).length
    ? `<div class="fu-cost">${Object.entries(u.cost).map(([r, a]) =>
        `<span><img src="/static/icons/resources/${_FU_RES[r]}.png" alt="${_FU_RES[r]}">${a}</span>`).join("")}</div>` : "";
  const train = (u.train || []).length
    ? `<div class="fu-section"><div class="fu-section-title">${u.building ? "Built by" : "Trained at"}</div>
        ${u.train.map(t => _fuRowHtml(
          `<img class="fu-icon" src="/static/icons/properties/work_rate.png" alt="">
           <span class="fu-label">${_esc(t.name)}</span>
           <span class="fu-value">${_fuNum(t.effective)}s</span>`,
          `${t.time}s${t.work_rate !== 1 ? ` ÷ ${_fuNum(t.work_rate, "speed")} work rate` : ""}`,
          t.steps, "speed", true)).join("")}</div>` : "";
  const unaffected = u.unaffected.length
    ? `<div class="fu-section fu-unaffected">
         <div class="fu-section-title">Doesn't change this unit</div>
         <div class="fu-chips">${u.unaffected.map(n => `<span class="fu-chip">${_esc(n)}</span>`).join("")}</div>
       </div>` : "";
  const other = u.other.length
    ? `<details class="fu-section fu-other"><summary class="fu-section-title">Other changes (${u.other.length})</summary>
         <ol class="fu-steps">${u.other.map(s => `<li><span class="fu-step-amt">${_esc(s.stat)}</span> ${_esc(s.source)}</li>`).join("")}</ol>
       </details>` : "";
  return `<div class="fu-card-head">
      <img src="${u.icon}" alt="" class="fu-portrait">
      <div><div class="fu-name">${_esc(u.name)}</div>${cost}</div>
    </div>
    <div class="fu-section">${rows}</div>${bonus}${train}${unaffected}${other}`;
}

function _fuListHtml() {
  const q = (_fu.query || "").trim().toLowerCase();
  return _fu.data.groups.map(g => {
    const units = g.units.filter(u => !q || u.name.toLowerCase().includes(q));
    if (!units.length) return "";
    return `<div class="fu-group"><div class="fu-group-title">${_esc(g.name)}</div>
      ${units.map(u => `<button type="button" class="fu-unit${u.unit === _fu.selected ? " active" : ""}"
          data-fu-unit="${u.unit}"><img src="${u.icon}" alt="" loading="lazy"><span>${_esc(u.name)}</span></button>`).join("")}
    </div>`;
  }).join("") || `<div class="small text-muted p-2">No unit matches “${_esc(q)}”.</div>`;
}

function _fuFind(id) {
  for (const g of _fu.data.groups) for (const u of g.units) if (u.unit === id) return u;
  return null;
}

function _fuRender() {
  const body = document.getElementById("fu-stats-body");
  if (!body || !_fu?.data) return;
  const unit = _fuFind(_fu.selected);
  const stale = _fu.snapshot !== JSON.stringify(draft);
  body.innerHTML = `
    ${stale ? `<div class="fu-stale small">Your civ has changed since this preview.
      <button type="button" class="btn btn-link btn-sm p-0 align-baseline" data-fu-refresh>Refresh</button></div>` : ""}
    <div class="fu-wrap">
      <div class="fu-list">
        <input type="search" class="form-control form-control-sm fu-search" placeholder="Find a unit…"
               value="${_esc(_fu.query || "")}" aria-label="Find a unit">
        <div class="fu-list-scroll">${_fuListHtml()}</div>
      </div>
      <div class="fu-card">${unit ? _fuCardHtml(unit) : `<div class="small text-muted">Pick a unit.</div>`}</div>
    </div>
    <div class="form-text mt-2">Not shown: auras, trickles, resource bonuses and effects the game
      runs from script (e.g. Coiled Serpent Array), plus allies' team bonuses.</div>`;
}

async function renderFuStats() {
  const body = document.getElementById("fu-stats-body");
  const btn = document.getElementById("btn-fu-stats");
  if (!body) return;
  const req = ++_fuReq;
  const snapshot = JSON.stringify(draft);
  btn.disabled = true;
  body.innerHTML = `<div class="mt-3">${_loaderHtml("Building your civ and researching everything…")}</div>`;
  let data;
  try {
    const r = await fetch("/api/builder/fu-stats", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: snapshot,
    });
    data = await r.json();
  } catch (e) {
    data = { status: "error", error: String(e) };
  }
  if (req !== _fuReq) return;
  btn.disabled = false;
  if (data.status !== "ok") {
    const msg = data.status === "no_dat"
      ? "Couldn't find your game's data file. Check the game folder in step 1."
      : `Couldn't work out the stats: ${_esc(data.error || "unknown error")}`;
    body.innerHTML = `<div class="alert alert-warning small mt-3 mb-0">${msg}</div>`;
    return;
  }
  btn.innerHTML = `<i class="fa-solid fa-rotate me-1"></i>Refresh stats`;
  const keep = _fu?.selected;
  _fu = { data, snapshot, query: _fu?.query || "", selected: null };
  const all = data.groups.flatMap(g => g.units);
  _fu.selected = (all.find(u => u.unit === keep) || all.find(u => !u.building) || all[0])?.unit ?? null;
  _fuRender();
}

document.addEventListener("click", e => {
  if (e.target.closest("#btn-fu-stats") || e.target.closest("[data-fu-refresh]")) {
    renderFuStats();
    return;
  }
  const b = e.target.closest("[data-fu-unit]");
  if (b && _fu) {
    _fu.selected = parseInt(b.dataset.fuUnit, 10);
    document.querySelectorAll(".fu-unit.active").forEach(x => x.classList.remove("active"));
    b.classList.add("active");
    const card = document.querySelector("#fu-stats-body .fu-card");
    const u = _fuFind(_fu.selected);
    if (card && u) card.innerHTML = _fuCardHtml(u);
  }
});

document.addEventListener("input", e => {
  if (!e.target.matches?.("#fu-stats-body .fu-search") || !_fu) return;
  _fu.query = e.target.value;
  const list = document.querySelector("#fu-stats-body .fu-list-scroll");
  if (list) list.innerHTML = _fuListHtml();
});

// ── Button layout (step 9) ────────────────────────────────────────────────────
// Where two of the civ's units share a training button, one keeps page 1 and
// the rest move to the building's second page (civ_appender's planner).  The
// player's pick lives in draft.button_moves as {building, button, page_one};
// only non-default picks are stored, and picks for clashes that no longer
// exist are dropped, so the saved civ carries nothing stale.

let _layoutReq = 0;

async function renderButtonLayout(retries = 30) {
  const card = document.getElementById("button-layout-card");
  const body = document.getElementById("button-layout-body");
  if (!card || !body) return;
  const req = ++_layoutReq;
  let data;
  try {
    const r = await fetch("/api/builder/button-layout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(draft),
    });
    data = await r.json();
  } catch (e) {
    console.error("[button-layout]", e);
    return;
  }
  if (req !== _layoutReq) return;          // a newer request has taken over
  if (data.status === "loading") {
    card.classList.remove("d-none");
    body.innerHTML = _loaderHtml("Reading the game data…");
    if (retries > 0) {
      setTimeout(() => { if (req === _layoutReq) renderButtonLayout(retries - 1); }, 2000);
    }
    return;
  }
  const buildings = data.buildings || [];
  _pruneButtonMoves(buildings);
  if (!buildings.length) {
    card.classList.add("d-none");
    body.innerHTML = "";
    return;
  }
  card.classList.remove("d-none");
  body.innerHTML = buildings.map(_layoutBuildingHtml).join("");
}

function _pruneButtonMoves(buildings) {
  const live = new Map();                  // "building:button" -> unit ids in its lines
  for (const b of buildings) {
    for (const c of b.conflicts) {
      live.set(`${b.building}:${c.button}`, new Set(c.lines.flatMap(l => l.units)));
    }
  }
  const before = (draft.button_moves || []).length;
  draft.button_moves = (draft.button_moves || []).filter(m =>
    live.get(`${m.building}:${m.button}`)?.has(m.page_one));
  if (draft.button_moves.length !== before) saveDraft();
}

function _setPageOne(building, button, unit, isDefault) {
  const moves = (draft.button_moves || []).filter(m =>
    !(m.building === building && m.button === button));
  if (!isDefault) moves.push({ building, button, page_one: unit });
  draft.button_moves = moves;
  saveDraft();
  renderButtonLayout();
}

function _layoutCellHtml(cell) {
  const key = cell.key ? `<span class="bl-key">${cell.key}</span>` : "";
  // The game's own art, one arrow for both pages (it never changes direction).
  if (cell.kind === "gather") {
    return `<div class="bl-cell bl-fixed" title="Gather point">
      <img class="ui-gather-point" src="/static/icons/ui-gather-point.png" alt=""></div>`;
  }
  if (cell.kind === "arrow") {
    return `<div class="bl-cell bl-fixed" title="Next page">
      <img class="ui-arrow" src="/static/icons/ui-arrow.png" alt=""></div>`;
  }
  if (cell.kind === "reserved") return `<div class="bl-cell bl-fixed"></div>`;
  if (!cell.items || !cell.items.length) return `<div class="bl-cell bl-empty">${key}</div>`;
  const top = cell.items[0];
  const title = [...new Set(cell.items.map(i => i.name))].join(" → ");
  const cls = ["bl-cell", `bl-${top.kind}`, top.moved ? "bl-moved" : ""].join(" ");
  const badge = top.kind === "tech" && top.upgrades_to != null
    ? `<span class="bl-up"><i class="fa-solid fa-arrow-up"></i></span>` : "";
  return `<div class="${cls}" title="${_esc(title)}">
    <img src="${top.icon}" alt="" loading="lazy">${badge}${key}</div>`;
}

function _layoutBuildingHtml(b) {
  const conflicts = b.conflicts.map(c => {
    const name = `bl-${b.building}-${c.button}`;
    const opts = c.lines.map(l => {
      const checked = l.base === c.winner ? "checked" : "";
      const isDefault = l.base === c.default;
      return `<label class="bl-option">
        <input type="radio" name="${name}" value="${l.base}" ${checked}
               data-building="${b.building}" data-button="${c.button}"
               data-default="${isDefault ? 1 : 0}">
        <img src="${l.icon}" alt="" loading="lazy">
        <span>${_esc(l.name)}</span>
        ${isDefault ? '<span class="bl-default">default</span>' : ""}
      </label>`;
    }).join("");
    return `<div class="bl-conflict">
      <div class="bl-conflict-label">Button ${c.button} — keeps page 1:</div>
      <div class="bl-options">${opts}</div>
    </div>`;
  }).join("");
  const pages = b.pages.map((cells, i) => `
    <div class="bl-page">
      <div class="bl-page-label">Page ${i + 1}</div>
      <div class="bl-grid">${cells.map(c => _layoutCellHtml(c)).join("")}</div>
    </div>`).join("");
  const overflow = b.overflow.length
    ? `<div class="alert alert-warning small py-2 mt-2 mb-0">
         Both pages are full — ${b.overflow.map(_esc).join(", ")} can't be trained here.
         Drop another unit from the ${_esc(b.name)} to make room.</div>`
    : "";
  return `<div class="bl-building">
    <div class="bl-title">${_esc(b.name)}</div>
    ${conflicts}
    <div class="bl-pages">${pages}</div>
    ${overflow}
  </div>`;
}

document.addEventListener("change", e => {
  const input = e.target.closest?.("#button-layout-body input[type=radio]");
  if (!input) return;
  _setPageOne(Number(input.dataset.building), Number(input.dataset.button),
              Number(input.value), input.dataset.default === "1");
});

// ── initUTPanel ───────────────────────────────────────────────────────────────

function initUTPanel(step) {
  const { key, prefix } = UT_STEPS[step];
  _utNormalize(step);
  _utFillForm(step);

  const nameEl = document.getElementById(`${prefix}-name`);
  if (nameEl && !nameEl._utWired) {
    nameEl._utWired = true;
    nameEl.addEventListener("input", e => { _utDraft(step).name = e.target.value.trim(); saveDraft(); });
    document.getElementById(`${prefix}-desc`)?.addEventListener("input", e => {
      _utDraft(step).description = e.target.value;
      saveDraft();
    });
    ["food", "wood", "stone", "gold"].forEach(r => {
      document.getElementById(`${prefix}-${r}`)?.addEventListener("input", e => {
        const ut = _utDraft(step);
        ut.cost = { food: 0, wood: 0, stone: 0, gold: 0, ...(ut.cost || {}) };
        ut.cost[r] = Math.max(0, parseInt(e.target.value, 10) || 0);
        saveDraft();
        _updateUTCostPreview(step);
      });
    });
    document.getElementById(`${prefix}-time`)?.addEventListener("input", e => {
      _utDraft(step).time = Math.max(0, parseInt(e.target.value, 10) || 0);
      saveDraft();
      _updateUTCostPreview(step);
    });
    document.getElementById(`${prefix}-vanilla-search`)?.addEventListener("input", () => renderUTGrid(step));
    document.querySelectorAll(`#${prefix}-tier-filter [data-tier]`).forEach(btn => btn.addEventListener("click", () => {
      _utTierFilter[step] = btn.dataset.tier;
      document.querySelectorAll(`#${prefix}-tier-filter [data-tier]`).forEach(b =>
        b.classList.toggle("active", b === btn));
      renderUTGrid(step);
    }));
  }

  const catFilter = step === 6 ? _cutCatFilter : _iutCatFilter;
  _renderCatPills(`${prefix}-cat-pills`, catFilter, () => renderUTGrid(step), _UT_CATEGORIES, null, ["castle", "imperial"]);

  Promise.all([loadUTCatalog(), loadUTCosts(), loadCardSources()]).then(() => {
    // A pick with no name yet (a KM import, a draft from before the merge)
    // takes its name, description and cost from the pick, as a click would.
    const ut = draft[key];
    if (ut?.effects?.length && !ut.name) _utChange(step, () => {});
    renderUTGrid(step);
  });
  renderUTGrid(step);
  _updateUTCostPreview(step);
}

// ── Unique Unit ───────────────────────────────────────────────────────────────

let _uuCatalog = [];
let _uuCatalogHasStats = false;
// Set when the enriched fetch came back with stats for NOTHING, which only
// happens when the server could not read a DAT at all.  Distinguishes "we
// cannot find your game" from "this unit has no stats", which the popup
// otherwise reports identically — the failure a user hit on 2026-09-21.
let _uuStatsUnavailable = false;

// Simple SVG placeholder used when a unit has no icon
const UU_PLACEHOLDER = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Crect width='64' height='64' rx='6' fill='%231e293b'/%3E%3Ctext x='32' y='44' text-anchor='middle' font-size='30' fill='%2364748b'%3E%E2%9A%94%3C/text%3E%3C/svg%3E";

// Fast catalog load — no stats, returns immediately. Used at init time so the
// grid can render with icons/names even before the DAT has been parsed.
async function loadUUCatalogFast() {
  if (_uuCatalog.length) return;
  try {
    const res = await fetch("/api/builder/uu/catalog");
    _uuCatalog = await res.json();
  } catch (e) {
    console.warn("Could not load UU catalog (fast):", e);
  }
}

// Stats-enriched catalog load — re-fetches even if the fast version is already
// loaded, to overlay the hover popup stats. Fast when prewarm is done, slow if not.
let _uuCatalogLoadingPromise = null;
async function loadUUCatalog() {
  if (_uuCatalogHasStats) return;
  if (_uuCatalogLoadingPromise) return _uuCatalogLoadingPromise;
  _uuCatalogLoadingPromise = (async () => {
    try {
      const datPath = draft.dat_path || "";
      const res  = await fetch(`/api/builder/uu/catalog?dat_path=${encodeURIComponent(datPath)}`);
      _uuCatalog = await res.json();
      _uuCatalogHasStats = true;
      // 92 units and not one with stats is a DAT problem, not 92 coincidences.
      _uuStatsUnavailable = _uuCatalog.length > 0 && !_uuCatalog.some(u => u.stats);
    } catch (e) {
      console.warn("Could not load UU catalog:", e);
    } finally {
      _uuCatalogLoadingPromise = null;
    }
  })();
  return _uuCatalogLoadingPromise;
}

// Update the cost preview line below the UU description textarea
function _updateUUCostPreview(unit) {
  const el = document.getElementById("uu-cost-preview");
  if (!el) return;
  if (!unit) { el.textContent = ""; return; }
  const cost = unit.training_cost;
  el.textContent = cost ? `Training cost will be appended: ${cost}` : "";
}

// Singleton stat popup for UU grid hover
let _uuPopupEl = null;
function _getUUPopup() {
  if (!_uuPopupEl) _uuPopupEl = document.getElementById("uu-stat-popup");
  return _uuPopupEl;
}

function _buildUUPopupHTML(unit) {
  const s = unit.stats;
  const badge = unit.chronicles ? "Chronicles" : unit.scenario ? "Scenario" : unit.vanilla ? "Vanilla" : "Custom";

  // Stats not loaded yet — show a loading indicator if we're still fetching
  if (!s) {
    const loadingLine = !_uuCatalogHasStats
      ? `<div class="pop-row" style="opacity:.6;"><i class="fa-solid fa-spinner fa-spin me-1"></i>Loading stats…</div>`
      : _uuStatsUnavailable
        ? `<div class="pop-row" style="opacity:.75;font-style:italic;">`
          + `<i class="fa-solid fa-triangle-exclamation me-1"></i>`
          + `Game files not found &mdash; set your DAT path in Step 1</div>`
        : `<div class="pop-row" style="opacity:.6;font-style:italic;">No stats available</div>`;
    return `${_previewImgHtml(unit.preview_unit)}<div class="pop-name">${unit.name}</div>
            <div class="pop-row"><span class="pop-label">Type</span><span class="pop-val">${badge}</span></div>
            ${loadingLine}`;
  }

  const b = s.base || {};
  const e = s.elite || {};

  function fmt(bv, ev) {
    if (bv == null && ev == null) return null;
    const bStr = bv != null ? bv : "—";
    const eStr = ev != null ? ev : "—";
    return bStr === eStr ? `${bStr}` : `${bStr} <span class="pop-elite">(${eStr})</span>`;
  }

  const isRanged = s.ranged;
  const atkLabel = isRanged ? "Proj. Attack" : "Attack";

  const rows = [];

  // Cost
  const cost = s.cost || unit.training_cost;
  if (cost) rows.push(`<div class="pop-row"><span class="pop-label">Cost</span><span class="pop-val">${cost}</span></div>`);

  // Core stats — Normal (Elite) pattern
  const hpFmt = fmt(b.hp, e.hp);
  if (hpFmt) rows.push(`<div class="pop-row"><span class="pop-label">HP</span><span class="pop-val">${hpFmt}</span></div>`);

  const atkFmt = fmt(b.attack, e.attack);
  if (atkFmt) rows.push(`<div class="pop-row"><span class="pop-label">${atkLabel}</span><span class="pop-val">${atkFmt}</span></div>`);

  const maFmt = fmt(b.melee_armor, e.melee_armor);
  const paFmt = fmt(b.pierce_armor, e.pierce_armor);
  if (maFmt || paFmt) {
    rows.push(`<div class="pop-row"><span class="pop-label">Armor (M/P)</span><span class="pop-val">${maFmt ?? "—"}/${paFmt ?? "—"}</span></div>`);
  }

  if (isRanged) {
    const rngFmt = fmt(b.range, e.range);
    if (rngFmt) rows.push(`<div class="pop-row"><span class="pop-label">Range</span><span class="pop-val">${rngFmt}</span></div>`);
    if (b.min_range) rows.push(`<div class="pop-row"><span class="pop-label">Min Range</span><span class="pop-val">${b.min_range}</span></div>`);
  }

  if (b.reload_time != null) {
    rows.push(`<div class="pop-row"><span class="pop-label">Reload</span><span class="pop-val">${b.reload_time}s</span></div>`);
  }

  const spdFmt = fmt(b.speed, e.speed);
  if (spdFmt) rows.push(`<div class="pop-row"><span class="pop-label">Speed</span><span class="pop-val">${spdFmt}</span></div>`);

  // Attack bonuses — merge base and elite into a single display
  const baseBons  = b.bonuses || [];
  const eliteBons = e.bonuses || [];
  const allClasses = [...new Set([...baseBons.map(x => x[0]), ...eliteBons.map(x => x[0])])];
  if (allClasses.length) {
    const bonRows = allClasses.map(cls => {
      const bv = baseBons.find(x => x[0] === cls)?.[1] ?? null;
      const ev = eliteBons.find(x => x[0] === cls)?.[1] ?? null;
      const val = fmt(bv ? `+${bv}` : null, ev ? `+${ev}` : null);
      return `<div class="pop-bonus-row"><span class="pop-bonus-name">vs ${cls}</span><span class="pop-bonus-val">${val}</span></div>`;
    });
    rows.push(`<div class="pop-section-label">Bonuses</div>${bonRows.join("")}`);
  }

  // Special traits
  const traits = s.traits || [];
  if (traits.length) {
    const traitRows = traits.map(t => `<div class="pop-trait">${t}</div>`).join("");
    rows.push(`<div class="pop-section-label">Special</div>${traitRows}`);
  }

  return `${_previewImgHtml(unit.preview_unit)}<div class="pop-name">${unit.name}</div>
          <div class="pop-type">${badge}</div>
          ${rows.join("")}`;
}

function renderUUGrid() {
  const grid       = document.getElementById("uu-grid");
  if (!grid) return;
  const query      = (document.getElementById("uu-search")?.value || "").toLowerCase();
  const typeFilter = document.getElementById("uu-filter-type")?.value || "all";

  if (!_uuCatalog.length) {
    grid.innerHTML = '<div class="text-muted small fst-italic">No units available.</div>';
    return;
  }

  const selectedIdx = draft[_uuSlot]?.km_idx;
  // The other unique unit can't be picked twice (civ_appender._apply_second_uu).
  const otherIdx = draft[_uuSlot === "second_uu" ? "unique_unit" : "second_uu"]?.km_idx;
  // Retired units (KM's custom ones) show only for a civ that already has one.
  let items = _uuCatalog.filter(u => (!u.retired || u.km_idx === selectedIdx) && u.km_idx !== otherIdx);
  if (typeFilter === "vanilla")    items = items.filter(u => u.vanilla && !u.chronicles);
  if (typeFilter === "chronicles") items = items.filter(u => u.chronicles);
  if (typeFilter === "scenario")   items = items.filter(u => u.scenario);
  if (typeFilter === "custom")     items = items.filter(u => !u.vanilla && !u.scenario);
  if (query) items = items.filter(u => u.name.toLowerCase().includes(query));

  if (!items.length) {
    grid.innerHTML = '<div class="text-muted small fst-italic py-2">No results found.</div>';
    return;
  }

  grid.innerHTML = items.map(u => {
    const iconSrc = u.icon || UU_PLACEHOLDER;
    const badge   = u.retired
      ? `<span class="uu-badge uu-badge-retired" title="Retired: still builds for this civ, no longer offered">R</span>`
      : u.chronicles
      ? `<span class="uu-badge uu-badge-chronicles" title="Chronicles unit">Ch</span>`
      : u.scenario
      ? `<span class="uu-badge uu-badge-scenario" title="Scenario unit">S</span>`
      : u.vanilla
      ? `<span class="uu-badge uu-badge-vanilla">V</span>`
      : `<span class="uu-badge uu-badge-custom" title="Custom unit, from Krakenmeister's civ builder">C</span>`;
    const sel = u.km_idx === selectedIdx ? " selected" : "";
    return `
      <div class="uu-card${sel}" data-km-idx="${u.km_idx}">
        ${badge}
        ${_previewBtnHtml(u.preview_unit, u.name)}
        <img class="uu-card-icon" src="${iconSrc}" alt="${u.name}">
        <div class="uu-card-name">${u.name}</div>
      </div>`;
  }).join("");

  renderUUSaved();
  _wirePreviewButtons(grid);
  // Wire onerror via JS to avoid quote-escaping issues in inline HTML attributes
  grid.querySelectorAll(".uu-card-icon").forEach(img => {
    img.onerror = () => { img.onerror = null; img.src = UU_PLACEHOLDER; };
  });

  const popup = _getUUPopup();

  grid.querySelectorAll(".uu-card").forEach(card => {
    const kmIdx = parseInt(card.dataset.kmIdx, 10);
    const unit  = _uuCatalog.find(u => u.km_idx === kmIdx);

    card.addEventListener("click", () => selectUU(kmIdx));

    if (unit) {
      card.addEventListener("mouseenter", e => {
        popup.innerHTML = _buildUUPopupHTML(unit);
        popup.style.display = "block";
        _positionTooltip(popup, e);
      });
      card.addEventListener("mousemove", e => _positionTooltip(popup, e));
      card.addEventListener("mouseleave", () => { popup.style.display = "none"; });
    }
  });
}

// ── Your units: saved unique units (#150, unit_library.py) ─────────────────────
// A unique unit kept with its changes, for any civ's either slot.  Only the UU
// picker offers them: a UU is built by the unique-unit path, never as a tree line.
let _uuSaved = null;                      // promise of the library's "uu" entries
function _uuLoadSaved(force) {
  if (!_uuSaved || force) {
    _uuSaved = fetch("/api/unit-library").then(r => r.json())
      .then(r => (r.units || []).filter(e => e.kind === "uu")).catch(() => []);
    _uuSaved.then(() => renderUUSaved());
  }
  return _uuSaved;
}

async function renderUUSaved() {
  const box = document.getElementById("uu-saved");
  const grid = document.getElementById("uu-saved-grid");
  if (!box || !grid || !_uuCatalog.length) return;
  const all = await _uuLoadSaved();
  const query = (document.getElementById("uu-search")?.value || "").toLowerCase();
  const otherIdx = draft[_uuSlot === "second_uu" ? "unique_unit" : "second_uu"]?.km_idx;
  // Its pool unit must still be offered (not retired), and not be the other slot's.
  const fit = all.map(e => ({ e, u: _uuCatalog.find(u => u.km_idx === e.uu.km_idx) }))
    .filter(({ e, u }) => u && !u.retired && u.km_idx !== otherIdx
            && (!query || `${e.name} ${u.name}`.toLowerCase().includes(query)));
  box.hidden = !fit.length;
  grid.innerHTML = fit.map(({ e, u }) => {
    const icon = e.uu.appearance != null ? `/api/unit-icon/${e.uu.appearance}${_datQuery()}` : (u.icon || UU_PLACEHOLDER);
    const name = e.name || e.uu.name || u.name;
    return `<div class="uu-card" data-saved="${_esc(e.id)}" title="${_esc(e.uu.description || "")}">
        <img class="uu-card-icon" src="${icon}" alt="">
        <div class="uu-card-name">${_esc(name)}</div>
        ${name !== u.name ? `<div class="small text-muted" style="font-size:.68rem;line-height:1.2">${_esc(u.name)}</div>` : ""}
      </div>`;
  }).join("");
  grid.querySelectorAll(".uu-card-icon").forEach(img => {
    img.onerror = () => { img.onerror = null; img.src = UU_PLACEHOLDER; };
  });
  grid.querySelectorAll("[data-saved]").forEach(card => {
    const entry = fit.find(f => f.e.id === card.dataset.saved).e;
    card.addEventListener("click", () => applySavedUU(entry));
  });
}

// The saved unit in this slot, exactly as it was saved: the pool unit, its name,
// description, stat overrides, traits, Elite upgrade price and look.
function applySavedUU(entry) {
  draft[_uuSlot] = JSON.parse(JSON.stringify(entry.uu));
  saveDraft();
  showUUError(false);
  _uuFillPanel();
  _uuModal?.hide();
  if (_uuSlot === "second_uu") window.ttInspector?.focus?.("Unit_uu2_0_82");
  window._ttRelayout?.();
}

async function saveUUToLibrary() {
  const btn = document.getElementById("uu-save-lib");
  const uu = draft[_uuSlot];
  const unit = _uuCatalog.find(u => u.km_idx === uu?.km_idx);
  if (!btn || !unit) return;
  const was = btn.innerHTML;
  btn.disabled = true;
  const r = await fetch("/api/unit-library", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ kind: "uu", name: (uu.name || "").trim() || unit.name, uu }) }).catch(() => null);
  _uuLoadSaved(true);
  btn.innerHTML = r && r.ok ? '<i class="fa-solid fa-check me-1"></i>Saved to your units' : "Couldn't save it";
  setTimeout(() => { if (btn.isConnected) { btn.innerHTML = was; btn.disabled = false; } }, 2500);
}
document.getElementById("uu-save-lib")?.addEventListener("click", saveUUToLibrary);

function selectUU(kmIdx) {
  const prevIdx = draft[_uuSlot]?.km_idx;
  const unit = _uuCatalog.find(u => u.km_idx === kmIdx);
  if (!unit) return;

  if (!draft[_uuSlot]) draft[_uuSlot] = {};
  // Switching unit → clear any previous overrides and advanced flags
  if (prevIdx != null && prevIdx !== kmIdx) {
    delete draft[_uuSlot].overrides;
    delete draft[_uuSlot].edits;          // the tree pane's, per tier (#202)
    delete draft[_uuSlot].advanced_flags;
    delete draft[_uuSlot].elite_upgrade;
    delete draft[_uuSlot].appearance;     // a look fits one unit's kind and size
    delete draft[_uuSlot].appearance_civ;
    delete draft[_uuSlot].keep_projectile;
  }
  draft[_uuSlot].km_idx = kmIdx;
  saveDraft();
  showUUError(false);
  _uuFillPanel();
  _uuModal?.hide();
  // The Castle's tiles show the new unit; a second one just picked opens.
  if (_uuSlot === "second_uu") window.ttInspector?.focus?.("Unit_uu2_0_82");
  window._ttRelayout?.();
}

// Fill the panels from draft[_uuSlot] (selectUU, or switching slots on the tree).
function _uuFillPanel() {
  const unit = _uuCatalog.find(u => u.km_idx === draft[_uuSlot]?.km_idx);
  if (!unit) {
    document.getElementById("uu-selected-panel").classList.add("d-none");
    document.getElementById("uu-overrides-card")?.classList.add("d-none");
    document.getElementById("uu-advanced-card")?.classList.add("d-none");
    renderUUGrid();
    return;
  }
  document.getElementById("uu-no-selection").classList.add("d-none");
  document.getElementById("uu-selected-panel").classList.remove("d-none");

  const iconEl = document.getElementById("uu-selected-icon");
  iconEl.src = unit.icon || UU_PLACEHOLDER;
  iconEl.onerror = () => { iconEl.src = UU_PLACEHOLDER; };
  document.getElementById("uu-selected-name").textContent = unit.name;
  document.getElementById("uu-selected-type").textContent =
    unit.retired ? "Retired — still builds for this civ, but is no longer offered"
    : unit.chronicles ? "Chronicles unit" : unit.scenario ? "Scenario unit"
    : unit.vanilla ? "Vanilla base unit" : "Custom unit, from Krakenmeister's civ builder";

  document.getElementById("uu-name-override").value = draft[_uuSlot].name       || "";
  document.getElementById("uu-description").value   = draft[_uuSlot].description || "";

  _updateUUCostPreview(unit);
  populateUUOverrides(unit);
  _renderUUAppearance();
  renderUUGrid();
}

// ── UU appearance ─────────────────────────────────────────────────────────────
// Another unit's look on this unit's stats (civ_appender.copy_unit_look).  The
// server lists only looks of the same kind and size (appearance_ok).
let _uuLooks = { unit: null, looks: [] };

function _selectedUUUnit() {
  const sel = _uuCatalog.find(u => u.km_idx === draft[_uuSlot]?.km_idx);
  return sel?.preview_unit ?? null;
}

async function _loadUULooks() {
  const unit = _selectedUUUnit();
  if (unit == null) return [];
  if (_uuLooks.unit !== unit) {
    const q = _datQuery() ? `${_datQuery()}&unit=${unit}` : `?unit=${unit}`;
    try {
      const data = await (await fetch(`/api/builder/appearances${q}`)).json();
      _uuLooks = { unit, looks: data.looks || [] };
    } catch { _uuLooks = { unit, looks: [] }; }
  }
  return _uuLooks.looks;
}

async function _renderUUAppearance() {
  const id = draft[_uuSlot]?.appearance;
  const nameEl = document.getElementById("uu-appearance-name");
  const icon = document.getElementById("uu-appearance-icon");
  const reset = document.getElementById("uu-appearance-reset");
  if (!nameEl) return;
  const keepRow = document.getElementById("uu-keep-proj-row");
  if (keepRow) {
    keepRow.classList.toggle("d-none", id == null);
    document.getElementById("uu-keep-proj").checked = !!draft[_uuSlot]?.keep_projectile;
  }
  if (id == null) {
    nameEl.textContent = "Its own";
    icon.classList.add("d-none");
    reset.classList.add("d-none");
    return;
  }
  const looks = await _loadUULooks();
  nameEl.textContent = looks.find(l => l.id === id)?.name || `Unit #${id}`;
  icon.src = `/api/unit-icon/${id}${_datQuery()}`;
  icon.classList.remove("d-none");
  reset.classList.remove("d-none");
}

function _setUUAppearance(id) {
  if (!draft[_uuSlot]) return;
  if (id == null) { delete draft[_uuSlot].appearance; delete draft[_uuSlot].keep_projectile; }
  else draft[_uuSlot].appearance = id;
  saveDraft();
  _renderUUAppearance();
  window._ttRelayout?.();
}

let _appearanceModal = null;
async function openUUAppearancePicker() {
  const el = document.getElementById("modal-uu-appearance");
  _appearanceModal = _appearanceModal || new bootstrap.Modal(el);
  const grid = document.getElementById("uu-appearance-grid");
  const search = document.getElementById("uu-appearance-search");
  grid.innerHTML = _loaderHtml("Loading…");
  _appearanceModal.show();
  const looks = await _loadUULooks();
  const draw = () => {
    const q = search.value.trim().toLowerCase();
    const cur = draft[_uuSlot]?.appearance;
    const shown = looks.filter(l => !q || l.name.toLowerCase().includes(q));
    grid.innerHTML = shown.map(l => `
      <div class="uu-card${l.id === cur ? " selected" : ""}" data-look="${l.id}">
        ${_previewBtnHtml(l.id, l.name)}
        <img class="uu-card-icon" src="/api/unit-icon/${l.id}${_datQuery()}" alt="" loading="lazy">
        <div class="uu-card-name">${_esc(l.name)}</div>
      </div>`).join("") ||
      `<div class="text-muted small fst-italic">${looks.length ? "No looks match."
        : _selectedUUUnit() == null ? "Pick a unique unit first."
        : "No other look fits this unit's kind and size."}</div>`;
    _wirePreviewButtons(grid);
    grid.querySelectorAll("[data-look]").forEach(card => card.addEventListener("click", () => {
      _setUUAppearance(parseInt(card.dataset.look, 10));
      _appearanceModal.hide();
    }));
  };
  search.value = "";
  search.oninput = draw;
  draw();
}

document.getElementById("uu-appearance-btn")?.addEventListener("click", openUUAppearancePicker);
document.getElementById("uu-appearance-reset")?.addEventListener("click", () => _setUUAppearance(null));
document.getElementById("uu-keep-proj")?.addEventListener("change", ev => {
  if (!draft[_uuSlot]) return;
  if (ev.target.checked) draft[_uuSlot].keep_projectile = true; else delete draft[_uuSlot].keep_projectile;
  saveDraft();
});

function clearUU() {
  delete draft[_uuSlot];
  saveDraft();
  document.getElementById("uu-no-selection").classList.remove("d-none");
  document.getElementById("uu-selected-panel").classList.add("d-none");
  document.getElementById("uu-overrides-card")?.classList.add("d-none");
  document.getElementById("uu-advanced-card")?.classList.add("d-none");
  renderUUGrid();
}

// ── UU Stat Overrides ─────────────────────────────────────────────────────────

// Each row: { id, statKey (in stats.base/elite), draftKey prefix, hasSuffix }
const _UO_ROWS = [
  { id: "hp",     statKey: "hp",           draftPfx: "hp"     },
  { id: "attack", statKey: "attack",       draftPfx: "attack" },
  { id: "melee",  statKey: "melee_armor",  draftPfx: "melee"  },
  { id: "pierce", statKey: "pierce_armor", draftPfx: "pierce" },
  { id: "range",  statKey: "range",        draftPfx: "range"  },
  { id: "min_range", statKey: "min_range", draftPfx: "min_range" },   // #135
  { id: "reload", statKey: "reload_time",  draftPfx: "reload" },
  { id: "attack_delay", statKey: "attack_delay", draftPfx: "attack_delay" },   // #148: seconds before the shot
  { id: "speed",  statKey: "speed",        draftPfx: "speed"  },
  { id: "train",  statKey: "train_time",   draftPfx: "train"  },
  { id: "pop",    statKey: "pop",          draftPfx: "pop"    },   // #121: 0.5 as the Karambit
  { id: "reflect", statKey: "reflect",     draftPfx: "reflect" },   // #138: % melee damage reflected
];
const _UO_COSTS = ["food", "wood", "stone", "gold"];

function populateUUOverrides(unit) {
  const card = document.getElementById("uu-overrides-card");
  if (!card) return;
  card.classList.remove("d-none");

  const s  = unit.stats;
  const bv = s?.base  || {};
  const ev = s?.elite || {};

  // Range row visibility
  document.getElementById("uo-row-range").style.display = s?.ranged ? "" : "none";
  document.getElementById("uo-row-min_range").style.display = s?.ranged ? "" : "none";
  document.getElementById("uo-row-attack_delay").style.display = bv.attack_delay != null ? "" : "none";

  // Advanced card
  const advCard = document.getElementById("uu-advanced-card");
  if (advCard) advCard.classList.remove("d-none");
  // Trample only for melee units
  const trampleRow = document.getElementById("ua-row-trample");
  if (trampleRow) trampleRow.style.display = s?.ranged ? "none" : "";
  _uaLoad();

  // Fill default labels
  for (const row of _UO_ROWS) {
    const bDef = bv[row.statKey];
    const eDef = ev[row.statKey];
    const baseDef  = document.getElementById(`uo-${row.id}-base-def`);
    const eliteDef = document.getElementById(`uo-${row.id}-elite-def`);
    if (baseDef)  baseDef.textContent  = bDef  != null ? `Default: ${bDef}`  : "";
    if (eliteDef) eliteDef.textContent = eDef  != null ? `Default: ${eDef}`  : "";
  }

  // #194: a builder unit's one building (the Serjeant's Donjon).
  const buildsRow = document.getElementById("uo-builds-row");
  const buildsSel = document.getElementById("uo-builds");
  if (buildsRow && buildsSel) {
    // A soldier with no building of its own may be given one (2.8.0): -1 is
    // "nothing", the game's.
    const own = bv.builds ?? (bv.can_build ? -1 : null);
    buildsRow.classList.toggle("d-none", own == null);
    if (own != null) {
      const opts = [{ id: own, name: own < 0 ? "Nothing (the game's)" : `${bv.builds_name || `Building ${own}`} (the game's)` },
                    ...(bv.build_options || []).filter(o => o.id !== own)];
      const cur = draft[_uuSlot]?.builds ?? own;
      buildsSel.innerHTML = opts.map(o => `<option value="${o.id}" ${o.id === cur ? "selected" : ""}>${o.name}</option>`).join("");
      buildsSel.dataset.own = own;
    }
  }

  // Cost default label
  const costStr = s?.cost || unit.training_cost || "";
  const costDef = document.getElementById("uo-cost-def");
  if (costDef) costDef.textContent = costStr ? `Default: ${costStr}` : "";

  // Elite upgrade default: the game's research for a vanilla UU; a KM-custom
  // UU's upgrade is built with the mod, so there is no number to show yet.
  const eu = unit.elite_upgrade;
  const euDef = document.getElementById("uo-eu-def");
  if (euDef) {
    const parts = eu ? Object.entries(eu.cost || {}).map(([r, n]) => `${n} ${r}`) : [];
    if (eu?.time) parts.push(`${eu.time}s`);
    euDef.textContent = parts.length ? `Default: ${parts.join(", ")}. Blank or 0 keeps the game's.`
                                     : "Blank or 0 keeps the default.";
  }

  // Restore saved values (or clear if switching units)
  const saved = draft[_uuSlot]?.overrides || {};
  for (const row of _UO_ROWS) {
    const bi = document.getElementById(`uo-${row.id}-base`);
    const ei = document.getElementById(`uo-${row.id}-elite`);
    if (bi)  bi.value  = saved[`${row.draftPfx}_base`]  ?? "";
    if (ei)  ei.value  = saved[`${row.draftPfx}_elite`] ?? "";
  }
  for (const r of _UO_COSTS) {
    const el = document.getElementById(`uo-cost-${r}`);
    if (el) el.value = saved[`cost_${r}`] ?? "";
  }
  const savedEu = draft[_uuSlot]?.elite_upgrade || {};
  for (const r of _UO_EU) {
    const el = document.getElementById(`uo-eu-${r}`);
    if (el) { el.value = (r === "time" ? savedEu.time : savedEu.cost?.[r]) || ""; el.disabled = !!draft[_uuSlot]?.no_elite; }
  }
  const noElite = document.getElementById("uo-no-elite");
  if (noElite) noElite.checked = !!draft[_uuSlot]?.no_elite;

  _uoUpdateBadge();
  _uoRenderBonus(unit);
}

// ── UU bonus damage (overrides.bonus_base / bonus_elite = {class: amount}) ────
// The unit's classes come from /api/builder/uu/combat, read the way the mod
// builds it.  An override is only what differs from the game's; 0 removes a
// class (civ_overrides.write_bonus_attacks).
const _uoCombatCache = {};
let _uoCombat = null;          // { km_idx, base, elite, names }

function _uoCombatFor(kmIdx) {
  if (!_uoCombatCache[kmIdx]) {
    _uoCombatCache[kmIdx] = fetch(`/api/builder/uu/combat?km_idx=${kmIdx}&dat_path=${encodeURIComponent(draft.dat_path || "")}`)
      .then(r => r.json()).catch(() => ({ status: "error" }));
  }
  return _uoCombatCache[kmIdx];
}

// The game's bonus for one tier: {class: amount}, melee and pierce left out.
function _uoGameBonus(tier) {
  const t = _uoCombat?.[tier] || (tier === "elite" ? _uoCombat?.base : null);
  const out = {};
  for (const [c, a] of Object.entries(t?.attacks || {})) if (a > 0 && c !== "3" && c !== "4") out[c] = a;
  return out;
}

async function _uoRenderBonus(unit) {
  const box = document.getElementById("uo-bonus");
  if (!box) return;
  const kmIdx = unit?.km_idx;
  if (kmIdx == null) { box.classList.add("d-none"); return; }
  const r = await _uoCombatFor(kmIdx);
  if (draft[_uuSlot]?.km_idx !== kmIdx) return;          // picked another meanwhile
  if (!r || r.status !== "ok") { box.classList.add("d-none"); return; }
  _uoCombat = { km_idx: kmIdx, base: r.base, elite: r.elite,
                names: Object.fromEntries(r.bonus_classes.map(c => [String(c.cls), c.name])),
                order: r.bonus_classes.map(c => String(c.cls)) };
  box.classList.remove("d-none");
  _uoDrawBonusRows();
  _uoDrawArmour();
}

// ── UU armour classes (overrides.armour_base / armour_elite) ──────────────────
// The shared editor (static/js/armour_classes.js), one tier at a time.
let _uoArmourTier = "base";

async function _uoDrawArmour() {
  const el = document.getElementById("uo-armour");
  if (!el || !_uoCombat || !window.ArmourClasses) return;
  const kmIdx = _uoCombat.km_idx;
  const classes = await window.ArmourClasses.load(draft.dat_path || "");
  if (!_uoCombat || _uoCombat.km_idx !== kmIdx || !classes.length) { el.innerHTML = ""; return; }
  const hasElite = !!_uoCombat.elite;
  const tier = hasElite ? _uoArmourTier : "base";
  const ov = draft[_uuSlot]?.overrides || {};
  const game = (_uoCombat[tier] || _uoCombat.base)?.armours || {};
  const stat = (f, g) => ov[`${f}_${tier}`] ?? g;
  const tierBtn = (t, label) => `<button type="button" class="ac-btn${tier === t ? " fw-bold" : ""}" data-uo-tier="${t}"
      aria-pressed="${tier === t}">${label}</button>`;
  window.ArmourClasses.render(el, {
    classes, prefix: "uo-ac", game, edits: ov[`armour_${tier}`],
    melee: stat("melee", game["4"]), pierce: stat("pierce", game["3"]),
    statsWhere: "in the M. Armor and P. Armor rows above",
    extra: hasElite ? `<div class="d-flex gap-2 align-items-center mb-1" style="font-size:12px;">Editing:
        ${tierBtn("base", "Standard")}${tierBtn("elite", "Elite")}</div>` : "",
    onChange: m => {
      if (!draft[_uuSlot]) return;
      const o = draft[_uuSlot].overrides || (draft[_uuSlot].overrides = {});
      if (m) o[`armour_${tier}`] = m; else delete o[`armour_${tier}`];
      saveDraft();
      _uoUpdateBadge();
      _uoDrawArmour();
    },
    onStat: f => {
      const box = document.getElementById(`uo-${f}-${tier}`);
      box?.scrollIntoView({ block: "center", behavior: "smooth" });
      box?.focus();
    },
  });
  el.querySelectorAll("[data-uo-tier]").forEach(b => b.addEventListener("click", () => {
    _uoArmourTier = b.dataset.uoTier;
    _uoDrawArmour();
  }));
}

function _uoDrawBonusRows() {
  const rowsEl = document.getElementById("uo-bonus-rows");
  if (!rowsEl || !_uoCombat) return;
  const ov = draft[_uuSlot]?.overrides || {};
  const game = { base: _uoGameBonus("base"), elite: _uoGameBonus("elite") };
  const own  = { base: ov.bonus_base || {}, elite: ov.bonus_elite || {} };
  const shown = new Set([...Object.keys(game.base), ...Object.keys(game.elite),
                         ...Object.keys(own.base), ...Object.keys(own.elite)]);
  const name = c => _uoCombat.names[c] || `class ${c}`;
  const esc = s => String(s).replace(/[&<>"]/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[ch]));
  const cell = (tier, c) => {
    const g = game[tier][c] || 0, v = own[tier][c];
    return `<div class="col-4">
        <input type="text" class="form-control form-control-sm uo-input uo-bonus-in" data-tier="${tier}" data-cls="${c}"
               pattern="[0-9]*" inputmode="numeric" placeholder="${g || "—"}" autocomplete="off" value="${v ?? ""}"
               aria-label="${tier === "base" ? "Standard" : "Elite"} bonus vs ${esc(name(c))}">
        <div class="uo-def">${g ? `Default: +${g}` : "Not in the game"}</div></div>`;
  };
  rowsEl.innerHTML = [...shown].sort((a, b) => _uoCombat.order.indexOf(a) - _uoCombat.order.indexOf(b)).map(c => `
    <div class="row g-2 mb-2 align-items-start">
      <div class="col-4 small fw-semibold d-flex align-items-start gap-1" style="padding-top:.3rem;">
        <span class="flex-grow-1">vs ${esc(name(c))}</span>
        <button type="button" class="btn btn-link btn-sm p-0 text-muted uo-bonus-x" data-cls="${c}"
                title="Remove this bonus" aria-label="Remove bonus vs ${esc(name(c))}">&times;</button>
      </div>${cell("base", c)}${cell("elite", c)}
    </div>`).join("") || `<div class="uo-def mb-2">None in the game.</div>`;

  const sel = document.getElementById("uo-bonus-cls");
  if (sel) sel.innerHTML = `<option value="">Add bonus vs…</option>` + _uoCombat.order.filter(c => !shown.has(c))
    .map(c => `<option value="${c}">${esc(name(c))}</option>`).join("");

  rowsEl.querySelectorAll(".uo-bonus-in").forEach(el => el.addEventListener("change", () =>
    _uoSaveBonus(el.dataset.tier, el.dataset.cls, el.value)));
  rowsEl.querySelectorAll(".uo-bonus-x").forEach(b => b.addEventListener("click", () => {
    _uoSaveBonus("base", b.dataset.cls, "0", false);
    _uoSaveBonus("elite", b.dataset.cls, "0");
  }));
}

// One tier's bonus vs one class: blank or the game's own value drops the edit.
function _uoSaveBonus(tier, cls, raw, redraw = true) {
  if (!draft[_uuSlot]) return;
  const ov = draft[_uuSlot].overrides || (draft[_uuSlot].overrides = {});
  const key = `bonus_${tier}`;
  const map = Object.assign({}, ov[key]);
  const n = String(raw).trim() === "" ? null : Math.max(0, Math.min(32767, Math.floor(Number(raw))));
  const g = _uoGameBonus(tier)[cls] || 0;
  if (n === null || isNaN(n) || n === g) delete map[cls];
  else map[cls] = n;
  if (Object.keys(map).length) ov[key] = map;
  else delete ov[key];
  saveDraft();
  _uoUpdateBadge();
  if (redraw) _uoDrawBonusRows();
}

function _uoAddBonus() {
  const cls = document.getElementById("uo-bonus-cls")?.value;
  const b = document.getElementById("uo-bonus-new-base");
  const e = document.getElementById("uo-bonus-new-elite");
  if (!cls || !b || String(b.value).trim() === "" || !(Number(b.value) > 0)) return;
  _uoSaveBonus("base", cls, b.value, false);
  _uoSaveBonus("elite", cls, String(e?.value).trim() !== "" ? e.value : b.value);
  b.value = "";
  if (e) e.value = "";
}

// Elite upgrade cost and research time (#68): unique_unit.elite_upgrade =
// {cost: {food, wood, stone, gold}, time}.  0 / blank keeps the game's value,
// as for the UT cost; civ_schema.norm_elite_upgrade drops an all-zero entry.
const _UO_EU = ["food", "wood", "stone", "gold", "time"];

function _uoSaveEliteUpgrade(r, rawVal) {
  if (!draft[_uuSlot]) return;
  let val = rawVal === "" ? 0 : Math.max(0, Math.floor(Number(rawVal)));
  if (isNaN(val)) val = 0;
  const eu = draft[_uuSlot].elite_upgrade
          || (draft[_uuSlot].elite_upgrade = { cost: {}, time: 0 });
  if (r === "time") eu.time = val;
  else { eu.cost = eu.cost || {}; eu.cost[r] = val; }
  if (!eu.time && !Object.values(eu.cost || {}).some(Boolean)) delete draft[_uuSlot].elite_upgrade;
  saveDraft();
  _uoUpdateBadge();
}

function clearUUOverrides() {
  if (draft[_uuSlot]) { delete draft[_uuSlot].overrides; saveDraft(); }
  for (const row of _UO_ROWS) {
    const bi = document.getElementById(`uo-${row.id}-base`);
    const ei = document.getElementById(`uo-${row.id}-elite`);
    if (bi) bi.value = "";
    if (ei) ei.value = "";
  }
  for (const r of _UO_COSTS) {
    const el = document.getElementById(`uo-cost-${r}`);
    if (el) el.value = "";
  }
  if (draft[_uuSlot]) { delete draft[_uuSlot].elite_upgrade; delete draft[_uuSlot].no_elite; delete draft[_uuSlot].builds; saveDraft(); }
  for (const r of _UO_EU) {
    const el = document.getElementById(`uo-eu-${r}`);
    if (el) { el.value = ""; el.disabled = false; }
  }
  const noEliteBox = document.getElementById("uo-no-elite");
  if (noEliteBox) noEliteBox.checked = false;
  _uoUpdateBadge();
  _uoDrawBonusRows();
  _uoDrawArmour();
}

// Minimums enforced in JS (pattern attr only validates visually, not saves).
const _UO_MINS = {
  hp_base: 1, hp_elite: 1, train_base: 1, train_elite: 1,
  reload_base: 0.1, reload_elite: 0.1, speed_base: 0.1, speed_elite: 0.1,
};

const _UO_NON_NEG = new Set([
  "hp_base","hp_elite","attack_base","attack_elite",
  "range_base","range_elite","reload_base","reload_elite",
  "speed_base","speed_elite","train_base","train_elite","pop_base","pop_elite",
  "cost_food","cost_wood","cost_stone","cost_gold",
]);

function _uoSave(key, rawVal) {
  if (!draft[_uuSlot]) return;
  if (!draft[_uuSlot].overrides) draft[_uuSlot].overrides = {};
  let val = rawVal === "" ? null : Number(rawVal);
  if (val !== null && isNaN(val)) val = null;
  if (val !== null && _UO_NON_NEG.has(key) && val < 0) val = 0;
  if (val !== null && key in _UO_MINS && val < _UO_MINS[key]) val = _UO_MINS[key];
  // If the value was clamped, immediately show the corrected number in the field.
  // Skip mid-decimal ("0.") and mid-negative ("-") to avoid interrupting typing.
  if (val !== null && rawVal !== "" && !rawVal.endsWith(".") && rawVal !== "-" && val !== Number(rawVal)) {
    const el = document.getElementById(`uo-${key.replace(/_/g, "-")}`);
    if (el) el.value = val;
  }
  if (val === null) delete draft[_uuSlot].overrides[key];
  else              draft[_uuSlot].overrides[key] = val;
  saveDraft();
  _uoUpdateBadge();
}

function _uoUpdateBadge() {
  const badge = document.getElementById("uo-badge");
  if (!badge) return;
  const n = Object.keys(draft[_uuSlot]?.overrides || {}).length
          + (draft[_uuSlot]?.elite_upgrade ? 1 : 0) + (draft[_uuSlot]?.no_elite ? 1 : 0)
          + (draft[_uuSlot]?.builds != null ? 1 : 0);
  if (n > 0) { badge.textContent = `${n} override${n > 1 ? "s" : ""}`; badge.classList.remove("d-none"); }
  else        { badge.classList.add("d-none"); }
}

function _wireUUOverrides() {
  for (const row of _UO_ROWS) {
    document.getElementById(`uo-${row.id}-base`)
      ?.addEventListener("input", e => _uoSave(`${row.draftPfx}_base`,  e.target.value));
    document.getElementById(`uo-${row.id}-elite`)
      ?.addEventListener("input", e => _uoSave(`${row.draftPfx}_elite`, e.target.value));
  }
  for (const r of _UO_COSTS) {
    document.getElementById(`uo-cost-${r}`)
      ?.addEventListener("input", e => _uoSave(`cost_${r}`, e.target.value));
  }
  for (const r of _UO_EU) {
    document.getElementById(`uo-eu-${r}`)
      ?.addEventListener("input", e => _uoSaveEliteUpgrade(r, e.target.value));
  }
  document.getElementById("uo-builds")?.addEventListener("change", e => {
    if (!draft[_uuSlot]) return;
    const v = +e.target.value;
    if (v === +e.target.dataset.own) delete draft[_uuSlot].builds; else draft[_uuSlot].builds = v;
    saveDraft();
    _uoUpdateBadge();
  });
  // #179: no Elite upgrade — the cost fields have nothing to price.
  document.getElementById("uo-no-elite")?.addEventListener("change", e => {
    if (!draft[_uuSlot]) return;
    if (e.target.checked) draft[_uuSlot].no_elite = true; else delete draft[_uuSlot].no_elite;
    for (const r of _UO_EU) { const el = document.getElementById(`uo-eu-${r}`); if (el) el.disabled = e.target.checked; }
    saveDraft();
    _uoUpdateBadge();
    window._ttRelayout?.();          // the tree's Elite tile crosses out with it
  });
  document.getElementById("uo-bonus-add")?.addEventListener("click", _uoAddBonus);
  document.getElementById("btn-clear-overrides")
    ?.addEventListener("click", clearUUOverrides);
  document.getElementById("uu-overrides-body")
    ?.addEventListener("show.bs.collapse", () => document.getElementById("uo-chevron")?.classList.add("fa-rotate-180"));
  document.getElementById("uu-overrides-body")
    ?.addEventListener("hide.bs.collapse", () => document.getElementById("uo-chevron")?.classList.remove("fa-rotate-180"));
}

// ── Advanced flags ────────────────────────────────────────────────────────────

function _uaSetCheck(id, val) {
  const el = document.getElementById(id);
  if (el) el.checked = !!val;
}

// "Attack Ignores Armor" (#210): the Composite Bowman and the Leitis ship with
// it, so the box shows what the unit really has.  Ticked on a unit without it
// saves ignores_armor; unticked on one with it saves no_ignore_armor (the
// schema drops false flags, so "off" needs a key of its own); matching the
// unit's own saves nothing.
function _uaArmorBase() {
  const km = draft[_uuSlot]?.km_idx;
  return !!_uuCatalog.find(u => u.km_idx === km)?.ignores_armor;
}

function _uaArmorLoad() {
  const flags = draft[_uuSlot]?.advanced_flags || {};
  const show = () => _uaSetCheck("ua-ignores-armor",
    flags.ignores_armor || (_uaArmorBase() && !flags.no_ignore_armor));
  show();
  if (!_uuCatalogHasStats) loadUUCatalog().then(show);
}

function _uaArmorSave(checked) {
  const base = _uaArmorBase();
  _uaSave("no_ignore_armor", !checked && base ? true : null);
  _uaSave("ignores_armor", checked && !base ? true : null);
}

function _uaLoad() {
  // The first "Attack ignores armor" (key ignore_armor, retired 2026-09-18)
  // left the unit dealing 1 damage to everything.  Drop it from any saved civ
  // that still carries it; the working trait is "ignores_armor", a new key so
  // the old tick doesn't turn it on unasked.
  if (draft[_uuSlot]?.advanced_flags?.ignore_armor) {
    delete draft[_uuSlot].advanced_flags.ignore_armor;
    saveDraft();
  }
  const flags = draft[_uuSlot]?.advanced_flags || {};

  _uaSetCheck("ua-no-convert",   flags.no_convert);
  _uaSetCheck("ua-trample",      flags.trample);
  _uaArmorLoad();

  _uaSetCheck("ua-regen-hp", flags.regen_hp);
  document.querySelector(".ua-regen-inputs")?.classList.toggle("d-none", !flags.regen_hp);
  const ra = document.getElementById("ua-regen-amount");
  const ri = document.getElementById("ua-regen-interval");
  if (ra) ra.value = flags.regen_amount  ?? "";
  if (ri) ri.value = flags.regen_interval ?? "";

  // On hit (#133): damage over time and a slow.
  _uaSetCheck("ua-dot", flags.dot_damage);
  document.querySelector(".ua-dot-inputs")?.classList.toggle("d-none", !flags.dot_damage);
  const dd = document.getElementById("ua-dot-damage");
  const dsec = document.getElementById("ua-dot-secs");
  const dkind = document.getElementById("ua-dot-kind");
  if (dd) dd.value = flags.dot_damage ?? "";
  if (dsec) dsec.value = flags.dot_secs ?? "";
  if (dkind) dkind.value = flags.dot_kind || "poison";
  _uaSetCheck("ua-slow", flags.slow_pct);
  document.querySelector(".ua-slow-inputs")?.classList.toggle("d-none", !flags.slow_pct);
  const sp = document.getElementById("ua-slow-pct");
  const ssec = document.getElementById("ua-slow-secs");
  if (sp) sp.value = flags.slow_pct ?? "";
  if (ssec) ssec.value = flags.slow_secs ?? "";

  _uaLoadAura(flags.aura);
  _uaSetCheck("ua-gains", flags.age_gains);
  document.querySelector(".ua-gains-inputs")?.classList.toggle("d-none", !flags.age_gains);
  document.querySelectorAll(".ua-gain").forEach(el => { el.value = flags.age_gains?.[el.dataset.gain] ?? ""; });

  _uaSetCheck("ua-bonus-resist", flags.bonus_dmg_resist);
  document.querySelector(".ua-bonus-resist-inputs")?.classList.toggle("d-none", !flags.bonus_dmg_resist);
  const br = document.getElementById("ua-bonus-resist-pct");
  if (br) br.value = flags.bonus_dmg_resist ?? "";

  _uaSetCheck("ua-charge", flags.charge_pool);
  document.querySelector(".ua-charge-inputs")?.classList.toggle("d-none", !flags.charge_pool);
  const cp = document.getElementById("ua-charge-pool");
  const cr = document.getElementById("ua-charge-rate");
  if (cp) cp.value = flags.charge_pool ?? "";
  if (cr) cr.value = flags.charge_rate  ?? "";

  _uaSetCheck("ua-defense", flags.defense_charge);
  document.querySelector(".ua-defense-inputs")?.classList.toggle("d-none", !flags.defense_charge);
  const dk = document.getElementById("ua-defense-kind");
  const ds = document.getElementById("ua-defense-secs");
  if (dk) dk.value = flags.defense_charge || "melee";
  if (ds) { ds.value = flags.defense_recharge ?? ""; ds.placeholder = _UA_DEFENSE_SECS[dk?.value || "melee"]; }
  const dn = document.getElementById("ua-defense-stored");
  if (dn) { dn.value = flags.defense_stored ?? ""; dn.placeholder = _UA_DEFENSE_STORED[dk?.value || "melee"]; }

  _uaUpdateBadge();
}

function _uaClear() {
  if (!draft[_uuSlot]) return;
  delete draft[_uuSlot].advanced_flags;
  _uaLoad();
}

function _uaSave(key, val) {
  if (!draft[_uuSlot]) return;
  if (!draft[_uuSlot].advanced_flags) draft[_uuSlot].advanced_flags = {};
  if (val === null || val === false || val === "" || val === undefined)
    delete draft[_uuSlot].advanced_flags[key];
  else
    draft[_uuSlot].advanced_flags[key] = val;
  saveDraft();
  _uaUpdateBadge();
}

// Only count top-level traits (checkbox-gated), not sub-inputs like regen_amount.
const _UA_TOP_FLAGS = new Set(["no_convert","trample","ignores_armor","no_ignore_armor","regen_hp","bonus_dmg_resist","charge_pool","defense_charge",
                               "dot_damage","slow_pct","aura","age_gains"]);
// The vanilla recharge for each defensive charge: Iron Pagoda, Shrivamsha Rider.
const _UA_DEFENSE_SECS = { melee: 40, ranged: 4 };
const _UA_DEFENSE_STORED = { melee: 1, ranged: 5 };     // the game's (#158)

// The aura trait (#167, #170): the card aura's shape and options
// (custom_bonus.norm_aura, the custom-bonus catalog).
let _uaAuraCat = null;
async function _uaAuraCatalog() {
  if (!_uaAuraCat) {
    try { _uaAuraCat = await (await fetch("/api/builder/custom-bonus/catalog")).json(); }
    catch (_) { _uaAuraCat = { aura_stats: [], aura_affects: [] }; }
  }
  return _uaAuraCat;
}
const _UA_AURA_DEFAULT = { who: "own", stat: "speed", value: 10, affects: "camels", range: 8 };

async function _uaLoadAura(aura) {
  _uaSetCheck("ua-aura", aura);
  document.querySelector(".ua-aura-inputs")?.classList.toggle("d-none", !aura);
  if (!aura) return;
  const cat = await _uaAuraCatalog();
  const enemy = aura.who === "enemy";
  const who = document.getElementById("ua-aura-who");
  const st = document.getElementById("ua-aura-stat");
  const af = document.getElementById("ua-aura-affects");
  if (who) who.value = enemy ? "enemy" : "own";
  if (st) st.innerHTML = (cat.aura_stats || []).map(o =>
    `<option value="${o.id}"${o.id === aura.stat ? " selected" : ""}>${o.pct ? "% " : ""}${o.label}</option>`).join("");
  if (af) af.innerHTML = (cat.aura_affects || []).filter(o => !enemy || o.enemy).map(o =>
    `<option value="${o.id}"${o.id === aura.affects ? " selected" : ""}>${o.label}</option>`).join("");
  const v = document.getElementById("ua-aura-value"), r = document.getElementById("ua-aura-range");
  if (v) v.value = aura.value ?? "";
  if (r) r.value = aura.range ?? "";
  const sign = document.querySelector(".ua-aura-sign");
  if (sign) sign.textContent = enemy ? "−" : "+";
  const note = document.querySelector(".ua-aura-note");
  if (note) note.textContent = enemy
    ? "On enemies the amount is taken away. The game's own: Zhuge Liang slows nearby enemies by 10%. Only whole unit types and villager jobs can be reached."
    : "";
  // A pick the list no longer has (an enemy aura can't reach "Barracks units") falls to the first.
  if (af && af.value !== aura.affects && af.value) _uaSaveAura({ affects: af.value });
}

function _uaSaveAura(patch) {
  const cur = draft[_uuSlot]?.advanced_flags?.aura || { ..._UA_AURA_DEFAULT };
  const next = { ...cur, ...patch };
  if (next.who !== "enemy") delete next.who;
  _uaSave("aura", next);
  _uaLoadAura(next);
}

function _uaUpdateBadge() {
  const badge = document.getElementById("ua-badge");
  if (!badge) return;
  const flags = draft[_uuSlot]?.advanced_flags || {};
  const n = [..._UA_TOP_FLAGS].filter(k => flags[k]).length;
  if (n > 0) { badge.textContent = `${n} flag${n > 1 ? "s" : ""}`; badge.classList.remove("d-none"); }
  else        { badge.classList.add("d-none"); }
}

function _wireUUAdvanced() {
  document.getElementById("ua-no-convert")
    ?.addEventListener("change", e => _uaSave("no_convert", e.target.checked || null));
  document.getElementById("ua-trample")
    ?.addEventListener("change", e => _uaSave("trample", e.target.checked || null));
  document.getElementById("ua-ignores-armor")
    ?.addEventListener("change", e => _uaArmorSave(e.target.checked));
  document.getElementById("ua-regen-hp")?.addEventListener("change", e => {
    _uaSave("regen_hp", e.target.checked || null);
    document.querySelector(".ua-regen-inputs")?.classList.toggle("d-none", !e.target.checked);
  });
  document.getElementById("ua-regen-amount")
    ?.addEventListener("input", e => _uaSave("regen_amount", e.target.value ? Number(e.target.value) : null));
  document.getElementById("ua-regen-interval")
    ?.addEventListener("input", e => _uaSave("regen_interval", e.target.value ? Number(e.target.value) : null));

  // On hit: ticking writes the amounts shown (or the defaults: Curare's 5 over
  // 15 s, the White Feather Guard's 15% for 10 s); unticking clears them.
  document.getElementById("ua-dot")?.addEventListener("change", e => {
    const on = e.target.checked;
    _uaSave("dot_damage", on ? (Number(document.getElementById("ua-dot-damage")?.value) || 5) : null);
    _uaSave("dot_secs", on ? (Number(document.getElementById("ua-dot-secs")?.value) || 15) : null);
    _uaSave("dot_kind", on ? (document.getElementById("ua-dot-kind")?.value || "poison") : null);
    document.querySelector(".ua-dot-inputs")?.classList.toggle("d-none", !on);
    if (on) document.getElementById("ua-dot-damage")?.focus();
  });
  document.getElementById("ua-dot-damage")
    ?.addEventListener("input", e => { if (Number(e.target.value) > 0) _uaSave("dot_damage", Number(e.target.value)); });
  document.getElementById("ua-dot-secs")
    ?.addEventListener("input", e => _uaSave("dot_secs", Number(e.target.value) > 0 ? Number(e.target.value) : 15));
  document.getElementById("ua-dot-kind")
    ?.addEventListener("change", e => { if (document.getElementById("ua-dot")?.checked) _uaSave("dot_kind", e.target.value); });
  document.getElementById("ua-slow")?.addEventListener("change", e => {
    const on = e.target.checked;
    _uaSave("slow_pct", on ? (Number(document.getElementById("ua-slow-pct")?.value) || 15) : null);
    _uaSave("slow_secs", on ? (Number(document.getElementById("ua-slow-secs")?.value) || 10) : null);
    document.querySelector(".ua-slow-inputs")?.classList.toggle("d-none", !on);
    if (on) document.getElementById("ua-slow-pct")?.focus();
  });
  document.getElementById("ua-slow-pct")
    ?.addEventListener("input", e => { if (Number(e.target.value) > 0) _uaSave("slow_pct", Number(e.target.value)); });
  document.getElementById("ua-slow-secs")
    ?.addEventListener("input", e => _uaSave("slow_secs", Number(e.target.value) > 0 ? Number(e.target.value) : 10));

  // Grows each age (#160): ticking starts at +1 attack, the Scout's kind of gain.
  const _uaGains = () => {
    const g = {};
    document.querySelectorAll(".ua-gain").forEach(el => { const n = Math.round(Number(el.value)); if (n > 0) g[el.dataset.gain] = n; });
    return g;
  };
  document.getElementById("ua-gains")?.addEventListener("change", e => {
    const on = e.target.checked;
    const g = _uaGains();
    _uaSave("age_gains", on ? (Object.keys(g).length ? g : { attack: 1 }) : null);
    _uaLoad();
  });
  document.querySelectorAll(".ua-gain").forEach(el => el.addEventListener("change", () => {
    const g = _uaGains();
    _uaSave("age_gains", Object.keys(g).length ? g : null);
    _uaLoad();
  }));
  document.getElementById("ua-aura")?.addEventListener("change", e => {
    if (e.target.checked) _uaSaveAura({});
    else { _uaSave("aura", null); _uaLoadAura(null); }
  });
  document.getElementById("ua-aura-who")?.addEventListener("change", e => _uaSaveAura({ who: e.target.value }));
  document.getElementById("ua-aura-stat")?.addEventListener("change", e => _uaSaveAura({ stat: e.target.value }));
  document.getElementById("ua-aura-affects")?.addEventListener("change", e => _uaSaveAura({ affects: e.target.value }));
  document.getElementById("ua-aura-value")?.addEventListener("change", e => {
    if (Number(e.target.value) > 0) _uaSaveAura({ value: Math.round(Number(e.target.value)) });
  });
  document.getElementById("ua-aura-range")?.addEventListener("change", e => {
    if (Number(e.target.value) > 0) _uaSaveAura({ range: Math.round(Number(e.target.value)) });
  });

  document.getElementById("ua-bonus-resist")?.addEventListener("change", e => {
    const pct = Number(document.getElementById("ua-bonus-resist-pct")?.value) || 50;
    _uaSave("bonus_dmg_resist", e.target.checked ? pct : null);
    document.querySelector(".ua-bonus-resist-inputs")?.classList.toggle("d-none", !e.target.checked);
    if (e.target.checked) document.getElementById("ua-bonus-resist-pct")?.focus();
  });
  document.getElementById("ua-bonus-resist-pct")
    ?.addEventListener("input", e => _uaSave("bonus_dmg_resist", e.target.value ? Number(e.target.value) : null));

  document.getElementById("ua-charge")?.addEventListener("change", e => {
    if (e.target.checked && document.getElementById("ua-defense")?.checked) {
      // One charge per unit: the attack replaces the defence.
      _uaSave("defense_charge", null);
      _uaSave("defense_recharge", null);
      _uaSave("defense_stored", null);
      _uaSetCheck("ua-defense", false);
      document.querySelector(".ua-defense-inputs")?.classList.add("d-none");
    }
    if (e.target.checked) {
      _uaSave("charge_pool", Number(document.getElementById("ua-charge-pool")?.value) || 10);
      _uaSave("charge_rate", Number(document.getElementById("ua-charge-rate")?.value) || 0.25);
    } else {
      _uaSave("charge_pool", null);
      _uaSave("charge_rate", null);
    }
    document.querySelector(".ua-charge-inputs")?.classList.toggle("d-none", !e.target.checked);
    if (e.target.checked) document.getElementById("ua-charge-pool")?.focus();
  });
  document.getElementById("ua-charge-pool")
    ?.addEventListener("input", e => _uaSave("charge_pool", e.target.value ? Number(e.target.value) : null));
  document.getElementById("ua-charge-rate")
    ?.addEventListener("input", e => _uaSave("charge_rate", e.target.value ? Number(e.target.value) : null));

  document.getElementById("ua-defense")?.addEventListener("change", e => {
    if (e.target.checked && document.getElementById("ua-charge")?.checked) {
      _uaSave("charge_pool", null);
      _uaSave("charge_rate", null);
      _uaSetCheck("ua-charge", false);
      document.querySelector(".ua-charge-inputs")?.classList.add("d-none");
    }
    _uaSave("defense_charge", e.target.checked ? (document.getElementById("ua-defense-kind")?.value || "melee") : null);
    if (!e.target.checked) { _uaSave("defense_recharge", null); _uaSave("defense_stored", null); }
    document.querySelector(".ua-defense-inputs")?.classList.toggle("d-none", !e.target.checked);
  });
  document.getElementById("ua-defense-kind")?.addEventListener("change", e => {
    const ds = document.getElementById("ua-defense-secs");
    if (ds) ds.placeholder = _UA_DEFENSE_SECS[e.target.value];
    const dn = document.getElementById("ua-defense-stored");
    if (dn) dn.placeholder = _UA_DEFENSE_STORED[e.target.value];
    if (document.getElementById("ua-defense")?.checked) _uaSave("defense_charge", e.target.value);
  });
  document.getElementById("ua-defense-secs")
    ?.addEventListener("input", e => _uaSave("defense_recharge", Number(e.target.value) > 0 ? Number(e.target.value) : null));
  document.getElementById("ua-defense-stored")
    ?.addEventListener("input", e => _uaSave("defense_stored", Number(e.target.value) >= 1 ? Math.min(100, Math.round(Number(e.target.value))) : null));

  // Rotate chevron on collapse toggle
  document.getElementById("uu-advanced-body")
    ?.addEventListener("show.bs.collapse",  () => document.getElementById("ua-chevron")?.classList.add("fa-rotate-180"));
  document.getElementById("uu-advanced-body")
    ?.addEventListener("hide.bs.collapse",  () => document.getElementById("ua-chevron")?.classList.remove("fa-rotate-180"));
}

// ── The Dock's siege ship ─────────────────────────────────────────────────────
// It lives in the tree (2026-11-11; a Siege Ship picker before): the Cannon
// Galleon and its Elite are nodes like any other, and the Catapult Galleon,
// Dromon and Lou Chuan take their line's place (civ_appender.
// SIEGE_SHIP_REPLACEMENTS).  A seed from FULL.json (which has no Cannon
// Galleon) gets the standard Dock, as the picker's default gave: the Cannon
// Galleon and its Elite, no variant.  A civ's own template is taken as
// shipped, its variant over the Cannon Galleon some list beside it.
const _SIEGE_SHIPS = Object.freeze({ cg: 420, elite: 691, variants: [2633, 1795, 1948] });
// ── Unique units on the tech tree (the user, 2026-11-13) ─────────────────────
// The Unique Unit step's panels now live in the tree's side panel: the Castle's
// unique-unit tile edits draft.unique_unit, a second one at the Castle
// draft.second_uu (civ_appender._apply_second_uu).  The same panels serve both;
// _uuSlot says which.  They are moved in while a tile is open and parked back in
// their step when it closes, so nothing is built twice.
let _uuSlot = "unique_unit";
// The stat card is the tree pane's own now (#202); the step keeps it for no one.
const _UU_PARTS = ["uu-selected-panel", "uu-advanced-card"];
// Rows the pane has its own of: the name and look, and four traits — each
// box's own column, or the row itself.
const _UU_PANE_ROWS = [["uu-name-override", ".col-md-6"], ["uu-appearance-row", null], ["ua-no-convert", ".col-12"],
                       ["ua-gains", ".col-12"], ["ua-charge", ".col-12"], ["ua-defense", ".col-12"]];
const _uuHomes = {};                 // part id -> [parent, next sibling]
let _uuModal = null;

// A modal from the hidden wizard page, raised above the full-screen tree
// (inspector.js does the same for its unit picker).
function _uuRaise(el) {
  if (!el) return;
  if (el.parentElement !== document.body) document.body.appendChild(el);
  el.classList.add("tt-unit-picker");
  if (!el.dataset.raised) {
    el.dataset.raised = "1";
    el.addEventListener("show.bs.modal", () => document.body.classList.add("tt-picker-open"));
    el.addEventListener("hidden.bs.modal", () => document.body.classList.remove("tt-picker-open"));
  }
}

function _uuPickerModal() {
  if (_uuModal) return _uuModal;
  const el = document.createElement("div");
  el.className = "modal fade";
  el.id = "modal-uu-pick";
  el.tabIndex = -1;
  el.innerHTML = `<div class="modal-dialog modal-xl modal-dialog-centered modal-dialog-scrollable modal-fullscreen-lg-down">
      <div class="modal-content">
        <div class="modal-header"><div><h5 class="modal-title" id="uu-pick-title">Choose a unique unit</h5>
          <div class="small text-muted">Every unit keeps its in-game stats; a scenario unit with no Elite of its own gets a standard one.</div></div>
          <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div>
        <div class="modal-body" id="uu-pick-body"></div>
      </div></div>`;
  document.body.appendChild(el);
  // The step's search, filter, grid and legend, as they were.
  const body = el.querySelector("#uu-pick-body");
  const grid = document.getElementById("uu-grid");
  const search = document.getElementById("uu-search")?.closest(".row");
  for (const part of [search, document.getElementById("uu-stats-loading"), document.getElementById("uu-saved"),
                      grid, grid?.nextElementSibling]) {
    if (part) body.appendChild(part);
  }
  _uuRaise(el);
  _uuModal = new bootstrap.Modal(el);
  return _uuModal;
}

// Civ-level settings the tree's panels write (2.8.0: the Donjon's unique units).
window.efCiv = {
  get: key => draft[key],
  set(key, value) {
    if (value == null || value === "") delete draft[key]; else draft[key] = value;
    saveDraft();
  },
};

const _UU_TIER = ["base", "elite"];
window.efUU = {
  slot: () => _uuSlot,
  has: slot => draft[slot]?.km_idx != null,
  km: slot => draft[slot]?.km_idx,
  // #202: one tier's edits, as the tree pane reads a unit's.  The base's name
  // and look are the unique unit's own keys (the Elite is "Elite <name>", and
  // wears its look's Elite unless it has a look of its own).
  tierEdit(slot, n) {
    const uu = draft[slot] || {};
    const e = Object.assign({}, (uu.edits || {})[_UU_TIER[n]]);
    if (n === 0) {
      if ((uu.name || "").trim()) e.name = uu.name.trim();
      if (uu.appearance != null) e.appearance = uu.appearance;
      if (uu.appearance_civ) e.appearance_civ = uu.appearance_civ;
      if (uu.keep_projectile) e.keep_projectile = true;
    }
    return e;
  },
  setTierField(slot, n, field, value) {
    const uu = draft[slot];
    if (!uu) return;
    const off = value === null || value === undefined;
    if (n === 0 && field === "name") {
      uu.name = off ? "" : value;
      const box = document.getElementById("uu-name-override");
      if (box && slot === _uuSlot) box.value = uu.name;
    } else if (n === 0 && ["appearance", "appearance_civ", "keep_projectile"].includes(field)) {
      if (off) delete uu[field]; else uu[field] = value;
    } else if (field !== "skin") {                       // its civ versions aren't offered
      const edits = uu.edits || (uu.edits = {});
      const e = Object.assign({}, edits[_UU_TIER[n]]);
      if (off) delete e[field]; else e[field] = value;
      if (Object.keys(e).length) edits[_UU_TIER[n]] = e; else delete edits[_UU_TIER[n]];
      if (!Object.keys(edits).length) delete uu.edits;
    }
    saveDraft();
  },
  resetTier(slot, n) {
    const uu = draft[slot];
    if (!uu) return;
    if (uu.edits) delete uu.edits[_UU_TIER[n]];
    if (uu.edits && !Object.keys(uu.edits).length) delete uu.edits;
    if (n === 0) for (const f of ["appearance", "appearance_civ", "keep_projectile"]) delete uu[f];
    else delete uu.elite_upgrade;
    saveDraft();
  },
  // The Elite upgrade's price and time (civ_schema.norm_elite_upgrade: 0 keeps the game's).
  upgrade(slot) {
    const up = draft[slot]?.elite_upgrade;
    if (!up) return {};
    const out = {};
    if (up.cost && Object.values(up.cost).some(v => v)) out.cost = up.cost;
    if (up.time) out.time = up.time;
    return out;
  },
  setUpgrade(slot, field, value) {
    const uu = draft[slot];
    if (!uu) return;
    const up = Object.assign({ cost: { food: 0, wood: 0, stone: 0, gold: 0 }, time: 0 }, uu.elite_upgrade);
    if (field === "cost") up.cost = value || { food: 0, wood: 0, stone: 0, gold: 0 };
    else if (field === "time") up.time = value || 0;
    if (up.time || Object.values(up.cost).some(v => v)) uu.elite_upgrade = up; else delete uu.elite_upgrade;
    saveDraft();
  },
  unit: slot => _uuCatalog.find(u => u.km_idx === draft[slot]?.km_idx) || null,
  name(slot, n) {
    const u = this.unit(slot);
    if (!u) return n ? "" : (slot === "second_uu" ? "Second unique unit" : "Choose a unique unit");
    const own = (draft[slot].name || "").trim() || u.name;
    return n ? `Elite ${own}` : own;
  },
  image(slot) {
    const look = draft[slot]?.appearance;
    if (look != null) return `/api/unit-icon/${look}${_datQuery()}`;
    return this.unit(slot)?.icon || UU_PLACEHOLDER;
  },
  pick(slot) {
    _uuSlot = slot;
    if (!_uuCatalog.length) loadUUCatalogFast().then(renderUUGrid);
    document.getElementById("uu-search") && (document.getElementById("uu-search").value = "");
    const m = _uuPickerModal();
    document.getElementById("uu-pick-title").textContent =
      slot === "second_uu" ? "Choose a second unique unit" : "Choose your unique unit";
    _uuLoadSaved(true);
    renderUUGrid();
    m.show();
  },
  remove(slot) {
    delete draft[slot];
    saveDraft();
    window._ttRelayout?.();
  },
  // #179: the Elite upgrade switched off, from the panel's checkbox or a
  // Shift-click on the tree's Elite tile.
  noElite: slot => !!draft[slot]?.no_elite,
  toggleElite(slot) {
    if (!draft[slot]) return;
    if (draft[slot].no_elite) delete draft[slot].no_elite; else draft[slot].no_elite = true;
    saveDraft();
    if (slot === _uuSlot) {
      const box = document.getElementById("uo-no-elite");
      if (box) box.checked = !!draft[slot].no_elite;
      for (const r of _UO_EU) {
        const el = document.getElementById(`uo-eu-${r}`);
        if (el) el.disabled = !!draft[slot].no_elite;
      }
      _uoUpdateBadge();
    }
    window._ttRelayout?.();
  },
  // Show the panels for `slot` inside `host` (the tree's side panel).
  mount(host, slot) {
    _uuSlot = slot;
    _uuRaise(document.getElementById("modal-uu-appearance"));
    const pop = _getUUPopup();
    if (pop && pop.parentElement !== document.body) document.body.appendChild(pop);
    if (pop) pop.style.zIndex = 10080;
    for (const id of _UU_PARTS) {
      const el = document.getElementById(id);
      if (!el) continue;
      if (!_uuHomes[id]) _uuHomes[id] = [el.parentElement, el.nextSibling];
      host.appendChild(el);
    }
    // The step's own header row (icon, name, "Change unit") is the tree's head now.
    document.querySelector("#uu-selected-panel > hr")?.classList.add("d-none");
    document.querySelector("#uu-selected-panel > h6")?.classList.add("d-none");
    document.querySelector("#uu-selected-panel > .d-flex.align-items-center.gap-3")?.classList.add("d-none");
    for (const [id, box] of _UU_PANE_ROWS) {
      const el = document.getElementById(id);
      (box ? el?.closest(box) : el)?.classList.add("d-none");
    }
    _uuFillPanel();
    // The step loaded the stats ("Default: ..." under each box); now the tree does.
    if (!_uuCatalogHasStats) loadUUCatalog().then(() => {
      if (host.contains(document.getElementById("uu-selected-panel"))) _uuFillPanel();
    }).catch(console.error);
  },
  // Put them back before the side panel is redrawn or closed.
  unmount() {
    for (const id of [..._UU_PARTS].reverse()) {          // a part's home sibling may be the next part
      const el = document.getElementById(id), home = _uuHomes[id];
      if (el && home && el.parentElement !== home[0]) home[0].insertBefore(el, home[1]);
    }
    _uuSlot = "unique_unit";
  },
};

function _withSiegeShip(units, seed) {
  const cg = id => id === _SIEGE_SHIPS.cg || id === _SIEGE_SHIPS.elite;
  if (seed) {
    return [...units.filter(id => !cg(id) && !_SIEGE_SHIPS.variants.includes(id)), _SIEGE_SHIPS.cg, _SIEGE_SHIPS.elite];
  }
  return _SIEGE_SHIPS.variants.some(id => units.includes(id)) ? units.filter(id => !cg(id)) : units;
}

// Mutual-exclusivity group: only one of {50,69} may be selected at a time.
// Thirisadai (298) may coexist with one member of this group.
const _EXCLUSIVE_SHIP_GROUP = new Set([50, 69]);

function showToast(message) {
  const body = document.getElementById("wizard-toast-body");
  const el   = document.getElementById("wizard-toast");
  if (!body || !el) return;
  body.textContent = message;
  bootstrap.Toast.getOrCreateInstance(el, { delay: 6000 }).show();
}

// ── Effect-command meter ──────────────────────────────────────────────────────
// The game crashes at startup when one Effect holds more than ~189 commands.
// The tech tree and team bonus effects grow with the civ and can't be split, so
// the meter shows the larger of the two, counted by /api/builder/command-count
// from a real build (~3 s) after each change settles.  Every .ef-meter on the
// page (the bottom bar, the tech tree's toolbar) shows the same state.
window.efMeter = (() => {
  const LIMIT = 189, NEAR = 160;
  let state = { status: "idle", tree: null, team: null, soft: 185 };
  let timer = null, seq = 0;

  function level() {
    const n = Math.max(state.tree ?? 0, state.team ?? 0);
    return n > state.soft ? "over" : n >= NEAR ? "near" : "ok";
  }

  function render() {
    const has = state.tree !== null;
    const n = has ? Math.max(state.tree, state.team) : 0;
    document.querySelectorAll(".ef-meter").forEach(el => {
      el.hidden = state.status === "no_dat";
      if (!el.firstChild) {
        el.type = "button";
        el.innerHTML = `<span class="ef-meter-label">Commands</span>
          <span class="ef-meter-track"><span class="ef-meter-fill"></span>
          <span class="ef-meter-text"></span></span>`;
        el.addEventListener("click", openExplainer);
      }
      el.dataset.level = has ? level() : "ok";
      el.classList.toggle("is-counting", state.status === "counting");
      el.querySelector(".ef-meter-fill").style.width = `${Math.min(100, n / LIMIT * 100)}%`;
      el.querySelector(".ef-meter-text").textContent =
        has ? `${n} / ${LIMIT}` : state.status === "error" ? "?" : "counting…";
      el.title = has ? `Effect commands — tech tree ${state.tree}, team bonus ${state.team}. Click for details.`
                     : "Effect commands. Click for details.";
      el.setAttribute("aria-label", has ? `Effect commands: ${n} of ${LIMIT}` : "Effect commands");
    });
    const card = document.getElementById("ef-crash-card");
    if (card) {
      card.classList.toggle("d-none", !(has && level() === "over"));
      const what = card.querySelector("[data-ef-what]");
      if (what) what.textContent = state.tree >= state.team
        ? `tech tree needs ${state.tree}` : `team bonuses need ${state.team}`;
    }
  }

  async function count() {
    timer = null;
    if (!draft.dat_path) { state.status = "no_dat"; render(); return; }
    const mine = ++seq;
    state.status = "counting";
    render();
    try {
      const r = await fetch("/api/builder/command-count", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ draft, dat_path: draft.dat_path }),
      }).then(res => res.json());
      if (mine !== seq || r.status === "stale") return;     // a newer count is coming
      if (r.status === "ok") state = { status: "ok", tree: r.tree, team: r.team, soft: r.soft_limit };
      else state.status = r.status === "no_dat" ? "no_dat" : "error";
    } catch {
      if (mine === seq) state.status = "error";
    }
    render();
  }

  function changed() {
    clearTimeout(timer);
    timer = setTimeout(count, 600);
  }

  function openExplainer() {
    let dlg = document.getElementById("ef-meter-dialog");
    if (!dlg) {
      dlg = document.createElement("dialog");
      dlg.id = "ef-meter-dialog";
      dlg.className = "ef-meter-dialog";
      document.body.appendChild(dlg);
      dlg.addEventListener("click", e => { if (e.target === dlg) dlg.close(); });
    }
    const row = (name, v, note) => `<tr><td>${name}</td><td class="text-end fw-semibold">${v ?? "…"}</td>
      <td class="small text-muted">${note}</td></tr>`;
    dlg.innerHTML = `<form method="dialog">
      <h5><i class="fa-solid fa-gauge-high me-2"></i>Effect commands</h5>
      <p>Age of Empires II stores every bonus and every tech tree as an <em>effect</em>: a list of
        commands such as "disable the Paladin" or "+1 attack for the Knight". If any one effect holds
        more than about <strong>${LIMIT}</strong> commands, the game crashes at startup, before the main
        menu, with no error message.</p>
      <p>Two of your civ's effects grow as you build it, and can't be split:</p>
      <table class="table table-sm ef-meter-table"><tbody>
        ${row("Tech tree", state.tree, "about one per node you turn off, plus unlocks for opt-in units and techs")}
        ${row("Team bonus", state.team, "every team bonus you pick, merged into one")}
      </tbody></table>
      <p class="small">Civ bonus cards and custom unique techs split themselves when they get big, so they
        never count here. The bar shows the larger of the two.</p>
      <p class="small">The count comes from a real build of your civ against your own game files, a few
        seconds after each change. It's exact to within a command or two: the final number depends a little
        on which civ yours replaces in the mod.</p>
      <p class="small mb-3"><strong>Over the limit?</strong> Turn some tech tree nodes back on, or drop a team
        bonus. You can still save and share the civ either way, for example to get help debugging it.</p>
      <div class="text-end"><button class="btn btn-primary">Got it</button></div>
    </form>`;
    dlg.hidden = false;      // opening the tech tree hides every body child, this one included
    dlg.showModal();
  }

  return { changed, render, count };
})();
document.addEventListener("DOMContentLoaded", () => window.efMeter.count());

// ── Back to top, for the long card lists ─────────────────────────────────────
// The bonus, team bonus and unique tech grids scroll inside themselves and run
// to dozens of rows.  Once one is scrolled past its first screenful, a button
// just outside its bottom-right corner takes it back to the top.  It is fixed
// to the window (kept on screen when the grid's bottom is below it) and a
// child of the grid's step, so it hides with the step.
function _wireBackToTop(grid) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "ef-back-top";
  btn.title = "Back to the top of the list";
  btn.setAttribute("aria-label", btn.title);
  btn.innerHTML = '<i class="fa-solid fa-arrow-up" aria-hidden="true"></i>';
  btn.addEventListener("click", () => grid.scrollTo({ top: 0, behavior: "smooth" }));
  grid.insertAdjacentElement("afterend", btn);
  const place = () => {
    const r = grid.getBoundingClientRect();
    const show = r.height > 0 && grid.scrollTop > grid.clientHeight && r.top < innerHeight - 60;
    btn.classList.toggle("is-shown", show);
    if (!show) return;
    const size = btn.offsetWidth || 40, gap = 10;
    const outside = r.right + gap + size <= document.documentElement.clientWidth - 8;
    btn.style.left = `${outside ? r.right + gap : r.right - size - gap}px`;
    btn.style.top  = `${Math.min(r.bottom - size, innerHeight - size - 16)}px`;
  };
  grid.addEventListener("scroll", place, { passive: true });
  addEventListener("scroll", place, { passive: true });
  addEventListener("resize", place);
}
document.addEventListener("DOMContentLoaded", () => document.querySelectorAll(".bonus-grid").forEach(_wireBackToTop));

// ── Tech tree ─────────────────────────────────────────────────────────────────

// The side panel's upgrade numbers need one ~15 s build per set of cards;
// start it when the tech tree step opens, so it is usually done by the time a
// node is clicked.  The server keeps the result, and ignores a repeat.
function warmTreeSteps() {
  if (!draft.dat_path) return;
  fetch("/api/builder/tree-steps", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ draft, dat_path: draft.dat_path }),
  }).catch(() => {});
}

// The tree's side panel (aoe2techtree/js/inspector.js) reads these.
window.getTreeEdits = () => ({ unit_edits: draft.unit_edits || {}, tech_edits: draft.tech_edits || {},
                               added_lines: draft.added_lines || [],
                               building_upgrades: draft.building_upgrades || [] });
window.getDatPath = () => draft.dat_path || "";
window.getDraft = () => draft;

// KM's main.js calls this when the user clicks "Save Tech Tree"; `edits` is the
// side panel's {unit_edits, tech_edits} (civ_overrides._apply_unit_edits).
window.setTechTree = function (localtree, edits) {
  if (edits) {
    draft.unit_edits = edits.unit_edits || {};
    draft.tech_edits = edits.tech_edits || {};
    draft.added_lines = edits.added_lines || [];
    draft.building_upgrades = edits.building_upgrades || [];
  }
  draft.tree = {
    units:     localtree[0],
    buildings: localtree[1],
    techs:     localtree[2],
  };
  // The tree owns the "Unlock ..." bonuses — re-derive rather than diff, so a
  // template swap can't leave a unit's bonus behind after the unit is gone.
  if (_deriveUnlockBonuses()) renderBonusGrid();
  saveDraft();
  updateTreeSummary();
};

function updateTreeSummary() {
  const t = draft.tree;
  if (!t || !t.units) return;
  document.getElementById("tt-summary").classList.remove("d-none");
  document.getElementById("tt-count-units").textContent     = t.units.length;
  document.getElementById("tt-count-buildings").textContent = t.buildings.length;
  document.getElementById("tt-count-techs").textContent     = t.techs.length;
  document.getElementById("btn-open-tree-label").textContent = "Edit Tech Tree";
  updateUUSummary();
}

async function populateTtTemplates() {
  try {
    const res  = await fetch("/api/builder/techtree/civs");
    const civs = await res.json();
    const sel  = document.getElementById("tt-template-select");

    // Prepend "current draft" option if user already has a tree
    if (draft.tree && draft.tree.units) {
      const curr = document.createElement("option");
      curr.value = "_current";
      curr.textContent = "— Continue editing current tree —";
      sel.insertBefore(curr, sel.firstChild);
      sel.value = "_current";
    }

    civs.forEach(name => {
      const o  = document.createElement("option");
      o.value  = name;
      o.textContent = name;
      sel.appendChild(o);
    });
  } catch (e) {
    console.warn("Could not load techtree civ list:", e);
  }
}

// Civ-unique buildings.  They are in the "full" union tree because some civ
// owns them, and each is a node the editor draws since 2.8.0 (the Krepost,
// Donjon, Feitoria, Caravanserai and Harbor; the Fortified Church and Pasture
// before) — opt-in, so a blank civ never starts with one.  (Before 2.8.0 a
// card granted most of them, and a seed holding one lit up a building the DAT
// refused: the phantom Feitoria, issue #31.)
//
// Fish Trap (199) is deliberately NOT in this set.  It is also a node-less
// "building" in the union data, but 53 civs have it — it is standard equipment,
// and dropping it would quietly take Fish Traps away from every new civ.
const _CIV_UNIQUE_BUILDING_IDS = new Set([
  1021,  // Feitoria           — Portuguese
  1189,  // Harbor             — Malay
  1251,  // Krepost            — Bulgarians (bonus 93)
  1665,  // Donjon             — Sicilians
  1754,  // Caravanserai       — Hindustanis, Persians
  1806,  // Fortified Church   — Armenians, Georgians
  1889,  // Pasture            — Khitans
]);

// Strip the regional half of every mutually-exclusive swap from the union tree,
// plus everything a blank civ has no way to have asked for.  Shared by the
// "full" template button and the empty-draft seed below so the two can't drift
// apart.
//
// A named civ template is deliberately NOT filtered through here — the Mapuche
// really do have the Champi line, and the Portuguese really do have a Feitoria.
// `everything` is the "Everything" template: every unit line, both sides of
// each shared button (the extras go to the building's page 2), with the techs
// those lines own.  Buildings stay the base set either way — a Folwark IS a
// Mill, a Settlement is the Mill and all three camps — and civ-unique
// buildings stay with their cards (user's call, 2026-10-19).
function _filterFullTree(data, everything = false) {
  const regUnits = typeof _REGIONAL_UNIT_IDS     !== 'undefined' ? _REGIONAL_UNIT_IDS     : new Set();
  const regBldgs = typeof _REGIONAL_BUILDING_IDS !== 'undefined' ? _REGIONAL_BUILDING_IDS : new Set();
  // Techs owned by a regional unit line.  The line itself is filtered out just
  // below as a regional unit, so keeping its tech would seed a blank civ with
  // Cranequins and no Mounted Crossbowman to research it on.
  const regTechs = typeof _REGIONAL_LINE_TECH_IDS !== 'undefined' ? _REGIONAL_LINE_TECH_IDS : new Set();

  // Units behind an "Unlock ..." card (Bolas Rider, Xianbei Raider, ...).  They
  // have no tree node either, so leaving them in the seed is what pre-ticks a
  // handful of Unlock cards on a brand-new civ.  Sourced from
  // /api/builder/meta, which mirrors civ_appender._UNLOCK_UNIT_BONUSES, so this
  // list cannot drift from the backend's.
  const unlockUnits = _cardOnlyUnits;

  return {
    units:     _withSiegeShip((data.units || []).filter(id => (everything || !regUnits.has(id)) && !unlockUnits.has(id)), true),
    buildings: (data.buildings || []).filter(id => !regBldgs.has(id)
                                                && !_CIV_UNIQUE_BUILDING_IDS.has(id)),
    techs:     (data.techs     || []).filter(id => everything || !regTechs.has(id)),
  };
}

// A brand-new draft starts with the full tree rather than an empty one.  Empty
// was the default for no better reason than "the user hasn't chosen yet", but a
// civ that never visits Step 2 then builds with every node disabled.  Starting
// wide open means skipping the step yields a playable civ.
async function _seedFullTreeIfEmpty() {
  const t = draft.tree || {};
  if ((t.units || []).length || (t.buildings || []).length || (t.techs || []).length) return;
  try {
    const res  = await fetch("/api/builder/techtree?civ=full");
    if (!res.ok) return;
    draft.tree = _filterFullTree(await res.json());
    saveDraft();
  } catch (e) {
    console.warn("Could not seed the default tech tree:", e);
  }
}

document.getElementById("btn-open-tree").addEventListener("click", async () => {
  const templateVal = document.getElementById("tt-template-select").value;

  // New SE architecture: showTechtree(civName, [[units],[buildings],[techs]], relativepath)
  // The civ name drives which per-civ layout JSON to load.
  // The initialTree drives which nodes start enabled.
  const union = templateVal === "full" || templateVal === "everything";
  let civName    = (union || templateVal === "_current") ? "Full" : templateVal;
  let treeToLoad = null;  // null → showTechtree uses the civ's own defaults

  if (draft.tree && draft.tree.units && templateVal === "_current") {
    // Continue editing the user's existing selection (keep their layout civ if possible)
    treeToLoad = [draft.tree.units, draft.tree.buildings, draft.tree.techs];
  } else if (templateVal !== "_current") {
    try {
      const url = union
        ? "/api/builder/techtree?civ=full"
        : `/api/builder/techtree?civ=${encodeURIComponent(templateVal)}`;
      const res  = await fetch(url);
      const data = await res.json();
      // The "full" template is the union of every civ, so it contains BOTH sides
      // of every regional swap (Militia line *and* Champi line, camps *and*
      // Settlement).  The wide-open tree starts on the standard side and the
      // regional options are opt-in — a camp and its Settlement exclude each
      // other; unit lines no longer do, the extras just go to page 2.
      //
      // A real civ template must be taken at face value: the Mapuche genuinely
      // have the Champi line and no Militia line, the Wei genuinely have Hei
      // Guang Cavalry and no Knights.  Filtering those out was giving South
      // American and Chinese templates a tech tree they can't actually have.
      if (union) {
        const full = _filterFullTree(data, templateVal === "everything");
        treeToLoad = [full.units, full.buildings, full.techs];
      } else {
        treeToLoad = [_withSiegeShip(data.units || [], false), data.buildings, data.techs];
      }
    } catch (e) {
      alert("Failed to load tech tree data. Please try again.");
      return;
    }
  }

  window.showTechtree(civName, treeToLoad, "/static");
});

// ── Bootstrap: fetch meta & restore draft ────────────────────────────────────

// The civ lists come from the player's game; the draft's own path (step 1's
// Game Files) wins over detection, so a game that wasn't auto-detected still
// gets its real list once the player points at it.
function _metaUrl() {
  return draft.dat_path ? `/api/builder/meta?dat_path=${encodeURIComponent(draft.dat_path)}`
                        : "/api/builder/meta";
}

let _rosterFromGame = true;
function _showRosterNotice(fromGame) {
  _rosterFromGame = !!fromGame;
  document.getElementById("roster-notice")?.classList.toggle("d-none", _rosterFromGame);
}

// After step 1's path checks out: if the civ lists came from our copy, reload
// them from the game and redraw what depends on them.
async function _refreshCivRoster() {
  if (_rosterFromGame) return;
  try {
    const meta = await (await fetch(_metaUrl())).json();
    if (!meta.roster_from_game) return;
    window._metaCivs = meta.civs;
    _sceneNames      = meta.scene_names     || {};
    _sceneArtIndex   = meta.scene_art_index || {};
    populateSelect("wonder-select", meta.civs, draft.wonder, DEFAULT_OPTION_LABEL,
                   o => SCENE_SLOTS.wonder.name(o.value));
    populateSelect("castle-select", meta.civs, draft.castle, DEFAULT_OPTION_LABEL,
                   o => `${o.label} Castle`);
    populateVoiceSelect(meta.voices, draft.language);
    renderScene();
    _showRosterNotice(true);
  } catch (e) { /* keep the lists we have */ }
}

async function init() {
  try {
    const res  = await fetch(_metaUrl());
    const meta = await res.json();
    _showRosterNotice(meta.roster_from_game);
    loadHeroCatalog();   // background: the review step names the hero from it

    window._metaArchitectures = meta.architectures;
    window._metaCivs          = meta.civs;
    window._metaScouts        = meta.starting_scouts || [];
    window._metaMonks         = meta.monk_skins      || [];
    window._metaMonasteries   = meta.monastery_skins || [];
    window._metaFlags         = meta.waypoint_flags  || [];
    window._metaUnitSkins     = meta.unit_skins      || {};
    window._artVersion        = meta.art_version     || "";
    window._treeVersion       = meta.tree_version    || 3;   // retired_cards.TREE_VERSION
    // Retired unit cards are not mirrored from the tree any more: the tree is
    // their home.  _cardOnlyUnits still keeps their units out of a new civ's seed.
    _retiredCardIds           = new Set((meta.retired_cards || []).map(Number));
    _cardOnlyUnits            = new Set([...Object.values(meta.unlock_bonuses || {}).flat(),
                                          ...(meta.seed_excluded_units || [])].map(Number));
    _unlockBonusUnits         = Object.fromEntries(Object.entries(meta.unlock_bonuses || {})
                                  .filter(([k]) => !_retiredCardIds.has(Number(k))));
    _unlockReplaces           = meta.unlock_replaces || {};
    // A draft with no tree yet (new civ, or one saved before this defaulted to
    // full) gets the wide-open tree before anything reads draft.tree.
    await _seedFullTreeIfEmpty();
    await _retireCards();

    // Reconcile drafts saved before the unlock bonuses existed (or edited in
    // another tab) so the bonus list matches the tree from the first render.
    if (_deriveUnlockBonuses()) saveDraft();

    _sceneNames    = meta.scene_names     || {};
    _archRepCivs   = meta.arch_rep_civs   || {};
    _sceneArtIndex = meta.scene_art_index || {};

    // Architecture is no longer a required choice — it defaults to the same set
    // civ_appender would have used, and the scene shows it immediately.
    if (!draft.architecture) {
      draft.architecture = DEFAULT_ARCHITECTURE;
      saveDraft();
    }

    populateSelect("arch-select", meta.architectures, draft.architecture, null,
                   o => `${o.label}`);
    populateSelect("wonder-select", meta.civs, draft.wonder, DEFAULT_OPTION_LABEL,
                   o => SCENE_SLOTS.wonder.name(o.value));
    populateSelect("castle-select", meta.civs, draft.castle, DEFAULT_OPTION_LABEL,
                   o => `${o.label} Castle`);
    populateVoiceSelect(meta.voices, draft.language);
    populateScoutSelect(meta.starting_scouts || [], draft.starting_scout);
    populateSelect("monk-select", meta.monk_skins || [], draft.monk_skin,
                   SCENE_SLOTS.monk_skin.defaultLabel);
    populateSelect("monastery-select", meta.monastery_skins || [], draft.monastery_skin_building,
                   DEFAULT_OPTION_LABEL);
    populateSelect("flag-select", meta.waypoint_flags || [], draft.waypoint_flag, DEFAULT_OPTION_LABEL);
    _populateUnitSkins(meta.unit_skins || {});
    // Cold, the meta answers without them (it never waits on the game file):
    // ask for them on their own, which does.
    if (!Object.keys(meta.unit_skins || {}).length) {
      fetch(`/api/builder/unit-skins${_datQuery()}`).then(r => r.ok ? r.json() : {}).then(skins => {
        if (skins && !skins.error && Object.keys(skins).length) { _populateUnitSkins(skins); renderScene(); }
      }).catch(() => {});
    }
    _drawFlagPreview();

    bindScene();
    const agesSel = document.getElementById("building-ages-select");
    if (agesSel) {
      const v = draft.building_ages;
      agesSel.value = !_buildingAgePlan(v) ? "" : typeof v === "string" ? v : "custom";
      _showBuildingAgesCustom(agesSel.value === "custom");
    }
    renderScene();
    _scoutCustomDraw();          // its button shows when the unit is customised

    // Restore text fields
    if (draft.alias)   document.getElementById("civ-name").value    = draft.alias;
    if (draft.tagline) document.getElementById("civ-tagline").value  = draft.tagline;
    const shareDesc = document.getElementById("civ-share-desc");
    if (shareDesc) shareDesc.value = draft.share_description || "";

    // Restore emblem preview
    if (draft.emblem) renderEmblemPreview(draft.emblem);

  } catch (err) {
    console.error("Failed to load builder metadata:", err);
  }

  // ── Game Files (DAT path) ──────────────────────────────────────────────────
  const datInput = document.getElementById("dat-path-input");
  const ctInput  = document.getElementById("civtechtrees-path-input");
  const datStatus = document.getElementById("dat-detect-status");

  // Parses the DAT and renders the pickers' preview stills in the background.
  // With no path the server warms whatever game it detects (_resolve_dat_path).
  function _prewarmDat(datPath) {
    const q = datPath ? `?dat_path=${encodeURIComponent(datPath)}` : "";
    fetch(`/api/builder/prewarm${q}`).catch(() => {});
  }

  async function detectDat() {
    datStatus.textContent = "Detecting…";
    datStatus.className   = "form-text text-muted";
    try {
      const r = await fetch("/api/builder/detect-dat");
      const d = await r.json();
      if (d.found) {
        datInput.value = d.dat_path;
        ctInput.value  = d.civtechtrees_path;
        draft.dat_path          = d.dat_path;
        draft.civtechtrees_path = d.civtechtrees_path;
        saveDraft();
        datStatus.textContent = "✓ Auto-detected";
        datStatus.className   = "form-text text-success";
        _prewarmDat(draft.dat_path);
        _refreshCivRoster();
      } else {
        datStatus.innerHTML   = "Not auto-detected — enter path manually.<br>"
          + "<small>Steam: <code>…/Steam/steamapps/common/AoE2DE/resources/_common/dat/empires2_x2_p1.dat</code><br>"
          + "Microsoft Store: <code>C:\\Program Files\\WindowsApps\\Microsoft.MSPhoenix_[version]\\resources\\_common\\dat\\empires2_x2_p1.dat</code></small>";
        datStatus.className   = "form-text text-warning";
      }
    } catch {
      datStatus.textContent = "Detection failed.";
      datStatus.className   = "form-text text-danger";
    }
  }

  // Restore saved paths from draft; if blank, auto-detect
  if (draft.dat_path)          datInput.value = draft.dat_path;
  if (draft.civtechtrees_path) ctInput.value  = draft.civtechtrees_path;
  // A path carried in from a saved draft can be stale (moved install, another
  // machine), so confirm it rather than assuming.  Nothing there → auto-detect.
  if (draft.dat_path) validateDatPath(draft.dat_path);
  else detectDat();

  // Check a hand-typed path and SAY whether it worked.  Auto-detection only
  // knows the default install locations, so anyone with Steam on a second drive
  // types this by hand — and used to get no feedback at all: the path was saved,
  // prewarm fired and its answer discarded, and the status line still read
  // "Not auto-detected".  A correct path was indistinguishable from a wrong one.
  async function validateDatPath(path) {
    if (!path) { datStatus.textContent = ""; return; }
    datStatus.textContent = "Checking…";
    datStatus.className   = "form-text text-muted";
    try {
      const r = await fetch(`/api/builder/validate-dat?dat_path=${encodeURIComponent(path)}`);
      const d = await r.json();
      if (d.ok) {
        // The server may have resolved a folder to the file inside it.
        if (d.dat_path && d.dat_path !== path) {
          datInput.value = d.dat_path;
          draft.dat_path = d.dat_path;
        }
        if (d.civtechtrees_path && !ctInput.value) {
          ctInput.value = d.civtechtrees_path;
          draft.civtechtrees_path = d.civtechtrees_path;
        }
        saveDraft();
        datStatus.textContent = d.reason
          ? `✓ Found the DAT (${d.size_mb} MB) — ${d.reason}`
          : `✓ Game files found (${d.size_mb} MB)`;
        datStatus.className = d.reason ? "form-text text-warning" : "form-text text-success";
        _prewarmDat(draft.dat_path);
        _refreshCivRoster();
      } else {
        datStatus.textContent = `✕ ${d.reason}`;
        datStatus.className   = "form-text text-danger";
        _prewarmDat("");     // a stale saved path: warm the game the server finds
      }
    } catch (e) {
      datStatus.textContent = `Could not check that path: ${e.message}`;
      datStatus.className   = "form-text text-danger";
    }
  }

  datInput.addEventListener("change", () => {
    draft.dat_path = datInput.value.trim();
    saveDraft();
    validateDatPath(draft.dat_path);
  });
  ctInput.addEventListener("change", () => {
    draft.civtechtrees_path = ctInput.value.trim();
    saveDraft();
  });
  document.getElementById("btn-detect-dat").addEventListener("click", () => {
    draft.dat_path = "";
    draft.civtechtrees_path = "";
    datInput.value = "";
    ctInput.value  = "";
    detectDat();
  });

  // Wire UU search + filter + stat overrides
  document.getElementById("uu-search").addEventListener("input", renderUUGrid);
  document.getElementById("uu-filter-type").addEventListener("change", renderUUGrid);
  _wireUUOverrides();
  _wireUUAdvanced();

  document.getElementById("uu-name-override").addEventListener("input", e => {
    if (!draft[_uuSlot]) return;
    draft[_uuSlot].name = e.target.value.trim();
    saveDraft();
  });
  // The tree's tiles carry the name.
  document.getElementById("uu-name-override").addEventListener("change", () => window._ttRelayout?.());
  document.getElementById("uu-description").addEventListener("input", e => {
    if (!draft[_uuSlot]) return;
    draft[_uuSlot].description = e.target.value;
    saveDraft();
  });

  await populateTtTemplates();
  updateTreeSummary();

  // Fast catalog load (no stats) — so the grid is ready immediately when the
  // user navigates to step 4. Stats arrive separately via prewarm + loadUUCatalog().
  loadUUCatalogFast().then(() => {
    if (draft.unique_unit?.km_idx != null) {
      selectUU(draft.unique_unit.km_idx);
    }
  });

  Promise.all([loadBonusCatalog(), loadUTCatalog(), loadCardSources()]).then(() => {
    // Restore UT panels if user had already filled them in a previous session
    if (draft.castle_ut)   initUTPanel(6);
    if (draft.imperial_ut) initUTPanel(7);
    // Render category filter pills
    const _getBonusQ = () => (document.getElementById("bonus-search")?.value || "").toLowerCase();
    const _getTeamQ  = () => (document.getElementById("team-bonus-search")?.value || "").toLowerCase();
    _renderCatPills("bonus-cat-pills",      _bonusCatFilter, () => _filterBonusGrid(_getBonusQ()),
                    _BONUS_CATEGORIES, "bonus-search", ["civ"]);
    _renderCatPills("team-bonus-cat-pills", _teamCatFilter,  () => _filterTeamBonusGrid(_getTeamQ()),
                    _BONUS_CATEGORIES, "team-bonus-search", ["team"]);
    // Wire search inputs to filter the grids
    document.getElementById("bonus-search")
      .addEventListener("input", e => _filterBonusGrid(e.target.value.toLowerCase()));
    document.getElementById("team-bonus-search")
      .addEventListener("input", e => _filterTeamBonusGrid(e.target.value.toLowerCase()));
    // Populate grids (restores any saved bonuses)
    renderBonusGrid();
    renderTeamBonusGrid();
  });
  wireCustomBonusPicker();
  _watchStickyNav();

  // If loading a filled draft, unlock all step dots immediately so the user
  // can jump directly to any step without clicking through the whole wizard
  if (draft.alias && (
    draft.bonuses?.length ||
    draft.custom_bonuses?.length ||
    draft.team_bonuses?.length ||
    draft.custom_team_bonuses?.length ||
    draft.unique_unit?.km_idx != null ||
    draft.castle_ut?.vanilla_km_idx != null ||
    draft.castle_ut?.effects?.length ||
    draft.imperial_ut?.vanilla_km_idx != null ||
    draft.imperial_ut?.effects?.length
  )) {
    maxStep = TOTAL_STEPS;
  }

  showStep(1);
}

init();
