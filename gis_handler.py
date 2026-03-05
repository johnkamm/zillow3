"""
GIS Handler for Michigan Township Boundary Filtering
Loads GeoJSON data, filters townships, and performs geospatial operations
"""
import json
import geopandas as gpd
from shapely.geometry import Point
from pathlib import Path
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class MichiganTownshipGIS:
    """
    Handles Michigan township boundary data and geospatial filtering operations
    """

    def __init__(self, geojson_path='michigan_townships.geojson'):
        """
        Initialize GIS handler with township boundary data

        Args:
            geojson_path: Path to Michigan townships GeoJSON file
        """
        self.geojson_path = Path(geojson_path)
        self.gdf = None  # GeoDataFrame with all townships
        self.target_townships_gdf = None  # Filtered GeoDataFrame
        self.target_township_names = []
        self.township_classification = {}  # Map township name to classification (Y/YQ/M)

    def load_geojson(self):
        """
        Load township boundaries from GeoJSON file

        Returns:
            bool: True if successful
        """
        try:
            logger.info(f"Loading GeoJSON from: {self.geojson_path}")
            self.gdf = gpd.read_file(self.geojson_path)
            logger.info(f"✓ Loaded {len(self.gdf)} townships from GeoJSON")
            logger.info(f"  Columns: {list(self.gdf.columns)}")
            logger.info(f"  CRS: {self.gdf.crs}")
            return True
        except Exception as e:
            logger.error(f"✗ Error loading GeoJSON: {e}")
            return False

    def load_target_townships(self, townships_y_path='townshipsY.json',
                             townships_yq_path='townshipsYQ.json',
                             townships_m_path='townshipsM.json'):
        """
        Load target township names from JSON files and filter GeoDataFrame

        Args:
            townships_y_path: Path to "Yes" townships JSON
            townships_yq_path: Path to "Yes?" townships JSON
            townships_m_path: Path to "Maybe" townships JSON

        Returns:
            bool: True if successful
        """
        try:
            # Load all three JSON files
            classifications = [
                ('Y', townships_y_path),
                ('YQ', townships_yq_path),
                ('M', townships_m_path)
            ]

            all_township_names = []
            self.township_classification = {}

            for classification, json_path in classifications:
                with open(json_path, 'r') as f:
                    data = json.load(f)
                    townships = data.get('townships', [])
                    all_township_names.extend(townships)

                    # Store classification for each township
                    for township in townships:
                        self.township_classification[township.lower()] = classification

                    logger.info(f"✓ Loaded {len(townships)} townships from {json_path} (classification: {classification})")

            self.target_township_names = all_township_names
            logger.info(f"✓ Total target townships: {len(self.target_township_names)}")

            # Filter GeoDataFrame to only include target townships
            self._filter_to_target_townships()

            return True
        except Exception as e:
            logger.error(f"✗ Error loading target townships: {e}")
            return False

    def _filter_to_target_townships(self):
        """
        Filter GeoDataFrame to only include target townships
        Handles name variations and normalization
        """
        if self.gdf is None:
            logger.error("GeoDataFrame not loaded. Call load_geojson() first.")
            return

        # Normalize target township names (lowercase, remove "Township" suffix)
        normalized_targets = set()
        for name in self.target_township_names:
            normalized = self._normalize_township_name(name)
            normalized_targets.add(normalized)

        logger.info(f"Filtering to target townships: {sorted(normalized_targets)}")

        # Filter GeoDataFrame
        def matches_target(row_name):
            normalized = self._normalize_township_name(row_name)
            return normalized in normalized_targets

        mask = self.gdf['Name'].apply(matches_target)
        self.target_townships_gdf = self.gdf[mask].copy()

        logger.info(f"✓ Filtered to {len(self.target_townships_gdf)} target townships")

        if len(self.target_townships_gdf) > 0:
            logger.info(f"  Matched townships: {sorted(self.target_townships_gdf['Name'].tolist())}")
        else:
            logger.warning("⚠ No townships matched! Check township names in JSON files.")
            logger.info(f"  Sample GeoJSON names: {self.gdf['Name'].head(10).tolist()}")

    def _normalize_township_name(self, name):
        """
        Normalize township name for comparison

        Args:
            name: Township name string

        Returns:
            str: Normalized name (lowercase, no "Township" suffix)
        """
        if not name:
            return ""

        name = str(name).lower().strip()

        # Remove common suffixes
        suffixes = [' township', ' twp', ' city', ' charter township', ' charter twp']
        for suffix in suffixes:
            if name.endswith(suffix):
                name = name[:-len(suffix)].strip()

        return name

    def get_township_for_point(self, latitude, longitude):
        """
        Determine which township (if any) contains the given coordinates

        Args:
            latitude: Latitude in decimal degrees
            longitude: Longitude in decimal degrees

        Returns:
            dict: Township info or None if not in any target township
                {
                    'name': str,
                    'fips_code': str,
                    'classification': str (Y/YQ/M),
                    'type': str (Township/City)
                }
        """
        if self.target_townships_gdf is None or len(self.target_townships_gdf) == 0:
            logger.warning("No target townships loaded")
            return None

        try:
            # Create Point geometry
            point = Point(longitude, latitude)  # Note: longitude, latitude order for Point

            # Check which township contains the point
            matches = self.target_townships_gdf[self.target_townships_gdf.contains(point)]

            if len(matches) > 0:
                # Return first match (should only be one in most cases)
                township = matches.iloc[0]
                normalized_name = self._normalize_township_name(township['Name'])
                classification = self.township_classification.get(normalized_name, 'UNKNOWN')

                return {
                    'name': township['Name'],
                    'fips_code': str(township['FIPSCode']),
                    'classification': classification,
                    'type': township.get('Type', 'Unknown')
                }
            else:
                return None

        except Exception as e:
            logger.error(f"Error checking point ({latitude}, {longitude}): {e}")
            return None

    def get_township_bounding_boxes(self):
        """
        Generate bounding boxes for all target townships

        Returns:
            dict: Map of township name to bounding box
                {
                    'Township Name': {
                        'min_lat': float,
                        'max_lat': float,
                        'min_lon': float,
                        'max_lon': float,
                        'center_lat': float,
                        'center_lon': float
                    }
                }
        """
        if self.target_townships_gdf is None or len(self.target_townships_gdf) == 0:
            logger.warning("No target townships loaded")
            return {}

        bounding_boxes = {}

        for idx, row in self.target_townships_gdf.iterrows():
            bounds = row.geometry.bounds  # (minx, miny, maxx, maxy)
            min_lon, min_lat, max_lon, max_lat = bounds

            center_lat = (min_lat + max_lat) / 2
            center_lon = (min_lon + max_lon) / 2

            bounding_boxes[row['Name']] = {
                'min_lat': min_lat,
                'max_lat': max_lat,
                'min_lon': min_lon,
                'max_lon': max_lon,
                'center_lat': center_lat,
                'center_lon': center_lon,
                'fips_code': str(row['FIPSCode']),
                'classification': self.township_classification.get(
                    self._normalize_township_name(row['Name']), 'UNKNOWN'
                )
            }

        logger.info(f"✓ Generated {len(bounding_boxes)} bounding boxes")
        return bounding_boxes

    def get_combined_bounding_box(self):
        """
        Get a single bounding box that encompasses all target townships

        Returns:
            dict: Combined bounding box
                {
                    'min_lat': float,
                    'max_lat': float,
                    'min_lon': float,
                    'max_lon': float,
                    'center_lat': float,
                    'center_lon': float
                }
        """
        if self.target_townships_gdf is None or len(self.target_townships_gdf) == 0:
            logger.warning("No target townships loaded")
            return None

        # Get total bounds of all target townships
        total_bounds = self.target_townships_gdf.total_bounds  # (minx, miny, maxx, maxy)
        min_lon, min_lat, max_lon, max_lat = total_bounds

        center_lat = (min_lat + max_lat) / 2
        center_lon = (min_lon + max_lon) / 2

        return {
            'min_lat': min_lat,
            'max_lat': max_lat,
            'min_lon': min_lon,
            'max_lon': max_lon,
            'center_lat': center_lat,
            'center_lon': center_lon
        }

    def summary(self):
        """
        Print summary of loaded GIS data
        """
        print("\n" + "="*60)
        print("MICHIGAN TOWNSHIP GIS HANDLER SUMMARY")
        print("="*60)

        if self.gdf is not None:
            print(f"Total townships in GeoJSON: {len(self.gdf)}")
        else:
            print("GeoJSON: Not loaded")

        if self.target_townships_gdf is not None:
            print(f"Target townships loaded: {len(self.target_townships_gdf)}")
            print(f"\nTownship classifications:")
            for classification in ['Y', 'YQ', 'M']:
                count = sum(1 for v in self.township_classification.values() if v == classification)
                label = {'Y': 'Yes', 'YQ': 'Yes?', 'M': 'Maybe'}[classification]
                print(f"  {label}: {count} townships")

            if len(self.target_townships_gdf) > 0:
                print(f"\nTarget townships:")
                for _, row in self.target_townships_gdf.iterrows():
                    normalized = self._normalize_township_name(row['Name'])
                    classification = self.township_classification.get(normalized, '?')
                    print(f"  - {row['Name']} (FIPS: {row['FIPSCode']}, Classification: {classification})")

                combined_bbox = self.get_combined_bounding_box()
                if combined_bbox:
                    print(f"\nCombined bounding box:")
                    print(f"  Latitude: {combined_bbox['min_lat']:.4f} to {combined_bbox['max_lat']:.4f}")
                    print(f"  Longitude: {combined_bbox['min_lon']:.4f} to {combined_bbox['max_lon']:.4f}")
                    print(f"  Center: ({combined_bbox['center_lat']:.4f}, {combined_bbox['center_lon']:.4f})")
        else:
            print("Target townships: Not loaded")

        print("="*60 + "\n")


def main():
    """
    Test the GIS handler
    """
    # Initialize handler
    gis = MichiganTownshipGIS('michigan_townships.geojson')

    # Load GeoJSON
    if not gis.load_geojson():
        return

    # Load target townships
    if not gis.load_target_townships():
        return

    # Print summary
    gis.summary()

    # Test point-in-polygon checking
    print("\nTesting point-in-polygon checks:")
    print("-" * 60)

    # Test points (you can add real coordinates here)
    test_points = [
        # Example: Kalamazoo Township area (approximate)
        (42.2917, -85.5872, "Kalamazoo area"),
    ]

    for lat, lon, description in test_points:
        result = gis.get_township_for_point(lat, lon)
        if result:
            print(f"✓ {description} ({lat}, {lon}):")
            print(f"   Township: {result['name']}")
            print(f"   FIPS: {result['fips_code']}")
            print(f"   Classification: {result['classification']}")
        else:
            print(f"✗ {description} ({lat}, {lon}): Not in any target township")


if __name__ == "__main__":
    main()
