/*
 * Adapted from SiegeEngineers/aoe2techtree (MIT License)
 * Modifications: removed standalone web-app scaffolding; added showTechtree()
 * embed API and canEdit=3 toggle mode for the civbuilder wizard.
 */

let data = {};
let parentConnections;
let focusedNodeId = null;

const PADDING = 20;
const PADDING_BETWEEN_COLUMNS = 10;
const TOP_PADDING = 20;

// ── Wizard embed state ────────────────────────────────────────────────────────
let _imgroot  = '/static/aoe2techtree/img';
let _treeroot = '/static/aoe2techtree/data/trees';
let _locroot  = '/static/aoe2techtree/data/locales';
let _canEdit  = false;
// localtree: mirrors draft.tree format (three plain arrays of integer IDs)
let _localtree = { units: [], buildings: [], techs: [] };
let _currentCivName = null;
// Reverse map: node_id → [civName, ...] — built once after data loads
let _nodeIdToCivs = {};
// node_id (number) → units_techs item — rebuilt each time civ() renders
let _nodeIndex = {};
let _successorIndex = {};
// building_id → [units_techs items] — for cascade-disable when a building is toggled off
let _buildingItems = {};
// item.id → building object — fallback for highlight path when parentConnections has no entry
let _itemToBuilding = {};

// Buildings that are always enabled and can never be toggled (Town Center, House)
const HARD_ALWAYS_ON_BUILDINGS = new Set([109, 621]);

// Resource drop-off buildings.  Always on *unless* a regional building that
// replaces them is selected (see _REGIONAL_BUILDING_SWAPS below).
const _CAMP_BUILDING_IDS = new Set([68, 562, 584]);   // Mill, Lumber Camp, Mining Camp

// Farm's home when no regional replacement is active: a child of the Mill.
const _FARM_STANDARD = { building_id: 68, id: 'Building_50_68', link_id: 68 };

// Some layouts drop a camp entirely because a regional building replaced it —
// POLES.json has no Mill column at all, only a Folwark.  Switching such a civ
// back to the standard camps needs the column recreated, so keep a definition
// of each.  Field-for-field copies of the columns in FULL.json.
const _CAMP_NODE_DEFS = {
    68: {
        age_id: 1, building_id: 68, building_in_new_column: false,
        building_upgraded_from_id: -1, help_string_id: 105157,
        id: 'Building_68_68', link_id: null, link_node_type: 'BuildingTech',
        name: 'Mill', name_string_id: 14157, node_id: 68,
        node_status: 'ResearchedCompleted', node_type: 'BuildingTech',
        picture_index: 19, row: 0, use_type: 'Building',
    },
    562: {
        age_id: 1, building_id: 562, building_in_new_column: null,
        building_upgraded_from_id: -1, help_string_id: 105464,
        id: 'Building_562_562', link_id: null, link_node_type: 'BuildingTech',
        name: 'Lumber Camp', name_string_id: 14464, node_id: 562,
        node_status: 'ResearchedCompleted', node_type: 'BuildingTech',
        picture_index: 40, row: 0, use_type: 'Building',
    },
    584: {
        age_id: 1, building_id: 584, building_in_new_column: null,
        building_upgraded_from_id: -1, help_string_id: 105487,
        id: 'Building_584_584', link_id: null, link_node_type: 'BuildingTech',
        name: 'Mining Camp', name_string_id: 14487, node_id: 584,
        node_status: 'ResearchedCompleted', node_type: 'BuildingTech',
        picture_index: 39, row: 0, use_type: 'Building',
    },
};

// ── Regional unit lines ──────────────────────────────────────────────────────
// Each group is ONE building button shared by two or more unit lines.  These
// used to be mutually exclusive — the engine drew one line per cell — until
// the build learned to move the rest to the building's second page
// (2026-09-26).  What remains is which line a blank civ starts with, and which
// techs belong to a line.
//
// This was a two-sided `a`/`b` pair table until Viking Sagas (2026-09-22) made
// two of the groups three-way — the Mounted Crossbowman joined the Archery
// Range's button 3 and the Varangian Guard the Barracks' button 4.  N lines is
// the honest shape; a pair was only ever the case that had come up so far.
//
//   standard: the line a blank civ keeps.  Every other line is opt-in and is
//             excluded from "Enable All".
//   techs:    research nodes that exist ONLY for this line and must leave with
//             it.  Cranequins upgrades the Mounted Crossbowman and nothing
//             else, so it cannot outlive the unit that owns it.
const _REGIONAL_GROUPS = [
    { bldg: 12, lines: [
        { name: "Militia line", ids: [74, 75, 77, 473, 567], standard: true },
        { name: "Champi line",  ids: [2550, 2588, 2552, 2554] },
    ] },
    { bldg: 101, lines: [
        { name: "Knight line",       ids: [38, 283, 569], standard: true },
        { name: "Hei Guang Cavalry", ids: [1944, 1946] },
    ] },
    { bldg: 49, lines: [
        { name: "Mangonel line", ids: [280, 550, 588], standard: true },
        { name: "Rocket Cart",   ids: [1904, 1907] },
    ] },
    { bldg: 49, lines: [
        { name: "Battering Ram line",    ids: [1258, 422, 548], standard: true },
        { name: "Armored Elephant line", ids: [1744, 1746] },
    ] },
    // Archery Range button 3.  The Mounted Crossbowman replaces the Cavalry
    // Archer for 15 mostly-European civs; no civ in the game has both.
    { bldg: 87, lines: [
        { name: "Cavalry Archer line",      ids: [39, 474], standard: true },
        { name: "Elephant Archer line",     ids: [873, 875] },
        { name: "Mounted Crossbowman line", ids: [2700, 2701], techs: [1452] },
    ] },
    // Barracks button 4 — regional shock infantry.  The Fire Lancer is the
    // default side: five civs field one (Chinese, Jurchens, Khitans, Koreans,
    // Vietnamese) against the Eagle's two (Aztecs, Mayans).  The Varangian
    // Guard joined with Viking Sagas — Byzantines and the four Viking civs
    // field it.
    { bldg: 12, lines: [
        { name: "Fire Lancer line",     ids: [1901, 1903], standard: true },
        { name: "Eagle Warrior line",   ids: [751, 753, 752] },
        { name: "Varangian Guard line", ids: [2703, 2704] },
    ] },
    // Dock button 8.  Viking Sagas made the Longship regional — the Vikings,
    // Danes, Saxons and Varangians field it in place of the Demolition line —
    // so it left the bonus cards (card 51, retired) for the tree.
    { bldg: 45, lines: [
        { name: "Demolition line", ids: [1104, 527, 528], standard: true },
        { name: "Longship line",   ids: [250, 533] },
    ] },
];

// Derived rather than hand-listed: the two drifted apart once already, and a
// line added above with no matching entry here would silently reappear in
// "Enable All".
const _REGIONAL_UNIT_IDS = new Set(
    _REGIONAL_GROUPS.flatMap(g => g.lines.filter(l => !l.standard))
                    .flatMap(l => l.ids));
// Line-owned techs are opt-in for the same reason their unit is: handing a
// blank civ Cranequins with no Mounted Crossbowman to put it on is worse than
// not offering it.
const _REGIONAL_LINE_TECH_IDS = new Set(
    _REGIONAL_GROUPS.flatMap(g => g.lines).flatMap(l => l.techs || []));

// ── Bonus-mirrored units ─────────────────────────────────────────────────────
// Regional / second unique units whose make-avail tech is locked to its owner
// civ (tech.civ, not the tech-tree effect), so the backend has to reassign the
// whole tech chain for them to work.  That reassignment is the matching
// "Unlock ..." civ bonus, which the wizard *derives* from this tree — ticking a
// node here adds the bonus, unticking removes it.  So these toggle normally;
// the set exists only to explain the link in the hover hint, and to keep them
// out of "Enable All" (they are opt-in extras, and two of them share the
// Archery Range's Cavalry Archer button).  Keep in sync with
// civ_appender._UNLOCK_UNIT_BONUSES.
const _BONUS_CONTROLLED_UNITS = new Set([
    2569, 2571,   // Bolas Rider
    1952,         // Xianbei Raider
    1911,         // Grenadier
    1974,         // Jian Swordsman
    2586, 2587,   // Temple Guard
    2582, 2584,   // Ibirapema Warrior
    1962,         // War Chariot
    1923,         // Mounted Trebuchet
    1751, 1753,   // Shrivamsha Rider
    1811,         // Warrior Priest
    1750,         // Thirisadai
    1793,         // Legionary
    1813,         // Savar
]);

// The Dock's siege ship is the tree's (2026-11-11; the wizard's Siege Ship
// picker before): the Cannon Galleon and its Elite toggle like any node, and the
// Catapult Galleon, Dromon and Lou Chuan are nodes of their own beside it since
// 2.8.0 (_DOCK_SHIP_COLUMNS; a replacement of its node before).
// Every shipped layout reserves the same Dock cells: the Cannon Galleon and its
// elite in the last column, the civ's variant in column 1 row 7.  FULL.json has
// them stripped, so the two are put back at render time instead of editing 54
// layout files; a layout's own variant node goes, as the replacement draws it.
const _DOCK_BUILDING_ID = 45;
// role → the cell the shipped layouts normally use.  420 and 691 are their
// own roles; the three variants share the single 'variant' cell.
const _SIEGE_SHIP_CELLS = { 420: [6, 6], 691: [6, 7], variant: [1, 7] };
const _SIEGE_VARIANT_IDS = [2633, 1795, 1948];
const _SIEGE_SHIP_IDS = new Set([420, 691, ..._SIEGE_VARIANT_IDS]);
const _SIEGE_SHIP_NODES = {
    420: {
        age_id: 4, building_id: 45, building_in_new_column: null,
        building_upgraded_from_id: null, grid: null, help_string_id: 105287,
        id: 'Unit_420_45', link_id: null, link_node_type: 'BuildingTech',
        name: 'Cannon Galleon', name_string_id: 14287, node_id: 420,
        node_status: 'ResearchRequired', node_type: 'Unit', picture_index: 55,
        row: 6, use_type: 'Unit',
    },
    691: {
        age_id: 4, building_id: 45, building_in_new_column: null,
        building_upgraded_from_id: null, grid: null, help_string_id: 105573,
        id: 'Unit_691_45', link_id: 420, link_node_type: 'Unit',
        name: 'Elite Cannon Galleon', name_string_id: 14573, node_id: 691,
        node_status: 'NotAvailable', node_type: null, picture_index: 298,
        row: 7, use_type: 'Unit',
    },
    2633: {
        age_id: 4, building_id: 45, building_in_new_column: null,
        building_upgraded_from_id: null, grid: null, help_string_id: 105572,
        id: 'Unit_2633_45', link_id: null, link_node_type: 'BuildingTech',
        name: 'Catapult Galleon', name_string_id: 14572, node_id: 2633,
        node_status: 'ResearchedCompleted', node_type: 'RegionalUnit',
        picture_index: 591, row: 7, use_type: 'Unit',
    },
    1795: {
        age_id: 4, building_id: 45, building_in_new_column: null,
        building_upgraded_from_id: null, grid: null, help_string_id: 105055,
        id: 'Unit_1795_45', link_id: null, link_node_type: 'BuildingTech',
        name: 'Dromon', name_string_id: 14055, node_id: 1795,
        node_status: 'ResearchedCompleted', node_type: 'RegionalUnit',
        picture_index: 406, row: 7, use_type: 'Unit',
    },
    1948: {
        age_id: 4, building_id: 45, building_in_new_column: null,
        building_upgraded_from_id: null, grid: null, help_string_id: 105601,
        id: 'Unit_1948_45', link_id: null, link_node_type: 'BuildingTech',
        name: 'Lou Chuan', name_string_id: 14601, node_id: 1948,
        node_status: 'ResearchedCompleted', node_type: 'RegionalUnit',
        picture_index: 431, row: 7, use_type: 'Unit',
    },
};

// The Dock's unique ships (2.8.0, the user 2026-12-12): nodes of their own,
// off by default and never in "Enable All" or a new civ's seed, as the Siege
// Workshop's variants are.  The Turtle Ship and Caravel were cards (retired
// into the tree on 2026-11-11, but only the Dock's "+" offered them); the
// Thirisadai builds its Unlock card (_BONUS_CONTROLLED_UNITS); the siege ship
// variants stand beside the Cannon Galleon rather than replacing it — a tree
// may hold both, and the build puts the second on page 2.  Each column is
// appended to the Dock, in this order, wherever the layout had them.
const _DOCK_SHIP_COLUMNS = [[831, 832], [1004, 1006], [1750], [2633], [1795], [1948]];
const _OPTIN_SHIP_IDS = new Set([831, 832, 1004, 1006]);
const _shipNode = (id, name, nameSid, pic, age, link) => ({
    age_id: age, building_id: 45, building_in_new_column: null,
    building_upgraded_from_id: null, grid: null, help_string_id: nameSid + 91000,
    id: `Unit_${id}_45`, link_id: link, link_node_type: link ? 'UniqueUnit' : 'BuildingTech',
    name, name_string_id: nameSid, node_id: id, node_status: 'ResearchedCompleted',
    node_type: 'UniqueUnit', picture_index: pic, row: age === 3 ? 4 : 6, use_type: 'Unit',
});
const _DOCK_SHIP_NODES = {
    831: _shipNode(831, 'Turtle Ship', 14731, 116, 3, null),             // KOREANS.json
    832: _shipNode(832, 'Elite Turtle Ship', 14732, 491, 4, 831),
    1004: _shipNode(1004, 'Caravel', 14132, 198, 3, null),               // PORTUGUESE.json
    1006: _shipNode(1006, 'Elite Caravel', 14133, 497, 4, 1004),
    1750: _shipNode(1750, 'Thirisadai', 14435, 387, 4, null),            // DRAVIDIANS.json
    ...Object.fromEntries(_SIEGE_VARIANT_IDS.map(id => [id, { ..._SIEGE_SHIP_NODES[id], row: 6 }])),
};
const _DOCK_SHIP_IDS = new Set(Object.keys(_DOCK_SHIP_NODES).map(Number));

// ── Regional building swaps ──────────────────────────────────────────────────
// A regional building replaces one or more of the standard resource camps and
// absorbs their techs into a single column (this is how the Settlement, Folwark
// and Mule Cart work in the shipped trees).  The swap is applied to whatever
// layout is loaded, so each one is reachable from *any* starting template —
// including the wide-open "Full" tree — instead of only from the handful of civ
// layouts that happen to ship the column.
//
// Two swaps can be active at once as long as they replace different camps: the
// Folwark takes over the Mill while the Mule Cart takes over the Lumber and
// Mining Camps, so those combine.  The Settlement takes all three, so it
// conflicts with both.  Selecting a swap evicts whatever overlaps it.
//
// standard_columns describes the layout when the swap is OFF: for each replaced
// building, the columns of tech node_ids it owns (top-to-bottom within a column).
// Folding a regional column back reads this map; unfolding it reads the live
// layout, so a template that already has the column (Mapuche) round-trips.
//
// farm: where the Farm node hangs when this swap owns the Mill.  Swaps that
// don't touch the Mill leave it null and the Farm stays put.
const _STD_CAMP_COLUMNS = {
    562: [[202, 203, 221]],           // Double-Bit Axe → Bow Saw → Two-Man Saw
    68:  [[14, 13, 12]],              // Horse Collar → Heavy Plow → Crop Rotation
    584: [[55, 182], [278, 279]],     // Gold Mining / Stone Mining + shaft upgrades
};
const _REGIONAL_BUILDING_SWAPS = [
    {
        id: 2556,
        label: 'Settlement',
        replaced_label: 'Mill, Lumber Camp and Mining Camp',
        replaces: [562, 68, 584],
        standard_columns: _STD_CAMP_COLUMNS,
        // Settlement re-roots Farm as its own column linked to the Settlement.
        farm: { building_id: 50, id: 'Building_50_50', link_id: 2556 },
        // Node used when the loaded layout has no column of its own.
        // Field-for-field copy of Building_2556_2556 from MAPUCHE.json.
        node: {
            age_id: 1, building_id: 2556, building_in_new_column: false,
            building_upgraded_from_id: -1, help_string_id: 105509,
            id: 'Building_2556_2556', link_id: null, link_node_type: 'BuildingTech',
            name: 'Settlement', name_string_id: 14509, node_id: 2556,
            node_status: 'ResearchedCompleted', node_type: 'RegionalBuilding',
            picture_index: 98, row: 0, use_type: 'Building',
        },
    },
    {
        id: 1734,
        label: 'Folwark',
        replaced_label: 'Mill',
        replaces: [68],
        standard_columns: _STD_CAMP_COLUMNS,
        // The Folwark absorbs the Farm as a child column (as the Poles have it).
        farm: { building_id: 1734, id: 'Building_50_1734', link_id: 1734 },
        // Copy of Building_1734_1734 from POLES.json.
        node: {
            age_id: 1, building_id: 1734, building_in_new_column: null,
            building_upgraded_from_id: -1, help_string_id: 105581,
            id: 'Building_1734_1734', link_id: null, link_node_type: 'BuildingTech',
            name: 'Folwark', name_string_id: 14581, node_id: 1734,
            node_status: 'ResearchedCompleted', node_type: 'UniqueBuilding',
            picture_index: 86, row: 0, use_type: 'Building',
        },
    },
    {
        id: 1808,
        label: 'Mule Cart',
        replaced_label: 'Lumber Camp and Mining Camp',
        replaces: [584, 562],
        standard_columns: _STD_CAMP_COLUMNS,
        farm: null,                       // doesn't touch the Mill
        // Copy of Building_1808_1808 from ARMENIANS.json.
        node: {
            age_id: 1, building_id: 1808, building_in_new_column: false,
            building_upgraded_from_id: -1, help_string_id: 105045,
            id: 'Building_1808_1808', link_id: null, link_node_type: 'BuildingNonTech',
            name: 'Mule Cart', name_string_id: 14045, node_id: 1808,
            node_status: 'ResearchedCompleted', node_type: 'RegionalBuilding',
            picture_index: 89, row: 0, use_type: 'Building',
        },
    },
];
// The Fortified Church (#171) in the Monastery's place, as the Armenians and
// Georgians have it: the Monastery's Monk and techs move under it, and the
// build runs card 316 for it (civ_appender._UPGRADE_ONLY_BUILDINGS).  Not a
// camp, so the Monastery can still be switched off on its own.
const _MONASTERY = 104, _FORTIFIED_CHURCH = 1806;
_REGIONAL_BUILDING_SWAPS.push({
    id: _FORTIFIED_CHURCH,
    label: 'Fortified Church',
    replaced_label: 'Monastery',
    replaces: [_MONASTERY],
    // The Monastery's columns in FULL.json.
    standard_columns: { [_MONASTERY]: [[125], [46, 45], [316, 233], [319, 230], [441, 438], [439], [231], [252]] },
    farm: null,
    // Copy of Building_1806_1806 from ARMENIANS.json.
    node: {
        age_id: 3, building_id: 1806, building_in_new_column: null,
        building_upgraded_from_id: -1, help_string_id: 105038,
        id: 'Building_1806_1806', link_id: null, link_node_type: 'BuildingTech',
        name: 'Fortified Church', name_string_id: 14038, node_id: 1806,
        node_status: 'ResearchedCompleted', node_type: 'RegionalBuilding',
        picture_index: 88, row: 4, use_type: 'Building',
    },
});
// Where the Monastery goes back in a layout that has none (the Armenians' and
// Georgians' have only the church).  FULL.json's.
const _MONASTERY_NODE = {
    age_id: 3, building_id: 104, building_in_new_column: null,
    building_upgraded_from_id: -1, help_string_id: 105138,
    id: 'Building_104_104', link_id: null, link_node_type: 'BuildingTech',
    name: 'Monastery', name_string_id: 14138, node_id: 104,
    node_status: 'ResearchedCompleted', node_type: 'BuildingTech',
    picture_index: 10, row: 4, use_type: 'Building',
};
// The Donjon (2.8.0, the user 2026-12-12) replaces the tower line, as the
// Sicilians have it: no Watch Tower, Guard Tower or Keep, and no Guard Tower or
// Keep upgrade at the University (drop_techs).  Arrowslits stays.  The build
// gives it the Watch Tower's villager button (civ_appender._donjon_tower_button).
// The tower columns hold nothing, so nothing moves.
_REGIONAL_BUILDING_SWAPS.push({
    id: 1665,
    label: 'Donjon',
    replaced_label: 'Watch Tower, Guard Tower and Keep',
    replaces: [79, 234, 235],
    drop_techs: [140, 63],
    standard_columns: {},
    farm: null,
    // Copy of Building_1665_1665 from SICILIANS.json, on the towers' row.
    node: {
        age_id: 1, building_id: 1665, building_in_new_column: null,
        building_upgraded_from_id: -1, help_string_id: 105544,
        id: 'Building_1665_1665', link_id: null, link_node_type: 'BuildingTech',
        name: 'Donjon', name_string_id: 14544, node_id: 1665,
        node_status: 'ResearchedCompleted', node_type: 'UniqueBuilding',
        picture_index: 84, row: 0, use_type: 'Building',
    },
});
// The Harbor (2.8.0) in the Dock's place from the start, as the Malay have it
// after Thalassocracy: the Dock's ships and techs move under it (the build
// upgrades the Dock into it, civ_appender._apply_harbor).  No layout ships one.
_REGIONAL_BUILDING_SWAPS.push({
    id: 1189,
    label: 'Harbor',
    replaced_label: 'Dock',
    replaces: [45],
    standard_columns: {},
    farm: null,
    node: {
        age_id: 1, building_id: 1189, building_in_new_column: null,
        building_upgraded_from_id: -1, help_string_id: -1,
        id: 'Building_1189_1189', link_id: null, link_node_type: 'BuildingTech',
        name: 'Harbor', name_string_id: -1, node_id: 1189,
        node_status: 'ResearchedCompleted', node_type: 'UniqueBuilding',
        picture_index: 56, row: 0, use_type: 'Building',
    },
});
const _REGIONAL_BUILDING_IDS = new Set(_REGIONAL_BUILDING_SWAPS.map(s => s.id));

