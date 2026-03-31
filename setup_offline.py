#!/usr/bin/env python3
"""
Standalone Tile Downloader — ESRI World Imagery
For unattended long downloads. Fully resumable.

Usage:
  python download_tiles.py                   # zoom 0-6 (500 MB)
  python download_tiles.py --zoom-max 8      # zoom 0-8 (~8 GB)
  python download_tiles.py --zoom-min 7 --zoom-max 8
  python download_tiles.py --threads 6
"""

import sys, math, time, argparse
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    import requests
except ImportError:
    print("Install requests first:  pip install requests")
    sys.exit(1)

ESRI_URL  = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
TILES_DIR = Path(__file__).parent / "tiles"
HEADERS   = {"User-Agent": "ADS-B-HeatmapViewer/2.0", "Referer": "https://www.arcgis.com/"}


def tile_count(z0, z1):
    return sum(4**z for z in range(z0, z1+1))

def fmt_size(n):
    # ~10 KB average per tile
    kb = n * 10
    if kb >= 1024 * 1024:
        return f"{kb / 1024 / 1024:.1f} GB"
    elif kb >= 1024:
        return f"{kb / 1024:.0f} MB"
    return f"{kb:.0f} KB"

def fmt_time(s):
    h, r = divmod(int(s), 3600)
    m, s = divmod(r, 60)
    return f"{h}h{m}m" if h else f"{m}m{s}s" if m else f"{s}s"

def all_tiles(z0, z1):
    for z in range(z0, z1+1):
        n = 2**z
        for x in range(n):
            for y in range(n):
                yield z, x, y

def download_tile(session, z, x, y):
    dest = TILES_DIR / str(z) / str(x) / f"{y}.png"
    if dest.exists() and dest.stat().st_size > 100:
        return "skip"
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = ESRI_URL.format(z=z, x=x, y=y)
    for attempt in range(5):
        try:
            r = session.get(url, timeout=20)
            if r.status_code == 200:
                dest.write_bytes(r.content)
                return "ok"
            if r.status_code == 429:
                time.sleep(2 ** attempt)
        except Exception:
            time.sleep(attempt + 1)
    return "fail"

def run(zoom_min, zoom_max, threads):
    total = tile_count(zoom_min, zoom_max)
    print(f"\n{'='*55}")
    print(f"  ESRI Satellite Tile Downloader")
    print(f"  Zoom {zoom_min}–{zoom_max}  |  {total:,} tiles  |  ~{fmt_size(total)}")
    print(f"  Threads: {threads}  |  Output: {TILES_DIR}")
    print(f"{'='*55}")
    if total > 10000:
        inp = input(f"\n  Continue? [y/N]  ")
        if inp.strip().lower() != 'y':
            print("Aborted."); return

    TILES_DIR.mkdir(parents=True, exist_ok=True)
    session = requests.Session(); session.headers.update(HEADERS)
    tiles = list(all_tiles(zoom_min, zoom_max))
    done = ok = skip = fail = 0
    t0 = time.time(); last = 0

    with ThreadPoolExecutor(max_workers=threads) as ex:
        futs = {ex.submit(download_tile, session, z, x, y): (z,x,y) for z,x,y in tiles}
        try:
            for fut in as_completed(futs):
                res = fut.result(); done += 1
                if res == 'ok': ok += 1
                elif res == 'skip': skip += 1
                else: fail += 1
                now = time.time()
                if now - last >= 1.5:
                    last = now
                    elapsed = now - t0
                    rate = done / elapsed if elapsed else 0
                    eta = (total - done) / rate if rate else 0
                    pct = done / total * 100
                    bar = "█" * int(pct/3.5) + "░" * (28 - int(pct/3.5))
                    print(f"\r  [{bar}] {pct:5.1f}%  {done:,}/{total:,}  "
                          f"ok:{ok:,} skip:{skip:,} fail:{fail:,}  "
                          f"{rate:.1f}/s  ETA:{fmt_time(eta)}   ", end="", flush=True)
        except KeyboardInterrupt:
            print("\n\nStopped — resumable, re-run to continue.")

    elapsed = time.time() - t0
    cached  = sum(1 for _ in TILES_DIR.rglob("*.png"))
    print(f"\n\n  Done in {fmt_time(elapsed)}")
    print(f"  Downloaded: {ok:,}  Skipped: {skip:,}  Failed: {fail:,}")
    print(f"  Total tiles on disk: {cached:,}\n")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--zoom-min", type=int, default=0)
    ap.add_argument("--zoom-max", type=int, default=6)
    ap.add_argument("--threads",  type=int, default=4)
    a = ap.parse_args()
    if a.zoom_max < a.zoom_min:
        print("Error: zoom-max must be >= zoom-min"); sys.exit(1)
    run(a.zoom_min, a.zoom_max, a.threads)