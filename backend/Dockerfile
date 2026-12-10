FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    DATA_DIR=/app/data

WORKDIR /app/backend
COPY backend/requirements.lock ./requirements.lock
# Keep downloads in BuildKit's cache, outside the final image, so a network
# retry does not download every verified dependency again.
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --timeout 120 --retries 5 --require-hashes -r requirements.lock
RUN python -m playwright install --with-deps chromium \
    && useradd --create-home --uid 10001 fieldnotes \
    && mkdir -p /app/data \
    && chown -R fieldnotes:fieldnotes /app/data /ms-playwright

# The app is imported from this working directory; no editable install or
# unlocked build backend is needed in the runtime image.
COPY backend/app ./app

USER fieldnotes
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
