#!/usr/bin/env python3
"""
Reddit Harvest CLI - Convert Reddit discussions into Markdown reports.

Usage:
    python reddit_harvest.py "List books mentioned about the French Revolution"
    python reddit_harvest.py "Summarize debates on color revolutions" --subreddit AskHistorians --limit-posts 5
"""

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
import urllib.parse

import requests
from openai import OpenAI


# =============================================================================
# CONFIGURATION
# =============================================================================

DEFAULT_OUTPUT_DIR = Path("/Users/aditya/Documents/Scripts/Reddit/out")
DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_MAX_TOKENS = 800
DEFAULT_TEMPERATURE = 0.1

REddit_BASE_URL = "https://www.reddit.com"
REDDIT_RATE_LIMIT_DELAY = 1.0
OPENAI_THROTTLE_DELAY = 0.3

MAX_RETRIES = 5
BASE_BACKOFF = 2.0


# =============================================================================
# DATA CLASSES
# =============================================================================

@dataclass
class QueryPass:
    """A single query pass in the broadening ladder."""
    query: str
    results_count: int


@dataclass
class OAuthToken:
    """OAuth token cache."""
    access_token: str
    expires_at: float  # Unix timestamp
    token_type: str = "bearer"


@dataclass
class AskInterpretation:
    """Result of parsing the user's ask."""
    search_intent: str  # Short phrase for filenames
    query_plan: list[str]  # 2-4 queries from narrow to broad
    extracted_keywords: list[str]  # For debug
    analysis_mode: str  # references_books, summary, etc.
    search_sort: str  # relevance or new


@dataclass
class RedditPost:
    """A Reddit post with its comments."""
    title: str
    author: str
    score: int
    url: str
    permalink: str
    created_utc: float
    num_comments: int
    selftext: str = ""  # Post body text
    top_comments: list[dict] = field(default_factory=list)
    relevance_score: float = 0.0  # Relevance to query


@dataclass
class AnalysisResult:
    """Result from OpenAI analysis of a post."""
    answer: str
    items: list[str]
    tags: list[str]
    confidence: float


# =============================================================================
# SUBREDDIT NORMALIZATION
# =============================================================================

class RedditOAuthClient:
    """Reddit OAuth client for app-only auth."""

    def __init__(self):
        self.client_id = os.environ.get("REDDIT_CLIENT_ID")
        self.client_secret = os.environ.get("REDDIT_CLIENT_SECRET")
        self.user_agent = os.environ.get("REDDIT_USER_AGENT", "reddit_harvest/1.0")
        self.token: Optional[OAuthToken] = None
        self.base_url = "https://oauth.reddit.com"

    def is_available(self) -> bool:
        """Check if OAuth credentials are available."""
        return bool(self.client_id and self.client_secret)

    def get_token(self) -> Optional[str]:
        """Get valid access token, fetching or refreshing as needed."""
        if not self.is_available():
            return None

        # Check if cached token is still valid
        if self.token and time.time() < self.token.expires_at:
            return self.token.access_token

        # Fetch new token
        auth = (self.client_id, self.client_secret)
        data = {"grant_type": "client_credentials"}
        headers = {"User-Agent": self.user_agent}

        try:
            response = requests.post(
                "https://www.reddit.com/api/v1/access_token",
                auth=auth,
                data=data,
                headers=headers,
                timeout=10
            )

            if response.status_code == 200:
                token_data = response.json()
                expires_in = token_data.get("expires_in", 3600)
                self.token = OAuthToken(
                    access_token=token_data["access_token"],
                    expires_at=time.time() + expires_in - 60,  # Refresh 1 min early
                    token_type=token_data.get("token_type", "bearer")
                )
                return self.token.access_token
            else:
                print(f"    [OAuth token fetch failed: {response.status_code}]")
                return None

        except Exception as e:
            print(f"    [OAuth token error: {e}]")
            return None

    def search(self, subreddit: str, query: str, time_filter: str,
              search_sort: str, max_pages: int, limit_per_page: int = 100) -> tuple[list[RedditPost], int, Optional[str]]:
        """
        Search using OAuth endpoint.

        Returns:
            (posts, total_count, error_reason)
        """
        token = self.get_token()
        if not token:
            return [], 0, "No token available"

        posts = []
        after = None
        query_encoded = urllib.parse.quote(query)

        headers = {
            "Authorization": f"Bearer {token}",
            "User-Agent": self.user_agent
        }

        for page in range(max_pages):
            url = (
                f"{self.base_url}/r/{subreddit}/search"
                f"?q={query_encoded}"
                f"&restrict_sr=1"
                f"&sort={search_sort}"
                f"&t={time_filter}"
                f"&limit={limit_per_page}"
            )
            if after:
                url += f"&after={after}"

            if page == 0:
                print(f"  [Pass {page + 1}] Searching (OAuth): {query}")
            else:
                print(f"  [Pass {page + 1}] Fetching page {page + 1}...")

            try:
                response = requests.get(url, headers=headers, timeout=10)

                if response.status_code == 401:
                    # Token expired, refresh and retry once
                    self.token = None
                    token = self.get_token()
                    if not token:
                        return posts, len(posts), "Authentication failed (401)"
                    headers["Authorization"] = f"Bearer {token}"
                    response = requests.get(url, headers=headers, timeout=10)

                if response.status_code == 200:
                    data = response.json()
                    children = data["data"].get("children", [])

                    if not children:
                        break

                    for child in children:
                        if child.get("kind") == "t3":
                            post_data = child["data"]
                            posts.append(RedditPost(
                                title=post_data["title"],
                                author=post_data["author"],
                                score=post_data["score"],
                                url=post_data["url"],
                                permalink=post_data["permalink"],
                                created_utc=post_data["created_utc"],
                                num_comments=post_data["num_comments"],
                                selftext=post_data.get("selftext", "")
                            ))

                    after = data["data"].get("after")
                    if not after:
                        break

                    time.sleep(REDDIT_RATE_LIMIT_DELAY)

                elif response.status_code in (429, 503):
                    wait_time = BASE_BACKOFF ** page
                    print(f"    [Rate limited, waiting {wait_time:.1f}s...]")
                    time.sleep(wait_time)
                else:
                    return posts, len(posts), f"HTTP {response.status_code}"

            except Exception as e:
                return posts, len(posts), str(e)

        return posts, len(posts), None


