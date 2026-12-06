FROM python:3.12-slim

WORKDIR /app
COPY api/requirements.txt api/requirements.txt
RUN pip install --no-cache-dir -r api/requirements.txt
COPY api api
COPY facematch facematch
COPY docs/database/app_schema.sql docs/database/app_schema.sql
# Face models (models/*.onnx) are mounted at /app/models by docker-compose; get them with
# python3 models/download_models.py.

EXPOSE 8000
# Several worker processes share the load (F7); behind the https proxy, trust its X-Forwarded-* headers.
CMD ["sh", "-c", "exec uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers ${API_WORKERS:-4} --proxy-headers --forwarded-allow-ips='*'"]
