"""anv_ref.py - reference tables shared by the app and its helpers (no Streamlit): US states, the ATC construction /
occupancy / modifier code lists from the workbook's Schemas sheet, geocode resolution labels, the per-location input
columns, and the Valuation Matrix (minimum building value per square foot by state and ATC construction class)."""
from __future__ import annotations

LARGE_NUMBER_MAX = 999_999_999_999  # effectively unbounded for insurance values

# --------------------------------------------------------------------------
# Reference data - extracted directly from the workbook's "Schemas" sheet.
# --------------------------------------------------------------------------

US_STATES = [
    ("AK","Alaska"),("AL","Alabama"),("AR","Arkansas"),("AZ","Arizona"),("CA","California"),
    ("CO","Colorado"),("CT","Connecticut"),("DC","District of Columbia"),("DE","Delaware"),
    ("FL","Florida"),("GA","Georgia"),("HI","Hawaii"),("IA","Iowa"),("ID","Idaho"),
    ("IL","Illinois"),("IN","Indiana"),("KS","Kansas"),("KY","Kentucky"),("LA","Louisiana"),
    ("MA","Massachusetts"),("MD","Maryland"),("ME","Maine"),("MI","Michigan"),("MN","Minnesota"),
    ("MO","Missouri"),("MS","Mississippi"),("MT","Montana"),("NC","North Carolina"),
    ("ND","North Dakota"),("NE","Nebraska"),("NH","New Hampshire"),("NJ","New Jersey"),
    ("NM","New Mexico"),("NV","Nevada"),("NY","New York"),("OH","Ohio"),("OK","Oklahoma"),
    ("OR","Oregon"),("PA","Pennsylvania"),("RI","Rhode Island"),("SC","South Carolina"),
    ("SD","South Dakota"),("TN","Tennessee"),("TX","Texas"),("UT","Utah"),("VA","Virginia"),
    ("VT","Vermont"),("WA","Washington"),("WI","Wisconsin"),("WV","West Virginia"),("WY","Wyoming"),
]
STATE_CODE_TO_NAME = {c: n for c, n in US_STATES}
STATE_NAME_TO_CODE = {n.upper(): c for c, n in US_STATES}

CONSTRUCTION = [
    (0,"ATC 0 - Unknown"),(1,"ATC 1 - Wood Frame"),(2,"ATC 2 - Light Metal"),
    (3,"ATC 3 - Unreinforced Masonry Wall"),(4,"ATC 4 - URM Wall with Frame"),
    (5,"ATC 5 - RC Shear Wall with Frame"),(6,"ATC 6 - RC Shear Wall without Frame"),
    (7,"ATC 7 - RM Shear Wall"),(8,"ATC 8 - RM Shear Wall with Frame"),
    (9,"ATC 9 - Braced Steel Frame"),(10,"ATC 10 - Moment Steel Frame (Perimeter)"),
    (11,"ATC 11 - Moment Steel Frame (Distributed)"),(12,"ATC 12 - Ductile RC Frame (Distributed)"),
    (13,"ATC 13 - Non-Ductile RC Frame (Distributed)"),(14,"ATC 14 - Precast Concrete (Non Tilt-Up)"),
    (15,"ATC 15 - Long Span"),(16,"ATC 16 - Tilt-Up"),
    (80,"ATC 80 - Reinforced Concrete Frame with Wood Frame in the Upper Floors"),
    (81,"ATC 81 - Steel Frame with Wood Frame in the Upper Floors"),
]
OCCUPANCY = [
    (0,"ATC 0 - Unknown"),(1,"ATC 1 - Permanent Dwelling Single Family Housing"),
    (2,"ATC 2 - Permanent Dwelling Multi Family Housing"),(3,"ATC 3 - Temporary Lodging"),
    (4,"ATC 4 - Group Instutional Housing"),(5,"ATC 5 - Retail"),(6,"ATC 6 - Wholesale Trade"),
    (7,"ATC 7 - Personal and Repair Services"),(8,"ATC 8 - Professional Terchnical and Business Services"),
    (9,"ATC 9 - Health Care Services"),(10,"ATC 10 - Entertainment and recreation"),(11,"ATC 11 - Parking"),
    (12,"ATC 12 - Heavy Fabrication and Assembly"),(13,"ATC 13 - Light Fabrication and Assembly"),
    (14,"ATC 14 - Food and Drugs Processing"),(15,"ATC 15 - Chemicals processing"),
    (16,"ATC 16 - Metal and minerals processing"),(17,"ATC 17 - High technology"),
    (18,"ATC 18 - Construction"),(19,"ATC 19 - Petroleum"),(20,"ATC 20 - Agriculture"),
    (21,"ATC 21 - Mining"),(22,"ATC 22 - Religion and Nonprofit"),(23,"ATC 23 - General Services"),
    (24,"ATC 24 - Emergency response services"),(25,"ATC 25 - Education"),(26,"ATC 26 - Highway"),
    (27,"ATC 27 - Railroad"),(28,"ATC 28 - Air"),(29,"ATC 29 - Sea/ Water"),(30,"ATC 30 - Electrical"),
    (31,"ATC 31 - Water"),(32,"ATC 32 - Sanitary Sewer"),(33,"ATC 33 - Natural gas"),
    (34,"ATC 34 - Telephone and Telegraph"),(35,"ATC 35 - Communication (radio and TV)"),
    (36,"ATC 36 - Flood control"),(37,"ATC 37 - General commercial"),(38,"ATC 38 - General industrial"),
    (39,"ATC 39 - Miscellaneous"),(40,"ATC 40 - Mortgage-backed dwelling (Puerto Rico only)"),
    (41,"ATC 41 - Homeowner"),(42,"ATC 42 - Multi-family dwelling Homeowner Association"),
    (43,"ATC 43 - Multi-family dwelling Condo unit owner"),(44,"ATC 44 - Gas Service station"),
    (47,"ATC 47 - Restaurants"),(48,"ATC 48 - Casinos"),(49,"ATC 49 - Acute Care Services hospitals"),
    (50,"ATC 50 - OSHPD Acute Care Services Hospitals (California only)"),
    (51,"ATC 51 - Hotels - large"),(52,"ATC 52 - Hotels - small and medium"),
    (53,"ATC 53 - Rental - General Commercial"),(54,"ATC 54 - Universities and colleges"),
]
CONSTRUCTION_QUALITY = [(0,"Unknown"),(1,"Good"),(2,"Average"),(3,"Poor")]
CONTENTS_DAMAGE = [(0,"Unknown"),(1,"Highly Damageable"),(2,"Moderately Damageable"),
                    (3,"Damageable"),(4,"Slightly Damageable")]
