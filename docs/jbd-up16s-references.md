# JBD UP16S015 — referințe de protocol și verificare locală

Acesta este un rezumat propriu, cu trimiteri la reviziile consultate, nu o copie a documentelor terțe. „Local” înseamnă capturile ES-UP și HAOS din testele acestui proiect pe UP16S015, 9S, RS485-2, 19200 8N1. Un exemplu de alt firmware sau alt port nu schimbă automat profilul testat.

## Surse

| Sursă | Contribuție și limitări |
|---|---|
| [dmitrych5 — protocol Eco-Worthy/JBD UP16S, revizia `ae4c9b4`](https://gist.github.com/dmitrych5/e2fa4ef16b0b483808e4f4089846d0d0/ae4c9b47547418f9454a11f4fd8f6ddd7c9f89b6) | Include explicit UP16S010 și UP16S015, inclusiv firmware 12.1.7. Documentează telemetria, blocurile de parametri, data/ora și alte funcții. Setările de port din gist (de exemplu RS485-1 la 9600) nu înlocuiesc testul nostru pe RS485-2. |
| [dmitrych5 — comentariul despre UART](https://gist.github.com/dmitrych5/e2fa4ef16b0b483808e4f4089846d0d0?permalink_comment_id=5950113) | Distinge UART-ul ecranului de UART-ul modulului Wi-Fi/Bluetooth. Relatarea despre redirecționarea către slave este specifică configurației testate acolo; comportamentul Bluetooth nu este confirmat în comentariu. |
| [PhracturedBlue — protocol Eco-Worthy, revizia `9547d26`](https://gist.github.com/PhracturedBlue/7ef619594eaa4c27f4ff068b461865b8/9547d26ad83453d1c0fb6108b0f2d7f317dd3d14) | Referință UP16S010 pe 13.2.4. Aceeași cerere live, dar exemplul de răspuns are 162 octeți de payload, nu 140 ca la noi. Nu e un al doilea test pe unitatea noastră. |
| [daniel-sullivan — documentație Go interpack](https://pkg.go.dev/github.com/daniel-sullivan/srne-solar-controller/bms/interpack#hdr-Physical_Bus_and_Topology), [sursa `0ffa457`](https://github.com/daniel-sullivan/srne-solar-controller/blob/0ffa4575b46a5ed0adf08a057d855019d9fe08fc/bms/interpack/doc.go) | În acest repo ne interesează numai pachetul JBD `bms/interpack`, nu invertorul. Documentează RS485 inter-pack la 19200 8N1, cereri `0x45` de 10 octeți și răspunsuri de 126 octeți de la slave în configurația lor. Confirmă și formatul `0x78` și câteva câmpuri de configurare. |
| [syssi/esphome-jbd-bms — driver UP](https://github.com/syssi/esphome-jbd-bms/tree/a2a3bbf4871c1bc94174782d62189e219db9295c/components/jbd_bms_up), [decodorul UP Pack](https://github.com/syssi/esphome-jbd-bms/blob/a2a3bbf4871c1bc94174782d62189e219db9295c/components/jbd_bms_up_pack/jbd_bms_up_pack.cpp) | Referință executabilă pentru încadrare, CRC, decodare și teste. Componentele `jbd_bms_up*` sunt cele relevante pentru `0x78`; documentația `DD/A5` clasică este pentru alt protocol. |

## Ce este confirmat și ce trebuie schimbat

- **`0x45` pasiv:** formatul cererilor inter-pack descrise în pachetul Go coincide cu cadrele locale de 10 octeți. `0x0054` este parte din antetul cererii, nu contorul de cicluri. Nu am observat local răspunsurile de 126 octeți; adresele cererilor nu sunt inventarul bateriilor instalate.
- **`0x78` activ:** aceeași încadrare în surse și local: antet de 8 octeți (adresă, funcție, început, sfârșit, lungime payload), date și CRC-16/Modbus little-endian. Verificarea CRC nu identifică singură profilul; lungimile diferă între variante.
- **Curent `0x78`:** gist-urile și decodorul ESPHome folosesc `uint32` big-endian la octeții **12–15 ai cadrului** (offset **4** în payload), cu `(raw − 300000) / 100 A`. Înainte de 2.3.0, codul expunea numai cuvântul inferior. De exemplu, `00 04 91 E5` din captura locală înseamnă `299493`, adică **−5,07 A**. Offsetul empiric de `37856` este `300000 − 4 × 65536`; a funcționat doar cât timp cuvântul superior a rămas `0x0004`. Din 2.3.0, senzorul Current folosește câmpul complet; testele automate acoperă semnul negativ, zero și pozitiv, fără o calibrare nouă.
- **Temperaturi:** decodorul ESPHome confirmă scala de la telemetria UP `0x78`, `(raw − 500) / 10 °C`, pentru temperaturile MOS și ambient. Nu aplica automat scala documentată pentru `0x45` la `0x78` sau invers.
- **Cadre `0x79` la pornirea ES-UP:** documentația gist identifică blocul `0x2800` drept dată/oră. Aceasta explică structura observată, nu validează scrierea altor parametri și nu dovedește un mecanism de autentificare.

## Blocuri locale de citire

| Etichetă | Interval | Payload local | Utilizare |
|---|---|---:|---|
| Realtime | `0x1000–0x10A0` | 140 B | Telemetrie; profil validat local pentru 9 celule |
| Performance | `0x1800–0x1900` | 208 B | Praguri de alarmă și protecție; primele câmpuri OVP sunt confirmate și de sursa Go |
| System / PACK | `0x1C00–0x1CA0` | 134 B | Configurație pack; sursa Go confirmă offseturile payload 4/6 pentru pragurile de balans și 12 pentru tensiunea de încărcare completă |
| System / capacitate | `0x2000–0x2050` | 64 B | Capacități; compară câmpurile cu exportul ES-UP înainte de extinderea decodorului |

Extinderea decodorului se face pe câmpuri comparate cu capturile locale și exporturile ES-UP, fără a copia în Git capturi cu identificatori hardware. Scrierea rămâne în afara acestei documentații de implementare: un ACK nu dovedește că nu s-au schimbat și alte setări.

## Comparație pentru proba de scriere RTC

Driverul ESPHome UP construiește același antet de 8 octeți și CRC Modbus (octet inferior primul), scrie cadrul complet și face `flush()` înainte să elibereze pinul de direcție, dacă există. Add-on-ul face acum și el `flush()`; adaptorul USB gestionează direcția, fără configurare GPIO. ESPHome validează încadrarea/CRC și distribuie datele; add-on-ul verifică suplimentar antetul, lungimea ACK și recitește ceasul. Pentru identificatorul RTC folosim `24 4A 42 44` din captura locală cu ACK valid, nu `11 4A 42 44` din exemplul gist. Pachetul Go este o referință de citire, nu o validare a scrierilor. Referințele nu confirmă pe unitatea locală scrierea unui prag OV al pachetului cu 100 mV.
