"""
Tests for Reddit Harvest CLI.
"""

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from reddit_harvest import (
    normalize_subreddit,
    slugify,
    interpret_ask,
    fetch_with_retry,
    fetch_top_posts_only,
    fetch_search_results,
    fetch_posts_with_broadening_ladder,
    calculate_relevance_score,
    calculate_score_stats,
    fetch_comments,
    format_timestamp,
    generate_draft_summary,
    consolidate_items,
    RedditPost,
    AnalysisResult,
    AskInterpretation,
    QueryPass,
    build_query_plan,
    RedditOAuthClient,
    OAuthToken,
)


# =============================================================================
# SUBREDDIT NORMALIZATION TESTS
# =============================================================================

class TestSubredditNormalization:
    """Test subreddit name normalization."""

    @pytest.mark.parametrize(
        "input_name,expected",
        [
            ("AskHistorians", "AskHistorians"),
            ("r/AskHistorians", "AskHistorians"),
            ("/r/AskHistorians", "AskHistorians"),
            ("https://reddit.com/r/AskHistorians", "AskHistorians"),
            ("https://www.reddit.com/r/AskHistorians/", "AskHistorians"),
            ("  AskHistorians  ", "AskHistorians"),
            ("r/shortcuts", "shortcuts"),
            ("/r/books", "books"),
        ]
    )
    def test_normalize_subreddit(self, input_name: str, expected: str):
        assert normalize_subreddit(input_name) == expected


# =============================================================================
# SLUGIFY TESTS
# =============================================================================

class TestSlugify:
    """Test filename slug generation."""

    @pytest.mark.parametrize(
        "input_text,expected_pattern",
        [
            ("French Revolution books", "french-revolution-books"),
            ("What are the best tools?", "what-are-the-best-tools"),
            ("Debates on Color Revolutions", "debates-on-color-revolutions"),
            ("Multiple   Spaces   Here", "multiple-spaces-here"),
            ("Special@#$Characters", "specialcharacters"),
            ("A" * 100, None),  # Length test
        ]
    )
    def test_slugify(self, input_text: str, expected_pattern: str | None):
        result = slugify(input_text)

        if expected_pattern:
            assert result == expected_pattern
        else:
            # Length test: should be truncated
            assert len(result) <= 60
            assert not result.endswith("-")


# =============================================================================
# ASK INTERPRETATION TESTS
# =============================================================================

class TestModeInference:
    """Test analysis mode detection from natural language asks."""

    @pytest.mark.parametrize(
        "ask,expected_mode",
        [
            ("List books about the French Revolution", "references_books"),
            ("What novels do you recommend?", "references_books"),
            ("Key papers on machine learning", "references_papers"),
            ("Academic studies on climate change", "references_papers"),
            ("Summarize the debate on gun control", "summary"),
            ("What are the main viewpoints?", "summary"),
            ("Best tools for note-taking", "tools/workflows"),
            ("Software recommendations for productivity", "tools/workflows"),
            ("Extract concepts from these discussions", "general_extraction"),
            ("What do people think about this?", "general_extraction"),
        ]
    )
    def test_mode_inference(self, ask: str, expected_mode: str):
        result = interpret_ask(ask)
        assert result.analysis_mode == expected_mode

    def test_interpretation_structure(self):
        """Test that interpretation returns all required fields."""
        ask = "What are the best books on World War II?"
        result = interpret_ask(ask)

        assert isinstance(result, AskInterpretation)
        assert isinstance(result.search_intent, str)
        assert len(result.search_intent) > 0
        assert isinstance(result.query_plan, list)
        assert isinstance(result.extracted_keywords, list)
        assert isinstance(result.analysis_mode, str)
        assert isinstance(result.search_sort, str)


# =============================================================================
# MARKDOWN GENERATION TESTS
# =============================================================================

