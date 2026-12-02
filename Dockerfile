# Live Resource Monitor image: DEMO AND TESTS ONLY.
# It shows the dashboard with made-up data and runs the tests that work on Linux.
# A Linux container cannot read the CPU, GPU, Wi-Fi or router of the Windows PC,
# so real monitoring stays a normal Windows command.
FROM python:3.15-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Fixed, non-root user. The monitor needs no packages; pytest is installed only to run the tests.
RUN groupadd --gid 10001 app \
 && useradd --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

WORKDIR /app

COPY live_resource_monitor ./live_resource_monitor
COPY tests ./tests
COPY tools ./tools

RUN pip install --no-cache-dir pytest==9.2.0

USER 10001:10001

EXPOSE 8780

# Standard library only. The port must match the CMD below.
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8780/healthz', timeout=2)"]

# Demo command. --bind 0.0.0.0 is accepted only together with --demo.
CMD ["python", "-m", "live_resource_monitor", "--demo", "--bind", "0.0.0.0", "--port", "8780", "--no-browser"]