def normalize_subreddit(name: str) -> str:
    """
    Normalize subreddit name to pure form (no r/, URLs, whitespace).

    Examples:
        AskHistorians -> AskHistorians
        r/AskHistorians -> AskHistorians
        /r/AskHistorians -> AskHistorians
        https://reddit.com/r/AskHistorians -> AskHistorians
    """
    name = name.strip()

    # Remove URL if present
    if "reddit.com/r/" in name:
        match = re.search(r"/r/([^/?]+)", name)
        if match:
            name = match.group(1)

    # Remove r/ or /r/ prefix
    name = re.sub(r"^/?r/?", "", name)

    # Clean up any trailing slashes or whitespace
    name = name.strip().strip("/")

    return name


def slugify(text: str) -> str:
    """Convert text to filename-safe slug."""
    # Convert to lowercase and replace spaces with hyphens
    slug = text.lower().replace(" ", "-")
    # Remove non-alphanumeric characters except hyphens
    slug = re.sub(r"[^a-z0-9-]", "", slug)
    # Collapse multiple hyphens
    slug = re.sub(r"-+", "-", slug)
    # Limit length
    if len(slug) > 60:
        slug = slug[:60].rstrip("-")
    return slug


# =============================================================================
# ASK INTERPRETATION & QUERY PLAN BUILDER
# =============================================================================

def detect_recency(ask: str) -> bool:
    """Detect if ask implies recency (local heuristics, no LLM)."""
    recency_tokens = [
        "latest", "recent", "new", "newest", "current",
        "this year", "this month", "this week", "today",
        "trending", "past month", "last 6 months", "last month",
        "past year", "this quarter"
    ]
    ask_lower = ask.lower()
    return any(token in ask_lower for token in recency_tokens)


def build_query_plan(ask: str) -> tuple[str, list[str], list[str]]:
    """
    Build search query plan from natural language ask.

    Returns:
        (search_intent, query_plan, extracted_keywords)

    Query plan goes from narrow → broad (2-4 queries).
    Preserves multi-word phrases and adds synonyms.
    """
    ask_lower = ask.lower()

    # Extract key phrases and terms
    # Preserve quoted phrases and multi-word expressions
    queries = []

    # Common multi-word historical/academic phrases to preserve
    phrase_patterns = [
        r"world war i{1,3}",  # World War I, II, III
        r"french revolution",
        r"american civil war",
        r"cold war",
        r"industrial revolution",
        r"middle ages",
        r"ancient rome",
        r"ancient greece",
    ]

    # Extract phrases
    found_phrases = []
    for pattern in phrase_patterns:
        matches = re.findall(pattern, ask_lower)
        found_phrases.extend(matches)

    # Build narrow query (most specific)
    narrow_terms = []

    # Add phrases with synonyms
    phrase_synonyms = {
        "world war i": ["wwi", "first world war"],
        "world war ii": ["wwii", "world war 2", "second world war"],
        "world war iii": ["wwiii", "third world war"],
        "french revolution": [],
        "american civil war": ["us civil war"],
        "cold war": [],
        "industrial revolution": [],
        "middle ages": ["medieval"],
        "ancient rome": ["roman empire", "roman"],
        "ancient greece": ["greek antiquity", "hellenistic"],
    }

    for phrase in found_phrases:
        narrow_terms.append(phrase)
        if phrase in phrase_synonyms:
            narrow_terms.extend(phrase_synonyms[phrase])

    # Add reference terms if asking for references
    reference_terms = []
    if any(word in ask_lower for word in ["book", "books", "reading", "recommend"]):
        reference_terms.extend(["book", "books"])
    if any(word in ask_lower for word in ["paper", "research", "study", "journal", "academic"]):
        reference_terms.extend(["paper", "research", "study"])
    if any(word in ask_lower for word in ["sources", "bibliography", "citation"]):
        reference_terms.extend(["sources", "bibliography"])

    # Generic ranking words to drop unless necessary
    ranking_words = {"best", "top", "good", "great", "recommended", "recommend"}

    # Extract other meaningful words (not ranking words, not stopwords)
    stopwords = {
        "that", "this", "with", "from", "have", "they", "what", "when", "where",
        "about", "just", "like", "know", "want", "looking", "really", "some",
        "more", "much", "does", "don", "didn", "isn", "aren", "won", "can"
    }

    words = re.findall(r"\b[a-z]{3,}\b", ask_lower)
    meaningful_words = [
        w for w in words
        if w not in stopwords and w not in ranking_words and w not in " ".join(found_phrases)
    ][:8]

    # Build query ladder (narrow → broad)
    query_plan = []

    # Query 1: Narrowest (phrases + references + top 2-3 meaningful words)
    if narrow_terms:
        q1_parts = narrow_terms[:2]  # Top 2 phrase terms
        if reference_terms:
            q1_parts.extend(reference_terms[:2])
        q1_parts.extend(meaningful_words[:2])
        if q1_parts:
            query_plan.append(" ".join(q1_parts))

    # Query 2: Medium (phrases + references)
    if narrow_terms and reference_terms:
        q2_parts = narrow_terms[:2] + reference_terms[:1]
        query_plan.append(" ".join(q2_parts))

    # Query 3: Broad (just phrases)
    if narrow_terms:
        query_plan.append(" ".join(narrow_terms[:1]))

    # Query 4: Fallback (meaningful words only, limit to 3-4)
    if meaningful_words:
        query_plan.append(" ".join(meaningful_words[:4]))

    # Ensure we have at least 2 queries
    if len(query_plan) < 2:
        # Use generic expansion
        query_plan.append(" ".join(meaningful_words[:3]))

    # Limit to 4 queries
    query_plan = query_plan[:4]

    # Search intent for filename (first 6 words of original ask)
    search_intent = " ".join(ask.split()[:6])
    if len(ask) > 45:
        search_intent = ask[:42] + "..."

    # Extract keywords for debug
    extracted_keywords = list(set(narrow_terms + reference_terms + meaningful_words))

    return search_intent, query_plan, extracted_keywords


