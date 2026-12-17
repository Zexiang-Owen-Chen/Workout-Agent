import json
import re
import threading
import time

from datetime import datetime, timezone
from xml.etree import ElementTree as ET

import httpx

from scientific_evidence import (
    normalise_europe_pmc_record,
    rank_and_deduplicate,
)


PUBMED_BASE_URL = (
    "https://eutils.ncbi.nlm.nih.gov/"
    "entrez/eutils/"
)

MAX_RESPONSE_BYTES = 5_000_000

REQUEST_TIMEOUT = 10

MIN_REQUEST_INTERVAL = 0.4

REQUEST_LOCK = threading.Lock()

LAST_REQUEST_TIME = 0.0


class PubMedSearchError(RuntimeError):

    pass


PUBMED_FILTERS = {
    "any": None,

    "reviews": (
        '("Systematic Review"[Publication Type] '
        'OR "Meta-Analysis"[Publication Type])'
    ),

    "guidelines": (
        '("Guideline"[Publication Type] '
        'OR "Practice Guideline"[Publication Type])'
    ),

    "trials": (
        '("Randomized Controlled Trial"[Publication Type] '
        'OR "Clinical Trial"[Publication Type])'
    ),
}


def build_pubmed_query(
    query,
    evidence_filter="any",
    from_year=None,
):

    if evidence_filter not in PUBMED_FILTERS:

        raise ValueError(
            "Invalid PubMed evidence filter"
        )

    terms = re.sub(
        r"[^\w\s-]",
        " ",
        query,
    )

    terms = " ".join(
        term

        for term in terms.split()

        if term.casefold() not in {
            "and",
            "or",
            "not",
        }
    )

    if not terms:

        raise ValueError(
            "Empty PubMed query"
        )

    clauses = [
        "(" + terms + ")"
    ]

    evidence_clause = PUBMED_FILTERS[
        evidence_filter
    ]

    if evidence_clause:

        clauses.append(
            evidence_clause
        )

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
            f'("{from_year}/01/01"[Date - Publication] '
            f': "{current_year}/12/31"[Date - Publication])'
        )

    clauses.append(
        'NOT "Retracted Publication"[Publication Type]'
    )

    clauses.append(
        'NOT "Retraction of Publication"[Publication Type]'
    )

    return " AND ".join(clauses).replace(" AND NOT ", " NOT ")


