"""Unlimited download-only network stress tester with optional CSV logging.

Usage examples:
  python net.py --once --threads 4 --csv results.csv
  python net.py --stress                # heavy preset (threads=16, burst=3)
  python net.py --ramp --duration 600   # ramp threads until max for 10 minutes

Requires:
  pip install speedtest-cli
"""

from __future__ import annotations

import argparse
import csv
import datetime
import os
import statistics
import sys
import threading
import time
from typing import Callable
import urllib.request
import urllib.error
import socket
from typing import List

try:
    import speedtest
except ImportError:
    print("Missing dependency: speedtest-cli")
    print("Install it with: pip install speedtest-cli")
    sys.exit(1)


def to_mbps(bits_per_second: float) -> float:
    return bits_per_second / 1_000_000


def quality_label(download_mbps: float) -> str:
    if download_mbps >= 100:
        return "Excellent"
    if download_mbps >= 50:
        return "Very good"
    if download_mbps >= 25:
        return "Good"
    if download_mbps >= 10:
        return "Fair"
    return "Slow"


def run_with_live_bar(label: str, action: Callable[[], float]) -> tuple[float, float]:
    stop_event = threading.Event()
    start = time.time()

    def animate() -> None:
        bar_len = 24
        frame = 0
        while not stop_event.is_set():
            pos = frame % (bar_len * 2)
            if pos >= bar_len:
                pos = (bar_len * 2 - 1) - pos
            bar = ["-"] * bar_len
            bar[pos] = ">"
            elapsed = time.time() - start
            print(f"\r{label:10} [{''.join(bar)}] {elapsed:5.1f}s   ", end="", flush=True)
            time.sleep(0.1)
            frame += 1

    worker = threading.Thread(target=animate, daemon=True)
    worker.start()
    try:
        bps = float(action())
        elapsed = time.time() - start
        return bps, elapsed
    finally:
        stop_event.set()
        worker.join(timeout=0.3)
        elapsed = time.time() - start
        print(f"\r{label:10} [{'#' * 24}] {elapsed:5.1f}s done   ")


def stability_label(stability_pct: float) -> str:
    if stability_pct >= 95:
        return "Very stable"
    if stability_pct >= 85:
        return "Stable"
    if stability_pct >= 70:
        return "Moderate"
    return "Unstable"


def http_fallback_speed_test(urls: List[str], duration: float = 8.0, threads: int = 1) -> tuple[float, float]:
    """Simple HTTP-based fallback speed test using stdlib urllib.

    Downloads from the provided URLs for up to `duration` seconds and returns
    (bits_per_second, elapsed_seconds).
    """
    if not urls:
        return 0.0, 0.0

    stop_time = time.time() + duration
    total_bytes = 0
    lock = threading.Lock()

    def worker(url: str) -> None:
        nonlocal total_bytes
        try:
            # Use a Range request to get a small chunk quickly; some servers
            # block or require range requests for direct downloads.
            headers = {"User-Agent": "net.py fallback", "Range": "bytes=0-65535"}
            while time.time() < stop_time:
                req = urllib.request.Request(url, headers=headers)
                try:
                    with urllib.request.urlopen(req, timeout=8) as r:
                        chunk = r.read(64 * 1024)
                        if not chunk:
                            break
                        with lock:
                            total_bytes += len(chunk)
                except Exception as e_inner:
                    # log inner URL-level errors and stop this worker
                    print(f"Fallback URL error for {url}: {type(e_inner).__name__}: {e_inner}")
                    break
                # small pause to allow other threads and avoid tight loop
                time.sleep(0.05)
        except (urllib.error.URLError, socket.timeout, ConnectionResetError):
            print(f"Fallback worker aborted for {url}")
            return

    threads_list: list[threading.Thread] = []
    for i in range(min(max(1, threads), len(urls))):
        url = urls[i % len(urls)]
        t = threading.Thread(target=worker, args=(url,), daemon=True)
        threads_list.append(t)
        t.start()

    for t in threads_list:
        t.join(timeout=max(0.0, stop_time - time.time()))

    elapsed = duration
    bps = (total_bytes * 8.0) / elapsed if elapsed > 0 else 0.0
    return bps, elapsed


