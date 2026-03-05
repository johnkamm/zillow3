# Michigan Township Zillow Scraper

Scrapes Zillow property listings and filters them to target Michigan townships using GIS boundary data.

## Quick Start

```bash
pip install pandas requests nodriver geopandas shapely
python zscrape.py
```

This runs the full pipeline:
1. **Scrape** - Crawls Zillow search pages for each target township
2. **Verify** - Geocodes addresses via Census API, then checks if coordinates fall within target township boundaries (GIS point-in-polygon)
3. **Fallback** - Visits individual Zillow property pages to extract coordinates for any addresses the Census API couldn't geocode

## Output

All output goes to `scrapes/`:

| File | Description |
|------|-------------|
| `scrapes_raw_YY-MM-DD.csv` | Raw scraped data (all properties found) |
| `scrapes_verified_YY-MM-DD.csv` | Verified with township classification |
| `scrapes_verified_YY-MM-DD_fallback.csv` | Verified + fallback geocoding applied |

### Match Status Values

- **Y** - Property is in a "Yes" township
- **YQ** - Property is in a "Yes?" township
- **M** - Property is in a "Maybe" township
- **NO** - Not in any target township
- **NOT FOUND** - Could not geocode address
- **N/A** - Invalid address (vacant lot, undisclosed, etc.)

## Configuration

### Target Townships

Edit these JSON files to control which townships to target:

- `townshipsY.json` - High confidence ("Yes")
- `townshipsYQ.json` - Medium confidence ("Yes?")
- `townshipsM.json` - Low confidence ("Maybe")

Format:
```json
{
  "townships": ["Almena", "Antwerp", "Baltimore"]
}
```

### Search URLs

The Zillow search URLs are defined in the `urls` list in `zscrape.py` `main()`. Each entry is a `(url, township_name)` tuple with a bounding-box search generated from GIS data.

To regenerate URLs after changing target townships:
```bash
python generate_complete_urls.py
```

## GIS Data

Township boundaries come from the Michigan Open Data Portal. The file `michigan_townships.geojson` contains 1,521 township polygons.

To re-download:
```bash
python download_gis_data.py
```

## Files

| File | Purpose |
|------|---------|
| `zscrape.py` | Main scraper + verification pipeline |
| `gis_handler.py` | GIS operations (load boundaries, point-in-polygon) |
| `fallback_geocode.py` | Fallback geocoder (also runs standalone: `python fallback_geocode.py`) |
| `download_gis_data.py` | Downloads Michigan GIS boundary data |
| `generate_search_urls.py` | Generates Zillow search URLs per township |
| `generate_complete_urls.py` | Generates URLs with county disambiguation |
| `michigan_townships.geojson` | Township boundary data (~29 MB) |

## How Verification Works

1. Each property address is sent to the **Census Geocoding API** to get lat/lon coordinates
2. Coordinates are checked against target township polygons using **point-in-polygon** (shapely/geopandas)
3. Properties inside a target township get classified as Y/YQ/M based on the township's JSON file
4. Properties outside get marked NO, with the census township name preserved for reference
5. **Fallback**: Properties that failed geocoding are visited on Zillow to extract coordinates from the page's JSON-LD data, then re-checked against GIS boundaries

Geocoding results are cached across runs to avoid redundant Census API calls.

## Requirements

- Python 3.9+
- `pandas`, `requests`, `nodriver`, `geopandas`, `shapely`
