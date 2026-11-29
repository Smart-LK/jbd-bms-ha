# JBD BMS MQTT — diagnostic cablat pe HAOS

Versiunea **2.0.0** ascultă RS485 fără să transmită. Capturează octeți sau publică prin MQTT numai cadre brute `0x45` de 10 octeți cu CRC Modbus valid. Nu publică tensiuni, curent, SoC sau comenzi MOS: codul disponibil nu demonstrează decodarea acestora pe RS485-2. Nici adresa unui cadru `0x45` nu dovedește prezența unui acumulator la acea adresă.

## Prima probă pe Dell Wyse

1. În HAOS, adaugă `https://github.com/Smart-LK/jbd-bms-ha#arena/6dd5d447-jbd-bms-ha` în **Settings → Add-ons → Add-on Store → ⋮ → Repositories**. Sufixul `#arena/...` selectează ramura publicată; URL-ul fără sufix folosește ramura implicită. Oprește vechiul add-on local ca să eliberezi portul, apoi instalează 2.0.0 din acest depozit. Dacă HA afișează deja 7.1.0, 2.0.0 nu va fi oferită ca upgrade. Salvează setările înainte de dezinstalare/reinstalare.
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
