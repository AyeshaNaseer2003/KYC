"""Download the public sanctions lists and build the local screening watchlist.

Usage (from the backend directory)::

    python scripts/download_watchlists.py

Writes ``data/watchlists/watchlist.json``. The backend picks it up on the next
start (SCREENING_PROVIDER=auto). Re-run it regularly - daily in production -
because the lists change several times a week.

Sources (official, public, free to use):
  * OFAC SDN list - US Treasury           https://sanctionslist.ofac.treas.gov/
  * UN Security Council Consolidated List https://main.un.org/securitycouncil/en/content/un-sc-consolidated-list

Politically exposed persons (PEPs) are not in these lists. For PEP screening use
the OpenSanctions API (SCREENING_PROVIDER=opensanctions), which needs a licence
for business use - see docs/MODELS.md.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.screening.watchlist import WATCHLIST_FILE, WatchlistIndex, parse_ofac, parse_un  # noqa: E402

OFAC_EXPORTS = "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports"
SOURCES = {
    "ofac_sdn": f"{OFAC_EXPORTS}/SDN.CSV",
    "ofac_alt": f"{OFAC_EXPORTS}/ALT.CSV",
    "un": "https://scsanctions.un.org/resources/xml/en/consolidated.xml",
}


def fetch(url: str) -> bytes:
    if not url.startswith("https://"):
        raise ValueError(f"Refusing non-HTTPS URL: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "kyc-sentinel-watchlist-downloader"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310 - scheme checked above
        data = response.read()
    if len(data) < 10_000:
        raise RuntimeError(f"{url}: download looks invalid ({len(data)} bytes)")
    return data


def decode_csv(data: bytes) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    return text.replace("\x1a", "")  # OFAC files end with a DOS end-of-file byte


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=BACKEND_DIR / "data" / "watchlists", help="output directory")
    args = parser.parse_args()

    retrieved = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    print("[get ] OFAC SDN list")
    ofac = parse_ofac(decode_csv(fetch(SOURCES["ofac_sdn"])), decode_csv(fetch(SOURCES["ofac_alt"])))
    print(f"       {len(ofac)} individuals")
    print("[get ] UN Security Council Consolidated List")
    un = parse_un(fetch(SOURCES["un"]))
    print(f"       {len(un)} individuals")
    if len(ofac) < 1000 or len(un) < 100:
        print("Refusing to write: a list is far smaller than expected, the source format may have changed")
        return 1

    payload = {
        "generated_at": retrieved,
        "sources": [
            {"name": "OFAC SDN", "url": SOURCES["ofac_sdn"], "retrieved": retrieved, "count": len(ofac)},
            {"name": "UN Consolidated", "url": SOURCES["un"], "retrieved": retrieved, "count": len(un)},
        ],
        "entries": ofac + un,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / WATCHLIST_FILE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    WatchlistIndex.load(tmp)  # make sure the file loads before replacing the old one
    tmp.replace(path)
    print(f"[done] {path} ({path.stat().st_size / 1e6:.1f} MB, {len(ofac) + len(un)} entries)")
    print("Restart the backend to load the new list.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