PLAN_IRREGULARITY = [(0,"Unknown"),(1,"Regular"),(2,"Irregular (L, T shapes, etc.)")]
SOFT_STORY = [(0,"Unknown"),(1,"No"),(2,"Yes (open/weak first floor)")]
VERTICAL_IRREGULARITY = [(0,"Unknown"),(1,"No"),(2,"Yes (Significant setbacks/overhangs)")]
CLADDING_TYPE = [(0,"Unknown"),(1,"Glass"),(2,"Precast Concrete"),
                  (3,"URM - Full Thickness"),(4,"URM - Partial Thickness")]
SPRINKLER_TYPE = [(0,"Unknown"),(1,"Wet"),(2,"Dry")]
SPRINKLER_LEAKAGE = [(0,"Unknown (Average)"),(1,"Low"),(2,"High")]
FRAME_BOLTED = [(0,"Unknown"),(1,"Bolted"),(2,"Unbolted")]
ANCHORING = [(0,"Unknown"),(1,"Properly anchored (Tilt-up)"),(2,"Not properly anchored (Tilt-up)")]
ENGINEERED_FOUNDATION = [(0,"Unknown"),(1,"Yes"),(2,"No")]

RESOLUTION_LABELS = {
    0:"None",1:"Coordinate",2:"Parcel",3:"Street Block",4:"Street Name",5:"Postcode",
    6:"City District",7:"City",8:"District",9:"County",10:"State",11:"Accumulation Zone",
    12:"Multiple",13:"User Defined",14:"Country",
}
COARSE_RESOLUTION_FROM = 5      # Postcode or coarser = low-precision geocode (warned about)

# Map marker color by geocode precision tier (lower code = more precise). RGBA, 200 = slightly transparent.
RESOLUTION_COLOR = {
    1: [34, 139, 34, 200],    # Coordinate - dark green (best)
    2: [34, 139, 34, 200],    # Parcel - dark green
    3: [102, 189, 60, 200],   # Street Block - green
    4: [154, 205, 50, 200],   # Street Name - yellow-green
    5: [255, 193, 7, 200],    # Postcode - amber
    6: [255, 152, 0, 200],    # City District - orange
    7: [255, 152, 0, 200],    # City - orange
    8: [255, 87, 34, 200],    # District - deep orange
    9: [220, 53, 69, 200],    # County - red
    10: [178, 34, 52, 200],   # State - dark red
    11: [178, 34, 52, 200],   # Accumulation Zone - dark red
    12: [128, 0, 128, 200],   # Multiple - purple (ambiguous match)
    13: [128, 128, 128, 200], # User Defined - grey
    14: [96, 96, 96, 200],    # Country - dark grey (worst)
    0: [96, 96, 96, 200],     # None - dark grey
}
RESOLUTION_COLOR_ERROR = [214, 39, 40, 220]  # bright red - geocode call failed outright


