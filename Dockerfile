FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /data && chown 10001:10001 /data
COPY finance.py app.py imports.py planning.py accounts.py wealth_pdf.py investment_plans.py ./
COPY templates templates
COPY static static
ARG APP_REVISION=local
ENV PYTHONDONTWRITEBYTECODE=1 APP_REVISION=${APP_REVISION}
LABEL org.opencontainers.image.revision=${APP_REVISION}
USER 10001:10001
EXPOSE 8080
CMD ["python","-m","gunicorn","--no-control-socket","-b","0.0.0.0:8080","--timeout","120","app:app"]
