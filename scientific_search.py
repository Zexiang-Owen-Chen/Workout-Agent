import re
import threading
import time
import logging

from pubmed_search import (
    search_pubmed,
    PubMedSearchError,
)

from datetime import datetime, timezone

import httpx

from scientific_cache import SCIENCE_CACHE

from scientific_evidence import (
    normalise_europe_pmc_record,
    rank_and_deduplicate,
)


EUROPE_PMC_URL = (
    "https://www.ebi.ac.uk/europepmc/"
    "webservices/rest/search"
)

MAX_QUERY_LENGTH = 300

MAX_RESULTS = 8

MAX_CANDIDATES = 40

MAX_RESPONSE_BYTES = 5_000_000

REQUEST_TIMEOUT_SECONDS = 10

MAX_CONCURRENT_REQUESTS = 2

LOGGER = logging.getLogger(__name__)

PROVIDER_COOLDOWN_SECONDS = 300

PROVIDER_STATE_LOCK = threading.Lock()

EUROPE_PMC_UNAVAILABLE_UNTIL = 0.0


def europe_pmc_available():

    with PROVIDER_STATE_LOCK:

        return (
            time.monotonic()
            >= EUROPE_PMC_UNAVAILABLE_UNTIL
        )


def mark_europe_pmc_unavailable():

    global EUROPE_PMC_UNAVAILABLE_UNTIL

    with PROVIDER_STATE_LOCK:

        EUROPE_PMC_UNAVAILABLE_UNTIL = (
            time.monotonic()
            + PROVIDER_COOLDOWN_SECONDS
        )



REQUEST_SLOTS = threading.BoundedSemaphore(
    MAX_CONCURRENT_REQUESTS
)


EVIDENCE_FILTERS = {

    "any": None,

    "reviews": (
        '(PUB_TYPE:"systematic review" '
        'OR PUB_TYPE:"meta-analysis")'
    ),

    "guidelines": (
        '(PUB_TYPE:"guideline" '
        'OR PUB_TYPE:"practice guideline")'
    ),

    "trials": (
        '(PUB_TYPE:"randomized controlled trial" '
        'OR PUB_TYPE:"clinical trial")'
    ),
}


class ScientificSearchError(RuntimeError):

    pass


def normalise_query(query):

    if not isinstance(query, str):

        raise ValueError(
            "Search query must be text"
        )

    query = " ".join(query.split())

    if not 3 <= len(query) <= MAX_QUERY_LENGTH:

        raise ValueError(
            "Search query must contain "
            "3 to 300 characters"
        )

    if re.search(
        r"https?://|www\.|"
        r"\b[\w.+-]+@[\w.-]+\.\w+\b|"
        r"\+?\d[\d\s().-]{8,}\d",
        query,
        flags=re.IGNORECASE,
    ):

        raise ValueError(
            "Use general scientific search terms, "
            "not personal identifiers or URLs"
        )

    return query


def build_query(
    query,
    evidence_filter="any",
    from_year=None,
):

    query = normalise_query(query)

    if evidence_filter not in EVIDENCE_FILTERS:

        raise ValueError(
            "Invalid evidence filter"
        )

    # Keep model-generated search terms separate
    # from server-controlled query operators.

    terms = re.sub(
        r"[^\w\s-]",
        " ",
        query,
        flags=re.UNICODE,
    )

    terms = [
        term
        for term in terms.split()
        if term.casefold() not in {
            "and",
            "or",
            "not",
        }
    ]

    if not terms:

        raise ValueError(
            "No usable scientific search terms"
        )

    search_terms = " AND ".join(
        '"' + term + '"'
        for term in terms
    )

    clauses = [
        "(" + search_terms + ")",
        "SRC:MED",
    ]

    evidence_clause = EVIDENCE_FILTERS[
        evidence_filter
    ]

    if evidence_clause:

        clauses.append(evidence_clause)

    if from_year is not None:

        current_year = datetime.now(
            timezone.utc
        ).year

        if (
            type(from_year) is not int
            or not 1900 <= from_year <= current_year
        ):

            raise ValueError(
                "Invalid publication year"
            )

        clauses.append(
            f"PUB_YEAR:[{from_year} "
            f"TO {current_year}]"
        )

    return " AND ".join(clauses)


