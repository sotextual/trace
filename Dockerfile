# The checking service. The same image also has the command line:
#   docker run --rm --entrypoint traceproof trace benchmark
FROM python:3.12-slim

WORKDIR /src
COPY pyproject.toml ./
COPY traceproof ./traceproof
RUN pip install --no-cache-dir . && rm -rf /src

RUN useradd --uid 10001 --create-home trace
USER 10001
WORKDIR /home/trace
ENV PYTHONUNBUFFERED=1 PORT=8080
EXPOSE 8080
# Exec form, so the server itself receives SIGTERM.
ENTRYPOINT ["python", "-m", "traceproof.server"]
