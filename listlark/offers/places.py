"""Where the user can work, chosen in plain words instead of regular expressions.

The page offers a few simple choices, kept in the setting `search.location_choices`:

    {"country": "PT", "remote_home": true, "remote_region": true, "remote_world": true, "cities": ["Lisbon", "Porto"]}

    country         the country the user lives in (an ISO code of the table below)
    remote_home     remote offers that can be done from that country
    remote_region   also remote offers open to the whole region around it ("Remote - Europe", "EMEA")
    remote_world    also remote offers open to anyone, anywhere ("Worldwide")
    cities          on-site and hybrid offers fit in these cities (free text: any city, in any spelling)

`build_profile` turns them into the profile of regular expressions that `listlark.offers.location` reads from
`search.location`: the classifier only ever reads that profile, whether it was built here or written by hand, and
asks this table no more than whether a place says it is in the user's country or in another (`says_home`,
`is_elsewhere`).
A profile built here carries `from_choices` (the version of this builder); one without it was written by hand and is
never replaced without the user asking (see `listlark.server.api_settings_v1`).

Any remote box means remote offers from the home country fit too: a region or the whole world includes it. With none
of them, only the cities count (`remote_wanted`: false).

The same choices fill in where the Google and LinkedIn searches look (`search_parameters`), for every one of those
settings the user has left empty: a value written in the settings file is the user's own and always wins
(`source_setting`).

The table of countries is knowledge, not a preference: the names each country goes by in English, German, Spanish and
its own language, other usual spellings, its main cities with their names in other languages, its region and the UTC
offsets of its working day. Demonyms are left out on purpose: in a job description they are nearly always the name of
a language ("fluent in Portuguese"), not a place.
"""

import re
from collections import namedtuple

from .. import config
from ..errors import ListlarkError
from ..text import norm

BUILDER = 1                     # the version of the profiles built here, stored in each as `from_choices`
MAX_CITIES = 20
MAX_CITY_LENGTH = 80
LANGUAGES = ("en", "de", "es")  # the languages the names of the countries are listed in

EUROPE, LATIN_AMERICA, NORTH_AMERICA, ASIA_PACIFIC, MIDDLE_EAST_AFRICA = (
    "europe", "latin_america", "north_america", "asia_pacific", "middle_east_africa")
REGIONS = (EUROPE, LATIN_AMERICA, NORTH_AMERICA, ASIA_PACIFIC, MIDDLE_EAST_AFRICA)

Country = namedtuple("Country", "code region utc language en de es local also cities")

