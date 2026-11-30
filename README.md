# JBD BMS MQTT — diagnostic cablat pe HAOS
Documentație: [referințe JBD UP16S și comparație cu capturile locale](docs/jbd-up16s-references.md).

## Telemetrie și parametri în HA (2.3.4)

Pentru UP16S015 (**1–16 celule**, testat fizic pe 9S), RS485-2 la **19200 8N1**, adresa de fir `0x01`, setează portul USB și datele Mosquitto, apoi:

```yaml
mode: up_read
baud_rate: 19200
publish_interval: 10
read_parameters: true
cell_count: 0
```

Oprește JBD Tools și orice alt poller extern înainte de pornire. `up_read` transmite numai patru cereri `0x78` dintr-o listă fixă. Telemetria este citită la fiecare ciclu; cu `read_parameters: true`, cele trei blocuri de parametri sunt citite la pornire, apoi aproximativ la fiecare cinci minute. Sunt publicate în MQTT Discovery tensiunea pachetului, SoC, capacitățile, ciclurile, celulele, temperaturile NTC (inclusiv minimul), MOS, ambient și un subset de parametri validați (praguri de supratensiune pe celulă, praguri de balans, capacități). Senzorul `Current` afișează amperi (pozitiv la încărcare, negativ la descărcare); `Current raw` rămâne disponibil pentru diagnostic. Cadrele cu adresă, interval, lungime sau CRC greșit nu produc date noi.

`cell_count: 0` publică toate celulele raportate; `1–16` limitează publicarea la primele N celule. Dacă N depășește numărul din cadru, add-on-ul semnalează nepotrivirea și nu inventează senzori. Schimbarea nu modifică BMS-ul. Minimumul, maximul, media și diferența de tensiune se calculează pe celulele publicate. Alarmele și protecțiile sunt stări raportate global de BMS, nu coduri individuale per celulă. Cu `read_parameters: true` apar și pragurile OV/UV, diferența de tensiune și temperaturile de încărcare/descărcare, MOS și ambient, inclusiv recuperarea și întârzierile.

Scrierea este oprită implicit. Nu există acces arbitrar la registre. Confirmările observate în ES-UP nu sunt suficiente pentru a garanta că un singur parametru se schimbă; o scriere a capacității nominale a coincis cu schimbarea capacității maxime raportate. Modurile pasive de mai jos rămân disponibile și nu transmit nimic pe serial.

## Prima probă pe Dell Wyse

1. În HAOS, adaugă `https://github.com/Smart-LK/jbd-bms-ha#arena/6dd5d447-jbd-bms-ha` în **Settings → Add-ons → Add-on Store → ⋮ → Repositories**. Sufixul `#arena/...` selectează ramura publicată; URL-ul fără sufix folosește ramura implicită. Oprește vechiul add-on local ca să eliberezi portul, apoi instalează 2.3.4 din acest depozit. Dacă HA afișează deja 7.1.0, 2.3.4 nu va fi oferită ca upgrade. Salvează setările înainte de dezinstalare/reinstalare.
2. Conectează adaptorul USB–RS485 confirmat la **RS485-2**, verificând A2/B2/GNDB după pinout-ul plăcii, nu după eticheta carcasei sau un pinout de RS232. În **Settings → System → Hardware**, identifică adaptorul. Setează `serial_port_by_id: /dev/serial/by-id/...` dacă există; altfel setează `serial_port` la dispozitivul real. Oprește orice alt program care folosește același adaptor.
3. Selectează `mode: capture`, `baud_rate: 19200`, `capture_seconds: 60`. Dezactivează **Watchdog** și **Start on boot** pentru proba manuală. Pornește add-on-ul, apoi copiază logul din fila **Log**, inclusiv eventualele erori. Captura se termină singură și nu cere MQTT. Liniile `RX` au timpul UTC al citirii blocului; o linie nu reprezintă neapărat un cadru. Dacă logul se trunchiază, repetă cu o durată mai mică.
4. Dacă nu apare trafic, nu concluziona că portul nu funcționează: poate fi inactiv fără master. Verifică adaptorul și cablarea, apoi repetă separat la **9600 8N1**: rezumatul atașat indică read/write cu JBD-TOOLS-R pe RJ45-ul din mijloc la 9600, în timp ce cererea și logul istoric indică 19200 pentru captura pasivă. Notează modelul, firmware-ul, mufa și DIP-urile pentru fiecare probă.

`mode: mqtt_diagnostic` este opțional și cere acces la brokerul Mosquitto. Completează datele MQTT în Configuration. Nu folosi parola implicită din versiunile vechi; dacă a fost reală, schimb-o. Discovery creează entități de diagnostic, nu telemetrie de baterie. Opțiunile `poll_interval` și `num_cells` nu mai sunt folosite.

## Ce am găsit și cum continuăm

