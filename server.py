"""
Cloudflare Bypass Server for Stellar.rip - Background Job Pattern
Handles Turnstile challenges and retrieves stream tokens via async jobs
"""
import os
import json
import time
import uuid
import logging
import threading
from datetime import datetime
from dataclasses import dataclass, field
from typing import Optional, Dict, Any
from flask import Flask, request, jsonify
import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.common.exceptions import WebDriverException

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

app = Flask(__name__)

# ==================== Job Storage ====================
jobs: Dict[str, 'Job'] = {}
jobs_lock = threading.Lock()

@dataclass
class Job:
    id: str
    status: str  # pending, running, completed, failed
    media_id: int
    media_type: str
    url: str
    result: Optional[Dict] = None
    error: Optional[str] = None
    created_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    started_at: Optional[str] = None
    completed_at: Optional[str] = None

def create_job(media_id: int, media_type: str, url: str) -> Job:
    job_id = str(uuid.uuid4())[:8]
    job = Job(id=job_id, status='pending', media_id=media_id, media_type=media_type, url=url)
    with jobs_lock:
        jobs[job_id] = job
    return job

def get_job(job_id: str) -> Optional[Job]:
    with jobs_lock:
        return jobs.get(job_id)

def update_job(job_id: str, **kwargs):
    with jobs_lock:
        if job_id in jobs:
            job = jobs[job_id]
            for k, v in kwargs.items():
                setattr(job, k, v)

# ==================== Driver Pool ====================
driver = None
driver_lock = threading.Lock()
driver_last_used = 0
DRIVER_MAX_IDLE = 300

def create_driver():
    global driver
    options = uc.ChromeOptions()
    options.add_argument('--headless=new')
    options.add_argument('--no-sandbox')
    options.add_argument('--disable-dev-shm-usage')
    options.add_argument('--disable-gpu')
    options.add_argument('--window-size=1920,1080')
    options.add_argument('--disable-blink-features=AutomationControlled')
    options.add_argument('--disable-features=IsolateOrigins,site-per-process')
    options.add_argument('--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36')
    
    # Add Chrome flags from env var for memory optimization
    import os
    chrome_flags = os.environ.get('CHROME_FLAGS', '')
    for flag in chrome_flags.split():
        if flag:
            options.add_argument(flag)
    
    prefs = {
        "profile.managed_default_content_settings.images": 2,
        "profile.default_content_setting_values.notifications": 2
    }
    options.add_experimental_option("prefs", prefs)
    
    driver = uc.Chrome(options=options, version_main=None)
    driver.set_page_load_timeout(120)
    driver.implicitly_wait(10)
    logger.info("Chrome driver created")
    return driver

def get_driver():
    global driver, driver_last_used
    with driver_lock:
        if driver is None:
            create_driver()
        driver_last_used = time.time()
        return driver

def cleanup_driver():
    global driver, driver_last_used
    with driver_lock:
        if driver and (time.time() - driver_last_used) > DRIVER_MAX_IDLE:
            try:
                driver.quit()
            except Exception:
                pass
            driver = None
            logger.info("Driver cleaned up")

