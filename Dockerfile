FROM python:3.13-slim
WORKDIR /srv
COPY requirements-revenueos.txt .
RUN pip install --no-cache-dir -r requirements-revenueos.txt
COPY revenueos revenueos
COPY pos_reconciliation/__init__.py pos_reconciliation/bigxlsx.py pos_reconciliation/
RUN useradd --create-home app && mkdir -p /config && chown app /config
USER app
ENV REVENUEOS_CONFIG=/config/connection.json REVENUEOS_HOST=0.0.0.0 REVENUEOS_NETWORK=container
CMD ["sh", "-c", "test -f /config/connection.json || python -m revenueos setup; python -m revenueos upgrade && exec python -m revenueos serve"]
