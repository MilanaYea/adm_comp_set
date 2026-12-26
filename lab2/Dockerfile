FROM postgres@sha256:ec39d4feafe8cb1c6ae4b19773e763e35a430449e107c00dc2aeca434a886cc0
RUN apt-get update && apt-get install -y --no-install-recommends python3-venv curl \
    && rm -rf /var/lib/apt/lists/*
RUN python3 -m venv /opt/patroni-venv
COPY requirements.lock.txt /tmp/requirements.txt
RUN /opt/patroni-venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt
ENV PATH="/opt/patroni-venv/bin:$PATH"
COPY configs/postgres*.yml /etc/patroni/
COPY scripts/entrypoint.sh /usr/local/bin/lab-entrypoint
RUN chmod 755 /usr/local/bin/lab-entrypoint
ENTRYPOINT ["lab-entrypoint"]
