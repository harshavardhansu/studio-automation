# The platform's server. Build in this folder: docker build -t studio-automation/backend:<version> .
FROM python:3.12-slim AS build
WORKDIR /src
COPY requirements.lock ./
RUN python -m venv /opt/studio \
 && /opt/studio/bin/pip install --no-cache-dir --require-hashes -r requirements.lock
COPY pyproject.toml ./
COPY studio ./studio
RUN /opt/studio/bin/pip install --no-cache-dir --no-deps . \
 && /opt/studio/bin/pip uninstall -y pip

FROM python:3.12-slim
# The program needs no tools for installing software, and no rights.
RUN pip uninstall -y pip && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin studio
COPY --from=build /opt/studio /opt/studio
ENV PATH=/opt/studio/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 STUDIO_PROFILE=prod STUDIO_LOG_FORMAT=json
USER 10001
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=5s --start-period=40s --start-interval=2s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/actuator/health/readiness', timeout=4)"]
CMD ["uvicorn", "--factory", "studio.app:create_app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log", \
     "--timeout-keep-alive", "75", "--timeout-graceful-shutdown", "30"]
