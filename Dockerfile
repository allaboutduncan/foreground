FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore

WORKDIR /app/src
COPY pyproject.toml README.md LICENSE ./
COPY foreground ./foreground
RUN pip install --no-cache-dir . \
 && for requirements in foreground/widgets/*/requirements.txt; do pip install --no-cache-dir -r "$requirements"; done

COPY config.example /app/config.example
COPY entrypoint.sh /app/entrypoint.sh
# Strip Windows line endings in case the repository was checked out with CRLF.
RUN sed -i 's/\r$//' /app/entrypoint.sh && chmod +x /app/entrypoint.sh && mkdir -p /app/config /app/widgets /app/data

WORKDIR /app
EXPOSE 8080
VOLUME ["/app/config", "/app/widgets", "/app/data"]
ENTRYPOINT ["/app/entrypoint.sh"]