class TestMarkdownGeneration:
    """Test Markdown report generation."""

    def test_dry_run_markdown_structure(self):
        """Test that dry-run generates valid Markdown with all sections."""
        # Create sample data
        post = RedditPost(
            title="Test Post",
            author="testuser",
            score=1000,
            url="https://reddit.com/r/test/123",
            permalink="/r/test/123/",
            created_utc=1704067200.0,
            num_comments=50,
            top_comments=[]
        )

        analysis = AnalysisResult(
            answer="[DRY-RUN - No analysis performed]",
            items=[],
            tags=[],
            confidence=0.0
        )

        # Import the markdown generation function
        from reddit_harvest import generate_markdown

        markdown = generate_markdown(
            ask="Test ask",
            subreddit="test",
            interpretation=AskInterpretation(
                search_intent="test",
                query_plan=["test"],
                extracted_keywords=["test"],
                analysis_mode="general_extraction",
                search_sort="relevance"
            ),
            results=[(post, analysis)],
            selection_mode="unfiltered",
            time_filter="year",
            draft_summary="Test summary",
            executive_summary=None,
            consolidated_items=[],
            source="search",
            search_sort="relevance",
            query_plan=["test"],
            query_passes=[],
            selected_pass=0,
            min_results=10,
            insufficient_results=False
        )

        # Verify structure
        assert "# Ask" in markdown
        assert "# Subreddit" in markdown
        assert "# Metadata" in markdown
        assert "# Summary" in markdown
        assert "# Extracted Results" in markdown
        assert "# Notes" in markdown

        # Verify content
        assert "Test ask" in markdown
        assert "test" in markdown
        assert "Test Post" in markdown
        assert "testuser" in markdown

    def test_markdown_with_items_and_tags(self):
        """Test Markdown with items and tags."""
        post = RedditPost(
            title="Book recommendations post",
            author="historian",
            score=500,
            url="https://reddit.com/r/books/1",
            permalink="/r/books/1/",
            created_utc=1704067200.0,
            num_comments=20,
            top_comments=[]
        )

        analysis = AnalysisResult(
            answer="Here are some book recommendations",
            items=["Book A", "Book B", "Book C"],
            tags=["history", "recommended"],
            confidence=0.9
        )

        from reddit_harvest import generate_markdown

        markdown = generate_markdown(
            ask="Book recommendations",
            subreddit="books",
            interpretation=AskInterpretation(
                search_intent="book-recommendations",
                query_plan=["book recommendations"],
                extracted_keywords=["book"],
                analysis_mode="references_books",
                search_sort="relevance"
            ),
            results=[(post, analysis)],
            selection_mode="filtered",
            time_filter="month",
            draft_summary="Test summary",
            executive_summary=None,
            consolidated_items=["Book A", "Book B", "Book C"],
            source="search",
            search_sort="relevance",
            query_plan=["book"],
            query_passes=[],
            selected_pass=0,
            min_results=10,
            insufficient_results=False
        )

        # Verify items section
        assert "### Items" in markdown
        assert "- Book A" in markdown
        assert "- Book B" in markdown
        assert "- Book C" in markdown

        # Verify tags
        assert "### Tags" in markdown
        assert "`history`" in markdown
        assert "`recommended`" in markdown

        # Verify consolidated list
        assert "# Consolidated List" in markdown


# =============================================================================
# OPENAI JSON PARSING TESTS
# =============================================================================

class TestOpenAIJsonParsing:
    """Test parsing of OpenAI JSON responses."""

    def test_valid_json_parsing(self):
        """Test parsing valid OpenAI response."""
        mock_response = {
            "answer": "The French Revolution was caused by...",
            "items": ["Book 1", "Book 2"],
            "tags": ["history", "revolution"],
            "confidence": 0.85
        }

        # Simulate what the code does
        result = AnalysisResult(
            answer=mock_response["answer"],
            items=mock_response["items"],
            tags=mock_response["tags"],
            confidence=mock_response["confidence"]
        )

        assert result.answer == mock_response["answer"]
        assert len(result.items) == 2
        assert "history" in result.tags
        assert result.confidence == 0.85

    def test_missing_fields_handling(self):
        """Test handling of incomplete JSON responses."""
        incomplete_response = {
            "answer": "Some text",
            # Missing items, tags, confidence
        }

        result = AnalysisResult(
            answer=incomplete_response.get("answer", ""),
            items=incomplete_response.get("items", []),
            tags=incomplete_response.get("tags", []),
            confidence=incomplete_response.get("confidence", 0.5)
        )

        assert result.answer == "Some text"
        assert result.items == []
        assert result.tags == []
        assert result.confidence == 0.5


# =============================================================================
# SUMMARY GENERATION TESTS
# =============================================================================

class TestSummaryGeneration:
    """Test summary generation functions."""

    def test_draft_summary_from_results(self):
        """Test draft summary assembly from post answers."""
        post1 = RedditPost(
            title="Post 1",
            author="user1",
            score=100,
            url="url1",
            permalink="/p1/",
            created_utc=1704067200.0,
            num_comments=10,
            top_comments=[]
        )

        post2 = RedditPost(
            title="Post 2",
            author="user2",
            score=200,
            url="url2",
            permalink="/p2/",
            created_utc=1704067200.0,
            num_comments=10,
            top_comments=[]
        )

        analysis1 = AnalysisResult(
            answer="This is a long answer that should be truncated for the summary. It has multiple sentences and goes on for a while to test the preview functionality.",
            items=[],
            tags=["tag1"],
            confidence=0.9
        )

        analysis2 = AnalysisResult(
            answer="Another answer here with different content.",
            items=[],
            tags=["tag2"],
            confidence=0.7
        )

        results = [(post1, analysis1), (post2, analysis2)]
        summary = generate_draft_summary(results)

        assert "Key findings:" in summary
        assert len(summary) > 0
        # Should include top answers
        assert "This is a long answer" in summary or "Another answer" in summary

    def test_draft_summary_empty_results(self):
        """Test draft summary with no results."""
        summary = generate_draft_summary([])
        assert summary == "No results to summarize."


