FROM python:3.12-slim
RUN pip install --no-cache-dir aiohttp==3.13.*
COPY server.py search.py tools.py turns.py calls.py model.py events.py /app/
WORKDIR /app
ENTRYPOINT ["python", "-u", "server.py"]