def interpret_ask(ask: str) -> AskInterpretation:
    """
    Parse the user's natural language ask into structured parameters.

    Uses query plan builder + analysis mode detection.
    """
    ask_lower = ask.lower()

    # Detect analysis mode
    if any(word in ask_lower for word in ["book", "books", "novel", "reading", "literature"]):
        analysis_mode = "references_books"
    elif any(word in ask_lower for word in ["paper", "research", "study", "journal", "academic"]):
        analysis_mode = "references_papers"
    elif any(word in ask_lower for word in ["summarize", "summary", "overview", "debate", "viewpoint"]):
        analysis_mode = "summary"
    elif any(word in ask_lower for word in ["tool", "workflow", "software", "app", "recommend"]):
        analysis_mode = "tools/workflows"
    else:
        analysis_mode = "general_extraction"

    # Build query plan
    search_intent, query_plan, extracted_keywords = build_query_plan(ask)

    # Determine search sort (adaptive default)
    is_recent = detect_recency(ask)
    search_sort = "new" if is_recent else "relevance"

    return AskInterpretation(
        search_intent=search_intent,
        query_plan=query_plan,
        extracted_keywords=extracted_keywords,
        analysis_mode=analysis_mode,
        search_sort=search_sort
    )


# =============================================================================
# REDDIT DATA COLLECTION
# =============================================================================

def fetch_with_retry(url: str, max_retries: int = MAX_RETRIES) -> Optional[dict]:
    """
    Fetch URL with exponential backoff on 429/503 errors.

    Returns JSON dict or None if failed permanently.
    """
    for attempt in range(max_retries):
        try:
            response = requests.get(url, timeout=10, headers={"User-Agent": "RedditHarvest/1.0"})

            if response.status_code == 200:
                return response.json()
            elif response.status_code in (429, 503):
                wait_time = BASE_BACKOFF ** attempt
                print(f"    [Rate limited, waiting {wait_time:.1f}s...]")
                time.sleep(wait_time)
            elif response.status_code in (403, 404):
                print(f"    [Error: {response.status_code} - access denied or not found]")
                return None
            else:
                print(f"    [Error: {response.status_code}]")
                return None

        except requests.RequestException as e:
            print(f"    [Request error: {e}]")
            if attempt < max_retries - 1:
                time.sleep(BASE_BACKOFF ** attempt)
            else:
                return None

    return None


def calculate_relevance_score(post: RedditPost, query_terms: list[str]) -> float:
    """Calculate relevance score based on title/selftext term frequency."""
    title_lower = post.title.lower()
    selftext_lower = post.selftext.lower()
    score = 0.0
    query_terms_lower = [q.lower() for q in query_terms]

    for term in query_terms_lower:
        if " " in term:  # Multi-word phrase
            if term in title_lower:
                score += 3.0
            if term in selftext_lower:
                score += 1.5
        else:
            score += title_lower.count(term) * 1.0
            score += selftext_lower.count(term) * 0.3

    # Boost if query term in first 5 words of title
    first_words = title_lower.split()[:5]
    for term in query_terms_lower:
        if term in first_words:
            score += 2.0

    return score


