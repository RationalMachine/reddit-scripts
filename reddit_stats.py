#!/usr/bin/env python3
"""Fetch r/AskHistorians statistics for the past year using Reddit API."""

import urllib.request
import urllib.parse
import json
from datetime import datetime, timedelta

def fetch_askhistorians_stats():
    """Fetch total submissions and comments from r/AskHistorians for past year."""

    # Reddit's public API endpoint (no auth needed for public data)
    base_url = "https://www.reddit.com/r/AskHistorians"

    headers = {
        'User-Agent': 'Python/3.0 StatsFetcher/1.0'
    }

    # Calculate date 1 year ago
    one_year_ago = datetime.now() - timedelta(days=365)
    timestamp_threshold = int(one_year_ago.timestamp())

    total_submissions = 0
    total_comments = 0

    # Fetch top submissions from the past year
    print("Fetching top submissions from r/AskHistorians for the past year...")

    params = {
        't': 'year',  # Past year
        'limit': 100  # Max per request
    }

    try:
        # Build URL with parameters
        url = f"{base_url}/top.json?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers=headers)

        with urllib.request.urlopen(req) as response:
            data = json.loads(response.read().decode('utf-8'))

        submissions = data['data']['children']
        total_submissions = len(submissions)

        print(f"\nProcessing {total_submissions} submissions...")

        for idx, post in enumerate(submissions, 1):
            post_data = post['data']
            post_title = post_data['title']
            num_comments = post_data.get('num_comments', 0)
            post_url = post_data.get('url', 'N/A')

            total_comments += num_comments

            print(f"\n[{idx}/{total_submissions}] {post_title[:60]}...")
            print(f"  Comments: {num_comments}")
            print(f"  URL: {post_url}")

        # Also try to get more stats via API
        print("\n\nFetching subreddit about info...")
        about_url = f"{base_url}/about.json"
        about_req = urllib.request.Request(about_url, headers=headers)

        with urllib.request.urlopen(about_req) as about_response:
            about_data = json.loads(about_response.read().decode('utf-8'))

        print("\n" + "="*60)
        print("REDDIT R/ASKHISTORIANS STATISTICS")
        print("="*60)
        print(f"Time Period: Past 1 year (sorted by Top)")
        print(f"Submissions Analyzed: {total_submissions}")
        print(f"Total Comments on Top Posts: {total_comments:,}")
        print(f"\nSubreddit Info:")
        print(f"  Total Subscribers: {about_data['data'].get('subscribers', 0):,}")
        print(f"  Active Users: {about_data['data'].get('active_user_count', 0):,}")
        print("="*60)

        # Save to JSON
        results = {
            'timestamp': datetime.now().isoformat(),
            'time_period': 'past 1 year',
            'sort_by': 'top',
            'submissions_analyzed': total_submissions,
            'total_comments': total_comments,
            'subscribers': about_data['data'].get('subscribers', 0),
            'active_users': about_data['data'].get('active_user_count', 0)
        }

        with open('/Users/aditya/askhistorians_stats.json', 'w') as f:
            json.dump(results, f, indent=2)

        print(f"\nResults saved to: /Users/aditya/askhistorians_stats.json")

        return results

    except Exception as e:
        print(f"Error fetching data: {e}")
        import traceback
        traceback.print_exc()
        return None

if __name__ == "__main__":
    fetch_askhistorians_stats()
