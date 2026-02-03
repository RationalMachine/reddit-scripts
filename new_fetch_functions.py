
def calculate_relevance_score(post: RedditPost, query_terms: list[str]) -> float:
    """
    Calculate relevance score for a post based on title and selftext.

    Simple term-frequency based scoring (no LLM).
    """
    title_lower = post.title.lower()
    selftext_lower = post.selftext.lower()
    combined_text = f"{title_lower} {selftext_lower}"

    score = 0.0
    query_terms_lower = [q.lower() for q in query_terms]

    # Exact phrase matches (multi-word terms) get bonus
    for term in query_terms_lower:
        if " " in term:  # Multi-word phrase
            if term in title_lower:
                score += 3.0
            if term in selftext_lower:
                score += 1.5
        else:  # Single word
            # Count occurrences
            title_count = title_lower.count(term)
            text_count = selftext_lower.count(term)
            score += title_count * 1.0
            score += text_count * 0.3

    # Boost score if query terms appear in title (especially at start)
    first_words = title_lower.split()[:5]
    for term in query_terms_lower:
        if term in first_words:
            score += 2.0

    return score


def fetch_search_results(
    subreddit: str,
    query: str,
    time_filter: str,
    search_sort: str,
    max_pages: int,
    limit_per_page: int = 100
) -> tuple[list[RedditPost], int]:
    """
    Fetch search results with pagination using `after` token.

    Returns:
        (posts, total_results_count)
    """
    posts = []
    after = None
    total_count = 0

    query_encoded = urllib.parse.quote(query)

    for page in range(max_pages):
        # Build URL with pagination
        url = (
            f"{REddit_BASE_URL}/r/{subreddit}/search.json"
            f"?q={query_encoded}"
            f"&restrict_sr=1"
            f"&sort={search_sort}"
            f"&t={time_filter}"
            f"&limit={limit_per_page}"
        )
        if after:
            url += f"&after={after}"

        if page == 0:
            print(f"  [Pass {page + 1}] Searching: {query}")
        else:
            print(f"  [Pass {page + 1}] Fetching page {page + 1}...")

        data = fetch_with_retry(url)
        if not data or "data" not in data:
            print(f"    [Failed to fetch search results]")
            break

        # Extract posts
        children = data["data"].get("children", [])
        if not children:
            print(f"    [No more results]")
            break

        page_count = 0
        for child in children:
            if child.get("kind") == "t3":  # t3 = post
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
                page_count += 1

        total_count += page_count
        print(f"    Fetched {page_count} posts (total: {total_count})")

        # Check if there's a next page
        after = data["data"].get("after")
        if not after:
            print(f"    [Reached end of results]")
            break

        # Rate limit between pages
        time.sleep(REDDIT_RATE_LIMIT_DELAY)

    return posts, total_count


def fetch_top_posts_only(
    subreddit: str,
    time_filter: str,
    limit: int
) -> list[RedditPost]:
    """
    Fetch posts from top endpoint (only when --source top).

    NO auto-fallback - only used if user explicitly requests.
    """
    url = f"{REddit_BASE_URL}/r/{subreddit}/top.json?t={time_filter}&limit={limit}"
    print(f"Fetching posts from: r/{subreddit} (top posts)")

    data = fetch_with_retry(url)
    if not data or "data" not in data:
        print("Failed to fetch posts")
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


def fetch_posts_with_broadening_ladder(
    subreddit: str,
    query_plan: list[str],
    time_filter: str,
    search_sort: str,
    min_results: int,
    max_search_pages: int,
    debug: bool = False
) -> tuple[list[RedditPost], list[QueryPass], int, bool]:
    """
    Fetch posts using broadening ladder strategy.

    Tries each query in plan until min_results met or plan exhausted.
    NO auto-fallback to top posts.

    Returns:
        (posts, query_passes, selected_pass_index, insufficient_results)
    """
    all_posts = {}  # Deduplicate by URL
    query_passes = []
    selected_pass = -1
    insufficient_results = True

    for pass_idx, query in enumerate(query_plan):
        posts, count = fetch_search_results(
            subreddit,
            query,
            time_filter,
            search_sort,
            max_search_pages
        )

        query_passes.append(QueryPass(query=query, results_count=count))

        # Add to pool (deduplicate by URL)
        for post in posts:
            if post.url not in all_posts:
                all_posts[post.url] = post

        # Check if we have enough
        if len(all_posts) >= min_results:
            selected_pass = pass_idx
            insufficient_results = False
            print(f"  [Met minimum results threshold: {len(all_posts)} >= {min_results}]")
            break
        else:
            print(f"  [Pass {pass_idx + 1} insufficient: {len(all_posts)} < {min_results}, trying broader query...]")

    # If we went through all passes and still don't have enough, that's ok
    # We'll work with what we found
    if insufficient_results:
        print(f"  [All passes completed. Found {len(all_posts)} results (below threshold of {min_results})]")
        selected_pass = len(query_passes) - 1 if query_passes else 0

    return list(all_posts.values()), query_passes, selected_pass, insufficient_results
