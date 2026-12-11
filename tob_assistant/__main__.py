"""Entry point: `py -m tob_assistant` (overlay), or `--rack LETTERS` / `--debug-capture`."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser(prog="tob_assistant", description="Towers of Babble word assistant (unofficial)")
    ap.add_argument("--rack", help="solve a rack offline, e.g. --rack AERTSIQZ (use ? for a blank)")
    ap.add_argument("--debug-capture", action="store_true", help="save a game capture + OCR dump to ./debug and exit")
    ap.add_argument("--refresh", type=float, default=3.0, help="overlay refresh interval in seconds (default 3)")
    ap.add_argument("--alpha", type=float, default=0.9, help="overlay opacity 0.3-1.0 (default 0.9)")
    ap.add_argument("--autoplay", action="store_true", help="start with autoplay ON (off by default)")
    ap.add_argument("--no-log", action="store_true", help="don't write the learning log (same as TOB_LOG=0)")
    ap.add_argument("--note", help="append a free-form note to the learning log and exit")
    args = ap.parse_args()

    from .engine import Engine
    from .gamelog import GameLogger
    from .words import Dictionary

    logger = GameLogger(enabled=False if args.no_log else None)
    if args.note:
        logger.note(args.note)
        print(f"Noted in {logger.path}" if logger.enabled else "Logging is off")
        return 0

    if args.rack:
        eng = Engine(Dictionary(), logger=GameLogger(enabled=False))
        s = eng.solve(args.rack.upper())
        print(f"Rack: {s.rack}")
        for sug in s.suggestions:
            u = sug.unit
            print(f"  {u.word.upper():<12} {u.role:<11} {sug.score:>6.0f}  {u.summary()}")
        if s.known_best:
            print(f"  known strong: {s.known_best.word.upper()}")
        for _, used, a, b in s.pairs:
            print(f"  pair: {a.word.upper()} + {b.word.upper()} ({used} letters)")
        return 0

    eng = Engine(Dictionary(), logger=logger)
    if args.debug_capture:
        p = eng.save_debug(Path.cwd() / "debug")
        print(p or "Game window not found")
        if p:
            print(p.with_suffix(".txt").read_text(encoding="utf-8"))
        return 0

    from .overlay import Overlay

    ov = Overlay(eng, refresh_s=args.refresh, alpha=max(0.3, min(1.0, args.alpha)))
    if args.autoplay:
        ov.root.after(1500, ov.toggle_auto)
    ov.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