def request_pubmed(endpoint, params):

    global LAST_REQUEST_TIME

    if endpoint not in {
        "esearch.fcgi",
        "efetch.fcgi",
    }:

        raise ValueError(
            "Unsupported PubMed endpoint"
        )

    if not REQUEST_LOCK.acquire(
        timeout=15
    ):

        raise PubMedSearchError(
            "PubMed request queue is busy"
        )

    try:

        elapsed = (
            time.monotonic()
            - LAST_REQUEST_TIME
        )

        if elapsed < MIN_REQUEST_INTERVAL:

            time.sleep(
                MIN_REQUEST_INTERVAL - elapsed
            )

        LAST_REQUEST_TIME = time.monotonic()

        with httpx.Client(
            timeout=REQUEST_TIMEOUT,
            follow_redirects=False,
        ) as client:

            with client.stream(
                "GET",

                PUBMED_BASE_URL + endpoint,

                params={
                    **params,
                    "tool": "WorkoutAgent",
                },

                headers={
                    "User-Agent": "WorkoutAgent/1.0",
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

                        raise PubMedSearchError(
                            "PubMed response too large"
                        )

                return bytes(content)

    except httpx.HTTPStatusError as error:

        raise PubMedSearchError(
            "PubMed HTTP "
            + str(error.response.status_code)
        ) from None

    except httpx.RequestError as error:

        raise PubMedSearchError(
            "PubMed network error: "
            + type(error).__name__
        ) from None

    finally:

        REQUEST_LOCK.release()


def search_pubmed_ids(
    query,
    limit,
):

    content = request_pubmed(
        "esearch.fcgi",

        {
            "db": "pubmed",

            "term": query,

            "retmode": "json",

            "retmax": limit,

            "sort": "relevance",
        },
    )

    try:

        data = json.loads(content)

        result = data["esearchresult"]

        identifiers = result["idlist"]

        if not isinstance(
            identifiers,
            list,
        ):

            raise ValueError(
                "Invalid PubMed identifier list"
            )

        return list(dict.fromkeys(
            str(value)

            for value in identifiers

            if re.fullmatch(
                r"[0-9]{1,12}",
                str(value),
            )
        ))[:limit]

    except (
        ValueError,
        KeyError,
        TypeError,
    ):

        raise PubMedSearchError(
            "Invalid PubMed search response"
        ) from None


def element_text(element):

    if element is None:

        return None

    value = " ".join(
        "".join(
            element.itertext()
        ).split()
    )

    return value or None


def parse_pubmed_article(record):

    citation = record.find(
        "MedlineCitation"
    )

    if citation is None:

        return None

    article = citation.find(
        "Article"
    )

    if article is None:

        return None

    pmid = element_text(
        citation.find("PMID")
    )

    title = element_text(
        article.find("ArticleTitle")
    )

    publication_types = [
        element_text(element)

        for element in article.findall(
            "PublicationTypeList/PublicationType"
        )
    ]

    correction_types = {
        element.get("RefType")

        for element in citation.findall(
            "CommentsCorrectionsList/"
            "CommentsCorrections"
        )
    }

    if correction_types & {
        "RetractionIn",
        "RetractionOf",
        "ExpressionOfConcernIn",
        "ExpressionOfConcernFor",
    }:

        return None

    abstract_sections = []

    for section in article.findall(
        "Abstract/AbstractText"
    ):

        text = element_text(section)

        if not text:

            continue

        label = section.get("Label")

        if label:

            text = label + ": " + text

        abstract_sections.append(text)

    authors = []

    for author in article.findall(
        "AuthorList/Author"
    )[:20]:

        collective = element_text(
            author.find("CollectiveName")
        )

        if collective:

            authors.append(collective)

            continue

        last_name = element_text(
            author.find("LastName")
        )

        initials = element_text(
            author.find("Initials")
        )

        name = " ".join(
            value

            for value in (
                last_name,
                initials,
            )

            if value
        )

        if name:

            authors.append(name)

    identifiers = {}

    for identifier in record.findall(
        "PubmedData/ArticleIdList/ArticleId"
    ):

        identifier_type = identifier.get(
            "IdType"
        )

        value = element_text(identifier)

        if identifier_type and value:

            identifiers[
                identifier_type
            ] = value

    publication_year = element_text(
        article.find(
            "Journal/JournalIssue/PubDate/Year"
        )
    )

    if publication_year is None:

        medline_date = element_text(
            article.find(
                "Journal/JournalIssue/"
                "PubDate/MedlineDate"
            )
        )

        if medline_date:

            match = re.search(
                r"\b[0-9]{4}\b",
                medline_date,
            )

            if match:

                publication_year = match.group()

    adapted_record = {
        "title": title,

        "pmid": pmid,

        "pmcid": identifiers.get("pmc"),

        "doi": identifiers.get("doi"),

        "authorString": ", ".join(authors),

        "journalTitle": element_text(
            article.find("Journal/Title")
        ),

        "pubYear": publication_year,

        "abstractText": " ".join(
            abstract_sections
        ),

        "pubTypeList": {
            "pubType": publication_types,
        },
    }

    result = normalise_europe_pmc_record(
        adapted_record
    )

    if result is None:

        return None

    result["retrieval_provider"] = "PubMed"

    result["retraction_metadata_screened"] = True

    return result


def fetch_pubmed_articles(identifiers):

    if not identifiers:

        return []

    if len(identifiers) > 40:

        raise ValueError(
            "Too many PubMed identifiers"
        )

    if any(
        not re.fullmatch(
            r"[0-9]{1,12}",
            value,
        )

        for value in identifiers
    ):

        raise ValueError(
            "Invalid PubMed identifier"
        )

    content = request_pubmed(
        "efetch.fcgi",

        {
            "db": "pubmed",

            "id": ",".join(identifiers),

            "retmode": "xml",
        },
    )

    if b"<!ENTITY" in content.upper():

        raise PubMedSearchError(
            "Unsafe XML entity declaration"
        )

    try:

        root = ET.fromstring(content)

    except ET.ParseError:

        raise PubMedSearchError(
            "Invalid PubMed XML response"
        ) from None

    if root.tag != "PubmedArticleSet":

        raise PubMedSearchError(
            "Unexpected PubMed response structure"
        )

    allowed_identifiers = set(identifiers)

    results = []

    for article in root.findall(
        "PubmedArticle"
    )[:40]:

        result = parse_pubmed_article(
            article
        )

        if (
            result is not None
            and result["pmid"] in allowed_identifiers
        ):

            results.append(result)

    return results


def search_pubmed(
    query,
    limit=5,
    evidence_filter="any",
    from_year=None,
):

    if (
        type(limit) is not int
        or not 1 <= limit <= 8
    ):

        raise ValueError(
            "Invalid PubMed result limit"
        )

    provider_query = build_pubmed_query(
        query,
        evidence_filter,
        from_year,
    )

    identifiers = search_pubmed_ids(
        provider_query,
        min(40, limit * 5),
    )

    records = fetch_pubmed_articles(
        identifiers
    )

    return rank_and_deduplicate(
        records,
        limit,
    )