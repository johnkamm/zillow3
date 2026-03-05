"""
Download Michigan Township GIS data from ArcGIS Open Data Portal
"""
import requests
import json
import time
import sys

# Fix Windows console encoding
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')

def download_townships_geojson():
    """
    Download Michigan township boundaries as GeoJSON from ArcGIS REST API
    """
    # ArcGIS REST API endpoint for Michigan townships
    base_url = "https://services3.arcgis.com/dxRQUfTDNtfqZ301/arcgis/rest/services/MinorCivilDivision/FeatureServer/6/query"

    # Parameters for the query
    # We'll download in chunks to handle large dataset
    params = {
        'where': '1=1',  # Get all features
        'outFields': '*',  # Get all attributes
        'f': 'geojson',  # Output format
        'returnGeometry': 'true',
        'outSR': '4326'  # WGS84 coordinate system (lat/lon)
    }

    print("Downloading Michigan township boundaries from ArcGIS...")
    print(f"URL: {base_url}")

    try:
        response = requests.get(base_url, params=params, timeout=300)
        response.raise_for_status()

        # Check if we got valid GeoJSON
        data = response.json()

        if 'type' in data and data['type'] == 'FeatureCollection':
            feature_count = len(data.get('features', []))
            print(f"✓ Successfully downloaded {feature_count} township features")

            # Save to file
            output_file = 'michigan_townships.geojson'
            with open(output_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2)

            print(f"✓ Saved to: {output_file}")

            # Print sample of first feature to verify data structure
            if feature_count > 0:
                first_feature = data['features'][0]
                print("\nSample feature properties:")
                for key, value in list(first_feature.get('properties', {}).items())[:10]:
                    print(f"  {key}: {value}")

            return True
        else:
            print(f"✗ Error: Response is not valid GeoJSON")
            print(f"Response: {data}")
            return False

    except requests.exceptions.RequestException as e:
        print(f"✗ Error downloading data: {e}")
        return False
    except json.JSONDecodeError as e:
        print(f"✗ Error parsing JSON response: {e}")
        print(f"Response text: {response.text[:500]}")
        return False

if __name__ == "__main__":
    success = download_townships_geojson()
    if success:
        print("\n✓ Download complete!")
    else:
        print("\n✗ Download failed. Please try manually downloading from:")
        print("https://gis-michigan.opendata.arcgis.com/datasets/72bced2da68446e68a8a27abf25d6ff8_6")
