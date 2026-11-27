FROM python:3.11-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV TZ=Asia/Tokyo

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY estimator.py storage.py server.py ./
COPY public ./public

EXPOSE 8080
CMD ["python3", "server.py"]