| Referință | Ce merită folosit |
|---|---|
| [rafe-walker/jbd-up](https://github.com/rafe-walker/jbd-up) | Candidatul cel mai apropiat de Wyse/HAOS: Python, RS485, MQTT și sniff. Recomandă **RS485-1** pentru polling; pentru **RS485-2** recomandă RX pasiv la 19200 și descrie `0x45` drept trafic inter-pack, nu dovadă de broadcast complet. Nu este confirmat aici pe UP16S015-K V1.3. |
| [jbd-up-bms-nodered](https://github.com/R-j-walker/jbd-up-bms-nodered) | Referință de protocol UP `0x78`/`0x79` pentru alte baterii UP16S și HA prin MQTT; nu justifică reutilizarea registrilor sau a comenzilor de scriere pe placa noastră. |
| [smaksimowicz/esphome-jbd-bms](https://github.com/smaksimowicz/esphome-jbd-bms) | Referință cablată RS485 pentru UP16S010 și mai multe pack-uri, dar presupune un ESP și nu confirmă compatibilitatea cu UP16S015-K. |

Căutarea pe GitLab și în Home Assistant Community nu a identificat o integrare verificată pentru **UP16S015-K V1.3 pe RS485-2 la 19200**. Changelog-ul vechi descrie un driver `DD/A5/77`, dar sursa disponibilă în checkout ascultă doar `0x45` în add-on. Scripturile istorice `jbd_listen.py` și `jbd_scan.py` sunt în afara imaginii; **`jbd_scan.py` transmite**, deci nu îl folosi la captura pasivă.

**Ordinea testelor:** (1) captură fără JBD Tools, cu valorile afișate de BMS notate la același moment; (2) captură cu un adaptor de monitorizare RX separat și JBD Tools ca unic master, mai întâi citire live, apoi citire parametri; (3) identifică cererile/răspunsurile, lungimile și CRC-ul, apoi validează offset-urile/unitățile pe mai multe valori înainte de a publica telemetrie; (4) numai după validare și backup, testează pe banc un parametru necritic, cu citire înainte/după și restaurare verificată. Nu modifica protecții, MOS, calibrare sau limite pe bateria în exploatare pentru a deduce protocolul. Logul RS485 vede ambele sensuri pe pereche, dar nu etichetează emițătorul; notează momentul fiecărei acțiuni în JBD Tools.

Dacă RS485-2 nu oferă telemetria necesară, următoarea opțiune este **UART-ul modulului Bluetooth**. Confirmă pinout-ul, nivelul logic și formatul cadrelor înainte de înlocuirea modulului. Nu conecta RS485 sau RS232 direct la UART TTL și nu presupune că portul vorbește `DD/A5/77` până nu ai o captură.

## Invertorul SRNE All-in-One: conexiune separată

[SRNE Hybrid Inverter Monitor](https://github.com/shakthisachintha/SRNE-Hybrid-Inverter-Monitor) folosește Modbus RTU direct la invertor. Proiectul listează explicit SRNE HF2430S80-H, modelul identificat de utilizator pentru invertorul său Easun SMX II (3,6 kW / 230 V). Denumirea HF2450S80H din notele anterioare a fost o eroare de transcriere. Verifică valorile citite pe unitatea instalată înainte de a folosi registrele în automatizări. Registri de citire candidați pentru diagnostic solar: PV W `0x0109`, putere ieșire W `0x021B`, tensiune baterie `0x0101` (0,1 V), maxim curent încărcare `0xE20A` (0,1 A). Ultimul este o setare a invertorului, nu o măsură a limitei negociate cu BMS. Nu folosi această hartă pe portul RS485-2 al JBD. Invertorul necesită propriul port serial, configurat și verificat independent; add-on-ul JBD nu trimite comenzi către invertor.

Add-on-ul separat **SRNE Inverter MQTT** implementează citirea și o scriere opțională, limitată la curentul maxim de încărcare. Vezi [instrucțiunile SRNE](srne_modbus/DOCS.md) și [dashboard-ul HA](dashboards/srne.yaml).

### 2.3.5: rotunjire MQTT și test de scriere RTC

- `round_mqtt_values: true` rotunjește numerele în payload-ul MQTT în `up_read`, nu doar afișarea HA. Implicit `false`; activarea afectează și automatizările care citesc aceste entități. JSON numeric nu impune zerouri finale.
- `enable_clock_write: true` afișează butonul **Sincronizează ceasul BMS** în dispozitivul MQTT. `clock_timezone` este `Europe/Bucharest` implicit. Nu există scriere automată: o apăsare cere citirea ceasului, o singură scriere RTC și recitirea pentru confirmare chiar dacă ACK lipsește (nu scrie dacă ceasul este deja aliniat). Dacă citirea inițială nu reușește, nu se transmite `0x79`.
- Alternativ publică `SYNC` fără retain pe `<mqtt_prefix>/up/clock/sync`. Vezi rezultatul pe `<mqtt_prefix>/up/clock/result` și în log. Restricționează publicarea comenzilor prin ACL MQTT. Dacă scrierea nu se confirmă, nu există retry automat. Ceasul afectează timestampurile istoricului, nu pragurile, MOS sau calibrarea.