# code, region, (lowest, highest standard UTC offset), main language (as Google's searches write it), English,
# German and Spanish names, the names in its own language and other usual spellings ("|" between names), and its
# main cities: ";" between cities, "|" between the names of one city (its English name first). States and provinces
# go with the cities, so that "Round Rock, Texas" is known to be in the United States (those of _STATES are added).
_TABLE = (
    # ---------- Europe ----------
    ("AD", EUROPE, (1, 1), "ca", "Andorra", "Andorra", "Andorra", "Andorra", "", "Andorra la Vella"),
    ("AL", EUROPE, (1, 1), "sq", "Albania", "Albanien", "Albania", "Shqipëria|Shqipëri", "", "Tirana|Tiranë"),
    ("AM", EUROPE, (4, 4), "hy", "Armenia", "Armenien", "Armenia", "Հայաստան|Hayastan", "",
     "Yerevan|Erevan|Eriwan|Ereván"),
    ("AT", EUROPE, (1, 1), "de", "Austria", "Österreich", "Austria", "Österreich", "österreichweit",
     "Vienna|Wien|Viena; Graz; Linz; Salzburg|Salzburgo; Innsbruck"),
    ("AZ", EUROPE, (4, 4), "az", "Azerbaijan", "Aserbaidschan", "Azerbaiyán", "Azərbaycan", "", "Baku|Bakı|Bakú"),
    ("BA", EUROPE, (1, 1), "bs", "Bosnia and Herzegovina", "Bosnien und Herzegowina", "Bosnia y Herzegovina",
     "Bosna i Hercegovina", "Bosnia|Bosnien", "Sarajevo; Banja Luka"),
    ("BE", EUROPE, (1, 1), "nl", "Belgium", "Belgien", "Bélgica", "België|Belgique", "",
     "Brussels|Bruxelles|Brussel|Brüssel|Bruselas; Antwerp|Antwerpen|Anvers|Amberes; Ghent|Gent|Gand|Gante; "
     "Leuven|Louvain|Löwen|Lovaina; Liège|Luik|Lüttich|Lieja; Charleroi; Namur; Bruges|Brugge|Brujas|Brügge"),
    ("BG", EUROPE, (2, 2), "bg", "Bulgaria", "Bulgarien", "Bulgaria", "България|Balgariya", "",
     "Sofia|София|Sofía; Plovdiv; Varna"),
    ("BY", EUROPE, (3, 3), "be", "Belarus", "Belarus", "Bielorrusia", "Беларусь|Bielarus", "Weißrussland", "Minsk"),
    ("CH", EUROPE, (1, 1), "de", "Switzerland", "Schweiz", "Suiza", "Schweiz|Suisse|Svizzera|Svizra", "schweizweit",
     "Zurich|Zürich|Zuerich|Zúrich; Geneva|Genève|Genf|Ginebra|Ginevra; Basel|Bâle|Basilea; Bern|Berne|Berna; "
     "Lausanne|Lausana; Lucerne|Luzern|Lucerna; Lugano; Zug; Winterthur; St. Gallen|St Gallen|Sankt Gallen"),
    ("CY", EUROPE, (2, 2), "el", "Cyprus", "Zypern", "Chipre", "Κύπρος|Kypros|Kıbrıs", "",
     "Nicosia|Lefkosia|Λευκωσία; Limassol|Lemesos; Larnaca|Larnaka; Paphos"),
    ("CZ", EUROPE, (1, 1), "cs", "Czechia", "Tschechien", "Chequia", "Česko|Česká republika",
     "Czech Republic|Tschechische Republik|República Checa",
     "Prague|Praha|Prag|Praga; Brno|Brünn; Ostrava; Pilsen|Plzeň"),
    ("DE", EUROPE, (1, 1), "de", "Germany", "Deutschland", "Alemania", "Deutschland", "deutschlandweit|bundesweit",
     "Berlin|Berlín; Munich|München|Muenchen|Múnich; Hamburg|Hamburgo; Frankfurt|Frankfurt am Main|Fráncfort; "
     "Cologne|Köln|Koeln|Colonia; Stuttgart; Düsseldorf|Duesseldorf; Leipzig; Dresden|Dresde; "
     "Hanover|Hannover|Hanóver; Nuremberg|Nürnberg|Nuernberg|Núremberg; Bonn; Karlsruhe; Mannheim; Essen; Dortmund; "
     "Bremen; Heidelberg; Potsdam; Aachen|Aquisgrán; Freiburg; Münster|Muenster"),
    ("DK", EUROPE, (1, 1), "da", "Denmark", "Dänemark", "Dinamarca", "Danmark", "",
     "Copenhagen|København|Kobenhavn|Kopenhagen|Copenhague; Aarhus|Århus; Odense; Aalborg"),
    ("EE", EUROPE, (2, 2), "et", "Estonia", "Estland", "Estonia", "Eesti", "", "Tallinn; Tartu"),
    ("ES", EUROPE, (1, 1), "es", "Spain", "Spanien", "España", "España|Espanya|Espainia", "",
     "Madrid; Barcelona; Valencia|València; Seville|Sevilla; Zaragoza|Saragossa; Málaga; Bilbao|Bilbo; "
     "Alicante|Alacant; Palma|Palma de Mallorca; Las Palmas|Las Palmas de Gran Canaria; Murcia; Valladolid; Vigo; "
     "A Coruña|La Coruña|Corunna; Granada; San Sebastián|Donostia; Pamplona|Iruña; Santander; Córdoba; Gijón; "
     "Oviedo; Santa Cruz de Tenerife|Tenerife; Castellón|Castelló; Tarragona; Girona|Gerona; Salamanca; "
     "Santiago de Compostela; Cartagena; Cuenca; Mérida"),
    ("FI", EUROPE, (2, 2), "fi", "Finland", "Finnland", "Finlandia", "Suomi", "",
     "Helsinki|Helsingfors; Espoo; Tampere; Turku|Åbo; Oulu"),
    ("FR", EUROPE, (1, 1), "fr", "France", "Frankreich", "Francia", "France", "",
     "Paris|París; Lyon|Lión; Marseille|Marseilles|Marsella; Toulouse; Nice|Nizza|Niza; Nantes; Bordeaux|Burdeos; "
     "Lille; Strasbourg|Straßburg|Strassburg|Estrasburgo; Montpellier; Rennes; Grenoble; Sophia Antipolis; "
     "Aix-en-Provence"),
    ("GB", EUROPE, (0, 0), "en", "United Kingdom", "Vereinigtes Königreich", "Reino Unido", "United Kingdom",
     "UK|U.K.|Great Britain|Britain|GB|England|Scotland|Wales|Northern Ireland|Großbritannien|Grossbritannien|"
     "Schottland|Nordirland|Gran Bretaña|Inglaterra|Escocia|Gales|Irlanda del Norte",
     "London|Londres|Londra; Manchester; Birmingham; Edinburgh|Edimburgo; Glasgow; Bristol; Leeds; Liverpool; "
     "Cambridge; Oxford; Belfast; Cardiff; Newcastle|Newcastle upon Tyne; Sheffield; Nottingham; Brighton; Reading; "
     "Milton Keynes; Aberdeen; Leicester; Southampton"),
    ("GE", EUROPE, (4, 4), "ka", "Georgia", "Georgien", "Georgia", "საქართველო|Sakartvelo", "",
     "Tbilisi|Tiflis|Tbilissi"),
    ("GR", EUROPE, (2, 2), "el", "Greece", "Griechenland", "Grecia", "Ελλάδα|Ellada|Hellas", "",
     "Athens|Athína|Athina|Αθήνα|Athen|Atenas; Thessaloniki|Saloniki|Salonica|Tesalónica|Θεσσαλονίκη; Patras; "
     "Heraklion|Iraklio"),
    ("HR", EUROPE, (1, 1), "hr", "Croatia", "Kroatien", "Croacia", "Hrvatska", "", "Zagreb; Split; Rijeka; Osijek"),
    ("HU", EUROPE, (1, 1), "hu", "Hungary", "Ungarn", "Hungría", "Magyarország", "", "Budapest; Debrecen; Szeged"),
    ("IE", EUROPE, (0, 0), "en", "Ireland", "Irland", "Irlanda", "Éire", "",
     "Dublin|Dublín|Baile Átha Cliath; Cork; Galway; Limerick"),
    ("IS", EUROPE, (0, 0), "is", "Iceland", "Island", "Islandia", "Ísland", "", "Reykjavik|Reykjavík"),
    ("IT", EUROPE, (1, 1), "it", "Italy", "Italien", "Italia", "Italia", "",
     "Rome|Roma|Rom; Milan|Milano|Mailand|Milán; Turin|Torino|Turín; Naples|Napoli|Neapel|Nápoles; "
     "Florence|Firenze|Florenz|Florencia; Bologna|Bolonia; Venice|Venezia|Venedig|Venecia; Genoa|Genova|Genua|Génova; "
     "Padua|Padova; Verona; Bari; Palermo; Trieste|Triest; Pisa; Catania"),
    ("LI", EUROPE, (1, 1), "de", "Liechtenstein", "Liechtenstein", "Liechtenstein", "Liechtenstein", "", "Vaduz"),
    ("LT", EUROPE, (2, 2), "lt", "Lithuania", "Litauen", "Lituania", "Lietuva", "", "Vilnius|Wilna; Kaunas"),
    ("LU", EUROPE, (1, 1), "fr", "Luxembourg", "Luxemburg", "Luxemburgo", "Lëtzebuerg", "",
     "Luxembourg City|Ville de Luxembourg"),
    ("LV", EUROPE, (2, 2), "lv", "Latvia", "Lettland", "Letonia", "Latvija", "", "Riga"),
    ("MC", EUROPE, (1, 1), "fr", "Monaco", "Monaco", "Mónaco", "Monaco", "", "Monte Carlo|Monte-Carlo"),
    ("MD", EUROPE, (2, 2), "ro", "Moldova", "Moldau", "Moldavia", "Moldova", "Moldawien|Republic of Moldova",
     "Chisinau|Chișinău|Kischinau"),
    ("ME", EUROPE, (1, 1), "sr", "Montenegro", "Montenegro", "Montenegro", "Crna Gora|Црна Гора", "", "Podgorica"),
    ("MK", EUROPE, (1, 1), "mk", "North Macedonia", "Nordmazedonien", "Macedonia del Norte",
     "Северна Македонија|Severna Makedonija", "Macedonia|Mazedonien", "Skopje"),
    ("MT", EUROPE, (1, 1), "mt", "Malta", "Malta", "Malta", "Malta", "",
     "Valletta|La Valeta|La Valletta; Sliema; St. Julian's|St Julians|San Giljan; Birkirkara; Gzira"),
    ("NL", EUROPE, (1, 1), "nl", "Netherlands", "Niederlande", "Países Bajos", "Nederland",
     "The Netherlands|Holland|Holanda",
     "Amsterdam|Ámsterdam; Rotterdam|Róterdam; The Hague|Den Haag|'s-Gravenhage|La Haya; Utrecht; Eindhoven; "
     "Groningen; Leiden; Delft; Haarlem"),
    ("NO", EUROPE, (1, 1), "no", "Norway", "Norwegen", "Noruega", "Norge|Noreg", "",
     "Oslo; Bergen; Trondheim; Stavanger"),
    ("PL", EUROPE, (1, 1), "pl", "Poland", "Polen", "Polonia", "Polska", "",
     "Warsaw|Warszawa|Warschau|Varsovia; Krakow|Kraków|Cracow|Krakau|Cracovia; Wroclaw|Wrocław|Breslau|Breslavia; "
     "Gdansk|Gdańsk|Danzig; Poznan|Poznań|Posen; Lodz|Łódź; Katowice|Kattowitz; Szczecin|Stettin; Lublin; Gdynia"),
    ("PT", EUROPE, (0, 0), "pt", "Portugal", "Portugal", "Portugal", "Portugal", "",
     "Lisbon|Lisboa|Lissabon; Porto|Oporto; Braga; Coimbra; Faro; Aveiro; Funchal; Setúbal; Leiria; Guimarães"),
    ("RO", EUROPE, (2, 2), "ro", "Romania", "Rumänien", "Rumanía", "România", "",
     "Bucharest|București|Bucuresti|Bukarest|Bucarest; Cluj-Napoca|Cluj; Timisoara|Timișoara; Iasi|Iași; "
     "Brasov|Brașov; Constanta|Constanța"),
    ("RS", EUROPE, (1, 1), "sr", "Serbia", "Serbien", "Serbia", "Србија|Srbija", "",
     "Belgrade|Beograd|Belgrad|Belgrado|Београд; Novi Sad; Nis|Niš"),
    ("RU", EUROPE, (2, 12), "ru", "Russia", "Russland", "Rusia", "Россия|Rossiya", "Russian Federation",
     "Moscow|Moskva|Москва|Moskau|Moscú; Saint Petersburg|St. Petersburg|St Petersburg|Sankt Petersburg|"
     "San Petersburgo|Санкт-Петербург; Novosibirsk; Kazan"),
    ("SE", EUROPE, (1, 1), "sv", "Sweden", "Schweden", "Suecia", "Sverige", "",
     "Stockholm|Estocolmo; Gothenburg|Göteborg|Goteborg|Gotemburgo; Malmo|Malmö; Uppsala; Lund; Linkoping|Linköping"),
    ("SI", EUROPE, (1, 1), "sl", "Slovenia", "Slowenien", "Eslovenia", "Slovenija", "",
     "Ljubljana|Liubliana|Laibach; Maribor"),
    ("SK", EUROPE, (1, 1), "sk", "Slovakia", "Slowakei", "Eslovaquia", "Slovensko", "",
     "Bratislava|Pressburg; Kosice|Košice|Kaschau"),
    ("SM", EUROPE, (1, 1), "it", "San Marino", "San Marino", "San Marino", "San Marino", "", ""),
    ("TR", EUROPE, (3, 3), "tr", "Turkey", "Türkei", "Turquía", "Türkiye", "",
     "Istanbul|İstanbul|Estambul; Ankara; Izmir|İzmir|Esmirna"),
    ("UA", EUROPE, (2, 2), "uk", "Ukraine", "Ukraine", "Ucrania", "Україна|Ukraina", "",
     "Kyiv|Kiev|Kiew|Kíev|Київ; Lviv|Lwiw|Lvov|Lemberg|Leópolis; Kharkiv|Kharkov|Charkiw|Járkov; Odesa|Odessa; Dnipro"),
    ("VA", EUROPE, (1, 1), "it", "Vatican City", "Vatikanstadt", "Ciudad del Vaticano", "Città del Vaticano",
     "Vatican|Vatikan|Vaticano|Holy See", ""),
    ("XK", EUROPE, (1, 1), "sq", "Kosovo", "Kosovo", "Kosovo", "Kosova|Kosovë", "",
     "Pristina|Prishtina|Priština|Prishtinë"),
    # ---------- North America ----------
    ("US", NORTH_AMERICA, (-10, -5), "en", "United States", "Vereinigte Staaten", "Estados Unidos", "United States",
     "USA|U.S.A.|U.S.|United States of America|Estados Unidos de América|EEUU|EE.UU.|EE. UU.|Vereinigte Staaten von "
     "Amerika",
     "New York|New York City|NYC|Nueva York; San Francisco; Los Angeles; Chicago; Boston; Seattle; Austin; "
     "Washington|Washington DC|Washington D.C.; Atlanta; Denver; Miami; Dallas; Houston; Philadelphia|Filadelfia; "
     "San Diego; San Jose; Portland; Minneapolis; Phoenix; Pittsburgh; Salt Lake City; Raleigh; Nashville; Detroit; "
     "Palo Alto; Mountain View; Menlo Park; Sunnyvale; Santa Clara; Brooklyn; New England"),
    ("CA", NORTH_AMERICA, (-8, -3.5), "en", "Canada", "Kanada", "Canadá", "Canada", "",
     "Toronto; Vancouver; Montreal|Montréal; Ottawa; Calgary; Edmonton; Quebec City|Québec City|Ville de Québec; "
     "Winnipeg; Halifax; Waterloo; Kitchener; Victoria; Mississauga"),
    # ---------- Latin America and the Caribbean ----------
    ("MX", LATIN_AMERICA, (-8, -5), "es", "Mexico", "Mexiko", "México", "México", "Estados Unidos Mexicanos",
     "Mexico City|Ciudad de México|CDMX|Mexiko-Stadt; Guadalajara; Monterrey; Puebla; Querétaro; Tijuana; Mérida; "
     "León; Cancún; Aguascalientes; Chihuahua; Toluca"),
    ("GT", LATIN_AMERICA, (-6, -6), "es", "Guatemala", "Guatemala", "Guatemala", "Guatemala", "",
     "Guatemala City|Ciudad de Guatemala"),
    ("BZ", LATIN_AMERICA, (-6, -6), "en", "Belize", "Belize", "Belice", "Belize", "", "Belize City; Belmopan"),
    ("SV", LATIN_AMERICA, (-6, -6), "es", "El Salvador", "El Salvador", "El Salvador", "El Salvador", "",
     "San Salvador"),
    ("HN", LATIN_AMERICA, (-6, -6), "es", "Honduras", "Honduras", "Honduras", "Honduras", "",
     "Tegucigalpa; San Pedro Sula"),
    ("NI", LATIN_AMERICA, (-6, -6), "es", "Nicaragua", "Nicaragua", "Nicaragua", "Nicaragua", "", "Managua"),
    ("CR", LATIN_AMERICA, (-6, -6), "es", "Costa Rica", "Costa Rica", "Costa Rica", "Costa Rica", "",
     "San José; Heredia; Alajuela"),
    ("PA", LATIN_AMERICA, (-5, -5), "es", "Panama", "Panama", "Panamá", "Panamá", "",
     "Panama City|Ciudad de Panamá"),
    ("CU", LATIN_AMERICA, (-5, -5), "es", "Cuba", "Kuba", "Cuba", "Cuba", "", "Havana|La Habana|Habana|Havanna"),
    ("DO", LATIN_AMERICA, (-4, -4), "es", "Dominican Republic", "Dominikanische Republik", "República Dominicana",
     "República Dominicana", "", "Santo Domingo; Santiago de los Caballeros"),
    ("HT", LATIN_AMERICA, (-5, -5), "fr", "Haiti", "Haiti", "Haití", "Haïti|Ayiti", "", "Port-au-Prince"),
    ("JM", LATIN_AMERICA, (-5, -5), "en", "Jamaica", "Jamaika", "Jamaica", "Jamaica", "", "Kingston; Montego Bay"),
    ("TT", LATIN_AMERICA, (-4, -4), "en", "Trinidad and Tobago", "Trinidad und Tobago", "Trinidad y Tobago",
     "Trinidad and Tobago", "Trinidad", "Port of Spain"),
    ("BS", LATIN_AMERICA, (-5, -5), "en", "Bahamas", "Bahamas", "Bahamas", "The Bahamas", "", "Nassau"),
    ("BB", LATIN_AMERICA, (-4, -4), "en", "Barbados", "Barbados", "Barbados", "Barbados", "", "Bridgetown"),
    ("AG", LATIN_AMERICA, (-4, -4), "en", "Antigua and Barbuda", "Antigua und Barbuda", "Antigua y Barbuda",
     "Antigua and Barbuda", "Antigua", "St. John's"),
    ("DM", LATIN_AMERICA, (-4, -4), "en", "Dominica", "Dominica", "Dominica", "Dominica", "", "Roseau"),
    ("GD", LATIN_AMERICA, (-4, -4), "en", "Grenada", "Grenada", "Granada (país)", "Grenada", "", "St. George's"),
    ("KN", LATIN_AMERICA, (-4, -4), "en", "Saint Kitts and Nevis", "St. Kitts und Nevis", "San Cristóbal y Nieves",
     "Saint Kitts and Nevis", "St Kitts and Nevis|St. Kitts and Nevis", "Basseterre"),
    ("LC", LATIN_AMERICA, (-4, -4), "en", "Saint Lucia", "St. Lucia", "Santa Lucía", "Saint Lucia",
     "St Lucia|St. Lucia", "Castries"),
    ("VC", LATIN_AMERICA, (-4, -4), "en", "Saint Vincent and the Grenadines", "St. Vincent und die Grenadinen",
     "San Vicente y las Granadinas", "Saint Vincent and the Grenadines",
     "St Vincent and the Grenadines|St. Vincent and the Grenadines", "Kingstown"),
    ("PR", LATIN_AMERICA, (-4, -4), "es", "Puerto Rico", "Puerto Rico", "Puerto Rico", "Puerto Rico", "", "San Juan"),
    ("AR", LATIN_AMERICA, (-3, -3), "es", "Argentina", "Argentinien", "Argentina", "Argentina", "",
     "Buenos Aires; Cordoba; Rosario; Mendoza; La Plata; Mar del Plata"),
    ("BO", LATIN_AMERICA, (-4, -4), "es", "Bolivia", "Bolivien", "Bolivia", "Bolivia", "",
     "La Paz; Santa Cruz de la Sierra|Santa Cruz; Cochabamba; Sucre"),
    ("BR", LATIN_AMERICA, (-4, -3), "pt", "Brazil", "Brasilien", "Brasil", "Brasil", "",
     "São Paulo|Sao Paulo; Rio de Janeiro; Brasília; Belo Horizonte; Curitiba; Porto Alegre; Recife; Salvador; "
     "Fortaleza; Florianópolis; Campinas; Manaus; Goiânia"),
    ("CL", LATIN_AMERICA, (-4, -4), "es", "Chile", "Chile", "Chile", "Chile", "",
     "Santiago|Santiago de Chile; Valparaíso; Concepción; Viña del Mar"),
    ("CO", LATIN_AMERICA, (-5, -5), "es", "Colombia", "Kolumbien", "Colombia", "Colombia", "",
     "Bogotá; Medellín; Cali; Barranquilla; Cartagena; Bucaramanga"),
    ("EC", LATIN_AMERICA, (-5, -5), "es", "Ecuador", "Ecuador", "Ecuador", "Ecuador", "", "Quito; Guayaquil; Cuenca"),
    ("GY", LATIN_AMERICA, (-4, -4), "en", "Guyana", "Guyana", "Guyana", "Guyana", "", "Georgetown"),
    ("PY", LATIN_AMERICA, (-3, -3), "es", "Paraguay", "Paraguay", "Paraguay", "Paraguay", "", "Asunción"),
    ("PE", LATIN_AMERICA, (-5, -5), "es", "Peru", "Peru", "Perú", "Perú", "", "Lima; Arequipa; Cusco|Cuzco; Trujillo"),
    ("SR", LATIN_AMERICA, (-3, -3), "nl", "Suriname", "Suriname", "Surinam", "Suriname", "", "Paramaribo"),
    ("UY", LATIN_AMERICA, (-3, -3), "es", "Uruguay", "Uruguay", "Uruguay", "Uruguay", "",
     "Montevideo; Punta del Este"),
    ("VE", LATIN_AMERICA, (-4, -4), "es", "Venezuela", "Venezuela", "Venezuela", "Venezuela", "",
     "Caracas; Maracaibo; Valencia; Barquisimeto"),
    # ---------- Asia and the Pacific ----------
    ("AU", ASIA_PACIFIC, (8, 10), "en", "Australia", "Australien", "Australia", "Australia", "",
     "Sydney|Sídney; Melbourne; Brisbane; Perth; Adelaide|Adelaida; Canberra; Gold Coast; Hobart; Darwin; "
     "New South Wales; Victoria; Queensland; Western Australia; South Australia; Tasmania; Northern Territory; "
     "Australian Capital Territory"),
    ("NZ", ASIA_PACIFIC, (12, 12), "en", "New Zealand", "Neuseeland", "Nueva Zelanda", "New Zealand|Aotearoa", "",
     "Auckland; Wellington; Christchurch; Hamilton; Dunedin"),
    ("IN", ASIA_PACIFIC, (5.5, 5.5), "en", "India", "Indien", "India", "भारत|Bharat", "",
     "Bengaluru|Bangalore; Mumbai|Bombay; Delhi|New Delhi|Nueva Delhi|Neu-Delhi; Hyderabad; Chennai|Madras; Pune; "
     "Kolkata|Calcutta; Gurugram|Gurgaon; Noida; Ahmedabad; Kochi|Cochin; Jaipur; Chandigarh"),
    ("SG", ASIA_PACIFIC, (8, 8), "en", "Singapore", "Singapur", "Singapur", "Singapore|Singapura", "", ""),
    ("MY", ASIA_PACIFIC, (8, 8), "ms", "Malaysia", "Malaysia", "Malasia", "Malaysia", "",
     "Kuala Lumpur; Penang|Pulau Pinang; Johor Bahru; Cyberjaya; Petaling Jaya"),
    ("ID", ASIA_PACIFIC, (7, 9), "id", "Indonesia", "Indonesien", "Indonesia", "Indonesia", "",
     "Jakarta|Yakarta; Surabaya; Bandung; Bali|Denpasar; Yogyakarta"),
    ("PH", ASIA_PACIFIC, (8, 8), "en", "Philippines", "Philippinen", "Filipinas", "Pilipinas", "",
     "Manila; Makati; Quezon City; Cebu|Cebu City; Davao; Taguig; Pasig"),
    ("TH", ASIA_PACIFIC, (7, 7), "th", "Thailand", "Thailand", "Tailandia", "ประเทศไทย|Prathet Thai", "",
     "Bangkok; Chiang Mai; Phuket"),
    ("VN", ASIA_PACIFIC, (7, 7), "vi", "Vietnam", "Vietnam", "Vietnam", "Việt Nam", "Viet Nam",
     "Ho Chi Minh City|Ho Chi Minh|Saigon; Hanoi|Hà Nội; Da Nang|Đà Nẵng"),
    ("JP", ASIA_PACIFIC, (9, 9), "ja", "Japan", "Japan", "Japón", "日本|Nihon|Nippon", "",
     "Tokyo|Tokio|東京; Osaka|大阪; Kyoto|Kioto|京都; Yokohama; Fukuoka; Nagoya; Sapporo"),
    ("KR", ASIA_PACIFIC, (9, 9), "ko", "South Korea", "Südkorea", "Corea del Sur", "대한민국|Hanguk",
     "Korea|Republic of Korea", "Seoul|Seúl|서울; Busan|Pusan; Incheon; Pangyo; Seongnam"),
    ("CN", ASIA_PACIFIC, (8, 8), "zh-CN", "China", "China", "China", "中国|Zhongguo", "People's Republic of China",
     "Beijing|Peking|Pekín; Shanghai|Shanghái; Shenzhen; Guangzhou|Canton|Cantón; Hangzhou; Chengdu; Wuhan; "
     "Nanjing; Suzhou; Xi'an"),
    ("HK", ASIA_PACIFIC, (8, 8), "zh-TW", "Hong Kong", "Hongkong", "Hong Kong", "香港", "", "Kowloon"),
    ("TW", ASIA_PACIFIC, (8, 8), "zh-TW", "Taiwan", "Taiwan", "Taiwán", "臺灣|台灣", "",
     "Taipei|Taipéi|台北; Hsinchu; Taichung; Kaohsiung"),
    ("PK", ASIA_PACIFIC, (5, 5), "ur", "Pakistan", "Pakistan", "Pakistán", "پاکستان", "",
     "Karachi; Lahore; Islamabad; Rawalpindi; Faisalabad"),
    ("BD", ASIA_PACIFIC, (6, 6), "bn", "Bangladesh", "Bangladesch", "Bangladés", "বাংলাদেশ", "",
     "Dhaka|Dacca; Chittagong|Chattogram"),
    ("LK", ASIA_PACIFIC, (5.5, 5.5), "si", "Sri Lanka", "Sri Lanka", "Sri Lanka", "ශ්‍රී ලංකාව", "", "Colombo; Kandy"),
    ("NP", ASIA_PACIFIC, (5.75, 5.75), "ne", "Nepal", "Nepal", "Nepal", "नेपाल", "", "Kathmandu|Katmandú"),
    # ---------- the Middle East and Africa ----------
    ("IL", MIDDLE_EAST_AFRICA, (2, 2), "iw", "Israel", "Israel", "Israel", "ישראל", "",
     "Tel Aviv|Tel Aviv-Yafo|Tel-Aviv; Jerusalem|Jerusalén; Haifa; Herzliya; Ra'anana|Raanana; Petah Tikva; "
     "Beersheba|Be'er Sheva"),
    ("AE", MIDDLE_EAST_AFRICA, (4, 4), "ar", "United Arab Emirates", "Vereinigte Arabische Emirate",
     "Emiratos Árabes Unidos", "الإمارات", "UAE|U.A.E.|Emirates", "Dubai|Dubái; Abu Dhabi|Abu Dabi; Sharjah"),
    ("SA", MIDDLE_EAST_AFRICA, (3, 3), "ar", "Saudi Arabia", "Saudi-Arabien", "Arabia Saudita", "السعودية",
     "KSA|Kingdom of Saudi Arabia|Arabia Saudí", "Riyadh|Riad; Jeddah|Jidda|Yeda; Dammam; Neom"),
    ("QA", MIDDLE_EAST_AFRICA, (3, 3), "ar", "Qatar", "Katar", "Catar", "قطر", "", "Doha"),
    ("KW", MIDDLE_EAST_AFRICA, (3, 3), "ar", "Kuwait", "Kuwait", "Kuwait", "الكويت", "", "Kuwait City"),
    ("BH", MIDDLE_EAST_AFRICA, (3, 3), "ar", "Bahrain", "Bahrain", "Baréin", "البحرين", "", "Manama"),
    ("OM", MIDDLE_EAST_AFRICA, (4, 4), "ar", "Oman", "Oman", "Omán", "عمان", "", "Muscat|Mascate|Maskat"),
    ("JO", MIDDLE_EAST_AFRICA, (3, 3), "ar", "Jordan", "Jordanien", "Jordania", "الأردن", "", "Amman|Ammán"),
    ("LB", MIDDLE_EAST_AFRICA, (2, 2), "ar", "Lebanon", "Libanon", "Líbano", "لبنان", "", "Beirut"),
    ("EG", MIDDLE_EAST_AFRICA, (2, 2), "ar", "Egypt", "Ägypten", "Egipto", "مصر|Misr", "",
     "Cairo|El Cairo|Kairo; Alexandria|Alejandría; Giza"),
    ("MA", MIDDLE_EAST_AFRICA, (1, 1), "fr", "Morocco", "Marokko", "Marruecos", "المغرب|Maroc", "",
     "Casablanca; Rabat; Marrakesh|Marrakech; Tangier|Tanger; Fez|Fès"),
    ("TN", MIDDLE_EAST_AFRICA, (1, 1), "fr", "Tunisia", "Tunesien", "Túnez", "تونس|Tunisie", "", "Tunis; Sfax"),
    ("DZ", MIDDLE_EAST_AFRICA, (1, 1), "fr", "Algeria", "Algerien", "Argelia", "الجزائر|Algérie", "",
     "Algiers|Alger|Argel; Oran|Orán"),
    ("ZA", MIDDLE_EAST_AFRICA, (2, 2), "en", "South Africa", "Südafrika", "Sudáfrica", "Suid-Afrika", "RSA",
     "Johannesburg|Johannesburgo|Joburg; Cape Town|Ciudad del Cabo|Kapstadt|Kaapstad; Durban; Pretoria; "
     "Port Elizabeth|Gqeberha; Stellenbosch"),
    ("NG", MIDDLE_EAST_AFRICA, (1, 1), "en", "Nigeria", "Nigeria", "Nigeria", "Nigeria", "",
     "Lagos; Abuja; Ibadan; Port Harcourt"),
    ("KE", MIDDLE_EAST_AFRICA, (3, 3), "en", "Kenya", "Kenia", "Kenia", "Kenya", "", "Nairobi; Mombasa"),
    ("GH", MIDDLE_EAST_AFRICA, (0, 0), "en", "Ghana", "Ghana", "Ghana", "Ghana", "", "Accra; Kumasi"),
    ("ET", MIDDLE_EAST_AFRICA, (3, 3), "am", "Ethiopia", "Äthiopien", "Etiopía", "ኢትዮጵያ", "",
     "Addis Ababa|Adís Abeba|Addis Abeba"),
    ("UG", MIDDLE_EAST_AFRICA, (3, 3), "en", "Uganda", "Uganda", "Uganda", "Uganda", "", "Kampala"),
    ("RW", MIDDLE_EAST_AFRICA, (2, 2), "en", "Rwanda", "Ruanda", "Ruanda", "Rwanda", "", "Kigali"),
    ("TZ", MIDDLE_EAST_AFRICA, (3, 3), "sw", "Tanzania", "Tansania", "Tanzania", "Tanzania", "",
     "Dar es Salaam; Dodoma; Arusha"),
    ("SN", MIDDLE_EAST_AFRICA, (0, 0), "fr", "Senegal", "Senegal", "Senegal", "Sénégal", "", "Dakar"),
    ("CI", MIDDLE_EAST_AFRICA, (0, 0), "fr", "Côte d'Ivoire", "Elfenbeinküste", "Costa de Marfil", "Côte d'Ivoire",
     "Ivory Coast|Cote d'Ivoire", "Abidjan"),
    ("CM", MIDDLE_EAST_AFRICA, (1, 1), "fr", "Cameroon", "Kamerun", "Camerún", "Cameroun", "", "Douala; Yaoundé"),
    ("MU", MIDDLE_EAST_AFRICA, (4, 4), "en", "Mauritius", "Mauritius", "Mauricio", "Maurice", "", "Port Louis; Ebene"),
)

