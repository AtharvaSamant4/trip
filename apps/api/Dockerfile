FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 UV_LINK_MODE=copy OMP_NUM_THREADS=2
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libglib2.0-0 libgomp1 && pip install --no-cache-dir uv==0.13.9 && rm -r /var/lib/apt/lists/*
COPY apps/api/pyproject.toml apps/api/uv.lock ./
COPY apps/api/app ./app
COPY database ./database
COPY MODEL_LICENSES.md ./
RUN --mount=type=cache,target=/root/.cache/uv,sharing=locked uv sync --frozen --no-dev && useradd --uid 10001 --create-home trip && mkdir -p /data/artifacts /models /work && chown -R trip:trip /data /models /work && chmod -R a+rX /app && chmod 700 /data/artifacts /work
USER trip
ENV PATH="/app/.venv/bin:$PATH" ARTIFACT_DIR=/data/artifacts WORK_DIR=/work MODEL_MANIFEST=/models/manifest.json
EXPOSE 8002
CMD ["python", "-m", "app.runtime", "api"]
