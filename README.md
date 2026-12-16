# Stroomvoorspeller voor Home Assistant

De Nederlandse day-ahead stroomprijzen van [stroomvoorspeller.nl](https://stroomvoorspeller.nl) als sensoren in Home Assistant. Je kiest je leverancier, en de integratie rekent de prijs uit die jij betaalt: beursprijs plus de opslag van je leverancier plus energiebelasting, inclusief btw.

*English: Dutch day-ahead electricity prices from stroomvoorspeller.nl, with the all-in price for your own supplier. No account or API key needed.*

Geen account, geen API-sleutel, geen extra Python-pakketten.

> **Versie 0.1.** Dit is de eerste versie, met de prijzen van vandaag en morgen. De voorspelling voor de dagen daarna en acties zoals "goedkoopste blok" komen in de volgende versies.

## Installeren

**Via HACS (custom repository)**, tot de integratie in de standaardlijst van HACS staat:

1. HACS → menu rechtsboven (⋮) → *Custom repositories*.
2. Repository `https://github.com/Mr-MIle/stroomvoorspeller-ha`, type *Integration*.
3. Zoek "Stroomvoorspeller", installeer en herstart Home Assistant.

**Handmatig:** kopieer de map `custom_components/stroomvoorspeller` naar `config/custom_components/` en herstart.

## Instellen

*Instellingen → Apparaten en diensten → Integratie toevoegen → Stroomvoorspeller.*

Kies je leverancier uit de lijst (ongeveer 30 dynamische contracten), of kies "Eigen opslag invullen" en vul je opslag per kWh zonder btw in. Later wisselen kan via *Configureren*; de sensoren rekenen dan meteen opnieuw.

## Sensoren

| Sensor | Wat |
|---|---|
| Prijs nu | All-in prijs dit uur, in €/kWh, met jouw opslag |
| Beursprijs nu | Kale EPEX-prijs dit uur |
| Prijsniveau | `negative`, `very_cheap`, `cheap`, `normal`, `pricey` of `very_pricey`, ten opzichte van het gemiddelde van de afgelopen 7 dagen |
| Gemiddelde prijs vandaag / morgen | All-in daggemiddelde |
| Goedkoopste uur vandaag / morgen | Begintijd, met de prijs als attribuut |
| Duurste uur vandaag / morgen | Begintijd, met de prijs als attribuut |
| Negatieve uren vandaag / morgen | Aantal uren met een beursprijs onder nul |
| Data bijgewerkt | Wanneer stroomvoorspeller.nl het bestand maakte |

De sensoren voor morgen zijn "onbekend" tot de prijzen binnen zijn, meestal rond 13:00.

**Prijs nu** heeft de volledige uurlijsten als attributen:

- `today` en `tomorrow`: per uur `start`, `end`, `market`, `all_in` en `level`.
- `raw_today`, `raw_tomorrow` en `current_price`: het formaat dat laadplanners als [EV Smart Charging](https://github.com/jonasbkarlsson/ev_smart_charging) verwachten. Kies deze sensor daar als prijssensor.

Voorbeeld: de prijs van 18:00 vandaag in een template.

```jinja
{{ state_attr('sensor.stroomvoorspeller_prijs_nu', 'today')
   | selectattr('start', 'search', 'T18:00')
   | map(attribute='all_in') | first }}
```

De entiteitsnamen hangen af van de taal van je Home Assistant (`prijs_nu` of `price_now`).

## Van de YAML-koppeling overstappen

Gebruik je nu de REST-sensor van [stroomvoorspeller.nl/home-assistant](https://stroomvoorspeller.nl/home-assistant)? Die blijft werken; je hoeft niets weg te halen. Wil je over: installeer de integratie, zet je automatiseringen om naar de nieuwe sensoren en haal daarna de `rest:`- en `template:`-blokken uit je `configuration.yaml`. De blueprints van de site werken met beide.

## Hoe vaak haalt hij op?

Eén bestand ([`ha-v2.json`](https://stroomvoorspeller.nl/data/ha-v2.json)), elk uur. Tussen 12:45 en 15:00 elk kwartier tot de prijzen van morgen binnen zijn. Dat is ongeveer 25 keer per dag. De prijs per uur wordt lokaal bijgewerkt, zonder opnieuw op te halen.

De integratie stuurt geen gegevens over jou of je installatie mee. Alleen de user-agent (`HomeAssistant/<versie> stroomvoorspeller-ha/<versie>`), zodat ik kan tellen hoeveel installaties er zijn.

## Let op

- De all-in prijs is een indicatie: beursprijs + opslag + energiebelasting, maal btw. Vaste kosten, netbeheer en de vermindering energiebelasting zitten er niet in.
- De opslagen per leverancier komen van [stroomvoorspeller.nl/aanbieders](https://stroomvoorspeller.nl/aanbieders). Klopt die van jou niet, vul dan je eigen opslag in.

## Licentie

Code: MIT, zie [LICENSE](LICENSE). Prijsdata: CC-BY 4.0, stroomvoorspeller.nl.

Vragen of fouten: [issues](https://github.com/Mr-MIle/stroomvoorspeller-ha/issues).
