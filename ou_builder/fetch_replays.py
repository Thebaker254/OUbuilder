"""fetch-replays: download Showdown replays from a list of replay URLs.

Give it a text file with one replay link per line (anything else on a line is ignored, and so are things like
'?p2' or trailing spaces). Each replay is saved as <id>.json in the output folder, which playbook-mine can read.
Replays already downloaded are skipped, so you can re-run it after adding more links."""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Callable, List, Optional, Tuple

URL_RE = re.compile(r"replay\.pokemonshowdown\.com/([A-Za-z0-9][A-Za-z0-9\-]*)")


_SMOG = re.compile(r"smogtours-gen\d\w*?-\d{5,6}$")
_LADDER = re.compile(r"(gen\d\w*-\d+)(?:-([a-z0-9]+))?$")


def _clean(rid: str) -> Optional[str]:
    """Repair or drop the junk that gets into pasted chat logs: spoiler-masking letters stuck on the end of a
    number, '...pwno' tails on private-ladder links, a bare 'smogtours-gen3ou' where a dash character cut the link."""
    if rid.startswith("smogtours-"):
        return rid if _SMOG.match(rid) else None
    m = _LADDER.match(rid)
    if not m:
        return None
    base, h = m.groups()
    if h is None:
        return base if re.fullmatch(r"gen\d\w*-\d{6,12}", base) else None      # public ladder id: digits only
    if len(h) >= 33 and h[:33].endswith("pw"):                                    # real hashes are 33 characters ending in 'pw'
        return f"{base}-{h[:33]}"
    return None


def replay_ids(text: str) -> List[str]:
    seen, out = set(), []
    for m in URL_RE.finditer(text):
        rid = _clean(m.group(1))
        if rid is None:
            continue
        if rid not in seen:
            seen.add(rid)
            out.append(rid)
    return out


def _download(rid: str, timeout: float = 30.0) -> str:
    req = urllib.request.Request(f"https://replay.pokemonshowdown.com/{rid}.json",
                                 headers={"User-Agent": "ou-builder replay fetcher (personal study)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def fetch_all(ids: List[str], out_dir: str, delay: float = 0.7, progress: Callable = print,
              download: Optional[Callable[[str], str]] = None, sleep: Callable = time.sleep) -> Tuple[int, int, List[str]]:
    """Returns (downloaded, skipped_existing, failed ids)."""
    download = download or _download
    os.makedirs(out_dir, exist_ok=True)
    got, skipped, failed = 0, 0, []
    for i, rid in enumerate(ids, 1):
        path = os.path.join(out_dir, rid + ".json")
        if os.path.exists(path) and os.path.getsize(path) > 100:
            skipped += 1
            continue
        try:
            body = download(rid)
            data = json.loads(body)
            if not data.get("log"):
                raise ValueError("no log in reply")
            from .replaycut import too_old
            if too_old(data.get("uploadtime")):
                progress(f"  {rid}: older than data/replay_cutoff.txt, not kept")
                skipped += 1
                sleep(delay)
                continue
            with open(path, "w", encoding="utf-8") as f:
                f.write(body)
            got += 1
        except (urllib.error.URLError, ValueError, OSError) as e:
            failed.append(rid)
            progress(f"  could not get {rid}: {e}")
        if i % 10 == 0:
            progress(f"  {i}/{len(ids)} done ({got} downloaded, {skipped} already had, {len(failed)} failed)")
        sleep(delay)
    return got, skipped, failed