def calculate_score_stats(posts: list[RedditPost]) -> tuple[float, float, float]:
    """Calculate min, max, and median relevance scores from a list of posts."""
    if not posts:
        return 0.0, 0.0, 0.0

    scores = [p.relevance_score for p in posts]
    scores_sorted = sorted(scores)

    min_score = scores_sorted[0]
    max_score = scores_sorted[-1]

    # Median
    n = len(scores_sorted)
    if n % 2 == 0:
        median_score = (scores_sorted[n // 2 - 1] + scores_sorted[n // 2]) / 2.0
    else:
        median_score = scores_sorted[n // 2]

    return min_score, max_score, median_score


def fetch_search_results(subreddit, query, time_filter, search_sort, max_pages, limit_per_page=100, oauth_client=None):
    """
    Fetch search results using OAuth or public endpoint.

    Args:
        oauth_client: RedditOAuthClient instance if available

    Returns:
        (posts, total_count, used_oauth, oauth_error)
    """
    # Try OAuth first if available
    if oauth_client and oauth_client.is_available():
        posts, count, error = oauth_client.search(subreddit, query, time_filter, search_sort, max_pages, limit_per_page)
        if not error:
            return posts, count, True, None
        else:
            print(f"    [OAuth search failed: {error}, falling back to public]")
            return posts, count, False, error

    # Fallback to public endpoint
    posts = []
    after = None
    query_encoded = urllib.parse.quote(query)

    for page in range(max_pages):
        url = f"{REddit_BASE_URL}/r/{subreddit}/search.json?q={query_encoded}&restrict_sr=1&sort={search_sort}&t={time_filter}&limit={limit_per_page}"
        if after:
            url += f"&after={after}"

        if page == 0:
            print(f"  [Pass {page + 1}] Searching (public): {query}")
        else:
            print(f"  [Pass {page + 1}] Fetching page {page + 1}...")

        data = fetch_with_retry(url)
        if not data or "data" not in data:
            break

        children = data["data"].get("children", [])
        if not children:
            break

        for child in children:
            if child.get("kind") == "t3":
                post_data = child["data"]
                posts.append(RedditPost(
                    title=post_data["title"],
                    author=post_data["author"],
                    score=post_data["score"],
                    url=post_data["url"],
                    permalink=post_data["permalink"],
                    created_utc=post_data["created_utc"],
                    num_comments=post_data["num_comments"],
                    selftext=post_data.get("selftext", "")
                ))

        after = data["data"].get("after")
        if not after:
            break

        time.sleep(REDDIT_RATE_LIMIT_DELAY)

    return posts, len(posts), False, None


def fetch_posts_with_broadening_ladder(subreddit, query_plan, time_filter, search_sort, min_results, max_search_pages, oauth_client=None):
    """Try queries from narrow to broad until min_results met."""
    all_posts = {}
    query_passes = []
    selected_pass = -1
    insufficient = True
    oauth_used = False
    oauth_error = None

    for pass_idx, query in enumerate(query_plan):
        posts, count, used_oauth, error = fetch_search_results(subreddit, query, time_filter, search_sort, max_search_pages, oauth_client=oauth_client)
        query_passes.append(QueryPass(query=query, results_count=count))

        if used_oauth and not oauth_used:
            oauth_used = True
        if error and not oauth_error:
            oauth_error = error

        for post in posts:
            if post.url not in all_posts:
                all_posts[post.url] = post

        if len(all_posts) >= min_results:
            selected_pass = pass_idx
            insufficient = False
            print(f"  [Met minimum: {len(all_posts)} >= {min_results}]")
            break
        else:
            print(f"  [Pass {pass_idx + 1}: {len(all_posts)} < {min_results}, broadening...]")

    if insufficient:
        print(f"  [All passes done. Found {len(all_posts)}]")
        selected_pass = len(query_passes) - 1 if query_passes else 0

    return list(all_posts.values()), query_passes, selected_pass, insufficient, oauth_used, oauth_error


def fetch_top_posts_only(subreddit, time_filter, limit):
    """Fetch from top.json ONLY when explicitly requested."""
    url = f"{REddit_BASE_URL}/r/{subreddit}/top.json?t={time_filter}&limit={limit}"
    print(f"Fetching posts from: r/{subreddit} (top posts)")

    data = fetch_with_retry(url)
    if not data or "data" not in data:
        return []

    posts = []
    for child in data["data"]["children"]:
        post_data = child["data"]
        posts.append(RedditPost(
            title=post_data["title"],
            author=post_data["author"],
            score=post_data["score"],
            url=post_data["url"],
            permalink=post_data["permalink"],
            created_utc=post_data["created_utc"],
            num_comments=post_data["num_comments"],
            selftext=post_data.get("selftext", "")
        ))

    print(f"  Fetched {len(posts)} posts")
    return posts


def fetch_top_posts(
    subreddit: str,
    time_filter: str,
    limit: int,
    keywords: list[str] = None
) -> tuple[list[RedditPost], bool]:
    """
    Fetch posts from subreddit using search or top endpoint.

    Tries search.json first with keywords, falls back to top.json if <5 results.

    Args:
        subreddit: Normalized subreddit name
        time_filter: day, week, month, year, all
        limit: Number of posts to fetch
        keywords: Optional keywords for search (will be joined with +)

    Returns:
        (List of RedditPost objects, fallback_used flag)
    """
    fallback_used = False
    posts = []

    # Try search first if keywords provided
    if keywords:
        search_query = "+".join(keywords)
        search_url = f"{REddit_BASE_URL}/r/{subreddit}/search.json?q={search_query}&restrict_sr=1&sort=new&t={time_filter}&limit={limit}"
        print(f"Fetching posts from: r/{subreddit} (search: {search_query})")

        data = fetch_with_retry(search_url)
        if data and "data" in data:
            # Search results are in data.children
            for child in data["data"].get("children", []):
                if child.get("kind") == "t3":  # t3 = post
                    post_data = child["data"]
                    posts.append(RedditPost(
                        title=post_data["title"],
                        author=post_data["author"],
                        score=post_data["score"],
                        url=post_data["url"],
                        permalink=post_data["permalink"],
                        created_utc=post_data["created_utc"],
                        num_comments=post_data["num_comments"]
                    ))

            print(f"  Fetched {len(posts)} posts via search")

            # Fallback to top.json if <5 results
            if len(posts) < 5:
                print(f"  [Only {len(posts)} search results, falling back to top posts]")
                fallback_used = True
                posts = []  # Clear and fetch from top
            else:
                return posts, False
        else:
            print(f"  [Search failed, falling back to top posts]")
            fallback_used = True

    # Fetch from top.json (either no keywords, or search failed/had few results)
    if not posts:
        top_url = f"{REddit_BASE_URL}/r/{subreddit}/top.json?t={time_filter}&limit={limit}"
        if not keywords:
            print(f"Fetching posts from: r/{subreddit} (top posts)")
        else:
            print(f"Fetching posts from: r/{subreddit} (top posts - fallback)")

        data = fetch_with_retry(top_url)
        if data and "data" in data:
            for child in data["data"]["children"]:
                post_data = child["data"]
                posts.append(RedditPost(
                    title=post_data["title"],
                    author=post_data["author"],
                    score=post_data["score"],
                    url=post_data["url"],
                    permalink=post_data["permalink"],
                    created_utc=post_data["created_utc"],
                    num_comments=post_data["num_comments"]
                ))

            print(f"  Fetched {len(posts)} posts")

    return posts, fallback_used


def fetch_comments(post: RedditPost, limit: int) -> bool:
    """
    Fetch top-level comments for a post.

    Returns True if successful, False otherwise.
    """
    url = f"{REddit_BASE_URL}{post.permalink}.json?limit={limit}"
    data = fetch_with_retry(url)

    if not data or len(data) < 2:
        return False

    # Second element contains comments
    comments_data = data[1]["data"]["children"]

    # Extract top-level comments only
    for child in comments_data:
        if child["kind"] != "t1":  # t1 = comment
            continue

        comment = child["data"]
        author_lower = comment["author"].lower()

        # Skip bots
        if "bot" in author_lower or "automoderator" in author_lower:
            continue

        # Only include substantial comments (>50 chars)
        body = comment.get("body", "")
        if len(body.strip()) > 50:
            post.top_comments.append({
                "author": comment["author"],
                "body": body,
                "score": comment["score"],
                "created_utc": comment["created_utc"]
            })

    return len(post.top_comments) > 0


def select_and_fetch_posts(
    posts: list[RedditPost],
    keywords: list[str],
    limit_posts: int,
    comments_per_post: int,
    search_used: bool = False
) -> tuple[list[RedditPost], str]:
    """
    Select posts based on keyword matching and fetch comments.

    Args:
        posts: List of posts from fetch_top_posts
        keywords: Keywords for filtering
        limit_posts: Max posts to process
        comments_per_post: Comments to fetch per post
        search_used: Whether search.json was used (already filtered)

    Returns:
        (selected_posts_with_comments, selection_mode)
    """
    selection_mode = "search" if search_used else "unfiltered"

    # If search was used, posts are already filtered
    if search_used:
        posts = posts[:limit_posts]
    elif keywords:
        # Try to prioritize posts matching keywords
        keyword_lower = [k.lower() for k in keywords]
        prioritized = []
        others = []

        for post in posts:
            title_lower = post.title.lower()
            if any(kw in title_lower for kw in keyword_lower):
                prioritized.append(post)
            else:
                others.append(post)

        # Use filtered if we have enough matches
        if len(prioritized) >= 5:
            posts = prioritized[:limit_posts]
            selection_mode = "filtered"
        else:
            posts = posts[:limit_posts]
    else:
        posts = posts[:limit_posts]

    # Fetch comments for selected posts
    posts_with_comments = []

    for i, post in enumerate(posts, 1):
        print(f"[{i}/{len(posts)}] Fetching comments: {post.title[:60]}...")
        time.sleep(REDDIT_RATE_LIMIT_DELAY)

        if fetch_comments(post, comments_per_post):
            posts_with_comments.append(post)
            print(f"    ✓ {len(post.top_comments)} comments fetched")
        else:
            print(f"    ✗ Failed to fetch comments")

    return posts_with_comments, selection_mode


# =============================================================================
# OPENAI ANALYSIS
# =============================================================================

def analyze_post(
    client: OpenAI,
    ask: str,
    post: RedditPost,
    model: str,
    max_tokens: int,
    temperature: float
) -> Optional[AnalysisResult]:
    """
    Send post + comments to OpenAI for analysis.

    Returns None if API call fails.
    """
    # Cap comment size
    max_comment_chars = 800
    max_total_chars = 6000

    comments_text_parts = []
    total_chars = 0
    for comment in post.top_comments[:10]:
        body = comment['body']
        if len(body) > max_comment_chars:
            body = body[:max_comment_chars] + "..."
        if total_chars + len(body) > max_total_chars:
            break
        comments_text_parts.append(f"Comment by {comment['author']} (score {comment['score']}):\n{body}")
        total_chars += len(body)

    comments_text = "\n\n".join(comments_text_parts)

    prompt = f"""Analyze this Reddit post about the topic: "{ask}"

Post Title: {post.title}
Post Score: {post.score}
Post URL: {post.url}

Top Comments:
{comments_text}

Instructions:
- Answer the user's ask based ONLY on the provided text
- Extract specific items if applicable (books, papers, tools, etc.)
- Tag main themes/topics
- Rate confidence (0.0-1.0) based on how well the text answers the ask
- If insufficient information, state so clearly

Return JSON only:
{{
    "answer": "Your comprehensive answer",
    "items": ["item1", "item2"],
    "tags": ["tag1", "tag2", "tag3"],
    "confidence": 0.85
}}"""

    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": "You are a helpful assistant that analyzes Reddit discussions and returns structured JSON."},
                {"role": "user", "content": prompt}
            ],
            temperature=temperature,
            max_tokens=max_tokens,
            response_format={"type": "json_object"}
        )

        result_json = json.loads(response.choices[0].message.content)

        return AnalysisResult(
            answer=result_json.get("answer", ""),
            items=result_json.get("items", []),
            tags=result_json.get("tags", []),
            confidence=result_json.get("confidence", 0.5)
        )

    except Exception as e:
        print(f"    [OpenAI error: {e}]")
        return None


def generate_draft_summary(results: list[tuple[RedditPost, AnalysisResult]]) -> str:
    """
    Generate a free draft summary by assembling top answers.
    """
    if not results:
        return "No results to summarize."

    # Take top 3 answers by confidence
    top_results = sorted(results, key=lambda x: x[1].confidence, reverse=True)[:3]

    summary_parts = []
    for post, analysis in top_results:
        # First paragraph or first 200 chars
        answer_preview = analysis.answer.split("\n\n")[0][:200]
        summary_parts.append(f"- {answer_preview}")

    return "Key findings:\n" + "\n".join(summary_parts)


def generate_executive_summary(
    client: OpenAI,
    ask: str,
    results: list[tuple[RedditPost, AnalysisResult]],
    model: str,
    max_tokens: int
) -> Optional[str]:
    """
    Generate high-level executive summary via OpenAI.
    """
    # Compile all answers
    all_answers = "\n\n".join([
        f"Post: {post.title}\n{analysis.answer}"
        for post, analysis in results[:10]
    ])

    prompt = f"""Synthesize these Reddit discussions into a coherent executive summary addressing: "{ask}"

Source Material:
{all_answers}

Create a 2-3 paragraph summary that:
- Identifies main viewpoints and consensus
- Highlights key findings or recommendations
- Notes any significant disagreements or caveats

Return the summary only, no preamble."""

    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": "You are a helpful assistant that synthesizes Reddit discussions into coherent summaries."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.3,
            max_tokens=max_tokens
        )

        return response.choices[0].message.content

    except Exception as e:
        print(f"  [Executive summary error: {e}]")
        return None


