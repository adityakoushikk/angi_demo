"""Find the ngrok agent tunnel that forwards to the public webhook listener."""
from urllib.parse import urlsplit

import httpx


def public_base():
    try:
        r = httpx.get("http://127.0.0.1:4040/api/tunnels", timeout=1, trust_env=False)
        r.raise_for_status()
        matches = []
        for t in r.json()["tunnels"]:
            url = urlsplit(t["public_url"])
            target = urlsplit(t["config"]["addr"])
            if (url.scheme == "https" and url.hostname and url.username is None
                    and target.scheme == "http" and target.hostname in {"localhost", "127.0.0.1"}
                    and target.port == 8000):
                matches.append("https://" + url.netloc)
        return matches[0] if len(matches) == 1 else None
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None
