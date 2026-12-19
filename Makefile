.PHONY: data train onnx optimize benchmark api test drift docker-backend docker-frontend

data:
	python -m src.data.make_dataset

train: data
	python -m src.models.train

onnx: train
	python -m src.models.onnx_conversion

optimize: onnx
	python -m src.models.optimize

benchmark: optimize
	python -m src.models.benchmark

api:
	uvicorn src.api.main:app --host 0.0.0.0 --port 8000 --reload

test:
	pytest tests/ -v

drift:
	python scripts/drift_monitoring.py --no-push

docker-backend:
	docker build -f docker/backend.Dockerfile -t credit-scoring-backend .

docker-frontend:
	docker build -f docker/frontend.Dockerfile -t credit-scoring-frontend .