def consolidate_items(
    client: Optional[OpenAI],
    all_items: list[tuple[str, int]],
    use_llm_merge: bool = False
) -> list[str]:
    """
    Two-stage deduplication:
    1. Local normalization (always)
    2. Optional LLM merge pass for ambiguous clusters
    """
    # Stage 1: Local normalization
    normalized_map = {}

    for item, _ in all_items:
        # Normalize: lowercase, strip articles, extra whitespace
        normalized = item.lower().strip()
        normalized = re.sub(r"^(the|a|an)\s+", "", normalized)
        normalized = re.sub(r"\s+", " ", normalized)

        # Simple exact match deduping
        if normalized not in normalized_map:
            normalized_map[normalized] = item  # Store original casing

    stage1_results = list(normalized_map.values())

    if not use_llm_merge or not client:
        return stage1_results

    # Stage 2: LLM merge for ambiguous items (if many items)
    if len(stage1_results) < 5:
        return stage1_results

    prompt = f"""Merge and canonicalize these items, removing near-duplicates and variants.

Items:
{chr(10).join(f'- {item}' for item in stage1_results)}

Return JSON: {{"merged": ["item1", "item2", ...]}}"""

    try:
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": "You are a helpful assistant that merges and deduplicates lists of items."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.1,
            max_tokens=1000,
            response_format={"type": "json_object"}
        )

        result = json.loads(response.choices[0].message.content)
        return result.get("merged", stage1_results)

    except Exception:
        return stage1_results


# =============================================================================
# MARKDOWN GENERATION
# =============================================================================