COUNTRIES = tuple(Country(*row) for row in _TABLE)
BY_CODE = {c.code: c for c in COUNTRIES}

# Words that are names of a country in some language but mostly mean something else where offers are written (the
# German name of Iceland is "Island"): they are listed, but never looked for
_NOT_SEARCHED = {"island", "grenada (pais)", "granada (pais)"}

# The states of the United States and the provinces of Canada, each after the two letters places are written with
# there: "Tampa, FL", "Laval, QC"
_STATES = {
    "US": "AL Alabama; AK Alaska; AZ Arizona; AR Arkansas; CA California; CO Colorado; CT Connecticut; DE Delaware; "
          "FL Florida; GA Georgia; HI Hawaii; ID Idaho; IL Illinois; IN Indiana; IA Iowa; KS Kansas; KY Kentucky; "
          "LA Louisiana; ME Maine; MD Maryland; MA Massachusetts; MI Michigan; MN Minnesota; MS Mississippi; "
          "MO Missouri; MT Montana; NE Nebraska; NV Nevada; NH New Hampshire; NJ New Jersey; NM New Mexico; "
          "NY New York; NC North Carolina; ND North Dakota; OH Ohio; OK Oklahoma; OR Oregon; PA Pennsylvania; "
          "RI Rhode Island; SC South Carolina; SD South Dakota; TN Tennessee; TX Texas; UT Utah; VT Vermont; "
          "VA Virginia; WA Washington; WV West Virginia; WI Wisconsin; WY Wyoming; DC District of Columbia",
    "CA": "AB Alberta; BC British Columbia|Colombie-Britannique; MB Manitoba; NB New Brunswick|Nouveau-Brunswick; "
          "NL Newfoundland|Newfoundland and Labrador; NS Nova Scotia|Nouvelle-Écosse; NT Northwest Territories; "
          "NU Nunavut; ON Ontario; PE Prince Edward Island; QC Quebec|Québec; SK Saskatchewan; YT Yukon",
}
_LETTERS = {code: {state[:2] for state in states.split("; ")} for code, states in _STATES.items()}

