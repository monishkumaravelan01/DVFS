#!/usr/bin/env python3
"""
telemetry_logger.py - Raspberry Pi 4 GPU/SoC telemetry logger for DVFS characterization.

Polls the VideoCore firmware via vcgencmd and writes timestamped CSV:
  GPU (v3d) clock, ARM clock, core rail voltage, SoC temperature,
  and decoded throttle flags.

Usage:
  python3 telemetry_logger.py --out data/run01.csv --interval 0.2 --duration 300 --tag stock_idle
  (Ctrl+C stops it cleanly; omit --duration to log until stopped)
"""
import argparse
import csv
import re
import subprocess
import sys
import time

# get_throttled bit meanings (official Raspberry Pi documentation)
THROTTLE_BITS = {
    0: "undervolt_now",
    1: "freq_capped_now",
    2: "throttled_now",
    3: "soft_temp_limit_now",
    16: "undervolt_occurred",
    17: "freq_capped_occurred",
    18: "throttled_occurred",
    19: "soft_temp_limit_occurred",
}


def vcgencmd(*args: str) -> str:
    """Run a vcgencmd query and return its raw stdout ('' on failure)."""
    try:
        out = subprocess.run(["vcgencmd", *args], capture_output=True,
                             text=True, timeout=2)
        return out.stdout.strip()
    except (subprocess.SubprocessError, FileNotFoundError):
        return ""


def parse_number(text: str) -> float:
    """Pull the value after '=' out of strings like 'frequency(46)=500000000',
    'volt=0.8500V', or "temp=45.2'C". Returns NaN if unparseable."""
    m = re.search(r"=\s*([-+]?\d*\.?\d+)", text)
    return float(m.group(1)) if m else float("nan")


def read_sample() -> dict:
    throttled_raw = vcgencmd("get_throttled")          # e.g. throttled=0x50005
    m = re.search(r"0x([0-9a-fA-F]+)", throttled_raw)
    throttled = int(m.group(1), 16) if m else -1

    sample = {
        "v3d_clock_mhz": parse_number(vcgencmd("measure_clock", "v3d")) / 1e6,
        "arm_clock_mhz": parse_number(vcgencmd("measure_clock", "arm")) / 1e6,
        "core_volts": parse_number(vcgencmd("measure_volts", "core")),
        "temp_c": parse_number(vcgencmd("measure_temp")),
        "throttled_hex": hex(throttled) if throttled >= 0 else "ERR",
    }
    for bit, name in THROTTLE_BITS.items():
        sample[name] = int(bool(throttled >> bit & 1)) if throttled >= 0 else -1
    return sample


def main() -> int:
    ap = argparse.ArgumentParser(description="Pi 4 DVFS telemetry logger")
    ap.add_argument("--out", required=True, help="output CSV path")
    ap.add_argument("--interval", type=float, default=0.2,
                    help="seconds between samples (default 0.2)")
    ap.add_argument("--duration", type=float, default=0,
                    help="seconds to log; 0 = until Ctrl+C")
    ap.add_argument("--tag", default="", help="label written on every row "
                    "(e.g. operating point or kernel name)")
    args = ap.parse_args()

    if not vcgencmd("measure_temp"):
        print("ERROR: vcgencmd not working - are you on the Pi?", file=sys.stderr)
        return 1

    fields = (["timestamp", "elapsed_s", "tag", "v3d_clock_mhz", "arm_clock_mhz",
               "core_volts", "temp_c", "throttled_hex"] + list(THROTTLE_BITS.values()))

    t0 = time.monotonic()
    next_t = t0
    n = 0
    with open(args.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        print(f"Logging to {args.out} every {args.interval}s "
              f"({'until Ctrl+C' if not args.duration else f'{args.duration}s'})")
        try:
            while True:
                now = time.monotonic()
                if args.duration and now - t0 >= args.duration:
                    break
                row = {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
                       "elapsed_s": round(now - t0, 3), "tag": args.tag}
                row.update(read_sample())
                w.writerow(row)
                f.flush()          # data survives a crash mid-run
                n += 1
                if n % 25 == 0:    # live status line every ~5 s at default rate
                    print(f"[{row['elapsed_s']:7.1f}s] v3d={row['v3d_clock_mhz']:.0f}MHz "
                          f"Vcore={row['core_volts']:.4f}V T={row['temp_c']:.1f}C "
                          f"throttled={row['throttled_hex']}")
                next_t += args.interval
                time.sleep(max(0.0, next_t - time.monotonic()))
        except KeyboardInterrupt:
            pass
    print(f"Done: {n} samples written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
