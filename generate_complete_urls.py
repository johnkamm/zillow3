"""
Generate complete Zillow search URLs including all duplicate township instances
Uses Census API to get county names for disambiguation
Adds 0.2 degree padding to bounding boxes to catch properties near boundaries
"""
import json
import urllib.parse
import sys
import requests
import time

if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')

from gis_handler import MichiganTownshipGIS


def get_county_for_township(gdf_row):
    """
    Get county name for a township using Census API

    Args:
        gdf_row: GeoDataFrame row with township data

    Returns:
        str: County name or None
    """
    try:
        # Get centroid of township
        centroid = gdf_row.geometry.centroid
        lat, lon = centroid.y, centroid.x

        # Query Census API
        params = {
            'x': lon,
            'y': lat,
            'benchmark': 'Public_AR_Current',
            'vintage': 'Current_Current',
            'format': 'json'
        }

        response = requests.get(
            'https://geocoding.geo.census.gov/geocoder/geographies/coordinates',
            params=params,
            timeout=15
        )
        data = response.json()

        matches = data.get('result', {}).get('geographies', {})
        counties = matches.get('Counties', [])

        if counties:
            county_name = counties[0].get('NAME', '')
            # Remove " County" suffix
            return county_name.replace(' County', '')

        return None

    except Exception as e:
        print(f"Warning: Could not get county for {gdf_row['Name']}: {e}")
        return None


def generate_zillow_search_url(bbox, township_label, min_lot_size_acres=20):
    """
    Generate a Zillow search URL for a specific bounding box
    """
    min_lot_size_sqft = int(min_lot_size_acres * 43560)

    search_query = {
        "isMapVisible": True,
        "mapBounds": {
            "west": bbox['min_lon'],
            "east": bbox['max_lon'],
            "south": bbox['min_lat'],
            "north": bbox['max_lat']
        },
        "mapZoom": 12,
        "filterState": {
            "sort": {
                "value": "days"
            },
            "lot": {
                "min": min_lot_size_sqft,
                "max": None
            }
        },
        "isListVisible": True
    }

    search_query_json = json.dumps(search_query, separators=(',', ':'))
    encoded_query = urllib.parse.quote(search_query_json)

    url = f"https://www.zillow.com/homes/for_sale/?searchQueryState={encoded_query}"

    return url


def main():
    """
    Generate complete URLs for all 29 target townships
    """
    print("="*80)
    print("COMPLETE ZILLOW URL GENERATOR (with County Disambiguation)")
    print("="*80)

    # Initialize GIS handler
    gis = MichiganTownshipGIS('michigan_townships.geojson')
    gis.load_geojson()
    gis.load_target_townships()

    print(f"\nLoaded {len(gis.target_townships_gdf)} target township instances")

    # Count duplicate names
    name_counts = {}
    for _, row in gis.target_townships_gdf.iterrows():
        name = row['Name']
        name_counts[name] = name_counts.get(name, 0) + 1

    duplicates = {name: count for name, count in name_counts.items() if count > 1}
    if duplicates:
        print(f"\nFound {len(duplicates)} township names with multiple instances:")
        for name, count in sorted(duplicates.items()):
            print(f"  - {name}: {count} instances")

    print("\n" + "="*80)
    print("Generating URLs for all townships (including county info)...")
    print("="*80)

    urls = []

    for idx, row in gis.target_townships_gdf.iterrows():
        township_name = row['Name']
        fips_code = row['FIPSCode']

        # Get classification
        normalized_name = gis._normalize_township_name(township_name)
        classification = gis.township_classification.get(normalized_name, 'UNKNOWN')

        # Get bounding box with 0.1 degree padding
        bounds = row.geometry.bounds
        min_lon, min_lat, max_lon, max_lat = bounds

        # Add 0.1 degree padding to catch properties near boundaries
        padding = 0.1
        bbox = {
            'min_lat': min_lat - padding,
            'max_lat': max_lat + padding,
            'min_lon': min_lon - padding,
            'max_lon': max_lon + padding
        }

        # Determine if we need county disambiguation
        if name_counts[township_name] > 1:
            # Get county name
            print(f"Getting county for {township_name} (FIPS {fips_code})...")
            county = get_county_for_township(row)
            time.sleep(0.5)  # Be respectful to Census API

            if county:
                display_name = f"{township_name} ({county})"
            else:
                display_name = f"{township_name} (FIPS {fips_code})"
        else:
            display_name = township_name
            county = None

        # Generate URL
        url = generate_zillow_search_url(bbox, display_name, min_lot_size_acres=20)

        urls.append({
            'township': township_name,
            'display_name': display_name,
            'county': county,
            'fips_code': fips_code,
            'classification': classification,
            'bbox': bbox,
            'url': url
        })

    # Sort by classification then by display name
    classification_order = {'Y': 1, 'YQ': 2, 'M': 3}
    urls.sort(key=lambda x: (classification_order.get(x['classification'], 4), x['display_name']))

    print("\n" + "="*80)
    print(f"Generated {len(urls)} URLs")
    print("="*80)

    # Print summary by classification
    for classification in ['Y', 'YQ', 'M']:
        classification_urls = [u for u in urls if u['classification'] == classification]
        if classification_urls:
            label = {'Y': 'YES', 'YQ': 'Yes?', 'M': 'MAYBE'}[classification]
            print(f"\n{label} Townships ({len(classification_urls)}):")
            for url_info in classification_urls:
                county_str = f" [{url_info['county']}]" if url_info['county'] else ""
                print(f"  - {url_info['display_name']} (FIPS {url_info['fips_code']}){county_str}")

    # Save to file
    output_file = 'complete_township_urls.json'
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump({
            'total_townships': len(urls),
            'townships': urls
        }, f, indent=2)

    print(f"\n✓ Saved complete URLs to: {output_file}")

    # Generate Python code snippet
    print("\n" + "="*80)
    print("PYTHON CODE FOR ztest.py:")
    print("="*80)
    print("\nurls = [")
    for url_info in urls:
        print(f'    ("{url_info["url"]}", "{url_info["display_name"]}"),')
    print("]")
    print("\n" + "="*80)


if __name__ == "__main__":
    main()
