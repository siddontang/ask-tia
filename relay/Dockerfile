# Ask Tia relay: the badge <-> GPT-Live with TiDB knowledge-base lookups (relay/server.py). Listens on $PORT.
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server.py prompts.py search.py store.py voicefx.py ./
CMD ["python", "server.py"]
