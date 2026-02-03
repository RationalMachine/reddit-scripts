# Reddit Harvest CLI

Convert Reddit discussions into structured Markdown reports using OpenAI analysis.

## Features

- **Free-form natural language asks**: Ask questions in plain English
- **Interactive subreddit selection**: Choose which community to query
- **Smart post filtering**: Prioritizes posts matching your keywords
- **OpenAI-powered analysis**: Extracts answers, items, and themes from discussions
- **Structured Markdown output**: Human-readable reports with metadata
- **Raw data preservation**: JSON backup of all fetched Reddit data
- **Two-tier summaries**: Free draft summary + optional executive summary
- **Two-stage deduplication**: Local normalization + optional LLM merge

## Installation

```bash
cd /Users/aditya/Documents/Scripts/Reddit
pip install -r requirements.txt
```

## Configuration

Set your OpenAI API key:

```bash
export OPENAI_API_KEY=your-key-here
```

Add to `~/.zshrc` for persistence:

```bash
echo 'export OPENAI_API_KEY=your-key-here' >> ~/.zshrc
source ~/.zshrc
```

## Enable Reddit OAuth for Better Search

The tool supports Reddit OAuth authentication for improved search relevance and rate limits. When OAuth credentials are provided, the tool automatically uses OAuth search instead of public endpoints.

### Step 1: Create a Reddit App

1. Go to https://www.reddit.com/prefs/apps
2. Click "create app" or "create another app"
3. Select "script" as the app type
4. Fill in the form:
   - **name**: `reddit_harvest` (or any name you prefer)
   - **about**: `Personal Reddit research tool`
   - **redirect uri**: `http://localhost:8080` (can be anything for script apps)
5. Click "create app"

### Step 2: Set Environment Variables

After creating the app, you'll see:
- **client ID** (14-character string)
- **client secret** (27-character string)

Set these as environment variables:

```bash
export REDDIT_CLIENT_ID="your_client_id_here"
export REDDIT_CLIENT_SECRET="your_client_secret_here"
```

Optional: Set a custom user agent (defaults to `reddit_harvest/1.0`):

```bash
export REDDIT_USER_AGENT="script:my_app:v1.0 (by /u/yourusername)"
```

Add to `~/.zshrc` for persistence:

```bash
echo 'export REDDIT_CLIENT_ID="your_client_id_here"' >> ~/.zshrc
echo 'export REDDIT_CLIENT_SECRET="your_client_secret_here"' >> ~/.zshrc
source ~/.zshrc
```

### Step 3: Use OAuth Mode

The tool has three authentication modes (controlled via `--reddit-auth`):

1. **`auto`** (default): Uses OAuth if credentials are available, otherwise falls back to public search
2. **`oauth`**: OAuth only - fails if credentials not available
3. **`public`**: Public endpoints only - never uses OAuth

Example usage:

```bash
# Auto mode (default - tries OAuth, falls back to public)
python reddit_harvest.py "best books on World War II" --subreddit AskHistorians

# Explicit OAuth mode
python reddit_harvest.py "books on French Revolution" --subreddit AskHistorians --reddit-auth oauth

# Force public mode (ignore OAuth credentials)
python reddit_harvest.py "recent research papers" --subreddit AskHistorians --reddit-auth public
```

### Graceful Fallback Behavior

- If OAuth credentials are missing or invalid → automatically uses public search.json
- If OAuth token fetch fails (401/500) → falls back to public search.json
- If OAuth search fails → reports error and uses public search results
- The Markdown report metadata shows which mode was used and why

Check your report metadata to see:
```yaml
- Retrieval mode: oauth
- OAuth status: used
```

Or if OAuth failed:
```yaml
- Retrieval mode: public
- OAuth status: failed
- OAuth failure reason: HTTP 500
```

## Usage

### Basic Usage

```bash
python reddit_harvest.py "List books mentioned about the French Revolution"
# Prompts: Which subreddit? (e.g. AskHistorians)
```

### With Subreddit Specified

```bash
python reddit_harvest.py "Summarize debates on color revolutions" --subreddit AskHistorians
```

### Advanced Options

```bash
# Fetch from recent month, limit to 5 posts
python reddit_harvest.py "Extract note-taking tools" \
  --subreddit shortcuts \
  --time month \
  --limit-posts 5 \
  --comments 2

# Generate executive summary (extra API call)
python reddit_harvest.py "What are the main theories about the fall of Rome?" \
  --subreddit AskHistorians \
  --executive-summary

# Use LLM for advanced deduplication of books/tools
python reddit_harvest.py "Recommend books on machine learning" \
  --subreddit MachineLearning \
  --llm-dedup
```

### Dry-Run (No API Costs)

```bash
python reddit_harvest.py "Test query" --subreddit test --dry-run
```

### Relevance Filtering and Post Selection

By default, the tool ranks all posts by relevance score and selects the top K posts (where K = `--limit-posts`).

**Default behavior (rank-then-topK)**:
- All candidates are scored for relevance
- Posts are sorted by relevance (descending) with tie-breakers
- Top K posts are selected
- No posts are dropped due to low relevance (unless you set a threshold)

**Optional relevance threshold**:
```bash
# Only keep posts with relevance score >= 2.0
python reddit_harvest.py "best books on World War II" \
  --subreddit AskHistorians \
  --min-relevance 2.0
```

**With threshold, if fewer than min-relevant-posts pass**:
- The report will show "Insufficient results: Yes"
- The tool still processes whatever posts passed the threshold
- Set min-relevant-posts to control when this warning appears:

```bash
python reddit_harvest.py "books on French Revolution" \
  --subreddit AskHistorians \
  --min-relevance 3.0 \
  --min-relevant-posts 15
```