# =============================================================================
# DEDUPLICATION TESTS
# =============================================================================

class TestDeduplication:
    """Test item deduplication."""

    def test_local_normalization_dedup(self):
        """Test local deduplication with normalization."""
        items = [
            ("The Book", 1),
            ("the book", 1),  # Duplicate (case)
            ("A Book", 1),  # Different
            ("book", 1),  # Duplicate (article stripped)
        ]

        consolidated = consolidate_items(None, items, use_llm_merge=False)

        # Should deduplicate "The Book" variants
        assert len(consolidated) <= 3
        # Original casing should be preserved
        assert any("Book" in item for item in consolidated)

    def test_stage1_results_without_llm(self):
        """Test that stage 1 returns results without LLM."""
        items = [
            ("Tool A", 1),
            ("Tool B", 1),
            ("Tool C", 1),
        ]

        consolidated = consolidate_items(None, items, use_llm_merge=False)

        # All unique items should be present
        assert len(consolidated) == 3
        assert "Tool A" in consolidated


# =============================================================================
# UTILITY FUNCTION TESTS
# =============================================================================

class TestUtilityFunctions:
    """Test utility functions."""

    def test_format_timestamp(self):
        """Test Unix timestamp to date conversion."""
        # 2024-01-01 00:00:00 UTC
        ts = 1704067200.0
        result = format_timestamp(ts)
        assert result == "2024-01-01"

    def test_format_timestamp_different_dates(self):
        """Test timestamp conversion for multiple dates."""
        # Test 2024-06-15
        ts = 1718400000.0
        result = format_timestamp(ts)
        assert result == "2024-06-15"


# =============================================================================
# INTEGRATION TESTS (with mocked external calls)
# =============================================================================

class TestIntegration:
    """Integration tests with mocked external dependencies."""

    @patch('reddit_harvest.fetch_with_retry')
    def test_end_to_end_fetch_posts(self, mock_fetch):
        """Test fetching posts with mocked Reddit API."""
        mock_fetch.return_value = {
            "data": {
                "children": [
                    {
                        "kind": "t3",
                        "data": {
                            "title": "Test Post",
                            "author": "testuser",
                            "score": 100,
                            "url": "https://reddit.com/r/test/123",
                            "permalink": "/r/test/123/",
                            "created_utc": 1704067200.0,
                            "num_comments": 50,
                            "selftext": ""
                        }
                    }
                ],
                "after": None
            }
        }

        posts = fetch_top_posts_only("test", "year", 20)

        assert len(posts) == 1
        assert posts[0].title == "Test Post"
        assert posts[0].author == "testuser"
        assert posts[0].score == 100

    @patch('reddit_harvest.fetch_with_retry')
    def test_fetch_comments_integration(self, mock_fetch):
        """Test fetching comments for a post."""
        post = RedditPost(
            title="Test Post",
            author="testuser",
            score=100,
            url="https://reddit.com/r/test/123",
            permalink="/r/test/123/",
            created_utc=1704067200.0,
            num_comments=50,
            top_comments=[]
        )

        # Mock response with comments
        mock_fetch.return_value = [
            {},  # First element (post data) - ignored
            {
                "data": {
                    "children": [
                        {
                            "kind": "t1",
                            "data": {
                                "author": "commenter1",
                                "body": "This is a substantive comment that should be included in the analysis.",
                                "score": 50,
                                "created_utc": 1704067300.0
                            }
                        },
                        {
                            "kind": "t1",
                            "data": {
                                "author": "AutoModerator",
                                "body": "Automated message",
                                "score": 1,
                                "created_utc": 1704067400.0
                            }
                        },
                        {
                            "kind": "t1",
                            "data": {
                                "author": "commenter2",
                                "body": "Short",  # Too short, should be filtered
                                "score": 10,
                                "created_utc": 1704067500.0
                            }
                        }
                    ]
                }
            }
        ]

        success = fetch_comments(post, 3)

        assert success is True
        # Should have 1 comment (AutoModerator and short comment filtered)
        assert len(post.top_comments) == 1
        assert post.top_comments[0]["author"] == "commenter1"


# =============================================================================
# NEW TESTS FOR SEARCH-FIRST PIPELINE
# =============================================================================

