FROM python:3.12-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY quanterm ./quanterm
COPY services ./services
COPY configs ./configs
RUN pip install '.[web,data,postgres,worker,research,connectors,ml,graph,llm,notebook]' 'gunicorn>=23,<24' \
    && useradd --create-home quanterm \
    && mkdir -p /app/artifacts /app/ledger /app/notebooks /app/secrets && chown quanterm:quanterm /app/artifacts /app/ledger /app/notebooks /app/secrets
USER quanterm
EXPOSE 5001
# Live subscriptions are process-local: keep one worker. Jobs run on Celery workers.
CMD ["gunicorn", "--bind", "0.0.0.0:5001", "--workers", "1", "--threads", "8", "--timeout", "120", "services.api:create_app()"]


FROM runtime AS test
USER root
RUN pip install 'pytest>=8,<9'
COPY tests ./tests
USER quanterm
CMD ["python", "-m", "pytest", "-q", "tests/test_postgres.py"]
