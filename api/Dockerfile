FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/Berlin

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
      ffmpeg tesseract-ocr tesseract-ocr-deu tesseract-ocr-eng zbar-tools \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py parser.py tmdb.py preis.py aktionen.py rip.py ki.py ean.py ./
COPY static ./static

EXPOSE 5444
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:5444/gesund',timeout=3).status==200 else 1)"

CMD ["uvicorn","main:app","--host","0.0.0.0","--port","8000","--proxy-headers"]
