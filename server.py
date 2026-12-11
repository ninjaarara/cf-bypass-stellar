"""
Cloudflare Bypass Server for Stellar.rip
Handles Turnstile challenges and retrieves stream tokens
"""
import os
import json
import time
import uuid
import logging
import threading
from datetime import datetime
from flask import Flask, request, jsonify
import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, WebDriverException

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

app = Flask(__name__)

# Global driver pool (simple single driver for free tier)
driver = None
driver_lock = threading.Lock()
driver_last_used = 0
DRIVER_MAX_IDLE = 300  # 5 minutes


def create_driver():
    """Create undetected Chrome driver with stealth settings"""
    global driver
    options = uc.ChromeOptions()
    options.add_argument('--headless=new')
    options.add_argument('--no-sandbox')
    options.add_argument('--disable-dev-shm-usage')
    options.add_argument('--disable-gpu')
    options.add_argument('--window-size=1920,1080')
    options.add_argument('--disable-blink-features=AutomationControlled')
    options.add_argument('--disable-features=IsolateOrigins,site-per-process')
    options.add_argument('--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
    
    # Disable images for faster loading
    prefs = {
        "profile.managed_default_content_settings.images": 2,
        "profile.default_content_setting_values.notifications": 2
    }
    options.add_experimental_option("prefs", prefs)
    
    driver = uc.Chrome(options=options, version_main=None)
    driver.set_page_load_timeout(60)
    driver.implicitly_wait(10)
    logger.info("Chrome driver created successfully")
    return driver


def get_driver():
    """Get or create driver with thread safety"""
    global driver, driver_last_used
    with driver_lock:
        if driver is None:
            create_driver()
        driver_last_used = time.time()
        return driver


def cleanup_driver():
    """Cleanup idle driver"""
    global driver, driver_last_used
    with driver_lock:
        if driver and (time.time() - driver_last_used) > DRIVER_MAX_IDLE:
            try:
                driver.quit()
            except Exception:
                pass
            driver = None
            logger.info("Driver cleaned up due to idle timeout")


def solve_turnstile(url, wait_time=30):
    """
    Navigate to URL and wait for Turnstile challenge to complete
    Returns cookies and localStorage/sessionStorage data
    """
    drv = get_driver()
    try:
        logger.info(f"Navigating to: {url}")
        drv.get(url)
        
        # Wait for page to load
        time.sleep(3)
        
        # Check if we're on Cloudflare challenge page
        page_title = drv.title
        logger.info(f"Page title: {page_title}")
        
        if "Attention Required" in page_title or "Just a moment" in page_title:
            logger.info("Cloudflare challenge detected, waiting for Turnstile...")
            
            # Wait for Turnstile to complete (max wait_time)
            start = time.time()
            while time.time() - start < wait_time:
                # Check if challenge passed (page changed)
                current_title = drv.title
                if "Attention Required" not in current_title and "Just a moment" not in current_title:
                    logger.info("Turnstile challenge passed!")
                    break
                
                # Check for Turnstile iframe and try to interact
                try:
                    iframes = drv.find_elements(By.TAG_NAME, "iframe")
                    for iframe in iframes:
                        src = iframe.get_attribute("src") or ""
                        if "challenges.cloudflare.com" in src or "turnstile" in src:
                            drv.switch_to.frame(iframe)
                            # Try to click checkbox if present
                            try:
                                checkbox = drv.find_element(By.CSS_SELECTOR, "input[type='checkbox'], .cf-turnstile-checkbox")
                                checkbox.click()
                                logger.info("Clicked Turnstile checkbox")
                            except Exception:
                                pass
                            drv.switch_to.default_content()
                except Exception:
                    pass
                
                time.sleep(2)
            else:
                logger.warning("Turnstile timeout, continuing anyway...")
        
        # Wait a bit more for any JS to execute
        time.sleep(3)
        
        # Get cookies
        cookies = drv.get_cookies()
        cookie_dict = {c['name']: c['value'] for c in cookies}
        
        # Get localStorage and sessionStorage
        local_storage = drv.execute_script("return Object.assign({}, window.localStorage);")
        session_storage = drv.execute_script("return Object.assign({}, window.sessionStorage);")
        
        # Get requestToken if available
        request_token = drv.execute_script("return window.__REQUEST_TOKEN__;")
        request_token_expires = drv.execute_script("return window.__REQUEST_TOKEN_EXPIRES_AT__;")
        
        # Get stream token if available
        stream_token = drv.execute_script("""
            if (window.__STREAM_TOKEN_BOOTSTRAP__) {
                return window.__STREAM_TOKEN_BOOTSTRAP__.promise.then ? 'pending' : 'unknown';
            }
            return null;
        """)
        
        result = {
            "success": True,
            "url": drv.current_url,
            "title": drv.title,
            "cookies": cookie_dict,
            "localStorage": local_storage,
            "sessionStorage": session_storage,
            "requestToken": request_token,
            "requestTokenExpiresAt": request_token_expires,
            "streamTokenStatus": stream_token,
            "userAgent": drv.execute_script("return navigator.userAgent;")
        }
        
        logger.info(f"Successfully bypassed: {drv.current_url}")
        return result
        
    except Exception as e:
        logger.error(f"Error solving Turnstile: {e}")
        return {"success": False, "error": str(e)}


def call_api_playback(cookies, request_token, media_id=1081003, media_type="movie"):
    """Call /api/ui/playback with the obtained tokens"""
    drv = get_driver()
    try:
        # Build cookie string
        cookie_str = "; ".join([f"{k}={v}" for k, v in cookies.items()])
        
        # Use browser to make the API call (handles same-origin credentials)
        payload = {
            "mediaId": media_id,
            "mediaType": media_type,
            "tv_slug": "",
            "requestToken": request_token
        }
        
        js_code = f"""
        return fetch('/api/ui/playback', {{
            method: 'POST',
            credentials: 'same-origin',
            cache: 'no-store',
            headers: {{
                'Accept': 'application/json',
                'Content-Type': 'application/json'
            }},
            body: JSON.stringify({json.dumps(payload)})
        }}).then(r => r.ok ? r.json() : {{error: r.status, text: r.text()}});
        """
        
        result = drv.execute_script(js_code)
        return {"success": True, "data": result}
        
    except Exception as e:
        logger.error(f"Error calling playback API: {e}")
        return {"success": False, "error": str(e)}


# Flask routes
@app.route('/health')
def health():
    return jsonify({"status": "ok", "timestamp": datetime.utcnow().isoformat()})


@app.route('/v1', methods=['POST'])
def bypass():
    """Main bypass endpoint - compatible with flaresolverr API"""
    data = request.get_json() or {}
    cmd = data.get('cmd', 'request.get')
    url = data.get('url', 'https://stellar.rip/en/watch/movie/1081003-supergirl')
    max_timeout = data.get('maxTimeout', 60000)
    
    logger.info(f"Received {cmd} request for: {url}")
    
    if cmd == 'request.get':
        result = solve_turnstile(url, wait_time=max_timeout // 1000)
        if result.get('success'):
            return jsonify({
                "status": "ok",
                "solution": {
                    "url": result['url'],
                    "status": 200,
                    "headers": {},
                    "cookies": [{"name": k, "value": v} for k, v in result['cookies'].items()],
                    "response": result
                }
            })
        else:
            return jsonify({"status": "error", "message": result.get('error', 'Unknown error')}), 500
    
    elif cmd == 'sessions.create':
        # Create a persistent session
        session_id = str(uuid.uuid4())
        result = solve_turnstile(url, wait_time=max_timeout // 1000)
        return jsonify({
            "status": "ok",
            "session": session_id,
            "solution": result
        })
    
    elif cmd == 'sessions.destroy':
        return jsonify({"status": "ok", "message": "Session destroyed"})
    
    else:
        return jsonify({"status": "error", "message": f"Unknown command: {cmd}"}), 400


@app.route('/stellar/playback', methods=['POST'])
def stellar_playback():
    """Get stream token for a movie/TV show"""
    data = request.get_json() or {}
    media_id = data.get('mediaId', 1081003)
    media_type = data.get('mediaType', 'movie')
    url = data.get('url', f'https://stellar.rip/en/watch/movie/{media_id}')
    
    logger.info(f"Getting playback token for {media_type}:{media_id}")
    
    # First, bypass Cloudflare and get requestToken
    bypass_result = solve_turnstile(url, wait_time=45)
    
    if not bypass_result.get('success'):
        return jsonify({"success": False, "error": "Failed to bypass Cloudflare"}), 500
    
    request_token = bypass_result.get('requestToken')
    cookies = bypass_result.get('cookies', {})
    
    if not request_token:
        return jsonify({
            "success": False, 
            "error": "requestToken not obtained",
            "bypass_result": bypass_result
        }), 500
    
    # Call playback API
    playback_result = call_api_playback(cookies, request_token, media_id, media_type)
    
    return jsonify({
        "success": True,
        "mediaId": media_id,
        "mediaType": media_type,
        "requestToken": request_token,
        "playback": playback_result,
        "bypass": bypass_result
    })


@app.route('/stellar/info/<int:media_id>', methods=['GET'])
def stellar_info(media_id):
    """Get movie/TV info (no bypass needed - public page)"""
    import requests
    url = f"https://stellar.rip/en/movie/{media_id}"
    try:
        resp = requests.get(url, timeout=30)
        return jsonify({
            "success": True,
            "mediaId": media_id,
            "html": resp.text[:50000]  # Truncate
        })
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


# Cleanup thread
def cleanup_loop():
    while True:
        time.sleep(60)
        cleanup_driver()

cleanup_thread = threading.Thread(target=cleanup_loop, daemon=True)
cleanup_thread.start()


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 8191))
    logger.info(f"Starting server on port {port}")
    app.run(host='0.0.0.0', port=port, threaded=True)