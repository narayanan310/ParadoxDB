FROM node:24-bookworm-slim AS dashboard
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ .
RUN npm run build

FROM python:3.11-slim-bookworm
WORKDIR /app
COPY pyproject.toml ./
COPY backend/ backend/
COPY contracts/ contracts/
COPY benchmarks/ benchmarks/
RUN python -m pip install --no-cache-dir '.[research]'
COPY results-factorial-v2-z3/ results-factorial-v2-z3/
COPY results-factorial-z3/ results-factorial-z3/
COPY results-symbolic-stress-v3/ results-symbolic-stress-v3/
COPY results-storage-bench/ results-storage-bench/
ENV PARADOX_RESULTS_DIR=/app/results-factorial-v2-z3
COPY --from=dashboard /web/dist frontend/dist
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "backend.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
