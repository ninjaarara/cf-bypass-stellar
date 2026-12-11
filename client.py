#!/usr/bin/env python3
"""
Client for cf-bypass-stellar service
Usage:
    python client.py --url https://your-service.onrender.com --movie 1081003
    python client.py --url https://your-service.onrender.com --bypass "https://stellar.rip/en/watch/movie/1081003-supergirl"
"""
import argparse
import json
import requests
import sys
import time


class StellarBypassClient:
    def __init__(self, base_url, timeout=120):
        self.base_url = base_url.rstrip('/')
        self.timeout = timeout
        self.session = requests.Session()
    
    def health_check(self):
        """Check if service is healthy"""
        try:
            resp = self.session.get(f"{self.base_url}/health", timeout=10)
            return resp.json()
        except Exception as e:
            return {"error": str(e)}
    
    def bypass_cloudflare(self, url, max_timeout=60000):
        """Bypass Cloudflare Turnstile for a URL (flaresolverr compatible)"""
        payload = {
            "cmd": "request.get",
            "url": url,
            "maxTimeout": max_timeout
        }
        try:
            resp = self.session.post(
                f"{self.base_url}/v1",
                json=payload,
                timeout=self.timeout
            )
            return resp.json()
        except Exception as e:
            return {"status": "error", "message": str(e)}
    
    def get_playback_token(self, media_id, media_type="movie"):
        """Get stream playback token for a movie/TV show"""
        payload = {
            "mediaId": media_id,
            "mediaType": media_type
        }
        try:
            resp = self.session.post(
                f"{self.base_url}/stellar/playback",
                json=payload,
                timeout=self.timeout
            )
            return resp.json()
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def get_movie_info(self, media_id):
        """Get movie info from public page"""
        try:
            resp = self.session.get(
                f"{self.base_url}/stellar/info/{media_id}",
                timeout=30
            )
            return resp.json()
        except Exception as e:
            return {"success": False, "error": str(e)}


def main():
    parser = argparse.ArgumentParser(description="Stellar.rip Cloudflare Bypass Client")
    parser.add_argument('--url', required=True, help='Base URL of bypass service (e.g., https://cf-bypass-stellar.onrender.com)')
    parser.add_argument('--movie', type=int, help='Movie ID to get playback token for')
    parser.add_argument('--type', choices=['movie', 'tv'], default='movie', help='Media type')
    parser.add_argument('--bypass', help='Custom URL to bypass Cloudflare')
    parser.add_argument('--info', type=int, help='Get movie info only')
    parser.add_argument('--wait', action='store_true', help='Wait for service to be ready')
    args = parser.parse_args()
    
    client = StellarBypassClient(args.url)
    
    # Wait for service if requested
    if args.wait:
        print("Waiting for service to be ready...")
        for i in range(30):
            health = client.health_check()
            if health.get('status') == 'ok':
                print("Service is ready!")
                break
            print(f"  Attempt {i+1}/30: {health}")
            time.sleep(10)
        else:
            print("Service not ready after 5 minutes")
            sys.exit(1)
    
    # Health check
    health = client.health_check()
    print(f"Health check: {json.dumps(health, indent=2)}")
    
    if args.info:
        print(f"\nGetting info for movie {args.info}...")
        result = client.get_movie_info(args.info)
        print(json.dumps(result, indent=2))
    
    elif args.movie:
        print(f"\nGetting playback token for {args.type} {args.movie}...")
        result = client.get_playback_token(args.movie, args.type)
        print(json.dumps(result, indent=2))
        
        # Save to file
        filename = f"stellar_playback_{args.type}_{args.movie}.json"
        with open(filename, 'w') as f:
            json.dump(result, f, indent=2)
        print(f"\nSaved to {filename}")
    
    elif args.bypass:
        print(f"\nBypassing Cloudflare for: {args.bypass}")
        result = client.bypass_cloudflare(args.bypass)
        print(json.dumps(result, indent=2))
        
        filename = "stellar_bypass_result.json"
        with open(filename, 'w') as f:
            json.dump(result, f, indent=2)
        print(f"\nSaved to {filename}")
    
    else:
        parser.print_help()


if __name__ == '__main__':
    main()