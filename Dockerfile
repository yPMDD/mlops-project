FROM node:24-bookworm-slim AS frontend
WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN groupadd -g 10001 fibre && useradd -u 10001 -g fibre -m fibre \
    && install -d -o fibre -g fibre /home/fibre/artifacts
WORKDIR /app

FROM base AS pipeline
COPY requirements-pipeline.txt .
RUN pip install --no-cache-dir -r requirements-pipeline.txt
COPY audit.py pipeline.py registered_model.py params.yaml seed.json ./
COPY data/parc_internet.xlsx data/parc_internet.xlsx
USER 10001
ENTRYPOINT ["python", "pipeline.py"]

FROM base AS serving
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py seed.json ./
COPY --from=frontend /app/frontend/dist/ frontend/dist/
USER 10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