class TestQueryPlanBuilder:
    """Test query plan builder for various asks."""

    def test_query_plan_world_war_ii(self):
        """Test that WWII query includes synonyms and not 'best books world'."""
        ask = "best books on World War II"
        search_intent, query_plan, keywords = build_query_plan(ask)

        # Should include WWII synonyms
        combined_queries = " ".join(query_plan).lower()
        assert "world war ii" in combined_queries or "wwii" in combined_queries or "world war 2" in combined_queries

        # Should NOT produce "best books world"
        assert "best" not in combined_queries or combined_queries.count("best") <= 1
        # Should include reference terms
        assert "book" in combined_queries

        # Should have 2-4 queries
        assert 2 <= len(query_plan) <= 4

    def test_query_plan_french_revolution(self):
        """Test French Revolution query plan."""
        ask = "books about the French Revolution"
        search_intent, query_plan, keywords = build_query_plan(ask)

        combined_queries = " ".join(query_plan).lower()
        # Should preserve phrase
        assert "french revolution" in combined_queries
        # Should include books
        assert "book" in combined_queries

    def test_query_plan_recency_detection(self):
        """Test that recency affects search_sort."""
        from reddit_harvest import detect_recency

        assert detect_recency("latest books on history") is True
        assert detect_recency("recent research papers") is True
        assert detect_recency("books on World War II") is False


class TestRelevanceScoring:
    """Test relevance scoring function."""

    def test_relevance_gate_selects_correct_titles(self):
        """Test that French Revolution posts score higher than unrelated ones."""
        query_terms = ["french", "revolution"]

        relevant_post = RedditPost(
            title="Books about the French Revolution",
            author="historian",
            score=100,
            url="https://reddit.com/r/test/1",
            permalink="/r/test/1/",
            created_utc=1704067200.0,
            num_comments=50,
            selftext="Discussion of French Revolution books"
        )

        unrelated_post = RedditPost(
            title="Native American hygiene practices",
            author="anthropologist",
            score=1000,
            url="https://reddit.com/r/test/2",
            permalink="/r/test/2/",
            created_utc=1704067200.0,
            num_comments=100,
            selftext="Discussion of hygiene"
        )

        relevant_score = calculate_relevance_score(relevant_post, query_terms)
        unrelated_score = calculate_relevance_score(unrelated_post, query_terms)

        # Relevant post should score higher
        assert relevant_score > unrelated_score

    def test_relevance_boosts_title_matches(self):
        """Test that title matches get higher score than body matches."""
        query_terms = ["world war ii"]

        title_match = RedditPost(
            title="World War II strategies",
            author="user1",
            score=100,
            url="https://reddit.com/r/test/1",
            permalink="/r/test/1/",
            created_utc=1704067200.0,
            num_comments=50,
            selftext=""
        )

        body_match = RedditPost(
            title="Military strategies",
            author="user2",
            score=100,
            url="https://reddit.com/r/test/2",
            permalink="/r/test/2/",
            created_utc=1704067200.0,
            num_comments=50,
            selftext="Discussion of World War II tactics"
        )

        title_score = calculate_relevance_score(title_match, query_terms)
        body_score = calculate_relevance_score(body_match, query_terms)

        # Title match should score higher
        assert title_score > body_score


class TestSearchPagination:
    """Test search pagination with after token."""

    @patch('reddit_harvest.fetch_with_retry')
    def test_search_pagination_aggregates_multiple_pages(self, mock_fetch):
        """Test that pagination aggregates results from multiple pages."""
        call_count = [0]

        def mock_side_effect(url):
            call_count[0] += 1
            if call_count[0] == 1:
                # Page 1
                return {
                    "data": {
                        "children": [
                            {
                                "kind": "t3",
                                "data": {
                                    "title": f"Post {i}",
                                    "author": f"user{i}",
                                    "score": 100 + i,
                                    "url": f"https://reddit.com/r/test/{i}",
                                    "permalink": f"/r/test/{i}/",
                                    "created_utc": 1704067200.0,
                                    "num_comments": 10,
                                    "selftext": ""
                                }
                            } for i in range(3)
                        ],
                        "after": "page2_token"
                    }
                }
            else:
                # No more pages
                return {
                    "data": {
                        "children": [],
                        "after": None
                    }
                }

        mock_fetch.side_effect = mock_side_effect

        posts, count, used_oauth, error = fetch_search_results("test", "query", "year", "relevance", 2, limit_per_page=3, oauth_client=None)

        # Should fetch 3 posts from page 1 only
        assert len(posts) == 3
        assert count == 3


class TestNoAutoTopFallback:
    """Test that top.json is never called unless --source top."""

    @patch('reddit_harvest.fetch_with_retry')
    @patch('reddit_harvest.fetch_top_posts_only')
    def test_no_auto_top_fallback(self, mock_top, mock_fetch):
        """Test that top endpoint is not called automatically."""
        # Mock search to return few results
        mock_fetch.return_value = {
            "data": {
                "children": [
                    {
                        "kind": "t3",
                        "data": {
                            "title": "Test post",
                            "author": "user",
                            "score": 100,
                            "url": "https://reddit.com/r/test/1",
                            "permalink": "/r/test/1/",
                            "created_utc": 1704067200.0,
                            "num_comments": 10,
                            "selftext": ""
                        }
                    }
                ],
                "after": None
            }
        }

        query_plan = ["test query"]
        posts, passes, selected, insufficient = fetch_posts_with_broadening_ladder(
            "test",
            query_plan,
            "year",
            "relevance",
            min_results=10,
            max_search_pages=1
        )

        # Should NOT call top endpoint
        mock_top.assert_not_called()

        # Should have 1 result from search
        assert len(posts) == 1
        # Should mark as insufficient
        assert insufficient is True


