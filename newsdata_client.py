"""A small, free-tier-friendly client for the newsdata.io REST API (v2).

Only uses the /2/news endpoint and basic query parameters available on the
free plan. Handles authentication errors, rate limiting, paid-only upgrade
prompts, and empty results without crashing.
"""
import time
from urllib.parse import urlparse

import requests

BASE_URL = "https://newsdata.io/api"
NEWS_PATH = "/2/news"


class NewsDataError(Exception):
    """Raised when the newsdata.io API returns an unrecoverable error."""


class NewsDataClient:
    def __init__(self, api_key: str, timeout: int = 20):
        if not api_key:
            raise NewsDataError("A newsdata.io API key is required.")
        self.api_key = api_key
        self.timeout = timeout
        self.session = requests.Session()

    def search(self, query, country=None, language="en", category=None,
               max_articles=10):
        """Search /2/news and return a list of normalized article dicts.

        Follows the `next_page` cursor (sent back as the `page` param) until
        enough articles are gathered or pages run out.
        """
        collected = []
        next_page = None
        # Cap pages defensively so we never spin against the rate limit.
        max_pages = max(1, (max_articles + 9) // 10)

        for _ in range(max_pages):
            params = {"apikey": self.api_key}
            if query:
                params["q"] = query
            if country:
                params["country"] = country
            if language:
                params["language"] = language
            if category:
                params["category"] = category
            if next_page:
                params["page"] = next_page

            data = self._request(NEWS_PATH, params)
            results = data.get("results") or []
            if not isinstance(results, list):
                results = []
            for item in results:
                if not isinstance(item, dict):
                    continue
                collected.append(self._normalize(item))
                if len(collected) >= max_articles:
                    return collected

            next_page = data.get("next_page")
            if not next_page:
                break
            # Be polite to the free-tier rate limit between pages.
            time.sleep(1)

        return collected

    def _request(self, path, params):
        url = BASE_URL + path
        try:
            resp = self.session.get(url, params=params, timeout=self.timeout)
        except requests.RequestException as exc:
            raise NewsDataError(f"Network error: {exc}") from exc

        if resp.status_code == 401:
            raise NewsDataError(
                "Invalid or unauthorized API key (HTTP 401). "
                "Check your NEWSDATA_API_KEY."
            )
        if resp.status_code == 429:
            raise NewsDataError(
                "Rate limit reached (HTTP 429). The free tier has a limited "
                "number of requests \u2014 please wait and try again."
            )
        if resp.status_code in (403, 422):
            # Typically a paid-only feature/param was requested. Surface a
            # clear message rather than crashing.
            detail = self._error_message(resp)
            raise NewsDataError(
                f"Request rejected (HTTP {resp.status_code}). This usually means "
                f"a paid-only feature was used. Details: {detail}"
            )
        if resp.status_code >= 400:
            raise NewsDataError(
                f"API error (HTTP {resp.status_code}): {self._error_message(resp)}"
            )

        try:
            data = resp.json()
        except ValueError as exc:
            raise NewsDataError("Could not parse the API response as JSON.") from exc

        if data.get("status") == "error":
            raise NewsDataError(self._error_message(resp))
        return data

    @staticmethod
    def _error_message(resp):
        try:
            payload = resp.json()
        except ValueError:
            return resp.text[:200] if resp.text else "unknown error"
        results = payload.get("results")
        if isinstance(results, dict):
            message = results.get("message")
            code = results.get("code")
            if message and code:
                return f"{message} ({code})"
            return message or code or str(results)
        return payload.get("message") or str(payload)[:200]

    @staticmethod
    def _normalize(item):
        source = item.get("source")
        if not isinstance(source, dict):
            source = {}
        source_url = source.get("url") or ""
        source_name = (
            (source.get("name") or "").strip()
            or _domain(source_url)
            or "unknown"
        )
        return {
            "id": item.get("id") or "",
            "title": (item.get("title") or "").strip(),
            "meta_description": (item.get("meta_description") or "").strip(),
            "url": item.get("url") or "",
            "source": source_name,
            "source_url": source_url,
            # RFC 3339 string (e.g. 2026-10-22T06:15:00Z) or empty if missing.
            "published_at": item.get("published_at") or "",
        }


def _domain(url):
    """Return a bare domain (e.g. 'bbc.com') from a source URL, or ''."""
    if not url:
        return ""
    try:
        host = urlparse(url).netloc or urlparse("//" + url).netloc
    except ValueError:
        return ""
    host = host.lower()
    if host.startswith("www."):
        host = host[4:]
    return host
