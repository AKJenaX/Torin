FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS base
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
USER 10001
CMD ["uvicorn","api:app","--host","0.0.0.0","--port","8000"]

FROM base AS observer
USER root
RUN pip install --no-cache-dir --only-binary=:all: grpcio==1.86.1
COPY . .
USER 10001

FROM base AS application
COPY . .
