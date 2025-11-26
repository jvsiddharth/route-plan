import os
import csv
import math
import requests
import json

from django.conf import settings
from django.urls import path
from django.http import JsonResponse
from django.core.management import execute_from_command_line
from django.views.decorators.csrf import csrf_exempt

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Django config
if not settings.configured:
    settings.configure(
        DEBUG=True,
        ROOT_URLCONF=__name__,
        SECRET_KEY="testkey",
        ALLOWED_HOSTS=["*"],
        INSTALLED_APPS=[
            "django.contrib.contenttypes",
            "django.contrib.auth",
        ],
        MIDDLEWARE=[],
    )

import django
django.setup()

# ---------------------------------------------------------
# CONFIG
# ---------------------------------------------------------
CSV_PATH = os.path.join(BASE_DIR, "fuel.csv")
OSRM_ROUTE_URL = "http://router.project-osrm.org/route/v1/driving/{lon1},{lat1};{lon2},{lat2}"

VEHICLE_RANGE_MILES = 500         # max tank range
MPG = 10                           # miles per gallon

# ---------------------------------------------------------
# Load fuel CSV (we only need fuel price)
# ---------------------------------------------------------

def load_fuel_prices():
    prices = []
    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        for row in r:
            try:
                prices.append(float(row["Retail Price"]))
            except:
                pass
    return prices

FUEL_PRICES = load_fuel_prices()
CHEAPEST_PRICE = min(FUEL_PRICES) if FUEL_PRICES else 3.50

# ---------------------------------------------------------
# Utility Functions
# ---------------------------------------------------------

def haversine_miles(lat1, lon1, lat2, lon2):
    R = 6371000
    φ1, φ2 = math.radians(lat1), math.radians(lat2)
    dφ = math.radians(lat2 - lat1)
    dλ = math.radians(lon2 - lon1)
    a = math.sin(dφ/2)**2 + math.cos(φ1)*math.cos(φ2)*math.sin(dλ/2)**2
    meters = R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return meters / 1609.34


def call_osrm(lat1, lon1, lat2, lon2):
    """Call OSRM API and return route geometry + distance."""
    url = OSRM_ROUTE_URL.format(lon1=lon1, lat1=lat1, lon2=lon2, lat2=lat2)
    r = requests.get(url, params={"overview": "full", "geometries": "geojson"}, timeout=20)
    r.raise_for_status()
    data = r.json()["routes"][0]
    return {
        "coords": data["geometry"]["coordinates"],  # [lon, lat]
        "distance_m": data["distance"],
        "duration_s": data["duration"]
    }


def geocode_address(addr):
    """Use Nominatim to translate address into lat/lon."""
    import geopy
    from geopy.geocoders import Nominatim
    g = Nominatim(user_agent="fuel-route")
    loc = g.geocode(addr, timeout=10)
    if not loc:
        raise ValueError(f"Could not geocode: {addr}")
    return loc.latitude, loc.longitude

# ---------------------------------------------------------
# Fuel-up planning (NO stations, only route-based markers)
# ---------------------------------------------------------

def plan_fuel_stops(coords, total_miles):
    """
    Places a fuel-up marker on the route every time the vehicle
    exceeds 500 miles of travel. These points have lat/lon from the route itself.
    """
    stops = []
    remaining_range = VEHICLE_RANGE_MILES
    miles_since_last = 0

    for i in range(1, len(coords)):
        lon0, lat0 = coords[i-1]
        lon1, lat1 = coords[i]

        seg = haversine_miles(lat0, lon0, lat1, lon1)
        miles_since_last += seg

        if miles_since_last >= VEHICLE_RANGE_MILES:
            gallons = VEHICLE_RANGE_MILES / MPG
            stops.append({
                "lat": lat1,
                "lon": lon1,
                "miles_on_route": round(miles_since_last, 2),
                "fuel_gallons_purchased": round(gallons, 2),
                "note": "Fuel-up recommended at this point"
            })
            miles_since_last = 0  # reset for next tank

    total_gallons = total_miles / MPG
    total_cost = total_gallons * CHEAPEST_PRICE

    return {
        "stops": stops,
        "total_fuel_gallons": round(total_gallons, 2),
        "total_cost": round(total_cost, 2),
    }


# ---------------------------------------------------------
# API Endpoint
# ---------------------------------------------------------

@csrf_exempt
def plan_route(request):

    if request.method == "OPTIONS":
        r = JsonResponse({"status": "ok"})
        r["Access-Control-Allow-Origin"] = "*"
        r["Access-Control-Allow-Headers"] = "*"
        r["Access-Control-Allow-Methods"] = "*"
        return r

    if request.method != "POST":
        r = JsonResponse({"error": "POST only"}, status=405)
        r["Access-Control-Allow-Origin"] = "*"
        return r

    try:
        data = json.loads(request.body.decode())

        def resolve(x):
            if "lat" in x and "lon" in x:
                return float(x["lat"]), float(x["lon"])
            return geocode_address(x["address"])

        lat1, lon1 = resolve(data["start"])
        lat2, lon2 = resolve(data["end"])

        route = call_osrm(lat1, lon1, lat2, lon2)
        coords = route["coords"]
        total_miles = route["distance_m"] / 1609.34

        fuel = plan_fuel_stops(coords, total_miles)

        resp = JsonResponse({
            "route": {
                "distance_miles": round(total_miles, 2),
                "duration_s": int(route["duration_s"]),
                "geometry": {
                    "type": "LineString",
                    "coordinates": coords
                }
            },
            "fuel_stops": fuel["stops"],
            "total_fuel_gallons": fuel["total_fuel_gallons"],
            "total_cost": fuel["total_cost"]
        })

        resp["Access-Control-Allow-Origin"] = "*"
        resp["Access-Control-Allow-Headers"] = "*"
        resp["Access-Control-Allow-Methods"] = "*"
        return resp

    except Exception as e:
        r = JsonResponse({"error": str(e)}, status=500)
        r["Access-Control-Allow-Origin"] = "*"
        return r

# ---------------------------------------------------------
# URL routing
# ---------------------------------------------------------

urlpatterns = [
    path("plan-route/", plan_route),
]

# ---------------------------------------------------------
# Run server
# ---------------------------------------------------------

if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "__main__")
    execute_from_command_line(["main.py", "runserver", "8000"])

