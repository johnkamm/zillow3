import asyncio
import csv
import json
import time
import os
import pandas as pd
from datetime import datetime
from typing import List, Dict, Optional, Tuple
import re
import requests

import nodriver as uc
from gis_handler import MichiganTownshipGIS

class ZillowScraperNoDriver:
    def __init__(self, use_gis_filtering=True):
        self.properties = []
        self.browser = None
        self.expected_total_results = None  # Store expected results count from first page
        self.use_gis_filtering = use_gis_filtering
        self.gis_handler = None  # Will be initialized when needed

        # Initialize GIS handler if filtering is enabled
        if self.use_gis_filtering:
            try:
                print("Initializing GIS handler...")
                self.gis_handler = MichiganTownshipGIS('michigan_townships.geojson')
                self.gis_handler.load_geojson()
                self.gis_handler.load_target_townships()
                self.gis_handler.summary()
            except Exception as e:
                print(f"Warning: Could not initialize GIS handler: {e}")
                print("Falling back to non-GIS filtering")
                self.use_gis_filtering = False

    async def start_browser(self, headless=False):
        """Start the nodriver browser with anti-detection features"""
        try:
            print("Starting browser...")
            self.browser = await uc.start(headless=headless)
            print("Browser started successfully")
            return True
        except Exception as e:
            print(f"Error starting browser: {e}")
            return False

    async def scrape_property_list(self, url: str, max_pages: int = 3, township_name: str = "Unknown") -> List[Dict]:
        """Scrape properties from a Zillow search URL"""
        if not self.browser:
            if not await self.start_browser():
                return []

        try:
            print(f"Loading URL: {url}")
            
            # Navigate to URL
            page = await self.browser.get(url)
            
            # Wait for page to load
            await asyncio.sleep(5)
            
            # Check if we hit a CAPTCHA or access denied page
            page_content = await page.get_content()
            if "press & hold" in page_content.lower() or "human" in page_content.lower():
                print("CAPTCHA detected. Please solve it manually in the browser.")
                print("Press Enter here once you've solved the CAPTCHA and the page has loaded...")
                input()
                await asyncio.sleep(2)
            
            page_count = 1  # Start at page 1

            while page_count <= max_pages:
                print(f"Scraping page {page_count}")
                
                # Enhanced scrolling to get all cards
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await asyncio.sleep(1.5)
                
                # Multiple scroll passes
                previous_card_count = 0
                identical_count_streak = 0
                expected_results = None

                # Use fast scrolling - 3 passes is enough with 0.1s intervals
                max_scroll_passes = 3
                scroll_delay = 0.1

                for scroll_pass in range(max_scroll_passes):
                    # Much more granular scrolling to trigger all lazy-load thresholds
                    scroll_positions = [0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 1.0]

                    for pos in scroll_positions:
                        await page.evaluate(f"window.scrollTo(0, document.body.scrollHeight * {pos})")
                        await asyncio.sleep(scroll_delay)

                    # Extra scroll beyond the bottom
                    for _ in range(2):
                        await page.evaluate("window.scrollTo(0, document.body.scrollHeight + 2000)")
                        await asyncio.sleep(0.2)

                    # Scroll back to bottom
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")

                    # Try to click "Load More" or pagination buttons if they exist
                    try:
                        load_more_clicked = await page.evaluate('''
                            () => {
                                // Look for common "Load More" button patterns
                                const selectors = [
                                    'button[aria-label*="next"]',
                                    'button:has-text("Load more")',
                                    'button:has-text("Show more")',
                                    '[data-test*="load-more"]',
                                    '[data-test*="pagination-next"]',
                                    'a[rel="next"]',
                                    'button.load-more',
                                    'button[class*="LoadMore"]',
                                    '[class*="pagination"] button:not([disabled])',
                                ];

                                for (const selector of selectors) {
                                    const elements = document.querySelectorAll(selector);
                                    for (const el of elements) {
                                        if (el && !el.disabled && el.offsetParent !== null) {
                                            el.click();
                                            return true;
                                        }
                                    }
                                }
                                return false;
                            }
                        ''')

                        if load_more_clicked:
                            print(f"  → Clicked 'Load More' button on pass {scroll_pass + 1}")
                            await asyncio.sleep(4)  # Wait for new cards to load
                    except Exception:
                        pass

                    # Check how many cards we have now
                    property_cards = await page.query_selector_all('[data-test="property-card"]')
                    if not property_cards:
                        property_cards = await page.query_selector_all('article')

                    current_card_count = len(property_cards)

                    # After first scroll pass, try to get expected results count
                    if scroll_pass == 0 and expected_results is None:
                        try:
                            results_text = await page.evaluate('''
                                () => {
                                    try {
                                        const h2s = document.querySelectorAll('h2');
                                        for (let h2 of h2s) {
                                            const text = h2.textContent || '';
                                            if (text.includes('results')) {
                                                const match = text.match(/([0-9,]+)\\s*results?/i);
                                                if (match) {
                                                    return parseInt(match[1].replace(/,/g, ''));
                                                }
                                            }
                                        }

                                        const allElements = document.querySelectorAll('*');
                                        for (let el of allElements) {
                                            if (el.children.length === 0) {
                                                const text = el.textContent || '';
                                                if (text.match(/^[0-9,]+\\s*results?$/i)) {
                                                    const match = text.match(/([0-9,]+)/);
                                                    if (match) {
                                                        return parseInt(match[1].replace(/,/g, ''));
                                                    }
                                                }
                                            }
                                        }

                                        const heading = document.querySelector('h1');
                                        if (heading) {
                                            let element = heading.nextElementSibling;
                                            let attempts = 0;
                                            while (element && attempts < 10) {
                                                const text = element.textContent || '';
                                                if (text.includes('results')) {
                                                    const match = text.match(/([0-9,]+)\\s*results?/i);
                                                    if (match) {
                                                        return parseInt(match[1].replace(/,/g, ''));
                                                    }
                                                }
                                                element = element.nextElementSibling;
                                                attempts++;
                                            }
                                        }

                                        return null;
                                    } catch (err) {
                                        console.error('Error in results search:', err);
                                        return null;
                                    }
                                }
                            ''')
                            
                            if results_text:
                                expected_results = results_text
                            else:
                                try:
                                    page_html = await page.get_content()
                                    import re
                                    # Updated regex to handle commas in numbers (e.g., "1,026 results")
                                    results_match = re.search(r'>([0-9,]+)\s*results?<', page_html, re.IGNORECASE)
                                    if results_match:
                                        expected_results = int(results_match.group(1).replace(',', ''))
                                    else:
                                        results_match = re.search(r'([0-9,]+)\s*results?\s*<', page_html, re.IGNORECASE)
                                        if results_match:
                                            expected_results = int(results_match.group(1).replace(',', ''))
                                except Exception:
                                    pass

                            # Store expected results at class level (only once, from first page)
                            if expected_results and self.expected_total_results is None:
                                self.expected_total_results = expected_results
                                print(f"Expected total results: {expected_results:,}")

                        except Exception:
                            pass
                    
                    # For pagination, we don't know the per-page expected count
                    # Just use the stable count method to determine when to stop scrolling

                    # Track consecutive identical counts (fallback method)
                    if current_card_count == previous_card_count:
                        identical_count_streak += 1
                    else:
                        identical_count_streak = 0
                        print(f"Pass {scroll_pass + 1}: Found {current_card_count} cards so far...")

                    # Stop after stable passes
                    required_stable_passes = 2
                    min_passes_before_stopping = 1

                    if scroll_pass >= min_passes_before_stopping and identical_count_streak >= required_stable_passes:
                        print(f"Card count stable at {current_card_count} for {required_stable_passes} passes")
                        break

                    previous_card_count = current_card_count
                                              
                # Final check for property cards
                property_cards = await page.query_selector_all('[data-test="property-card"]')
                if not property_cards:
                    property_cards = await page.query_selector_all('.list-card')

                print(f"Found {len(property_cards)} property cards on page {page_count}")

                # Process all cards on this page
                cards_to_process = property_cards

                # Extract data from each property card
                new_on_this_page = 0
                duplicates_on_this_page = 0
                page_addresses = []

                for i, card in enumerate(cards_to_process):
                    property_data = await self.extract_property_data(card, page)
                    if property_data:
                        page_addresses.append(property_data.get('address', 'Unknown'))
                        if not self.is_duplicate(property_data):
                            self.properties.append(property_data)
                            new_on_this_page += 1
                        else:
                            duplicates_on_this_page += 1

                print(f"  New properties: {new_on_this_page} | Duplicates: {duplicates_on_this_page}")
                if page_addresses:
                    print(f"  First 3 addresses on this page: {page_addresses[:3]}")
                print(f"Extracted {len(self.properties)} total properties so far")

                # Stop if we got all duplicates (Zillow is showing same results)
                if new_on_this_page == 0 and duplicates_on_this_page > 0 and page_count > 1:
                    print(f"\n{'='*60}")
                    print(f"⚠️  PAGINATION STOPPED: Page {page_count} had 0 new properties")
                    print(f"⚠️  Zillow is showing the same {len(self.properties)} properties on every page")
                    print(f"⚠️  This may be anti-scraping protection or a search limitation")
                    print(f"⚠️  Expected {self.expected_total_results:,} but only got {len(self.properties)}")
                    print(f"{'='*60}\n")
                    break

                # Try to navigate to next page if not at max_pages
                if page_count < max_pages:
                    print(f"\nLooking for next page...")

                    # Scroll to 65% of page so pagination buttons are visible
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.65)")
                    await asyncio.sleep(2)  # Wait for elements to fully load

                    # Use nodriver's native query_selector instead of JavaScript
                    try:
                        next_link = await page.query_selector('a[rel="next"]')

                        if next_link:
                            print("  ✓ Found next page link - clicking...")
                            await next_link.click()
                            await asyncio.sleep(4)

                            # Scroll to top
                            await page.evaluate("window.scrollTo(0, 0)")
                            await asyncio.sleep(1)

                            page_count += 1
                            continue
                        else:
                            print("  ✗ No next page link found")
                            print("  Note: Zillow may be limiting results for this search")
                            break
                    except Exception as e:
                        print(f"  Error: {e}")
                        break
                else:
                    print(f"\nReached max_pages limit ({max_pages})")
                    break
            
            return self.properties

        except Exception as e:
            print(f"Error scraping properties: {e}")
            import traceback
            traceback.print_exc()
            # Return whatever we've scraped so far instead of losing everything
            print(f"Returning {len(self.properties)} properties scraped before error")
            return self.properties

    def is_duplicate(self, property_data: Dict) -> bool:
        """Check if property is a duplicate using improved logic"""
        for existing_prop in self.properties:
            # Clean addresses for comparison
            new_address = self.normalize_address(property_data.get('address', ''))
            existing_address = self.normalize_address(existing_prop.get('address', ''))
            
            # If addresses are similar enough, check other fields
            if self.addresses_similar(new_address, existing_address):
                # Same price as additional check
                if property_data.get('price') == existing_prop.get('price'):
                    return True
                    
            # Also check for exact matches on multiple fields
            if (property_data.get('address') == existing_prop.get('address') and
                property_data.get('price') == existing_prop.get('price')):
                return True
                
        return False
    
    def normalize_address(self, address: str) -> str:
        """Normalize address for comparison"""
        if not address:
            return ""
        
        # Remove common junk text
        normalized = address.lower()
        normalized = re.sub(r'\d+\s*days?\s*on\s*zillow.*', '', normalized)
        normalized = re.sub(r'save\s*this\s*home.*', '', normalized)
        normalized = re.sub(r'previous\s*photo.*', '', normalized)
        normalized = re.sub(r'next\s*photo.*', '', normalized)
        
        # Clean up whitespace and punctuation
        normalized = re.sub(r'\s+', ' ', normalized).strip()
        normalized = normalized.strip('.,')
        
        return normalized
    
    def addresses_similar(self, addr1: str, addr2: str) -> bool:
        """Check if two addresses are similar enough to be the same property"""
        if not addr1 or not addr2:
            return False
            
        # Extract just the street address part (before the first comma)
        street1 = addr1.split(',')[0].strip() if ',' in addr1 else addr1
        street2 = addr2.split(',')[0].strip() if ',' in addr2 else addr2
        
        # If street addresses are identical, they're the same
        if street1 == street2:
            return True
            
        # Check if one contains the other (for cases like truncation)
        if len(street1) > 10 and len(street2) > 10:
            if street1 in street2 or street2 in street1:
                return True
                
        return False

    async def get_card_text(self, card):
        """Helper method to get text from card with multiple fallback approaches"""
        
        extraction_methods = [
            # Method 1: Direct text property
            lambda: getattr(card, 'text', None) if hasattr(card, 'text') else None,
            
            # Method 2: text_all property  
            lambda: getattr(card, 'text_all', None) if hasattr(card, 'text_all') else None,
            
            # Method 3: JavaScript innerText
            lambda: card.evaluate('element => element.innerText'),
            
            # Method 4: JavaScript textContent
            lambda: card.evaluate('element => element.textContent'),
            
            # Method 5: Get all descendant text nodes
            lambda: card.evaluate('''
                element => {
                    const texts = [];
                    const walker = document.createTreeWalker(
                        element,
                        NodeFilter.SHOW_TEXT,
                        node => node.textContent.trim() ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT,
                        false
                    );
                    let node;
                    while (node = walker.nextNode()) {
                        texts.push(node.textContent.trim());
                    }
                    return texts.join(' ');
                }
            '''),
            
            # Method 6: HTML parsing approach
            lambda: self._extract_from_html(card),
        ]
        
        for method in extraction_methods:
            try:
                if asyncio.iscoroutinefunction(method) or (hasattr(method(), '__await__')):
                    result = await method()
                else:
                    result = method()
                
                if result and len(result.strip()) > 100:
                    return result.strip()
                elif result and len(result.strip()) > 20:
                    continue
                    
            except Exception:
                continue
        
        return ""

    async def _extract_from_html(self, card):
        """Extract text from HTML with better parsing"""
        try:
            card_html = await card.get_html()
            if not card_html:
                return ""
            
            # Remove script and style tags completely
            card_html = re.sub(r'<script[^>]*>.*?</script>', '', card_html, flags=re.DOTALL | re.IGNORECASE)
            card_html = re.sub(r'<style[^>]*>.*?</style>', '', card_html, flags=re.DOTALL | re.IGNORECASE)
            
            # Convert HTML to text while preserving some structure
            card_text = re.sub(r'<[^>]+>', ' ', card_html)
            
            # Clean up whitespace
            card_text = ' '.join(card_text.split())
            
            return card_text
            
        except Exception:
            return ""

    async def extract_property_data(self, card, page) -> Optional[Dict]:
        """Extract data from a single property card"""
        try:
            property_data = {
                'scraped_at': datetime.now().isoformat(),
                'price': None,
                'address': None,
                'lot_size': None,
                'dollars_per_acre': None,
                'days_on_zillow': None,
                'url': None
            }
            
            # URL extraction (keeping existing logic from working version)
            try:
                try:
                    link_elements = await card.query_selector_all('a[href]')
                    
                    for i, link in enumerate(link_elements):
                        try:
                            href = await link.get_attribute('href')
                            
                            if href and ('/homedetails/' in href or '/b/' in href or '/community/' in href):
                                if href.startswith('/'):
                                    property_data['url'] = f"https://www.zillow.com{href}"
                                else:
                                    property_data['url'] = href
                                break
                        except Exception as e:
                            continue
                            
                except Exception as e:
                    pass
                
                if not property_data.get('url'):
                    try:
                        url_result = await card.evaluate('''
                            element => {
                                try {
                                    const links = element.querySelectorAll('a[href]');
                                    console.log('Found', links.length, 'links');
                                    
                                    const urls = [];
                                    for (let i = 0; i < links.length; i++) {
                                        const href = links[i].getAttribute('href');
                                        if (href) {
                                            urls.push(href);
                                            console.log('Link', i + 1, ':', href);
                                            
                                            if (href.includes('/homedetails/') || 
                                                href.includes('/b/') || 
                                                href.includes('/community/')) {
                                                return href;
                                            }
                                        }
                                    }
                                    
                                    return urls.length > 0 ? urls[0] : null;
                                    
                                } catch (err) {
                                    console.error('Error in URL extraction:', err);
                                    return null;
                                }
                            }
                        ''')
                        
                        if url_result:
                            if url_result.startswith('/'):
                                property_data['url'] = f"https://www.zillow.com{url_result}"
                            else:
                                property_data['url'] = url_result
                            
                    except Exception as e:
                        pass
                
                if not property_data.get('url'):
                    try:
                        card_html = await card.get_html()
                        
                        import re
                        href_matches = re.findall(r'href=["\']([^"\']+)["\']', card_html)
                        
                        for href in href_matches:
                            if '/homedetails/' in href or '/b/' in href or '/community/' in href:
                                if href.startswith('/'):
                                    property_data['url'] = f"https://www.zillow.com{href}"
                                else:
                                    property_data['url'] = href
                                break
                        
                        if not property_data.get('url') and href_matches:
                            for href in href_matches:
                                if not href.startswith('#') and not href.startswith('javascript:') and len(href) > 5:
                                    if href.startswith('/'):
                                        property_data['url'] = f"https://www.zillow.com{href}"
                                    else:
                                        property_data['url'] = href
                                    break
                                    
                    except Exception as e:
                        pass
                        
            except Exception as e:
                pass
            
            # Get text content from the card
            card_text = await self.get_card_text(card)
            
            if not card_text:
                return None
            
            # Extract price
            price_patterns = [
                r'\$[\d,]+(?:\.\d{2})?(?:/mo)?(?:\s*/mo)?',
                r'Price[:\s]*\$[\d,]+',
                r'Listed[:\s]*\$[\d,]+',
                r'[\$][\d,]+(?:\.\d{2})?',
                r'(\d{1,3}(?:,\d{3})*)\s*dollars?',
            ]
            
            for pattern in price_patterns:
                price_match = re.search(pattern, card_text, re.IGNORECASE)
                if price_match:
                    property_data['price'] = price_match.group().strip()
                    break
            
            # Extract days on Zillow
            days_patterns = [
                r'(\d+)\s*days?\s*on\s*Zillow',
                r'(\d+)\s*day\s*on\s*Zillow',
                r'on\s*Zillow\s*(\d+)\s*days?',
            ]
            
            for pattern in days_patterns:
                days_match = re.search(pattern, card_text, re.IGNORECASE)
                if days_match:
                    property_data['days_on_zillow'] = days_match.group(1)
                    break
            
            # Address extraction - prefer aria-label from HTML (most reliable)
            try:
                card_html = await card.get_html()
                aria_match = re.search(r'aria-label="([^"]+,\s*MI\s+\d{5})"', card_html)
                if aria_match:
                    property_data['address'] = aria_match.group(1).strip()
            except Exception:
                pass

            if not property_data['address']:
                # Fall back to text parsing - match "for sale" marker then address
                sale_match = re.search(r'for sale\s+(.+?,\s*MI\s+\d{5})', card_text, re.IGNORECASE)
                if sale_match:
                    property_data['address'] = sale_match.group(1).strip()

            if not property_data['address']:
                # Last resort: find address pattern anywhere, but require house number starts with 1-9
                address_match = re.search(r'([1-9]\d*\s+[A-Za-z][\w\s]+,\s*[A-Za-z\s]+,\s*MI\s+\d{5})', card_text)
                if address_match:
                    raw_address = address_match.group(1).strip()
                    clean_address = re.sub(r'\s+(?:HAYDEN OUTDOORS|MICHIGAN WHITETAIL|WHITETAIL PROPERTIES|BERKSHIRE HATHAWAY|RE/MAX|REAL ESTATE ONE|EXP REALTY|REAL BROKER).*$', '', raw_address, flags=re.IGNORECASE)
                    if len(clean_address) > 15 and ', MI ' in clean_address:
                        property_data['address'] = clean_address

            # Parse lot size from text
            if card_text:
                self.parse_lot_size(card_text, property_data)

            # Calculate dollars per acre
            self.calculate_dollars_per_acre(property_data)
            
            if property_data['address'] or property_data['price']:
                return property_data
            else:
                return None
            
        except Exception:
            return None
    
    def parse_lot_size(self, text: str, property_data: Dict):
        """Parse lot size from text"""
        text_lower = text.lower()

        # Enhanced lot size patterns
        lot_patterns = [
            r'([\d,\.]+)\s*(?:acre|acres|ac)\b',
            r'lot[:\s]*([\d,\.]+)\s*(?:acre|acres|ac)\b',
            r'([\d,]+)\s*(?:sq\s*ft|sqft)\s*lot',
            r'(\d+(?:\.\d+)?)\s*acres\s*lot',
        ]

        # Check both main text and address for lot size
        lot_text_to_check = f"{text_lower} {property_data.get('address', '').lower()}"

        for pattern in lot_patterns:
            lot_match = re.search(pattern, lot_text_to_check)
            if lot_match:
                lot_value = lot_match.group(1)
                if 'acre' in pattern or 'ac' in pattern:
                    property_data['lot_size'] = lot_value  # Just the number, no "acres"
                else:
                    property_data['lot_size'] = f"{lot_value} sq ft"
                break

    def calculate_dollars_per_acre(self, property_data: Dict):
        """Calculate dollars per acre from price and lot size"""
        try:
            price_str = property_data.get('price', '')
            lot_size_str = property_data.get('lot_size', '')
            
            if not price_str or not lot_size_str:
                return
            
            # Extract numeric price value
            price_match = re.search(r'[\$]?([0-9,]+)', price_str.replace(',', ''))
            if not price_match:
                return
            
            price = float(price_match.group(1).replace(',', ''))
            
            
            # If lot size is already in acres
            if 'sq ft' not in lot_size_str.lower():
                # Assume it's in acres
                lot_match = re.search(r'([0-9.,]+)', lot_size_str.replace(',', ''))
                if lot_match:
                    lot_acres = float(lot_match.group(1))
            else:
                # Convert from sq ft to acres
                sqft_match = re.search(r'([0-9,]+)', lot_size_str.replace(',', ''))
                if sqft_match:
                    sqft = float(sqft_match.group(1).replace(',', ''))
                    lot_acres = sqft / 43560  # 43,560 sq ft in an acre
            
            if lot_acres and lot_acres > 0:
                dollars_per_acre = price / lot_acres
                property_data['dollars_per_acre'] = f"${dollars_per_acre:,.0f}"
                
        except Exception:
            pass

    def save_to_csv(self, filename: str = None, save_directory: str = None):
        """Save scraped properties to CSV file"""
        if not save_directory:
            save_directory = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'scrapes')

        # Create directory if it doesn't exist
        os.makedirs(save_directory, exist_ok=True)

        if not filename:
            # Use format: scrapes_raw_YY-MM-DD.csv
            filename = f"scrapes_raw_{datetime.now().strftime('%y-%m-%d')}.csv"

        # Full path for the file
        full_path = os.path.join(save_directory, filename)

        if not self.properties:
            print("No properties to save")
            return

        # Convert properties to DataFrame for date/time processing
        df = pd.DataFrame(self.properties)

        # Split scraped_at column into date and time
        if 'scraped_at' in df.columns:
            df['scraped_at'] = pd.to_datetime(df['scraped_at'])
            df['date'] = df['scraped_at'].dt.strftime('%Y-%m-%d')
            df['time'] = df['scraped_at'].dt.strftime('%H:%M:%S')
            # Remove original scraped_at column and reorder with correct column sequence
            df = df.drop('scraped_at', axis=1)
            # Ensure proper column order: date, time, township, then rest
            base_cols = ['date', 'time']
            if 'township' in df.columns:
                base_cols.append('township')
            remaining_cols = [col for col in df.columns if col not in base_cols]
            cols = base_cols + remaining_cols
            df = df[cols]

        # Clean the data - replace NaN values with empty strings
        df = df.fillna('')

        # Write to CSV (overwrite if exists)
        df.to_csv(full_path, index=False, encoding='utf-8')

        print(f"Saved {len(df)} properties to {full_path}")

        return full_path

    # === Census Geocoding Methods ===

    def parse_address(self, full_address: str) -> Tuple[str, str, str, str]:
        """Parse a full address into components: street, city, state, zip"""
        if not full_address or full_address.strip() == '':
            return '', '', '', ''

        # Remove parentheses from undisclosed addresses
        full_address = full_address.replace('(undisclosed Address)', '').strip()

        # Split by comma
        parts = [p.strip() for p in full_address.split(',')]

        if len(parts) < 3:
            return full_address, '', '', ''

        street = parts[0]
        city = parts[1] if len(parts) > 1 else ''

        # Last part should contain state and ZIP
        state_zip = parts[2] if len(parts) > 2 else ''

        # Extract state (2 letters) and ZIP (5 digits)
        state_zip_match = re.match(r'^([A-Z]{2})\s*(\d{5})?', state_zip.strip())

        if state_zip_match:
            state = state_zip_match.group(1)
            zip_code = state_zip_match.group(2) or ''
        else:
            state = ''
            zip_code = ''

        return street, city, state, zip_code

    def get_census_township(self, street: str, city: str, state: str, zip_code: str = "") -> Optional[Dict]:
        """
        Query the Census Geocoding API to get the township (County Subdivision) and coordinates

        Returns:
            dict: {'township': str, 'latitude': float, 'longitude': float} or None
        """
        if not street or not (city or zip_code):
            return None

        base_url = "https://geocoding.geo.census.gov/geocoder/geographies/address"

        params = {
            'street': street,
            'benchmark': 'Public_AR_Current',
            'vintage': 'Current_Current',
            'format': 'json'
        }

        if city:
            params['city'] = city
        if state:
            params['state'] = state
        if zip_code:
            params['zip'] = zip_code

        try:
            response = requests.get(base_url, params=params, timeout=15)

            # Try to parse JSON first, regardless of status code
            try:
                data = response.json()
            except ValueError:
                response.raise_for_status()
                return None

            # Extract township information and coordinates from response
            matches = data.get('result', {}).get('addressMatches', [])

            if matches:
                match = matches[0]

                # Get coordinates
                coordinates = match.get('coordinates', {})
                latitude = coordinates.get('y')
                longitude = coordinates.get('x')

                # Get township name and FIPS code
                geographies = match.get('geographies', {})
                subdivisions = geographies.get('County Subdivisions', [])
                township_name = subdivisions[0].get('NAME', '') if subdivisions else None
                geoid = subdivisions[0].get('GEOID', '') if subdivisions else ''

                # Extract last 5 digits of GEOID as FIPS code (state+county+township)
                fips_code = geoid[-5:] if geoid and len(geoid) >= 5 else ''

                return {
                    'township': township_name,
                    'fips_code': fips_code,
                    'latitude': latitude,
                    'longitude': longitude
                }

            return None

        except requests.RequestException as e:
            print(f"  Census API request failed: {e}")
            return None

    def normalize_township_name(self, name: str) -> str:
        """Normalize township name for comparison"""
        if not name:
            return ''

        name = name.lower().strip()

        # Remove common suffixes (ordered from longest to shortest)
        suffixes = [' charter township', ' township', ' town', ' twp', ' ccd']
        for suffix in suffixes:
            if name.endswith(suffix):
                name = name[:-len(suffix)].strip()
                break

        return name

    def is_invalid_address(self, address: str) -> bool:
        """Check if an address is invalid/incomplete and shouldn't be geocoded"""
        if not address or address.strip() == '':
            return True

        address_lower = address.lower().strip()

        # Check for undisclosed address pattern
        if 'undisclosed' in address_lower or address_lower.startswith('(') and 'address' in address_lower:
            return True

        # Check for vacant lot indicators
        vacant_patterns = ['v/l', 'vl', 'vacant lot', 'vactant land', 'lot wp', 'block ']
        for pattern in vacant_patterns:
            if pattern in address_lower:
                return True

        # Extract the part before the first comma
        first_part = address.split(',')[0].strip()

        # If it doesn't start with a digit it has no house number.
        # Only reject if it also lacks a zip code (can't geocode at all).
        if first_part and not first_part[0].isdigit():
            if not re.search(r'MI\s+\d{5}', address):
                return True

        # Check if it starts with 0
        if first_part.startswith('0 '):
            return True

        return False

    def load_townships_from_json(self, json_file: str) -> List[str]:
        """Load the list of townships from a JSON file"""
        try:
            with open(json_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return data.get('townships', [])
        except FileNotFoundError:
            print(f"Warning: Township file not found: {json_file}")
            return []
        except json.JSONDecodeError as e:
            print(f"Warning: Invalid JSON in {json_file}: {e}")
            return []

    def township_in_list(self, census_township: str, township_list: List[str]) -> bool:
        """Check if a census township matches any township in the provided list"""
        if not census_township or not township_list:
            return False

        normalized_census = self.normalize_township_name(census_township)

        for township in township_list:
            normalized_township = self.normalize_township_name(township)
            if normalized_census == normalized_township:
                return True

        return False

    def verify_and_create_verified_csv(self, raw_csv_path: str, save_directory: str = None):
        """Process raw CSV and create verified CSV with GIS-based township filtering"""
        if not save_directory:
            save_directory = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'scrapes')

        print("\n" + "="*60)
        print("GIS TOWNSHIP VERIFICATION (with Census API fallback)")
        print("="*60)

        # Read raw CSV
        df = pd.read_csv(raw_csv_path)

        # Add new columns for GIS data
        df['township'] = ''  # GIS township name (from target townships)
        df['census_township'] = ''  # Census township name (fallback for NO matches)
        df['fips_code'] = ''  # FIPS code
        df['classification'] = ''  # Y/YQ/M
        df['latitude'] = ''  # Coordinates
        df['longitude'] = ''
        df['Match?'] = ''  # Final match status

        # Load geocoding cache from previous runs to avoid duplicate Census API calls
        geocode_cache = {}  # address -> {lat, lon, census_township, census_fips}
        previous_verified_files = [
            f for f in os.listdir(save_directory)
            if f.startswith('scrapes_verified_') and f.endswith('.csv') and not f.endswith('_fallback.csv') and not f.endswith('_final.csv')
        ]

        if previous_verified_files:
            # Load most recent verified file
            previous_verified_files.sort(reverse=True)
            prev_verified_path = os.path.join(save_directory, previous_verified_files[0])

            print(f"\nFound previous scrape: {previous_verified_files[0]}")
            print("  Loading geocoded data to avoid re-processing...")

            try:
                prev_df = pd.read_csv(prev_verified_path)

                # Build cache of successfully geocoded addresses
                for _, row in prev_df.iterrows():
                    address = row.get('address', '')
                    if (address and
                        pd.notna(row.get('latitude')) and
                        pd.notna(row.get('longitude'))):

                        geocode_cache[address] = {
                            'latitude': row['latitude'],
                            'longitude': row['longitude'],
                            'census_township': row.get('census_township', ''),
                            'census_fips': row.get('fips_code', '') if row.get('Match?') == 'NO' else ''
                        }

                if geocode_cache:
                    print(f"  ✓ Loaded {len(geocode_cache)} previously geocoded addresses")
                else:
                    print(f"  No previously geocoded addresses found")

            except Exception as e:
                print(f"  Warning: Could not load previous verified file: {e}")

        # Process each row
        match_counts = {'Y': 0, 'YQ': 0, 'M': 0, 'NOT FOUND': 0, 'N/A': 0, 'NO': 0}
        cache_hits = 0

        for idx, row in df.iterrows():
            address = row.get('address', '')

            if self.is_invalid_address(address):
                df.at[idx, 'Match?'] = 'N/A'
                match_counts['N/A'] += 1
                print(f"[{idx+1}/{len(df)}] N/A - Invalid address: {address[:50]}")
            else:
                # Parse address
                street, city, state, zip_code = self.parse_address(address)

                if not street:
                    df.at[idx, 'Match?'] = 'NOT FOUND'
                    match_counts['NOT FOUND'] += 1
                    print(f"[{idx+1}/{len(df)}] NOT FOUND - Could not parse: {address[:50]}")
                else:
                    # Check cache first to avoid duplicate Census API calls
                    if address in geocode_cache:
                        # Use cached geocoding result
                        cached = geocode_cache[address]
                        lat = cached['latitude']
                        lon = cached['longitude']
                        census_township = cached.get('census_township', '')
                        census_fips = cached.get('census_fips', '')
                        cache_hits += 1

                        df.at[idx, 'latitude'] = lat
                        df.at[idx, 'longitude'] = lon
                        df.at[idx, 'census_township'] = census_township
                    else:
                        # Get coordinates AND census township from Census API
                        geocode_result = self.get_census_township(street, city, state, zip_code)

                        if geocode_result and geocode_result.get('latitude') and geocode_result.get('longitude'):
                            lat = geocode_result['latitude']
                            lon = geocode_result['longitude']
                            census_township = geocode_result.get('township', '')
                            census_fips = geocode_result.get('fips_code', '')

                            df.at[idx, 'latitude'] = lat
                            df.at[idx, 'longitude'] = lon
                            df.at[idx, 'census_township'] = census_township
                        else:
                            lat = None
                            lon = None

                    if lat and lon:

                        # Use GIS handler to check if point is in target township
                        if self.use_gis_filtering and self.gis_handler:
                            township_info = self.gis_handler.get_township_for_point(lat, lon)

                            if township_info:
                                # Property is in a target township!
                                df.at[idx, 'township'] = township_info['name']
                                df.at[idx, 'fips_code'] = township_info['fips_code']
                                df.at[idx, 'classification'] = township_info['classification']
                                df.at[idx, 'Match?'] = township_info['classification']

                                match_counts[township_info['classification']] += 1
                                print(f"[{idx+1}/{len(df)}] {township_info['classification']} - {township_info['name']} (FIPS: {township_info['fips_code']})")
                            else:
                                # Not in any target township, but we have Census township info
                                df.at[idx, 'township'] = census_township
                                df.at[idx, 'fips_code'] = census_fips
                                df.at[idx, 'classification'] = 'NO'
                                df.at[idx, 'Match?'] = 'NO'
                                match_counts['NO'] += 1
                                if census_township:
                                    fips_str = f" (FIPS: {census_fips})" if census_fips else ""
                                    print(f"[{idx+1}/{len(df)}] NO - In '{census_township}'{fips_str} (not a target township)")
                                else:
                                    print(f"[{idx+1}/{len(df)}] NO - Not in target townships ({lat:.4f}, {lon:.4f})")
                        else:
                            # GIS filtering disabled, use census township if available
                            if census_township:
                                df.at[idx, 'township'] = census_township
                                df.at[idx, 'fips_code'] = census_fips
                                df.at[idx, 'classification'] = 'NO'
                                df.at[idx, 'Match?'] = 'NO'
                                match_counts['NO'] += 1
                                fips_str = f" (FIPS: {census_fips})" if census_fips else ""
                                print(f"[{idx+1}/{len(df)}] NO - GIS disabled, Census shows: {census_township}{fips_str}")
                            else:
                                df.at[idx, 'Match?'] = 'NOT FOUND'
                                match_counts['NOT FOUND'] += 1
                                print(f"[{idx+1}/{len(df)}] NOT FOUND - GIS filtering disabled")
                    else:
                        df.at[idx, 'Match?'] = 'NOT FOUND'
                        match_counts['NOT FOUND'] += 1
                        print(f"[{idx+1}/{len(df)}] NOT FOUND - Could not geocode address")

                    # Be respectful to the API (only sleep if we actually called it, not for cache hits)
                    if address not in geocode_cache:
                        time.sleep(0.5)

        # Reorder columns: date, time, township, census_township, classification, fips_code, then rest
        base_cols = ['date', 'time', 'township', 'census_township', 'classification', 'fips_code', 'Match?']
        remaining_cols = [col for col in df.columns if col not in base_cols]
        df = df[base_cols + remaining_cols]

        # Create verified CSV with sorting and blank rows
        verified_filename = f"scrapes_verified_{datetime.now().strftime('%y-%m-%d')}.csv"
        verified_path = os.path.join(save_directory, verified_filename)

        # Sort by Match? in desired order (Y > YQ > M > NOT FOUND > N/A > NO)
        match_order = {'Y': 1, 'YQ': 2, 'M': 3, 'NOT FOUND': 4, 'N/A': 5, 'NO': 6}
        df['_sort_order'] = df['Match?'].map(match_order)
        df = df.sort_values('_sort_order')
        df = df.drop('_sort_order', axis=1)

        # Write to CSV with category headers and blank rows
        with open(verified_path, 'w', newline='', encoding='utf-8') as csvfile:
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

        print("\n" + "="*60)
        print("GIS VERIFICATION SUMMARY")
        print("="*60)
        print(f"Total properties: {len(df)}")
        print(f"  YES (Y): {match_counts['Y']}")
        print(f"  Yes? (YQ): {match_counts['YQ']}")
        print(f"  MAYBE (M): {match_counts['M']}")
        print(f"  NOT FOUND: {match_counts['NOT FOUND']}")
        print(f"  N/A: {match_counts['N/A']}")
        print(f"  NO: {match_counts['NO']}")
        if cache_hits > 0:
            total_geocoded = len(df) - match_counts['N/A']  # Exclude N/A from geocode count
            cache_hit_rate = (cache_hits / total_geocoded * 100) if total_geocoded > 0 else 0
            print(f"\nGeocoding cache:")
            print(f"  Cache hits: {cache_hits}/{total_geocoded} ({cache_hit_rate:.1f}%)")
            print(f"  Census API calls saved: {cache_hits}")
        print(f"\nVerified file saved to: {verified_filename}")
        print("="*60)

        return verified_path



    async def close(self):
        """Close the browser"""
        if self.browser:
            try:
                await self.browser.stop()
            except Exception:
                pass