# Two-letter codes that are also the abbreviation of a state or province (California, Delaware, Pennsylvania…) or
# of a time zone (Eastern Time): in "San Francisco, CA" the code is not the country
_CODE_CLASHES = _LETTERS["US"] | _LETTERS["CA"] | {"SA", "ET", "AM"}    # South Australia; Eastern Time; "9 AM"

# Places of no country of the table whose names contain the name of one (North Korea is not South Korea)
_OTHER_PLACES = ("north korea", "papua new guinea")

_EU = {"AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT", "LV", "LT", "LU",
       "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE"}
_EEA = _EU | {"IS", "LI", "NO"}
_SCHENGEN = (_EU - {"IE", "CY"}) | {"IS", "LI", "NO", "CH"}


def _members(*regions):
    return frozenset(c.code for c in COUNTRIES if c.region in regions)


def _of(codes):
    return frozenset(codes.split())


# The words offers use for a region or a part of one (regular expressions, on lower-case text without accents), and
# the countries each one takes in. For the user's own country, those that take it in are its region; those of its
# own region that do not are "a part of the region where the user is not"; the rest are other places.
_AREAS = (
    # Europe
    ((r"europ\w*",), _members(EUROPE)),
    ((r"emea",), _members(EUROPE, MIDDLE_EAST_AFRICA)),
    ((r"cet", r"cest", r"wet", r"eet", r"eest"), _members(EUROPE)),
    ((r"european union", r"union europea", r"europaische union", r"eu", r"e\.u\."), frozenset(_EU)),
    ((r"eea", r"european economic area", r"ewr", r"espacio economico europeo"), frozenset(_EEA)),
    ((r"schengen(?: area| zone)?", r"espacio schengen", r"schengen-raum"), frozenset(_SCHENGEN)),
    ((r"western europe", r"west europe", r"westeuropa", r"europa occidental"),
     _of("PT ES FR BE NL LU IE GB DE AT CH LI MC AD")),
    ((r"southern europe", r"south europe", r"sudeuropa", r"europa del sur", r"europa meridional"),
     _of("PT ES IT GR MT CY HR SI AD SM VA MC AL ME MK RS BA XK")),
    ((r"northern europe", r"north europe", r"nordeuropa", r"europa del norte", r"europa septentrional"),
     _of("GB IE IS NO SE FI DK EE LV LT")),
    ((r"eastern europe", r"east europe", r"osteuropa", r"europa del este", r"europa oriental"),
     _of("PL CZ SK HU RO BG UA BY MD RU EE LV LT RS HR SI BA ME MK AL XK GE AM AZ")),
    ((r"central europe", r"mitteleuropa", r"europa central"), _of("DE AT CH PL CZ SK HU SI LI")),
    ((r"cee", r"central (?:and|&) eastern europe", r"central eastern europe"),
     _of("PL CZ SK HU RO BG SI HR RS BA ME MK AL EE LV LT UA MD BY XK")),
    ((r"nordics?", r"nordic countries", r"scandinavia\w*", r"skandinavien", r"escandinavia", r"paises nordicos"),
     _of("DK NO SE FI IS")),
    ((r"baltics?", r"baltic states", r"baltic countries", r"baltikum", r"paises balticos"), _of("EE LV LT")),
    ((r"benelux",), _of("BE NL LU")),
    ((r"dach",), _of("DE AT CH")),
    ((r"iberia\w*", r"peninsula iberica", r"iberische halbinsel"), _of("ES PT AD")),
    ((r"balkans?", r"western balkans", r"balcanes"), _of("AL BA BG HR ME MK RS XK GR SI RO")),
    # The Americas
    ((r"americas",), _members(NORTH_AMERICA, LATIN_AMERICA)),
    ((r"north americ\w*", r"norteamerica\w*", r"nordamerika", r"america del norte", r"noram", r"namer"),
     _of("US CA")),
    ((r"latam", r"latin\W{0,2}americ\w*", r"latinoameric\w*", r"america latina", r"lateinamerika",
      r"hispanoameric\w*", r"iberoameric\w*"), _members(LATIN_AMERICA)),
    ((r"south americ\w*", r"sudamerica\w*", r"suramerica\w*", r"sudamerika", r"america del sur"),
     _of("AR BO BR CL CO EC GY PY PE SR UY VE")),
    ((r"central americ\w*", r"centroamerica\w*", r"mittelamerika", r"zentralamerika", r"america central"),
     _of("BZ CR SV GT HN NI PA")),
    ((r"caribbean", r"caribe", r"karibik"), _of("CU DO HT JM TT BS BB AG DM GD KN LC VC PR")),
    # Asia and the Pacific
    ((r"apac", r"apj", r"asia\W{0,3}pacific", r"asia-pacifico", r"asien-pazifik", r"asiapac"),
     _members(ASIA_PACIFIC)),
    ((r"asia", r"asien"), _of("IN SG MY ID PH TH VN JP KR CN HK TW PK BD LK NP")),
    ((r"oceania", r"ozeanien", r"australasia", r"anz"), _of("AU NZ")),
    ((r"south\W?east asia", r"southeastern asia", r"asean", r"sudostasien", r"sudeste asiatico"),
     _of("ID MY PH SG TH VN")),
    ((r"south asia", r"sudasien", r"asia del sur"), _of("IN PK BD LK NP")),
    ((r"east asia", r"ostasien", r"asia oriental"), _of("JP KR CN HK TW")),
    ((r"greater china",), _of("CN HK TW")),
    # The Middle East and Africa
    ((r"mena", r"middle east (?:and|&) north africa"), _of("IL AE SA QA KW BH OM JO LB EG MA TN DZ")),
    ((r"middle east", r"mideast", r"oriente medio", r"medio oriente", r"oriente proximo", r"naher osten", r"nahost",
      r"mittlerer osten"), _of("IL AE SA QA KW BH OM JO LB EG")),
    ((r"gcc", r"gulf (?:region|countries|states)", r"golfstaaten"), _of("AE SA QA KW BH OM")),
    ((r"afri[ck]a\w*",), _of("EG MA TN DZ ZA NG KE GH ET UG RW TZ SN CI CM MU")),
    ((r"north africa", r"nordafrika", r"norte de africa", r"africa del norte", r"maghreb"), _of("EG MA TN DZ")),
    ((r"sub-?saharan africa", r"africa subsahariana", r"subsahara-afrika", r"ssa"),
     _of("ZA NG KE GH ET UG RW TZ SN CI CM MU")),
    ((r"east africa", r"ostafrika", r"africa oriental"), _of("KE UG RW TZ ET")),
    ((r"west africa", r"westafrika", r"africa occidental"), _of("NG GH SN CI")),
    ((r"southern africa", r"sudliches afrika", r"africa austral"), _of("ZA")),
)