# ==================== Core Logic ====================
def solve_and_get_playback(job: Job):
    """Main worker: bypass Cloudflare, wait for page to hydrate, capture playback response"""
    drv = get_driver()
    media_id = job.media_id
    media_type = job.media_type
    url = job.url
    
    try:
        logger.info(f"[{job.id}] Navigating to: {url}")
        drv.get(url)
        time.sleep(3)
        
        # Wait for Turnstile
        page_title = drv.title
        logger.info(f"[{job.id}] Page title: {page_title}")
        
        if "Attention Required" in page_title or "Just a moment" in page_title:
            logger.info(f"[{job.id}] Cloudflare challenge detected")
            start = time.time()
            max_wait = 90  # Max 90s for Turnstile
            
            while time.time() - start < max_wait:
                current_title = drv.title
                if "Attention Required" not in current_title and "Just a moment" not in current_title:
                    logger.info(f"[{job.id}] Turnstile passed!")
                    break
                
                # Try to click Turnstile checkbox
                try:
                    iframes = drv.find_elements(By.TAG_NAME, "iframe")
                    for iframe in iframes:
                        src = iframe.get_attribute("src") or ""
                        if "challenges.cloudflare.com" in src or "turnstile" in src:
                            drv.switch_to.frame(iframe)
                            try:
                                checkbox = drv.find_element(By.CSS_SELECTOR, "input[type='checkbox'], .cf-turnstile-checkbox")
                                checkbox.click()
                                logger.info(f"[{job.id}] Clicked Turnstile")
                            except Exception:
                                pass
                            drv.switch_to.default_content()
                except Exception:
                    pass
                time.sleep(2)
            else:
                logger.warning(f"[{job.id}] Turnstile timeout")
        
        # Wait for Next.js hydration and requestToken
        logger.info(f"[{job.id}] Waiting for requestToken...")
        token_start = time.time()
        request_token = None
        
        while time.time() - token_start < 30:
            request_token = drv.execute_script("return window.__REQUEST_TOKEN__;")
            if request_token:
                logger.info(f"[{job.id}] Got requestToken")
                break
            time.sleep(1)
        
        if not request_token:
            # Try to trigger it by checking if STREAM_TOKEN_BOOTSTRAP exists
            logger.info(f"[{job.id}] Checking for stream token bootstrap...")
            has_bootstrap = drv.execute_script("return !!window.__STREAM_TOKEN_BOOTSTRAP__;")
            logger.info(f"[{job.id}] Stream bootstrap exists: {has_bootstrap}")
            
            # Wait a bit more for page to fully load
            time.sleep(5)
            request_token = drv.execute_script("return window.__REQUEST_TOKEN__;")
        
        # Get cookies
        cookies = {c['name']: c['value'] for c in drv.get_cookies()}
        
        # Now try to get playback data directly
        logger.info(f"[{job.id}] Fetching playback data...")
        playback_data = None
        
        if request_token:
            # Method 1: Call API with requestToken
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
            try:
                playback_data = drv.execute_script(js_code)
                logger.info(f"[{job.id}] Playback API result: {playback_data}")
            except Exception as e:
                logger.error(f"[{job.id}] Playback API error: {e}")
        
        # Method 2: If no requestToken, try to trigger the page's own bootstrap
        if not playback_data or not playback_data.get('success'):
            logger.info(f"[{job.id}] Trying page's own stream bootstrap...")
            try:
                # Set media IDs in window for the bootstrap script
                drv.execute_script(f"""
                    window.__STELLAR_MEDIA_ID__ = {media_id};
                    window.__STELLAR_MEDIA_TYPE__ = '{media_type}';
                """)
                
                # Wait for bootstrap to complete
                bootstrap_result = drv.execute_script("""
                    if (window.__STREAM_TOKEN_BOOTSTRAP__ && window.__STREAM_TOKEN_BOOTSTRAP__.promise) {
                        return window.__STREAM_TOKEN_BOOTSTRAP__.promise.then(t => ({token: t, source: 'bootstrap'}));
                    }
                    return null;
                """)
                if bootstrap_result:
                    playback_data = {"success": True, "data": bootstrap_result}
            except Exception as e:
                logger.error(f"[{job.id}] Bootstrap error: {e}")
        
        # Build result
        result = {
            "success": True,
            "mediaId": media_id,
            "mediaType": media_type,
            "url": drv.current_url,
            "title": drv.title,
            "cookies": cookies,
            "requestToken": request_token,
            "playback": playback_data,
            "cf_clearance": cookies.get('cf_clearance', '')
        }
        
        if playback_data and playback_data.get('success'):
            result["stream_token"] = playback_data.get('data', {}).get('token')
            result["sources"] = playback_data.get('data', {}).get('sources', [])
        
        return result
        
    except Exception as e:
        logger.error(f"[{job.id}] Error: {e}")
        return {"success": False, "error": str(e)}

# ==================== Background Worker ====================
def job_worker(job_id: str):
    job = get_job(job_id)
    if not job:
        return
    
    update_job(job_id, status='running', started_at=datetime.utcnow().isoformat())
    
    try:
        result = solve_and_get_playback(job)
        if result.get('success'):
            update_job(job_id, status='completed', result=result, completed_at=datetime.utcnow().isoformat())
        else:
            update_job(job_id, status='failed', error=result.get('error'), completed_at=datetime.utcnow().isoformat())
    except Exception as e:
        update_job(job_id, status='failed', error=str(e), completed_at=datetime.utcnow().isoformat())

# ==================== Flask Routes ====================
@app.route('/health')
def health():
    return jsonify({"status": "ok", "timestamp": datetime.utcnow().isoformat(), "jobs_pending": len([j for j in jobs.values() if j.status in ('pending', 'running')])})

@app.route('/jobs', methods=['POST'])
def create_job_endpoint():
    data = request.get_json() or {}
    media_id = data.get('mediaId', 1081003)
    media_type = data.get('mediaType', 'movie')
    url = data.get('url', f'https://stellar.rip/en/watch/movie/{media_id}')
    
    job = create_job(media_id, media_type, url)
    
    # Start background worker
    threading.Thread(target=job_worker, args=(job.id,), daemon=True).start()
    
    return jsonify({
        "success": True,
        "job_id": job.id,
        "status": job.status,
        "poll_url": f"/jobs/{job.id}"
    }), 202

