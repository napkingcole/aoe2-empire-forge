// The unit picker ("+ Add Unit") says why it has no units.
//
// Reported 2026-12-29: "stuck on loading" in every browser.  With no game file
// (or a crash reading it) the catalog request answered, loadCatalog dropped the
// answer, and the picker waited for it forever.
//
//   node tests/test_unit_picker_errors.js
const fs = require('fs');
const path = require('path');
const src = fs.readFileSync(path.resolve(__dirname, '../static/aoe2techtree/js/inspector.js'), 'utf8');
const from = src.indexOf('    let catalog = {');
const to = src.indexOf("    // The game's units that can take this unit's place", from);
const make = new Function('fetch', 'datQuery', 'edits', 'esc', 'window', `${src.slice(from, to)}
  return { get catalog() { return catalog; }, loadCatalog, looksFor, realUnits, catalogFailHtml };`);

let failures = 0;
function check(label, ok, extra) {
    if (ok) console.log(`  ok   ${label}`);
    else { failures++; console.log(`  FAIL ${label}`, extra ?? ''); }
}
const settle = () => new Promise(r => setTimeout(r, 5));
let answer;                                   // what the app says next
const page = () => make(async () => answer(), () => '', { added_lines: [] }, String, {});
const json = (status, body) => () => ({ status, json: async () => body });

(async () => {
    for (const [what, reply, why] of [
        ['no game file', json(200, { status: 'no_dat', units: [] }), 'no_dat'],
        ['a crash the app explains', json(500, { status: 'error', error: 'KeyError: 7' }), 'KeyError: 7'],
        ['a crash page', () => ({ status: 500, json: async () => { throw new Error('not JSON'); } }), 'error 500'],
        ['the app closed', () => { throw new TypeError('Failed to fetch'); }, 'Failed to fetch'],
    ]) {
        const p = page();
        answer = reply;
        p.loadCatalog();
        await settle();
        check(`${what}: failed, and says why`, p.catalog.failed === why && !p.catalog.loaded, p.catalog.failed);
        await p.looksFor(4);
        p.realUnits();
        await settle();
        // The player sets the path in step 1 and tries again, without a reload.
        answer = json(200, { status: 'ok', units: [{ id: 4, name: 'Archer' }], real: [{ base: 4 }], roles: [] });
        p.loadCatalog();
        await settle();
        check(`${what}: trying again loads it`, p.catalog.loaded && p.catalog.failed === null && p.catalog.units.length === 1);
        check(`${what}: the failed looks weren't kept`, (await p.looksFor(4)).length === 1);
        p.realUnits();
        await settle();
        check(`${what}: nor the game's own units`, p.realUnits().length === 1);
    }
    const p = page();
    check('no game file: the message names the file and step 1',
        /step 1/.test(p.catalogFailHtml('no_dat', true)) && /empires2_x2_p1\.dat/.test(p.catalogFailHtml('no_dat', true)));
    check('the picker checks for a failure while it waits',
        /&& !catalog\.loaded; n\+\+\) \{\s*if \(catalog\.failed\)/.test(src));
    console.log(`\n${failures ? 'FAILED' : 'PASS'} (${failures} failure(s))`);
    process.exit(failures ? 1 : 0);
})();
