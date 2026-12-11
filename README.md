# Cloudflare Bypass for Stellar.rip

A Docker-based service that bypasses Cloudflare Turnstile challenges on stellar.rip and retrieves stream playback tokens.

## Features

- ✅ Bypasses Cloudflare "Attention Required" / Turnstile challenges
- ✅ Uses `undetected-chromedriver` for stealth browser automation
- ✅ Retrieves `requestToken` and calls `/api/ui/playback` for stream tokens
- ✅ Compatible with flaresolverr API (`/v1` endpoint)
- ✅ Deployable to **Render** (free tier), Railway, Fly.io, or any Docker host
- ✅ Includes Python client for easy integration

## Quick Deploy to Render (Free)

1. **Fork/Clone this repo** to your GitHub/GitLab

2. **Connect to Render**:
   - Go to [Render Dashboard](https://dashboard.render.com)
   - Click **New** → **Web Service**
   - Connect your repository
   - Render will auto-detect `render.yaml` and configure everything

3. **Deploy** - Free tier includes:
   - 512 MB RAM, 0.5 CPU
   - 750 hours/month (enough for 24/7)
   - Auto-sleep after 15 min inactivity (cold start ~30s)

4. **Get your URL**: `https://cf-bypass-stellar.onrender.com`

## Local Development

```bash
# Build
docker build -t cf-bypass-stellar .

# Run
docker run -p 8191:8191 cf-bypass-stellar

# Test
curl http://localhost:8191/health
```

## API Endpoints

### Health Check
```bash
GET /health
```

### Bypass Cloudflare (flaresolverr compatible)
```bash
POST /v1
Content-Type: application/json

{
  "cmd": "request.get",
  "url": "https://stellar.rip/en/watch/movie/1081003-supergirl",
  "maxTimeout": 60000
}
```

### Get Stream Playback Token (Stellar-specific)
```bash
POST /stellar/playback
Content-Type: application/json

{
  "mediaId": 1081003,
  "mediaType": "movie"
}
```

Response:
```json
{
  "success": true,
  "mediaId": 1081003,
  "mediaType": "movie",
  "requestToken": "abc123...",
  "playback": {
    "success": true,
    "data": {
      "success": true,
      "token": "stream_token_here",
      "sources": [...],
      "expiresAt": 1234567890
    }
  }
}
```

### Get Movie Info (public page, no bypass needed)
```bash
GET /stellar/info/1081003
```

## Python Client Usage

```bash
# Install
pip install requests

# Get playback token for Supergirl (movie 1081003)
python client.py --url https://cf-bypass-stellar.onrender.com --movie 1081003 --wait

# Bypass custom URL
python client.py --url https://cf-bypass-stellar.onrender.com --bypass "https://stellar.rip/en/watch/movie/1081003-supergirl"

# Get movie info only
python client.py --url https://cf-bypass-stellar.onrender.com --info 1081003
```

## Using the Stream Token

The playback token response contains stream sources (m3u8, mp4, etc.). Use with any player:

```python
import requests

# Get token
client = StellarBypassClient("https://your-service.onrender.com")
result = client.get_playback_token(1081003)

if result.get('success'):
    playback_data = result['playback']['data']
    if playback_data.get('success'):
        token = playback_data.get('token')
        sources = playback_data.get('sources', [])
        
        # Use token with sources
        for source in sources:
            print(f"Quality: {source.get('quality')}, URL: {source.get('url')}")
            # Add token as header or query param as needed
```

## Architecture

```
┌─────────────┐     ┌──────────────────┐     ┌─────────────────┐
│   Client    │────▶│  Bypass Service  │────▶│  stellar.rip    │
│  (Python)   │     │  (Docker/Render) │     │  (Cloudflare)   │
└─────────────┘     └──────────────────┘     └─────────────────┘
                           │
                    ┌──────┴──────┐
                    ▼             ▼
              ┌───────────┐ ┌───────────┐
              │  Chrome   │ │  Turnstile│
              │ (stealth) │ │  Solver   │
              └───────────┘ └───────────┘
```

## Limitations (Free Tier)

- **Cold starts**: ~30-60s after 15 min inactivity
- **Memory**: 512 MB (Chrome + Python fits but tight)
- **Concurrency**: 1 request at a time (single driver)
- **Timeout**: 60s max per request

## Upgrade Options

| Platform | Cost | Benefits |
|----------|------|----------|
| Render Starter | $7/mo | No sleep, 1 GB RAM, 1 CPU |
| Railway | $5/mo | No sleep, better specs |
| Fly.io | ~$5/mo | Global, no sleep |
| VPS (Hetzner/DO) | $4-6/mo | Full control, more resources |

## Troubleshooting

### "Service not ready" / Cold start
```bash
# Use --wait flag
python client.py --url https://xxx.onrender.com --movie 1081003 --wait
```

### Turnstile not solving
- Increase `maxTimeout` (default 60s)
- Check logs: `docker logs <container>` or Render logs
- Some IPs are heavily flagged - try different region

### Memory issues
```dockerfile
# In Dockerfile, add:
ENV CHROME_FLAGS="--disable-dev-shm-usage --disable-gpu --no-sandbox --single-process"
```

## License

MIT - Use responsibly. Only for content you have rights to access.

## Disclaimer

This tool bypasses Cloudflare protection for educational/research purposes. Ensure you comply with stellar.rip's Terms of Service and applicable laws. The authors are not responsible for misuse.