@app.route('/jobs/<job_id>', methods=['GET'])
def get_job_endpoint(job_id):
    job = get_job(job_id)
    if not job:
        return jsonify({"success": False, "error": "Job not found"}), 404
    
    return jsonify({
        "success": True,
        "job_id": job.id,
        "status": job.status,
        "media_id": job.media_id,
        "media_type": job.media_type,
        "result": job.result,
        "error": job.error,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "completed_at": job.completed_at
    })

@app.route('/stellar/playback', methods=['POST'])
def stellar_playback_sync():
    """Sync endpoint - creates job and polls internally (for backward compat)"""
    data = request.get_json() or {}
    media_id = data.get('mediaId', 1081003)
    media_type = data.get('mediaType', 'movie')
    url = data.get('url', f'https://stellar.rip/en/watch/movie/{media_id}')
    
    job = create_job(media_id, media_type, url)
    threading.Thread(target=job_worker, args=(job.id,), daemon=True).start()
    
    # Poll for result (max 120s)
    start = time.time()
    while time.time() - start < 120:
        job = get_job(job.id)
        if job.status == 'completed':
            return jsonify(job.result or {"success": False, "error": "No result"})
        elif job.status == 'failed':
            return jsonify({"success": False, "error": job.error}), 500
        time.sleep(3)
    
    return jsonify({
        "success": False, 
        "error": "Timeout",
        "job_id": job.id,
        "poll_url": f"/jobs/{job.id}"
    }), 504

@app.route('/stellar/info/<int:media_id>', methods=['GET'])
def stellar_info(media_id):
    import requests
    url = f"https://stellar.rip/en/movie/{media_id}"
    try:
        resp = requests.get(url, timeout=30)
        return jsonify({"success": True, "mediaId": media_id, "html": resp.text[:50000]})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500

# ==================== flaresolverr-compatible ====================
@app.route('/v1', methods=['POST'])
def flaresolverr_compat():
    """flaresolverr-compatible endpoint (sync, may timeout on free tier)"""
    data = request.get_json() or {}
    cmd = data.get('cmd', 'request.get')
    url = data.get('url', 'https://stellar.rip/en/watch/movie/1081003-supergirl')
    max_timeout = data.get('maxTimeout', 60000)
    
    logger.info(f"Received {cmd} request for: {url}")
    
    if cmd == 'request.get':
        # Create async job
        job = create_job(1081003, 'movie', url)
        threading.Thread(target=job_worker, args=(job.id,), daemon=True).start()
        
        # Poll briefly
        start = time.time()
        while time.time() - start < min(max_timeout / 1000, 120):
            job = get_job(job.id)
            if job.status == 'completed':
                result = job.result or {}
                return jsonify({
                    "status": "ok",
                    "solution": {
                        "url": result.get('url', url),
                        "status": 200,
                        "headers": {},
                        "cookies": [{"name": k, "value": v} for k, v in result.get('cookies', {}).items()],
                        "response": result
                    }
                })
            elif job.status == 'failed':
                return jsonify({"status": "error", "message": job.error}), 500
            time.sleep(2)
        
        return jsonify({
            "status": "pending",
            "job_id": job.id,
            "poll_url": f"/jobs/{job.id}"
        })
    
    elif cmd == 'sessions.create':
        job = create_job(1081003, 'movie', url)
        threading.Thread(target=job_worker, args=(job.id,), daemon=True).start()
        return jsonify({"status": "ok", "session": job.id, "poll_url": f"/jobs/{job.id}"})
    
    elif cmd == 'sessions.destroy':
        return jsonify({"status": "ok", "message": "Session destroyed"})
    
    else:
        return jsonify({"status": "error", "message": f"Unknown command: {cmd}"}), 400

# Cleanup thread
def cleanup_loop():
    while True:
        time.sleep(60)
        cleanup_driver()
        # Clean old jobs
        with jobs_lock:
            now = time.time()
            to_delete = []
            for jid, job in jobs.items():
                if job.completed_at:
                    try:
                        completed = datetime.fromisoformat(job.completed_at).timestamp()
                        if now - completed > 3600:  # 1 hour
                            to_delete.append(jid)
                    except Exception:
                        pass
            for jid in to_delete:
                del jobs[jid]

threading.Thread(target=cleanup_loop, daemon=True).start()

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 8191))
    logger.info(f"Starting server on port {port}")
    app.run(host='0.0.0.0', port=port, threaded=True)
