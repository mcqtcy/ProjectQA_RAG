FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    RAG_HOST=0.0.0.0 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 项目零第三方依赖，只需要拷贝源码与构建好的索引；运行期日志与 Trace 落在 src/agent/data 下
COPY src ./src

# 构建期校验镜像内索引可直接加载，避免把缺失索引的镜像带到运行阶段
RUN python -c "import sys; sys.path.insert(0, '/app/src'); from ask import INDEX; from rag_core import load_index; assert load_index(INDEX), 'index.json missing or empty'"

# 以非 root 用户运行，同时保证运行期可写日志/Trace 目录
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/src/agent/data \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/health', timeout=2).read()" || exit 1

CMD ["python", "src/web_ui.py"]
