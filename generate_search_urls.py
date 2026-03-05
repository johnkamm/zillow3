"""
Generate Zillow search URLs for target Michigan townships using GIS bounding boxes
"""
import json
import urllib.parse
from gis_handler import MichiganTownshipGIS


def generate_zillow_search_url(bbox, township_name, min_lot_size_acres=20):
    """
    Generate a Zillow search URL for a specific bounding box

    Args:
        bbox: dict with min_lat, max_lat, min_lon, max_lon
        township_name: str, name of township (for reference)
        min_lot_size_acres: minimum lot size in acres (default 20)

    Returns:
        str: Zillow search URL
    """
    # Convert acres to square feet (1 acre = 43,560 sq ft)
    min_lot_size_sqft = int(min_lot_size_acres * 43560)

    # Zillow search query state structure
    search_query = {
        "isMapVisible": True,
        "mapBounds": {
            "west": bbox['min_lon'],
            "east": bbox['max_lon'],
            "south": bbox['min_lat'],
            "north": bbox['max_lat']
        },
        "mapZoom": 12,  # Adjust zoom level as needed
        "filterState": {
            "sort": {
                "value": "days"  # Sort by days on Zillow
            },
            "lot": {
                "min": min_lot_size_sqft,
                "max": None
            }
        },
        "isListVisible": True
    }

    # Convert to JSON and URL encode
    search_query_json = json.dumps(search_query, separators=(',', ':'))
    encoded_query = urllib.parse.quote(search_query_json)

    # Construct Zillow URL
    url = f"https://www.zillow.com/homes/for_sale/?searchQueryState={encoded_query}"

    return url


def generate_combined_search_url(gis_handler, min_lot_size_acres=20):
    """
    Generate a single Zillow search URL that encompasses all target townships

    Args:
        gis_handler: MichiganTownshipGIS instance
        min_lot_size_acres: minimum lot size in acres (default 20)

    Returns:
        tuple: (url, bbox_info)
    """
    combined_bbox = gis_handler.get_combined_bounding_box()

    if not combined_bbox:
        return None, None

    url = generate_zillow_search_url(combined_bbox, "All Target Townships", min_lot_size_acres)

    bbox_info = {
        'name': 'All Target Townships',
        'bbox': combined_bbox,
        'url': url
    }

    return url, bbox_info


def generate_individual_township_urls(gis_handler, min_lot_size_acres=20):
    """
    Generate individual Zillow search URLs for each target township

    Args:
        gis_handler: MichiganTownshipGIS instance
        min_lot_size_acres: minimum lot size in acres (default 20)

    Returns:
        list: List of dicts with township info and URLs
    """
    township_bboxes = gis_handler.get_township_bounding_boxes()

    urls = []
    for township_name, bbox_data in township_bboxes.items():
        url = generate_zillow_search_url(bbox_data, township_name, min_lot_size_acres)

        urls.append({
            'township': township_name,
            'fips_code': bbox_data['fips_code'],
            'classification': bbox_data['classification'],
            'bbox': {
                'min_lat': bbox_data['min_lat'],
                'max_lat': bbox_data['max_lat'],
                'min_lon': bbox_data['min_lon'],
                'max_lon': bbox_data['max_lon']
            },
            'url': url
        })

    # Sort by classification (Y -> YQ -> M) then by name
    classification_order = {'Y': 1, 'YQ': 2, 'M': 3}
    urls.sort(key=lambda x: (classification_order.get(x['classification'], 4), x['township']))

    return urls


def main():
    """
    Generate Zillow search URLs for all target townships
    """
    print("="*80)
    print("ZILLOW SEARCH URL GENERATOR")
    print("="*80)

    # Initialize GIS handler
    gis = MichiganTownshipGIS('michigan_townships.geojson')
    gis.load_geojson()
    gis.load_target_townships()

    print(f"\nLoaded {len(gis.target_townships_gdf)} target townships\n")

    # Generate combined URL
    print("="*80)
    print("COMBINED SEARCH URL (All Target Townships)")
    print("="*80)
    combined_url, combined_info = generate_combined_search_url(gis, min_lot_size_acres=20)

    if combined_url:
        print(f"\nBounding Box:")
        print(f"  Latitude:  {combined_info['bbox']['min_lat']:.4f} to {combined_info['bbox']['max_lat']:.4f}")
        print(f"  Longitude: {combined_info['bbox']['min_lon']:.4f} to {combined_info['bbox']['max_lon']:.4f}")
        print(f"\nURL:")
        print(f"  {combined_url}")
        print(f"\nCopy this URL to search all target townships at once on Zillow.")
    else:
        print("Error: Could not generate combined URL")

    # Generate individual URLs
    print("\n" + "="*80)
    print("INDIVIDUAL TOWNSHIP SEARCH URLS")
    print("="*80)

    township_urls = generate_individual_township_urls(gis, min_lot_size_acres=20)

    print(f"\nGenerated {len(township_urls)} individual township URLs:\n")

    # Group by classification
    for classification in ['Y', 'YQ', 'M']:
        classification_urls = [u for u in township_urls if u['classification'] == classification]

        if classification_urls:
            label = {'Y': 'YES', 'YQ': 'Yes?', 'M': 'MAYBE'}[classification]
            print(f"\n{label} Townships ({len(classification_urls)}):")
            print("-" * 80)

            for url_info in classification_urls:
                print(f"\n{url_info['township']} (FIPS: {url_info['fips_code']})")
                print(f"  {url_info['url']}")

    # Save to file
    print("\n" + "="*80)
    print("SAVING URLS TO FILE")
    print("="*80)

    output_file = 'township_search_urls.json'
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump({
            'combined_search': combined_info,
            'individual_townships': township_urls
        }, f, indent=2)

    print(f"\n✓ URLs saved to: {output_file}")
    print("="*80)

    # Generate Python code for scraper
    print("\n" + "="*80)
    print("PYTHON CODE FOR SCRAPER")
    print("="*80)
    print("\nCopy this code into your scraper's main() function:\n")
    print("urls = [")
    print(f"    (\"{combined_url}\", \"All Twps\"),")
    print("]")
    print("\n# Or use individual township URLs:")
    print("# urls = [")
    for url_info in township_urls[:5]:  # Show first 5 as examples
        print(f"#     (\"{url_info['url']}\", \"{url_info['township']}\"),")
    print("#     ...")
    print("# ]")
    print("="*80)


if __name__ == "__main__":
    main()
