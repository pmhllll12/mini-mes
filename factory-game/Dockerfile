# 실시간 리그 서버 (live_server.py). 엔진은 표준 라이브러리만, 웹·MCP에 mcp 패키지(starlette·uvicorn 포함)
FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8090 \
    STATE_FILE=/data/state.json \
    LOG_DIR=/data/logs

COPY requirements-mcp.txt .
RUN pip install --no-cache-dir -r requirements-mcp.txt

COPY . .

# 상태 파일은 /data (차트에서 PVC). 루트가 아닌 사용자로 실행
RUN useradd --uid 10001 --no-create-home game && mkdir -p /data && chown game /data
USER 10001

EXPOSE 8090
CMD ["python", "live_server.py"]