def request_europe_pmc(query, page_size):

    if not REQUEST_SLOTS.acquire(timeout=3):

        raise ScientificSearchError(
            "Scientific search is temporarily busy"
        )

    try:

        with httpx.Client(
            timeout=REQUEST_TIMEOUT_SECONDS,
            follow_redirects=False,
        ) as client:

            with client.stream(
                "GET",

                EUROPE_PMC_URL,

                params={
                    "query": query,
                    "format": "json",
                    "resultType": "core",
                    "pageSize": page_size,
                },

                headers={
                    "Accept": "application/json",

                    "User-Agent":
                        "WorkoutAgent/1.0",
                },
            ) as response:

                response.raise_for_status()

                content = bytearray()

                for chunk in response.iter_bytes():

                    content.extend(chunk)

                    if (
                        len(content)
                        > MAX_RESPONSE_BYTES
                    ):

                        raise ScientificSearchError(
                            "Scientific response too large"
                        )

        import json

        result = json.loads(content)

        if not isinstance(result, dict):

            raise ScientificSearchError(
                "Invalid scientific response"
            )

        return result

    except httpx.HTTPStatusError as error:

        raise ScientificSearchError(
            "Scientific provider returned HTTP "
            + str(error.response.status_code)
        ) from None

    except (
        httpx.RequestError,
        ValueError,
    ):

        raise ScientificSearchError(
            "Scientific provider unavailable "
            "or returned invalid data"
        ) from None

    finally:

        REQUEST_SLOTS.release()


def search_scientific_evidence(
    query,
    limit=5,
    evidence_filter="any",
    from_year=None,
):

    query = normalise_query(query)

    if (
        type(limit) is not int
        or not 1 <= limit <= MAX_RESULTS
    ):

        raise ValueError(
            "Invalid scientific result limit"
        )

    provider_query = build_query(
        query,
        evidence_filter,
        from_year,
    )

    cache_key = (
        provider_query,
        limit,
    )

    cached = SCIENCE_CACHE.get(
        cache_key
    )

    if cached is not None:

        cached["cache_hit"] = True

        return cached

    results = []

    provider = None

    provider_attempts = []

    successful_search = False

    if europe_pmc_available():

        try:

            response = request_europe_pmc(
                provider_query,
                min(
                    MAX_CANDIDATES,
                    limit * 5,
                ),
            )

            result_list = response.get(
                "resultList"
            )

            if not isinstance(
                result_list,
                dict,
            ):

                raise ScientificSearchError(
                    "Missing scientific result list"
                )

            raw_records = result_list.get(
                "result"
            )

            if not isinstance(
                raw_records,
                list,
            ):

                raise ScientificSearchError(
                    "Invalid scientific result list"
                )

            records = []

            for raw_record in raw_records[
                :MAX_CANDIDATES
            ]:

                record = normalise_europe_pmc_record(
                    raw_record
                )

                if record is not None:

                    records.append(record)

            results = rank_and_deduplicate(
                records,
                limit,
            )

            successful_search = True

            provider = "Europe PMC"

            provider_attempts.append({
                "provider": "Europe PMC",
                "status": (
                    "success"
                    if results
                    else "no_usable_results"
                ),
            })

        except ScientificSearchError as error:

            mark_europe_pmc_unavailable()

            LOGGER.warning(
                "Europe PMC unavailable: %s",
                str(error),
            )

            provider_attempts.append({
                "provider": "Europe PMC",
                "status": "unavailable",
            })

    else:

        provider_attempts.append({
            "provider": "Europe PMC",
            "status": "cooldown",
        })

    if not results:

        try:

            results = search_pubmed(
                query=query,
                limit=limit,
                evidence_filter=evidence_filter,
                from_year=from_year,
            )

            successful_search = True

            provider = "PubMed"

            provider_attempts.append({
                "provider": "PubMed",
                "status": (
                    "success"
                    if results
                    else "no_usable_results"
                ),
            })

        except PubMedSearchError as error:

            LOGGER.warning(
                "PubMed unavailable: %s",
                str(error),
            )

            provider_attempts.append({
                "provider": "PubMed",
                "status": "unavailable",
            })

    if not successful_search:

        return {
            "status": "unavailable",

            "query": query,

            "provider": None,

            "provider_attempts": provider_attempts,

            "results": [],

            "count": 0,

            "cache_hit": False,

            "limitations": [
                "External scientific retrieval failed.",
                "Do not claim that external evidence "
                "was successfully retrieved.",
            ],
        }

    result = {
        "status": (
            "success"
            if results
            else "no_usable_results"
        ),

        "query": query,

        "provider": provider,

        "provider_attempts": provider_attempts,

        "source_collection": "MED",

        "evidence_filter": evidence_filter,

        "retrieved_at": datetime.now(
            timezone.utc
        ).isoformat(),

        "results": results,

        "count": len(results),

        "cache_hit": False,

        "limitations": [
            "This is a targeted literature search, "
            "not a systematic review.",

            "Publication type is not a verified "
            "assessment of methodological quality.",

            "Only retrieved abstracts and metadata "
            "have been examined.",

            "Full-text availability does not mean "
            "the full text has been read.",

            "Retraction status has not been "
            "independently verified.",

            "No results does not establish "
            "absence of scientific evidence.",

            "Consider population, intervention, "
            "outcomes and individual applicability.",
        ],
    }

    # Do not cache provider failures or empty searches.

    if results:

        SCIENCE_CACHE.set(
            cache_key,
            result,
        )

    return result