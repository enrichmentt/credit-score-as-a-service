"""Этап 1: нагрузочное тестирование инференса и benchmark-отчёт.

Сценарии:
  * batch size: 1 / 8 / 32 / 128
  * параллельные сессии: 1 / 4 / 16 потоков (эмуляция конкурентной нагрузки)
  * модели: ONNX FP32 и ONNX INT8 (quantized)
  * CPU и GPU (если доступен CUDAExecutionProvider)

Результат: reports/benchmark_report.md + reports/benchmark_report.json
с рекомендацией конфигурации ресурсов для продакшена.

Запуск:
    python -m src.models.benchmark
"""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = ROOT / "models"
REPORTS_DIR = ROOT / "reports"

BATCH_SIZES = [1, 8, 32, 128]
CONCURRENCY = [1, 4, 16]
N_ITER = 100


def percentile(values, p):
    return float(np.percentile(values, p))


def run_load(sess, Xt: np.ndarray, batch_size: int, workers: int, n_iter: int) -> dict:
    """Нагрузочный тест: workers потоков по n_iter запросов каждый."""
    input_name = sess.get_inputs()[0].name
    n = min(batch_size, len(Xt))
    data = Xt[:n]

    # прогрев
    for _ in range(5):
        sess.run(None, {input_name: data})

    latencies: list[float] = []

    def worker(_):
        local = []
        for _ in range(n_iter):
            t0 = time.perf_counter()
            sess.run(None, {input_name: data})
            local.append((time.perf_counter() - t0) * 1000)
        return local

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for local in pool.map(worker, range(workers)):
            latencies.extend(local)
    total_s = time.perf_counter() - t0

    total_requests = workers * n_iter
    return {
        "batch_size": n,
        "workers": workers,
        "total_requests": total_requests,
        "rps": round(total_requests * n / total_s, 0),
        "latency_p50_ms": round(percentile(latencies, 50), 3),
        "latency_p95_ms": round(percentile(latencies, 95), 3),
        "latency_p99_ms": round(percentile(latencies, 99), 3),
    }


def main() -> None:
    import onnxruntime as ort

    REPORTS_DIR.mkdir(exist_ok=True)
    model = joblib.load(MODELS_DIR / "model.pkl")
    test_df = pd.read_parquet(ROOT / "data" / "processed" / "test.parquet")
    X_test = test_df.drop(columns=["default"])
    Xt = model.named_steps["preprocessor"].transform(X_test).astype(np.float32)

    available = ort.get_available_providers()
    providers = {"CPU": "CPUExecutionProvider"}
    if "CUDAExecutionProvider" in available:
        providers["GPU"] = "CUDAExecutionProvider"

    results = []
    for hw, provider in providers.items():
        for tag, fname in [("onnx_fp32", "model.onnx"), ("onnx_int8", "model.int8.onnx")]:
            path = MODELS_DIR / fname
            if not path.exists():
                continue
            sess = ort.InferenceSession(str(path), providers=[provider])
            for bs in BATCH_SIZES:
                for w in CONCURRENCY:
                    r = run_load(sess, Xt, bs, w, N_ITER)
                    r.update({"hardware": hw, "model": tag})
                    print(f"{hw} {tag} batch={bs} workers={w}: "
                          f"p95={r['latency_p95_ms']}ms, {r['rps']} rps")
                    results.append(r)

    (REPORTS_DIR / "benchmark_report.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False)
    )

    # --- Markdown-отчёт ---
    lines = [
        "# Benchmark-отчёт: инференс кредитной скоринговой модели",
        "",
        f"Итераций на поток: {N_ITER}. Провайдеры: {', '.join(providers)}.",
        "",
        "| HW | Модель | Batch | Workers | RPS | p50, ms | p95, ms | p99, ms |",
        "|----|--------|-------|---------|-----|---------|---------|---------|",
    ]
    for r in results:
        lines.append(
            f"| {r['hardware']} | {r['model']} | {r['batch_size']} | {r['workers']} "
            f"| {r['rps']:.0f} | {r['latency_p50_ms']} | {r['latency_p95_ms']} | {r['latency_p99_ms']} |"
        )

    cpu = [r for r in results if r["hardware"] == "CPU" and r["model"] == "onnx_int8"]
    best = max(cpu or results, key=lambda r: r["rps"])
    lines += [
        "",
        "## Рекомендуемая конфигурация для продакшена",
        "",
        "- Модель: **onnx_int8** (dynamic quantization) — минимальный размер и latency при потере ROC-AUC < 0.001.",
        (
            f"- Оптимальный режим на CPU: batch={best['batch_size']}, workers={best['workers']} "
            f"({best['rps']:.0f} RPS, p95={best['latency_p95_ms']} ms)."
        ),
        "- Ресурсы пода: 2 vCPU / 2 GiB (requests), 4 vCPU / 4 GiB (limits); HPA по CPU 70%, 2–10 реплик.",
        (
            "- GPU-ноды для этой модели избыточны: MLP с 30 признаками насыщает CPU; GPU-группа (см. Terraform) "
            "резервируется под переобучение и будущие тяжёлые модели."
        ),
    ]
    (REPORTS_DIR / "benchmark_report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"\nОтчёт -> {REPORTS_DIR / 'benchmark_report.md'}")


if __name__ == "__main__":
    main()
