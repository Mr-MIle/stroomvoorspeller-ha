# Stroomvoorspeller voor Home Assistant

De Nederlandse day-ahead stroomprijzen van [stroomvoorspeller.nl](https://stroomvoorspeller.nl) als sensoren in Home Assistant. Je kiest je leverancier, en de integratie rekent de prijs uit die jij betaalt: beursprijs plus de opslag van je leverancier plus energiebelasting, inclusief btw.

*English: Dutch day-ahead electricity prices from stroomvoorspeller.nl, with the all-in price for your own supplier. No account or API key needed.*

Geen account, geen API-sleutel, geen extra Python-pakketten. Werkt vanaf Home Assistant 2025.3.

> **Versie 0.6.** Een kaart voor je dashboard, vaste prijzen voor vandaag en morgen, de voorspelling voor de 6 dagen daarna, de signalen "goedkoop nu" en "wachten loont", twee acties (goedkoopste blok en laadplan) en een koppeling voor je thuisbatterij.

## Installeren

**Via de Marketplace:**

1. Ga naar *Instellingen → Marketplace* en zoek "Stroomvoorspeller". Heb je een Home Assistant van vóór 2026.11, dan heet de Marketplace nog HACS en staat die in de zijbalk.
2. Installeer de integratie en herstart Home Assistant.

Vind je hem niet? Voeg de repository dan zelf toe: `https://github.com/Mr-MIle/stroomvoorspeller-ha`, type *Integration*. Dat doe je in de Marketplace via *Via link toevoegen*, en in HACS via het menu rechtsboven (⋮) → *Custom repositories*.

**Handmatig:** kopieer de map `custom_components/stroomvoorspeller` naar `config/custom_components/` en herstart.

## Instellen

*Instellingen → Apparaten en diensten → Integratie toevoegen → Stroomvoorspeller.*

Kies je leverancier uit de lijst (ongeveer 30 dynamische contracten), of kies "Eigen opslag invullen" en vul je opslag per kWh zonder btw in. Later wisselen kan via *Configureren*; de sensoren rekenen dan meteen opnieuw.

## Dashboardkaart

De kaart zit in de integratie, dus je hoeft er niets bij te installeren. Je ziet de vaste prijzen als doorgetrokken lijn en de voorspelling als stippellijn, met een grijze band voor de onzekerheid. De kleur laat zien of een uur goedkoop of duur is, vergeleken met het gemiddelde van de afgelopen 7 dagen. Wijs een uur aan (of tik erop) voor de prijs van dat uur.

1. Open je dashboard, klik op het potlood en kies *Kaart toevoegen*.
2. Zoek "Stroomvoorspeller".
3. Kies hoeveel dagen je wilt zien, van 3 tot 7.

Of in YAML:

```yaml
type: custom:stroomvoorspeller-card
days: 4
```

Zie je de kaart niet na een update? Herstart Home Assistant en ververs daarna de pagina in je browser. In de app helpt afsluiten en opnieuw openen.

De voorspelling loopt tot 6 dagen na de laatste vaste prijs. Vóór ongeveer 13:00 zijn de prijzen van morgen er nog niet, en dan is een grafiek van 7 dagen een paar uur korter.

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
| Verwachte prijs morgen | Daggemiddelde voor morgen: de vaste prijs als die er is, anders de voorspelling (attribuut `source`) |
| Prijsverwachting | Verwacht daggemiddelde voor de eerste dag zonder vaste prijzen, met per dag en per uur de verwachting en de onzekerheidsband |
| Volgende negatieve periode | Begintijd van de eerstvolgende reeks uren met een negatieve beursprijs, met eind en aantal uren |
| Goedkoop nu (aan/uit) | Aan als het prijsniveau van dit uur `cheap`, `very_cheap` of `negative` is |
| Wachten loont (aan/uit) | Aan als een voorspeld uur in de komende dagen duidelijk goedkoper is dan het goedkoopste uur met een vaste prijs |
| Data bijgewerkt | Wanneer stroomvoorspeller.nl het bestand maakte |

Heb je je thuisbatterij gekoppeld via de site, dan komen er sensoren voor je besparing bij. Zie [Batterij koppelen](#batterij-koppelen).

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

## Voorspelling en "wachten loont"

De voorspelling komt uit het model van stroomvoorspeller.nl en loopt 6 dagen verder dan de vaste prijzen. Het is een schatting met een onzekerheidsband (`low` en `high`), geen vaste prijs. Stuur apparaten op de vaste prijzen; gebruik de voorspelling om te plannen over meerdere dagen.

**Wachten loont** vergelijkt het goedkoopste uur dat nog komt (vaste prijzen) met het goedkoopste voorspelde uur. Hij staat pas aan als dat voorspelde uur goedkoper is, ook als je de bovenkant van de band neemt, en het verschil minstens 1 cent per kWh is zonder btw. Dat is bewust voorzichtig: hij gaat liever te weinig aan dan te vaak. Het attribuut `probably_cheaper_later` rekent met de verwachte prijs zelf en staat dus vaker aan.

Voorbeeld: een thuisaccu alleen vanaf het net laden als wachten niet loont.

```yaml
condition:
  - condition: state
    entity_id: binary_sensor.stroomvoorspeller_wachten_loont
    state: "off"
```

**Volgende negatieve periode** kijkt alleen naar de vaste prijzen. Het attribuut `forecast_probable_start` geeft het eerste voorspelde uur met minstens 50% kans op een negatieve prijs.

De grote lijsten (`today`, `tomorrow`, `days`, `hours` enzovoort) staan niet in je database, zodat die niet volloopt.

## Acties

Twee acties rekenen een plan uit en geven het antwoord terug (*response*). Ze gebruiken alleen vaste day-ahead-prijzen en dezelfde regels als de [blueprints](https://stroomvoorspeller.nl/home-assistant) op de site: nooit een uur dat al voorbij is, en wachten zolang de prijzen tot je deadline nog niet bekend zijn (die van morgen komen rond 13:00). Is er bijna geen tijd meer, dan zeggen ze toch "nu".

`ready_by` is een tijd (`"07:00"`, de eerstvolgende keer) of een datum met tijd (`"2026-12-24 18:00"`).

**`stroomvoorspeller.cheapest_block`**: het goedkoopste aaneengesloten blok voor een vaatwasser, wasmachine of droger. Geeft onder meer `status` (`start_now`, `wait` of `no_block`), `start`, `end` en `average_price`.

```yaml
triggers:
  - trigger: time_pattern
    minutes: "0"
    seconds: "10"
actions:
  - action: stroomvoorspeller.cheapest_block
    data:
      duration: 2
      ready_by: "07:00"
    response_variable: blok
  - if: "{{ blok.start_now }}"
    then:
      - action: switch.turn_on
        target:
          entity_id: switch.vaatwasser
```

Let op: na de start rekent de actie het uur erna opnieuw en kan ze weer "nu" zeggen. Zorg dat het apparaat maar één keer per cyclus start, bijvoorbeeld met een `input_boolean` die je aanzet als hij gevuld is en die de automatisering na de start uitzet (zoals de blueprint goedkoopste-blok doet).

**`stroomvoorspeller.charging_plan`**: de goedkoopste losse uren om een auto of thuisaccu te laden. Je geeft `energy` (kWh erbij) en `power` (kW). Geeft onder meer `charge_now`, de gekozen uren met prijs en kWh, en `estimated_cost`.

Dit voorbeeld laadt een auto met een accu van 60 kWh tot 80%. Het kijkt elk uur opnieuw en vraagt alleen wat er nog bij moet.

```yaml
triggers:
  - trigger: time_pattern
    minutes: "0"
    seconds: "10"
conditions:
  - condition: template
    value_template: "{{ is_number(states('sensor.auto_accu')) }}"
actions:
  - action: stroomvoorspeller.charging_plan
    data:
      energy: "{{ [(80 - states('sensor.auto_accu') | float) / 100 * 60, 0] | max }}"
      power: 11
      ready_by: "07:00"
    response_variable: plan
  - action: "{{ 'switch.turn_on' if plan.charge_now else 'switch.turn_off' }}"
    target:
      entity_id: switch.laadpaal
```

Vul bij `energy` geen vast getal in als je elk uur opnieuw rekent. De actie weet niet wat er al geladen is, en laadt dan te lang door. Heb je geen sensor met de accustand, gebruik dan de blueprint [Auto laden](https://stroomvoorspeller.nl/home-assistant#bp-auto). Die werkt met een vast aantal kWh.

## Batterij koppelen

> **Alleen als je je batterij koppelt.** De sensoren in dit hoofdstuk verschijnen pas als je op stroomvoorspeller.nl een koppelcode hebt gemaakt en die in Home Assistant hebt ingevuld. Koppel je niets, dan merk je hier niets van en stuurt de integratie geen meterstanden.

Wil je zien wat je thuisbatterij bespaart? Maak op [stroomvoorspeller.nl/batterij-besparing](https://stroomvoorspeller.nl/batterij-besparing) een koppelcode en vul die in via *Configureer → Mijn batterij koppelen*. Kies daarna de tellers voor stroom van het net, stroom naar het net, geladen en ontladen. Staat je Energie-dashboard goed, dan zijn ze al ingevuld.

De integratie stuurt bij het koppelen de laatste 9 dagen en daarna elke nacht de vorige dag: tellerstanden per kwartier en, als je die kiest, de laadtoestand. Verder niets. Na het koppelen krijg je deze sensoren erbij:

| Sensor | Wat |
|---|---|
| Batterij bespaard gisteren | Wat je batterij gisteren bespaarde, in euro. 's Nachts is hij een paar uur onbekend, tot de dag is uitgerekend |
| Batterij bespaard deze maand | De som van de hele dagen tot en met gisteren. Op de 1e zie je dus nog de vorige maand |
| Batterijgegevens verstuurd tot | De laatste stand die op de site staat |

Een minbedrag betekent dat de batterij je die dag geld kostte. Dat kan: laadt hij vandaag goedkoop en ontlaadt hij morgen, dan staan de kosten bij vandaag en de opbrengst bij morgen. Kijk daarom liever naar de maand dan naar één dag.

Home Assistant rekent de besparing zelf uit, met hetzelfde model als de site, de kwartierprijzen van de beurs en de tarieven van je leverancier. Er gaan geen extra gegevens naar buiten. Goed om te weten:

- De berekening is nieuw en nog niet met een echte batterij nagekeken. Klopt er iets niet, meld het dan bij de [issues](https://github.com/Mr-MIle/stroomvoorspeller-ha/issues).
- Er wordt gerekend zonder salderen, ook voor dagen vóór 2027.
- Heb je een eigen opslag ingevuld, dan telt voor teruglevering het gemiddelde van alle leveranciers.
- Op de site kun je een andere leverancier kiezen. Dan wijkt het bedrag af.
- Stuurt je leverancier de batterij aan voor de onbalansmarkt, dan zit die vergoeding er niet in.

De grafieken per dag en per uur staan op de site. Met de knop *Batterijgegevens nu versturen* hoef je niet tot de nacht te wachten.

Stoppen doe je met *Batterij loskoppelen*; wat al verstuurd is, wis je op de site.

## Van de YAML-koppeling overstappen

Gebruik je nu de REST-sensor van [stroomvoorspeller.nl/home-assistant](https://stroomvoorspeller.nl/home-assistant)? Die blijft werken; je hoeft niets weg te halen. Wil je over: installeer de integratie, zet je automatiseringen om naar de nieuwe sensoren en haal daarna de `rest:`- en `template:`-blokken uit je `configuration.yaml`. De [overstapgids](https://stroomvoorspeller.nl/home-assistant#overstappen) laat per sensor zien wat de nieuwe is.

De blueprints van de site werken met beide: kies bij *Databron* de sensor *Prijs nu*. Heb je ze vóór 30 december 2026 geïmporteerd, importeer ze dan opnieuw. De oude versie kan de sensor van de integratie niet lezen.

## Hoe vaak haalt hij op?

Eén bestand ([`ha-v2.json`](https://stroomvoorspeller.nl/data/ha-v2.json)), elk uur. Tussen 12:45 en 15:00 elk kwartier tot de prijzen van morgen binnen zijn. Dat is ongeveer 25 keer per dag. De prijs per uur wordt lokaal bijgewerkt, zonder opnieuw op te halen.

Zonder batterijkoppeling stuurt de integratie geen gegevens over jou of je installatie mee. Alleen de user-agent (`HomeAssistant/<versie> stroomvoorspeller-ha/<versie>`), zodat ik kan tellen hoeveel installaties er zijn.

## Let op

- De all-in prijs is een indicatie: beursprijs + opslag + energiebelasting, maal btw. Vaste kosten, netbeheer en de vermindering energiebelasting zitten er niet in.
- De opslagen per leverancier komen van [stroomvoorspeller.nl/aanbieders](https://stroomvoorspeller.nl/aanbieders). Klopt die van jou niet, vul dan je eigen opslag in.

## Licentie

Code: MIT, zie [LICENSE](LICENSE). Prijsdata: CC-BY 4.0, stroomvoorspeller.nl.

Vragen of fouten: [issues](https://github.com/Mr-MIle/stroomvoorspeller-ha/issues).
