#!/usr/bin/env python3
"""
Fetch all positive-scored comments from r/AskHistorians top posts of the past year.

Uses unauthenticated Reddit API (no OAuth required - slower but works without setup).
Rate limit: 10 queries per minute.

This script reads submission IDs from the existing stats file and fetches all comments.
"""

import json
import time
import urllib.request
import urllib.parse
from typing import List, Dict, Optional, Set
from datetime import datetime
from pathlib import Path


class RateLimiter:
    """Simple rate limiter for unauthenticated Reddit API (10 QPM)."""

    def __init__(self, rate: int = 10, per: int = 60):
        self.rate = rate
        self.per = per
        self.allowance = rate
        self.last_check = time.time()

    def wait(self):
        """Wait if necessary to respect rate limit."""
        current = time.time()
        time_passed = current - self.last_check
        self.last_check = current
        self.allowance += time_passed * (self.rate / self.per)

        if self.allowance > self.rate:
            self.allowance = self.rate

        if self.allowance < 1:
            sleep_time = (1 - self.allowance) * (self.per / self.rate)
            time.sleep(sleep_time)
            self.allowance = 0
        else:
            self.allowance -= 1


def fetch_top_submissions(rate_limiter: RateLimiter) -> List[Dict]:
    """Fetch top 100 submissions from the past year using unauthenticated API.

    Args:
        rate_limiter: Rate limiter instance

    Returns:
        List of submission data dicts
    """
    print("Fetching top 100 submissions from r/AskHistorians...")

    headers = {'User-Agent': 'Python/3.0 AskHistoriansFetcher/1.0'}
    params = {'t': 'year', 'limit': 100}
    url = f"https://www.reddit.com/r/AskHistorians/top.json?{urllib.parse.urlencode(params)}"

    rate_limiter.wait()
    req = urllib.request.Request(url, headers=headers)

    with urllib.request.urlopen(req) as response:
        data = json.loads(response.read().decode('utf-8'))

    submissions = data['data']['children']
    print(f"Found {len(submissions)} submissions\n")

    return [sub['data'] for sub in submissions]


def process_comment_tree(
    comment_data: Dict,
    positive_comments: List[Dict],
    more_queue: List[str],
    seen_ids: Set[str]
) -> None:
    """Recursively process comment tree, extracting positive-scoring comments.

    Args:
        comment_data: Comment or 'more' stub data
        positive_comments: List to append positive comments to
        more_queue: List to append 'more' comment IDs to
        seen_ids: Set of already-seen comment IDs
    """
    kind = comment_data.get('kind')

    if kind == 't1':  # Actual comment
        comment = comment_data['data']
        comment_id = comment.get('id')

        if comment_id in seen_ids:
            return
        seen_ids.add(comment_id)

        score = comment.get('score', 0)

        if score > 0:
            body = comment.get('body', '')
            if body and body != '[deleted]' and body != '[removed]':
                positive_comments.append({
                    'text': body,
                    'score': score
                })

        # Process replies recursively
        replies = comment.get('replies')
        if replies and replies.get('kind') == 'Listing':
            for child in replies['data']['children']:
                process_comment_tree(child, positive_comments, more_queue, seen_ids)

    elif kind == 'more':  # Pagination stub
        children = comment_data['data'].get('children', [])
        # Limit pagination to avoid excessive API calls
        if len(more_queue) < 500:  # Cap at 500 more children to fetch
            more_queue.extend(children[:500 - len(more_queue)])


def fetch_submission_comments(
    submission_id: str,
    rate_limiter: RateLimiter,
    headers: dict
) -> List[Dict]:
    """Fetch all positive comments for a submission.

    Args:
        submission_id: Reddit submission ID
        rate_limiter: Rate limiter instance
        headers: Request headers

    Returns:
        List of positive comment dicts with 'text' and 'score'
    """
    positive_comments: List[Dict] = []
    more_queue: List[str] = []
    seen_ids: Set[str] = set()

    # Initial fetch
    rate_limiter.wait()
    url = f"https://www.reddit.com/r/AskHistorians/comments/{submission_id}.json?sort=top&limit=100"
    req = urllib.request.Request(url, headers=headers)

    with urllib.request.urlopen(req) as response:
        data = json.loads(response.read().decode('utf-8'))

    # Process initial comments (index 1 is the comments listing)
    if len(data) > 1 and 'data' in data[1]:
        for child in data[1]['data']['children']:
            process_comment_tree(child, positive_comments, more_queue, seen_ids)

    # Fetch additional comments via pagination (limited to avoid excessive calls)
    link_id = f't3_{submission_id}'
    max_pagination_calls = 10  # Limit pagination calls per submission
    pagination_count = 0

    while more_queue and pagination_count < max_pagination_calls:
        # Process up to 100 comment IDs at a time
        batch = more_queue[:100]
        more_queue = more_queue[100:]

        pagination_count += 1
        rate_limiter.wait()

        params = {
            'api_type': 'json',
            'link_id': link_id,
            'children': ','.join(batch),
            'limit_comments': 'true',
            'sort': 'top'
        }

        more_url = f"https://www.reddit.com/api/morechildren?{urllib.parse.urlencode(params)}"
        more_req = urllib.request.Request(more_url, headers=headers, method='POST')

        try:
            with urllib.request.urlopen(more_req) as response:
                more_data = json.loads(response.read().decode('utf-8'))

            if 'json' in more_data and 'data' in more_data['json']:
                for thing in more_data['json']['data'].get('things', []):
                    process_comment_tree(thing, positive_comments, more_queue, seen_ids)
        except Exception as e:
            # Some pagination calls may fail, continue anyway
            print(f"  Pagination call {pagination_count} failed: {e}")
            continue

    return positive_comments


