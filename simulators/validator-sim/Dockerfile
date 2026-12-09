# Multi-stage Dockerfile for validator-sim (conventions.md: Containers; NFR-096).
# A command-line client of ticketing-service (FR-040, A-05, A-13): each container runs one command and exits,
# so there is no long-running server and no HTTP health check.
# Usage: docker run --rm <image> --help
FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3 AS builder

RUN pip install --no-cache-dir uv

# metro-common is a path dependency (pyproject.toml [tool.uv.sources]); keep the same paths as the runner.
COPY packages/metro_common/ /app/packages/metro_common/
COPY simulators/validator-sim/pyproject.toml /app/simulators/validator-sim/

WORKDIR /app/simulators/validator-sim
RUN uv pip install --system --no-cache -r pyproject.toml

# Final runtime image
FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3 AS runner

# Non-root user for security (conventions.md: Containers)
RUN groupadd -g 1000 appgroup && \
    useradd -u 1000 -g appgroup -s /bin/sh -m appuser

COPY --from=builder /usr/local/lib/python3.13/site-packages /usr/local/lib/python3.13/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
COPY --chown=appuser:appgroup packages/metro_common/ /app/packages/metro_common/
COPY --chown=appuser:appgroup simulators/validator-sim/validator_sim/ /app/simulators/validator-sim/validator_sim/

WORKDIR /app/simulators/validator-sim
USER appuser

ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/simulators/validator-sim:/app/packages/metro_common

# One-shot CLI: liveness is the exit code of the command, not an HTTP probe.
HEALTHCHECK NONE

ENTRYPOINT ["python", "-m", "validator_sim"]
CMD ["--help"]