# What a description says when the working hours or time zones are those of a region
_REGION_HOURS = {
    EUROPE: r"cet|cest|eet|eest|wet|european|europe|uk|gmt|emea",
    NORTH_AMERICA: r"us|u\.s\.|north american?|eastern|pacific|central|mountain|est|edt|pst|pdt|cst|cdt|mst|mdt",
    LATIN_AMERICA: r"latam|latin american?|south american?|brt|art|clt|cot",
    ASIA_PACIFIC: r"apac|asian?|australian?|aest|aedt|sgt|ist|jst|hkt|nzst",
    MIDDLE_EAST_AFRICA: r"gulf|gst|middle east(?:ern)?|emea|cat|eat|wat|sast",
}
# How the Google search names each region
_GOOGLE_REGION = {EUROPE: "europe", NORTH_AMERICA: '"north america"', LATIN_AMERICA: "latam",
                  ASIA_PACIFIC: "apac", MIDDLE_EAST_AFRICA: "emea"}
# Google's own list of countries writes the United Kingdom as "uk"
_GOOGLE_COUNTRY = {"GB": "uk"}
NEVER = "(?!)"          # a pattern that matches nothing: what is not wanted is not recognised as a place that works


# ---------- names ----------

# Words of names that are also written short
_LONG = {"st": ("saint", "sankt"), "ste": ("sainte",), "ft": ("fort",), "mt": ("mount",)}
_SHORT = {long: short for short, longer in _LONG.items() for long in longer}