def save_progress(
    comments: List[Dict],
    output_file: Path,
    submissions_processed: int,
    total_submissions: int
) -> None:
    """Save current progress to file.

    Args:
        comments: List of all positive comments so far
        output_file: Output file path
        submissions_processed: Number of submissions processed
        total_submissions: Total number of submissions to process
    """
    data = {
        'metadata': {
            'timestamp': datetime.now().isoformat(),
            'subreddit': 'AskHistorians',
            'time_period': 'past 1 year',
            'sort_by': 'top',
            'submissions_analyzed': total_submissions,
            'submissions_processed': submissions_processed,
            'total_positive_comments': len(comments)
        },
        'comments': comments
    }

    with open(output_file, 'w') as f:
        json.dump(data, f, indent=2)


def display_final_statistics(comments: List[Dict]) -> None:
    """Display verification statistics.

    Args:
        comments: List of all positive comments
    """
    if not comments:
        print("No comments found.")
        return

    total = len(comments)
    scores = [c['score'] for c in comments]

    print("\n" + "=" * 60)
    print("VERIFICATION RESULTS")
    print("=" * 60)
    print(f"Total comments: {total:,}")
    print(f"Score range: {min(scores)} to {max(scores)}")
    print(f"Average score: {sum(scores) / len(scores):.2f}")
    print(f"All positive: {all(s > 0 for s in scores)}")

    # Display sample
    print(f"\nSample of 5 comments:")
    for i, comment in enumerate(comments[:5], 1):
        print(f"\n{i}. Score: {comment['score']}")
        print(f"   Text: {comment['text'][:150]}...")

    print("=" * 60)


def main():
    """Main execution function."""
    output_file = Path('/Users/aditya/askhistorians_positive_comments.json')

    print("=" * 60)
    print("ASKHISTORIANS POSITIVE COMMENTS FETCHER")
    print("=" * 60)
    print("\nUsing unauthenticated API (10 QPM).")
    print("This will be slower but requires no OAuth setup.")
    print("Estimated time: 30-60 minutes for 100 submissions.\n")

    # Check for existing progress to resume
    start_index = 0
    all_comments: List[Dict] = []

    if output_file.exists():
        print(f"Found existing output file: {output_file}")
        try:
            with open(output_file) as f:
                data = json.load(f)
                start_index = data['metadata'].get('submissions_processed', 0)
                all_comments = data.get('comments', [])
            print(f"Resuming from submission {start_index + 1}")
            print(f"Already fetched {len(all_comments)} comments\n")
        except (json.JSONDecodeError, KeyError):
            print("Error reading existing file. Starting fresh.\n")

    try:
        headers = {'User-Agent': 'Python/3.0 AskHistoriansFetcher/1.0'}
        rate_limiter = RateLimiter(rate=10, per=60)

        # Fetch submissions
        submissions = fetch_top_submissions(rate_limiter)

        # Process each submission
        total_submissions = len(submissions)
        start_time = time.time()

        for i in range(start_index, total_submissions):
            submission = submissions[i]
            submission_id = submission['id']
            submission_title = submission['title'][:60]

            print(f"[{i + 1}/{total_submissions}] {submission_title}...")

            try:
                comments = fetch_submission_comments(
                    submission_id, rate_limiter, headers
                )
                all_comments.extend(comments)
                print(f"  Found {len(comments)} positive comments")
                print(f"  Total so far: {len(all_comments):,}")

                # Estimate remaining time
                elapsed = time.time() - start_time
                if i > start_index:
                    avg_time_per_sub = elapsed / (i - start_index + 1)
                    remaining_subs = total_submissions - i - 1
                    est_remaining = avg_time_per_sub * remaining_subs
                    print(f"  Est. remaining: {est_remaining / 60:.1f} minutes")

                print()

                # Save progress incrementally
                save_progress(all_comments, output_file, i + 1, total_submissions)

            except Exception as e:
                print(f"  Error processing submission: {e}")
                print(f"  Continuing...\n")
                continue

        # Final statistics
        display_final_statistics(all_comments)
        print(f"\nResults saved to: {output_file}")

    except KeyboardInterrupt:
        print("\n\nInterrupted by user. Progress has been saved.")
        print(f"Resume by running the script again.")
    except Exception as e:
        print(f"\nError: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    main()
