# syntax=docker/dockerfile:1
# Two images from one file:  --target api  (REST service)   --target mcp  (MCP server)
FROM python:3.12-slim AS base
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN useradd -r -u 10001 -m app

# ---------- REST API ----------
FROM base AS api
WORKDIR /src
COPY pyproject.toml README.md LICENSE /src/
COPY src /src/src
COPY service /src/service
RUN pip install /src /src/service && rm -rf /src
ENV PS_HOST=0.0.0.0 PS_PORT=8000 PS_OUTPUT_DIR=/data PS_QUIET=1
RUN mkdir /data && chown app /data
VOLUME /data
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:%s/v1/health'%os.environ.get('PS_PORT','8000'),timeout=4)"
CMD ["ps-service"]

# ---------- MCP server ----------
FROM base AS mcp
WORKDIR /src
COPY mcp /src/mcp
RUN pip install /src/mcp && rm -rf /src
ENV MCP_HOST=0.0.0.0 MCP_PORT=8001 MCP_TRANSPORT=streamable-http PINTEREST_API_URL=http://pinterest-api:8000
USER app
EXPOSE 8001
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:%s/health'%os.environ.get('MCP_PORT','8001'),timeout=4)"
CMD ["pinterest-mcp"]
