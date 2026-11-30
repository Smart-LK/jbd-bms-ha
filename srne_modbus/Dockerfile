FROM python:3.11-alpine
RUN pip install --no-cache-dir pyserial==3.5 minimalmodbus==2.1.1 paho-mqtt==2.1.0
COPY srne.py run.sh /
RUN chmod +x /run.sh
CMD ["/run.sh"]