// Civ-unique buildings beside the others (2.8.0): the Krepost after the
// Castle (it trains the unique units, and takes any unit as a line), the
// Feitoria and Caravanserai after the Market — one or the other, as they share
// the villager's button.  Copies of each one's node in its civ's layout.
const _KREPOST = 1251, _FEITORIA = 1021, _CARAVANSERAI = 1754, _DONJON = 1665;
const _UNIQUE_BUILDINGS = [
    { after: 82, node: {
        age_id: 3, building_id: 1251, building_in_new_column: null, building_upgraded_from_id: -1,
        help_string_id: 105349, id: 'Building_1251_1251', link_id: null, link_node_type: 'BuildingTech',
        name: 'Krepost', name_string_id: 14349, node_id: 1251, node_status: 'ResearchedCompleted',
        node_type: 'UniqueBuilding', picture_index: 55, row: 4, use_type: 'Building' } },
    { after: 84, node: {
        age_id: 4, building_id: 1021, building_in_new_column: null, building_upgraded_from_id: -1,
        help_string_id: 105159, id: 'Building_1021_1021', link_id: null, link_node_type: 'BuildingTech',
        name: 'Feitoria', name_string_id: 14159, node_id: 1021, node_status: 'ResearchedCompleted',
        node_type: 'UniqueBuilding', picture_index: 53, row: 6, use_type: 'Building' } },
    { after: 84, node: {
        age_id: 4, building_id: 1754, building_in_new_column: null, building_upgraded_from_id: -1,
        help_string_id: 105440, id: 'Building_1754_1754', link_id: null, link_node_type: 'BuildingTech',
        name: 'Caravanserai', name_string_id: 14440, node_id: 1754, node_status: 'ResearchedCompleted',
        node_type: 'RegionalBuilding', picture_index: 87, row: 6, use_type: 'Building' } },
];
const _ONE_OF_BUILDINGS = [[_FEITORIA, _CARAVANSERAI]];

// ── Utility ───────────────────────────────────────────────────────────────────

function loadJson(file, callback) {
    const xobj = new XMLHttpRequest();
    xobj.overrideMimeType('application/json');
    xobj.open('GET', file, true);
    xobj.onreadystatechange = function () {
        if (xobj.readyState === 4 && xobj.status === 200) {
            callback(JSON.parse(xobj.responseText));
        }
    };
    xobj.send(null);
}

// Node labels are centred on a card barely wider than the icon, so a long name
// with nowhere to break runs over its neighbours.  The game's own strings carry
// a <br> where they expect the break.
const _NAME_WRAP_AT = 17;

function formatName(name) {
    if (name === undefined || name === null) return '?';
    // Keep <br>\n as a plain \n so SVG.js creates two tspan lines for long names.
    // Strip the HTML tag but preserve the newline character.
    const out = name.replace(/<br\s*\/?>\n?/gi, '\n').trim();
    if (out.includes('\n') || out.length < _NAME_WRAP_AT) return out;

    // No break supplied and too long to fit.  Every name this hits today came
    // with Viking Sagas — "Mounted Crossbowman" and "Clerical Recruitment";
    // every pre-existing long name already carries its own <br>, so this is a
    // fallback, not a second wrapping policy.  Break at the space closest to
    // the middle so the two lines come out as even as possible.
    let best = -1;
    for (let i = out.indexOf(' '); i !== -1; i = out.indexOf(' ', i + 1)) {
        if (best === -1 || Math.abs(i - out.length / 2) < Math.abs(best - out.length / 2)) {
            best = i;
        }
    }
    return best === -1 ? out : out.slice(0, best) + '\n' + out.slice(best + 1);
}

function resetHighlightPath() {
    unhighlightPath();
    if (focusedNodeId) highlightPath(focusedNodeId);
}

function unhighlightPath() {
    SVG.find('.node.is-highlight, .connection.is-highlight')
        .each((el) => el.removeClass('is-highlight'));
    document.querySelectorAll('[id$="_bg"]').forEach(el => {
        el.removeAttribute('stroke');
        el.removeAttribute('stroke-width');
    });
}

function highlightPath(caretId) {
    const visited = new Set();
    recurse(caretId);
    function recurse(caretId) {
        if (visited.has(caretId)) return;
        visited.add(caretId);
        SVG('#' + caretId).addClass('is-highlight');
        // Directly stroke the background rect — reliable in SVG where CSS outline may not render.
        const bg = document.getElementById(caretId + '_bg');
        if (bg) { bg.setAttribute('stroke', '#fff'); bg.setAttribute('stroke-width', '2'); }
        const parentIds = parentConnections.get(caretId);
        if (parentIds) {
            for (let parentId of parentIds) {
                const line = SVG(`#connection_${parentId}_${caretId}`);
                if (line) line.front().addClass('is-highlight');
                recurse(parentId);
            }
        } else {
            // No explicit connection in the layout (item stacked under another in the same
            // column with a now-broken chain). Climb to the owning building anyway.
            const building = _itemToBuilding[caretId];
            if (building) recurse(building.id);
        }
    }
}

function hideHelp() {
    focusedNodeId = null;
    const h = document.getElementById('helptext');
    if (h) h.style.display = 'none';
    resetHighlightPath();
}

function positionHelptext(caret, element_height, tree_height) {
    const helptext = document.getElementById('helptext');
    if (!helptext) return;
    helptext.style.display = 'block';
    positionHelptextBelow(caret, helptext, element_height, tree_height)
        || positionHelptextAbove(caret, helptext)
        || positionHelptextToLeftOrRight(caret, helptext, element_height);
}

function displayHelp(caretId, helpStringId, element_height, tree_height) {
    focusedNodeId = caretId;
    const helptextContent = document.getElementById('helptext__content');
    const helptextAdvancedStats = document.getElementById('helptext__advanced_stats');
    if (!helptextContent) return;
    const overlay = SVG(`#${caretId}_overlay`);
    const name   = overlay.data('name');
    const fullId = overlay.data('id').replace('_copy', '');
    const caret  = overlay.data('caret');
    helptextContent.innerHTML = getHelpText(name, fullId, helpStringId);
    if (helptextAdvancedStats) helptextAdvancedStats.innerHTML = getAdvancedStats(name, fullId);
    positionHelptext(caret, element_height, tree_height);
    resetHighlightPath();
}

function positionHelptextBelow(caret, helptext, element_height, tree_height) {
    let top = caret.y + element_height + document.getElementById('root').getBoundingClientRect().top;
    let helpbox = helptext.getBoundingClientRect();
    if (top + helpbox.height > tree_height) return false;
    let destX = caret.x - helpbox.width;
    let techtree = document.getElementById('techtree');
    if (destX < 0 || destX - techtree.scrollLeft < 0) destX = techtree.scrollLeft;
    helptext.style.top = top + 'px';
    helptext.style.left = destX + 'px';
    return true;
}

function positionHelptextAbove(caret, helptext) {
    let helpbox = helptext.getBoundingClientRect();
    let top = caret.y - helpbox.height + document.getElementById('root').getBoundingClientRect().top;
    if (top < 0) return false;
    let destX = caret.x - helpbox.width;
    let techtree = document.getElementById('techtree');
    if (destX < 0 || destX - techtree.scrollLeft < 0) destX = techtree.scrollLeft;
    helptext.style.top = top + 'px';
    helptext.style.left = destX + 'px';
    return true;
}

function positionHelptextToLeftOrRight(caret, helptext, element_height) {
    let helpbox = helptext.getBoundingClientRect();
    let destX = caret.x - helpbox.width;
    let techtree = document.getElementById('techtree');
    if (destX < 0 || destX - techtree.scrollLeft < 0) destX = caret.x + element_height;
    helptext.style.top = '0px';
    helptext.style.left = destX + 'px';
}

// ── Help text ─────────────────────────────────────────────────────────────────

function chargeText(type) {
    const names = {1:'Charge Attack:&nbsp;',2:'Charge Hit Points:&nbsp;',3:'Charged Area Attack:&nbsp;',
                   4:'Projectile Dodging:&nbsp;',5:'Melee Attack Blocking:&nbsp;',
                   6:'Charged Ranged Attack (type 1):&nbsp;',7:'Charged Ranged Attack (type 2):&nbsp;'};
    return names[type] || 'Unknown Charge:&nbsp;';
}

function splitTrait(trait) {
    const traits = [];
    for (let x of [1, 2, 4, 8, 16, 32, 64, 128]) { if ((trait & x) > 0) traits.push(x); }
    return traits;
}

function traitsIfDefined(trait, traitPiece) {
    if (trait === undefined || trait === 0) return false;
    const traitdescriptions = [];
    for (let t of splitTrait(trait)) {
        switch (t) {
            case 1: traitdescriptions.push('Garrison Unit'); break;
            case 2: traitdescriptions.push('Ship Unit'); break;
            case 4: traitdescriptions.push('Builds:&nbsp;' + data.strings[data.data['Building'][traitPiece]['LanguageNameId']]); break;
            case 8: traitdescriptions.push('Transforms into:&nbsp;' + data.strings[(data.data['Building'][traitPiece] || data.data['Unit'][traitPiece])['LanguageNameId']]); break;
            case 16: traitdescriptions.push('<abbr title="has auto-scout behaviour if placed at start">Scout Unit</abbr>'); break;
            default: traitdescriptions.push('Unknown Trait:&nbsp;' + trait);
        }
    }
    return traitdescriptions;
}


function getHelpText(name, fullId, helpStringId) {
    const trueHelpStringId = helpStringId - 79000;
    const items = fullId.split('_');
    const type = items[0];
    const id   = items[1];
    let text = data.strings[trueHelpStringId];
    if (text === undefined) return '?';
    text = text.replace(/\n/g, '');
    if (type === 'Tech') {
        text = text.replace(/(.+?\(.+?\))(.*)/m,
            '<p class="helptext__heading">$1</p><p class="helptext__desc">$2</p><p class="helptext__stats">&nbsp;</p>');
    } else if (type === 'Unit') {
        text = text.replace(/(.+?\(‹cost›\))(.+?)<i>\s*(.+?)<\/i>(.*)/m,
            '<p class="helptext__heading">$1</p><p class="helptext__desc">$2</p><p class="helptext__upgrade_info"><em>$3</em></p><p class="helptext__stats">$4</p>');
    } else if (type === 'Building') {
        text = text.replace(/<b><i>(.+?)<\/b><\/i>/m, '<b><em>$1</em></b>');
        if (text.indexOf('<i>') >= 0) {
            text = text.replace(/(.+?\(‹cost›\))(.+?)<i>\s*(.+?)<\/i>(.*)/m,
                '<p class="helptext__heading">$1</p><p class="helptext__desc">$2</p><p class="helptext__upgrade_info"><em>$3</em></p><p class="helptext__stats">$4</p>');
        } else {
            text = text.replace(/(.+?\(‹cost›\))(.*)<br>(.*)/m,
                '<p>$1</p><p>$2</p><p class="helptext__stats">$3</p>');
        }
    }
    text = text.replace(/<br>/g, '');
    if ((type === 'Unit') && id in data.data.unit_upgrades) {
        text = text.replace(/<p class="helptext__stats">/,
            '<h3>Upgrade</h3><p class="helptext__upgrade_cost">' + cost(data.data.unit_upgrades[id].Cost)
            + ' (' + data.data.unit_upgrades[id].ResearchTime + 's)<p><p class="helptext__stats">');
    }
    let meta = data.data[type][id];
    if (meta !== undefined) {
        let displayAttack = false;
        let ranged = meta.Range > 1;
        text = text.replace(/‹cost›/, cost(meta.Cost));
        text = text.replaceAll(/‹static_cost=([^,›]*),([^›]*)›/g,
            (_, resource, c) => `<span class="cost ${resource.toLowerCase()}" title="${c} ${resource}">${c}</span>`);
        let stats = [];
        if (text.match(/‹hp›/))                          stats.push('HP:&nbsp;' + meta.HP);
        if (text.match(/‹attack›/) && meta.Attack > 0) { stats.push('Attack:&nbsp;' + meta.Attack); displayAttack = true; }
        if (text.match(/‹[Aa]rmor›/))                    stats.push('Armor:&nbsp;' + meta.MeleeArmor);
        if (text.match(/‹[Pp]iercearmor›/))              stats.push('Pierce armor:&nbsp;' + meta.PierceArmor);
        if (text.match(/‹garrison›/))                    stats.push('Garrison:&nbsp;' + meta.GarrisonCapacity);
        if (text.match(/‹range›/) && displayAttack)      stats.push('Range:&nbsp;' + meta.Range);
        stats.push(ifDefinedAndGreaterZero(meta.MinRange, 'Min Range:&nbsp;'));
        stats.push(ifDefined(meta.LineOfSight, 'Line of Sight:&nbsp;'));
        stats.push(ifDefined(meta.Speed, 'Speed:&nbsp;'));
        stats.push(secondsIfDefined(meta.TrainTime, 'Build Time:&nbsp;'));
        stats.push(secondsIfDefined(meta.ResearchTime, 'Research Time:&nbsp;'));
        stats.push(ifDefined(meta.FrameDelay, 'Frame Delay:&nbsp;', ranged));
        stats.push(ifDefinedAndGreaterZero(meta.BlastWidth, 'Blast Radius:&nbsp;'));
        stats.push(traitsIfDefined(meta.Trait, meta.TraitPiece));
        stats.push(ifDefinedAndGreaterZero(meta.MaxCharge, chargeText(meta.ChargeType)));
        stats.push(ifDefinedAndGreaterZero(meta.RechargeRate, 'Recharge Rate:&nbsp;'));
        stats.push(secondsIfDefined(meta.RechargeDuration, 'Recharge Duration:&nbsp;'));
        if (displayAttack) {
            stats.push(secondsIfDefined(meta.AttackDelaySeconds, 'Attack Delay:&nbsp;', ranged));
            stats.push(secondsIfDefined(meta.ReloadTime, 'Reload Time:&nbsp;'));
        }
        stats.push(accuracyIfDefined(meta.AccuracyPercent, 'Accuracy:&nbsp;', ranged));
        stats.push(repeatableIfDefined(meta.Repeatable));
        text = text.replace(/<p class="helptext__stats">(.+?)<\/p>/,
            '<h3>Stats</h3><p>' + stats.filter(Boolean).join(', ') + '</p>');
    }
    return text;
}

function getAdvancedStats(name, fullId) {
    const items = fullId.split('_');
    const entitytype = items[0];
    const id = items[1];
    let meta = data.data[entitytype][id];
    if (meta === undefined) return '';
    let text = '';
    text += arrayIfDefinedAndNonEmpty(meta.Attacks, '<h3>Attacks</h3>');
    text += arrayIfDefinedAndNonEmpty(meta.Armours, '<h3>Armours</h3>');
    return text;
}

function ifDefined(value, prefix, alwaysDisplay = true) {
    if (value !== undefined && (alwaysDisplay || value > 0)) return ' ' + prefix + value;
    return '';
}
function secondsIfDefined(value, prefix, alwaysDisplay = true) {
    if (value !== undefined && (alwaysDisplay || value > 0)) return ' ' + prefix + toMaxFixed2(value) + 's';
    return '';
}
function toMaxFixed2(value) { return Math.round(value * 100) / 100; }
function accuracyIfDefined(value, prefix, alwaysDisplay) {
    if (value !== undefined && (alwaysDisplay || (0 < value && value < 100))) return ' ' + prefix + value + '%';
    return '';
}
function ifDefinedAndGreaterZero(value, prefix) {
    if (value !== undefined && value > 0) return ' ' + prefix + value;
    return '';
}
function arrayIfDefinedAndNonEmpty(attacks, prefix) {
    if (attacks !== undefined && attacks.length > 0) {
        const strings = attacks.map(a => `${a['Amount']} (${attackAndArmorClasses[a['Class']] || a['Class']})`);
        return prefix + '<p>' + strings.join(', ') + '</p>';
    }
    return '';
}
function repeatableIfDefined(value) {
    if (value !== undefined) return value ? 'Repeatable' : 'Not Repeatable';
    return '';
}
function cost(cost_object) {
    let value = '';
    if ('Food'  in cost_object) value += `<span class="cost food"  title="${cost_object.Food} Food">${cost_object.Food}</span>`;
    if ('Wood'  in cost_object) value += `<span class="cost wood"  title="${cost_object.Wood} Wood">${cost_object.Wood}</span>`;
    if ('Gold'  in cost_object) value += `<span class="cost gold"  title="${cost_object.Gold} Gold">${cost_object.Gold}</span>`;
    if ('Stone' in cost_object) value += `<span class="cost stone" title="${cost_object.Stone} Stone">${cost_object.Stone}</span>`;
    return value;
}

// ── Edit-mode helpers ─────────────────────────────────────────────────────────

function _useTypeKey(useType) {
    // Map use_type from tree JSON → localtree key
    if (useType === 'Unit')     return 'units';
    if (useType === 'Building') return 'buildings';
    if (useType === 'Tech')     return 'techs';
    return null;
}

function _isSelected(item) {
    // A building upgrade is drawn whether the civ has it or not (Revetments, so
    // players see it's there); on when it's among the edits' building_upgrades.
    if (item.bupgrade) return !item.bupgrade.off;
    // The Krepost's tiles while it stands; an Elite the panel (or a
    // Shift-click) switched off (#179).
    if (item.uu) {
        if ((item.building_id === _KREPOST || item.building_id === _DONJON)
                && !_localtree.buildings.includes(item.building_id)) return false;
        return !(item.uu.n === 1 && window.efUU?.noElite?.(item.uu.slot));
    }
    if (item.added || item.add || item.linked) return true;     // added lines are in by being there
    if (item.use_type === 'Building' && HARD_ALWAYS_ON_BUILDINGS.has(item.node_id)) return true;
    const key = _useTypeKey(item.use_type);
    if (!key) return true;  // unknown types treated as always-selected
    return _localtree[key].includes(item.node_id);
}

// ── Regional building swaps ──────────────────────────────────────────────────

// Every regional building the draft currently has selected.  More than one can
// be active at a time when they replace different camps (Folwark + Mule Cart).
function _activeBuildingSwaps() {
    return _REGIONAL_BUILDING_SWAPS.filter(s => _localtree.buildings.includes(s.id));
}

