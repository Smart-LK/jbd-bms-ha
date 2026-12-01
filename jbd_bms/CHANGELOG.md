# JBD BMS MQTT HA Addon - Changelog

## [2.3.10]
- Test opt-in SoC ±5 puncte pe banc, folosind comanda capturată și recitire SoC/capacitate.

## [2.3.9]
- Identificare BMS/pachet și parametri System citiți la pornire, apoi la șase ore.
- Restaurare OC2 la 180 A din HA, cu switch de armare temporară. Intervale live configurabile până la 1 s, parametri la 15 min și putere instantanee.
- Citirile ratate de parametri sunt logate la DEBUG; WARNING după trei eșecuri consecutive, limitat la unul pe bloc la cinci minute. Confirmările și erorile de scriere rămân neschimbate.

## [2.3.8]
- Include proba opt-in de scriere OC2 (numai pe banc), cu log TX/RX și recitirea blocului Performance.
- Senzor HA pentru diferența ceasului, inclusiv fără scriere activată. Blocurile de parametri eșuate sunt recitite separat.

## [2.3.7]
- Afișează diferența RTC BMS − HA înainte de sincronizare. Sub 30 s nu scrie, nici cu trace activ.

## [2.3.6]
- Diagnostic RTC TX/RX opțional, inclusiv cadre respinse, și flush serial după transmisie.

## [2.3.5]
- Recitește RTC chiar dacă răspunsul de scriere lipsește; nu rescrie și evită scrierea dacă ceasul este deja aliniat.

## [2.3.4]
- Rotunjire opțională a valorilor numerice din payload-ul MQTT și scriere RTC explicită, cu recitire; ambele opțiuni sunt oprite implicit.

## [2.3.3]
- Precizie de afișare prin MQTT Discovery: celule 3 zecimale, alte tensiuni în V 1, restul unităților suportate 0. Valorile MQTT nu sunt rotunjite.

## [2.3.2]
- Praguri și stări pentru pachet, supracurent și SoC, plus limite raportate de BMS și nume MQTT în română. Citire exclusivă.

## [2.3.1]
- Publicare configurabilă până la 16 celule, statistici și praguri de tensiune/temperatură; alarme și protecții live ca senzori binari.

## [2.3.0]
- Publică `Current` în amperi din câmpul UP de 32 biți; păstrează `Current raw` pentru diagnostic.

## [2.2.0]
- Adaugă sondele NTC, temperatura minimă, MOS și ambient, plus log de pornire și confirmarea primului răspuns valid în up_read.

## [2.1.0]
- Adaugă `up_read`: telemetrie UP16S015 și subset de parametri prin cereri 0x78 fixate, cu CRC verificat și MQTT Discovery. Fără 0x79.

## [2.0.1]
- Elimină spațiile de la capetele căilor portului serial din configurare.

## [2.0.0]
- Versiune de diagnostic pasiv: captură RX fără MQTT sau publicare cadre brute 0x45. Fără comenzi seriale.
- Structură HAOS cu repository.yaml și add-on separat.

## [1.7.0] - 2026-05-04

### Rescris complet - Protocol DD/A5/77 standard

#### Fixed (bug-uri critice eliminate)
- **CURENTUL ERA COMPLET GRESIT** in toate versiunile anterioare:
  - v1.6.x citea `data[6:8]` = Nominal Capacity (nu Current!)
  - Aplica `CURRENT_OFFSET=37403` si `CURRENT_SCALE=114.2` inventate
  - Rezultat: 7.64A in HA vs 4.1A pe display BMS (1.86x eroare)
- Protocol schimbat de la proprietar `0x78` (Modbus-like) la **DD/A5/77 standard**
- Checksum: `(~sum + 1) & 0xFFFF` conform protocol (verificat cu exemplele din PDF)

#### Added
- **READ 0x03** complet conform protocol:
  - Curent: `signed int16 big-endian`, unit `10mA`, pozitiv=incarcare
  - Formula: `current_A = struct.unpack('>h', data[2:4])[0] / 100.0`
  - Toate campurile: voltage, current, power, SoC, capacitate, cicluri
  - Data productie (format packed 2-byte JBD)
  - Balance status (bit per celula)
  - Status protectie (16 biti, 13 definiti)
  - Versiune software (nibble high.nibble low)
  - Status FET (bit0=CHG, bit1=DSG)
  - Temperaturi NTC (unit 0.1K absolut -> Celsius)
- **READ 0x04** - tensiuni individuale celule (unit mV, big-endian unsigned)
  - cell_min_mv, cell_max_mv, cell_delta_mv, cell_avg_mv
  - Senzori HA per celula (C01..C09)
- **READ 0x05** - versiune hardware (ASCII string, citit la startup)
- **WRITE 0xE1** - control MOS (DD 5A E1 02 00 XX CHK_H CHK_L 77)
  - XX=0x00: release all (normal)
  - XX=0x01: CHG off
  - XX=0x02: DSG off
  - XX=0x03: both off
- Binary sensors pentru **toti biti de protectie** (13 protectii definite)
- Senzori diagnostici: hardware_version, software_version, production_date

#### Changed
- Baud rate default: 9600 (standard protocol; daca BMS e la alta rata, schimba in config)
- Frame parser cu resync pe 0xDD + verificare stop byte 0x77
- Checksum non-fatal (log warning, nu rejecteaza date)
- Reconectare automata serial dupa 5 erori consecutive

---

## [1.6.3] - 2026-05-04
- Fix CURRENT_SCALE 114.2 -> 212.8 (paliativ, eliminat in v1.7.0)

## [1.6.2] - 2026-05-03
- serial_port_by_id

## [1.6.0] - 2026-05-02
- Config din /data/options.json

## [1.5.0] - 2026-05-01
- Control MOS DD A5

## [1.0] - 2026-05-01
- Versiune initiala
