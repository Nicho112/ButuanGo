"""SAMPLE / PLACEHOLDER network so the system can be demonstrated end to end.

!! None of these coordinates, stop sequences, speeds or fares are verified DATSCO data. !!
Every record is created with is_verified=False so the UI shows a warning banner.
Replace them through the admin portal (or `load_network`) with surveyed / approved data.
"""
from decimal import ROUND_HALF_UP, Decimal
import math

from .geo import haversine_km
from .models import BoardingStop, DatscoRoute, DestinationArea, FareMatrix, RouteStop

    # not verified DATSCO data
STOPS = {  # key: (name, type, lat, lng) 
    "CH": ("Butuan City Hall", "Transfer Point", 8.952599914086784, 125.52879142118249),
    "RP": ("Robinsons Place Butuan", "Stop", 8.9428920584831, 125.51980107523336),
    "BT": ("Butuan Bus Terminal", "Terminal", 8.959273122228478, 125.5357398821315),
    "LX": ("Libertad Crossing", "Transfer Point", 8.9443365283048, 125.5035498661294),
    "LM": ("Langihan Public Market", "Terminal", 8.95821479725626, 125.53360619248726),
    "LT": ("Langihan Barangay Hall", "Stop", 8.959468170886062, 125.53268487117826),
    "SJ": ("Saint Joseph Institute of Technology", "Stop", 8.951678384157786, 125.54118012344193),
    "AP": ("Agusan Pequeno Crossing", "Stop", 8.9405, 125.5255), 
    "BJ": ("Bancasi Junction", "Transfer Point", 8.946816766140264, 125.48025298695568),
    "BA": ("Bancasi Airport", "Terminal", 8.948039546203331, 125.48088744132578),
    "AJ": ("Ampayon Junction", "Stop", 8.961792456128705, 125.60273809676478),
    "AT": ("Ampayon Terminal", "Terminal", 8.96068614236709, 125.60047827623373),
    "H1": ("Butuan-Nasipit Hwy Stop A", "Stop", 8.976741051610965, 125.3644348899905),
    "H2": ("Butuan-Nasipit Hwy Stop B", "Stop", 8.979696258511956, 125.33808328339418),
    "NT": ("Nasipit Terminal", "Terminal", 8.988744598357671, 125.28881694722513),
}
ROUTES = [  # code, name, color, avg km/h, stop keys
    ("R-01", "Intracity Route 1", "#2864d8", 18, ["CH", "RP", "BT", "LX", "LM"]),
    ("R-02", "Intracity Route 2", "#14956e", 18, ["CH", "SJ", "AP", "BJ", "BA"]),
    ("R-10", "Intracity Route 10", "#e9942d", 18, ["BT", "RP", "CH", "AJ", "AT"]),
    ("R-13", "Intracity Route 13", "#7c64d9", 18, ["LM", "LX", "BT", "SJ", "AP"]),
    ("LANG", "Langihan Route", "#d6456b", 20, ["CH", "RP", "BT", "LM", "LT"]),
    ("B-NAS", "Butuan-Nasipit Route", "#0f8aa8", 35, ["BT", "LX", "BJ", "H1", "H2", "NT"]),
]
DESTINATIONS = [  # name, category, municipality, nearest stop key, lat, lng
    ("Butuan City Hall", "POI", "Butuan City", "CH", 8.952599914086784, 125.52879142118249),
    ("Langihan Public Market", "Market", "Butuan City", "LM", 8.95821479725626, 125.53360619248726),
    ("Butuan Bus Terminal", "Terminal", "Butuan City", "BT", 8.959273122228478, 125.5357398821315),
    ("Robinsons Place Butuan", "POI", "Butuan City", "RP", 8.9428920584831, 125.51980107523336),
    ("Saint Joseph Institute of Technology", "School", "Butuan City", "SJ", 8.951678384157786, 125.54118012344193),
    ("Bancasi Airport", "POI", "Butuan City", "BA", 8.948039546203331, 125.48088744132578),
    ("Ampayon", "Barangay", "Butuan City", "AT", 8.961792456128705, 125.60273809676478),
    ("Nasipit", "Terminal", "Nasipit (Agusan del Norte)", "NT", 8.988744598357671, 125.28881694722513),
]

def sample_fare(km):
    """Placeholder fare formula used only to populate sample matrix rows."""
    extra = max(0.0, km - 4.0)
    return (Decimal("13.00") + Decimal("1.80") * math.ceil(extra)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def load_sample(circuity=1.25):
    stops = {}
    for k, (n, t, la, ln) in STOPS.items():
        stops[k] = BoardingStop.objects.create(stop_name=n, stop_type=t, latitude=la, longitude=ln, is_verified=False)
    for code, name, color, speed, keys in ROUTES:
        r = DatscoRoute.objects.create(route_code=code, route_name=name, line_color_hex=color,
                                       avg_speed_kmh=speed, is_verified=False)
        RouteStop.objects.bulk_create([RouteStop(route=r, stop=stops[k], stop_sequence=i)
                                       for i, k in enumerate(keys, start=1)])
        fares = []
        for i, ka in enumerate(keys):
            for kb in keys[i + 1:]:
                a, b = stops[ka], stops[kb]
                km = haversine_km(a.latitude, a.longitude, b.latitude, b.longitude) * circuity
                fares.append(FareMatrix(route=r, boarding_stop=a, alighting_stop=b, passenger_category="Regular",
                                        fare_amount_php=sample_fare(km), distance_km=round(km, 2), is_verified=False))
        FareMatrix.objects.bulk_create(fares)
    for n, cat, mun, key, la, ln in DESTINATIONS:
        DestinationArea.objects.create(destination_name=n, category=cat, municipality_city=mun,
                                       nearest_stop=stops[key], latitude=la, longitude=ln, is_verified=False)
