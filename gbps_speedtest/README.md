# Gigabit Speed Test

Standalone download-focused speed test for high-throughput connections.

## Install

```bash
pip install -r requirements.txt
```

## Run

```bash
python gbps_speedtest.py --once
python gbps_speedtest.py --preset 1gbps --csv results.csv
python gbps_speedtest.py --preset aggressive --once
python gbps_speedtest.py --preset heavy --duration 600
```

On Windows, you can also launch it with `run_gbps_speedtest.bat`.

## Notes

- Default preset is `1gbps`, tuned for a fast multi-threaded download pass.
- Use `--parallel` and `--burst` to increase stress on faster links.
- `--target-gb` stops after a chosen amount of data has been downloaded.