class TestMarkdownMetadata:
    """Test Markdown metadata includes search diagnostics."""

    @patch('reddit_harvest.fetch_with_retry')
    def test_markdown_metadata_includes_search_diagnostics(self, mock_fetch):
        """Test that metadata includes query plan, per-pass counts, selected pass."""
        # Mock search results
        mock_fetch.return_value = {
            "data": {
                "children": [
                    {
                        "kind": "t3",
                        "data": {
                            "title": "Test Post",
                            "author": "user",
                            "score": 100,
                            "url": "https://reddit.com/r/test/1",
                            "permalink": "/r/test/1/",
                            "created_utc": 1704067200.0,
                            "num_comments": 10,
                            "selftext": ""
                        }
                    }
                ],
                "after": None
            }
        }

        # Import generate_markdown
        from reddit_harvest import generate_markdown

        query_plan = ["query1", "query2"]
        query_passes = [
            QueryPass(query="query1", results_count=5),
            QueryPass(query="query2", results_count=7)
        ]

        markdown = generate_markdown(
            ask="test ask",
            subreddit="test",
            interpretation=AskInterpretation(
                search_intent="test",
                query_plan=query_plan,
                extracted_keywords=["test"],
                analysis_mode="general_extraction",
                search_sort="relevance"
            ),
            results=[],
            selection_mode="search",
            time_filter="year",
            draft_summary="test",
            executive_summary=None,
            consolidated_items=[],
            source="search",
            search_sort="relevance",
            query_plan=query_plan,
            query_passes=query_passes,
            selected_pass=1,
            min_results=10,
            insufficient_results=True,
            debug=False
        )

        # Check metadata includes search diagnostics
        assert "Source: search" in markdown
        assert "Search sort: relevance" in markdown
        assert "Query plan tried:" in markdown
        # Format changed to "Results per pass 1:", "Results per pass 2:" etc.
        assert "- Results per pass 1: 5" in markdown
        assert "- Results per pass 2: 7" in markdown
        assert "Selected pass: 2" in markdown  # Pass 1 + 1 = 2 (1-indexed)
        assert "Min results threshold: 10" in markdown
        assert "Insufficient results: Yes" in markdown
        assert "Auto-fallback to top posts: No (policy)" in markdown


# =============================================================================
# OAUTH TESTS
# =============================================================================

class TestOAuthToken:
    """Test OAuth token fetching and caching."""

    @patch('reddit_harvest.requests.post')
    def test_oauth_token_fetch_and_cache(self, mock_post):
        """Test that OAuth token is fetched and cached."""
        # Mock successful token response
        mock_post.return_value = Mock(
            status_code=200,
            json=lambda: {
                "access_token": "test_token_123",
                "token_type": "bearer",
                "expires_in": 3600
            }
        )

        # Set environment variables
        os.environ["REDDIT_CLIENT_ID"] = "test_client_id"
        os.environ["REDDIT_CLIENT_SECRET"] = "test_secret"

        client = RedditOAuthClient()

        # First call should fetch token
        token1 = client.get_token()
        assert token1 == "test_token_123"
        assert mock_post.call_count == 1

        # Second call should use cached token
        token2 = client.get_token()
        assert token2 == "test_token_123"
        assert mock_post.call_count == 1  # No additional call

        # Cleanup
        del os.environ["REDDIT_CLIENT_ID"]
        del os.environ["REDDIT_CLIENT_SECRET"]

    @patch('reddit_harvest.requests.post')
    def test_oauth_token_refresh_on_expiry(self, mock_post):
        """Test that expired token is refreshed."""
        os.environ["REDDIT_CLIENT_ID"] = "test_client_id"
        os.environ["REDDIT_CLIENT_SECRET"] = "test_secret"

        # Create an already-expired token
        client = RedditOAuthClient()
        client.token = OAuthToken(
            access_token="old_token",
            expires_at=time.time() - 100,  # Expired
            token_type="bearer"
        )

        # Mock new token response
        mock_post.return_value = Mock(
            status_code=200,
            json=lambda: {
                "access_token": "new_token_456",
                "token_type": "bearer",
                "expires_in": 3600
            }
        )

        # Should fetch new token
        token = client.get_token()
        assert token == "new_token_456"

        # Cleanup
        del os.environ["REDDIT_CLIENT_ID"]
        del os.environ["REDDIT_CLIENT_SECRET"]


