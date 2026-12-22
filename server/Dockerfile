# The optional account service. Build from the repository root:
#   docker build -f server/Dockerfile -t orchestra-review-account .
FROM python:3.13-slim
WORKDIR /app/server
COPY server/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --system --no-create-home app
COPY web/style.css web/favicon.svg /app/web/
COPY server/migrations ./migrations
COPY server/account ./account
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"
# One process: the rate limits are counted in memory. No access log, because it would record addresses.
CMD ["uvicorn", "--factory", "account.app:from_environment", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
