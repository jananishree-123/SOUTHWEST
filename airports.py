from typing import Optional

SOUTHWEST_AIRPORTS = {
    "ALB": {"city": "Albany", "state": "NY", "country": "USA", "region": "Northeast"},
    "ABQ": {"city": "Albuquerque", "state": "NM", "country": "USA", "region": "Southwest"},
    "AMA": {"city": "Amarillo", "state": "TX", "country": "USA", "region": "Southwest"},
    "ANC": {"city": "Anchorage", "state": "AK", "country": "USA", "region": "West"},
    "AUA": {"city": "Aruba", "state": "Aruba", "country": "Aruba", "region": "Caribbean"},
    "ATL": {"city": "Atlanta", "state": "GA", "country": "USA", "region": "Southeast"},
    "AUS": {"city": "Austin", "state": "TX", "country": "USA", "region": "Southwest"},
    "BWI": {"city": "Baltimore Washington", "state": "MD", "country": "USA", "region": "Northeast"},
    "BZE": {"city": "Belize City", "state": "Belize", "country": "Belize", "region": "Mexico & Central America"},
    "BHM": {"city": "Birmingham", "state": "AL", "country": "USA", "region": "Southeast"},
    "BOI": {"city": "Boise", "state": "ID", "country": "USA", "region": "West"},
    "BOS": {"city": "Boston", "state": "MA", "country": "USA", "region": "Northeast"},
    "BZN": {"city": "Bozeman", "state": "MT", "country": "USA", "region": "West"},
    "BUF": {"city": "Buffalo", "state": "NY", "country": "USA", "region": "Northeast"},
    "BUR": {"city": "Burbank", "state": "CA", "country": "USA", "region": "West"},
    "CUN": {"city": "Cancun", "state": "Mexico", "country": "Mexico", "region": "Mexico & Central America"},
    "CHS": {"city": "Charleston", "state": "SC", "country": "USA", "region": "Southeast"},
    "CLT": {"city": "Charlotte", "state": "NC", "country": "USA", "region": "Southeast"},
    "MDW": {"city": "Chicago Midway", "state": "IL", "country": "USA", "region": "Midwest"},
    "ORD": {"city": "Chicago O'Hare", "state": "IL", "country": "USA", "region": "Midwest"},
    "CVG": {"city": "Cincinnati", "state": "OH", "country": "USA", "region": "Midwest"},
    "CLE": {"city": "Cleveland", "state": "OH", "country": "USA", "region": "Midwest"},
    "COS": {"city": "Colorado Springs", "state": "CO", "country": "USA", "region": "West"},
    "CMH": {"city": "Columbus", "state": "OH", "country": "USA", "region": "Midwest"},
    "CRP": {"city": "Corpus Christi", "state": "TX", "country": "USA", "region": "Southwest"},
    "DAL": {"city": "Dallas Love Field", "state": "TX", "country": "USA", "region": "Southwest"},
    "DEN": {"city": "Denver", "state": "CO", "country": "USA", "region": "West"},
    "DSM": {"city": "Des Moines", "state": "IA", "country": "USA", "region": "Midwest"},
    "VPS": {"city": "Destin", "state": "FL", "country": "USA", "region": "Southeast"},
    "DTW": {"city": "Detroit", "state": "MI", "country": "USA", "region": "Midwest"},
    "ELP": {"city": "El Paso", "state": "TX", "country": "USA", "region": "Southwest"},
    "EUG": {"city": "Eugene", "state": "OR", "country": "USA", "region": "West"},
    "FLL": {"city": "Fort Lauderdale", "state": "FL", "country": "USA", "region": "Southeast"},
    "RSW": {"city": "Fort Myers", "state": "FL", "country": "USA", "region": "Southeast"},
    "FAT": {"city": "Fresno", "state": "CA", "country": "USA", "region": "West"},
    "GCM": {"city": "Grand Cayman", "state": "Cayman Islands", "country": "Cayman Islands", "region": "Caribbean"},
    "GRR": {"city": "Grand Rapids", "state": "MI", "country": "USA", "region": "Midwest"},
    "GSP": {"city": "Greenville", "state": "SC", "country": "USA", "region": "Southeast"},
    "HRL": {"city": "Harlingen", "state": "TX", "country": "USA", "region": "Southwest"},
    "BDL": {"city": "Hartford", "state": "CT", "country": "USA", "region": "Northeast"},
    "HAV": {"city": "Havana", "state": "Cuba", "country": "Cuba", "region": "Caribbean"},
    "ITO": {"city": "Hilo", "state": "HI", "country": "USA", "region": "Hawaii"},
    "HNL": {"city": "Honolulu", "state": "HI", "country": "USA", "region": "Hawaii"},
    "HOU": {"city": "Houston Hobby", "state": "TX", "country": "USA", "region": "Southwest"},
    "IND": {"city": "Indianapolis", "state": "IN", "country": "USA", "region": "Midwest"},
    "JAN": {"city": "Jackson", "state": "MS", "country": "USA", "region": "Southeast"},
    "JAX": {"city": "Jacksonville", "state": "FL", "country": "USA", "region": "Southeast"},
    "OGG": {"city": "Kahului Maui", "state": "HI", "country": "USA", "region": "Hawaii"},
    "MCI": {"city": "Kansas City", "state": "MO", "country": "USA", "region": "Midwest"},
    "TYS": {"city": "Knoxville", "state": "TN", "country": "USA", "region": "Southeast"},
    "KOA": {"city": "Kona", "state": "HI", "country": "USA", "region": "Hawaii"},
    "LAS": {"city": "Las Vegas", "state": "NV", "country": "USA", "region": "West"},
    "LIR": {"city": "Liberia", "state": "Costa Rica", "country": "Costa Rica", "region": "Mexico & Central America"},
    "LIH": {"city": "Lihue Kauai", "state": "HI", "country": "USA", "region": "Hawaii"},
    "LIT": {"city": "Little Rock", "state": "AR", "country": "USA", "region": "Southeast"},
    "LGB": {"city": "Long Beach", "state": "CA", "country": "USA", "region": "West"},
    "ISP": {"city": "Long Island", "state": "NY", "country": "USA", "region": "Northeast"},
    "LAX": {"city": "Los Angeles", "state": "CA", "country": "USA", "region": "West"},
    "SJD": {"city": "Los Cabos", "state": "Mexico", "country": "Mexico", "region": "Mexico & Central America"},
    "SDF": {"city": "Louisville", "state": "KY", "country": "USA", "region": "Midwest"},
    "LBB": {"city": "Lubbock", "state": "TX", "country": "USA", "region": "Southwest"},
    "MHT": {"city": "Manchester", "state": "NH", "country": "USA", "region": "Northeast"},
    "MEM": {"city": "Memphis", "state": "TN", "country": "USA", "region": "Southeast"},
    "MIA": {"city": "Miami", "state": "FL", "country": "USA", "region": "Southeast"},
    "MAF": {"city": "Midland", "state": "TX", "country": "USA", "region": "Southwest"},
    "MKE": {"city": "Milwaukee", "state": "WI", "country": "USA", "region": "Midwest"},
    "MSP": {"city": "Minneapolis", "state": "MN", "country": "USA", "region": "Midwest"},
    "MBJ": {"city": "Montego Bay", "state": "Jamaica", "country": "Jamaica", "region": "Caribbean"},
    "MTJ": {"city": "Montrose", "state": "CO", "country": "USA", "region": "West"},
    "MYR": {"city": "Myrtle Beach", "state": "SC", "country": "USA", "region": "Southeast"},
    "BNA": {"city": "Nashville", "state": "TN", "country": "USA", "region": "Southeast"},
    "NAS": {"city": "Nassau", "state": "Bahamas", "country": "Bahamas", "region": "Caribbean"},
    "MSY": {"city": "New Orleans", "state": "LA", "country": "USA", "region": "Southeast"},
    "LGA": {"city": "New York LaGuardia", "state": "NY", "country": "USA", "region": "Northeast"},
    "ORF": {"city": "Norfolk", "state": "VA", "country": "USA", "region": "Southeast"},
    "OAK": {"city": "Oakland", "state": "CA", "country": "USA", "region": "West"},
    "OKC": {"city": "Oklahoma City", "state": "OK", "country": "USA", "region": "Midwest"},
    "OMA": {"city": "Omaha", "state": "NE", "country": "USA", "region": "Midwest"},
    "ONT": {"city": "Ontario", "state": "CA", "country": "USA", "region": "West"},
    "SNA": {"city": "Orange County", "state": "CA", "country": "USA", "region": "West"},
    "MCO": {"city": "Orlando", "state": "FL", "country": "USA", "region": "Southeast"},
    "PSP": {"city": "Palm Springs", "state": "CA", "country": "USA", "region": "West"},
    "ECP": {"city": "Panama City Beach", "state": "FL", "country": "USA", "region": "Southeast"},
    "PNS": {"city": "Pensacola", "state": "FL", "country": "USA", "region": "Southeast"},
    "PHL": {"city": "Philadelphia", "state": "PA", "country": "USA", "region": "Northeast"},
    "PHX": {"city": "Phoenix", "state": "AZ", "country": "USA", "region": "West"},
    "PIT": {"city": "Pittsburgh", "state": "PA", "country": "USA", "region": "Northeast"},
    "PWM": {"city": "Portland", "state": "ME", "country": "USA", "region": "Northeast"},
    "PDX": {"city": "Portland", "state": "OR", "country": "USA", "region": "West"},
    "PVD": {"city": "Providence", "state": "RI", "country": "USA", "region": "Northeast"},
    "PLS": {"city": "Providenciales", "state": "Turks and Caicos", "country": "Turks and Caicos", "region": "Caribbean"},
    "PVR": {"city": "Puerto Vallarta", "state": "Mexico", "country": "Mexico", "region": "Mexico & Central America"},
    "PUJ": {"city": "Punta Cana", "state": "Dominican Republic", "country": "Dominican Republic", "region": "Caribbean"},
    "RDU": {"city": "Raleigh Durham", "state": "NC", "country": "USA", "region": "Southeast"},
    "RNO": {"city": "Reno", "state": "NV", "country": "USA", "region": "West"},
    "RIC": {"city": "Richmond", "state": "VA", "country": "USA", "region": "Southeast"},
    "ROC": {"city": "Rochester", "state": "NY", "country": "USA", "region": "Northeast"},
    "SMF": {"city": "Sacramento", "state": "CA", "country": "USA", "region": "West"},
    "SLC": {"city": "Salt Lake City", "state": "UT", "country": "USA", "region": "West"},
    "SAT": {"city": "San Antonio", "state": "TX", "country": "USA", "region": "Southwest"},
    "SAN": {"city": "San Diego", "state": "CA", "country": "USA", "region": "West"},
    "SFO": {"city": "San Francisco", "state": "CA", "country": "USA", "region": "West"},
    "SJC": {"city": "San Jose", "state": "CA", "country": "USA", "region": "West"},
    "SJO": {"city": "San Jose", "state": "Costa Rica", "country": "Costa Rica", "region": "Mexico & Central America"},
    "SJU": {"city": "San Juan", "state": "PR", "country": "PR", "region": "Caribbean"},
    "SBA": {"city": "Santa Barbara", "state": "CA", "country": "USA", "region": "West"},
    "STS": {"city": "Santa Rosa", "state": "CA", "country": "USA", "region": "West"},
    "SRQ": {"city": "Sarasota", "state": "FL", "country": "USA", "region": "Southeast"},
    "SAV": {"city": "Savannah", "state": "GA", "country": "USA", "region": "Southeast"},
    "SEA": {"city": "Seattle", "state": "WA", "country": "USA", "region": "West"},
    "GEG": {"city": "Spokane", "state": "WA", "country": "USA", "region": "West"},
    "STL": {"city": "St Louis", "state": "MO", "country": "USA", "region": "Midwest"},
    "SXM": {"city": "St Maarten", "state": "St Maarten", "country": "St Maarten", "region": "Caribbean"},
    "STT": {"city": "St Thomas", "state": "VI", "country": "VI", "region": "Caribbean"},
    "HDN": {"city": "Steamboat Springs", "state": "CO", "country": "USA", "region": "West"},
    "TPA": {"city": "Tampa", "state": "FL", "country": "USA", "region": "Southeast"},
    "TUS": {"city": "Tucson", "state": "AZ", "country": "USA", "region": "West"},
    "TUL": {"city": "Tulsa", "state": "OK", "country": "USA", "region": "Midwest"},
    "IAD": {"city": "Washington Dulles", "state": "DC", "country": "USA", "region": "Northeast"},
    "DCA": {"city": "Washington Reagan", "state": "DC", "country": "USA", "region": "Northeast"},
    "PBI": {"city": "West Palm Beach", "state": "FL", "country": "USA", "region": "Southeast"},
    "ICT": {"city": "Wichita", "state": "KS", "country": "USA", "region": "Midwest"},
}

