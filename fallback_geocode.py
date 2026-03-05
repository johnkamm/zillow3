"""
Fallback geocoding for properties that Census API couldn't geocode
Extracts coordinates from Zillow property pages for NOT FOUND and N/A properties
"""
import sys
import os
import json
import re
import asyncio
import time
import csv
from datetime import datetime
import pandas as pd
import nodriver as uc

# Fix Windows console encoding
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')

from gis_handler import MichiganTownshipGIS


class ZillowFallbackGeocoder:
    """Extract coordinates from Zillow property pages as fallback when Census API fails"""

    def __init__(self):
        self.browser = None
        self.gis_handler = None

    async def start_browser(self, headless=False):
        """Start the nodriver browser with anti-detection features"""
        print("Starting browser...")
        self.browser = await uc.start(headless=headless)
        print("✓ Browser started")

    async def close_browser(self):
        """Close the browser"""
        if self.browser:
            try:
                await self.browser.stop()
                print("✓ Browser closed")
            except Exception as e:
                print(f"Note: Browser cleanup: {e}")

    def initialize_gis_handler(self):
        """Initialize GIS handler for township classification"""
        print("\nInitializing GIS handler...")
        try:
            self.gis_handler = MichiganTownshipGIS('michigan_townships.geojson')
            self.gis_handler.load_geojson()
            self.gis_handler.load_target_townships()
            print(f"✓ GIS handler initialized with {len(self.gis_handler.target_townships_gdf)} target townships")
            return True
        except Exception as e:
            print(f"✗ Failed to initialize GIS handler: {e}")
            return False

    async def extract_coordinates_from_json_ld(self, page_source: str) -> dict:
        """
        Extract coordinates from JSON-LD structured data

        Args:
            page_source: HTML source of the page

        Returns:
            dict: {'latitude': float, 'longitude': float} or None
        """
        try:
            # Find all JSON-LD script tags
            json_ld_pattern = r'<script type="application/ld\+json">(.*?)</script>'
            matches = re.findall(json_ld_pattern, page_source, re.DOTALL)

            for match in matches:
                try:
                    data = json.loads(match)

                    # Look for geo.GeoCoordinates
                    if isinstance(data, dict):
                        geo = data.get('geo', {})
                        if isinstance(geo, dict) and geo.get('@type') == 'GeoCoordinates':
                            lat = geo.get('latitude')
                            lon = geo.get('longitude')

                            if lat and lon:
                                return {
                                    'latitude': float(lat),
                                    'longitude': float(lon),
                                    'source': 'JSON-LD'
                                }

                except json.JSONDecodeError:
                    continue

            return None

        except Exception as e:
            print(f"  Warning: Error extracting JSON-LD: {e}")
            return None

    async def extract_coordinates_from_map(self, page) -> dict:
        """
        Extract coordinates from embedded map (fallback method)

        Args:
            page: nodriver page object

        Returns:
            dict: {'latitude': float, 'longitude': float} or None
        """
        try:
            # Scroll down to load the map section
            print("  Scrolling to find map...")
            await page.scroll_down(500)
            await asyncio.sleep(1)
            await page.scroll_down(500)
            await asyncio.sleep(1)

            # Get page source after scrolling
            page_source = await page.get_content()

            # Method 1: Look for Google Maps embed with coordinates in URL
            # Pattern: maps.google.com/maps?q=LAT,LON or similar
            maps_pattern = r'maps\.google\.com/maps\?.*?q=([-\d.]+),([-\d.]+)'
            match = re.search(maps_pattern, page_source)
            if match:
                return {
                    'latitude': float(match.group(1)),
                    'longitude': float(match.group(2)),
                    'source': 'Google Maps URL'
                }

            # Method 2: Look for coordinates in data attributes or JavaScript variables
            # Pattern: "latitude":42.123,"longitude":-85.456
            coord_pattern = r'"latitude"\s*:\s*([-\d.]+)\s*,\s*"longitude"\s*:\s*([-\d.]+)'
            match = re.search(coord_pattern, page_source)
            if match:
                return {
                    'latitude': float(match.group(1)),
                    'longitude': float(match.group(2)),
                    'source': 'JavaScript data'
                }

            # Method 3: Alternative latitude/longitude patterns
            lat_lon_pattern = r'"lat"\s*:\s*([-\d.]+)\s*,\s*"lng"\s*:\s*([-\d.]+)'
            match = re.search(lat_lon_pattern, page_source)
            if match:
                return {
                    'latitude': float(match.group(1)),
                    'longitude': float(match.group(2)),
                    'source': 'lat/lng JavaScript'
                }

            return None

        except Exception as e:
            print(f"  Warning: Error extracting from map: {e}")
            return None

    async def get_coordinates_from_zillow_page(self, url: str) -> dict:
        """
        Navigate to Zillow property page and extract coordinates

        Args:
            url: Zillow property URL

        Returns:
            dict: {'latitude': float, 'longitude': float, 'source': str} or None
        """
        try:
            print(f"  Opening property page...")
            page = await self.browser.get(url, new_tab=True)

            # Wait for page to load
            await asyncio.sleep(3)

            # Check for CAPTCHA
            page_source = await page.get_content()
            if "press & hold" in page_source.lower() or "not a robot" in page_source.lower():
                print("  ⚠ CAPTCHA detected. Please solve it manually in the browser.")
                print("  Press Enter here once you've solved the CAPTCHA...")
                input()
                page_source = await page.get_content()

            # Method 1: Try JSON-LD extraction (primary method)
            print("  Attempting JSON-LD extraction...")
            coords = await self.extract_coordinates_from_json_ld(page_source)

            # Method 2: Try map extraction (fallback)
            if not coords:
                print("  JSON-LD failed, attempting map extraction...")
                coords = await self.extract_coordinates_from_map(page)

            # Close the tab
            await page.close()

            return coords

        except Exception as e:
            print(f"  ✗ Error navigating to page: {e}")
            return None

    def classify_with_gis(self, latitude: float, longitude: float) -> dict:
        """
        Use GIS handler to classify township from coordinates

        Args:
            latitude: Latitude
            longitude: Longitude

        Returns:
            dict: Township info or None
        """
        if not self.gis_handler:
            return None

        try:
            result = self.gis_handler.get_township_for_point(latitude, longitude)
            return result
        except Exception as e:
            print(f"  Warning: GIS classification error: {e}")
            return None

    async def process_csv(self, csv_path: str):
        """
        Process verified CSV and attempt to geocode NOT FOUND/N/A properties

        Args:
            csv_path: Path to verified CSV file
        """
        print("\n" + "="*80)
        print("ZILLOW FALLBACK GEOCODING")
        print("="*80)

        # Read CSV
        print(f"\nReading CSV: {csv_path}")
        df = pd.read_csv(csv_path)

        # Ensure fips_code column is object type (to support string values)
        if 'fips_code' in df.columns:
            df['fips_code'] = df['fips_code'].astype('object')

        print(f"Total properties: {len(df)}")

        # Check for previous fallback runs to avoid re-processing
        current_dir = os.path.dirname(csv_path)
        previous_fallback_files = [
            f for f in os.listdir(current_dir)
            if f.startswith('scrapes_verified_') and (f.endswith('_final.csv') or f.endswith('_fallback.csv')) and f != os.path.basename(csv_path)
        ]

        geocoded_cache = {}  # url -> {lat, lon, township, fips, classification, match}

        if previous_fallback_files:
            # Load most recent fallback file
            previous_fallback_files.sort(reverse=True)
            prev_fallback_path = os.path.join(current_dir, previous_fallback_files[0])

            print(f"\nFound previous fallback run: {previous_fallback_files[0]}")
            print("  Loading geocoded data to avoid re-processing...")

            try:
                prev_df = pd.read_csv(prev_fallback_path)

                # Build cache of successfully geocoded properties (no longer NOT FOUND or N/A)
                for _, row in prev_df.iterrows():
                    if (row.get('url') and
                        pd.notna(row.get('latitude')) and
                        pd.notna(row.get('longitude')) and
                        row.get('Match?') not in ['NOT FOUND', 'N/A', 'NO']):  # Skip NO matches too

                        geocoded_cache[row['url']] = {
                            'latitude': row['latitude'],
                            'longitude': row['longitude'],
                            'township': row.get('township', ''),
                            'fips_code': row.get('fips_code', ''),
                            'classification': row.get('classification', ''),
                            'Match?': row.get('Match?', '')
                        }

                if geocoded_cache:
                    print(f"  ✓ Loaded {len(geocoded_cache)} previously geocoded properties")
                else:
                    print(f"  No previously geocoded properties found")

            except Exception as e:
                print(f"  Warning: Could not load previous fallback file: {e}")

        # Apply cached geocode data to current dataframe
        cached_updates = 0
        for idx, row in df.iterrows():
            url = row.get('url')
            if url in geocoded_cache and row['Match?'] in ['NOT FOUND', 'N/A']:
                cached = geocoded_cache[url]
                df.at[idx, 'latitude'] = cached['latitude']
                df.at[idx, 'longitude'] = cached['longitude']
                df.at[idx, 'township'] = cached['township']
                df.at[idx, 'fips_code'] = cached['fips_code']
                df.at[idx, 'classification'] = cached['classification']
                df.at[idx, 'Match?'] = cached['Match?']
                cached_updates += 1

        if cached_updates > 0:
            print(f"  ✓ Applied {cached_updates} cached geocode results")

        # Filter for NOT FOUND and N/A properties with URLs (that weren't cached)
        target_rows = df[
            (df['Match?'].isin(['NOT FOUND', 'N/A'])) &
            (df['url'].notna()) &
            (df['url'].str.strip() != '')
        ]

        print(f"\nProperties to process:")
        print(f"  NOT FOUND with URLs: {len(df[(df['Match?'] == 'NOT FOUND') & (df['url'].notna())])}")
        print(f"  N/A with URLs: {len(df[(df['Match?'] == 'N/A') & (df['url'].notna())])}")
        print(f"  Total to process: {len(target_rows)}")

        if len(target_rows) == 0:
            print("\n✓ No properties to process")
            return

        # Start browser
        await self.start_browser(headless=False)

        # Process each property
        print("\n" + "="*80)
        print("PROCESSING PROPERTIES")
        print("="*80)

        success_count = 0
        fail_count = 0

        for idx, row in target_rows.iterrows():
            original_match = row['Match?']
            url = row['url']
            address = row.get('address', 'Unknown')

            print(f"\n[{success_count + fail_count + 1}/{len(target_rows)}] Processing: {address[:60]}")
            print(f"  Original status: {original_match}")
            print(f"  URL: {url[:80]}...")

            # Extract coordinates
            coords = await self.get_coordinates_from_zillow_page(url)

            if coords:
                lat = coords['latitude']
                lon = coords['longitude']
                source = coords['source']
                print(f"  ✓ Coordinates extracted: ({lat}, {lon}) from {source}")

                # Classify with GIS
                township_info = self.classify_with_gis(lat, lon)

                if township_info:
                    # Update DataFrame
                    df.at[idx, 'latitude'] = lat
                    df.at[idx, 'longitude'] = lon
                    df.at[idx, 'township'] = township_info['name']
                    df.at[idx, 'fips_code'] = township_info['fips_code']
                    df.at[idx, 'classification'] = township_info['classification']
                    df.at[idx, 'Match?'] = township_info['classification']

                    print(f"  ✓ Classified as: {township_info['name']} ({township_info['classification']})")
                    success_count += 1
                else:
                    # Coordinates found but not in target townships
                    df.at[idx, 'latitude'] = lat
                    df.at[idx, 'longitude'] = lon
                    df.at[idx, 'Match?'] = 'NO'

                    print(f"  ✓ Coordinates found but not in target townships (NO)")
                    success_count += 1
            else:
                print(f"  ✗ Could not extract coordinates")
                fail_count += 1

            # Rate limiting (2-3 seconds between requests)
            if success_count + fail_count < len(target_rows):
                wait_time = 2.5
                print(f"  Waiting {wait_time}s before next property...")
                await asyncio.sleep(wait_time)

        # Close browser
        await self.close_browser()

        # Sort DataFrame according to existing order
        print("\n" + "="*80)
        print("SAVING UPDATED CSV")
        print("="*80)

        match_order = {'Y': 1, 'YQ': 2, 'M': 3, 'NOT FOUND': 4, 'N/A': 5, 'NO': 6}
        df['_sort_order'] = df['Match?'].map(match_order)
        df = df.sort_values('_sort_order')
        df = df.drop('_sort_order', axis=1)

        # Save updated CSV with category headers and blank rows (matching ztest.py format)
        output_path = csv_path.replace('.csv', '_final.csv')

        with open(output_path, 'w', newline='', encoding='utf-8') as csvfile:
            writer = csv.writer(csvfile)

            # Write header
            writer.writerow(df.columns.tolist())

            # Write each category
            for category in ['Y', 'YQ', 'M', 'NOT FOUND', 'N/A', 'NO']:
                category_df = df[df['Match?'] == category]

                if len(category_df) > 0:
                    # Sort alphabetically within category
                    if category in ['Y', 'YQ', 'M']:
                        category_df = category_df.sort_values('township', na_position='last')
                    else:
                        category_df = category_df.sort_values('address', na_position='last')

                    # Category header row
                    category_label = {'Y': 'YES', 'YQ': 'Yes?', 'M': 'MAYBE'}.get(category, category)
                    writer.writerow([category_label] + [''] * (len(df.columns) - 1))

                    # Data rows
                    for _, row in category_df.iterrows():
                        # Replace NaN/nan with empty string
                        row_values = ['' if pd.isna(val) or str(val).lower() == 'nan' else val for val in row.tolist()]
                        writer.writerow(row_values)

                    # Blank row
                    writer.writerow([''] * len(df.columns))

        print(f"\n✓ Updated CSV saved to: {os.path.basename(output_path)}")

        # Print summary
        print("\n" + "="*80)
        print("SUMMARY")
        print("="*80)
        print(f"Total processed: {len(target_rows)}")
        print(f"  Successfully geocoded: {success_count}")
        print(f"  Failed to geocode: {fail_count}")

        # Count final classifications
        final_counts = df['Match?'].value_counts().to_dict()
        print(f"\nFinal classification counts:")
        for status in ['Y', 'YQ', 'M', 'NOT FOUND', 'N/A', 'NO']:
            count = final_counts.get(status, 0)
            print(f"  {status}: {count}")

        print("="*80)


async def main():
    """Main function"""
    # Find most recent verified CSV
    scrapes_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'scrapes')
    csv_files = [f for f in os.listdir(scrapes_dir) if f.startswith('scrapes_verified_') and f.endswith('.csv')]

    if not csv_files:
        print("✗ No verified CSV files found in scrapes/")
        return

    # Sort by date in filename and get most recent
    csv_files.sort(reverse=True)
    csv_path = os.path.join(scrapes_dir, csv_files[0])

    print(f"Using CSV: {csv_files[0]}")

    # Create geocoder
    geocoder = ZillowFallbackGeocoder()

    # Initialize GIS handler
    if not geocoder.initialize_gis_handler():
        print("✗ Failed to initialize GIS handler")
        return

    # Process CSV
    await geocoder.process_csv(csv_path)


if __name__ == "__main__":
    asyncio.run(main())
