"""apply_gpu_build.py <app folder> [--check]: learning on the graphics card, the bigger network, Foul Play programs, the
Foul Play helper fix and the three small fixes of Dec 29 (gpu_build.json holds the edits). Only while nothing is running.
Every edit needs its exact old text once; if any is missing or already changed, nothing at all is written."""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    root, check = sys.argv[1], '--check' in sys.argv
    try:
        with open(os.path.join(root, 'runs/rival/status.json'), encoding='utf-8') as fh:
            running = json.load(fh).get('running')
    except (OSError, ValueError):
        running = None
    if running is not False and not check:
        sys.exit('status.json is missing or says a run is on: nothing changed.')
    with open(os.path.join(HERE, 'gpu_build.json'), encoding='utf-8') as fh:
        B = json.load(fh)
    out = {}
    for rel, edits in B['edits'].items():
        with open(os.path.join(root, rel), encoding='utf-8', newline='') as fh:
            raw = fh.read()
        s = raw.replace('\r\n', '\n')
        for a, b in edits:
            if s.count(a) != 1:
                sys.exit(f'{rel}: expected this once, found {s.count(a)}: {a[:120]!r}. Nothing changed.')
            s = s.replace(a, b)
        out[rel] = s.replace('\n', '\r\n') if '\r\n' in raw else s
    for rel, s in B['new'].items():
        if os.path.exists(os.path.join(root, rel)):
            sys.exit(f'{rel} is already there. Nothing changed.')
        out[rel] = s
    p = os.path.join(root, 'data/rival_settings.json')      # saved numbers: only ever raised
    if os.path.exists(p):
        with open(p, encoding='utf-8') as fh:
            d = json.load(fh)
        for k, v in (('match_games', 400), ('bench_games', 4000)):
            if k in d:
                d[k] = max(int(d[k]), v)
        out['data/rival_settings.json'] = json.dumps(d)
    if check:
        print('would change:', ', '.join(out))
        return
    for rel, s in out.items():
        p = os.path.join(root, rel)
        with open(p + '.tmp', 'w', encoding='utf-8', newline='') as fh:
            fh.write(s)
        os.replace(p + '.tmp', p)
    print('changed:', ', '.join(out))


main()
