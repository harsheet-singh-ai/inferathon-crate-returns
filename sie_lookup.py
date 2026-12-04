"""Retailer retrieval against Superlinked's OpenAI-compatible embeddings API."""

import json
import os
import re
import unicodedata
from difflib import SequenceMatcher
from math import isfinite, sqrt
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

SERVERLESS_URL = "https://api.superlinked.com"
SERVERLESS_MODEL = "Snowflake/snowflake-arctic-embed-l-v2.0"
LOCAL_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


def normalize_reference(reference):
    text = unicodedata.normalize("NFC", reference.casefold())
    return "".join(character for character in text if unicodedata.category(character)[0] in "LNM")


def looks_like_store_code(reference):
    return bool(re.fullmatch(r"[a-z]+\d+", reference))


def _embed(url, headers, model, inputs):
    body = json.dumps({"model": model, "input": inputs, "encoding_format": "float"}).encode()
    request = Request(url, body, headers)
    try:
        with urlopen(request, timeout=120) as response:
            rows = json.load(response)["data"]
    except HTTPError as error:
        raise RuntimeError(f"SIE embeddings returned HTTP {error.code}") from error
    except (URLError, TimeoutError) as error:
        raise RuntimeError("Could not reach SIE embeddings") from error
    except (ValueError, TypeError, KeyError) as error:
        raise RuntimeError("SIE returned an invalid embeddings response") from error

    try:
        if len(rows) != len(inputs):
            raise ValueError("wrong number of embeddings")
        vectors = []
        for index, row in enumerate(sorted(rows, key=lambda item: item["index"])):
            vector = row["embedding"]
            if row["index"] != index or not vector or not all(isfinite(value) for value in vector):
                raise ValueError("invalid embedding")
            norm = sqrt(sum(value * value for value in vector))
            if not norm or not isfinite(norm):
                raise ValueError("invalid embedding norm")
            vectors.append([value / norm for value in vector])
        if any(len(vector) != len(vectors[0]) for vector in vectors):
            raise ValueError("inconsistent vector dimensions")
        return vectors
    except (KeyError, ValueError, TypeError, IndexError) as error:
        raise RuntimeError("SIE returned malformed embedding vectors") from error


def build_lookup(retailers):
    """Return a callable that maps a reference to supported retailer candidates."""
    base_url = os.getenv("SIE_BASE_URL", SERVERLESS_URL).rstrip("/")
    key = os.getenv("SIE_API_KEY", "").strip()
    host = urlsplit(base_url)
    local = host.hostname in {"localhost", "127.0.0.1", "::1"}
    if not local and host.scheme != "https":
        raise RuntimeError("A remote SIE endpoint must use HTTPS")
    if not local and not key:
        raise RuntimeError("Set SIE_API_KEY for Serverless or SIE_BASE_URL for a local SIE server")

    model = os.getenv("SIE_MODEL", LOCAL_MODEL if local else SERVERLESS_MODEL)
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    url = base_url + "/v1/embeddings"
    aliases = [
        [retailer["retailer_id"], retailer["name"], *retailer.get("aliases", [])]
        for retailer in retailers
    ]
    normalized_aliases = [[normalize_reference(alias) for alias in row] for row in aliases]
    inventory = [" | ".join(row) for row in aliases]
    inventory_vectors = _embed(url, headers, model, inventory) if inventory else []

    def lookup(retailer_ref):
        normalized_reference = normalize_reference(retailer_ref)
        if not normalized_reference or not inventory_vectors:
            return []

        query, = _embed(url, headers, model, [retailer_ref])
        if len(query) != len(inventory_vectors[0]):
            raise RuntimeError("SIE returned a query vector with different dimensions")
        similarities = [
            sum(left * right for left, right in zip(query, vector)) for vector in inventory_vectors
        ]
        ranked = sorted(range(len(retailers)), key=similarities.__getitem__, reverse=True)
        exact = [index for index in ranked if normalized_reference in normalized_aliases[index]]
        if exact or looks_like_store_code(normalized_reference):
            return [retailers[index] for index in exact]

        # An embedding is enough to rank similar shops. Require spelling overlap for attribution.
        candidates = [
            index for index in ranked
            if similarities[index] >= 0.45
            and any(
                SequenceMatcher(None, normalized_reference, alias).ratio() >= 0.78
                for alias in normalized_aliases[index]
            )
        ]
        return [retailers[index] for index in candidates]

    return lookup
