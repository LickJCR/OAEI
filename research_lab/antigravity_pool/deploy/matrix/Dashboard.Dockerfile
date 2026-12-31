FROM python@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
WORKDIR /srv/dashboard
COPY requirements.txt ./
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt gunicorn==23.0.0
COPY app.py config.py quota_service.py ./
COPY templates/ ./templates/
RUN mkdir /var/cache/agy && chown 65532:65532 /var/cache/agy && ln -s /var/cache/agy/quota_cache.json quota_cache.json
USER 65532:65532
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/tmp
CMD ["gunicorn","--workers","1","--threads","3","--bind","0.0.0.0:5000","app:app"]
