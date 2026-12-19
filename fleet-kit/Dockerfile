# syntax=docker/dockerfile:1
FROM python:3.12.3-slim-bookworm
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
# P0 fleet package (repo-root octopus/, PR #68). Passed in as the extra
# build context "p0" (docker-compose.yml additional_contexts), so the main
# context stays fleet-kit/ and there is still one copy of the P0 rules.
# Plain `docker build`: add --build-context p0=../octopus
COPY --from=p0 . ./octopus
ENV AI_FLEET_HOST=0.0.0.0 AI_FLEET_PORT=8000
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-keep-alive", "75"]