def format_timestamp(ts: float) -> str:
    """Convert Unix timestamp to YYYY-MM-DD."""
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def generate_markdown(
    ask: str,
    subreddit: str,
    interpretation: AskInterpretation,
    results: list[tuple[RedditPost, AnalysisResult]],
    selection_mode: str,
    time_filter: str,
    draft_summary: str,
    executive_summary: Optional[str],
    consolidated_items: list[str],
    fallback_used: bool = False,
    source: str = "search",
    search_sort: str = "relevance",
    query_plan: list[str] = None,
    query_passes: list[QueryPass] = None,
    selected_pass: int = 0,
    min_results: int = 10,
    insufficient_results: bool = False,
    debug: bool = False,
    retrieval_mode: str = "public",
    oauth_status: str = "skipped",
    oauth_error: Optional[str] = None,
    limit_posts: int = 20,
    candidate_pool_size: int = 0,
    selected_count: int = 0,
    min_relevance_threshold: float = 0.0,
    relevance_min: float = 0.0,
    relevance_max: float = 0.0,
    relevance_median: float = 0.0,
    selection_policy: str = "rank->topK (threshold optional)"
) -> str:
    """Generate the complete Markdown report."""

    lines = [
        f"# Ask",
        ask,
        "",
        f"# Subreddit",
        subreddit,
        "",
        "# Metadata",
        f"- Time window: {time_filter}",
        f"- Posts fetched: {len(results)}",
        f"- Selection mode: {selection_mode}",
        f"- Fallback to top posts: {'Yes' if fallback_used else 'No'}",
        f"- Analysis mode: {interpretation.analysis_mode}",
        f"- Generated at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- Source: {source}",
        f"- Search sort: {search_sort}",
    ]

    # Query plan and results per pass (formatted properly)
    if query_plan:
        query_plan_str = ', '.join([f'Pass {i+1}: {q[:30]}...' for i, q in enumerate(query_plan)])
        lines.append(f"- Query plan tried: {query_plan_str}")
    if query_passes:
        # Format as separate lines for each pass
        for i, p in enumerate(query_passes):
            lines.append(f"- Results per pass {i+1}: {p.results_count}")
    lines.append(f"- Selected pass: {selected_pass + 1}")
    lines.append(f"- Min results threshold: {min_results}")
    lines.append(f"- Insufficient results: {'Yes' if insufficient_results else 'No'}")
    lines.append(f"- Auto-fallback to top posts: No (policy)")
    lines.append(f"- Retrieval mode: {retrieval_mode}")
    lines.append(f"- OAuth status: {oauth_status}")

    # New selection metadata
    if source == "search":
        lines.append(f"- Requested posts (limit-posts): {limit_posts}")
        lines.append(f"- Candidate pool size: {candidate_pool_size}")
        lines.append(f"- Selected posts: {selected_count}")
        lines.append(f"- Min relevance threshold: {min_relevance_threshold}")
        lines.append(f"- Relevance score range: min={relevance_min:.2f}, max={relevance_max:.2f}, median={relevance_median:.2f}")
        lines.append(f"- Selection policy: {selection_policy}")

    if oauth_error:
        lines.append(f"- OAuth failure reason: {oauth_error}")

    lines.append("")

    # Executive summary (if available)
    if executive_summary:
        lines.extend([
            "# Executive Summary",
            executive_summary,
            "",
        ])

    # Draft summary
    lines.extend([
        "# Summary",
        draft_summary,
        "",
    ])

    # Individual post results
    lines.append("# Extracted Results")

    for idx, (post, analysis) in enumerate(results, 1):
        lines.extend([
            f"",
            f"## Post {idx}: {post.title}",
            f"- URL: {post.url}",
            f"- Author: {post.author}",
            f"- Score: {post.score}",
            f"- Date: {format_timestamp(post.created_utc)}",
            f"- Confidence: {analysis.confidence:.2f}",
            f"",
            f"### Answer",
            analysis.answer,
            "",
        ])

        if analysis.items:
            lines.extend([
                "### Items",
                "\n".join(f"- {item}" for item in analysis.items),
                "",
            ])

        if analysis.tags:
            tag_str = ", ".join(f"`{tag}`" for tag in analysis.tags)
            lines.extend([
                "### Tags",
                tag_str,
                "",
            ])

        lines.append("---")

    # Consolidated list
    if consolidated_items:
        lines.extend([
            "",
            "# Consolidated List",
            "\n".join(f"- {item}" for item in consolidated_items),
            "",
        ])

    # Notes section
    lines.extend([
        "# Notes",
        f"- Analysis based on top {len(results)} posts matching criteria",
        f"- Mode: {interpretation.analysis_mode}",
    ])

    low_confidence = [r for r in results if r[1].confidence < 0.5]
    if low_confidence:
        lines.append(f"- {len(low_confidence)} posts with low confidence (<0.5)")

    lines.append("- Generated using Reddit Harvest CLI")

    # Debug: show selected posts with relevance scores
    if debug and source == "search":
        lines.extend([
            "",
            "## Debug: Selected Posts with Relevance Scores",
            "",
            "| # | Relevance | Title |",
            "|---|-----------|-------|",
        ])
        for idx, (post, _) in enumerate(results, 1):
            title_short = post.title[:50] + "..." if len(post.title) > 50 else post.title
            lines.append(f"| {idx} | {post.relevance_score:.2f} | {title_short} |")
        lines.append("")

    return "\n".join(lines)


def write_report(
    markdown: str,
    subreddit: str,
    time_filter: str,
    search_intent: str,
    output_dir: Path,
    raw_data: Optional[dict] = None
) -> Path:
    """
    Write Markdown report and optionally raw JSON data.

    Returns path to Markdown file.
    """
    output_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    slug = slugify(search_intent)
    base_filename = f"{subreddit}_{time_filter}_{slug}_{timestamp}"

    # Write Markdown
    md_path = output_dir / f"{base_filename}.md"
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(markdown)

    # Write raw JSON
    if raw_data:
        json_path = output_dir / f"{base_filename}_raw.json"
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(raw_data, f, indent=2, ensure_ascii=False)
        print(f"  Raw data saved: {json_path}")

    return md_path