AIRPORT_CODES = sorted(list(SOUTHWEST_AIRPORTS.keys()))

def validate_airport(code):
    """Returns True if the code exists in SOUTHWEST_AIRPORTS."""
    if not code: return False
    return code.upper() in SOUTHWEST_AIRPORTS

def resolve_airport_with_google_api(query: str, api_key: str) -> Optional[str]:
    """Uses Gemini 1.5 Flash via the Google API Key to resolve a query to a valid Southwest airport IATA code."""
    if not query or not api_key:
        return None
    import httpx
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={api_key}"
    headers = {"Content-Type": "application/json"}
    system_instruction = (
        "You are an airport locator helper. Map the user's city, place name, airport name, or zip code query "
        "to the 3-letter IATA code of the nearest or most appropriate Southwest Airlines airport. "
        "Respond with ONLY the 3-letter uppercase IATA code. No explanation, no other text."
    )
    user_prompt = f"Query: {query}"
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": user_prompt}
                ]
            }
        ],
        "systemInstruction": {
            "parts": [
                {"text": system_instruction}
            ]
        },
        "generationConfig": {
            "temperature": 0.0
        }
    }
    try:
        resp = httpx.post(url, headers=headers, json=payload, timeout=10.0)
        resp.raise_for_status()
        data = resp.json()
        code = data["candidates"][0]["content"]["parts"][0]["text"].strip().upper()
        code = "".join(c for c in code if c.isalnum())
        if len(code) == 3:
            return code
    except Exception:
        pass
    return None

def get_airport_display(code):
    """Returns a formatted string like 'Boston Logan MA - BOS'."""
    if not validate_airport(code):
        return f"Unknown - {code}"
    info = SOUTHWEST_AIRPORTS[code.upper()]
    return f"{info['city']} {info['state']} - {code.upper()}"

def get_airports_by_region():
    """Groups airports by region for the reference panel."""
    regions = {}
    for code, info in SOUTHWEST_AIRPORTS.items():
        region = info['region']
        if region not in regions:
            regions[region] = []
        regions[region].append({
            "code": code,
            "city": info['city'],
            "state": info['state']
        })
    # Sort regions for consistent display
    sorted_regions = ["Northeast", "Southeast", "Midwest", "Southwest", "West", "Hawaii", "Caribbean", "Mexico & Central America"]
    return {r: sorted(regions[r], key=lambda x: x['city']) for r in sorted_regions if r in regions}
