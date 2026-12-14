"""Copy this file into each AI app (Slotwise, Curie, ...).

Usage:
    from prompt_client import get_prompt
    system_prompt = get_prompt("slotwise/jd_analysis.txt")

Env vars: GITHUB_TOKEN, PROMPTS_REPO (e.g. "your-org/prompts"), PROMPTS_BRANCH:
    "main"    -> production app: only published prompts (default)
    "staging" -> staging/test copy of the app: saved but unpublished prompts too
"""
import os
import time

import requests

TTL = 300  # seconds: download each prompt at most once per 5 minutes per running copy
_cache = {}  # (branch, path) -> (text, fetched_at)


def get_prompt(path, branch=None):
    branch = branch or os.environ.get("PROMPTS_BRANCH", "main")
    key = (branch, path)
    text, fetched_at = _cache.get(key, (None, 0))
    if time.time() - fetched_at < TTL:
        return text
    try:
        r = requests.get(
            f"https://api.github.com/repos/{os.environ['PROMPTS_REPO']}/contents/{path}",
            params={"ref": branch},
            headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                     "Accept": "application/vnd.github.raw"},
            timeout=5,
        )
        r.raise_for_status()
        text = r.content.decode("utf-8")
    except requests.RequestException:
        if text is None:
            raise  # never loaded a copy: nothing to fall back on
        # GitHub down: keep the last good prompt and retry after the next TTL
    _cache[key] = (text, time.time())
    return text


if __name__ == "__main__":
    # Self-check with a fake GitHub: python prompt_client.py
    from unittest import mock

    os.environ.setdefault("PROMPTS_REPO", "org/prompts")
    os.environ.setdefault("GITHUB_TOKEN", "x")
    ok = mock.Mock(content=b"V1 prompt", raise_for_status=lambda: None)

    with mock.patch("requests.get", return_value=ok) as get:
        for _ in range(1000):  # 1000 users
            assert get_prompt("slotwise/jd.txt") == "V1 prompt"
        assert get.call_count == 1, get.call_count

        _cache[("main", "slotwise/jd.txt")] = ("V1 prompt", time.time() - TTL - 1)  # pretend 5 min passed
        ok.content = b"V2 prompt"
        assert get_prompt("slotwise/jd.txt") == "V2 prompt"
        assert get.call_count == 2

        ok.content = b"staged prompt"
        assert get_prompt("slotwise/jd.txt", branch="staging") == "staged prompt"  # separate cache per branch
        assert get_prompt("slotwise/jd.txt") == "V2 prompt"

    _cache[("main", "slotwise/jd.txt")] = ("V2 prompt", 0)  # expired, and GitHub is down
    with mock.patch("requests.get", side_effect=requests.ConnectionError):
        assert get_prompt("slotwise/jd.txt") == "V2 prompt"
    print("OK: 1000 requests -> 1 download, refresh after 5 min, per-branch cache, falls back when GitHub is down")
