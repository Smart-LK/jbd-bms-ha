# JBD BMS MQTT — diagnostic cablat pe HAOS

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

### 2.3.5: rotunjire MQTT și test de scriere RTC

- `round_mqtt_values: true` rotunjește numerele în payload-ul MQTT în `up_read`, nu doar afișarea HA. Implicit `false`; activarea afectează și automatizările care citesc aceste entități. JSON numeric nu impune zerouri finale.
- `enable_clock_write: true` afișează butonul **Sincronizează ceasul BMS** în dispozitivul MQTT. `clock_timezone` este `Europe/Bucharest` implicit. Nu există scriere automată: o apăsare cere citirea ceasului, o singură scriere RTC și recitirea pentru confirmare chiar dacă ACK lipsește (nu scrie dacă ceasul este deja aliniat). Dacă citirea inițială nu reușește, nu se transmite `0x79`.
- Alternativ publică `SYNC` fără retain pe `<mqtt_prefix>/up/clock/sync`. Vezi rezultatul pe `<mqtt_prefix>/up/clock/result` și în log. Restricționează publicarea comenzilor prin ACL MQTT. Dacă scrierea nu se confirmă, nu există retry automat. Ceasul afectează timestampurile istoricului, nu pragurile, MOS sau calibrarea.

### Diagnostic RTC în 2.3.7

Setează `trace_clock_write: true` și `enable_clock_write: true` în `up_read`, apoi apasă o singură dată butonul RTC. Logul și rezultatul MQTT arată diferența semnată BMS − HA. Sub 30 s nu se trimite nicio scriere, nici cu trace activ. Logul arată `RTC TX`, `RTC RX`, validarea ACK și rezultatul recitirii. Nu există retry. Dezactivează `trace_clock_write` după test. Pragurile de protecție rămân doar în citire.

### Diferența ceasului în HA (2.3.8)

Senzorul **Diferență ceas BMS − HA** măsoară periodic deriva în secunde, chiar dacă scrierea RTC este dezactivată. Valoarea pozitivă înseamnă că BMS este înainte. Adaugă senzorul din dispozitivul MQTT în panoul dorit. `clock_timezone` trebuie să corespundă orei locale folosite de BMS.

Un timeout `system_capacity` privește blocul de parametri `0x2000–0x2050`, nu telemetria live. Add-on-ul reîncearcă numai blocul care nu a răspuns, fără a trimite comenzi de scriere.

### Test și restaurare OC2 din Home Assistant (2.3.9)

Numai pe banc, cu bateria izolată de încărcător și consumatori. Activează `enable_bench_param_test`, apoi în **Acumulator JBD** pornește switch-ul **Permite o scriere BMS (60 s)** și apasă butonul dorit: **Banc: restaurează OC2 la 180 A** sau **Banc: test OC2 încărcare 180 → 175 A**. Armarea expiră, se consumă la o încercare și se pierde la deconectarea MQTT. Folosește MQTT autentificat și limitează dreptul de publicare pe topicurile de comandă.

Restaurarea cere treapta 1 = 150 A și OC2 inițial = 175 A. O singură comandă este trimisă; restul blocului Performance trebuie să rămână identic la recitire. Verifică `Test OC2` în log și valoarea actualizată în HA, apoi dezactivează `enable_bench_param_test`. Nu este necesar ES-UP pentru restaurarea confirmată. Dacă operația e neconfirmată, nu repeta și nu reconecta până nu ai verificat setările.

### Ritmul de citire

`publish_interval: 1` țintește un cadru live pe secundă. Un timeout sau citirea unui alt bloc poate întârzia ciclul; portul are un singur proprietar. Pragurile configurației se citesc la pornire și la circa 15 minute cu `read_parameters: true`; alarmele și protecțiile **active** rămân în cadrul live. Add-on-ul citește intervalele fixe JBD `0x78` din capturi, nu folosește un număr arbitrar de registre și nu presupune că limita Modbus FC03 se aplică funcției proprietare. `Putere baterie` este puterea instantanee calculată din tensiune și curent, nu energie acumulată.

### Identificare acumulator și BMS

Cu `read_parameters: true`, blocurile System se citesc la pornire și apoi la aproximativ 6 ore. Panoul MQTT arată modelul extras din codul BMS, seriile, codul de bare, datele de fabricație și câmpurile System validate. Câmpurile de text invalide și datele necompletate nu sunt publicate. Seriile sunt publicate către brokerul configurat; nu distribui loguri sau capturi cu identificatori dacă nu este necesar. Pragurile Performance rămân la 15 minute. SoC-ul live rămâne în cadrul rapid. Scrierea SoC nu este activată: capturile confirmă citirea SoC, nu registrul sau efectele scrierii.

### Corecție SoC ±5 puncte (2.3.10, numai pe banc)

Cu bateria izolată și `enable_bench_param_test: true`, armează switch-ul 60 s și apasă o singură dată butonul SoC +5 sau −5. Se citește SoC live și se scrie numai registrul capturat `2006–2008`; BMS recalculează capacitatea rămasă. Se recitesc SoC și Ah. Fără retry automat. Verifică logul `Corecție SoC`, inclusiv valorile înainte/după. Pentru revenire, armează din nou și folosește butonul invers; acesta operează față de SoC curent, deci nu garantează revenirea exactă la valoarea inițială. Nu folosi SoC ajustat ca dovadă a energiei reale. Dacă este neconfirmat verifică valorile BMS înainte de orice acțiune. MQTT trebuie protejat prin autentificare și ACL, inclusiv topicul de armare și comandă.