def run_download_test(secure: bool = False, threads: int = 4, burst: int = 1, parallel: int = 1, server_id: int | None = None, fallback_urls: list[str] | None = None) -> dict[str, float | str]:
    # When parallel > 1 we create independent Speedtest instances concurrently.
    samples_mbps: list[float] = []
    server_info = None
    total_bytes = 0.0
    # try retrieving Speedtest config once before starting burst/parallel loops; if it fails,
    # fall back to a simple HTTP-based download test using provided URLs.
    # Try retrieving Speedtest configuration with a small retry/backoff loop.
    last_exc = None
    for attempt in range(1, 4):
        try:
            probe = speedtest.Speedtest(secure=secure)
            if server_id:
                try:
                    probe.get_servers([server_id])
                except Exception:
                    pass
            probe.get_best_server()
            server_info = probe.results.server
            last_exc = None
            break
        except Exception as e:
            last_exc = e
            backoff = 0.5 * (2 ** (attempt - 1))
            time.sleep(backoff)

    if server_info is None:
        # Couldn't reach speedtest.net config servers: fallback
        print(f"Warning: Speedtest config retrieval failed: {last_exc}")
        print("Attempting HTTP fallback downloads.")
        urls = fallback_urls or [
            "https://speed.hetzner.de/100MB.bin",
            "https://ipv4.download.thinkbroadband.com/10MB.zip",
        ]
        bps, elapsed = http_fallback_speed_test(urls, duration=8.0, threads=max(1, threads))
        if bps <= 0.0:
            # Nothing downloaded via fallback — provide actionable diagnostics.
            msg = (
                "Fallback HTTP downloads failed (0 bytes transferred).\n"
                "Possible causes: no network connectivity, DNS resolution failure, corporate proxy or firewall blocking outbound HTTP/S, or SSL verification issues.\n"
                "Suggestions: verify internet access, try `ping 8.8.8.8`, check DNS resolution for 'speed.hetzner.de', set `--fallback-url` to a reachable HTTP resource, or run with `--server-id` pointing to a known Speedtest server.\n"
                f"Underlying error: {last_exc}"
            )
            raise RuntimeError(msg)

        bytes_total = (bps * elapsed) / 8.0
        mbps = to_mbps(bps)
        return {
            "download_mbps": mbps,
            "peak_mbps": mbps,
            "min_mbps": mbps,
            "std_mbps": 0.0,
            "stability_pct": 100.0 if mbps > 0 else 0.0,
            "burst": burst,
            "threads": threads,
            "parallel": parallel,
            "bytes_transferred": bytes_total,
            "server_name": "Fallback",
            "server_country": "Unknown",
            "isp": "Fallback",
        }

    for i in range(burst):
        label = "Download" if burst == 1 else f"Download {i + 1}/{burst}"
        print("Testing download speed...")

        def worker_run(result_list: list[float], idx: int) -> None:
            try:
                st = speedtest.Speedtest(secure=secure)
                st.get_best_server()
                nonlocal server_info
                if server_info is None:
                    server_info = st.results.server
                bps = float(st.download(threads=threads))
                result_list.append(to_mbps(bps))
            except Exception:
                # ignore individual worker failures
                pass

        if parallel <= 1:
            download_bps, elapsed = run_with_live_bar(label, lambda: float(speedtest.Speedtest(secure=secure).download(threads=threads)))
            samples_mbps.append(to_mbps(download_bps))
            bytes_this = (download_bps * elapsed) / 8.0
            total_bytes = total_bytes + bytes_this
        else:
            # spawn parallel workers and show a single live bar for the group
            results: list[float] = []

            def group_action() -> float:
                threads_list = []
                for p in range(parallel):
                    t = threading.Thread(target=worker_run, args=(results, p), daemon=True)
                    threads_list.append(t)
                    t.start()
                for t in threads_list:
                    t.join()
                # return average bps for the run (converted to bits/sec expectation)
                return statistics.fmean(results) * 1_000_000 if results else 0.0

            download_bps, elapsed = run_with_live_bar(label, group_action)
            # group_action already returned avg in bps
            samples_mbps.append(to_mbps(download_bps))
            bytes_this = (download_bps * elapsed) / 8.0
            total_bytes = total_bytes + bytes_this

    avg_mbps = statistics.fmean(samples_mbps)
    peak_mbps = max(samples_mbps)
    min_mbps = min(samples_mbps)
    std_mbps = statistics.pstdev(samples_mbps) if len(samples_mbps) > 1 else 0.0
    stability_pct = max(0.0, 100.0 - (std_mbps / max(avg_mbps, 1e-9) * 100.0))

    return {
        "download_mbps": avg_mbps,
        "peak_mbps": peak_mbps,
        "min_mbps": min_mbps,
        "std_mbps": std_mbps,
        "stability_pct": stability_pct,
        "burst": burst,
        "threads": threads,
        "parallel": parallel,
        "bytes_transferred": total_bytes,
        "server_name": server_info.get("name", "Unknown") if server_info else "Unknown",
        "server_country": server_info.get("country", "Unknown") if server_info else "Unknown",
        "isp": (server_info.get("isp") if isinstance(server_info, dict) and server_info.get("isp") else "Unknown"),
    }


