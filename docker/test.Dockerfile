FROM python:3.12-slim
WORKDIR /app

COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt "pytest>=8" "pypdf>=4"

COPY codzo ./codzo
COPY problems ./problems
COPY tests ./tests
COPY docs ./docs
# tests/test_question_times.py checks the proxy trust setting in the compose file.
COPY docker-compose.yml ./

ENV CODZO_PROBLEMS_DIR=/app/problems
CMD ["python", "-m", "pytest", "-m", "not sandbox", "-q"]
