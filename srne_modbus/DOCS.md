# SRNE Inverter MQTT (HF2430S80-H)

Add-on separat de JBD. Conectează cablul USB de date al invertorului la Wyse și selectează **propria lui cale** `/dev/serial/by-id/...` din Hardware. Nu selecta adaptorul JBD. Nu lăsa alt master pe magistrala utilizată. Valori inițiale: 9600 8N1, slave 1, Mosquitto configurat la fel ca pentru JBD (dar entități și client MQTT separate).

1. Pornește cu `enable_writes: false`. În integrarea MQTT apare **Invertor SRNE**. Compară PV W, puterea la ieșire, curentul și tensiunea cu ecranul invertorului. `Charge limit` e o setare de curent de încărcare, nu limita negociată cu BMS-ul.
2. Pentru un **dashboard separat**, creează un dashboard gol în HA, deschide editorul YAML brut și lipește [dashboards/srne.yaml](https://github.com/Smart-LK/jbd-bms-ha/blob/main/dashboards/srne.yaml). Dacă HA a ales alte ID-uri, înlocuiește-le cu cele din dispozitivul MQTT. Dashboard-ul rămâne funcțional în modul doar-citire.
3. După confirmarea registrului `0xE20A` pe ecran, scrierea poate fi activată explicit cu `enable_writes: true` și `write_max_amps` setat la un plafon potrivit instalației, cel mult 80 A. Apare entitatea MQTT Number **Charge limit set**; adaug-o manual în dashboard dacă o vrei acolo. Folosește un broker autentificat și limitează dreptul de publicare pe topicul de comandă la utilizatorii autorizați.

### MQTT

Cu `device_id: srne_inverter`, valorile apar pe `srne/srne_inverter/<câmp>`. Comanda opțională este `srne/srne_inverter/charge_limit/set` cu valoare în amperi, în pași de 5 A, **fără retain**. Numai registrul `0xE20A` poate fi scris (FC06). Add-on-ul citește înainte și după; confirmă doar dacă recitirea corespunde. Rezultatul apare pe `srne/srne_inverter/command_result` și în Log. La rezultat neconfirmat, verifică setarea pe ecran; nu se încearcă o rescriere automată. Nu există comenzi pentru protecții, priorități sau registre arbitrare.

Referință: [SRNE Hybrid Inverter Monitor – Python](https://github.com/shakthisachintha/SRNE-Hybrid-Inverter-Monitor/tree/main/python/src). Verificarea fizică pe Wyse și firmware-ul instalat rămâne necesară.