// The active swap that has taken over a given camp, if any.
function _swapOwningCamp(campId) {
    return _activeBuildingSwaps().find(s => s.replaces.includes(campId)) || null;
}

// Buildings that must be present in _localtree for the current variant.
function _forcedOnBuildings() {
    const forced = new Set(HARD_ALWAYS_ON_BUILDINGS);
    for (const id of _CAMP_BUILDING_IDS) {
        if (!_swapOwningCamp(id)) forced.add(id);
    }
    return forced;
}

function _dropBuilding(id) {
    const idx = _localtree.buildings.indexOf(id);
    if (idx !== -1) _localtree.buildings.splice(idx, 1);
}

function _addBuilding(id) {
    if (!_localtree.buildings.includes(id)) _localtree.buildings.push(id);
}

// The active swap that took this tech away (the Donjon: the Guard Tower and
// Keep upgrades), if any.
function _swapDroppingTech(item) {
    if (item.use_type !== 'Tech' || _localtree.techs.includes(item.node_id)) return null;
    return _activeBuildingSwaps().find(s => (s.drop_techs || []).includes(item.node_id)) || null;
}

// Give a swap's camps back and drop the regional building itself.
function _clearSwap(swap) {
    _dropBuilding(swap.id);
    for (const id of swap.replaces) _addBuilding(id);
    for (const t of swap.drop_techs || []) if (!_localtree.techs.includes(t)) _localtree.techs.push(t);
}

// Adopt a regional building, evicting any active swap that wants the same camps.
// Returns the label of whatever got evicted, for the toast.
function _applySwap(swap) {
    let evicted = null;
    for (const other of _activeBuildingSwaps()) {
        if (other.id === swap.id) continue;
        if (other.replaces.some(id => swap.replaces.includes(id))) {
            _clearSwap(other);
            evicted = other.label;
        }
    }
    _addBuilding(swap.id);
    for (const id of swap.replaces) _dropBuilding(id);
    for (const t of swap.drop_techs || []) {
        const i = _localtree.techs.indexOf(t);
        if (i >= 0) _localtree.techs.splice(i, 1);
    }
    return evicted;
}

// Re-render after a variant change — the swap moves whole columns around, so it
// changes the layout rather than just which nodes are crossed.
function _refreshAfterVariantChange(message) {
    if (message && typeof window.showToast === 'function') window.showToast(message);
    // The pointer hasn't moved, so no fresh mouseover will fire after the
    // re-render — drop the tooltip rather than leave it describing the old state.
    _hideEditTooltip();
    if (_currentCivName) civ(_currentCivName);
}

// Intercept clicks on a camp or regional building.  Returns true when the click
// was handled as a variant switch (so _toggleNode should not fall through).
function _handleBuildingVariantClick(nodeId) {
    if (nodeId === _PASTURE || (nodeId === _FARM && _localtree.buildings.includes(_PASTURE))) {
        _togglePasture();
        return true;
    }
    if (_REGIONAL_BUILDING_IDS.has(nodeId)) {
        const swap = _REGIONAL_BUILDING_SWAPS.find(s => s.id === nodeId);
        if (_localtree.buildings.includes(swap.id)) {
            _clearSwap(swap);
            _refreshAfterVariantChange(`${swap.replaced_label} restored.`);
        } else {
            const evicted = _applySwap(swap);
            _refreshAfterVariantChange(
                `${swap.replaced_label} replaced by the ${swap.label}.`
                + (evicted ? ` ${evicted} removed — it needs the same buildings.` : ''));
        }
        return true;
    }
    // The Monastery under the Fortified Church, a tower under the Donjon, the
    // Dock under the Harbor: clicking it gives it back.
    const owner = !_CAMP_BUILDING_IDS.has(nodeId) && _swapOwningCamp(nodeId);
    if (owner) {
        _clearSwap(owner);
        _refreshAfterVariantChange(`${owner.replaced_label} restored.`);
        return true;
    }
    // The Feitoria or the Caravanserai: one villager button for both.
    const pair = _ONE_OF_BUILDINGS.find(p => p.includes(nodeId));
    if (pair && !_localtree.buildings.includes(nodeId)) {
        const other = pair.find(id => id !== nodeId && _localtree.buildings.includes(id));
        if (other) {
            _dropBuilding(other);
            _addBuilding(nodeId);
            const nm = id => (_UNIQUE_BUILDINGS.find(u => u.node.node_id === id) || {}).node?.name;
            _refreshAfterVariantChange(`${nm(nodeId)} in place of the ${nm(other)}: they share the villager's button.`);
            return true;
        }
    }
    if (_CAMP_BUILDING_IDS.has(nodeId)) {
        // Camps can't be turned off on their own — clicking one only means
        // "give me this camp back" when a regional building has taken it over.
        const owner = _swapOwningCamp(nodeId);
        if (owner) {
            _clearSwap(owner);
            _refreshAfterVariantChange(`${owner.replaced_label} restored.`);
        }
        return true;
    }
    return false;
}

// ── Regional building layout transform ───────────────────────────────────────

function _itemIndexOf(treeData) {
    const index = {};
    for (const item of treeData.units_techs) index[item.id] = item;
    return index;
}

// Read a building's grid back out as an array of columns of items (top-to-bottom).
function _columnsOf(building, itemIndex) {
    const cols = [];
    const width = building.grid.length ? building.grid[0].length : 0;
    for (let c = 0; c < width; c++) {
        const col = [];
        for (let r = 0; r < building.grid.length; r++) {
            const id = building.grid[r][c];
            if (id && itemIndex[id]) col.push(itemIndex[id]);
        }
        cols.push(col);
    }
    return cols;
}

// Rewrite a building's grid from an array of columns.  Each item keeps its own
// row (which encodes its age), so vertical placement is preserved across moves.
function _setColumns(building, cols) {
    const rows = 8;
    const width = Math.max(cols.length, 1);
    building.grid = Array.from({ length: rows }, () => new Array(width).fill(null));
    cols.forEach((col, c) => {
        for (const item of col) building.grid[item.row][c] = item.id;
    });
}

// Move an item into another building, rewriting the id the DOM/index keys use.
function _reparentItem(item, buildingId) {
    item.building_id = buildingId;
    item.id = `${item.use_type}_${item.node_id}_${buildingId}`;
}

function _findBuilding(treeData, nodeId) {
    return treeData.buildings.find(b => b.node_id === nodeId);
}

function _setFarmHome(treeData, home) {
    const farm = treeData.buildings.find(b => b.node_id === 50 && b.use_type === 'Building');
    if (!farm) return;
    farm.building_id = home.building_id;
    farm.id          = home.id;
    farm.link_id     = home.link_id;
}

function _insertStub(treeData, def, insertAt) {
    const stub = Object.assign({}, def);
    _setColumns(stub, []);
    treeData.buildings.splice(insertAt, 0, stub);
    return stub;
}

// Recreate a standard camp column the loaded layout doesn't have.  POLES.json
// ships a Folwark and no Mill, so switching that civ back to the standard camps
// needs somewhere to put the Mill's techs.
function _ensureCampColumn(treeData, campId) {
    if (_findBuilding(treeData, campId)) return;
    const def = _CAMP_NODE_DEFS[campId];
    if (!def) return;
    // Sit next to whichever camps the layout does have, else at the end.
    let insertAt = treeData.buildings.length;
    for (const other of _CAMP_BUILDING_IDS) {
        const idx = treeData.buildings.findIndex(b => b.node_id === other);
        if (idx !== -1 && idx + 1 < insertAt) insertAt = idx + 1;
    }
    _insertStub(treeData, def, insertAt);
}

// Make sure the regional building has a column in the layout even when it isn't
// selected, so it renders crossed-out and stays clickable.  Without this the
// Settlement would only ever be visible on the four South American layouts that
// ship one, which is exactly why it used to be unreachable from a blank tree.
function _ensureRegionalStub(treeData, swap) {
    if (_findBuilding(treeData, swap.id)) return;
    // Slot it in right after the last camp it replaces.
    let insertAt = treeData.buildings.length;
    for (const rid of swap.replaces) {
        const idx = treeData.buildings.findIndex(b => b.node_id === rid);
        if (idx !== -1 && (insertAt === treeData.buildings.length || idx + 1 > insertAt)) {
            insertAt = idx + 1;
        }
    }
    _insertStub(treeData, swap.node, insertAt);
}

// Fold a regional building column back into the standard camps, so every layout
// starts from the same shape regardless of which civ it came from.  The column
// itself stays (emptied) — it is the control for switching back on.
function _foldRegionalColumn(treeData, swap) {
    const regional = _findBuilding(treeData, swap.id);
    if (!regional) return;

    const itemIndex = _itemIndexOf(treeData);
    const owned = {};
    for (const col of _columnsOf(regional, itemIndex)) {
        for (const item of col) owned[item.node_id] = item;
    }
    // Nothing to fold: the layout is already on the standard camps (this is the
    // normal case, and rebuilding their columns from an empty source would wipe
    // the techs they legitimately own).
    if (!Object.keys(owned).length) return;

    const claimed = new Set();
    for (const rid of swap.replaces) {
        const home = _findBuilding(treeData, rid);
        if (!home) continue;
        const cols = (swap.standard_columns[rid] || []).map(nodeIds => {
            const col = [];
            for (const nid of nodeIds) {
                const item = owned[nid];
                if (!item) continue;
                _reparentItem(item, rid);
                claimed.add(nid);
                col.push(item);
            }
            return col;
        });
        _setColumns(home, cols);
    }

    // Anything else that lived in the regional column (e.g. the Mapuche
    // Skirmisher/Spearman duplicates) has a home elsewhere in the layout, so
    // drop the copy rather than leaving an orphan the renderer can't place.
    const dropped = new Set();
    for (const nid of Object.keys(owned)) {
        if (!claimed.has(Number(nid))) dropped.add(owned[nid].id);
    }
    if (dropped.size) {
        treeData.units_techs = treeData.units_techs.filter(i => !dropped.has(i.id));
    }

    _setColumns(regional, []);
}

// Merge the replaced camps' columns into the regional building's column, leaving
// the camps as empty stubs so they stay visible (crossed) and clickable.
function _unfoldRegionalColumn(treeData, swap) {
    const itemIndex = _itemIndexOf(treeData);
    const cols = [];

    for (const rid of swap.replaces) {
        const home = _findBuilding(treeData, rid);
        if (!home) continue;
        for (const col of _columnsOf(home, itemIndex)) {
            if (!col.length) continue;
            for (const item of col) _reparentItem(item, swap.id);
            cols.push(col);
        }
        _setColumns(home, []);
    }

    _setColumns(_findBuilding(treeData, swap.id), cols);
}

// Put the Cannon Galleon and its Elite where every shipped layout keeps them
// (crossed when the tree doesn't hold them), and take out any variant node: a
// variant in the tree is drawn on the Cannon Galleon's node by
// _applyRealReplacements, which runs after this.
function _applySiegeShipLayout(treeData) {
    const dock = _findBuilding(treeData, _DOCK_BUILDING_ID);
    if (!dock || !dock.grid.length) return;

    const wanted = [420, 691];

    // Clear every siege node out of the Dock, then place the two.  Remember where each one was
    // first: a few layouts don't use the usual cells (the Burgundian Dock has no
    // Fast Fire Ship, so their Cannon Galleon sits a column over), and putting a
    // node back where its own layout had it beats any rule we could invent.
    const freed = {};
    const drop = new Set();
    for (const item of treeData.units_techs) {
        if (item.building_id !== _DOCK_BUILDING_ID) continue;
        if (!_SIEGE_SHIP_IDS.has(item.node_id) && !_DOCK_SHIP_IDS.has(item.node_id)) continue;
        drop.add(item.id);
        const role = _SIEGE_VARIANT_IDS.includes(item.node_id) ? 'variant' : item.node_id;
        for (let r = 0; r < dock.grid.length; r++) {
            const c = dock.grid[r].indexOf(item.id);
            if (c !== -1) { freed[role] = [c, r]; break; }
        }
    }
    if (drop.size) {
        treeData.units_techs = treeData.units_techs.filter(i => !drop.has(i.id));
        for (let r = 0; r < dock.grid.length; r++) {
            for (let c = 0; c < dock.grid[r].length; c++) {
                if (drop.has(dock.grid[r][c])) dock.grid[r][c] = null;
            }
        }
    }

    const isFree = ([c, r]) =>
        r < dock.grid.length && c < dock.grid[r].length && !dock.grid[r][c];

    for (const uid of wanted) {
        const role = _SIEGE_VARIANT_IDS.includes(uid) ? 'variant' : uid;
        // Its own cell in this layout, then the usual one, then a new column —
        // the Dravidian Thirisadai owns the variant cell, so a fallback is real.
        let cell = [freed[role], _SIEGE_SHIP_CELLS[role]].find(x => x && isFree(x));
        if (!cell) {
            const row = (_SIEGE_SHIP_CELLS[role] || _SIEGE_SHIP_CELLS.variant)[1];
            for (const r of dock.grid) r.push(null);
            cell = [dock.grid[0].length - 1, row];
        }
        const [col, row] = cell;
        const node = Object.assign({}, _SIEGE_SHIP_NODES[uid]);
        node.row = row;
        // Connect to whatever sits directly above in this column, so the line
        // matches the layout rather than a hard-coded predecessor.
        if (node.link_id === null) {
            for (let r = row - 1; r >= 0; r--) {
                const aboveId = dock.grid[r][col];
                if (!aboveId) continue;
                const above = treeData.units_techs.find(i => i.id === aboveId);
                if (above) { node.link_id = above.node_id; node.link_node_type = above.node_type; }
                break;
            }
        }
        treeData.units_techs.push(node);
        dock.grid[row][col] = node.id;
    }
    // The unique ships and the variants, a column each after the rest.
    for (const ids of _DOCK_SHIP_COLUMNS) {
        for (const r of dock.grid) r.push(null);
        const col = dock.grid[0].length - 1;
        for (const uid of ids) {
            const node = Object.assign({}, _DOCK_SHIP_NODES[uid]);
            treeData.units_techs.push(node);
            dock.grid[node.row][col] = node.id;
        }
    }
}

// Normalise the loaded layout to the standard camps, then apply whichever
// regional buildings the draft actually selected (more than one can apply when
// they replace different camps, e.g. Folwark + Mule Cart).
function _applyBuildingVariantLayout(treeData) {
    // Every camp needs a column to fold techs back into before anything moves.
    for (const campId of _CAMP_BUILDING_IDS) _ensureCampColumn(treeData, campId);
    if (!_findBuilding(treeData, _MONASTERY)) {
        const church = treeData.buildings.findIndex(b => b.node_id === _FORTIFIED_CHURCH);
        _insertStub(treeData, _MONASTERY_NODE, church === -1 ? treeData.buildings.length : church);
    }
    for (const swap of _REGIONAL_BUILDING_SWAPS) {
        _foldRegionalColumn(treeData, swap);
        _ensureRegionalStub(treeData, swap);
    }
    const active = _activeBuildingSwaps();
    for (const swap of active) _unfoldRegionalColumn(treeData, swap);

    // The Farm hangs off whichever building owns the Mill.
    const millOwner = active.find(s => s.replaces.includes(68));
    _setFarmHome(treeData, (millOwner && millOwner.farm) || _FARM_STANDARD);
    _applyPastureLayout(treeData);
}

// The Pasture (#162): the Farm's variant, beside it wherever the Farm hangs,
// and the Mill's three farm upgrades become the Khitans' while it's picked
// (civ_appender.PASTURE; the build runs bonus 356 for it).  The Khitans' own
// layout draws both sets; it's folded to the one shape first.
const _PASTURE = 1889, _FARM = 50;
const _PASTURE_TECHS = {
    14: { id: 1014, name: 'Domestication', picture: 138, sid: 17484 },
    13: { id: 1013, name: 'Pastoralism',   picture: 137, sid: 17485 },
    12: { id: 1012, name: 'Transhumance',  picture: 136, sid: 17486 },
};

function _applyPastureLayout(treeData) {
    const pastureTechs = new Set(Object.values(_PASTURE_TECHS).map(t => t.id));
    const dropped = new Set(treeData.units_techs.filter(i => i.use_type === 'Tech' && pastureTechs.has(i.node_id))
        .map(i => i.id));
    if (dropped.size) {
        const itemIndex = Object.fromEntries(treeData.units_techs.map(i => [i.id, i]));
        for (const b of treeData.buildings) {
            if (!b.grid || !b.grid.some(r => r.some(id => dropped.has(id)))) continue;
            _setColumns(b, _columnsOf(b, itemIndex).map(col => col.filter(i => !dropped.has(i.id)))
                .filter(col => col.length));
        }
        treeData.units_techs = treeData.units_techs.filter(i => !dropped.has(i.id));
    }
    treeData.buildings = treeData.buildings.filter(b => !(b.node_id === _PASTURE && b.use_type === 'Building'));
    const farm = treeData.buildings.find(b => b.node_id === _FARM && b.use_type === 'Building');
    if (!farm) return;
    treeData.buildings.splice(treeData.buildings.indexOf(farm) + 1, 0, {
        ...farm, id: `Building_${_PASTURE}_${farm.building_id}`, node_id: _PASTURE, name: 'Pasture',
        name_string_id: 5895, help_string_id: 105895, picture_index: 96, node_type: 'RegionalBuilding',
        grid: (farm.grid || []).map(r => r.map(() => null)),
    });
    if (!_localtree.buildings.includes(_PASTURE)) return;
    for (const i of treeData.units_techs) {
        const t = i.use_type === 'Tech' && _PASTURE_TECHS[i.node_id];
        if (!t) continue;
        const link = _PASTURE_TECHS[i.link_id];
        Object.assign(i, { node_id: t.id, name: t.name, picture_index: t.picture, name_string_id: t.sid,
                           help_string_id: t.sid + 90000, link_id: link ? link.id : i.link_id });
    }
}

// Pasture in the Farm's place, its upgrades in the farm ones', or back.
function _togglePasture() {
    const on = _localtree.buildings.includes(_PASTURE);
    const swap = Object.entries(_PASTURE_TECHS).map(([f, t]) => on ? [t.id, +f] : [+f, t.id]);
    const bs = _localtree.buildings, ts = _localtree.techs;      // in place: others hold these arrays
    const gone = bs.indexOf(on ? _PASTURE : _FARM);
    if (gone !== -1) bs.splice(gone, 1);
    if (!bs.includes(on ? _FARM : _PASTURE)) bs.push(on ? _FARM : _PASTURE);
    ts.forEach((t, k) => { const m = swap.find(([a]) => a === t); if (m) ts[k] = m[1]; });
    _refreshAfterVariantChange(on ? 'Farms restored, with their Mill upgrades.'
                                  : 'Pastures replace Farms, with the Khitans\' Mill upgrades.');
}

// Walk the successor index to collect all items that depend on this one (BFS).
function _getDescendants(item) {
    const descendants = [];
    const queue = [item];
    const visited = new Set();
    while (queue.length > 0) {
        const current = queue.shift();
        const key = `${current.building_id}_${current.node_id}`;
        if (visited.has(key)) continue;
        visited.add(key);
        for (const child of (_successorIndex[key] || [])) {
            if (child.independent) continue; // layout-only link, not an upgrade chain
            descendants.push(child);
            queue.push(child);
        }
    }
    return descendants;
}

// Walk the link_id chain to collect all predecessor items (earliest first).
function _getAncestors(item) {
    if (item.independent) return []; // layout-only link, not an upgrade chain
    const ancestors = [];
    const visited = new Set();
    let current = item;
    while (true) {
        let key;
        if (current.use_type === 'Building') {
            // Buildings chain via building_upgraded_from_id; both parent and child
            // have node_id === building_id so keys are node_id_node_id.
            const fromId = current.building_upgraded_from_id;
            if (fromId === undefined || fromId === -1) break;
            key = `${fromId}_${fromId}`;
        } else {
            const lid = current.link_id;
            if (lid === null || lid === undefined || lid === -1) break;
            key = `${current.building_id}_${lid}`;
        }
        if (visited.has(key)) break;
        visited.add(key);
        const ancestor = _nodeIndex[key];
        if (!ancestor) break;
        ancestors.push(ancestor);
        current = ancestor;
    }
    return ancestors;
}

