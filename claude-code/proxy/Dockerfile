FROM python:3.12-slim
RUN pip install --no-cache-dir aiohttp==3.13.*
COPY tool_ref_proxy.py /app/tool_ref_proxy.py
WORKDIR /app
ENTRYPOINT ["python", "-u", "tool_ref_proxy.py"]
