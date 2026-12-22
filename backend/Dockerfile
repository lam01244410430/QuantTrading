ARG PYTHON_IMAGE=python:3.12-slim
FROM ${PYTHON_IMAGE} AS runtime
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY backend/requirements.txt backend/requirements.txt
RUN python -m pip install --no-cache-dir -r backend/requirements.txt
COPY quanttrading quanttrading
COPY fixtures/fixture_v1_basic.csv fixtures/fixture_v1_basic.csv
COPY backend backend
ARG QT_DEPLOY_REVISION=""
ARG QT_DEPLOY_BRANCH=""
ARG QT_DEPLOY_DIRTY=""
ARG QT_DEPLOYED_AT=""
ENV QT_DEPLOY_REVISION="${QT_DEPLOY_REVISION}" \
    QT_DEPLOY_BRANCH="${QT_DEPLOY_BRANCH}" \
    QT_DEPLOY_DIRTY="${QT_DEPLOY_DIRTY}" \
    QT_DEPLOYED_AT="${QT_DEPLOYED_AT}"
USER 10001:10001

FROM runtime AS test
USER root
COPY docker-compose.yml docker-compose.yml
COPY deploy/caddy/Caddyfile deploy/caddy/Caddyfile
COPY requirements-dev.txt requirements-dev.txt
RUN python -m pip install --no-cache-dir -r requirements-dev.txt
USER 10001:10001
