# ReliefSwarm container image for Google Cloud Run.
#
# Three stages: Node builds the React pages (web/), uv resolves the locked Python dependencies,
# and a slim runtime receives only the virtualenv, the app sources and the built web/dist
# (no Node, no uv, no compilers, no tests).
#
#   docker build -t reliefswarm:local .
#   docker run --rm -p 8080:8080 reliefswarm:local      # SIMULATION_MODE=true: no keys needed
#
# Base images are pinned by tag AND digest so a rebuild is byte-for-byte reproducible and a
# re-pushed tag cannot change what we ship. Refresh both together (e.g. Dependabot/Renovate).

# --- Stage 1: web build --------------------------------------------------------------------------
FROM node:22.23.1-slim@sha256:6c74791e557ce11fc957704f6d4fe134a7bc8d6f5ca4403205b2966bd488f6b3 AS web

WORKDIR /web
# npm ci installs exactly package-lock.json; the manifest layer is reused until it changes.
# --ignore-scripts: no dependency gets to run install hooks inside the build.
COPY web/package.json web/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --ignore-scripts --no-audit --no-fund
COPY web/ ./
RUN npm run build

# --- Stage 2: Python dependency builder ----------------------------------------------------------
FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS builder

# uv is copied as a single static binary from Astral's official image (pinned), never curl|sh.
COPY --from=ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af /uv /usr/local/bin/uv

# UV_COMPILE_BYTECODE: ship .pyc so Cloud Run cold starts skip compiling google-adk/ortools.
# UV_PYTHON_DOWNLOADS=never: use the image's CPython, which is the same one the runtime stage has.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# Only the lockfile inputs are bind-mounted, so this (slow) layer is rebuilt only when the
# dependencies change. --frozen: install exactly uv.lock and fail rather than re-resolve.
# --no-dev: pytest/ruff/mypy/playwright never reach the image. The cache mount keeps wheels
# between local builds without leaving them in any layer. Afterwards the bundled test suites of
# pandas (pulled in by OR-Tools) and numpy are deleted: dead weight at runtime.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=.python-version,target=.python-version \
    uv sync --frozen --no-dev --no-install-project \
    && rm -rf /app/.venv/lib/python3.12/site-packages/pandas/tests \
    && find /app/.venv/lib/python3.12/site-packages/numpy -type d -name tests -prune -exec rm -rf {} +

# --- Stage 3: runtime ----------------------------------------------------------------------------
FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime

# FORWARDED_ALLOW_IPS (read by uvicorn): trust X-Forwarded-* only from non-public peer addresses.
# On Cloud Run the socket peer is Google's internal front end and the platform APPENDS the real
# client IP to X-Forwarded-For. uvicorn walks that list right-to-left and returns the first
# untrusted (public) address, so a client-supplied, spoofed X-Forwarded-For prefix is ignored.
# We deliberately do NOT use '*': with '*' uvicorn returns the LEFT-most entry, which the client
# controls, and per-IP rate limiting could be bypassed. If the peer ever falls outside these
# ranges uvicorn simply ignores the headers (fail-safe).
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:${PATH}" \
    PORT=8080 \
    FORWARDED_ALLOW_IPS="127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,169.254.0.0/16,100.64.0.0/10,fc00::/7,fe80::/10"

# Fixed, unprivileged UID/GID with no login shell and no home directory contents.
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

WORKDIR /app

# Everything stays root-owned and read-only for the app user: the process cannot modify its code.
COPY --from=builder /app/.venv /app/.venv
COPY app/ ./app/
COPY --from=web /web/dist ./web/dist/

USER 10001:10001

EXPOSE 8080

# No HEALTHCHECK: Cloud Run ignores Docker HEALTHCHECK and uses its own startup probe (TCP on
# $PORT by default); a HEALTHCHECK would only spawn a useless extra process every interval.

# Exec form; `sh -c 'exec …'` is needed only to expand $PORT (set by Cloud Run) and the `exec`
# replaces the shell, so uvicorn is PID 1 and receives SIGTERM directly for a graceful shutdown
# (Cloud Run allows 10 s; we finish in-flight requests within 8 s).
# --no-server-header: do not advertise the server/version. --no-access-log: Cloud Run already
# writes a request log for every call, so a second access log only adds log volume and cost.
CMD ["sh", "-c", "exec uvicorn app.api:create_app --factory --host 0.0.0.0 --port \"${PORT}\" --proxy-headers --no-server-header --no-access-log --timeout-graceful-shutdown 8"]