def print_result(result: dict[str, float | str], run_number: int, best_mbps: float, history_avg_mbps: float) -> None:
    download_mbps = float(result["download_mbps"])
    peak_mbps = float(result["peak_mbps"])
    min_mbps = float(result["min_mbps"])
    std_mbps = float(result["std_mbps"])
    stability_pct = float(result["stability_pct"])

    print("\nUnlimited Download Speed Test")
    print("=" * 40)
    print(f"Run        : {run_number}")
    print(f"ISP        : {result['isp']}")
    print(f"Server     : {result['server_name']}, {result['server_country']}")
    print(f"Config     : threads={result['threads']} burst={result['burst']}")
    print("-" * 40)
    print(f"Run Avg    : {download_mbps:8.2f} Mbps")
    print(f"Run Peak   : {peak_mbps:8.2f} Mbps")
    print(f"Run Min    : {min_mbps:8.2f} Mbps")
    print(f"Run Jitter : {std_mbps:8.2f} Mbps")
    print(f"Stability  : {stability_pct:8.2f}% ({stability_label(stability_pct)})")
    print(f"Best Peak  : {best_mbps:8.2f} Mbps")
    print(f"Hist Avg   : {history_avg_mbps:8.2f} Mbps")
    print(f"Quality    : {quality_label(download_mbps)}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Unlimited download-only speed test")
    parser.add_argument("--once", action="store_true", help="Run only one download test and exit")
    parser.add_argument("--interval", type=float, default=0.0, help="Delay (seconds) between tests in unlimited mode (default: 0)")
    parser.add_argument("--secure", action="store_true", help="Use HTTPS for speed test requests")
    parser.add_argument("--threads", type=int, default=None, help="Download threads per pass (default: 4, or 16 in --stress mode)")
    parser.add_argument("--burst", type=int, default=None, help="Back-to-back download passes per run (default: 1, or 3 in --stress mode)")
    parser.add_argument("--stress", action="store_true", help="Aggressive preset for 5G stress test (threads=16, burst=3)")
    parser.add_argument("--duration", type=float, default=0.0, help="Total run duration in seconds (0 = run until stopped)")
    parser.add_argument("--csv", type=str, default=None, help="Append per-run results to CSV file path")
    parser.add_argument("--ramp", action="store_true", help="Increase threads gradually each run until --max-threads")
    parser.add_argument("--max-threads", type=int, default=None, help="Maximum threads to ramp to (default: same as --threads or 32 in stress)")
    parser.add_argument("--ramp-step", type=int, default=4, help="Threads to increase per run when --ramp enabled (default: 4)")
    parser.add_argument("--parallel", type=int, default=1, help="Number of parallel Speedtest clients per pass to increase stress")
    parser.add_argument("--target-gb", type=float, default=0.0, help="Stop when this many gigabytes have been downloaded in total (0 = disabled)")
    parser.add_argument("--server-id", type=int, default=None, help="Force a specific Speedtest.net server id")
    parser.add_argument(
        "--fallback-url",
        action="append",
        default=[],
        help=("Fallback HTTP URL to download from when speedtest.net config servers are unreachable. "
              "Can be provided multiple times."),
    )
    parser.add_argument(
        "--scenario",
        action="append",
        default=[],
        help=(
            "Add a stress scenario in format name:threads:burst:parallel:runs. "
            "Example: --scenario fast:16:3:4:5 (runs 5 times)"
        ),
    )
    parser.add_argument(
        "--scenario-parallel",
        action="store_true",
        help="Run multiple --scenario entries concurrently",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    if args.interval < 0:
        print("Error: --interval must be greater than or equal to 0")
        sys.exit(2)

    base_threads = args.threads if args.threads is not None else (16 if args.stress else 4)
    burst = args.burst if args.burst is not None else (3 if args.stress else 1)

    if base_threads <= 0:
        print("Error: --threads must be greater than 0")
        sys.exit(2)
    if burst <= 0:
        print("Error: --burst must be greater than 0")
        sys.exit(2)

    ramp_step = int(args.ramp_step)
    max_threads = args.max_threads if args.max_threads is not None else (32 if args.stress else base_threads)
    csv_path = args.csv
    csv_created = False
    duration_seconds = float(args.duration)
    start_time = time.time()
    end_time = start_time + duration_seconds if duration_seconds > 0 else None

    try:
        run_count = 0
        best_download = 0.0
        history_peaks: list[float] = []
        total_transferred = 0.0
        target_bytes = float(args.target_gb) * 1_000_000_000.0 if getattr(args, 'target_gb', 0) else 0.0
        print("\nRunning unlimited download tests. Press Ctrl+C to stop.\n")
        if args.stress:
            print("Stress preset enabled: high-thread burst mode for heavier load.\n")

        while True:

            # If scenarios are provided, run per-scenario sequences
            if args.scenario:
                # parse scenarios into dicts
                scenarios = []
                for s in args.scenario:
                    # expected format: name:threads:burst:parallel:runs
                    parts = s.split(":")
                    if len(parts) != 5:
                        print(f"Skipping invalid scenario: {s}")
                        continue
                    name, th, br, par, runs = parts
                    try:
                        scenarios.append({
                            "name": name,
                            "threads": int(th),
                            "burst": int(br),
                            "parallel": int(par),
                            "runs": int(runs),
                        })
                    except ValueError:
                        print(f"Skipping invalid numeric values in scenario: {s}")

                def run_scenario(sc):
                    nonlocal run_count, best_download, history_peaks, csv_created
                    for r in range(1, sc["runs"] + 1):
                        run_count += 1
                        threads_current = sc["threads"]
                        print(f"\nScenario {sc['name']} run {r}/{sc['runs']} starting (threads={threads_current} burst={sc['burst']} parallel={sc['parallel']})\n")
                        result = run_download_test(secure=args.secure, threads=threads_current, burst=sc["burst"], parallel=sc["parallel"], server_id=args.server_id, fallback_urls=args.fallback_url)
                        current_peak = float(result["peak_mbps"])
                        history_peaks.append(current_peak)
                        best_download = max(best_download, current_peak)
                        history_avg = statistics.fmean(history_peaks)
                        print_result(result, run_number=run_count, best_mbps=best_download, history_avg_mbps=history_avg)
                        # CSV logging per scenario
                        if csv_path:
                            write_header = False
                            if not csv_created:
                                write_header = not os.path.exists(csv_path)
                                csv_created = True
                            with open(csv_path, "a", newline="", encoding="utf-8") as f:
                                writer = csv.writer(f)
                                if write_header:
                                    writer.writerow([
                                        "timestamp",
                                        "scenario",
                                        "run_in_scenario",
                                        "run",
                                        "threads",
                                        "burst",
                                        "parallel",
                                        "bytes",
                                        "avg_mbps",
                                        "peak_mbps",
                                        "min_mbps",
                                        "std_mbps",
                                        "stability_pct",
                                    ])
                                writer.writerow([
                                    datetime.datetime.now(datetime.timezone.utc).isoformat(),
                                    sc["name"],
                                    r,
                                    run_count,
                                    result["threads"],
                                    result["burst"],
                                    result.get("parallel", 1),
                                    result.get("bytes_transferred", 0.0),
                                    result["download_mbps"],
                                    result["peak_mbps"],
                                    result["min_mbps"],
                                    result["std_mbps"],
                                    result["stability_pct"],
                                ])
                        # update total transferred and check target
                        transferred = float(result.get("bytes_transferred", 0.0))
                        total_transferred += transferred
                        print(f"Run bytes: {transferred/1024**2:8.2f} MB — Total: {total_transferred/1024**2:8.2f} MB")
                        if target_bytes > 0 and total_transferred >= target_bytes:
                            print("\nReached target data volume. Stopping.")
                            sys.exit(0)

                # run scenarios sequentially or in parallel
                if args.scenario_parallel:
                    threads = []
                    for sc in scenarios:
                        t = threading.Thread(target=run_scenario, args=(sc,), daemon=False)
                        threads.append(t)
                        t.start()
                    for t in threads:
                        t.join()
                else:
                    for sc in scenarios:
                        run_scenario(sc)

                # after scenarios, exit loop
                break

            # default single run behavior
            run_count += 1
            if args.ramp:
                threads_current = min(max_threads, base_threads + ramp_step * (run_count - 1))
            else:
                threads_current = base_threads

            print(f"\nStarting test #{run_count}... (threads={threads_current} burst={burst} parallel={args.parallel})\n")
            result = run_download_test(secure=args.secure, threads=threads_current, burst=burst, parallel=max(1, int(args.parallel)), server_id=args.server_id, fallback_urls=args.fallback_url)
            current_peak = float(result["peak_mbps"])
            history_peaks.append(current_peak)
            best_download = max(best_download, current_peak)
            history_avg = statistics.fmean(history_peaks)
            print_result(result, run_number=run_count, best_mbps=best_download, history_avg_mbps=history_avg)

            if csv_path:
                write_header = False
                if not csv_created:
                    write_header = not os.path.exists(csv_path)
                    csv_created = True
                with open(csv_path, "a", newline="", encoding="utf-8") as f:
                    writer = csv.writer(f)
                    if write_header:
                        writer.writerow([
                            "timestamp",
                            "run",
                            "threads",
                            "burst",
                            "parallel",
                                "bytes",
                            "avg_mbps",
                            "peak_mbps",
                            "min_mbps",
                            "std_mbps",
                            "stability_pct",
                        ])
                    writer.writerow([
                        datetime.datetime.now(datetime.timezone.utc).isoformat(),
                        run_count,
                        result["threads"],
                        result["burst"],
                        result.get("parallel", 1),
                            result.get("bytes_transferred", 0.0),
                        result["download_mbps"],
                        result["peak_mbps"],
                        result["min_mbps"],
                        result["std_mbps"],
                        result["stability_pct"],
                    ])
            # update total transferred and check target
            transferred = float(result.get("bytes_transferred", 0.0))
            total_transferred += transferred
            print(f"Run bytes: {transferred/1024**2:8.2f} MB — Total: {total_transferred/1024**2:8.2f} MB")
            if target_bytes > 0 and total_transferred >= target_bytes:
                print("\nReached target data volume. Stopping.")
                break

            if args.once:
                break
            if end_time is not None and time.time() >= end_time:
                print("\nReached target duration. Stopping.")
                break

            if args.interval > 0:
                print(f"\nNext test in {args.interval:.1f}s. Press Ctrl+C to stop.")
                time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(0)
    except speedtest.ConfigRetrievalError:
        print("Error: Unable to reach speed test configuration servers.")
        print("Check your internet connection and firewall settings.")
        sys.exit(1)
    except speedtest.SpeedtestException as err:
        print(f"Error: Speed test failed: {err}")
        sys.exit(1)
    except RuntimeError as err:
        print("Error:", err)
        sys.exit(1)


if __name__ == "__main__":
    main()
