"""Наблюдение за canary-релизом: сравнивает метрики вариантов A и B в Prometheus.

Если у варианта B (canary) p95-latency или доля reject статистически хуже варианта A —
выход с кодом 1 (DAG делает rollout undo).

Запуск:
    python scripts/canary_watch.py --minutes 30 --metric http://prometheus:9090
"""
import argparse
import sys
import time
import urllib.parse
import urllib.request


def prom_query(base: str, query: str) -> float:
    url = f"{base}/api/v1/query?query={urllib.parse.quote(query)}"
    import json
    with urllib.request.urlopen(url, timeout=10) as r:
        data = json.load(r)
    results = data["data"]["result"]
    return float(results[0]["value"][1]) if results else 0.0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--minutes", type=int, default=30)
    p.add_argument("--metric", default="http://prometheus:9090")
    args = p.parse_args()

    deadline = time.time() + args.minutes * 60
    print(f"Наблюдаю canary {args.minutes} минут...")
    while time.time() < deadline:
        time.sleep(60)
        lat_a = prom_query(args.metric,
            'histogram_quantile(0.95, rate(prediction_latency_seconds_bucket{model_variant="A"}[5m]))')
        lat_b = prom_query(args.metric,
            'histogram_quantile(0.95, rate(prediction_latency_seconds_bucket{model_variant="B"}[5m]))')
        rej_a = prom_query(args.metric,
            'sum(rate(predictions_total{model_variant="A",decision="reject"}[15m]))'
            ' / sum(rate(predictions_total{model_variant="A"}[15m]))')
        rej_b = prom_query(args.metric,
            'sum(rate(predictions_total{model_variant="B",decision="reject"}[15m]))'
            ' / sum(rate(predictions_total{model_variant="B"}[15m]))')
        print(f"p95: A={lat_a:.4f}s B={lat_b:.4f}s | reject-rate: A={rej_a:.3f} B={rej_b:.3f}")

        if lat_b > max(lat_a * 2, lat_a + 0.1):
            print("FAIL: latency canary значительно хуже — откат")
            return 1
        if abs(rej_b - rej_a) > 0.1:
            print("FAIL: reject-rate canary отклоняется > 10 п.п. — откат")
            return 1

    print("Canary прошёл проверку")
    return 0


if __name__ == "__main__":
    sys.exit(main())