def _key(n):
    """What a name is looked up by, whatever signs its words are joined with and however short they are written:
    "Saint-Étienne", "St. Etienne" → "st etienne"; "St. John's" → "st johns"."""
    return " ".join(_SHORT.get(word, word) for word in re.findall(r"\w+", re.sub(r"['’]s\b", "s", norm(n))))


def _split(text, separator="|"):
    return [part.strip() for part in text.split(separator) if part.strip()]


def country(code):
    """The country of the table with this ISO code (upper case), or None."""
    return BY_CODE.get(code) if isinstance(code, str) else None


def name(c, language="en"):
    """A country's name in one of LANGUAGES (English for any other)."""
    return getattr(c, language if language in LANGUAGES else "en")


def countries(language="en"):
    """[{"code", "name", "region"}] of every country, sorted by its name in `language` (en, de or es; English for
    any other), ignoring accents and case."""
    listed = [{"code": c.code, "name": name(c, language), "region": c.region} for c in COUNTRIES]
    return sorted(listed, key=lambda entry: (norm(entry["name"]), entry["code"]))


def names_of(c):
    """Every name the country goes by, as compared (lower case, without accents), without repeats."""
    found = [c.en, c.de, c.es, *_split(c.local), *_split(c.also), *_halves(c)]
    return list(dict.fromkeys(n for n in (norm(x) for x in found) if n and n not in _NOT_SEARCHED))


def _halves(c):
    """The parts of an English name joined by "and" ("Trinidad", "Tobago"): an offer that lists places is cut
    there (see `location.pieces`), so each part has to be known on its own. Not a part that is also a city."""
    found = []
    for n in [c.en, *_split(c.also)]:
        parts = re.split(r"\s(?:and|&)\s", norm(n))
        if len(parts) > 1:
            found += [re.sub(r"^the\s+", "", part).strip() for part in parts]
    return [part for part in found if len(part) >= 4 and _key(part) not in _CITIES]


def _groups(text):
    """"Lisbon|Lisboa; Porto" → [["lisbon", "lisboa"], ["porto"]]"""
    return [list(dict.fromkeys(norm(n) for n in _split(group))) for group in _split(text, ";")]


def _states_of(c):
    return _groups(re.sub(r"\b[A-Z]{2} ", "", _STATES.get(c.code, "")))


def cities_of(c):
    """[[names of one city], …] of the country, as compared, with its states or provinces."""
    return _states_of(c) + _groups(c.cities)


def _city_index():
    """{what a city is looked up by: the codes of the countries that have a city or area by that name}"""
    index = {}
    for c in COUNTRIES:
        for city in cities_of(c):
            for n in city:
                index.setdefault(_key(n), set()).add(c.code)
    return index


