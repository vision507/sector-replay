"""CLI: incrementally download sector index daily bars into data/cache.

    python -m src.update                         # 同花顺一级行业
    python -m src.update --dataset ths_industry
    python -m src.update --dataset ths_concept   # 同花顺概念
"""
from __future__ import annotations

import argparse
import logging
import sys

from . import store
from .analytics import add_pct_change, pivot_pct, window_dates


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--dataset",
        action="append",
        choices=["ths_industry", "ths_concept"],
    )
    ap.add_argument("--prefer", choices=["akshare", "tushare"], default="akshare")
    ap.add_argument("--limit", type=int, help="only the first N sectors (smoke test)")
    ap.add_argument("--force", action="store_true", help="re-download everything since KEEP_SINCE")
    ap.add_argument(
        "--refresh-today", action="store_true",
        help="also re-pull sectors already at target day (intraday refresh)",
    )
    ap.add_argument(
        "--stocks", action="store_true",
        help="only update members/stock bars (no sector index bars)",
    )
    ap.add_argument(
        "--with-members", action="store_true",
        help="also sync all members when updating sector bars",
    )
    ap.add_argument("--workers", type=int, default=store.DOWNLOAD_WORKERS, help="parallel downloads")
    ap.add_argument("--write-demo", type=int, metavar="DAYS", help="also snapshot last DAYS days to data/demo")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")

    ok = True
    for ds in args.dataset or ["ths_industry"]:
        def prog(i: int, n: int, name: str, _ds=ds) -> None:
            print(f"\r[{_ds}] {i}/{n} {name}        ", end="", file=sys.stderr, flush=True)

        if args.stocks:
            res = store.update_stocks(ds, progress=prog, limit=args.limit)
        else:
            res = store.update(
                ds, prefer=args.prefer, limit=args.limit, force=args.force, progress=prog,
                workers=args.workers, refresh_today=args.refresh_today,
                sync_members=bool(args.with_members),
            )
        print(file=sys.stderr)
        print(res.summary())
        ok &= res.error is None
        bars = store.load_cached_bars(ds)
        if not bars.empty:
            pct = add_pct_change(bars)
            pv = pivot_pct(pct, window_dates(pct, 20))
            print(f"  pivot(last 20d): {pv.shape[0]} sectors x {pv.shape[1]} dates, "
                  f"{int(pv.notna().sum().sum())} pct values, latest {pv.columns[-1]}")
        if args.write_demo and not bars.empty:
            print("  demo fixture ->", store.write_demo_fixture(ds, days=args.write_demo))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