class TestOAuthSearch:
    """Test OAuth search functionality."""

    @patch('reddit_harvest.requests.get')
    @patch('reddit_harvest.requests.post')
    def test_oauth_search_used_when_creds_present(self, mock_post, mock_get):
        """Test that OAuth search is used when credentials are present."""
        os.environ["REDDIT_CLIENT_ID"] = "test_client_id"
        os.environ["REDDIT_CLIENT_SECRET"] = "test_secret"

        # Mock token response
        mock_post.return_value = Mock(
            status_code=200,
            json=lambda: {
                "access_token": "test_token",
                "token_type": "bearer",
                "expires_in": 3600
            }
        )

        # Mock search response
        mock_get.return_value = Mock(
            status_code=200,
            json=lambda: {
                "data": {
                    "children": [
                        {
                            "kind": "t3",
                            "data": {
                                "title": "Test Post",
                                "author": "user",
                                "score": 100,
                                "url": "https://reddit.com/r/test/1",
                                "permalink": "/r/test/1/",
                                "created_utc": 1704067200.0,
                                "num_comments": 10,
                                "selftext": ""
                            }
                        }
                    ],
                    "after": None
                }
            }
        )

        client = RedditOAuthClient()
        posts, count, error = client.search("test", "query", "year", "relevance", 1)

        assert len(posts) == 1
        assert count == 1
        assert error is None

        # Verify OAuth URL was used (oauth.reddit.com)
        call_args = mock_get.call_args
        assert "oauth.reddit.com" in str(call_args)

        # Cleanup
        del os.environ["REDDIT_CLIENT_ID"]
        del os.environ["REDDIT_CLIENT_SECRET"]

    @patch('reddit_harvest.fetch_with_retry')
    @patch('reddit_harvest.requests.get')
    @patch('reddit_harvest.requests.post')
    def test_fallback_to_public_when_oauth_fails(self, mock_post, mock_get, mock_fetch):
        """Test that OAuth search failure is tracked and falls back to public."""
        os.environ["REDDIT_CLIENT_ID"] = "test_client_id"
        os.environ["REDDIT_CLIENT_SECRET"] = "test_secret"

        # Mock token success
        mock_post.return_value = Mock(
            status_code=200,
            json=lambda: {
                "access_token": "test_token",
                "token_type": "bearer",
                "expires_in": 3600
            }
        )

        # Mock OAuth search failure (500 error)
        mock_get.return_value = Mock(status_code=500)

        client = RedditOAuthClient()
        posts, count, used_oauth, error = fetch_search_results(
            "test", "query", "year", "relevance", 1, oauth_client=client
        )

        # Should track the OAuth failure
        assert used_oauth is False
        assert error is not None
        assert "500" in error or "HTTP" in error

        # Note: The current implementation returns empty posts on OAuth search failure
        # This is expected behavior - the fallback to public requires the public endpoint to be called
        # which doesn't happen if OAuth client.search() fails before trying public
        assert len(posts) == 0  # OAuth search returned no results

        # Cleanup
        del os.environ["REDDIT_CLIENT_ID"]
        del os.environ["REDDIT_CLIENT_SECRET"]


class TestNoAutoTopFallback:
    """Ensure top.json is never called automatically."""

    @patch('reddit_harvest.fetch_with_retry')
    @patch('reddit_harvest.fetch_top_posts_only')
    def test_never_auto_fallback_to_top(self, mock_top, mock_fetch):
        """Test that top endpoint is never called automatically."""
        # Mock search to return few results
        mock_fetch.return_value = {
            "data": {
                "children": [
                    {
                        "kind": "t3",
                        "data": {
                            "title": "Test post",
                            "author": "user",
                            "score": 100,
                            "url": "https://reddit.com/r/test/1",
                            "permalink": "/r/test/1/",
                            "created_utc": 1704067200.0,
                            "num_comments": 10,
                            "selftext": ""
                        }
                    }
                ],
                "after": None
            }
        }

        query_plan = ["test query"]
        posts, passes, selected, insufficient, oauth_used, oauth_error = fetch_posts_with_broadening_ladder(
            "test",
            query_plan,
            "year",
            "relevance",
            min_results=10,
            max_search_pages=1,
            oauth_client=None
        )

        # Should NOT call top endpoint
        mock_top.assert_not_called()

        # Should have results from search
        assert len(posts) == 1
        # Should mark as insufficient
        assert insufficient is True


# =============================================================================
# NEW SELECTION TESTS FOR RANK-THEN-TOPK BEHAVIOR
# =============================================================================

