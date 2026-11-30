FROM python:3.11-alpine

RUN apk add --no-cache tzdata && pip3 install --no-cache-dir pyserial==3.5 paho-mqtt==2.1.0

COPY jbd_bms_mqtt.py /jbd_bms_mqtt.py
COPY jbd_up.py /jbd_up.py
COPY run.sh /run.sh
RUN chmod +x /run.sh

CMD ["/run.sh"]