def _inside_longer_names():
    """{a name: [(the words before it, the words after it, the countries), …] of every longer name of a place
    that has it inside, as whole words}"""
    every = {}
    for c in COUNTRIES:
        for n in [*names_of(c), *(n for city in cities_of(c) for n in city)]:
            every.setdefault(n, set()).add(c.code)
    for n in _OTHER_PLACES:
        every.setdefault(n, set()).add("")
    inside = {}
    for longer, codes in every.items():
        words = longer.split()
        for start in range(len(words)):
            for end in range(start + 1, len(words) + 1):
                if (start, end) != (0, len(words)):
                    piece = " ".join(words[start:end])
                    inside.setdefault(piece, []).append((" ".join(words[:start]), " ".join(words[end:]), codes))
    return inside


def _said_index():
    """{what a country or a state is looked up by: the codes of the countries it may mean}. Not the states that are
    also a city: "London, New York" is two cities."""
    index = {}
    for c in COUNTRIES:
        cities = {n for city in _groups(c.cities) for n in city}
        for n in [*names_of(c), *(n for state in _states_of(c) for n in state if n not in cities)]:
            index.setdefault(_key(n), set()).add(c.code)
    return index


_CITIES = _city_index()
_CITY_GROUPS = {_key(n): city for c in COUNTRIES for city in cities_of(c) for n in city}
_INSIDE = _inside_longer_names()
_SAID = _said_index()
_UNITED_STATES = {"us", *map(_key, names_of(BY_CODE["US"]))}


# ---------- the country a place says it is in ----------

# Countries that do not write two letters like those of _STATES after their own cities: for somebody there "Cambridge,
# MA" is in the United States, while in Italy "Milano, MI" is Milan
_WITHOUT_LETTERS = {"GB", "IE", "DE", "AT", "FR", "GR", "PR"}


def _said_by(part, home):
    """The countries one part of a place may stand for: "Massachusetts", "USA", "MA", "MA 02139"."""
    letters = re.fullmatch(r"([A-Z]{2})(?: [A-Z]?\d[\dA-Z -]*)?", part)
    if _key(part) in _SAID or not letters:
        return _SAID.get(_key(part), set())
    code = letters[1]
    found = {c for c, codes in _LETTERS.items() if code in codes}
    if home in found:
        return found | ({code} & BY_CODE.keys())        # "Tampa, FL" and "Wilmington, DE", but also "Berlin, DE"
    if code == "US":
        return {code}
    # The code of the user's own country, and what is also short for a city ("London, NY"), say nothing
    known = home in _STATES or home in _WITHOUT_LETTERS
    return found if known and code not in (home, "NY", "LA", "DC") else set()


def _parts(place, home):
    """"Cambridge, MA 02139 (Remote)" → [("cambridge", set()), ("ma 02139", {"US"}), ("remote", set())]"""
    parts = (part.strip() for part in re.split(r"[,():]|\s[-–—]\s", str(place or "")))
    return [(_key(part), _said_by(part, home)) for part in parts if part]


def says_home(place, home):
    """Does a place say that it is in the user's country, by its name, by that of a state or by its letters ("Tampa,
    FL")? Not when it may be another country, and something else in it is of that one ("Berlin, DE", "Alberta, CA")."""
    parts = _parts(place, home)
    # Not the Ontario that comes first: "Ontario, CA" is a city in California
    named = [said or _CITIES.get(n, set()) for i, (n, said) in enumerate(parts) if i or n != "ontario"]
    elsewhere = set().union(*(codes for codes in named if home not in codes))
    return any(home in said and not said & elsewhere for _, said in parts)


def is_elsewhere(name, place, home, at_home):
    """Is a name of the user's (one of their cities, or of their country), found in a place, that of a city of another
    country? The country or the state written right after it tells ("Cambridge, Massachusetts"). With something else in
    between it may be a list ("London, Metz, France"), so the table has to know a city called like that in that country
    ("Valencia, Carabobo, Venezuela"). That one is the user's when theirs is not in their own country (`at_home`):
    somebody in Spain may have chosen Lisbon. A city the table does not know at all may be abroad and chosen too
    ("Perpignan, France"): it is only taken for another when somebody from outside the Americas finds it said to be in
    the United States or Canada."""
    name, parts = _key(name), _parts(place, home)
    # The country itself is no city, whatever is written beside it ("Remote UK, US")
    if home not in BY_CODE or home in _SAID.get(name, ()) or says_home(place, home):
        return False
    at = next((i for i, (n, said) in enumerate(parts) if name in n and not said), len(parts))
    after = [said for n, said in parts[at + 1:] if said or name not in n]
    said = set.intersection(*filter(None, after)) if any(after) else set()
    known = _CITIES.get(name, set())
    # Puerto Rico is in the United States: many sites write "San Juan, US", which is not "San Juan, Texas"
    in_puerto_rico = home == "PR" and all(not codes or n in _UNITED_STATES for n, codes in parts[at + 1:])
    if not said or home in said | after[0] or in_puerto_rico:
        return False
    if said & known:
        return at_home
    if not after[0]:                # something in between
        return False
    return bool(known or (said & _STATES.keys() and BY_CODE[home].region not in (NORTH_AMERICA, LATIN_AMERICA)))


# ---------- patterns ----------

def _word(n):
    """A name as a piece of a regular expression that finds it however it is written (see `_key`)."""
    return r"\W+".join(_group([word, *_LONG[word]]) if word in _LONG else re.sub(r"\Bs$", "['’]?s", word)
                       for word in _key(n).split())


def _guarded(n, own):
    """The name as a pattern that does not match inside a longer name of a place elsewhere: "porto" but not the
    "porto" of "Porto Alegre", "mexico" but not the "mexico" of "New Mexico". `own`: the codes of the countries the
    name is said for (a longer name of one of them is not a place elsewhere)."""
    before, after = set(), set()
    for head, tail, codes in _INSIDE.get(n, ()):
        if codes - own:
            if head:
                before.add(head)
            if tail:
                after.add(tail)
    pattern = _word(n)
    for head in sorted(before):
        pattern = rf"(?<!{re.escape(head)}\W)" + pattern
    if after:
        pattern += rf"(?!\W+{_group([_word(tail) for tail in sorted(after, key=lambda tail: (-len(tail), tail))])}\b)"
    return pattern


def _alternatives(names, own=frozenset()):
    """The names as alternatives of a pattern, the longest first, each guarded against longer names of places
    elsewhere."""
    unique = sorted(set(names), key=lambda n: (-len(n), n))
    return [_guarded(n, own) for n in unique]


def _whole(alternatives):
    """A pattern that matches any of the alternatives as whole words, or None if there are none."""
    alternatives = list(dict.fromkeys(a for a in alternatives if a))
    return r"(?<!\w)(?:" + "|".join(alternatives) + r")(?!\w)" if alternatives else None


def _group(alternatives):
    return "(?:" + "|".join(dict.fromkeys(alternatives)) + ")" if alternatives else None


def _area_patterns(c, wanted):
    """(fragments of the areas that take the country in, of the parts of its region that do not, of other areas).
    With `wanted` false the region is not wanted: its areas count as other places, except the parts of it."""
    region, partial, other = [], [], []
    own_region = _members(c.region)
    for fragments, members in _AREAS:
        if c.code in members:
            (region if wanted else other).extend(fragments)
        elif members & own_region:
            partial.extend(fragments)
        else:
            other.extend(fragments)
    return region, partial, other


# ---------- choices ----------

def _invalid(field):
    return ListlarkError("invalid_value", field=field)