**Debug mode** shows detailed selection info:
```bash
python reddit_harvest.py "books on World War II" \
  --subreddit AskHistorians \
  --debug \
  --dry-run
```

This prints:
- Top posts by relevance before selection
- Selection summary (candidate pool, requested K, selected count)
- Relevance score range (min, max, median)
- Table of selected posts with their scores in the Markdown report

## CLI Options

| Option | Default | Description |
|--------|---------|-------------|
| `ask` | required | Natural language question/request |
| `--subreddit` | prompt | Subreddit name (normalizes r/, URLs) |
| `--source` | `search` | Fetch method: search or top |
| `--reddit-auth` | `auto` | Auth mode: auto, oauth, or public |
| `--search-sort` | `relevance` | Search sort: relevance, new, top |
| `--time` | `year` | Time window: day, week, month, year, all |
| `--limit-posts` | `20` | Number of posts to fetch and analyze |
| `--comments` | `3` | Top-level comments per post |
| `--min-results` | `10` | Minimum results threshold for broadening ladder |
| `--max-search-pages` | `5` | Max search pages per query pass |
| `--output-dir` | `./out` | Output directory for reports |
| `--dry-run` | `false` | Skip OpenAI calls, generate skeleton |
| `--no-comments` | `false` | Skip fetching comments (faster) |
| `--debug` | `false` | Show query plan, relevance scores, diagnostics |
| `--model` | `gpt-4o-mini` | OpenAI model |
| `--max-output-tokens` | `800` | Max tokens per response |
| `--temperature` | `0.1` | Sampling temperature |
| `--executive-summary` | `false` | Generate executive summary |
| `--llm-dedup` | `false` | Use LLM for item deduplication |
| `--min-relevance` | `0.0` | Minimum relevance score threshold (0.0 = no filtering) |
| `--min-relevant-posts` | `K` | Minimum posts after threshold for "insufficient" flag (default: same as --limit-posts) |

## Output Files

Reports are saved to `/Users/aditya/Documents/Scripts/Reddit/out/`:

### Markdown Report

```
AskHistorians_year_french-revolution-books_20260201-231500.md
```

Structure:
- `# Ask` - Your original question
- `# Subreddit` - Source subreddit
- `# Metadata` - Time window, post count, analysis mode
- `# Executive Summary` - High-level synthesis (if requested)
- `# Summary` - Draft summary from top answers
- `# Extracted Results` - Individual post analyses
- `# Consolidated List` - Deduplicated books/papers/tools
- `# Notes` - Limitations and low-confidence posts

### Raw Data Backup

```
AskHistorians_year_french-revolution-books_20260201-231500_raw.json
```

Complete JSON backup of:
- Fetched Reddit posts and comments
- OpenAI analysis results
- Metadata and configuration

## Alfred Integration

Add to Alfred workflows:

**Keyword**: `rh`

**Script**:
```bash
/usr/bin/python3 /Users/aditya/Documents/Scripts/Reddit/reddit_harvest.py "{query}"
```

**Open latest report**:
```bash
open -a "Typora" /Users/aditya/Documents/Scripts/Reddit/out/$(ls -t /Users/aditya/Documents/Scripts/Reddit/out/*.md | head -1)
```

Or with VS Code:
```bash
code /Users/aditya/Documents/Scripts/Reddit/out/$(ls -t /Users/aditya/Documents/Scripts/Reddit/out/*.md | head -1)
```

## Analysis Modes

The tool auto-detects analysis mode from your ask:

| Mode | Trigger Words | Output Focus |
|------|---------------|--------------|
| `references_books` | book, novel, reading | Book recommendations |
| `references_papers` | paper, research, study | Academic papers |
| `summary` | summarize, overview, debate | Viewpoint synthesis |
| `tools/workflows` | tool, software, app, recommend | Tool recommendations |
| `general_extraction` | (fallback) | General Q&A |

## Examples

```bash
# Book extraction
python reddit_harvest.py "What are the best books on the French Revolution?" --subreddit AskHistorians

# Summary of debates
python reddit_harvest.py "Summarize different viewpoints on the causes of WWI" --subreddit AskHistorians --executive-summary

# Tool recommendations
python reddit_harvest.py "What tools do you use for note-taking?" --subreddit shortcuts --llm-dedup

# Academic papers
python reddit_harvest.py "Key papers on transformer architectures" --subreddit MachineLearning --time all
```

## Testing

```bash
# Run all tests
pytest

# Run with verbose output
pytest -v

# Run specific test
pytest tests/test_reddit_harvest.py::test_subreddit_normalization
```

## Troubleshooting

**Rate limiting**: The tool automatically backs off on 429/503 errors. If you hit persistent limits, reduce `--limit-posts` or `--comments`.

**No posts found**: Check subreddit name spelling and ensure it's a public subreddit.

**Empty Markdown**: Check `OPENAI_API_KEY` is set and valid. Use `--dry-run` to test without API calls.

**Slow execution**: Use `--no-comments` for faster post discovery, or reduce `--limit-posts`.

## Additional Scripts

### reddit_stats.py
Fetches submission statistics from r/AskHistorians for the past year.
- Total submissions count
- Total comments count
- Subscriber information

Usage:
```bash
python3 reddit_stats.py
```

Output: `askhistorians_stats.json`

### reddit_comments_fetcher.py
Fetches all positive-scored comments from r/AskHistorians top posts (past year).
- Uses unauthenticated API (10 QPM rate limit)
- Fetches comments sorted by "top"
- Filters comments with score > 0
- Saves only comment text and score

Usage:
```bash
python3 reddit_comments_fetcher.py
```

Output: `askhistorians_positive_comments.json`

Estimated runtime: 30-60 minutes for 100 submissions.

## License

MIT