function _removeNodeCross(itemId) {
    document.getElementById(`${itemId}_disabled_gray`)?.remove();
    document.getElementById(`${itemId}_x`)?.remove();
}

function _addNodeCross(item, element_height) {
    const group = SVG('#' + item.id);
    if (!group) return;
    group.rect(element_height, element_height)
        .attr({ fill: '#000', opacity: 0.2, id: `${item.id}_disabled_gray` })
        .move(item.x, item.y);
    group.image(_imgroot + '/cross.png')
        .size(element_height * 0.7, element_height * 0.7)
        .attr({ id: item.id + '_x' })
        .addClass('cross')
        .move(item.x + element_height * 0.15, item.y - element_height * 0.04);
    // Keep overlay on top so it continues receiving clicks.
    const overlayDom = document.getElementById(`${item.id}_overlay`);
    if (overlayDom) overlayDom.parentNode.appendChild(overlayDom);
}

function _disableSingle(item, element_height) {
    const key = _useTypeKey(item.use_type);
    if (!key) return;
    const arr = _localtree[key];
    const idx = arr.indexOf(item.node_id);
    if (idx !== -1) { arr.splice(idx, 1); _addNodeCross(item, element_height); }
}

function _disableBuildingItems(building, element_height) {
    for (const child of (_buildingItems[building.node_id] || [])) {
        _disableSingle(child, element_height);
    }
}

function _toggleNode(item, element_height) {
    // An added line is removed from its panel, a "+" only adds, and a unique
    // unit is changed or removed from its own.
    // A unit drawn again where it's also trained goes with its own node.
    if (item.bupgrade) return window.ttInspector?.toggleBuildingUpgrade(item.bupgrade);
    // Shift-clicking the Elite unique unit switches its upgrade off or on, as
    // the panel's "No Elite upgrade" does (#179).
    if (item.uu && item.uu.n === 1) return window.efUU?.toggleElite?.(item.uu.slot);
    if (item.added || item.add || item.uu || item.linked) return;
    // A real unit a "+" added: off takes it out (its Elite with it), so its
    // node goes; the "+" brings it back.
    // A replacement (the Savar for the Paladin) gives the line back.
    if (item.real) {
        if (_isSelected(item)) window._ttSetTreeUnits(item.real.restore || [], item.real.units);
        return;
    }
    if (item.use_type === 'Building') {
        // Town Center and House can never be toggled.
        if (HARD_ALWAYS_ON_BUILDINGS.has(item.node_id)) return;
        // Camps and the regional buildings that replace them are a set of
        // mutually exclusive variants, not independent on/off switches.
        if (_handleBuildingVariantClick(item.node_id)) return;
    }

    // A tower upgrade the Donjon took away (the Guard Tower, the Keep): picking
    // it brings the tower line back, as clicking a tower does (the user,
    // 2026-12-13), so the tree never holds an upgrade with nothing to upgrade.
    const dropper = _swapDroppingTech(item);
    if (dropper) {
        _clearSwap(dropper);
        _refreshAfterVariantChange(`${dropper.replaced_label} restored, in place of the ${dropper.label}.`);
        return;
    }

    const key = _useTypeKey(item.use_type);
    if (!key) return;
    // A building upgrade's node is placed with the layout, under its building
    // while that is on (_applyBuildingUpgrades): when a click turns such a
    // building on or off, lay the tree out again, or Revetments stayed hidden
    // until the editor was reopened (#175: a new civ after Disable All).
    const upgradeHomes = () => Object.keys(_BUILDING_UPGRADES).map(Number)
        .filter(id => _localtree.buildings.includes(id)).join();
    const homesBefore = upgradeHomes();
    _toggleSelection(item, key, element_height);
    // The Krepost's unique units and "+" come and go with it (2.8.0).
    if (upgradeHomes() !== homesBefore || item.node_id === _KREPOST && item.use_type === 'Building') {
        _refreshAfterVariantChange();
    }
}

function _toggleSelection(item, key, element_height) {
    const arr = _localtree[key];
    const idx = arr.indexOf(item.node_id);
    if (idx === -1) {
        // Enable: add this item, then cascade-enable all ancestors in the upgrade chain.
        arr.push(item.node_id);
        _removeNodeCross(item.id);
        for (const ancestor of _getAncestors(item)) {
            // Skip buildings that aren't independently toggleable — always-on
            // ones, and camps/regional buildings owned by the variant switch
            // (cascading into those could re-add a camp the Settlement replaced).
            if (ancestor.use_type === 'Building'
                    && (HARD_ALWAYS_ON_BUILDINGS.has(ancestor.node_id)
                        || _CAMP_BUILDING_IDS.has(ancestor.node_id)
                        || _REGIONAL_BUILDING_IDS.has(ancestor.node_id))) continue;
            const aKey = _useTypeKey(ancestor.use_type);
            if (!aKey) continue;
            const aArr = _localtree[aKey];
            if (!aArr.includes(ancestor.node_id)) {
                aArr.push(ancestor.node_id);
                _removeNodeCross(ancestor.id);
            }
        }
        // Lines that share a building button no longer evict each other: the
        // build moves every line after the first to the building's second page
        // (civ_appender._resolve_button_collisions, confirmed in-game
        // 2026-09-26), so a civ may have as many as it likes.
        //
        // Ticking a line-owned tech still means wanting its line, so add the
        // line's first unit — only that.  Cranequins works on the plain Mounted
        // Crossbowman, so it must not drag the Heavy upgrade in too.
        const owner = _lineOwningTech(item);
        if (owner) {
            const uid = owner.line.ids[0];
            const uItem = _nodeIndex[`${owner.bldg}_${uid}`];
            if (uItem && !_localtree.units.includes(uid)) {
                _localtree.units.push(uid);
                _removeNodeCross(uItem.id);
            }
        }
    } else {
        // Disable: cascade to upgrade-chain successors; also clear all items in any disabled building.
        _disableSingle(item, element_height);
        if (item.use_type === 'Building') _disableBuildingItems(item, element_height);
        for (const desc of _getDescendants(item)) {
            _disableSingle(desc, element_height);
            if (desc.use_type === 'Building') _disableBuildingItems(desc, element_height);
        }
        // A line's own techs leave with its last unit, or the tree keeps a
        // research node with nothing to research it on.
        for (const group of _REGIONAL_GROUPS) {
            for (const line of group.lines) {
                if (!(line.techs || []).length || !line.ids.includes(item.node_id)) continue;
                if (line.ids.some(uid => _localtree.units.includes(uid))) continue;
                for (const tid of line.techs) {
                    const tItem = _nodeIndex[`${group.bldg}_${tid}`];
                    if (tItem && _localtree.techs.includes(tid)) _disableSingle(tItem, element_height);
                }
            }
        }
    }
}

// The regional line that owns a research node (Cranequins -> Mounted
// Crossbowman), or null.
function _lineOwningTech(item) {
    if (item.use_type !== 'Tech') return null;
    for (const group of _REGIONAL_GROUPS) {
        if (group.bldg !== item.building_id) continue;
        const line = group.lines.find(l => (l.techs || []).includes(item.node_id));
        if (line) return { bldg: group.bldg, line };
    }
    return null;
}

// ── Edit-mode hover tooltip ───────────────────────────────────────────────────

function _buildNodeIdToCivs() {
    _nodeIdToCivs = {};
    for (const [civName, civData] of Object.entries(data.civs || {})) {
        for (const type of ['Unit', 'Building', 'Tech']) {
            for (const nodeId of (civData[type] || [])) {
                if (!_nodeIdToCivs[nodeId]) _nodeIdToCivs[nodeId] = [];
                _nodeIdToCivs[nodeId].push(civName);
            }
        }
    }
}

function _helpText(item) {
    const helpId = item.name_string_id + (item.use_type === 'Tech' ? 11000 : 12000);
    let raw = data.strings[String(helpId)];
    if (!raw) return '';
    // Drop placeholder tokens (‹cost›, ‹hp›, ‹attack›, etc.)
    raw = raw.replace(/‹[^›]*›/g, '').replace(/‹DEFAULT›/g, '');
    // The first line repeats the name/action — skip it; show only the description body.
    const brMatch = raw.match(/<br\s*\/?>\n?/i);
    if (brMatch) raw = raw.slice(brMatch.index + brMatch[0].length);
    // Collapse whitespace and trim
    return raw.replace(/\s+/g, ' ').trim();
}

function _costHtml(costObj) {
    if (!costObj) return '';
    const parts = [];
    if (costObj.Food)  parts.push(`${costObj.Food}F`);
    if (costObj.Wood)  parts.push(`${costObj.Wood}W`);
    if (costObj.Gold)  parts.push(`${costObj.Gold}G`);
    if (costObj.Stone) parts.push(`${costObj.Stone}S`);
    return parts.join(' · ');
}

// Explain what clicking a camp / regional building does — the swap is the one
// interaction in the editor that isn't a plain on/off toggle.
function _variantHint(item) {
    if (item.real && item.real.restore) {
        return `The game's own ${item.name}, in this line's place. "Undo" in the panel gives the line back.`;
    }
    const dropper = _swapDroppingTech(item);
    if (dropper) return `Replaced by the ${dropper.label} — click to bring back the ${dropper.replaced_label}.`;
    if (item.use_type !== 'Building') return '';
    if (_REGIONAL_BUILDING_IDS.has(item.node_id)) {
        const swap = _REGIONAL_BUILDING_SWAPS.find(s => s.id === item.node_id);
        if (_localtree.buildings.includes(swap.id)) {
            return `Click to go back to the ${swap.replaced_label}.`;
        }
        // Warn up front if picking this one costs another regional building.
        const conflict = _activeBuildingSwaps().find(
            o => o.id !== swap.id && o.replaces.some(id => swap.replaces.includes(id)));
        return `Click to replace the ${swap.replaced_label} with the ${swap.label}.`
            + (conflict ? ` Removes the ${conflict.label}.` : '');
    }
    if (_CAMP_BUILDING_IDS.has(item.node_id)) {
        const owner = _swapOwningCamp(item.node_id);
        return owner
            ? `Replaced by the ${owner.label} — click to restore.`
            : 'Always available.';
    }
    const owner = _swapOwningCamp(item.node_id);       // the Monastery, a tower, the Dock
    if (owner) return `Replaced by the ${owner.label} — click to restore.`;
    if (HARD_ALWAYS_ON_BUILDINGS.has(item.node_id)) return 'Always available.';
    return '';
}

// An added line's tier: the stats it will have, read like a vanilla node's.
function _addedTipHtml(t) {
    const div = (css, html) => `<div style="${css}">${html}</div>`;
    const cost = c => _costHtml(c && { Food: c.food, Wood: c.wood, Gold: c.gold, Stone: c.stone });
    let html = div('font-weight:700;font-size:13px;', _esc(t.name));
    if (t.cost) html += div('margin-top:4px;font-size:11px;opacity:.8;', `Cost: ${cost(t.cost)}`);
    if (t.hp !== undefined) {
        const parts = [`HP ${t.hp}`];
        if (t.attack) parts.push(`Atk ${t.attack}`);
        parts.push(`MA ${t.melee}/${t.pierce}`);
        if (t.range) parts.push(`Range ${t.range}`);
        html += div('margin-top:2px;font-size:11px;opacity:.7;', parts.join(' · '));
    }
    if (t.desc) html += div('margin-top:5px;font-size:11px;line-height:1.4;opacity:.88;', _esc(t.desc));
    if (t.upgrade && t.upgrade.cost) {
        html += div('margin-top:5px;font-size:11px;opacity:.8;',
            `Upgrade: ${cost(t.upgrade.cost)}${t.upgrade.time ? ` (${t.upgrade.time}s)` : ''}`);
    }
    if (t.replaces) html += div('margin-top:4px;font-size:11px;opacity:.7;',
        `Replaces the ${_esc(t.replaces)}: its upgrade gives this unit (the button keeps the ${_esc(t.replaces)}'s picture)`);
    else if (t.after) html += div('margin-top:4px;font-size:11px;opacity:.7;', `Upgrade after the ${_esc(t.after)} · tier ${t.n + 1} of ${t.of}`);
    else if (t.of) html += div('margin-top:4px;font-size:11px;opacity:.7;', `Added unit · tier ${t.n + 1} of ${t.of}`);
    return html;
}

function _esc(s) {
    return String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
}

