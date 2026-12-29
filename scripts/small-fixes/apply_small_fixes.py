"""apply_small_fixes.py <app folder> [--check]: the three small fixes of Dec 29. Run only while no training or match is running.
Every edit needs its exact old text once; if any is missing or already changed, nothing at all is written."""
import json, os, sys

NEW_DROP = '''def _ckpts_to_drop(files: List[str], recent: int = 20, spread: int = 20) -> List[str]:
    """Saved copies to delete: keep the newest `recent`, the first one, and `spread` - 1 others whose ages (learning steps
    behind the newest) are spread evenly by ratio: many from lately, fewer from long ago. The one that adds the least goes
    first, so the set keeps moving along with the training."""
    if len(files) <= recent + spread:
        return []
    step = lambda f: int("".join(c for c in os.path.basename(f) if c.isdigit()) or 0)
    now = step(files[-1])
    older = [(f, math.log(max(1, now - step(f)))) for f in files[:-recent]]
    ends = math.log(max(1, now - step(files[-recent])))
    drop = []
    while len(older) > spread:
        ages = [a for _, a in older] + [ends]
        i = min(range(1, len(older)), key=lambda k: ages[k - 1] - ages[k + 1])
        drop.append(older.pop(i)[0])
    return drop
'''
OLD_DROP_START = 'def _ckpts_to_drop('
E = {
 'ou_builder/rival.py': [
  ('    "match_games": 50,\n', '    "match_games": 400,      # 400 games: a win rate good to about +-5 points\n'),
  ('    "bench_games": 400,\n', '    "bench_games": 4000,     # good to about +-1.5 points\n'),
  ('# the "older copies": the newest 20 and 20 spread over its history', '# the "older copies": the newest 20 and 20 spread by age'),
 ],
 'node/rival/rate.js': [
  ("  // the net's chances for every legal option of a request\n", "  // the net's chances for every legal option of a request: p = its real odds (as it trains), m = at the match setting\n"),
  ("    const p = net.softmax(out.logits, temp || 1);\n", "    const p = net.softmax(out.logits, 1);\n    const pm = net.softmax(out.logits, temp || 1);\n"),
  (".replace(/ \\d+$/, ''), p: p[k]});", ".replace(/ \\d+$/, ''), p: p[k], m: pm[k]});"),
  ("name: m.details.split(',')[0], p: p[k]});", "name: m.details.split(',')[0], p: p[k], m: pm[k]});"),
  ("options.forEach(o => { o.p = +(100 * o.p).toFixed(1); });", "options.forEach(o => { o.p = +(100 * o.p).toFixed(1); o.m = +(100 * o.m).toFixed(1); });"),
 ],
 'ou_builder/web/rival_rates.js': [
  ('<span>${o.p<0.1?"&lt;0.1":o.p}%</span></div>', '<span>${o.p<0.1?"&lt;0.1":o.p}% <small class="m">(${o.m<0.1?"&lt;0.1":o.m}% in matches)</small></span></div>'),
  ("The percentages are the net's choice at its match setting of ${D.temp}, so it does not always take its favourite.",
   "The first percentage is its real odds, the ones it trains with. In matches a setting of ${D.temp} sharpens them, so the favourite comes up more often."),
 ],
 'ou_builder/web/rival_board.html': [
  ('<span>${o.p<0.1?"&lt;0.1":o.p}%</span></div>', '<span>${o.p<0.1?"&lt;0.1":o.p}% <small class="m">(${o.m<0.1?"&lt;0.1":o.m}% in matches)</small></span></div>'),
  ("How likely the net is to click each option at its match setting of ${I.temp}.",
   "The first percentage is its real odds, the ones it trains with. In matches a setting of ${I.temp} sharpens them."),
 ],
}
OPTIONAL_TEST = ('tests/test_rival.py', '''    drop = set(R._ckpts_to_drop(files))
    keep = [f for f in files if f not in drop]
    assert len(keep) == 40 and files[0] in keep and files[-20:] == keep[-20:]
    assert R._ckpts_to_drop(files[:30]) == []
''', '''    drop = set(R._ckpts_to_drop(files))
    keep = [f for f in files if f not in drop]
    assert len(keep) == 40 and files[0] in keep and files[-20:] == keep[-20:]
    assert R._ckpts_to_drop(files[:30]) == []
    # the way training does it, one new copy at a time: the older half must move along, not stay with the first ones
    have, n = [], 2000
    for i in range(1, n + 1):
        have.append(f"v{i * 25:07d}.json")
        gone = set(R._ckpts_to_drop(have))
        have = [f for f in have if f not in gone]
    ages = [n * 25 - int(f[1:8]) for f in have]
    assert len(have) == 40 and have[0] == "v0000025.json"
    assert sum(a < 5000 for a in ages[:20]) >= 5 and sum(5000 <= a < 40000 for a in ages[:20]) >= 4
''')

def main():
    root, check = sys.argv[1], '--check' in sys.argv
    st = {}
    try:
        st = json.load(open(os.path.join(root, 'runs/rival/status.json'), encoding='utf-8'))
    except (OSError, ValueError):
        pass
    if st.get('running') and not check:
        sys.exit('status.json says a run is on: nothing changed.')
    out = {}
    for rel, edits in E.items():
        with open(os.path.join(root, rel), encoding='utf-8', newline='') as fh:
            raw = fh.read()
        crlf = '\r\n' in raw
        s = raw.replace('\r\n', '\n')
        for a, b in edits:
            if s.count(a) != 1:
                sys.exit(f'{rel}: expected this once, found {s.count(a)}: {a[:80]!r}. Nothing changed.')
            s = s.replace(a, b)
        if rel.endswith('rival.py'):
            i = s.index(OLD_DROP_START); j = s.index('\n\n\ndef ', i) + 1
            s = s[:i] + NEW_DROP + s[j:]
        out[rel] = s.replace('\n', '\r\n') if crlf else s
    rel, a, b = OPTIONAL_TEST
    p = os.path.join(root, rel)
    if os.path.exists(p):
        raw = open(p, encoding='utf-8', newline='').read(); s = raw.replace('\r\n', '\n')
        if s.count(a) == 1:
            s = s.replace(a, b); out[rel] = s.replace('\n', '\r\n') if '\r\n' in raw else s
        else:
            print('note: the old-copies test differs here and was left alone')
    # Baker's saved numbers: only ever raised
    p = os.path.join(root, 'data/rival_settings.json')
    if os.path.exists(p):
        d = json.load(open(p, encoding='utf-8'))
        for k, v in (('match_games', 400), ('bench_games', 4000)):
            if k in d:
                d[k] = max(int(d[k]), v)
        out['data/rival_settings.json'] = json.dumps(d)
    if check:
        print('would change:', ', '.join(out)); return
    for rel, s in out.items():
        p = os.path.join(root, rel)
        with open(p + '.tmp', 'w', encoding='utf-8', newline='') as fh:
            fh.write(s)
        os.replace(p + '.tmp', p)
    print('changed:', ', '.join(out))

main()