def resolution_marker_color(resolution_code, geocoded_ok):
    """RGBA marker color by geocode precision. Failed lookups are always bright red."""
    if not geocoded_ok:
        return RESOLUTION_COLOR_ERROR
    try:
        code_int = int(resolution_code)
    except (TypeError, ValueError):
        return RESOLUTION_COLOR[0]
    return RESOLUTION_COLOR.get(code_int, RESOLUTION_COLOR[0])


def desc_to_code(pairs, description):
    for code, desc in pairs:
        if desc == description:
            return code
    return ""


def options_list(pairs):
    return [desc for _, desc in pairs]


# Default per-location field set (mirrors Data!B11:AV11 input columns).
# Default per-location field set (mirrors Data!B11:AV11 input columns).
# --------------------------------------------------------------------------

TEXT_FIELDS = ["LATITUDE", "LONGITUDE", "LOCNAME", "STREETNAME", "CITY", "COUNTY", "STATE", "ZIPCODE"]

LOCATION_INPUT_DEFAULTS = {
    "LOCNAME": "", "LATITUDE": "", "LONGITUDE": "", "STREETNAME": "", "CITY": "", "COUNTY": "", "STATE": "", "ZIPCODE": "",
    "Building Value": 0, "Contents": 0, "BI": 0,
    "Contents Damageability Grade": "Unknown",
    "Site Limit": 0, "Site Deductible": 0,
    "Combined Limit": 0, "Combined Deductible": 0,
    "Buildings Deductible": 0, "Contents Deductible": 0, "BI deductible": 0,
    "Construction": "ATC 0 - Unknown", "Occupancy": "ATC 0 - Unknown",
    "Number of Buildings": 1, "Number of Stories": 0,
    "Year Built (YYYY)": 0, "EQSL Y/N": "N", "Year Upgraded (YYYY)": 0,
    "Floor Area (SQ FT)": 0,
    "Construction Quality": "Unknown", "Plan Irregularity": "Unknown",
    "Soft Story": "Unknown", "Vertical Irregularity": "Unknown",
    "Cladding Type": "Unknown", "Frame Bolted": "Unknown", "Anchoring": "Unknown",
    "Engineered Foundation": "Unknown", "Sprinkler Type": "Unknown",
    "EQSL  Susceptibility": "Unknown (Average)",
    "Current Replacement Cost": 0, "Required Min $/sf": 0,
    "Min $/sf Flag": "", "Evaluated Building Value": 0,
}

LARGE_NUMBER_FIELDS = [
    "Building Value", "Contents", "BI", "Site Limit", "Site Deductible",
    "Combined Limit", "Combined Deductible", "Buildings Deductible",
    "Contents Deductible", "BI deductible", "Floor Area (SQ FT)",
    "Current Replacement Cost", "Required Min $/sf", "Evaluated Building Value",
]


# Valuation Matrix sheet: minimum building value ($ per sq ft) by state, in this ATC class order
MIN_PSF_ATC_ORDER = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 80, 81]
MIN_PSF = {
    'AK': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'AL': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'AR': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'AZ': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'CA': [135, 100, 170, 190, 240, 220, 135, 150, 195, 225, 240, 260, 225, 80, 230, 120, 160, 153],
    'CO': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'CT': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'DC': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'DE': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'FL': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'GA': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'HI': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'IA': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'ID': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'IL': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'IN': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'KS': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'KY': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'LA': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'MA': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'MD': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'ME': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'MI': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'MN': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'MO': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'MS': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'MT': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'NC': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'ND': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'NE': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'NH': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'NJ': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'NM': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'NV': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'NY': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'OH': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'OK': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'OR': [115, 85, 145, 160, 200, 185, 115, 125, 165, 190, 205, 220, 190, 65, 195, 100, 135, 130],
    'PA': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'RI': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'SC': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'SD': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'TN': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'TX': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'UT': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'VA': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'VT': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'WA': [125, 95, 160, 175, 220, 205, 125, 140, 180, 205, 225, 240, 205, 70, 215, 110, 148, 142],
    'WI': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'WV': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
    'WY': [105, 80, 130, 145, 185, 170, 105, 115, 150, 175, 185, 200, 175, 60, 180, 90, 123, 118],
}