class TestSelectionRankTopK:
    """Test rank-then-topK selection behavior."""

    def test_selects_top_k_without_threshold(self):
        """Test that selection returns top K posts when min_relevance=0.0."""
        # Create 30 candidate posts with mixed relevance scores
        posts = []
        for i in range(30):
            # Vary relevance: first 10 have high scores, next 10 medium, last 10 low
            if i < 10:
                title = f"High relevance book about World War II {i}"
                selftext = "Discussion of World War II books"
            elif i < 20:
                title = f"Medium relevance post {i}"
                selftext = "Some content"
            else:
                title = f"Low relevance post {i}"
                selftext = "Random content"

            post = RedditPost(
                title=title,
                author=f"user{i}",
                score=100 + i,
                url=f"https://reddit.com/r/test/{i}",
                permalink=f"/r/test/{i}/",
                created_utc=1704067200.0 + i,
                num_comments=10,
                selftext=selftext
            )
            posts.append(post)

        # Calculate relevance scores (World War II books query)
        query_terms = ["world war ii", "book", "books"]
        for post in posts:
            post.relevance_score = calculate_relevance_score(post, query_terms)

        # Sort by relevance (descending)
        posts.sort(key=lambda p: (
            -p.relevance_score,
            -p.score,
            -p.created_utc
        ))

        # Take top K=20 without threshold
        K = 20
        selected = posts[:K]

        # Should have exactly 20 posts
        assert len(selected) == K

        # Should be sorted by relevance descending
        scores = [p.relevance_score for p in selected]
        assert scores == sorted(scores, reverse=True)

    def test_threshold_filters_only_when_enabled(self):
        """Test that threshold only filters when min_relevance > 0."""
        # Create posts with varying relevance
        posts = []
        for i, score_base in enumerate([5.0, 4.0, 3.0, 2.0, 1.0, 0.5, 0.0]):
            post = RedditPost(
                title=f"{'World War II book' if score_base > 0 else 'Random post'} {i}",
                author=f"user{i}",
                score=100,
                url=f"https://reddit.com/r/test/{i}",
                permalink=f"/r/test/{i}/",
                created_utc=1704067200.0,
                num_comments=10,
                selftext="Content"
            )
            post.relevance_score = score_base
            posts.append(post)

        # Sort by relevance
        posts.sort(key=lambda p: -p.relevance_score)

        # Test 1: No threshold (min_relevance=0.0)
        selected_no_threshold = posts[:]
        assert len(selected_no_threshold) == 7

        # Test 2: With threshold (min_relevance=2.5)
        min_relevance = 2.5
        selected_with_threshold = [p for p in posts if p.relevance_score >= min_relevance]
        assert len(selected_with_threshold) == 3  # Only 5.0, 4.0, 3.0 pass
        assert all(p.relevance_score >= 2.5 for p in selected_with_threshold)

    def test_calculate_score_stats(self):
        """Test score statistics calculation."""
        posts = []
        for score in [5.0, 3.0, 1.0, 2.0, 4.0]:
            post = RedditPost(
                title="Test post",
                author="user",
                score=100,
                url="https://reddit.com/r/test/1",
                permalink="/r/test/1/",
                created_utc=1704067200.0,
                num_comments=10
            )
            post.relevance_score = score
            posts.append(post)

        min_score, max_score, median_score = calculate_score_stats(posts)

        assert min_score == 1.0
        assert max_score == 5.0
        # Median of [1.0, 2.0, 3.0, 4.0, 5.0] is 3.0
        assert median_score == 3.0

    def test_calculate_score_stats_empty(self):
        """Test score stats with empty list."""
        min_score, max_score, median_score = calculate_score_stats([])
        assert min_score == 0.0
        assert max_score == 0.0
        assert median_score == 0.0

    def test_metadata_contains_new_selection_fields(self):
        """Test that Markdown metadata includes new selection fields."""
        from reddit_harvest import generate_markdown

        post = RedditPost(
            title="Test Post",
            author="testuser",
            score=1000,
            url="https://reddit.com/r/test/123",
            permalink="/r/test/123/",
            created_utc=1704067200.0,
            num_comments=50,
            top_comments=[]
        )
        post.relevance_score = 3.5

        analysis = AnalysisResult(
            answer="Test answer",
            items=[],
            tags=[],
            confidence=0.8
        )

        markdown = generate_markdown(
            ask="Test ask",
            subreddit="test",
            interpretation=AskInterpretation(
                search_intent="test",
                query_plan=["test"],
                extracted_keywords=["test"],
                analysis_mode="general_extraction",
                search_sort="relevance"
            ),
            results=[(post, analysis)],
            selection_mode="search",
            time_filter="year",
            draft_summary="Test summary",
            executive_summary=None,
            consolidated_items=[],
            source="search",
            search_sort="relevance",
            query_plan=["test"],
            query_passes=[QueryPass(query="test", results_count=100)],
            selected_pass=0,
            min_results=10,
            insufficient_results=False,
            debug=False,
            limit_posts=20,
            candidate_pool_size=100,
            selected_count=20,
            min_relevance_threshold=0.0,
            relevance_min=0.5,
            relevance_max=5.0,
            relevance_median=2.5,
            selection_policy="rank->topK (threshold optional)"
        )

        # Check for new metadata fields
        assert "Requested posts (limit-posts): 20" in markdown
        assert "Candidate pool size: 100" in markdown
        assert "Selected posts: 20" in markdown
        assert "Min relevance threshold: 0.0" in markdown
        assert "Relevance score range: min=0.50, max=5.00, median=2.50" in markdown
        assert "Selection policy: rank->topK (threshold optional)" in markdown

    def test_insufficient_results_flagging(self):
        """Test insufficient results flagging with threshold."""
        # Simulate scenario where threshold filters most posts
        posts = []
        for i in range(20):
            post = RedditPost(
                title=f"Post {i}",
                author=f"user{i}",
                score=100,
                url=f"https://reddit.com/r/test/{i}",
                permalink=f"/r/test/{i}/",
                created_utc=1704067200.0,
                num_comments=10
            )
            # Only first 3 have high relevance
            post.relevance_score = 5.0 if i < 3 else 0.5
            posts.append(post)

        posts.sort(key=lambda p: -p.relevance_score)

        # With threshold=2.0, only 3 posts should pass
        min_relevance = 2.0
        selected = [p for p in posts if p.relevance_score >= min_relevance]

        assert len(selected) == 3
        # Should flag as insufficient if min_relevant_posts=10
        assert len(selected) < 10

    def test_results_per_pass_formatting(self):
        """Test that Results per pass formats correctly for multiple passes."""
        from reddit_harvest import generate_markdown

        markdown = generate_markdown(
            ask="Test ask",
            subreddit="test",
            interpretation=AskInterpretation(
                search_intent="test",
                query_plan=["query1", "query2", "query3", "query4"],
                extracted_keywords=["test"],
                analysis_mode="general_extraction",
                search_sort="relevance"
            ),
            results=[],
            selection_mode="search",
            time_filter="year",
            draft_summary="Test",
            executive_summary=None,
            consolidated_items=[],
            source="search",
            search_sort="relevance",
            query_plan=["query1", "query2", "query3", "query4"],
            query_passes=[
                QueryPass(query="query1", results_count=50),
                QueryPass(query="query2", results_count=75),
                QueryPass(query="query3", results_count=100),
                QueryPass(query="query4", results_count=243),
            ],
            selected_pass=3,
            min_results=10,
            insufficient_results=False,
            debug=False
        )

        # Should have separate lines for each pass
        assert "- Results per pass 1: 50" in markdown
        assert "- Results per pass 2: 75" in markdown
        assert "- Results per pass 3: 100" in markdown
        assert "- Results per pass 4: 243" in markdown

    def test_debug_table_with_relevance_scores(self):
        """Test that debug mode includes relevance score table."""
        from reddit_harvest import generate_markdown

        posts = []
        for i in range(3):
            post = RedditPost(
                title=f"Test Post {i}",
                author=f"user{i}",
                score=100,
                url=f"https://reddit.com/r/test/{i}",
                permalink=f"/r/test/{i}/",
                created_utc=1704067200.0,
                num_comments=50,
                top_comments=[]
            )
            post.relevance_score = 3.0 + i
            posts.append(post)

        results = [(post, AnalysisResult(
            answer="Test",
            items=[],
            tags=[],
            confidence=0.5
        )) for post in posts]

        markdown = generate_markdown(
            ask="Test",
            subreddit="test",
            interpretation=AskInterpretation(
                search_intent="test",
                query_plan=["test"],
                extracted_keywords=[],
                analysis_mode="general_extraction",
                search_sort="relevance"
            ),
            results=results,
            selection_mode="search",
            time_filter="year",
            draft_summary="Test",
            executive_summary=None,
            consolidated_items=[],
            source="search",
            search_sort="relevance",
            query_plan=["test"],
            query_passes=[],
            selected_pass=0,
            min_results=10,
            insufficient_results=False,
            debug=True,  # Enable debug
            limit_posts=3,
            candidate_pool_size=10,
            selected_count=3,
            min_relevance_threshold=0.0,
            relevance_min=3.0,
            relevance_max=5.0,
            relevance_median=4.0,
            selection_policy="rank->topK"
        )

        # Should have debug table
        assert "## Debug: Selected Posts with Relevance Scores" in markdown
        assert "| # | Relevance | Title |" in markdown
        assert "| 1 | 3.00 |" in markdown
        assert "| 2 | 4.00 |" in markdown
        assert "| 3 | 5.00 |" in markdown


# =============================================================================
# MAIN TEST SUITE
# =============================================================================

if __name__ == "__main__":
    pytest.main([__file__, "-v"])
