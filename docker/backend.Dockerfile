# ---------- Stage 1: builder — зависимости + DVC-артефакты ----------
FROM python:3.11-slim AS builder

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc git && rm -rf /var/lib/apt/lists/*

# Рантайму не нужны тяжёлые dev-зависимости (evidently, skl2onnx, pytest) —
# только то, что нужно для инференса.
COPY docker/requirements-backend.txt requirements.txt
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt \
    && pip install --no-cache-dir --prefix=/install "dvc[s3]"

# DVC: подтягиваем модели из Object Storage прямо в образ.
# Ключи передаются как build-args (или через CI-секреты), в слоях не остаются.
ARG DVC_REMOTE_URL=""
ARG AWS_ACCESS_KEY_ID=""
ARG AWS_SECRET_ACCESS_KEY=""
COPY .dvc .dvc
COPY dvc.yaml dvc.lock ./
# Фолбэк: если remote недоступен, берём модели из контекста сборки
COPY models ./models
RUN git init -q . && \
    if [ -n "$DVC_REMOTE_URL" ]; then \
      dvc pull models/model.pkl models/model.onnx models/model.int8.onnx --remote prod \
        || echo "WARN: dvc pull failed, использую модели из контекста"; \
    fi

# ---------- Stage 2: runtime — минимальный образ ----------
FROM python:3.11-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MODELS_DIR=/app/models

WORKDIR /app

# Непривилегированный пользователь
RUN useradd --create-home --uid 10001 appuser

COPY --from=builder /install /usr/local
COPY src/ src/
COPY --from=builder /app/models models/

USER appuser
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8000/health')"

CMD ["uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
