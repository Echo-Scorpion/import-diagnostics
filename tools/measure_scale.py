"""Reproducible end-to-end transfer scale trial. No private files or network."""

import json
import math
import platform
import statistics
import subprocess
import sys
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024**2


def step_for(n):
    step = 127
    while math.gcd(step, n) != 1:
        step += 1
    return step


def generate(path, pairs):
    # First occurrences are an unsorted permutation. Every mate arrives in
    # reverse order after all first occurrences, so streaming adjacent pairs fails.
    stride = step_for(pairs)
    with path.open("w", encoding="utf-8", newline="") as fp:
        fp.write("movement,leg,part,location,qty,label\n")
        for i in range(pairs):
            key = (i * stride + 17) % pairs
            leg, location = ("in", "B") if i % 2 else ("out", "A")
            label = '"kit\nwrapped"' if i % 10 == 0 else "kit"
            fp.write(f'{key:07d},{leg},"0007,XL",{location},005,{label}\n')
        for i in reversed(range(pairs)):
            key = (i * stride + 17) % pairs
            leg, location = ("out", "A") if i % 2 else ("in", "B")
            qty = 4 if i % 97 == 0 else 5
            fp.write(f'{key:07d},{leg},"0007,XL",{location},{qty},kit\n')


def oracle(pairs):
    """Derive an exact UTF-8 answer without parsing the input or using any library code."""
    stride = step_for(pairs)
    digest = sha256()
    digest.update(b'{"status":"review","accepted":[')
    written = 0
    for i in range(pairs):
        if i % 97 == 0:
            continue
        key = (i * stride + 17) % pairs
        first, second = i + 2, 2 * pairs + 1 - i
        out, incoming = (second, first) if i % 2 else (first, second)
        if written:
            digest.update(b",")
        digest.update(
            (
                f'{{"movement":"{key:07d}","part":"0007,XL","source":"A",'
                f'"destination":"B","qty":5,"records":[{out},{incoming}]}}'
            ).encode()
        )
        written += 1
    digest.update(b'],"issues":[')
    for i in range(0, pairs, 97):
        key = (i * stride + 17) % pairs
        a, b = i + 2, 2 * pairs + 1 - i
        start = a + (i + 9) // 10
        end = start + int(i % 10 == 0)
        other = b + (pairs + 9) // 10
        if i:
            digest.update(b",")
        digest.update(
            (
                f'{{"movement":"{key:07d}","code":"quantity_mismatch","rows":['
                f'{{"record":{a},"start":{start},"end":{end}}},'
                f'{{"record":{b},"start":{other},"end":{other}}}]}}'
            ).encode()
        )
    digest.update(b"]}\n")
    return digest.hexdigest()


class Sink:
    def __init__(self):
        self.digest, self.size = sha256(), 0

    def write(self, chunk):
        self.digest.update(chunk)
        self.size += len(chunk)
        return len(chunk)


def peak():
    if sys.platform == "win32":
        from ctypes import Structure, byref, c_size_t, sizeof, windll
        from ctypes.wintypes import DWORD, HANDLE

        class Counters(Structure):
            _fields_ = [("cb", DWORD), ("faults", DWORD)] + [
                (field, c_size_t)
                for field in ("peak_ws", "ws", "peak_pp", "pp", "peak_np", "np", "commit", "peak_commit")
            ]

        values = Counters()
        values.cb = sizeof(values)
        if not windll.psapi.GetProcessMemoryInfo(HANDLE(-1), byref(values), values.cb):
            raise OSError("No working set measurement.")
        return {"peak_mib": values.peak_ws / MIB, "peak_commit_mib": values.peak_commit / MIB}
    import resource

    unit = MIB if sys.platform == "darwin" else 1024
    return {"peak_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / unit}


def worker(packet, mode):
    sys.path.insert(0, str(ROOT))
    sink = Sink()
    start, cpu = perf_counter(), process_time()
    if mode == "spool":
        from import_diagnostics import stage_transfers

        with stage_transfers(packet, scratch=packet) as store:
            stats = store.write_compact(sink)
            first_bad = store.explain(f"{17 % (store.rows // 2):07d}").to_dict()
            assert first_bad["issues"][0]["code"] == "quantity_mismatch"
            assert first_bad["sources"]["transfers"]["rows"][0]["end"] == 3
    else:
        from app import review_packet

        report = review_packet(packet)
        sink.write((json.dumps(report, ensure_ascii=False, separators=(",", ":")) + "\n").encode())
        stats = {"accepted": len(report["accepted"]), "issues": len(report["issues"])}
    elapsed, cpu = perf_counter() - start, process_time() - cpu
    return {
        "mode": mode,
        "seconds": round(elapsed, 4),
        "cpu_s": round(cpu, 4),
        "bytes_out": sink.size,
        "digest": sink.digest.hexdigest(),
        **peak(),
        **stats,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--worker", type=Path, help="Internal path for one fresh child process.")
    parser.add_argument("--mode", choices=["spool", "memory", "both"], default="spool")
    parser.add_argument("--rows", type=int, default=1_000_000)
    parser.add_argument("--trials", type=int, default=3)
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(worker(args.worker, args.mode)))
        return
    if args.rows < 2 or args.rows % 2 or args.trials < 1:
        parser.error("Use a positive even row count and at least one trial.")
    if args.rows > 100_000 and args.mode != "spool":
        parser.error("Use at most 100,000 rows for the in-memory control on a shared machine.")
    print(
        f"{sys.version.split()[0]} {platform.system()} {platform.machine()} rows={args.rows}", flush=True
    )
    with TemporaryDirectory(prefix="fictional scale ") as directory:
        path = Path(directory) / "transfers.csv"
        n = args.rows // 2
        generate(path, n)
        answer = oracle(n)
        print(f"input_bytes={path.stat().st_size} expected={answer}", flush=True)
        runs = []
        for i in range(args.trials):
            modes = ["spool", "memory"] if args.mode == "both" else [args.mode]
            if i % 2:
                modes.reverse()
            for mode in modes:
                output = subprocess.check_output(
                    [sys.executable, "-B", __file__, "--worker", directory, "--mode", mode], text=True
                )
                trial = json.loads(output)
                print(json.dumps(trial), flush=True)
                if trial["digest"] != answer or trial["accepted"] + trial["issues"] != n:
                    raise SystemExit("Incorrect output. Do not credit this timing.")
                if mode == "spool" and trial["peak_mib"] > 256:
                    raise SystemExit("Peak memory exceeded 256 MiB.")
                if list(path.parent.iterdir()) != [path]:
                    raise SystemExit("Unexpected retained staging files.")
                runs.append(trial)
        for mode in modes:
            group = [r for r in runs if r["mode"] == mode]
            print(
                mode,
                "median seconds",
                statistics.median(r["seconds"] for r in group),
                "maximum peak MiB",
                max(r["peak_mib"] for r in group),
            )


if __name__ == "__main__":
    main()
