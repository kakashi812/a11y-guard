FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /app

RUN pip install --no-cache-dir \
      "fastapi>=0.115" \
      "uvicorn[standard]>=0.30" \
      "jinja2>=3.1" \
      "python-multipart>=0.0.9" \
      "flagsmith>=6.3.0"

COPY shop ./shop

EXPOSE 3000
CMD ["uvicorn", "shop.app:app", "--host", "0.0.0.0", "--port", "3000"]