async def main():
    """Main function to run the scraper"""
    # Complete individual township search URLs (30 total, including duplicate names with county disambiguation)
    # Generated from GIS bounding boxes with 0.1 degree padding - Organized by classification: Y (Yes) -> YQ (Yes?) -> M (Maybe)
    urls = [
        # YES Townships (21 total)
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-85.97887217003759%2C%22east%22%3A-85.665510802059%2C%22south%22%3A42.1446037240814%2C%22north%22%3A42.4321885779646%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Almena"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-85.97869513576079%2C%22east%22%3A-85.66460995115851%2C%22south%22%3A42.0570355104782%2C%22north%22%3A42.3448651809839%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Antwerp"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-85.4084877150262%2C%22east%22%3A-85.09067613572941%2C%22south%22%3A42.4077665414167%2C%22north%22%3A42.6962542401601%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Baltimore"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-84.706473238405%2C%22east%22%3A-84.38490768084141%2C%22south%22%3A43.714578225119496%2C%22north%22%3A44.0021317856586%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Beaverton (Gladwin)"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-84.60524842374629%2C%22east%22%3A-84.3702660744605%2C%22south%22%3A43.772399103559096%2C%22north%22%3A43.990451656391905%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Beaverton (Gladwin)"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-85.39956191377209%2C%22east%22%3A-85.08070250156851%2C%22south%22%3A42.232735566510996%2C%22north%22%3A42.5206771209612%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Bedford (Calhoun)"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-83.7500444383236%2C%22east%22%3A-83.4285298841179%2C%22south%22%3A41.627495718995796%2C%22north%22%3A41.9236017200031%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Bedford (Monroe)"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-86.283418231017%2C%22east%22%3A-85.9611431159319%2C%22south%22%3A44.1551187768926%2C%22north%22%3A44.4456204142496%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Brown"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-83.10226612408229%2C%22east%22%3A-82.8713924048734%2C%22south%22%3A43.1033208508292%2C%22north%22%3A43.3195193143121%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Brown City"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-86.20820787342919%2C%22east%22%3A-85.8906769845659%2C%22south%22%3A41.710662391431896%2C%22north%22%3A41.9977357221137%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Jefferson (Cass)"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-84.69293305060779%2C%22east%22%3A-84.376059708556%2C%22south%22%3A41.711074591684095%2C%22north%22%3A41.9983805966028%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Jefferson (Hillsdale)"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-86.20859067975529%2C%22east%22%3A-85.89277681328231%2C%22south%22%3A42.056668302659%2C%22north%22%3A42.352273274870704%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Lawrence"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-86.2581431400358%2C%22east%22%3A-85.9391634241513%2C%22south%22%3A43.541154427829795%2C%22north%22%3A43.8294678989964%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Leavitt"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-86.09122614673399%2C%22east%22%3A-85.77534612005911%2C%22south%22%3A41.7970435622629%2C%22north%22%3A42.0837742286401%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Penn"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-84.8114861936181%2C%22east%22%3A-84.4929408989915%2C%22south%22%3A41.9703443788818%2C%22north%22%3A42.260041501001304%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Pulaski"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-85.5272845268872%2C%22east%22%3A-85.2080308511229%2C%22south%22%3A42.4949839013849%2C%22north%22%3A42.7825406351809%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Rutland"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-86.38624624291869%2C%22east%22%3A-86.1229120383294%2C%22south%22%3A42.0571223616533%2C%22north%22%3A42.3435358248189%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Watervliet (Berrien)"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-86.3717247014998%2C%22east%22%3A-86.14250802999801%2C%22south%22%3A42.0787756986797%2C%22north%22%3A42.298612968346305%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Watervliet (Berrien)"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-84.53024868584909%2C%22east%22%3A-84.1473046101722%2C%22south%22%3A45.268314818754696%2C%22north%22%3A45.5594938702394%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Waverly (Cheboygan)"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-86.0951766851337%2C%22east%22%3A-85.7786951357608%2C%22south%22%3A42.1439583701809%2C%22north%22%3A42.4322627900551%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Waverly (Van Buren)"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-84.81994737944869%2C%22east%22%3A-84.5024839014399%2C%22south%22%3A42.496540307568395%2C%22north%22%3A42.783155133937%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Windsor"),

        # Yes? Townships (4 total)
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-85.29393519527%2C%22east%22%3A-84.9750255154548%2C%22south%22%3A42.8398126347056%2C%22north%22%3A43.132420495146604%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Easton"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-84.8185747213492%2C%22east%22%3A-84.49970495215621%2C%22south%22%3A42.146820182193196%2C%22north%22%3A42.4348330004595%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Parma"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-86.32921903208869%2C%22east%22%3A-86.0329175143278%2C%22south%22%3A42.4930903962499%2C%22north%22%3A42.7816021754219%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Saugatuck (Allegan)"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-86.3236959547626%2C%22east%22%3A-86.0909999320562%2C%22south%22%3A42.5455510184887%2C%22north%22%3A42.7763595656356%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Saugatuck (Allegan)"),

        # MAYBE Townships (5 total)
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-85.74815559601619%2C%22east%22%3A-85.43071074684191%2C%22south%22%3A42.1667144838872%2C%22north%22%3A42.4329171834084%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Kalamazoo (Kalamazoo)"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-85.7627227833912%2C%22east%22%3A-85.43060595480601%2C%22south%22%3A42.1155722126962%2C%22north%22%3A42.4327603184911%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Kalamazoo (Kalamazoo)"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-85.9771216386109%2C%22east%22%3A-85.66122035702071%2C%22south%22%3A41.8835025350183%2C%22north%22%3A42.1694532786857%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Marcellus"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-86.25894087883759%2C%22east%22%3A-85.9392228296866%2C%22south%22%3A43.4541898599712%2C%22north%22%3A43.7421773762038%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "New Field"),
        ("https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-83.4329786045612%2C%22east%22%3A-83.11403171508951%2C%22south%22%3A42.6059962345483%2C%22north%22%3A42.8979300612785%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D", "Orion"),
    ]

    scraper = ZillowScraperNoDriver()
    save_directory = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'scrapes')

    try:
        # Start timing
        start_time = time.time()

        await scraper.start_browser(headless=False)

        # Track total properties across all townships
        all_properties_count = 0

        for i, (url, township_name) in enumerate(urls, 1):
            print(f"\n{'='*60}")
            print(f"[{i}/{len(urls)}] Scraping: {township_name}")
            print(f"{'='*60}")

            # Reset expected results for this township
            scraper.expected_total_results = None

            # Scrape this township (properties accumulate in scraper.properties)
            properties = await scraper.scrape_property_list(url, max_pages=100, township_name=township_name)

            # Count new properties from this township
            new_properties = len(scraper.properties) - all_properties_count
            all_properties_count = len(scraper.properties)

            # Print final comparison for this township
            print("\n" + "="*60)
            print(f"TOWNSHIP: {township_name}")
            if scraper.expected_total_results:
                if new_properties == scraper.expected_total_results:
                    print(f"✓ SUCCESS: {new_properties:,} properties scraped / {scraper.expected_total_results:,} expected")
                elif new_properties < scraper.expected_total_results:
                    missing = scraper.expected_total_results - new_properties
                    print(f"⚠️  WARNING: {new_properties:,} properties scraped / {scraper.expected_total_results:,} expected")
                    print(f"   Missing {missing:,} properties ({missing/scraper.expected_total_results*100:.1f}%)")
                else:
                    extra = new_properties - scraper.expected_total_results
                    print(f"⚠️  NOTE: {new_properties:,} properties scraped / {scraper.expected_total_results:,} expected")
                    print(f"   Found {extra:,} extra (likely duplicates filtered)")
            else:
                print(f"Properties from this township: {new_properties:,} (expected count not detected)")

            print(f"Total properties across all townships so far: {all_properties_count:,}")
            print("="*60)

            # No wait time between townships (removed per user request)
            # if i < len(urls):
            #     print(f"\nWaiting 5 seconds before next township...")
            #     await asyncio.sleep(5)

        # Save raw CSV (CSV 1)
        print("\n" + "="*60)
        print("SAVING RAW DATA")
        print("="*60)
        raw_csv_path = scraper.save_to_csv(save_directory=save_directory)
        print("="*60)

        # Verify and create verified CSV (CSV 2)
        if raw_csv_path and os.path.exists(raw_csv_path):
            verified_csv_path = scraper.verify_and_create_verified_csv(raw_csv_path, save_directory)
        else:
            print("Error: Raw CSV not created, skipping verification")
            verified_csv_path = None

        # Run fallback geocoding (CSV 3)
        if verified_csv_path and os.path.exists(verified_csv_path):
            from fallback_geocode import ZillowFallbackGeocoder
            geocoder = ZillowFallbackGeocoder()
            if geocoder.initialize_gis_handler():
                await geocoder.process_csv(verified_csv_path)

        # Calculate and display total runtime
        end_time = time.time()
        elapsed_time = end_time - start_time
        minutes = int(elapsed_time // 60)
        seconds = int(elapsed_time % 60)

        print(f"\nScraping completed!")
        print(f"Files saved to: {save_directory}")
        if raw_csv_path:
            print(f"  Raw data: {os.path.basename(raw_csv_path)}")
        if verified_csv_path:
            print(f"  Verified data: {os.path.basename(verified_csv_path)}")
        print(f"\n{'='*60}")
        print(f"Total Runtime: {minutes} minutes and {seconds} seconds")
        print(f"{'='*60}")

    except KeyboardInterrupt:
        print("\nScraping interrupted by user")
    except Exception as e:
        print(f"Error during scraping: {e}")
        import traceback
        traceback.print_exc()
    finally:
        await scraper.close()

async def test_one():
    """Test mode: scrape 1 township and dump first card's HTML for debugging"""
    test_url, test_name = (
        "https://www.zillow.com/homes/for_sale/?searchQueryState=%7B%22isMapVisible%22%3Atrue%2C%22mapBounds%22%3A%7B%22west%22%3A-83.4329786045612%2C%22east%22%3A-83.11403171508951%2C%22south%22%3A42.6059962345483%2C%22north%22%3A42.8979300612785%7D%2C%22mapZoom%22%3A12%2C%22filterState%22%3A%7B%22sort%22%3A%7B%22value%22%3A%22days%22%7D%2C%22lot%22%3A%7B%22min%22%3A435600%2C%22max%22%3Anull%7D%7D%2C%22isListVisible%22%3Atrue%7D",
        "Orion"
    )

    scraper = ZillowScraperNoDriver()
    try:
        await scraper.start_browser(headless=False)
        page = await scraper.browser.get(test_url)
        await asyncio.sleep(5)

        # Check for CAPTCHA
        page_content = await page.get_content()
        if "press & hold" in page_content.lower() or "human" in page_content.lower():
            print("CAPTCHA detected. Solve it in the browser, then press Enter...")
            input()
            await asyncio.sleep(2)

        # Scroll to load cards
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await asyncio.sleep(2)

        # Try both selectors
        cards = await page.query_selector_all('[data-test="property-card"]')
        print(f"[data-test='property-card'] cards: {len(cards)}")

        articles = await page.query_selector_all('article')
        print(f"article cards: {len(articles)}")

        # Use whichever found cards
        all_cards = cards if cards else articles
        if not all_cards:
            print("No cards found at all!")
            # Dump page HTML snippet to see what's there
            snippet = await page.evaluate('() => document.body.innerHTML.substring(0, 5000)')
            print("\n--- PAGE HTML (first 5000 chars) ---")
            print(snippet)
            return

        # Dump first 3 cards' HTML and text extraction attempts
        for i, card in enumerate(all_cards[:3]):
            print(f"\n{'='*60}")
            print(f"CARD {i+1}")
            print(f"{'='*60}")

            try:
                html = await card.get_html()
                print(f"HTML length: {len(html)}")
                print(html[:2000])
            except Exception as e:
                print(f"get_html() failed: {e}")

            print(f"\n--- Text extraction ---")
            card_text = await scraper.get_card_text(card)
            print(f"get_card_text result (len={len(card_text)}): {repr(card_text[:500])}")

            print(f"\n--- extract_property_data ---")
            prop = await scraper.extract_property_data(card, page)
            print(f"Result: {prop}")

    finally:
        await scraper.close()


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "test":
        asyncio.run(test_one())
    else:
        asyncio.run(main())