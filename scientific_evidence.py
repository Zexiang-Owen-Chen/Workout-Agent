import re

from datetime import datetime, timezone
from html import unescape
from urllib.parse import quote


MAX_TITLE_LENGTH = 500
MAX_ABSTRACT_LENGTH = 4000


def clean_text(value, limit):

    if not isinstance(value, str):
        return None

    value = unescape(value)

    value = re.sub(
        r"<[^>]*>",
        " ",
        value,
    )

    value = " ".join(value.split())

    return value[:limit] or None


def classify_evidence(publication_types):

    types = {
        value.strip().casefold()

        for value in publication_types

        if isinstance(value, str)
    }

    if any(
        "retract" in value
        or "expression of concern" in value

        for value in types
    ):

        return "excluded_publication"

    if types & {
        "practice guideline",
        "guideline",
        "consensus development conference",
    }:

        return "guideline_or_consensus"

    if "network meta-analysis" in types:

        return "network_meta_analysis"

    if "meta-analysis" in types:

        return "meta_analysis"

    if "systematic review" in types:

        return "systematic_review"

    if "randomized controlled trial" in types:

        return "randomized_controlled_trial"

    if "clinical trial" in types:

        return "clinical_trial"

    if types & {
        "observational study",
        "comparative study",
    }:

        return "observational_or_comparative"

    if "review" in types:

        return "review"

    if "preprint" in types:

        return "preprint"

    if "case reports" in types:

        return "case_report"

    return "other_or_unknown"


EVIDENCE_PRIORITY = {

    "guideline_or_consensus": 6,

    "network_meta_analysis": 6,

    "meta_analysis": 6,

    "systematic_review": 6,

    "randomized_controlled_trial": 5,

    "clinical_trial": 4,

    "observational_or_comparative": 3,

    "review": 2,

    "other_or_unknown": 1,

    "case_report": 1,

    "preprint": 0,

    "excluded_publication": -1,
}


def normalise_doi(value):

    if not isinstance(value, str):
        return None

    value = value.strip()

    if len(value) > 500:
        return None

    if not re.fullmatch(
        r"10\.\d{4,9}/[^\s<>]+",
        value,
    ):

        return None

    return value


def normalise_pmid(value):

    if value is None:
        return None

    value = str(value).strip()

    if not re.fullmatch(
        r"[0-9]{1,12}",
        value,
    ):

        return None

    return value


def normalise_pmcid(value):

    if not isinstance(value, str):
        return None

    value = value.strip().upper()

    if not re.fullmatch(
        r"PMC[0-9]{1,12}",
        value,
    ):

        return None

    return value


def build_source_links(
    pmid=None,
    pmcid=None,
    doi=None,
):

    links = {}

    pmid = normalise_pmid(pmid)

    pmcid = normalise_pmcid(pmcid)

    doi = normalise_doi(doi)

    if pmid:

        links["pubmed"] = (
            "https://pubmed.ncbi.nlm.nih.gov/"
            + pmid
            + "/"
        )

    if pmcid:

        links["full_text"] = (
            "https://pmc.ncbi.nlm.nih.gov/articles/"
            + pmcid
            + "/"
        )

    if doi:

        links["doi"] = (
            "https://doi.org/"
            + quote(doi, safe="/")
        )

    return links


def normalise_europe_pmc_record(record):

    if not isinstance(record, dict):
        return None

    title = clean_text(
        record.get("title"),
        MAX_TITLE_LENGTH,
    )

    if not title:
        return None

    pmid = normalise_pmid(
        record.get("pmid")
    )

    pmcid = normalise_pmcid(
        record.get("pmcid")
    )

    doi = normalise_doi(
        record.get("doi")
    )

    links = build_source_links(
        pmid,
        pmcid,
        doi,
    )

    if not links:
        return None

    publication_data = record.get(
        "pubTypeList"
    ) or {}

    if not isinstance(
        publication_data,
        dict,
    ):

        publication_data = {}

    publication_types = publication_data.get(
        "pubType",
        [],
    )

    if isinstance(
        publication_types,
        str,
    ):

        publication_types = [
            publication_types
        ]

    if not isinstance(
        publication_types,
        list,
    ):

        publication_types = []

    publication_types = [
        value[:200]

        for value in publication_types

        if isinstance(value, str)
    ][:20]

    evidence_type = classify_evidence(
        publication_types
    )

    if evidence_type == "excluded_publication":

        return None

    abstract = clean_text(
        record.get("abstractText"),
        MAX_ABSTRACT_LENGTH,
    )

    journal_data = record.get(
        "journalInfo"
    ) or {}

    if not isinstance(
        journal_data,
        dict,
    ):

        journal_data = {}

    journal = journal_data.get(
        "journal"
    ) or {}

    if not isinstance(journal, dict):

        journal = {}

    journal_name = clean_text(
        record.get("journalTitle")
        or journal.get("title"),
        300,
    )

    year = str(
        record.get("pubYear") or ""
    )

    year = (
        int(year)
        if re.fullmatch(r"[0-9]{4}", year)
        else None
    )

    return {
        "title": title,

        "authors": clean_text(
            record.get("authorString"),
            500,
        ),

        "journal": journal_name,

        "publication_year": year,

        "publication_types":
            publication_types,

        "evidence_type": evidence_type,

        "abstract": abstract,

        "pmid": pmid,

        "pmcid": pmcid,

        "doi": doi,

        "links": links,

        "retrieved_content": (
            "abstract"
            if abstract
            else "bibliographic_metadata_only"
        ),

        "full_text_read": False,

        "quality_assessed": False,

        "retraction_status_verified": False,

        "retrieval_provider": "Europe PMC",
    }


def calculate_ranking_score(
    record,
    provider_rank,
):

    current_year = datetime.now(
        timezone.utc
    ).year

    relevance_score = (
        60 / (1 + provider_rank / 8)
    )

    evidence_score = (
        EVIDENCE_PRIORITY.get(
            record["evidence_type"],
            0,
        ) * 4
    )

    abstract_score = (
        8
        if record.get("abstract")
        else 0
    )

    publication_year = record.get(
        "publication_year"
    )

    recency_score = 0

    if (
        type(publication_year) is int
        and 1900 <= publication_year <= current_year
    ):

        age = current_year - publication_year

        recency_score = max(
            0,
            5 - age * 0.25,
        )

    return (
        relevance_score
        + evidence_score
        + abstract_score
        + recency_score
    )


def get_identifiers(record):

    return {
        prefix + str(value).casefold()

        for prefix, value in (
            ("doi:", record.get("doi")),
            ("pmid:", record.get("pmid")),
            ("pmcid:", record.get("pmcid")),
        )

        if value
    }


def rank_and_deduplicate(records, limit):

    candidates = []

    for provider_rank, record in enumerate(
        records
    ):

        if record.get("evidence_type") in {
            "excluded_publication",
            "retracted_or_retraction_notice",
        }:

            continue

        candidate = dict(record)

        candidate["provider_rank"] = (
            provider_rank + 1
        )

        candidate["ranking_score"] = round(
            calculate_ranking_score(
                candidate,
                provider_rank,
            ),
            3,
        )

        candidates.append(candidate)

    candidates.sort(
        key=lambda record:
            record["ranking_score"],

        reverse=True,
    )

    seen = set()

    results = []

    for record in candidates:

        identifiers = get_identifiers(
            record
        )

        if not identifiers:

            continue

        if identifiers & seen:

            seen.update(identifiers)

            continue

        seen.update(identifiers)

        results.append(record)

        if len(results) >= limit:

            break

    return results