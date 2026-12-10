FROM python:3.12-slim AS build

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY scripts ./scripts

ARG BUDGET_LOW_MAX=500
ARG BUDGET_MEDIUM_MAX=1500
ENV BUDGET_LOW_MAX=$BUDGET_LOW_MAX \
    BUDGET_MEDIUM_MAX=$BUDGET_MEDIUM_MAX \
    DATA_PATH=data/restaurants.parquet

RUN python scripts/prepare_data.py

FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY frontend ./frontend
COPY --from=build /app/data/restaurants.parquet ./data/restaurants.parquet

EXPOSE 8000

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
