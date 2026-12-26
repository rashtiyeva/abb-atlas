FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 atlas \
    && install -d -o atlas -g atlas /app/data/models /app/data/processed

COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY knowledge_base_service/ knowledge_base_service/
COPY qa_service/ qa_service/
COPY frontend/ frontend/

RUN chown atlas:atlas /app/data

USER atlas
CMD ["python", "-m", "uvicorn", "qa_service.api:app", "--host", "0.0.0.0", "--port", "8000"]
