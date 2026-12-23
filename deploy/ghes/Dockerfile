FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir /state && chown 10001:10001 /state
WORKDIR /app
COPY issue_stage /app/issue_stage
USER 10001:10001
ENTRYPOINT ["python3","-B","-m","issue_stage.runner"]
CMD ["start","--config","/etc/issue-stage/runner.json","--state-dir","/state"]
