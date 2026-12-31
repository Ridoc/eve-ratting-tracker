# Two stages: esbuild bundles the React front end, then a slim Python image serves everything.
FROM node:20-slim AS frontend
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY static ./static
RUN npm run build:frontend

FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py accounts.py VERSION ./
COPY templates ./templates
COPY static ./static
COPY --from=frontend /build/static/react/app.js ./static/react/app.js
RUN useradd --system --uid 10001 tracker && mkdir /data && chown tracker /data
USER tracker
ENV TRACKER_DB_PATH=/data/ratting_tracker.db TRACKER_HOST=0.0.0.0 TRACKER_PORT=8000
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5).status == 200 else 1)"
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