def clean_choices(value, field="search.location.choices"):
    """The choices as they are kept: {"country", "remote_home", "remote_region", "remote_world", "cities"}. Raises
    ListlarkError `invalid_value` (field: the dotted name of what is wrong, under `field`) for anything that is not
    one of them: an unknown country, a box that is not true or false, a city that is not a text or too long, more
    than MAX_CITIES cities, or choices with which no offer could ever fit (no remote box and no city). Any city can
    be named, also one the table does not know."""
    if not isinstance(value, dict):
        raise _invalid(field)
    for key in value:
        if key not in ("country", "remote_home", "remote_region", "remote_world", "cities"):
            raise _invalid(f"{field}.{key}")
    code = value.get("country")
    if not isinstance(code, str) or country(code.strip().upper()) is None:
        raise _invalid(f"{field}.country")
    cleaned = {"country": code.strip().upper()}
    for box in ("remote_home", "remote_region", "remote_world"):
        flag = value.get(box, False)
        if not isinstance(flag, bool):
            raise _invalid(f"{field}.{box}")
        cleaned[box] = flag
    cities = value.get("cities", [])
    if not isinstance(cities, list) or len(cities) > MAX_CITIES:
        raise _invalid(f"{field}.cities")
    kept = []
    for i, city in enumerate(cities):
        if not isinstance(city, str):
            raise _invalid(f"{field}.cities[{i}]")
        city = re.sub(r"\s+", " ", city).strip()
        if not city or len(city) > MAX_CITY_LENGTH or not re.search(r"\w", city):
            raise _invalid(f"{field}.cities[{i}]")
        if norm(city) not in (norm(k) for k in kept):
            kept.append(city)
    cleaned["cities"] = kept
    if not (kept or cleaned["remote_home"] or cleaned["remote_region"] or cleaned["remote_world"]):
        raise _invalid(field)
    return cleaned


def stored_choices():
    """The choices of the settings, cleaned, or None if there are none or they are not valid."""
    try:
        return clean_choices(config.get("search.location_choices"))
    except ListlarkError:
        return None


# ---------- the profile ----------

def _bare(city):
    """"Austin, TX", "Lisbon (Portugal)" → "Austin", "Lisbon"."""
    return re.split(r"\s*[,(]", city)[0] or city


def _city_names(city):
    """The names a city goes by: as the user wrote it, its bare name, and those the table has for it (Lisbon, Lisboa,
    Lissabon). Also those of the parts of a name such as "Brighton & Hove" or "Biel/Bienne" (not of the letters in
    "Biel/BE"): an offer is cut at "and" and "/", which mostly join places (see `location.pieces`)."""
    n = norm(_bare(city))
    parts = [part for part in _split(re.sub(r"\s(?:and|&|or|y|o)\s|/", "|", n)) if len(part) > 2]
    return [norm(city), *(name for part in (n, *parts) for name in (part, *_CITY_GROUPS.get(_key(part), ())))]


def build_profile(choices):
    """The profile for `listlark.offers.location` that the choices (as `clean_choices` gives them) stand for."""
    choices = clean_choices(choices)
    c = country(choices["country"])
    own = frozenset({c.code})
    remote = choices["remote_home"] or choices["remote_region"] or choices["remote_world"]
    wanted_region = choices["remote_region"]

    country_names = names_of(c)
    home_cities = [n for city in cities_of(c) for n in city]
    targets = [(n, says_home(city, c.code)) for city in choices["cities"] for n in _city_names(city)]
    # A city the user wrote is in their country if they say so ("Cambridge, MA"), or unless the table knows it only
    # elsewhere
    targets_at_home = [n for n, said in targets if said or c.code in _CITIES.get(_key(n), {c.code})]
    home = _alternatives([*country_names, *home_cities, *targets_at_home], own)
    plain_names = [n for n in country_names if re.fullmatch(r"[\w' -]+", n)]

    region, partial, other_areas = _area_patterns(c, wanted_region)
    in_region = [x for x in COUNTRIES if x.region == c.region] if wanted_region else [c]
    region_countries = _alternatives(n for x in in_region for n in names_of(x))
    region_countries += [re.escape(x.code.lower()) for x in in_region]          # how some sites list them
    others = [x for x in COUNTRIES if x.code != c.code]
    home_words = set(country_names) | set(home_cities)
    other_names = [n for x in others for n in names_of(x) if n not in home_words]
    english_others = [norm(x.en) for x in others if norm(x.en) not in home_words]
    # "US" as descriptions write it, in lower case here: someone else's place, or (only in its clearer forms, "us"
    # being a word) the user's own
    there = "(?:the\\s+)?" + _group([*_alternatives(english_others), *([] if c.code == "US" else [r"u\.?s\.?a?(?!\w)"]),
                                    *partial, *other_areas])
    here = "(?:the\\s+)?" + _group([*_alternatives([*country_names, *home_cities]), *region,
                                   *([r"(?<=the )u\.?s\.?a?(?!\w)", r"u\.s\.(?:a\.)?", r"usa(?!\w)"]
                                     if c.code == "US" else [])])
    based = _group(_alternatives(plain_names) + ([r"u\.?s\.?a?", "american"] if c.code == "US" else []))
    # What a description says when the job is for people in the home country, and (with the region) when its hours
    # are the region's: a bare "Remote" fits with them
    allowed_in = _group([*home, *([r"u\.?s\.?a?"] if c.code == "US" else [])])
    hints = [rf"\b{based}[- ]based\b",
             rf"\b(?:authori[sz]ed|eligible|legally able|right) to work (?:\w+ ){{0,2}}in (?:the\s+)?"
             rf"{allowed_in}(?!\w)"]
    if wanted_region:
        hints.append(rf"\b(?:{_REGION_HOURS[c.region]})(?: working| business| office)? (?:hours|time ?zones?)\b")

    lo, hi = c.utc
    profile = {
        "home_code": c.code,
        "home_label": c.en,
        "home_token": norm(c.en),
        "target_cities": _whole(_alternatives(n for n, _ in targets)),
        "home": _whole(home),
        "home_name": _group(_alternatives(plain_names, own)),
        "remote_in_home": rf"\bremote(?:ly)? (?:in|from|within|across) (?:the )?{_group(home)}(?!\w)",
        "region": _whole(region) if wanted_region else NEVER,
        "region_partial": _whole(partial),
        "region_countries": _whole(region_countries),
        "region_hours": "|".join(hints),
        "other_places_in_title": _whole([*_alternatives(other_names), *other_areas]),
        "here": here,
        "there": there,
        "utc_window": [lo - 1, hi + 1],
        "labels": {},
        "from_choices": BUILDER,
    }
    if c.code in _CODE_CLASHES:
        profile["home_code_in_places"] = False
    if not choices["remote_world"]:
        profile["world"] = NEVER
    if not remote:
        profile["remote_wanted"] = False
    return {key: value for key, value in profile.items() if value is not None}


def is_built(profile):
    """Was the profile built from choices (and not written by hand)?"""
    return isinstance(profile, dict) and profile.get("from_choices") == BUILDER


# ---------- the searches ----------

def search_parameters(choices):
    """Where the searches look, for the choices: {"linkedin_apify": {"location"}, "google_apify": {"location_terms",
    "country_code", "language_code"}}."""
    choices = clean_choices(choices)
    c = country(choices["country"])
    remote = choices["remote_home"] or choices["remote_region"] or choices["remote_world"]
    terms = []
    for city in map(_bare, choices["cities"]):
        others = [n for n in _CITY_GROUPS.get(_key(city), ()) if _key(n) != _key(city)]
        terms += [name.lower() for name in (city, *others[:2])]
    if remote:
        terms.append(c.en.lower())
    if choices["remote_region"]:
        terms.append(_GOOGLE_REGION[c.region])
    if choices["remote_world"]:
        terms.append("worldwide")
    quoted = [t if t.startswith('"') or " " not in t else f'"{t}"' for t in dict.fromkeys(terms)]
    return {
        "linkedin_apify": {"location": c.en},
        "google_apify": {"location_terms": f"({' OR '.join(quoted)})" if quoted else "",
                         "country_code": _GOOGLE_COUNTRY.get(c.code, c.code.lower()),
                         "language_code": c.language},
    }


DERIVED = {"linkedin_apify": ("location",), "google_apify": ("location_terms", "country_code", "language_code")}


def source_setting(source, key):
    """A setting of a search source that the choices can fill in (see DERIVED): the text written in the settings, if
    there is one (the user's own), or else what the choices say while the profile in use is built from them, or "".
    An empty text in the settings means "work it out"."""
    own = config.get(f"sources.{source}.{key}")
    if isinstance(own, str) and own.strip():
        return own.strip()
    choices = stored_choices()
    if choices is None or not is_built(config.get("search.location")):
        return ""
    return search_parameters(choices)[source][key]
