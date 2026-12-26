# Build from the repository root:
#   docker build -f examples/protected-qa/Dockerfile -t kernvix-protected .
# Run, published to this machine only, with a token of your own:
#   docker run --rm -e QA_TOKEN -p 127.0.0.1:8000:8000 kernvix-protected

FROM python:3.12-slim AS wheel
WORKDIR /src
COPY sdk/ ./
RUN pip wheel --no-cache-dir --no-deps --wheel-dir /wheels .

FROM python:3.12-slim
COPY --from=wheel /wheels /tmp/wheels
RUN pip install --no-cache-dir "$(echo /tmp/wheels/*.whl)[serve]" && rm -rf /tmp/wheels \
    && useradd --system --uid 10001 --no-create-home app
WORKDIR /app
COPY examples/protected-qa/qa_service.py ./
USER app
# A host such as Render overrides PORT.
ENV PORT=8000 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8000
# 0.0.0.0 is inside the container; the host decides what to publish. No token, no server.
CMD ["kernvix", "run", "qa_service:app", "--host", "0.0.0.0"]
