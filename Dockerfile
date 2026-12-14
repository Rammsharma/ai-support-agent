# Long-running container (local dev, ECS/Fargate, Cloud Run)
FROM python:3.12-slim AS build
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir --prefix=/install ".[server,groq]"

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1
RUN useradd --create-home app
COPY --from=build /install /usr/local
USER app
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/health')"
CMD ["uvicorn", "support_agent.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080"]
