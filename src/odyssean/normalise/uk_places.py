"""UK place reference data for the location parser (FR-16).

Hand-written from public knowledge of UK geography, not copied from any dataset. Regions are
the nine English ITL1 regions plus the three other nations. Postcode areas map to a region
only; they map to a city just where the area is dominated by one major city (so "SK" does not
claim every Cheshire town is Stockport).
"""

from __future__ import annotations

from typing import Final


# Region -> postcode areas. A trailing "*" marks an area dominated by the city of the same
# index in `_AREA_CITIES` below.
def _words(text: str) -> list[str]:
    return text.split()


_LONDON_AREAS: Final = "E EC N NW SE SW W WC BR CR EN HA IG KT RM SM TW UB"
_AREAS_BY_REGION: Final[dict[str, str]] = {
    "London": _LONDON_AREAS,
    "South East": "BN CT DA GU HP ME MK OX PO RG RH SL SO TN",
    "East of England": "AL CB CM CO IP LU NR PE SG SS WD",
    "South West": "BA BH BS DT EX GL PL SN SP TA TQ TR",
    "West Midlands": "B CV DY HR ST TF WR WS WV",
    "East Midlands": "DE LE LN NG NN",
    "Yorkshire and The Humber": "BD DN HD HG HU HX LS S WF YO",
    "North West": "BB BL CA CH CW FY L LA M OL PR SK WA WN",
    "North East": "DH DL NE SR TS",
    "Wales": "CF LD LL NP SA",
    "Scotland": "AB DD DG EH FK G HS IV KA KW KY ML PA PH TD ZE",
    "Northern Ireland": "BT",
}  # fmt: skip
_AREA_CITIES: Final[dict[str, str]] = {
    **dict.fromkeys(_words(_LONDON_AREAS), "London"),
    "M": "Manchester", "B": "Birmingham", "LS": "Leeds", "L": "Liverpool", "S": "Sheffield",
    "G": "Glasgow", "EH": "Edinburgh", "BS": "Bristol", "NE": "Newcastle", "NG": "Nottingham",
    "LE": "Leicester", "CF": "Cardiff", "BT": "Belfast", "CB": "Cambridge", "OX": "Oxford",
    "AB": "Aberdeen", "CV": "Coventry", "BN": "Brighton", "RG": "Reading", "SO": "Southampton",
    "PO": "Portsmouth", "NR": "Norwich", "YO": "York", "EX": "Exeter", "PL": "Plymouth",
    "DD": "Dundee", "MK": "Milton Keynes", "DE": "Derby", "HU": "Hull", "SN": "Swindon",
    "BA": "Bath",
}  # fmt: skip

POSTCODE_AREA_REGION: Final[dict[str, str]] = {
    area: region for region, areas in _AREAS_BY_REGION.items() for area in _words(areas)
}
POSTCODE_AREA_CITY: Final[dict[str, str]] = _AREA_CITIES

_CITIES_BY_REGION: Final[dict[str, str]] = {
    "London": "London",
    "South East": (
        "Brighton|Canterbury|Guildford|Milton Keynes|Oxford|Portsmouth|Reading|Slough|Southampton"
        "|Winchester|Basingstoke|Bracknell|Maidenhead|Crawley|Medway|Tunbridge Wells|Woking"
    ),
    "East of England": (
        "Cambridge|Norwich|Ipswich|Luton|Peterborough|St Albans|Watford|Colchester|Chelmsford"
        "|Hemel Hempstead|Stevenage"
    ),
    "South West": "Bristol|Bath|Exeter|Plymouth|Swindon|Gloucester|Cheltenham|Bournemouth",
    "West Midlands": "Birmingham|Coventry|Wolverhampton|Worcester|Stoke-on-Trent|Telford",
    "East Midlands": "Nottingham|Leicester|Derby|Lincoln|Northampton",
    "Yorkshire and The Humber": "Leeds|Sheffield|Bradford|York|Hull|Harrogate",
    "North West": "Manchester|Liverpool|Salford|Preston|Chester|Warrington",
    "North East": "Newcastle|Sunderland|Durham|Middlesbrough",
    "Wales": "Cardiff|Swansea|Newport",
    "Scotland": "Edinburgh|Glasgow|Aberdeen|Dundee|Inverness|Stirling",
    "Northern Ireland": "Belfast",
}  # fmt: skip
CITY_REGION: Final[dict[str, str]] = {
    city: region for region, cities in _CITIES_BY_REGION.items() for city in cities.split("|")
}
CITY_ALIASES: Final[dict[str, str]] = {
    "greater london": "London",
    "central london": "London",
    "city of london": "London",
    "canary wharf": "London",
    "newcastle upon tyne": "Newcastle",
    "kingston upon hull": "Hull",
}
REGION_NAMES: Final[frozenset[str]] = frozenset(
    {*_AREAS_BY_REGION, "England"} - {"London"}  # "London" is matched as a city
)
NATION_REGIONS: Final[frozenset[str]] = frozenset({"Wales", "Scotland", "Northern Ireland"})

UK_TOKENS: Final[frozenset[str]] = frozenset(
    {"uk", "u.k.", "united kingdom", "gb", "great britain", "britain", "england"}
)
FOREIGN_COUNTRIES: Final[dict[str, str]] = {
    "united states": "US", "usa": "US", "u.s.": "US", "u.s.a.": "US",
    "canada": "CA", "ireland": "IE", "republic of ireland": "IE", "germany": "DE",
    "france": "FR", "spain": "ES", "italy": "IT", "netherlands": "NL", "portugal": "PT",
    "poland": "PL", "sweden": "SE", "switzerland": "CH", "india": "IN", "australia": "AU",
    "singapore": "SG", "israel": "IL", "japan": "JP", "new york": "US", "san francisco": "US",
}  # fmt: skip
US_STATE_CODES: Final[frozenset[str]] = frozenset(
    _words(
        "AL AK AZ AR CA CO CT FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH "
        "NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC"
    )
)
CANADIAN_PROVINCE_CODES: Final[frozenset[str]] = frozenset(_words("ON BC QC MB NS NB NL PE"))