# =============================================================================
# MAIN FLOW
# =============================================================================

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Convert Reddit discussions into Markdown reports",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python reddit_harvest.py "List books mentioned about the French Revolution"
  python reddit_harvest.py "Summarize debates on color revolutions" --subreddit AskHistorians --limit-posts 5
  python reddit_harvest.py "Extract note-taking tools" --time month --executive-summary
        """
    )

    parser.add_argument(
        "ask",
        help="Natural language question or request"
    )

    parser.add_argument(
        "--subreddit",
        help="Subreddit name (will prompt if not provided)"
    )

    parser.add_argument(
        "--reddit-auth",
        choices=["auto", "oauth", "public"],
        default="auto",
        help="Reddit authentication mode: auto (try OAuth, fall back to public), oauth (OAuth only), public (public only) (default: auto)"
    )

    parser.add_argument(
        "--source",
        choices=["search", "top"],
        default="search",
        help="Fetch method: search (broadening ladder) or top (top posts only) (default: search)"
    )

    parser.add_argument(
        "--time",
        choices=["day", "week", "month", "year", "all"],
        default="year",
        help="Time window for top posts (default: year)"
    )

    parser.add_argument(
        "--limit-posts",
        type=int,
        default=20,
        help="Number of posts to fetch (default: 20)"
    )

    parser.add_argument(
        "--comments",
        type=int,
        default=3,
        help="Top-level comments per post (default: 3)"
    )

    parser.add_argument(
        "--min-results",
        type=int,
        default=10,
        help="Minimum results threshold for broadening ladder (default: 10)"
    )

    parser.add_argument(
        "--max-search-pages",
        type=int,
        default=5,
        help="Max search pages per query pass (default: 5)"
    )

    parser.add_argument(
        "--search-sort",
        choices=["relevance", "new", "top"],
        default=None,
        help="Search sort order (default: auto-detect from query)"
    )

    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug output for relevance scoring"
    )

    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Output directory (default: {DEFAULT_OUTPUT_DIR})"
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Skip OpenAI calls, generate Markdown skeleton"
    )

    parser.add_argument(
        "--no-comments",
        action="store_true",
        help="Skip fetching comments (faster, less detailed)"
    )

    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"OpenAI model (default: {DEFAULT_MODEL})"
    )

    parser.add_argument(
        "--max-output-tokens",
        type=int,
        default=DEFAULT_MAX_TOKENS,
        help=f"Max tokens per OpenAI response (default: {DEFAULT_MAX_TOKENS})"
    )

    parser.add_argument(
        "--temperature",
        type=float,
        default=DEFAULT_TEMPERATURE,
        help=f"OpenAI temperature (default: {DEFAULT_TEMPERATURE})"
    )

    parser.add_argument(
        "--executive-summary",
        action="store_true",
        help="Generate executive summary via extra OpenAI call"
    )

    parser.add_argument(
        "--llm-dedup",
        action="store_true",
        help="Use LLM for advanced item deduplication"
    )

    parser.add_argument(
        "--min-relevance",
        type=float,
        default=0.0,
        help="Minimum relevance score threshold (default: 0.0, no filtering)"
    )

    parser.add_argument(
        "--min-relevant-posts",
        type=int,
        default=None,
        help="Minimum posts after relevance filtering for insufficient results flag (default: same as --limit-posts)"
    )

    return parser.parse_args()


def main() -> int:
    args = parse_args()

    # Check OpenAI API key (unless dry-run)
    if not args.dry_run:
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            print("ERROR: OPENAI_API_KEY environment variable not set")
            print("Set it with: export OPENAI_API_KEY=your-key-here")
            return 1

    # Get subreddit interactively if not provided
    subreddit = args.subreddit
    if not subreddit:
        subreddit = input("Which subreddit should I use? (e.g. AskHistorians): ").strip()

    subreddit = normalize_subreddit(subreddit)

    # Initialize OAuth client based on --reddit-auth flag
    oauth_client = None
    retrieval_mode = "public"
    oauth_status = "skipped"
    oauth_error = None

    if args.reddit_auth in ("auto", "oauth"):
        oauth_client = RedditOAuthClient()
        if oauth_client.is_available():
            if args.reddit_auth == "oauth":
                oauth_status = "required"
            else:
                oauth_status = "attempted"
        elif args.reddit_auth == "oauth":
            print("ERROR: --reddit-auth=oauth but REDDIT_CLIENT_ID or REDDIT_CLIENT_SECRET not set")
            return 1

    # Interpret the ask
    interpretation = interpret_ask(args.ask)
    print(f"Analysis mode: {interpretation.analysis_mode}")
    print(f"Search intent: {interpretation.search_intent}")
    if interpretation.extracted_keywords:
        print(f"Keywords: {', '.join(interpretation.extracted_keywords)}")

    # Fetch posts based on source
    if args.source == "top":
        # User explicitly requested top posts
        posts = fetch_top_posts_only(subreddit, args.time, args.limit_posts)
        query_passes = [QueryPass(query="top posts", results_count=len(posts))]
        selected_pass = 0
        insufficient_results = len(posts) < args.min_results
    else:
        # Search-first with broadening ladder
        posts, query_passes, selected_pass, insufficient_results, oauth_used, oauth_error = fetch_posts_with_broadening_ladder(
            subreddit,
            interpretation.query_plan,
            args.time,
            args.search_sort or interpretation.search_sort,
            args.min_results,
            args.max_search_pages,
            oauth_client
        )

        # Track OAuth status
        if oauth_used:
            retrieval_mode = "oauth"
            oauth_status = "success"
        elif oauth_client and oauth_client.is_available():
            retrieval_mode = "public"
            oauth_status = f"failed: {oauth_error}" if oauth_error else "fallback"
        else:
            retrieval_mode = "public"
            oauth_status = "unavailable"

    if not posts:
        print("ERROR: No posts fetched")
        return 1

    # Selection variables for metadata
    candidate_pool_size = len(posts)
    selected_count = 0
    min_relevance_threshold = args.min_relevance
    relevance_min, relevance_max, relevance_median = 0.0, 0.0, 0.0
    selection_policy = "rank->topK (threshold optional)"

    # Relevance-based selection: rank then take top K
    if args.source == "search":
        # Calculate relevance scores for ALL candidates
        query_terms = interpretation.extracted_keywords
        for post in posts:
            post.relevance_score = calculate_relevance_score(post, query_terms)

        # Get stats before filtering
        relevance_min, relevance_max, relevance_median = calculate_score_stats(posts)

        # Sort by relevance (descending) with tie-breakers
        posts.sort(key=lambda p: (
            -p.relevance_score,
            -p.score,  # Use post score as tie-breaker
            -p.created_utc  # Use recency as final tie-breaker
        ))

        if args.debug:
            print(f"\n[DEBUG] Top {min(10, len(posts))} posts by relevance:")
            for i, post in enumerate(posts[:10], 1):
                print(f"  {i}. [{post.relevance_score:.2f}] {post.title[:60]}...")

        # Step 1: Take top K candidates
        top_k = posts[:args.limit_posts]

        # Step 2: Apply optional relevance threshold
        if args.min_relevance > 0.0:
            before_threshold = len(top_k)
            posts = [p for p in top_k if p.relevance_score >= args.min_relevance]
            after_threshold = len(posts)

            if args.debug:
                print(f"\n[DEBUG] Relevance threshold ({args.min_relevance}): {after_threshold}/{before_threshold} posts passed")
        else:
            posts = top_k

        selected_count = len(posts)

        # Step 3: Check for insufficient results
        min_relevant_posts = args.min_relevant_posts if args.min_relevant_posts is not None else args.limit_posts

        # Only flag insufficient if threshold is enabled and we have fewer than min_relevant_posts
        if args.min_relevance > 0.0 and selected_count < min_relevant_posts:
            insufficient_results = True
            print(f"  [Insufficient results: {selected_count} < {min_relevant_posts} after relevance filtering]")
            if args.debug:
                print(f"  [Still processing {selected_count} posts]")
        else:
            insufficient_results = False

        if args.debug:
            print(f"\n[DEBUG] Selection summary:")
            print(f"  Candidate pool: {candidate_pool_size}")
            print(f"  Requested (K): {args.limit_posts}")
            print(f"  Selected: {selected_count}")
            print(f"  Min relevance threshold: {args.min_relevance}")
            print(f"  Score range: min={relevance_min:.2f}, max={relevance_max:.2f}, median={relevance_median:.2f}")
            print(f"  Selection policy: {selection_policy}")

            # Show selected posts with scores in debug mode
            print(f"\n[DEBUG] Selected posts with scores:")
            for i, post in enumerate(posts, 1):
                print(f"  {i}. [{post.relevance_score:.2f}] {post.title[:60]}...")

        # Warning if very few posts
        if selected_count < 3:
            print(f"  [WARNING: Only {selected_count} posts selected]")
    else:
        # For --source top, no relevance filtering
        posts = posts[:args.limit_posts]
        selected_count = len(posts)
        selection_policy = "no relevance filtering (top source)"

    # Select posts and fetch comments
    print("\nFetching comments...")
    if args.no_comments:
        # Skip comment fetching
        posts_with_comments = posts[:args.limit_posts]
        selection_mode = "search" if args.source == "search" else "top (no comments)"
    else:
        # Fetch comments for all posts (already filtered and sorted)
        posts_with_comments = []
        for i, post in enumerate(posts[:args.limit_posts], 1):
            print(f"[{i}/{len(posts[:args.limit_posts])}] Fetching comments: {post.title[:60]}...")
            time.sleep(REDDIT_RATE_LIMIT_DELAY)

            if fetch_comments(post, args.comments):
                posts_with_comments.append(post)
                print(f"    ✓ {len(post.top_comments)} comments fetched")
            else:
                print(f"    ✗ Failed to fetch comments")

        selection_mode = "search" if args.source == "search" else "top"

    if not posts_with_comments:
        print("ERROR: No posts with comments found")
        return 1

    print(f"\nSelected {len(posts_with_comments)} posts for analysis")

    # Analyze posts
    results = []
    raw_data = {
        "ask": args.ask,
        "subreddit": subreddit,
        "source": args.source,
        "search_sort": args.search_sort or interpretation.search_sort,
        "query_plan": interpretation.query_plan,
        "query_passes": [{"query": p.query, "count": p.results_count} for p in query_passes],
        "selected_pass": selected_pass,
        "min_results": args.min_results,
        "insufficient_results": insufficient_results,
        "interpretation": {
            "search_intent": interpretation.search_intent,
            "query_plan": interpretation.query_plan,
            "extracted_keywords": interpretation.extracted_keywords,
            "analysis_mode": interpretation.analysis_mode
        },
        "posts": []
    }

    if not args.dry_run:
        client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])

        print("\nAnalyzing posts with OpenAI...")
        for idx, post in enumerate(posts_with_comments, 1):
            print(f"[{idx}/{len(posts_with_comments)}] Analyzing: {post.title[:50]}...")

            analysis = analyze_post(
                client,
                args.ask,
                post,
                args.model,
                args.max_output_tokens,
                args.temperature
            )

            if analysis:
                results.append((post, analysis))
                print(f"    ✓ Confidence: {analysis.confidence:.2f}")
            else:
                print(f"    ✗ Analysis failed")

            # Throttle
            time.sleep(OPENAI_THROTTLE_DELAY)

    else:
        # Dry-run: create dummy analyses
        print("\n[DRY-RUN] Skipping OpenAI analysis...")
        for post in posts_with_comments:
            results.append((post, AnalysisResult(
                answer="[DRY-RUN - No analysis performed]",
                items=[],
                tags=[],
                confidence=0.0
            )))

    if not results:
        print("ERROR: No successful analyses")
        return 1

    # Generate summaries
    print("\nGenerating summaries...")
    draft_summary = generate_draft_summary(results)

    executive_summary = None
    if args.executive_summary and not args.dry_run:
        print("Generating executive summary...")
        executive_summary = generate_executive_summary(
            client if not args.dry_run else None,
            args.ask,
            results,
            args.model,
            args.max_output_tokens
        )

    # Consolidate items
    all_items = []
    for _, analysis in results:
        for item in analysis.items:
            all_items.append((item, 1))

    consolidated = consolidate_items(
        client if not args.dry_run else None,
        all_items,
        use_llm_merge=args.llm_dedup and not args.dry_run
    )

    # Generate Markdown
    print("Generating Markdown report...")
    markdown = generate_markdown(
        args.ask,
        subreddit,
        interpretation,
        results,
        selection_mode,
        args.time,
        draft_summary,
        executive_summary,
        consolidated,
        False,  # fallback_used (deprecated, always False now)
        args.source,
        args.search_sort or interpretation.search_sort,
        interpretation.query_plan,
        query_passes,
        selected_pass,
        args.min_results,
        insufficient_results,
        args.debug,
        retrieval_mode,
        oauth_status,
        oauth_error,
        limit_posts=args.limit_posts,
        candidate_pool_size=candidate_pool_size,
        selected_count=selected_count,
        min_relevance_threshold=min_relevance_threshold,
        relevance_min=relevance_min,
        relevance_max=relevance_max,
        relevance_median=relevance_median,
        selection_policy=selection_policy
    )

    # Collect raw data
    for post, analysis in results:
        raw_data["posts"].append({
            "title": post.title,
            "author": post.author,
            "score": post.score,
            "url": post.url,
            "created_utc": post.created_utc,
            "comments_count": len(post.top_comments),
            "analysis": {
                "answer": analysis.answer,
                "items": analysis.items,
                "tags": analysis.tags,
                "confidence": analysis.confidence
            }
        })

    # Write report
    md_path = write_report(
        markdown,
        subreddit,
        args.time,
        interpretation.search_intent,
        args.output_dir,
        raw_data
    )

    print(f"\n✓ Report saved: {md_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
