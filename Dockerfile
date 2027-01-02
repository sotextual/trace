# Cache this base first to build with --network=none.
FROM python:3.12-slim

# No runtime dependencies. Preserve the CLI without downloading build tools.
COPY traceproof /opt/trace/traceproof
ENV PYTHONPATH=/opt/trace PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PORT=8080
RUN printf '%s\n' '#!/bin/sh' 'exec python -m traceproof "$@"' > /usr/local/bin/traceproof \
    && chmod 755 /usr/local/bin/traceproof \
    && chmod -R a+rX /opt/trace \
    && useradd --uid 10001 --create-home trace
USER 10001
WORKDIR /home/trace
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=4s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import http.client, os; c = http.client.HTTPConnection('127.0.0.1', int(os.environ['PORT']), timeout=2); c.request('GET', '/health'); raise SystemExit(c.getresponse().status != 200)"]
ENTRYPOINT ["python", "-m", "traceproof.server"]
