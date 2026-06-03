#!/usr/bin/env python3
"""
5G Maximum Download Speed Test — Unlimited Duration
Runs until you press Ctrl+C
"""

import threading
import time
import statistics
import urllib.request
import ssl
import os

# ─── Configuration ────────────────────────────────────────────────────────────

DOWNLOAD_URLS = [
    "https://speed.cloudflare.com/__down?bytes=104857600",
    "https://speed.hetzner.de/100MB.bin",
    "https://ash-speed.hetzner.com/100MB.bin",
    "https://nbg1-speed.hetzner.com/100MB.bin",
    "https://fsn1-speed.hetzner.com/100MB.bin",
    "http://speedtest.tele2.net/100MB.zip",
]

PARALLEL_STREAMS = 16
CHUNK_SIZE       = 1024 * 512   # 512 KB

# ─── Shared state ─────────────────────────────────────────────────────────────

total_bytes = 0
bytes_lock  = threading.Lock()
stop_event  = threading.Event()
samples     = []   # per-second Mbps readings

# ─── Helpers ──────────────────────────────────────────────────────────────────

def add_bytes(n):
    global total_bytes
    with bytes_lock:
        total_bytes += n

def mbps(n_bytes, seconds):
    return (n_bytes * 8) / (seconds * 1_000_000) if seconds > 0 else 0.0

def format_bytes(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.2f} {unit}"
        n /= 1024
    return f"{n:.2f} PB"

# ─── Download worker ──────────────────────────────────────────────────────────

def download_worker(url):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode    = ssl.CERT_NONE

    while not stop_event.is_set():
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent":    "Mozilla/5.0 (Speed-Test)",
                "Cache-Control": "no-cache, no-store",
                "Pragma":        "no-cache",
            })
            with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
                while not stop_event.is_set():
                    chunk = resp.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    add_bytes(len(chunk))
        except Exception:
            if not stop_event.is_set():
                time.sleep(0.1)

# ─── Live reporter ────────────────────────────────────────────────────────────

def reporter():
    prev_bytes = 0
    prev_time  = time.monotonic()
    start_time = prev_time
    peak       = 0.0

    print(f"\n  {'TIME':>8}  {'CURRENT':>12}  {'PEAK':>12}  {'AVG':>12}  {'TOTAL DATA':>12}")
    print("  " + "─" * 64)

    while not stop_event.is_set():
        time.sleep(1.0)
        now   = time.monotonic()
        cur   = total_bytes
        dt    = now - prev_time
        speed = mbps(cur - prev_bytes, dt)
        samples.append(speed)

        prev_bytes = cur
        prev_time  = now

        peak    = max(peak, speed)
        avg     = statistics.mean(samples) if samples else 0
        elapsed = int(now - start_time)
        h, rem  = divmod(elapsed, 3600)
        m, s    = divmod(rem, 60)

        print(
            f"\r  {h:02d}:{m:02d}:{s:02d}"
            f"  {speed:>10.2f} Mbps"
            f"  {peak:>10.2f} Mbps"
            f"  {avg:>10.2f} Mbps"
            f"  {format_bytes(cur):>12}",
            end="", flush=True
        )

# ─── Summary ──────────────────────────────────────────────────────────────────

def print_summary():
    print("\n\n" + "═" * 60)
    print("  📊  Final Summary")
    print("═" * 60)
    if samples:
        print(f"  Average speed  : {statistics.mean(samples):.2f} Mbps")
        print(f"  Peak speed     : {max(samples):.2f} Mbps")
        print(f"  Min speed      : {min(samples):.2f} Mbps")
        print(f"  Median speed   : {statistics.median(samples):.2f} Mbps")
        if len(samples) > 1:
            print(f"  Jitter         : {statistics.stdev(samples):.2f} Mbps")
    print(f"  Total consumed : {format_bytes(total_bytes)}")
    print(f"  Samples        : {len(samples)}s")
    print("═" * 60 + "\n")

# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    print("\n" + "═" * 60)
    print("  🚀  5G Download Speed Test  —  Unlimited Duration")
    print(f"  Streams : {PARALLEL_STREAMS}  |  Buffer : {CHUNK_SIZE // 1024} KB")
    print("  Press  Ctrl+C  to stop and see summary")
    print("═" * 60)

    threads = []
    for i in range(PARALLEL_STREAMS):
        url = DOWNLOAD_URLS[i % len(DOWNLOAD_URLS)]
        t = threading.Thread(target=download_worker, args=(url,), daemon=True)
        t.start()
        threads.append(t)

    rep = threading.Thread(target=reporter, daemon=True)
    rep.start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        stop_event.set()
        time.sleep(1.5)
        print_summary()

if __name__ == "__main__":
    main()