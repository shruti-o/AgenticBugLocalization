
import sys
import json
import time
from pathlib import Path

# Allow running this script from the project root.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.log_parser_v1 import parse_log as parse_v1
from tools.log_parser import parse_log as parse_v2


def benchmark(parser, log_path, repetitions=10):
    times = []

    for _ in range(repetitions):
        start = time.perf_counter()
        result = parser(log_path)
        elapsed = time.perf_counter() - start
        times.append(elapsed)

    return {
        "average_ms": round(
            sum(times) / len(times) * 1000, 3
        ),
        "min_ms": round(min(times) * 1000, 3),
        "result": result,
    }


def summarize(result):
    return {
        "test_names": result.get("tests_observed"),
        "total_tests": result.get("total_tests"),
        "passed": result.get("passed"),
        "failed": result.get("failed"),
        "seed": result.get("seed"),
        "first_failure": result.get("first_failure"),
        "error_count": len(result.get("events", [])),
        "transaction_count": len(
            result.get("transactions", [])
        ),
        "related_events": len(
            result.get("related_events", [])
        ),
    }


def main():
    if len(sys.argv) < 2:
        print(
            "Usage: python tests/compare_parsers.py "
            "data/sample.log"
        )
        return

    log_path = sys.argv[1]

    v1 = benchmark(parse_v1, log_path)
    v2 = benchmark(parse_v2, log_path)

    print("\n=== PERFORMANCE ===")
    print(f"Version 1: {v1['average_ms']} ms")
    print(f"Version 2: {v2['average_ms']} ms")

    print("\n=== VERSION 1 ===")
    print(json.dumps(
        summarize(v1["result"]), indent=2
    ))

    print("\n=== VERSION 2 ===")
    print(json.dumps(
        summarize(v2["result"]), indent=2
    ))


if __name__ == "__main__":
    main()