function _showEditTooltip(itemToDraw, svgNodeLeft, svgNodeRight, svgY) {
    const svgX = svgNodeRight; // keep existing references below working
    const panel = document.getElementById('helptext');
    const content = document.getElementById('helptext__content');
    if (!panel || !content) return;
    if (itemToDraw.added && window.ttInspector) {
        // Draw the name now; the stats follow once the base unit is read (cached).
        _tipFor = itemToDraw.id;
        window.ttInspector.addedTip(itemToDraw.node_id).then(t => {
            if (!t || _tipFor !== itemToDraw.id || panel.style.display === 'none') return;
            content.innerHTML = _addedTipHtml(t);
            _placeEditTooltip(panel, svgNodeLeft, svgX, svgY);
        });
    }

    const name = _nodeName(itemToDraw);
    if (itemToDraw.uu) {
        const { slot, n } = itemToDraw.uu;
        const chosen = window.efUU?.has(slot);
        const what = slot === 'second_uu' ? 'Your second unique unit' : 'Your unique unit';
        content.innerHTML = `<div style="font-weight:700;font-size:13px;">${_esc(String(name).replace(/\n/g, ' '))}</div>
            <div style="margin-top:4px;font-size:11px;opacity:.8;">${n ? `${what}'s Elite upgrade, at the Castle.`
                : chosen ? `${what}. Click to change it, its stats and its look.` : 'Click to choose your unique unit.'}</div>`;
        document.getElementById('helptext__advanced_stats').innerHTML = '';
        panel.style.display = 'block';
        _placeEditTooltip(panel, svgNodeLeft, svgX, svgY);
        return;
    }
    const idParts = itemToDraw.id.split('_');  // e.g. ["Unit","4","87"]
    const dataType = idParts[0];               // "Unit", "Tech", "Building"
    const dataId   = idParts[1];

    let costLine = '';
    let statsLine = '';
    const meta = data.data?.[dataType]?.[dataId];
    if (meta) {
        const c = _costHtml(meta.Cost);
        if (c) costLine = `<div style="margin-top:4px;font-size:11px;opacity:.8;">Cost: ${c}</div>`;
        if (meta.HP) {
            const parts = [`HP ${meta.HP}`];
            if (meta.Attack > 0) parts.push(`Atk ${meta.Attack}`);
            if (meta.MeleeArmor !== undefined) parts.push(`MA ${meta.MeleeArmor}/${meta.PierceArmor}`);
            statsLine = `<div style="margin-top:2px;font-size:11px;opacity:.7;">${parts.join(' · ')}</div>`;
        }
    }

    const totalCivs = Object.keys(data.civs || {}).length;
    const haveCivs  = (_nodeIdToCivs[itemToDraw.node_id] || []).length;
    const civLine   = totalCivs
        ? `<div style="margin-top:4px;font-size:11px;opacity:.7;">${haveCivs} / ${totalCivs} civs</div>`
        : '';

    const desc = _helpText(itemToDraw);
    const descLine = desc
        ? `<div style="margin-top:5px;font-size:11px;line-height:1.4;opacity:.88;">${desc}</div>`
        : '';

    const movedTo = itemToDraw.age_moved || itemToDraw.age_later;
    const hint = _variantHint(itemToDraw) || (movedTo
        ? `Available from the ${['Dark', 'Feudal', 'Castle', 'Imperial'][movedTo - 1]} Age for this civ.` : '');
    const hintLine = hint
        ? `<div style="margin-top:5px;font-size:11px;font-weight:600;color:#7a4a00;">${hint}</div>`
        : '';

    content.innerHTML = `<div style="font-weight:700;font-size:13px;">${name}</div>${costLine}${statsLine}${descLine}${hintLine}${civLine}`;
    document.getElementById('helptext__advanced_stats').innerHTML = '';
    panel.style.display = 'block';
    _placeEditTooltip(panel, svgNodeLeft, svgX, svgY);
}

let _tipFor = null;

function _placeEditTooltip(panel, svgNodeLeft, svgX, svgY) {
    // Position near the node
    const treeEl = document.getElementById('techtree');
    const wrap   = treeEl?.parentElement;
    const scrollX = wrap ? wrap.scrollLeft : 0;
    const offsetX = treeEl ? treeEl.getBoundingClientRect().left - (wrap?.getBoundingClientRect().left || 0) + scrollX : 0;
    let left = svgX + offsetX + 10;
    const pw = panel.offsetWidth  || 260;
    const ph = panel.offsetHeight || 80;
    const ww = wrap ? wrap.offsetWidth  : window.innerWidth;
    const wh = wrap ? wrap.getBoundingClientRect().height : window.innerHeight;
    // Flip horizontally if the tooltip would overflow the right edge.
    // Use the node's LEFT edge so the popup opens clear of the card.
    if (left + pw > ww + scrollX) left = svgNodeLeft + offsetX - pw - 10;
    // Flip vertically: grow upward when the tooltip would go below the fold.
    let top = svgY + 10;
    if (top + ph > wh) top = svgY - ph - 5;
    top = Math.max(5, top);  // clamp so it never clips the top edge
    panel.style.left = left + 'px';
    panel.style.top  = top  + 'px';
}

function _hideEditTooltip() {
    _tipFor = null;
    const panel = document.getElementById('helptext');
    if (panel) panel.style.display = 'none';
}

// ── Rendering ─────────────────────────────────────────────────────────────────

function hasItemsInGrid(building) {
    for (const row of building.grid)
        for (const item of row)
            if (item !== null) return true;
    return false;
}

function drawGrid(building, element_height, tree_height, draw, index) {
    for (let row = 0; row < building.grid.length; row++) {
        for (let col = 0; col < building.grid[row].length; col++) {
            const itemId = building.grid[row][col];
            if (itemId) drawItem(index[itemId], element_height, tree_height, draw);
        }
    }
}

// A node's label: the side panel's rename if it has one, else the game's.
function _nodeName(item) {
    const own = window.ttInspector?.nameOf(item);
    return formatName(own || data.strings[item.name_string_id] || item.name || '?');
}

// Redraw a node's label after a rename (or its undo); a no-op when unchanged.
window._ttRelabel = function (item, element_height) {
    const el = document.getElementById(item.id + '_text');
    if (!el) return;
    const want = _nodeName(item).toString();
    if (el.textContent === want.replace(/\n/g, '')) return;
    _fitLabel(SVG(el).text(want), item, element_height);
};

// A node's name under its picture: 10px at most, smaller on a small tile, and
// shrunk further when a line is still wider than the tile (a long single word
// like "Varangian Guard" fits no tile) or the lines run past its bottom.
function _fitLabel(text, item, element_height) {
    let size = Math.min(10, Math.max(8, element_height * 0.2));
    text.font({ size, weight: '500', leading: 0.95 });
    const measure = () => (text.node.getBBox ? text.node.getBBox() : null);
    let box = measure();
    // One line too wide: break it at the space nearest its middle first.
    const one = text.text();
    if (box && box.width > element_height - 4 && !one.includes('\n') && one.includes(' ')) {
        const mid = one.length / 2;
        let at = -1;
        for (let i = 0; i < one.length; i++) if (one[i] === ' ' && (at < 0 || Math.abs(i - mid) < Math.abs(at - mid))) at = i;
        text.text(one.slice(0, at) + '\n' + one.slice(at + 1)).font({ size, weight: '500', leading: 0.95 });
        box = measure();
    }
    if (box && box.width && box.height) {
        const top = element_height * 0.58 + 3;           // below the picture
        const fit = Math.min((element_height - 4) / box.width, (element_height - top - 1) / box.height);
        if (fit < 1) {
            size = Math.max(6.5, size * fit);
            text.font({ size });
        }
    }
    const h = text.node.getBBox ? text.node.getBBox().height : size * 2;
    text.cx(item.x + element_height / 2)
        .y(item.y + Math.max(element_height * 0.58 + 2, element_height - 1 - h));
    return text;
}

// A "+" box (tree page, "+ Add Unit"): a dim square with a plus, brighter on
// hover; clicking it opens the unit picker for that building and age.
function _drawAddSlot(slot, element_height, draw) {
    const g = draw.group().attr({ id: slot.id }).addClass('node tt-add-slot');
    const x = slot.x, y = slot.y, s = element_height;
    g.rect(s, s).attr({ id: `${slot.id}_bg`, fill: '#000', 'fill-opacity': 0.15 }).move(x, y).addClass('tt-add-bg');
    // The Castle has its one extra unit: the "+" stays, greyed, to say why not.
    if (slot.add.full) g.addClass('is-full');
    const arm = s * 0.36, w = Math.max(2, s * 0.042);   // ~6px at the usual node size
    g.rect(arm, w).attr({ fill: '#fff', 'fill-opacity': 0.7 }).move(x + (s - arm) / 2, y + (s - w) / 2);
    g.rect(w, arm).attr({ fill: '#fff', 'fill-opacity': 0.7 }).move(x + (s - w) / 2, y + (s - arm) / 2);
    // Hovering one box dims the rest of its column (its building's other ages).
    const column = () => document.querySelectorAll(`.tt-add-slot[data-building="${slot.add.building}"]`);
    g.attr({ 'data-building': slot.add.building });
    g.rect(s, s).attr({ id: `${slot.id}_overlay`, fill: 'transparent' }).addClass('node__overlay')
        .move(x, y)
        .mouseover(() => column().forEach(el => { if (el.id !== slot.id) el.classList.add('is-dim'); }))
        .mouseout(() => column().forEach(el => el.classList.remove('is-dim')))
        .click(() => window.ttInspector?.select(slot, element_height));
    g.element('title').words(slot.add.full
        ? 'The Castle has its second unique unit. What if I want more? Click to see.'
        : slot.add.building === 82
        ? `Add a second unique unit in the ${['Dark', 'Feudal', 'Castle', 'Imperial'][slot.add.age - 1]} Age`
        : `Add a unit to the ${slot.add.buildingName} in the ${['Dark', 'Feudal', 'Castle', 'Imperial'][slot.add.age - 1]} Age`);
}

function drawItem(itemToDraw, element_height, tree_height, draw) {
    if (itemToDraw.add) return _drawAddSlot(itemToDraw, element_height, draw);
    const item = draw.group().attr({ id: itemToDraw.id }).addClass('node');
    item.rect(element_height, element_height).attr({
        fill: getColourForNodeType(itemToDraw.node_type || itemToDraw.use_type),
        id: `${itemToDraw.id}_bg`
    }).move(itemToDraw.x, itemToDraw.y);

    const name = _nodeName(itemToDraw);
    // SVG.js splits on \n into tspans stacking downward; _fitLabel sizes them
    // and sets them on the card's bottom edge.
    _fitLabel(item.text(name.toString())
        .attr({ fill: '#fff', opacity: 1, 'text-anchor': 'middle', id: itemToDraw.id + '_text' }),
        itemToDraw, element_height);

    // Image occupies the top 58% of the card, centered horizontally.
    const imgSize = element_height * 0.58;
    const imgX = itemToDraw.x + (element_height - imgSize) / 2;
    item.rect(imgSize, imgSize)
        .attr({ fill: '#ffffff', opacity: 0.3, id: itemToDraw.id + '_imgph' })
        .move(imgX, itemToDraw.y + 2);

    item.image(itemToDraw.image_url || _imgroot + '/' + itemToDraw.use_type + '/' + itemToDraw.picture_index + '.png')
        .size(imgSize, imgSize)
        .attr({ id: itemToDraw.id + '_img' })
        .move(imgX, itemToDraw.y + 2);

    // In edit mode: show cross if not in localtree; otherwise use node_status
    const disabled = _canEdit ? !_isSelected(itemToDraw) : (itemToDraw.node_status === 'NotAvailable');
    if (disabled) {
        item.rect(element_height, element_height)
            .attr({ fill: '#000', opacity: 0.2, id: `${itemToDraw.id}_disabled_gray` })
            .move(itemToDraw.x, itemToDraw.y);
        item.image(_imgroot + '/cross.png')
            .size(element_height * 0.7, element_height * 0.7)
            .attr({ id: itemToDraw.id + '_x' })
            .addClass('cross')
            .move(itemToDraw.x + element_height * 0.15, itemToDraw.y - element_height * 0.04);
    }

    item.rect(element_height, element_height)
        .attr({ id: itemToDraw.id + '_overlay', fill: 'transparent' })
        .addClass('node__overlay')
        .move(itemToDraw.x, itemToDraw.y)
        .data({ type: itemToDraw.node_type, caret: itemToDraw, name: itemToDraw.name, id: itemToDraw.id })
        // Shift-click is the quick on/off: not the browser's extend-selection,
        // which highlighted the node's name and its neighbours'.
        .mousedown(function (e) { if (e && e.shiftKey) e.preventDefault(); })
        .mouseover(function (e) {
            highlightPath(itemToDraw.id);
            if (_canEdit) _showEditTooltip(itemToDraw, itemToDraw.x, itemToDraw.x + element_height, itemToDraw.y);
        })
        .mouseout(function () {
            resetHighlightPath();
            if (_canEdit) _hideEditTooltip();
        })
        .click(function (e) {
            if (_canEdit) {
                // Click opens the side panel; Shift-click is the quick on/off.
                if (e && e.shiftKey || !window.ttInspector) {
                    _toggleNode(itemToDraw, element_height);
                    _treeChanged();
                    window.ttInspector?.refresh();
                } else {
                    window.ttInspector.select(itemToDraw, element_height);
                }
            } else {
                if (focusedNodeId === itemToDraw.id) hideHelp();
                else displayHelp(itemToDraw.id, itemToDraw.help_string_id, element_height, tree_height);
            }
        });
    if (_canEdit) window.ttInspector?.decorate(itemToDraw, element_height);
    if (_canEdit && itemToDraw.use_type === 'Unit' && _ADD_LINE_BUILDINGS.has(itemToDraw.building_id)
            && !_SIEGE_ONLY_BUILDINGS.has(itemToDraw.building_id)) {
        _drawExtendButton(item, itemToDraw, element_height);
    }
}

// Is this the last unit of its line, so a tier can be added after it?  Asked
// on hover, so it follows every on/off click.
function _canExtend(item) {
    if (item.linked) return false;           // extended at its own building
    // An added line's last tier: one more tier, if the line has room.
    if (item.added) return _canEdit && !!window.ttInspector?.canAddTier(item.node_id);
    if (!_canEdit || item.use_type !== 'Unit' || !_isSelected(item)
            || !_ADD_LINE_BUILDINGS.has(item.building_id)) return false;
    const next = _successorIndex[`${item.building_id}_${item.node_id}`] || [];
    return !next.some(s => s.added || (s.use_type === 'Unit' && _isSelected(s)));
}
window._ttCanExtend = _canExtend;

// Can this unit be replaced?  Only one an upgrade gives (Paladin, not Knight):
// the replacement rides that upgrade.
// A line's first unit, only when the game has a unit for its place (the
// Scythian Horse Archer for the Cavalry Archer).
function _canReplace(item) {
    if (!_canEdit || item.use_type !== 'Unit' || item.added || item.real || item.linked || !_isSelected(item)
            || !_ADD_LINE_BUILDINGS.has(item.building_id) || _SIEGE_ONLY_BUILDINGS.has(item.building_id)) return false;
    return item.node_type === 'UnitUpgrade'
        || (window.ttInspector?.realReplacements() || []).some(r => r.replaces.includes(item.node_id));
}
window._ttCanReplace = _canReplace;

// A small "+" under the last unit of a line, shown while it's hovered:
// "add an upgrade after this unit" (an extension, added_lines "from").
function _drawExtendButton(group, item, element_height) {
    const r = Math.max(7, element_height * 0.13);
    const cx = item.x + element_height / 2, cy = item.y + element_height;
    const btn = group.group().addClass('tt-ext-btn');
    btn.circle(r * 2).center(cx, cy).attr({ fill: '#3b2a12', stroke: '#f3e2b5', 'stroke-width': 1.5 });
    const arm = r * 1.1, w = Math.max(1.5, r * 0.22);
    btn.rect(arm, w).attr({ fill: '#f3e2b5' }).center(cx, cy);
    btn.rect(w, arm).attr({ fill: '#f3e2b5' }).center(cx, cy);
    btn.element('title').words(item.added ? 'Add a tier to this line'
        : item.use_type === 'Building' ? 'Add an upgrade after this building' : 'Add an upgrade after this unit');
    btn.click(e => {
        e.stopPropagation();
        _hideEditTooltip();
        window.ttInspector?.extend(item, element_height);
    });
    group.on('mouseenter', () => group.node.classList.toggle('show-ext', _canExtend(item)));
    group.on('mouseleave', () => group.node.classList.remove('show-ext'));
}

function techtreeDoesNotHaveScrollbar() {
    const el = document.getElementById('techtree');
    return el.scrollHeight <= el.clientHeight;
}
function shiftKeyIsNotPressed(e) { return !e.shiftKey; }

// ── civ() — load and render a per-civ tree ────────────────────────────────────

// Common (non-civ-specific) castle tech node_ids that are always shown.
const COMMON_CASTLE_TECH_IDS = new Set([315, 379, 408, 321]); // Conscription, Hoardings, Spies, Sappers

function _stripCastleUuAndUt(treeData) {
    const utIndex = {};
    for (const ut of treeData.units_techs) utIndex[ut.id] = ut;
    // A layout's unique-unit nodes are another civ's: gone.  In the editor the
    // Castle gets tiles for the civ's own instead (the user, 2026-11-13).
    const uu = _canEdit && window.efUU ? window.efUU : null;
    for (const b of treeData.buildings) {
        if (b.name !== 'Castle') continue;
        for (let r = 0; r < b.grid.length; r++) {
            for (let c = 0; c < b.grid[r].length; c++) {
                const id = b.grid[r][c];
                if (!id) continue;
                const ut = utIndex[id];
                if (!ut) continue;
                if (ut.node_type === 'UniqueUnit') { b.grid[r][c] = null; continue; }
                if (ut.use_type === 'Tech' && !COMMON_CASTLE_TECH_IDS.has(ut.node_id)) {
                    b.grid[r][c] = null;
                }
            }
        }
        if (uu) _addUuTiles(treeData, b, uu);
    }
}

// Our own unique-unit tiles, in new columns at a building's left: the unit in
// the Castle Age row, its Elite one row below, as on every Castle.  (The
// full-tree layouts have no unique-unit nodes to reuse.)  The Castle's, and
// the Krepost's, which trains the same units (2.8.0).
function _addUuTiles(treeData, b, uu, age = 3) {
    const rows = b.grid.length;
    const rowOf = a => { const r = (a - 1) * 2; return r <= b.row ? b.row + 1 : r; };
    const at = [rowOf(age), Math.max(rowOf(4), rowOf(age) + 1)];
    const slots = uu.has('second_uu') ? ['unique_unit', 'second_uu'] : ['unique_unit'];
    for (let r = 0; r < rows; r++) b.grid[r].splice(0, 0, ...slots.map(() => null));
    slots.forEach((slot, c) => {
        const key = slot === 'second_uu' ? 'uu2' : 'uu1';
        [0, 1].forEach(n => {
            if (at[n] >= rows) return;
            const id = `Unit_${key}_${n}_${b.node_id}`;
            treeData.units_techs.push({
                id, node_id: `${key}.${n}`, building_id: b.node_id, use_type: 'Unit', node_type: 'UniqueUnit',
                link_id: n ? `${key}.0` : null, link_node_type: n ? 'UniqueUnit' : 'BuildingTech',
                picture_index: 0, age_id: n ? 4 : age, row: at[n],
                uu: { slot, n }, name: '', name_string_id: -1, help_string_id: -1,
                image_url: uu.image(slot),
            });
            b.grid[at[n]][c] = id;
        });
    });
}

// The Krepost, Feitoria and Caravanserai (2.8.0): a column each, crossed until
// picked, in any layout; the Krepost with the unique units' tiles.
function _applyUniqueBuildings(treeData) {
    for (const { after, node } of _UNIQUE_BUILDINGS) {
        let b = _findBuilding(treeData, node.node_id);
        if (!b) {
            const at = treeData.buildings.findIndex(x => x.node_id === after);
            b = _insertStub(treeData, node, at === -1 ? treeData.buildings.length : at + 1);
        }
        if (node.node_id === _KREPOST && _canEdit && window.efUU) {
            // A layout's own Krepost units (the Konnik) are another civ's.
            const ids = new Set(treeData.units_techs.filter(i => i.building_id === _KREPOST).map(i => i.id));
            for (const row of b.grid) for (let c = 0; c < row.length; c++) if (ids.has(row[c])) row[c] = null;
            _addUuTiles(treeData, b, window.efUU);
        }
    }
}

// The Donjon's unique units (2.8.0, the user 2026-12-13), as the Krepost's:
// in the Feudal Age when its panel says so (civ_appender._donjon_uu_feudal).
// After the variant layout, which puts the Donjon's column in the towers' place.
function _applyDonjonTiles(treeData) {
    const b = _findBuilding(treeData, _DONJON);
    if (!b || !b.grid.length || !_canEdit || !window.efUU) return;
    // A layout's own Donjon units (the Serjeant) are the Sicilians'.
    const own = new Set(treeData.units_techs.filter(i => i.building_id === _DONJON
        && i.node_type === 'UniqueUnit').map(i => i.id));
    for (const row of b.grid) for (let c = 0; c < row.length; c++) if (own.has(row[c])) row[c] = null;
    _addUuTiles(treeData, b, window.efUU, window.efCiv?.get('donjon_uu') ? 2 : 3);
}

// The Castle's one extra unit (civ_appender._apply_second_uu, added_lines):
// a second unique unit, or one line added there.
function _castleFull() {
    if (window.efUU?.has('second_uu')) return true;
    const lines = window.ttInspector ? window.ttInspector.addedLines() : [];
    return lines.some(l => l.building === 82 && l.from == null && l.replaces == null);
}

// ── "+ Add Unit" (added_lines.py) ────────────────────────────────────────────
// Buildings that can take an added line.
const _ADD_LINE_BUILDINGS = new Set([12, 87, 101, 49, 45, 104, 1806, 109, 82, 1251, 1189, 1665]);
// A building that is another one upgraded trains on its slots (civ_schema.
// TRAINS_AS): the Fortified Church is the Monastery, so the Monastery's lines
// and "+" go under the church when the tree has it (#186), and either id
// saved in a line means the same building.
const _TRAINS_AS = { 1806: 104, 1189: 45 };     // the Harbor is the Dock (2.8.0)
const _home = id => _TRAINS_AS[id] ?? id;
window._ttHome = _home;
// The Castle's "+" adds its one extra unit (the user, 2026-11-13): a second
// unique unit, or any unit as a line.  No upgrade after or replacement there.
const _SIEGE_ONLY_BUILDINGS = new Set([82]);

// The game's own building upgrades a "+" under a building adds (#141,
// added_lines.BUILDING_UPGRADES): Revetments, Palisade Wall to Fortified
// Palisade Wall.  The node hangs under its building in the upgrade's age, as
// the Fortified Wall hangs under the Stone Wall; its research (the Town
// Center) is set on its panel.
// Fort Walls comes after Revetments, its Fort Wall stacked under the
// Fortified Palisade Wall as the Fortified Wall is under the Stone Wall.
const _BUILDING_UPGRADES = {
    72: { id: 'revetments', to: 119, name: 'Fortified Palisade Wall', picture: 30, age: 2 },
    119: { id: 'fort_walls', to: 2678, name: 'Fort Wall', picture: 30, age: 3, after: 'revetments' },
    // City Walls (cards 239/400 until 2.8.0): the game's City Wall, after
    // Fortified Wall at the University.  Its picture is the Fortified Wall's,
    // as its icon is.  Stacked under the Fortified Wall, as the upgrade after it
// (the user, 2026-12-04), the way Fort Wall stacks under Revetments' wall.
    155: { id: 'city_walls', to: 370, name: 'City Wall', picture: 32, age: 4, stack: true },
};
window._ttBuildingUpgrades = _BUILDING_UPGRADES;

function _applyBuildingUpgrades(treeData) {
    // Every upgrade is drawn while editing, crossed out until switched on
    // (the user, 2026-12-01: so it's plain the Palisade Wall can be upgraded);
    // elsewhere only the civ's own.
    const added = window.ttInspector ? window.ttInspector.buildingUpgrades() : [];
    for (const [fromKey, spec] of Object.entries(_BUILDING_UPGRADES)) {
        const from = Number(fromKey);
        const bu = added.find(b => b.id === spec.id);
        if (!bu && !_canEdit) continue;
        const age = (bu && bu.age) || spec.age;            // a bare {id} (a retired card) has none
        const at = treeData.buildings.findIndex(b => b.node_id === from && b.use_type === 'Building');
        if (at < 0) continue;
        const parent = treeData.buildings[at];
        // Under an upgrade node, drawn whenever that is (crossed out with it).
        if (!parent.bupgrade && _canEdit && !_isSelected(parent)) continue;
        if (parent.bupgrade || spec.stack) {
            treeData.buildings.splice(at + 1, 0, {
                age_id: age, building_id: spec.to, building_in_new_column: null, stack_under: true,
                building_upgraded_from_id: from, help_string_id: -1, id: `Building_${spec.to}_${spec.to}`,
                link_id: from, link_node_type: 'BuildingNonTech', name: spec.name, name_string_id: -1,
                node_id: spec.to, node_status: 'ResearchRequired', node_type: 'BuildingNonTech',
                picture_index: spec.picture, row: Math.max((age - 1) * 2, parent.row + 1),
                use_type: 'Building', grid: Array.from({ length: 8 }, () => [null]),
                bupgrade: { id: spec.id, from, to: spec.to, after: spec.after, off: !bu },
            });
            continue;
        }
        // Its own column, right of the stack it hangs from: the Palisade Wall's
        // column already holds the gates and the stone walls in every age.
        let end = at + 1;
        while (end < treeData.buildings.length && !hasItemsInGrid(treeData.buildings[end])
               && treeData.buildings[end].building_in_new_column !== true) end++;
        treeData.buildings.splice(end, 0, {
            age_id: age, building_id: spec.to, building_in_new_column: true,
            building_upgraded_from_id: from, help_string_id: -1, id: `Building_${spec.to}_${spec.to}`,
            link_id: from, link_node_type: 'BuildingNonTech', name: spec.name, name_string_id: -1,
            node_id: spec.to, node_status: 'ResearchRequired', node_type: 'BuildingNonTech',
            picture_index: spec.picture, row: Math.max((age - 1) * 2, parent.row),
            use_type: 'Building', grid: Array.from({ length: 8 }, () => [null]), bupgrade: { id: spec.id, from, to: spec.to, off: !bu },
        });
    }
}

// The game's own units a "+" added (added_lines.real_units): in the tree as
// their real ids, so they build as themselves, with their own Elite upgrade.
// No civ layout but their owner's has a node for them, so draw a column: the
// unit in its age, its Elite under it in the Imperial Age.
// The tree's own art when it has the unit's picture, else the game's icon read
// from the player's install (the Chronicles units: the Scythian Horse Archer).
function _realImage(id) {
    return window.ttInspector && window.ttInspector.unitImage ? window.ttInspector.unitImage(id) : undefined;
}

function _applyRealUnits(treeData) {
    const real = window.ttInspector ? window.ttInspector.realUnits() : [];
    if (!real.length) return;
    // Per building: a unit that trains at two (the Temple Guard, at the Barracks
    // and the Monastery) is drawn at both, as the Muisca's own tree draws it.
    const key = (u, b) => `${u}@${b}`;
    const have = new Set(treeData.units_techs.filter(i => i.use_type === 'Unit').map(i => key(i.node_id, i.building_id)));
    for (const b of treeData.buildings) {
        if (!b.grid || !b.grid.length || (_canEdit && !_isSelected(b))) continue;
        const mine = real.filter(r => r.building === b.node_id && _localtree.units.includes(r.base)
                                      && !have.has(key(r.base, b.node_id)));
        if (!mine.length) continue;
        const rows = b.grid.length;
        const rowOf = age => { const r = (age - 1) * 2; return r <= b.row ? b.row + 1 : r; };
        const cols = [];
        for (const r of mine) {
            have.add(key(r.base, b.node_id));
            const col = new Array(rows).fill(null);
            const row = rowOf(r.age);
            if (row >= rows) continue;
            const id = `Unit_${r.base}_${b.node_id}`;
            treeData.units_techs.push({
                id, node_id: r.base, building_id: b.node_id, use_type: 'Unit', node_type: 'Unit',
                link_id: null, link_node_type: 'BuildingTech', picture_index: r.icon,
                image_url: _realImage(r.base), name: r.name, name_string_id: -1, help_string_id: -1, age_id: r.age, row,
                real: { units: r.units, base: r.base },
            });
            col[row] = id;
            if (r.elite != null && _localtree.units.includes(r.elite)) {
                const er = Math.max(rowOf(4), row + 1);
                if (er < rows) {
                    const eid = `Unit_${r.elite}_${b.node_id}`;
                    treeData.units_techs.push({
                        id: eid, node_id: r.elite, building_id: b.node_id, use_type: 'Unit',
                        node_type: 'UnitUpgrade', link_id: r.base, link_node_type: 'Unit',
                        picture_index: r.elite_icon ?? r.icon, image_url: _realImage(r.elite),
                        name: r.elite_name || `Elite ${r.name}`,
                        name_string_id: -1, help_string_id: -1, age_id: 4, row: er,
                        real: { units: [r.elite], base: r.base },
                    });
                    col[er] = eid;
                }
            }
            cols.push(col);
        }
        if (!cols.length) continue;
        let at = 0;
        for (let c = 0; c < b.grid[0].length; c++) {
            if (b.grid.some(rw => rw[c] && String(rw[c]).startsWith('Unit_'))) at = c + 1;
        }
        for (let r = 0; r < rows; r++) b.grid[r].splice(at, 0, ...cols.map(c => c[r]));
    }
}

// The game's own units that took a line's place (added_lines.real_replacements):
// the replaced nodes become them, where they stand (the Paladin's node is the
// Savar), and a replaced unit with no pair (the Champion, after the Legionary)
// goes.  The build's F2 tree does the same (build_civ._retarget_replaced_nodes).
function _applyRealReplacements(treeData) {
    const reps = window.ttInspector ? window.ttInspector.realReplacements() : [];
    for (const r of reps) {
        if (!_localtree.units.includes(r.base)) continue;
        r.replaces.forEach((rid, i) => {
            const items = treeData.units_techs.filter(it => it.use_type === 'Unit' && it.node_id === rid
                                                            && it.building_id === r.building);
            for (const it of items) {
                const to = r.units[i];
                if (to === undefined) {
                    treeData.units_techs.splice(treeData.units_techs.indexOf(it), 1);
                    for (const b of treeData.buildings) {
                        for (const row of b.grid || []) {
                            const c = row.indexOf(it.id);
                            if (c >= 0) row[c] = null;
                        }
                    }
                    continue;
                }
                Object.assign(it, {
                    node_id: to, name: r.names[String(to)] || r.name, picture_index: r.icons[String(to)],
                    image_url: _realImage(to),
                    name_string_id: -1, help_string_id: -1,
                    real: { units: r.units, base: r.base, restore: r.replaces },
                });
                for (const o of treeData.units_techs) if (o.link_id === rid && o.building_id === r.building) o.link_id = to;
            }
        });
    }
}

// Add or take out the game's own units a "+" offered.
window._ttSetTreeUnits = function (add, remove) {
    for (const id of remove || []) {
        const i = _localtree.units.indexOf(id);
        if (i >= 0) _localtree.units.splice(i, 1);
    }
    for (const id of add || []) if (!_localtree.units.includes(id)) _localtree.units.push(id);
    _treeChanged();
    window._ttRelayout?.();
};

// Draw the draft's added lines as columns after a building's units, and, while
// editing, one more column of "+" boxes, one per age the building has.
function _applyAddedLines(treeData) {
    const lines = window.ttInspector ? window.ttInspector.addedLines() : [];
    for (const b of treeData.buildings) {
        if (!_ADD_LINE_BUILDINGS.has(b.node_id) || !b.grid || !b.grid.length) continue;
        const on = !_canEdit || _isSelected(b);
        const mine = lines.filter(l => _home(l.building) === _home(b.node_id));
        if (!on || (!mine.length && !_canEdit)) continue;
        const rows = b.grid.length;
        // The row for an age: its first row, or the next one if the building
        // itself sits there (the Stable is drawn in the Feudal row).
        const rowOf = age => { const r = (age - 1) * 2; return r <= b.row ? b.row + 1 : r; };
        const name = formatName(data.strings[b.name_string_id] || b.name).replace(/\n/g, ' ');
        // Extensions first: their tiers go under the unit they upgrade from,
        // or in a column of their own beside it when the column has no room.
        for (const line of mine.filter(l => l.from != null)) {
            const fid = `Unit_${line.from}_${b.node_id}`;
            const from = treeData.units_techs.find(i => i.id === fid);
            let col = -1, frow = -1;
            for (let r = 0; r < rows; r++) { const c = b.grid[r].indexOf(fid); if (c >= 0) { col = c; frow = r; } }
            if (col < 0 || !from || (_canEdit && !_isSelected(from))) continue;
            const place = (start, free) => {
                let prev = start;
                return line.tiers.map(t => {
                    const r = Math.max(rowOf(t.age), prev + 1);
                    prev = r;
                    return r < rows && r <= (t.age - 1) * 2 + 1 && free(r) ? r : null;
                });
            };
            let target = col, beside = null;
            let at = place(frow, r => !b.grid[r][col]);
            if (at.includes(null)) {
                for (let r = 0; r < rows; r++) b.grid[r].splice(col + 1, 0, null);
                target = col + 1;
                beside = fid;
                at = place(frow - 1, () => true);
            }
            const fromName = _nodeName(from).replace(/\n/g, ' ');
            line.tiers.forEach((t, n) => {
                if (at[n] === null) return;
                const id = `Unit_a${line.id}_${n}_${b.node_id}`;
                treeData.units_techs.push({
                    id, node_id: `a${line.id}.${n}`, building_id: b.node_id, use_type: 'Unit',
                    node_type: 'UnitUpgrade',
                    link_id: n ? `a${line.id}.${n - 1}` : line.from,
                    link_node_type: n ? 'UnitUpgrade' : from.node_type,
                    picture_index: window.ttInspector.tierIcon(line, n) ?? 0,
                    image_url: window.ttInspector.lineImage(line, n),
                    name: '', name_string_id: -1, help_string_id: -1, age_id: t.age, row: at[n],
                    beside_of: n === 0 ? beside : null,
                    added: { line: line.id, n, buildingAge: from.age_id || 1, buildingName: name,
                             fromName, fromAge: from.age_id || 1, buildingRow: b.row, fromRow: frow },
                });
                b.grid[at[n]][target] = id;
            });
        }
        // Replacements take the vanilla unit's place (Savar where the Paladin was).
        for (const line of mine.filter(l => l.replaces != null)) {
            const vid = `Unit_${line.replaces}_${b.node_id}`;
            const v = treeData.units_techs.find(i => i.id === vid);
            if (!v || (_canEdit && !_isSelected(v))) continue;
            const id = `Unit_a${line.id}_0_${b.node_id}`;
            // Later tiers need the replaced unit to end its line (added_lines.py
            // checks the same): nothing in the tree upgrades on from it.
            const lineEnds = !treeData.units_techs.some(i => i.building_id === b.node_id && i.use_type === 'Unit'
                && i.link_id === v.node_id && !i.added && (!_canEdit || _isSelected(i)));
            const added = { line: line.id, buildingAge: v.age_id || 1, buildingName: name, buildingRow: b.row,
                            replacesName: _nodeName(v).replace(/\n/g, ' '), fromAge: v.age_id || 1,
                            repRow: v.row, repEnds: lineEnds };
            treeData.units_techs.push({
                id, node_id: `a${line.id}.0`, building_id: b.node_id, use_type: 'Unit',
                node_type: v.node_type, link_id: v.link_id, link_node_type: v.link_node_type,
                replaces: v.node_id, replaced_node: v,
                picture_index: window.ttInspector.tierIcon(line, 0) ?? 0,
                image_url: window.ttInspector.lineImage(line, 0),
                name: '', name_string_id: -1, help_string_id: -1, age_id: v.age_id, row: v.row,
                added: Object.assign({ n: 0 }, added),
            });
            let col = -1;
            for (let r = 0; r < rows; r++) {
                const c = b.grid[r].indexOf(vid);
                if (c >= 0) { b.grid[r][c] = id; col = c; }
            }
            // Its later tiers, our own upgrades, down the same column.
            let prev = v.row;
            line.tiers.forEach((t, n) => {
                if (!n || col < 0 || !lineEnds) return;
                const r = Math.max(rowOf(t.age), prev + 1);
                if (r >= rows || r > (t.age - 1) * 2 + 1 || b.grid[r][col]) return;
                prev = r;
                const tid = `Unit_a${line.id}_${n}_${b.node_id}`;
                treeData.units_techs.push({
                    id: tid, node_id: `a${line.id}.${n}`, building_id: b.node_id, use_type: 'Unit',
                    node_type: 'UnitUpgrade', link_id: `a${line.id}.${n - 1}`,
                    link_node_type: n === 1 ? v.node_type : 'UnitUpgrade',
                    picture_index: window.ttInspector.tierIcon(line, n) ?? 0,
                    image_url: window.ttInspector.lineImage(line, n),
                    name: '', name_string_id: -1, help_string_id: -1, age_id: t.age, row: r,
                    added: Object.assign({ n }, added),
                });
                b.grid[r][col] = tid;
            });
        }
        const cols = [];
        for (const line of mine.filter(l => l.from == null && l.replaces == null)) {
            const col = new Array(rows).fill(null);
            let prev = -1;
            line.tiers.forEach((t, n) => {
                const id = `Unit_a${line.id}_${n}_${b.node_id}`;
                // Two tiers in one age take its two rows (Cavalier, Paladin).
                const row = Math.max(rowOf(t.age), prev + 1);
                prev = row;
                if (row >= rows || row > (t.age - 1) * 2 + 1) return;
                treeData.units_techs.push({
                    id, node_id: `a${line.id}.${n}`, building_id: b.node_id, use_type: 'Unit',
                    node_type: n ? 'UnitUpgrade' : 'Unit',
                    link_id: n ? `a${line.id}.${n - 1}` : null,
                    link_node_type: n === 0 ? 'BuildingTech' : n === 1 ? 'Unit' : 'UnitUpgrade',
                    picture_index: window.ttInspector.tierIcon(line, n) ?? 0,
                    image_url: window.ttInspector.lineImage(line, n),
                    name: '', name_string_id: -1, help_string_id: -1, age_id: t.age, row,
                    added: { line: line.id, n, buildingAge: b.age_id || 1, buildingName: name, buildingRow: b.row },
                });
                col[row] = id;
            });
            cols.push(col);
        }
        if (_canEdit) {
            const col = new Array(rows).fill(null);
            for (let age = Math.max(1, b.age_id || 1); age <= 4; age++) {
                const id = `Add_${b.node_id}_${age}`;
                const row = rowOf(age);
                if (row >= rows) continue;
                treeData.units_techs.push({
                    id, node_id: id, building_id: b.node_id, use_type: 'Add', node_type: 'AddSlot',
                    link_id: null, age_id: age, row, name: '', name_string_id: -1,
                    add: { building: b.node_id, age, buildingName: name,
                           full: b.node_id === 82 && _castleFull() },
                });
                col[row] = id;
            }
            cols.push(col);
        }
        if (!cols.length) continue;
        // After the last column holding a unit, so techs stay at the right.
        let at = 0;
        for (let c = 0; c < b.grid[0].length; c++) {
            if (b.grid.some(r => r[c] && String(r[c]).startsWith('Unit_'))) at = c + 1;
        }
        for (let r = 0; r < rows; r++) b.grid[r].splice(at, 0, ...cols.map(c => c[r]));
    }
}

// "Also train at" (added_lines.apply_also_train_at): the same units drawn
// again, as a column of their own at each other building that trains them.
// Not copies: each is the node at home under another id (`linked`), so the
// panel edits the one unit, and both carry the link badge.  Not the Castle
// (civ_schema.ALSO_AT_BUILDINGS).
const _ALSO_AT_BUILDINGS = new Set([12, 87, 101, 49, 45, 104, 1806, 109, 1189]);

// The buildings a unit at `home` can also train at, for the panel: the
// civ's own, not the Dock for a land unit (a ship trains nowhere else).
window._ttAlsoBuildings = function (home) {
    if (_home(home) === 45) return [];
    const out = [];
    for (const id of _ALSO_AT_BUILDINGS) {
        const b = _nodeIndex[`${id}_${id}`];
        if (_home(id) === _home(home) || _home(id) === 45 || !b || !_isSelected(b)) continue;
        out.push({ id, name: formatName(data.strings[b.name_string_id] || b.name).replace(/\n/g, ' ') });
    }
    return out;
};

// The buildings this civ's tree holds, for a builder unit's "Builds" (#194).
window._ttTreeBuildings = function () {
    return (_localtree.buildings || []).map(id => ({ id, name: window._ttBuildingName(id) }))
        .filter(b => b.name);
};

window._ttBuildingName = function (id) {
    const b = _nodeIndex[`${id}_${id}`];
    return b ? formatName(data.strings[b.name_string_id] || b.name).replace(/\n/g, ' ') : '';
};

function _applyAlsoTrainAt(treeData) {
    const insp = window.ttInspector;
    if (!insp) return;
    const groups = [];            // [home items in line order, buildings]
    for (const [k, e] of Object.entries(insp.edits().unit_edits || {})) {
        if (!(e.also_at || []).length) continue;
        const head = treeData.units_techs.find(i => i.use_type === 'Unit' && String(i.node_id) === k && !i.added && !i.linked);
        if (!head || (_canEdit && !_isSelected(head))) continue;
        const ids = new Set(insp.lineOf(+k).map(String));
        const items = treeData.units_techs.filter(i => i.use_type === 'Unit' && i.building_id === head.building_id
            && ids.has(String(i.node_id)) && !i.added && !i.linked && (!_canEdit || _isSelected(i)));
        groups.push([items, e.also_at]);
    }
    for (const line of insp.addedLines()) {
        if (!(line.also_at || []).length) continue;
        const items = treeData.units_techs.filter(i => i.added && !i.linked && i.added.line === line.id
            && _home(i.building_id) === _home(line.building));
        groups.push([items, line.also_at]);
    }
    for (const [items, also] of groups) {
        if (!items.length) continue;
        items.sort((a, b) => a.row - b.row);
        const home = items[0].building_id;
        const hb = treeData.buildings.find(x => x.node_id === home);
        const homeName = hb ? formatName(data.strings[hb.name_string_id] || hb.name).replace(/\n/g, ' ') : '';
        for (const bid of also) {
            const b = treeData.buildings.find(x => _home(x.node_id) === _home(bid) && (!_canEdit || _isSelected(x)));
            if (!b || !b.grid || !b.grid.length) continue;
            if (_home(bid) === 45 || _home(home) === 45) continue;  // ships only at the Dock (or Harbor)
            const rows = b.grid.length;
            const rowOf = age => { const r = (age - 1) * 2; return r <= b.row ? b.row + 1 : r; };
            const col = new Array(rows).fill(null);
            let prev = -1, first = true;
            for (const src of items) {
                const id = src.id.replace(/_\d+$/, `_${bid}`);
                if (treeData.units_techs.some(i => i.id === id)) continue;     // the game trains it there already
                const row = Math.max(rowOf(src.age_id || 1), prev + 1);
                if (row >= rows) break;
                prev = row;
                treeData.units_techs.push(Object.assign({}, src, {
                    id, building_id: bid, row, beside_of: null,
                    link_id: first ? null : src.link_id,
                    link_node_type: first ? 'BuildingTech' : src.link_node_type,
                    node_type: first ? 'Unit' : src.node_type,
                    linked: { home, homeName, homeId: src.id },
                }));
                first = false;
                col[row] = id;
            }
            if (!col.some(Boolean)) continue;
            let at = 0;
            for (let c = 0; c < b.grid[0].length; c++) {
                if (b.grid.some(r => r[c] && String(r[c]).startsWith('Unit_'))) at = c + 1;
            }
            for (let r = 0; r < rows; r++) b.grid[r].splice(at, 0, col[r]);
        }
    }
}

// "Available from" an earlier age (an "age" in a unit or tech edit): the node
// moves up to that age's row when its column has room there, and says so.
function _applyAgeMoves(treeData) {
    const e = window.ttInspector ? window.ttInspector.edits() : null;
    if (!e) return;
    // A building moves up to its new age's row, its column with it, and its
    // hover says when it's available (#122).  Its units and techs may then
    // move as early as it (_ttMinAge reads age_id).
    for (const b of treeData.buildings) {
        const age = (e.unit_edits[String(b.node_id)] || {}).age;
        // Later (add_unit_need): it stays where it's drawn, its hover says when.
        if (age && age > b.age_id) { b.age_later = age; continue; }
        if (!age || age >= b.age_id) continue;
        b.age_moved = age;
        b.age_id = age;
        b.row = Math.min(b.row, (age - 1) * 2);
    }
    for (const item of treeData.units_techs) {
        const ed = item.use_type === 'Unit' ? e.unit_edits[String(item.node_id)]
            : item.use_type === 'Tech' ? e.tech_edits[String(item.node_id)] : null;
        const age = ed && ed.age;
        if (age && age > item.age_id && item.use_type === 'Unit') { item.age_later = age; continue; }
        if (!age || age >= item.age_id) continue;
        const b = treeData.buildings.find(x => x.node_id === item.building_id);
        if (!b || !b.grid) continue;
        let col = -1, row = -1;
        b.grid.forEach((r, i) => { const c = r.indexOf(item.id); if (c >= 0) { col = c; row = i; } });
        item.age_moved = age;
        item.age_id = age;
        if (col < 0) continue;
        // Below whatever sits above it in the column (the unit before it).
        let above = -1;
        for (let r = row - 1; r >= 0; r--) if (b.grid[r][col]) { above = r; break; }
        const first = Math.max((age - 1) * 2, b.row + 1);
        const to = [first, first + 1].find(r => r <= (age - 1) * 2 + 1 && r > above && r < row && !b.grid[r][col]);
        if (to === undefined) continue;
        b.grid[row][col] = null;
        b.grid[to][col] = item.id;
        item.row = to;
    }
}

// The earliest age the panel offers for a node: its building's, and the
// node before it in its line.
window._ttMinAge = function (item) {
    if (item.use_type === 'Building') {
        // A building is held back by the one it hangs off (Siege Workshop: the
        // Blacksmith), not by itself (#122).
        const up = item.building_upgraded_from_id;
        const from = up != null && up !== -1 ? up : item.link_id;
        const parent = from != null && from !== -1 ? _nodeIndex[`${from}_${from}`] : null;
        return parent ? parent.age_id || 1 : 1;
    }
    const b = _nodeIndex[`${item.building_id}_${item.building_id}`];
    const prev = item.link_id != null ? _nodeIndex[`${item.building_id}_${item.link_id}`] : null;
    return Math.max(b ? b.age_id || 1 : 1, prev && prev.use_type !== 'Building' ? prev.age_id || 1 : 1);
};

// The units and techs a building's column holds in this civ, for the panel's
// "Move its units and techs up" (added tiers keep their own ages).
window._ttItemsOf = function (buildingId) {
    return (_buildingItems[buildingId] || []).filter(it => !it.add && !it.added && !it.uu
        && (it.use_type === 'Unit' || it.use_type === 'Tech') && (!_canEdit || _isSelected(it)));
};

// A line changed shape: redraw (the panel re-opens its node via rebind).
window._ttRelayout = function () {
    if (_currentCivName) civ(_currentCivName);
};

function civ(civName) {
    _currentCivName = civName;
    const era = (data.civs && data.civs[civName]) ? data.civs[civName].era : 'base';

    loadJson(_treeroot + '/' + civName.toUpperCase() + '.json', function (treeData) {
        _stripCastleUuAndUt(treeData);
        // The Dock's ships first: the Harbor takes the Dock's columns whole.
        _applySiegeShipLayout(treeData);
        _applyUniqueBuildings(treeData);
        _applyBuildingVariantLayout(treeData);
        _applyDonjonTiles(treeData);
        _applyAgeMoves(treeData);
        _applyRealReplacements(treeData);
        _applyRealUnits(treeData);
        _applyAddedLines(treeData);
        _applyAlsoTrainAt(treeData);
        _applyBuildingUpgrades(treeData);
        const root = document.getElementById('root');
        if (root) document.getElementById('techtree').removeChild(root);

        const tree_height = Math.max(window.innerHeight - 80, 100);
        const row_height  = tree_height / 4;
        const element_height = row_height * 0.42;

        const connections = [];
        const index = {};
        _nodeIndex = {};
        _successorIndex = {};
        _buildingItems = {};
        _itemToBuilding = {};
        // Guarantee always-on buildings are present in _localtree regardless of
        // saved state.  Camps count as always-on only while no regional building
        // has replaced them.
        for (const id of _forcedOnBuildings()) {
            if (!_localtree.buildings.includes(id)) _localtree.buildings.push(id);
        }
        for (const building of treeData.buildings) {
            index[building.id] = building;
            // Buildings are keyed as node_id_node_id (since building_id === node_id for buildings).
            _nodeIndex[`${building.node_id}_${building.node_id}`] = building;
            // Use building_upgraded_from_id (not link_id) to determine the real
            // upgrade chain, avoiding false dependencies like Outpost→Watch Tower.
            const fromId = building.building_upgraded_from_id;
            if (fromId !== undefined && fromId !== -1) {
                const parentKey = `${fromId}_${fromId}`;
                if (!_successorIndex[parentKey]) _successorIndex[parentKey] = [];
                _successorIndex[parentKey].push(building);
            }
        }
        for (const item of treeData.units_techs) {
            index[item.id] = item;
            // The Camel Rider hangs under the Camel Scout, but it needs no Scout:
            // every camel civ but the Gurjaras gets Riders at the Castle Age
            // without ever having Scouts (#110).  Ticked or unticked on its own.
            if (item.id === 'Unit_329_101') item.independent = true;
            // Key by building_id+node_id to avoid conflicts when different buildings
            // share a node_id (e.g. node 93 = Spearman in Barracks AND a University tech).
            _nodeIndex[`${item.building_id}_${item.node_id}`] = item;
            if (item.link_id !== null && item.link_id !== undefined && item.link_id !== -1) {
                const parentKey = `${item.building_id}_${item.link_id}`;
                if (!_successorIndex[parentKey]) _successorIndex[parentKey] = [];
                _successorIndex[parentKey].push(item);
            }
            if (!_buildingItems[item.building_id]) _buildingItems[item.building_id] = [];
            _buildingItems[item.building_id].push(item);
            // Used by highlightPath to climb to the parent building even when no
            // visual connection line exists (e.g. Caravan/Guilds stacked below Trade Cart).
            _itemToBuilding[item.id] = index[`Building_${item.building_id}_${item.building_id}`] || null;
            item.y = item.row * row_height / 2 + TOP_PADDING;
        }

        let startX = 172, width = 0, previousRow = 0;
        let previousBuildingInOwnColumn = true, previousNodeType = '';
        for (let building of treeData.buildings) {
            const thisBuildingWidth = building.grid[0].length * (element_height + PADDING_BETWEEN_COLUMNS);
            if (building.stack_under) {             // a building upgrade under another (the Fort Wall)
                width = Math.max(width, thisBuildingWidth);
            } else if (building.building_in_new_column === true || previousBuildingInOwnColumn
                    || hasItemsInGrid(building) || previousRow > building.row
                    || previousNodeType !== building.node_type) {
                startX += width + PADDING;
                width = thisBuildingWidth;
            } else {
                width = Math.max(width, thisBuildingWidth);
                if (previousRow === building.row) building.row++;
            }
            // A building moved to an earlier age stays on its age's row beside
            // the one it hangs from (the Siege Workshop by the Blacksmith):
            // one row down would sit on its own units, moved up with it.
            if (building.link_id !== -1 && !building.age_moved) {
                for (let lb of treeData.buildings) {
                    if (lb.node_id === building.link_id && lb.row === building.row) building.row++;
                }
            }
            building.x = startX + width / 2 - (element_height + PADDING_BETWEEN_COLUMNS) / 2;
            building.y = building.row * row_height / 2 + TOP_PADDING;
            for (let r = 0; r < building.grid.length; r++) {
                for (let c = 0; c < building.grid[r].length; c++) {
                    const iId = building.grid[r][c];
                    if (iId) index[iId].x = startX + c * (element_height + PADDING_BETWEEN_COLUMNS);
                }
            }
            previousRow = building.row;
            previousNodeType = building.node_type;
            previousBuildingInOwnColumn = building.building_in_new_column !== false;
        }
        startX += width;

        for (let building of treeData.buildings) {
            if (building.building_upgraded_from_id !== -1 && building.building_upgraded_from_id !== null) {
                for (let lb of treeData.buildings) {
                    if (lb.node_id === building.building_upgraded_from_id) connections.push([lb.id, building.id]);
                }
            } else if (building.link_id !== -1) {
                for (let lb of treeData.buildings) {
                    if (lb.node_id === building.link_id && building.link_node_type === lb.node_type
                            && ((lb.building_in_new_column !== false) || (lb.node_id === building.building_id))) {
                        connections.push([lb.id, building.id]);
                    }
                }
            }
            for (let r = 0; r < building.grid.length; r++) {
                for (let c = 0; c < building.grid[r].length; c++) {
                    const iId = building.grid[r][c];
                    if (!iId) continue;
                    const item = index[iId];
                    if (item.add) continue;                  // a "+" box joins nothing
                    if (item.beside_of) connections.push([item.beside_of, item.id]);
                    if (item.link_id !== -1 && item.link_id !== null) {
                        let topFound = false;
                        for (let sr = r - 1; sr >= 0; sr--) {
                            const topId = building.grid[sr][c];
                            if (topId) {
                                const top = index[topId];
                                if ((item.link_id === top.node_id || item.link_id === top.replaces)
                                        && item.link_node_type === top.node_type)
                                    connections.push([top.id, item.id]);
                                topFound = true;
                                break;
                            }
                        }
                        // Horse Collar names the Farm (BuildingTech 50), which is
                        // never in its column: head of the column, it hangs off
                        // the building it sits under (Mill, Settlement, Folwark),
                        // as the Mapuche layout links it.  #209.
                        if (!topFound && item.link_node_type === 'BuildingTech')
                            connections.push([building.id, item.id]);
                    } else {
                        let drawToBldg = true;
                        for (let sr = r - 1; sr >= 0; sr--) {
                            if (building.grid[sr][c]) { drawToBldg = false; break; }
                        }
                        if (drawToBldg) connections.push([building.id, item.id]);
                    }
                }
            }
        }

        parentConnections = new Map();
        connections.forEach(([parent, child]) => {
            if (!parentConnections.has(child)) parentConnections.set(child, []);
            parentConnections.get(child).push(parent);
        });

        const tree_width = startX + PADDING_BETWEEN_COLUMNS;
        // Room for the last row's tiles, which reach past the window on a short one.
        const draw = SVG().addTo('#techtree').id('root')
            .size(tree_width, Math.max(tree_height, Math.ceil(3.5 * row_height + TOP_PADDING + element_height + 4)))
            .click((e) => { if (e.target.id === 'root') hideHelp(); });
        document.getElementById('techtree').onclick = (e) => { if (e.target.id === 'techtree') hideHelp(); };

        // Age row highlights (subtle amber on parchment)
        draw.rect(tree_width, row_height).attr({ fill: '#7a5010', opacity: 0.2 }).click(hideHelp);
        draw.rect(tree_width, row_height).attr({ fill: '#7a5010', opacity: 0.2 }).click(hideHelp).y(row_height * 2);

        // Age icons
        const icon_height = Math.min(row_height / 2, 112);
        const icon_width = 112;
        const vertical_spacing = (row_height - icon_height) / 2 - 10;
        const margin_left = 20;
        const image_urls = AGE_IMAGES[era] || AGE_IMAGES['base'];
        const age_name_list = getAgeNames(era);
        for (let i = 0; i < image_urls.length; i++) {
            const grp = draw.group().click(hideHelp);
            const img = grp.image(_imgroot + '/Ages/' + image_urls[i])
                .size(icon_width, icon_height).x(margin_left).y(row_height * i + vertical_spacing);
            grp.text(age_name_list[i] || '')
                .font({ size: 16, weight: 'bold' })
                .cx(icon_width / 2 + margin_left)
                .y(img.attr('y') + img.attr('height') + 5);
        }

        // Connection lines
        const cg = draw.group().attr({ id: 'connection_lines' });
        for (let conn of connections) {
            const from = index[conn[0]], to = index[conn[1]];
            const off = element_height / 2;
            // Halfway down the gap under the parent, which shrinks as tiles grow.
            const ih = from.y + element_height + (row_height / 2 - element_height) / 2;
            cg.polyline([from.x + off, from.y + off, from.x + off, ih, to.x + off, ih, to.x + off, to.y + off])
                .attr({ id: `connection_${conn[0]}_${conn[1]}`, fill: 'none', stroke: 'rgba(60,30,10,0.6)', 'stroke-width': 1.5 })
                .addClass('connection').click(hideHelp);
        }

        // Draw all nodes
        for (const building of treeData.buildings) {
            drawItem(building, element_height, tree_height, draw);
            drawGrid(building, element_height, tree_height, draw, index);
        }
        // Enable All / Disable All redraw the tree: keep the panel on its node.
        if (_canEdit) window.ttInspector?.rebind(Object.values(_nodeIndex), element_height);
    });
}

// ── showTechtree — wizard embed API ──────────────────────────────────────────
//
// civName:     civ whose layout to display (e.g. "Britons", or null for "full")
// initialTree: [[unitIds], [buildingIds], [techIds]] — starting selection
// relativepath: Flask static prefix, e.g. "/static"
//
// The tree's styles (no external CSS file is loaded in the wizard).  Also the
// unit picker's, which opens outside the tree too (the starting scout, #134).
function _ttEnsureStyles() {
    if (document.getElementById('tt-tree-styles')) return;
    const ttStyle = document.createElement('style');
    ttStyle.id = 'tt-tree-styles';
    ttStyle.textContent = `
        .connection.is-highlight { stroke: #fff !important; stroke-width: 2px !important; }
        #techtree svg, #techtree svg text { -webkit-user-select: none; user-select: none; }
        .node.is-highlight .node__overlay { outline: 2px solid #fff; border-radius: 2px; }
        #helptext {
            background: rgba(245,225,170,0.97);
            border: 1px solid #8b6d35;
            border-radius: 6px;
            padding: 9px 12px;
            font-size: 14px;
            color: #2a1a05;
            pointer-events: none;
            box-shadow: 2px 3px 10px rgba(0,0,0,0.25);
            width: 400px;
            line-height: 1.4;
        }
        #helptext details { display: none; }
        .node.tt-selected .node__overlay { outline: 3px solid #ffd76a; outline-offset: 1px; border-radius: 2px; }
        .tt-edited-dot { fill: #ffd76a; stroke: #5a3a08; stroke-width: 1.5px; pointer-events: none; }
        /* "Also train at": the chain on both of a unit's nodes, and its other
           nodes outlined while one is selected. */
        .tt-link-badge { pointer-events: none; }
        .tt-link-badge circle { fill: #2f5d8a; stroke: #f3e3b5; stroke-width: 1.5px; }
        .tt-link-badge rect { fill: none; stroke: #fff; stroke-width: 1.6px; }
        .node.tt-twin .node__overlay { outline: 2px dashed #ffd76a; outline-offset: 1px; border-radius: 2px; }
        .tt-insp-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 4px; }
        .tt-insp-chip { display: inline-flex; align-items: center; gap: 6px; padding: 3px 4px 3px 9px; font-size: 12px; font-weight: 600;
            background: rgba(47,93,138,.14); border: 1px solid rgba(47,93,138,.45); border-radius: 12px; color: #1f3d5c; }
        .tt-insp-chip .tt-insp-x { width: 18px; height: 18px; border-radius: 50%; }
        .tt-insp-linked { display: flex; gap: 8px; align-items: flex-start; padding: 7px 10px; margin-bottom: 8px; font-size: 12px;
            background: rgba(47,93,138,.12); border: 1px solid rgba(47,93,138,.4); border-radius: 5px; color: #1f3d5c; }
        .tt-insp-linked i { margin-top: 2px; }
        /* The panel is a sheet of parchment laid over the right of the tree: the
           torn edges are transparent, so the tree shows around them.  A 9-slice
           border-image keeps the edges at their size however tall the panel is. */
        #tt-inspector-frame {
            position: absolute; top: 6px; right: 6px; bottom: 6px; width: 390px; z-index: 5;
            border-style: solid; border-width: 30px 28px;
            border-image: url('/static/img/parchment-panel.webp') 60 56 fill / 30px 28px stretch;
            filter: drop-shadow(0 8px 14px rgba(0,0,0,.6)) drop-shadow(0 1px 2px rgba(0,0,0,.4));
            display: flex;
        }
        #tt-inspector {
            flex: 1; overflow-y: auto; min-height: 0; padding: 4px 8px 12px 4px;
            color: #2e1d08; font: 13px/1.35 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            scrollbar-width: thin; scrollbar-color: rgba(110,75,30,.55) transparent;
        }
        #tt-inspector > * { animation: tt-insp-in .18s ease-out; }
        @keyframes tt-insp-in { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: none; } }
        #techtree { padding-right: 400px; }
        /* The tree's own scrollbars: thin and brown, faint until you point at
           the tree or scroll it, so they stay findable without the grey bar. */
        #tt-tree-wrap { scrollbar-width: thin; scrollbar-color: rgba(70,42,12,.28) transparent; }
        #tt-tree-wrap:hover, #tt-tree-wrap.is-scrolling { scrollbar-color: rgba(70,42,12,.75) rgba(70,42,12,.12); }
        .tt-insp-empty { color: #5a4420; line-height: 1.5; text-align: center; padding-top: 18px; }
        .tt-insp-empty-title, .tt-insp-title {
            font-family: 'Cinzel', 'Times New Roman', serif; font-weight: 700; color: #3a1f04;
            text-shadow: 0 1px 0 rgba(255,245,215,.6); }
        .tt-insp-empty-title { font-size: 20px; margin-bottom: 8px; }
        .tt-insp-title { font-size: 19px; line-height: 1.15; }
        .tt-insp-hint { margin-top: 10px; font-size: 12px; font-style: italic; opacity: .8; }
        .tt-insp-kind { font-size: 10.5px; text-transform: uppercase; letter-spacing: .14em; color: #7a5424; margin-top: 3px; font-weight: 600; }
        .tt-insp-head { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; padding-bottom: 10px;
            border-bottom: 1px solid transparent;
            border-image: linear-gradient(90deg, rgba(110,75,30,0), rgba(110,75,30,.55), rgba(110,75,30,0)) 1; }
        .tt-insp-icon { width: 52px; height: 52px; flex-shrink: 0; border-radius: 3px;
            border: 2px solid #6b4a1c; box-shadow: 0 0 0 1px #d9b86a, 0 3px 6px rgba(0,0,0,.35); }
        .tt-insp-include { display: flex; align-items: center; gap: 8px; font-weight: 600; cursor: pointer; margin-top: 10px;
            padding: 7px 10px; background: rgba(110,75,30,.12); border: 1px solid rgba(110,75,30,.25); border-radius: 5px; }
        /* A checkbox dressed as a switch: crimson off, green on. */
        .tt-insp-include input { appearance: none; -webkit-appearance: none; flex: none; margin: 0; cursor: inherit;
            position: relative; width: 36px; height: 20px; border-radius: 10px;
            background: #8C2020; border: 1px solid #6D1818; box-shadow: inset 0 1px 3px rgba(0,0,0,.35);
            transition: background .15s, border-color .15s; }
        .tt-insp-include input::after { content: ''; position: absolute; top: 2px; left: 2px; width: 14px; height: 14px;
            border-radius: 50%; background: linear-gradient(#fbf3dc, #e2cf9e); box-shadow: 0 1px 2px rgba(0,0,0,.45);
            transition: transform .15s; }
        .tt-insp-include input:checked { background: #3f6b1e; border-color: #2c4d14; }
        .tt-insp-include input:checked::after { transform: translateX(16px); }
        .tt-insp-include input:focus-visible { outline: 2px solid #b8860b; outline-offset: 2px; }
        .tt-insp-include input:disabled { opacity: .6; }
        @media (prefers-reduced-motion: reduce) { .tt-insp-include input, .tt-insp-include input::after { transition: none; } }
        .tt-insp-include.is-locked { cursor: default; opacity: .75; }
        .tt-insp-section { margin: 18px 0 8px; font: 700 13px 'Cinzel', 'Times New Roman', serif;
            letter-spacing: .06em; color: #5a3306; padding-bottom: 4px;
            border-bottom: 1px solid transparent;
            border-image: linear-gradient(90deg, rgba(110,75,30,.6), rgba(110,75,30,0)) 1;
            display: flex; justify-content: space-between; align-items: baseline; }
        .tt-insp-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 12px; }
        .tt-insp-row { display: flex; flex-direction: column; gap: 2px; margin-top: 4px; }
        .tt-insp-label { font-size: 12px; font-weight: 500; color: #4a2e0c; display: flex; justify-content: space-between; gap: 4px; }
        /* One line per label, so the grid's rows stay even; a long one ends in an
           ellipsis and says it all on hover (STAT_TIPS). */
        .tt-insp-grid .tt-insp-label { white-space: nowrap; min-width: 0; }
        .tt-insp-grid .tt-insp-label-text { overflow: hidden; text-overflow: ellipsis; min-width: 0; }
        .tt-insp-grid .tt-insp-base { flex: none; }
        .tt-insp-base { opacity: .7; font-size: 11px; font-style: italic; font-weight: 400; }
        .tt-insp-num { width: 100%; padding: 4px 7px; border: 1px solid rgba(110,75,30,.45); border-radius: 4px;
            background: rgba(255,250,235,.55); color: #2e1d08; font: 600 13px 'Inter', sans-serif;
            font-variant-numeric: tabular-nums; box-shadow: inset 0 1px 2px rgba(80,50,10,.15);
            transition: border-color .12s, box-shadow .12s, background .12s; }
        .tt-insp-num::placeholder { color: #3e2a10; opacity: .8; font-weight: 500; }
        .tt-insp-num:hover:not(:disabled) { border-color: rgba(110,75,30,.8); }
        .tt-insp-num:focus { outline: none; border-color: #a8740f; background: rgba(255,252,242,.9);
            box-shadow: 0 0 0 3px rgba(212,160,40,.3); }
        .tt-insp-num.is-edited { border-color: #b07a10; background: rgba(255,226,140,.55); color: #4a2a00; }
        .tt-insp-num:disabled { background: rgba(255,255,255,.18); box-shadow: none; }
        /* Input group: the stat's icon joined to the left of its box. */
        .tt-insp-group { display: flex; align-items: stretch; }
        .tt-insp-addon { flex: 0 0 30px; display: flex; align-items: center; justify-content: center;
            border: 1px solid rgba(110,75,30,.45); border-right: 0; border-radius: 4px 0 0 4px;
            background: rgba(110,75,30,.16); transition: border-color .12s, background .12s; }
        .tt-insp-addon img { width: 18px; height: 18px; object-fit: contain;
            filter: drop-shadow(0 1px 1px rgba(0,0,0,.35)); }
        .tt-insp-group .tt-insp-num { border-radius: 0 4px 4px 0; min-width: 0; }
        .tt-insp-group:hover .tt-insp-addon { border-color: rgba(110,75,30,.8); }
        .tt-insp-group:focus-within { border-radius: 4px; box-shadow: 0 0 0 3px rgba(212,160,40,.3); }
        .tt-insp-group .tt-insp-num:focus { box-shadow: none; }
        .tt-insp-group:focus-within .tt-insp-addon { border-color: #a8740f; background: rgba(212,160,40,.25); }
        .tt-insp-group:has(.is-edited) .tt-insp-addon { border-color: #b07a10; background: rgba(255,226,140,.7); }
        .tt-insp-cost { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 12px; }
        .tt-insp-res { display: grid; grid-template-columns: 18px 1fr; grid-template-rows: auto auto;
            column-gap: 5px; align-items: center; font-size: 12px; font-weight: 500; color: #4a2e0c; }
        .tt-insp-res img { width: 18px; height: 18px; grid-row: 1; filter: drop-shadow(0 1px 1px rgba(0,0,0,.3)); }
        .tt-insp-res .tt-insp-num { grid-column: 1 / span 2; }
        .tt-insp-res.is-off { opacity: .4; }
        .tt-insp-note { font-size: 12px; font-style: italic; color: #5a3d14; margin-top: 6px; line-height: 1.4; }
        .tt-insp-error { color: #9b1c1c; font-size: 12px; font-weight: 600; margin-top: 4px; }
        .tt-insp-error:empty { display: none; }
        .tt-insp-loading { opacity: .7; margin-top: 10px; font-style: italic; }
        .tt-insp-bonus { display: grid; grid-template-columns: 1fr 70px 22px; gap: 6px; align-items: center; margin-top: 4px; }
        .tt-insp-bonus-add { display: grid; grid-template-columns: 1fr 60px auto; gap: 6px; margin-top: 8px; }
        .tt-insp-bonus-add select { font-size: 12px; padding: 3px; border: 1px solid rgba(110,75,30,.45); border-radius: 4px;
            background: rgba(255,250,235,.55); color: #2e1d08; }
        .tt-insp-x, .tt-insp-add, .tt-insp-reset, .tt-insp-link {
            border: 1px solid #7a5424; background: linear-gradient(#f6e2a8, #e2c27a); color: #3a2208;
            border-radius: 4px; cursor: pointer; font-size: 12px; font-weight: 600;
            box-shadow: 0 1px 2px rgba(0,0,0,.2), inset 0 1px 0 rgba(255,255,255,.5); }
        .tt-insp-x:hover, .tt-insp-add:hover, .tt-insp-reset:hover { background: linear-gradient(#fbecc0, #e9cd8c); }
        .tt-insp-x { padding: 0; line-height: 18px; }
        /* "+ Add Unit" */
        .tt-add-slot { cursor: pointer; }
        .tt-add-slot .tt-add-bg { transition: fill-opacity .12s; }
        .tt-ext-btn { opacity: 0; pointer-events: none; cursor: pointer; transition: opacity .1s; }
        .node.show-ext .tt-ext-btn { opacity: 1; pointer-events: all; }
        .tt-ext-btn:hover circle { fill: #6b4a14; }
        .tt-unit-picker .tt-pick-grid { max-height: none; overflow: visible;
            grid-template-columns: repeat(auto-fill, minmax(118px, 1fr)); }
        .tt-unit-picker .tt-pick-stats { font-size: .68rem; opacity: .75; line-height: 1.2; }
        .tt-unit-picker .tt-pick-stats i { font-size: .6rem; margin-left: 2px; }
        .tt-unit-picker .tt-pick-suggest { padding: 8px 10px 10px; border-radius: 6px;
            background: rgba(184,134,11,.10); border: 1px solid rgba(184,134,11,.35); }
        .tt-unit-picker .tt-pick-suggest-head { font-weight: 600; font-size: .8rem; margin-bottom: 6px; }
        .tt-unit-picker .tt-pick-suggest-head .btn-link, .tt-unit-picker .tt-pick-suggest-head a { font-size: .75rem; font-weight: 400; text-decoration: none; color: #7a5c2e; }
        .tt-unit-picker .tt-pick-saved-msg:empty { display: none; }
        .tt-unit-picker .tt-pick-saved-msg { margin-bottom: 6px; }
        .tt-unit-picker .tt-pick-saved-card { position: relative; }
        .tt-unit-picker .tt-pick-saved-tools { display: flex; justify-content: center; gap: 10px; margin-top: 3px; }
        .tt-unit-picker .tt-pick-saved-tools > * { border: 0; background: none; padding: 0; font-size: .72rem;
            color: var(--ink-mid, #5a5048); }
        .tt-unit-picker .tt-pick-saved-tools > *:hover { color: #7a5c2e; }
        .tt-insp-lookrow { display: flex; flex-direction: row; align-items: center; gap: 8px; margin: 10px 0 2px; }
        .tt-insp-lookrow .tt-insp-label { flex: none; }
        .tt-insp-lookimg { width: 26px; height: 26px; border-radius: 3px; flex: none; }
        .tt-unit-picker .uu-badge-hero { background: #b8860b; color: #fff; }
        .tt-unit-picker .modal-footer .uu-badge { position: static; }
        .tt-unit-picker .modal-body { min-height: 60vh; }
        /* Above the full-screen tree (z-index 9999), and so is the unit preview it opens. */
        .tt-unit-picker { z-index: 10060; }
        body.tt-picker-open .modal-backdrop { z-index: 10055; }
        body.tt-picker-open .modal-backdrop ~ .modal-backdrop { z-index: 10065; }
        body.tt-picker-open #modal-unit-preview { z-index: 10070; }
        .tt-add-slot:hover .tt-add-bg { fill-opacity: .32; }
        .tt-add-slot.is-dim .tt-add-bg { fill-opacity: .06; }
        .tt-add-slot.is-dim { opacity: .55; }
        .tt-add-slot.is-full { opacity: .35; }
        /* The Unique Unit step's panels, moved into the side panel: one column. */
        .tt-uu-host .col-md-6 { flex: 0 0 100%; max-width: 100%; }
        .tt-uu-host .card { margin-top: 10px; }
        .tt-add-slot.is-full:hover { opacity: .6; }
        .tt-insp-search { width: 100%; margin: 6px 0 2px; box-sizing: border-box; }
        .tt-insp-picks { display: flex; flex-direction: column; gap: 2px; max-height: 260px; overflow-y: auto; }
        .tt-insp-pick { display: flex; align-items: center; gap: 8px; padding: 3px 6px; text-align: left;
            border: 1px solid transparent; border-radius: 4px; background: transparent; cursor: pointer;
            color: #2e1d08; font-size: 12px; }
        .tt-insp-pick:hover, .tt-insp-pick:focus-visible { background: rgba(255,250,235,.6); border-color: rgba(110,75,30,.45); }
        .tt-insp-pick img { width: 26px; height: 26px; flex: none; }
        .tt-insp-pick[hidden] { display: none; }
        .tt-insp-line { margin-bottom: 8px; padding-bottom: 8px; border-bottom: 1px solid rgba(110,75,30,.25); }
        .tt-insp-line .tt-insp-baserow { display: flex; flex-direction: row; align-items: baseline; gap: 8px; text-align: left; }
        .tt-insp-basename { font-weight: 600; flex: 1; }
        .tt-insp-tiers { display: flex; flex-direction: column; gap: 4px; margin: 6px 0; }
        .tt-insp-tier { display: grid; grid-template-columns: 1fr auto 22px; gap: 6px; align-items: center;
            padding: 2px 4px; border-radius: 4px; }
        .tt-insp-tier.is-current { background: rgba(255,250,235,.55); outline: 1px solid rgba(110,75,30,.35); }
        .tt-insp-tier-name { text-align: left; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
            background: none !important; border: none !important; box-shadow: none !important; padding: 2px 0; }
        .tt-insp-tier select, .tt-insp-line select { font-size: 12px; padding: 3px; border: 1px solid rgba(110,75,30,.45);
            border-radius: 4px; background: rgba(255,250,235,.55); color: #2e1d08; max-width: 100%; }
        .tt-insp-line .tt-insp-row select { width: 100%; }
        .tt-insp-desc { width: 100%; box-sizing: border-box; resize: vertical; font: inherit; font-size: 12px; }
        .tt-insp-link { border: none; background: none; box-shadow: none; text-decoration: underline; text-transform: none;
            letter-spacing: 0; font: 400 12px 'Inter', sans-serif; padding: 0; color: #6b3f06; }
        .tt-insp-fu { font-size: 11.5px; color: #5a3d14; min-height: 0; line-height: 1.3; }
        .tt-insp-fu:empty { display: none; }
        .tt-insp-text { font-variant-numeric: normal; }
        .tt-insp-name-row { margin-bottom: 4px; }
        .tt-insp-fu b { color: #2e1d08; font-weight: 700; }
        .tt-insp-fu[title]:not([title=""]) { cursor: help; }
        .tt-insp-bonus .tt-insp-fu { grid-column: 1 / -1; margin-top: -2px; }
        .tt-insp-fu-status { font: italic 400 11px 'Inter', sans-serif; letter-spacing: 0; color: #7a5424; }
        .tt-insp-reset { margin-top: 18px; width: 100%; padding: 6px; font-family: 'Cinzel', serif; letter-spacing: .04em; }
        .tt-insp-saved { margin-top: 6px; text-align: left; }
        .tt-insp-saved-sub { display: block; font-family: system-ui, sans-serif; font-size: 11px; letter-spacing: 0; opacity: .75; }
    `;
    document.head.appendChild(ttStyle);
}
window._ttEnsureStyles = _ttEnsureStyles;

window.showTechtree = function showTechtree(civName, initialTree, relativepath) {
    relativepath = relativepath || '/static';
    _imgroot  = relativepath + '/aoe2techtree/img';
    _treeroot = relativepath + '/aoe2techtree/data/trees';
    _locroot  = relativepath + '/aoe2techtree/data/locales';
    _canEdit  = true;

    // Normalise initialTree: [[units],[buildings],[techs]] or null/undefined
    _localtree = {
        units:     (initialTree && initialTree[0]) ? initialTree[0].slice() : [],
        buildings: (initialTree && initialTree[1]) ? initialTree[1].slice() : [],
        techs:     (initialTree && initialTree[2]) ? initialTree[2].slice() : [],
    };

    // Hide the rest of the page
    // Not the modals parked on <body> (the unit picker, the unit preview): one
    // opened before the tree (the starting scout's picker) stayed hidden in it,
    // a backdrop with nothing on it.  Only what this hides is shown again.
    document.querySelectorAll('body > *').forEach(el => {
        if (el.hidden || el.matches('.modal, .modal-backdrop, .toast-container, script, style')) return;
        el.hidden = true;
        el.dataset.ttHid = '1';
    });

    // Build overlay container
    const container = document.createElement('div');
    container.id = 'tt-container';
    container.style.cssText = [
        'position:fixed;inset:0;z-index:9999;display:flex;flex-direction:column;overflow:hidden;',
        'background:#c8a96e url("/static/aoe2techtree/img/Backgrounds/bg_aoe2_hd_paper.jpg") repeat;',
    ].join('');

    // Toolbar
    const toolbar = document.createElement('div');
    toolbar.id = 'tt-toolbar';
    toolbar.style.cssText = 'display:flex;align-items:center;gap:8px;padding:6px 10px;background:rgba(60,30,10,0.82);border-bottom:2px solid #7a5c2e;flex-shrink:0;';

    const btnStyle = 'padding:5px 12px;border:1px solid rgba(255,255,255,0.25);border-radius:4px;cursor:pointer;font-size:13px;';
    const mkBtn = (label, bg, fn) => {
        const b = document.createElement('button');
        b.textContent = label;
        b.style.cssText = btnStyle + 'background:' + bg + ';color:#fff;';
        b.onclick = fn;
        return b;
    };

    const doneBtn  = mkBtn('Save & Exit Tech Tree', '#2c5729', _saveTechTree);
    const fillBtn  = mkBtn('Enable All',     '#4a3a10', _fillAll);
    const resetBtn = mkBtn('Disable All',    '#5a1a1a', _disableAll);
    const hint     = document.createElement('span');
    hint.style.cssText = 'color:#aaa;font-size:12px;margin-left:8px;';
    hint.textContent = 'Click a unit, building or tech for its details. Shift-click to turn it on or off. '
                     + 'The mouse wheel or the \u2190 \u2192 keys scroll the tree.';

    toolbar.appendChild(doneBtn);
    toolbar.appendChild(fillBtn);
    toolbar.appendChild(resetBtn);
    toolbar.appendChild(hint);
    // The wizard's command meter (builder.js efMeter), pushed to the right.
    const meter = document.createElement('button');
    meter.className = 'ef-meter';
    meter.style.marginLeft = 'auto';
    meter.hidden = true;
    toolbar.appendChild(meter);

    _ttEnsureStyles();

    // Help panel
    const helptext = document.createElement('div');
    helptext.id = 'helptext';
    helptext.style.cssText = 'display:none;position:absolute;z-index:10000;';
    helptext.innerHTML = '<div id="helptext__content"></div><div id="helptext__advanced_stats"></div>';

    // Tree panel
    const treeWrap = document.createElement('div');
    treeWrap.id = 'tt-tree-wrap';
    treeWrap.style.cssText = 'flex:1;overflow:auto;position:relative;';
    let scrollFade;
    treeWrap.addEventListener('scroll', () => {
        treeWrap.classList.add('is-scrolling');
        clearTimeout(scrollFade);
        scrollFade = setTimeout(() => treeWrap.classList.remove('is-scrolling'), 900);
    }, { passive: true });
    const treeEl = document.createElement('div');
    treeEl.id = 'techtree';
    treeEl.style.cssText = 'width:max-content;min-height:100%;';
    treeWrap.appendChild(treeEl);
    treeWrap.appendChild(helptext);

    // The tree and the side panel share the space below the toolbar.
    const body = document.createElement('div');
    body.style.cssText = 'flex:1;display:flex;min-height:0;position:relative;';
    const frame = document.createElement('aside');
    frame.id = 'tt-inspector-frame';
    const inspector = document.createElement('div');
    inspector.id = 'tt-inspector';
    frame.appendChild(inspector);
    body.appendChild(treeWrap);
    body.appendChild(frame);

    container.appendChild(toolbar);
    container.appendChild(body);
    document.body.appendChild(container);
    window.efMeter?.render();
    if (window.ttInspector) {
        window.ttInspector.load(window.getTreeEdits ? window.getTreeEdits() : null);
        window.ttInspector.mount(inspector);
    }

    // A plain mouse wheel moves the tree sideways: down = right, up = left.
    // Trackpads and Magic Mice send deltaX of their own and keep their native
    // scrolling.  Always sideways, even when the tree is taller than the
    // window: the scrollbar and arrow keys reach the bottom (user, 2026-11-12).
    treeWrap.addEventListener('wheel', function (e) {
        if (e.deltaX !== 0 || e.shiftKey || e.ctrlKey || e.deltaY === 0) return;
        if (treeWrap.scrollWidth <= treeWrap.clientWidth) return;
        const step = e.deltaMode === 1 ? 40 : e.deltaMode === 2 ? treeWrap.clientWidth : 1;
        treeWrap.scrollLeft += e.deltaY * step;
        e.preventDefault();
    }, { passive: false });

    // The left and right arrow keys move a quarter of the visible tree a
    // press (the browser's own step is a few dozen pixels).  Not while a
    // field has the keys, and gone with the overlay.
    const onArrow = function (e) {
        if (!treeWrap.isConnected) { document.removeEventListener('keydown', onArrow); return; }
        if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
        if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
        const t = e.target;
        if (t && (t.isContentEditable || /^(INPUT|SELECT|TEXTAREA)$/.test(t.tagName))) return;
        const step = treeWrap.clientWidth / 4;
        treeWrap.scrollBy({ left: e.key === 'ArrowLeft' ? -step : step, behavior: e.repeat ? 'auto' : 'smooth' });
        e.preventDefault();
    };
    document.addEventListener('keydown', onArrow);

    // Load data then render
    const dataUrl = relativepath + '/aoe2techtree/data/data.json';
    const locUrl  = relativepath + '/aoe2techtree/data/locales/en/strings.json';

    loadJson(dataUrl, function (resp) {
        data = resp;
        loadJson(locUrl, function (strings) {
            data.strings = strings;
            _buildNodeIdToCivs();
            const resolvedCiv = civName || 'Britons';
            civ(resolvedCiv);
        });
    });
};

// Every change is written to the draft as it happens (a localStorage write),
// so the side panel's upgrade numbers can follow the live tree; the button
// only has to close the overlay.
function _commitTree() {
    if (!_canEdit || !window.setTechTree) return;
    window.setTechTree([
        _localtree.units.slice(),
        _localtree.buildings.slice(),
        _localtree.techs.slice(),
    ], window.ttInspector ? window.ttInspector.edits() : null);
}
window._ttCommit = _commitTree;

// A node turned on or off: save, and have the panel refilter its upgrade numbers.
function _treeChanged() {
    _commitTree();
    window.ttInspector?.treeChanged();
}

function _saveTechTree() {
    _commitTree();
    _closeTreeOverlay();
}

function _closeTreeOverlay() {
    window.efUU?.unmount();          // the unique-unit panels go back to their step
    const container = document.getElementById('tt-container');
    if (container) container.remove();
    document.getElementById('tt-tree-styles')?.remove();
    document.querySelectorAll('body > [data-tt-hid]').forEach(el => { el.hidden = false; delete el.dataset.ttHid; });
    _canEdit = false;
    focusedNodeId = null;
}

function _fillAll() {
    // Re-render with all items enabled: gather all node_ids from the current civ tree.
    // Regional replacement units (Champi, Hei Guang, Rocket Cart, Armored/Siege Elephant)
    // are excluded — standard lines (Militia, Knight, Mangonel, Ram) are kept.
    if (!_currentCivName) return;
    loadJson(_treeroot + '/' + _currentCivName.toUpperCase() + '.json', function (treeData) {
        _localtree = { units: [], buildings: [], techs: [] };
        const seen = { units: new Set(), buildings: new Set(), techs: new Set() };
        const push = (key, id) => {
            if (seen[key].has(id)) return;   // layouts can list a node twice
            seen[key].add(id);
            _localtree[key].push(id);
        };
        for (const b of treeData.buildings) {
            // Regional buildings are opt-in, same as regional units — "Enable
            // All" keeps the standard Mill / Lumber Camp / Mining Camp.
            if (_REGIONAL_BUILDING_IDS.has(b.node_id)) continue;
            push('buildings', b.node_id);
        }
        for (const id of _CAMP_BUILDING_IDS) push('buildings', id);
        for (const item of treeData.units_techs) {
            const key = _useTypeKey(item.use_type);
            if (key === 'units' && _REGIONAL_UNIT_IDS.has(item.node_id)) continue;
            // A line-owned tech is only meaningful with its line, which "Enable
            // All" has just skipped.
            if (key === 'techs' && _REGIONAL_LINE_TECH_IDS.has(item.node_id)) continue;
            // A siege ship variant replaces the Cannon Galleon: a deliberate
            // pick, like the other replacements, never "all".
            if (key === 'units' && _SIEGE_VARIANT_IDS.includes(item.node_id)) continue;
            // The Turtle Ship and Caravel are opt-in too (2.8.0).
            if (key === 'units' && _OPTIN_SHIP_IDS.has(item.node_id)) continue;
            // Second unique units are opt-in extras, and Bolas Rider / Xianbei
            // Raider would land on the Cavalry Archer's button — "Enable All"
            // should not quietly hand out a colliding tree.
            if (key === 'units' && _BONUS_CONTROLLED_UNITS.has(item.node_id)) continue;
            if (key) push(key, item.node_id);
        }
        // Drawn in every Dock (_applySiegeShipLayout), though FULL.json has neither.
        push('units', 420);
        push('units', 691);
        civ(_currentCivName);
        _treeChanged();
    });
}

function _disableAll() {
    // Resets to the standard camps — the regional building is a deliberate pick.
    _localtree = { units: [], buildings: [], techs: [] };
    _localtree.buildings = [...HARD_ALWAYS_ON_BUILDINGS, ..._CAMP_BUILDING_IDS];
    if (_currentCivName) civ(_currentCivName);
    _treeChanged();
}
window._ttNodeName = _nodeName;
