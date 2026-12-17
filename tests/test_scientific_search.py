import json

from xml.etree import ElementTree as ET

import pytest

import scientific_search as search
import scientific_evidence as evidence
import scientific_cache as cache
import pubmed_search as pubmed


def make_record(
    pmid="12345678",
    title="Resistance training systematic review",
    publication_types=None,
    year="2018",
    abstract="Resistance training improved strength.",
):

    if publication_types is None:

        publication_types = [
            "Systematic Review",
            "Meta-Analysis",
        ]

    return {
        "pmid": pmid,

        "title": title,

        "pubYear": year,

        "abstractText": abstract,

        "pubTypeList": {
            "pubType": publication_types,
        },
    }


def normalised_record(**kwargs):

    return evidence.normalise_europe_pmc_record(
        make_record(**kwargs)
    )


@pytest.fixture(autouse=True)
def isolate_search(monkeypatch):

    search.SCIENCE_CACHE.clear()

    monkeypatch.setattr(
        search,
        "EUROPE_PMC_UNAVAILABLE_UNTIL",
        0.0,
    )

    def unexpected_network(*args, **kwargs):

        pytest.fail(
            "Unexpected external network request"
        )

    monkeypatch.setattr(
        search,
        "request_europe_pmc",
        unexpected_network,
    )

    monkeypatch.setattr(
        search,
        "search_pubmed",
        unexpected_network,
    )

    monkeypatch.setattr(
        pubmed,
        "request_pubmed",
        unexpected_network,
    )

    yield

    search.SCIENCE_CACHE.clear()


@pytest.mark.parametrize(
    "publication_types,expected",
    [
        (
            ["Meta-Analysis"],
            "meta_analysis",
        ),
        (
            ["Network Meta-Analysis"],
            "network_meta_analysis",
        ),
        (
            ["Systematic Review"],
            "systematic_review",
        ),
        (
            ["Practice Guideline"],
            "guideline_or_consensus",
        ),
        (
            ["Randomized Controlled Trial"],
            "randomized_controlled_trial",
        ),
        (
            ["Observational Study"],
            "observational_or_comparative",
        ),
        (
            ["Review"],
            "review",
        ),
        (
            ["Preprint"],
            "preprint",
        ),
        (
            ["Case Reports"],
            "case_report",
        ),
        (
            [],
            "other_or_unknown",
        ),
    ],
)
def test_evidence_classification(
    publication_types,
    expected,
):

    assert evidence.classify_evidence(
        publication_types
    ) == expected


@pytest.mark.parametrize(
    "publication_type",
    [
        "Retracted Publication",
        "Retraction of Publication",
        "Expression of Concern",
    ],
)
def test_excluded_publications(
    publication_type,
):

    assert normalised_record(
        publication_types=[
            publication_type,
            "Meta-Analysis",
        ]
    ) is None


def test_missing_identifier_rejected():

    assert normalised_record(
        pmid=None,
    ) is None


def test_missing_title_rejected():

    assert normalised_record(
        title=None,
    ) is None


def test_missing_abstract_not_invented():

    record = normalised_record(
        abstract=None,
    )

    assert record["abstract"] is None

    assert record["retrieved_content"] == (
        "bibliographic_metadata_only"
    )

    assert record["full_text_read"] is False


def test_abstract_does_not_establish_quality():

    record = normalised_record()

    assert record["quality_assessed"] is False

    assert record[
        "retraction_status_verified"
    ] is False


def test_source_links():

    result = evidence.build_source_links(
        pmid="28698222",
        pmcid="PMC5867436",
        doi="10.1136/bjsports-2017-097608",
    )

    assert result["pubmed"] == (
        "https://pubmed.ncbi.nlm.nih.gov/"
        "28698222/"
    )

    assert result["full_text"] == (
        "https://pmc.ncbi.nlm.nih.gov/"
        "articles/PMC5867436/"
    )

    assert result["doi"] == (
        "https://doi.org/"
        "10.1136/bjsports-2017-097608"
    )


def test_invalid_identifiers():

    assert evidence.build_source_links(
        pmid="https://example.com",
        pmcid="../../secret",
        doi="javascript:alert(1)",
    ) == {}


def test_abstract_size_limit():

    record = normalised_record(
        abstract="x" * 10000,
    )

    assert len(record["abstract"]) == 4000


def test_markup_removed():

    assert evidence.clean_text(
        "&lt;b&gt;Strength&lt;/b&gt;",
        100,
    ) == "Strength"


def test_relevance_not_overridden_by_recency():

    relevant = normalised_record(
        pmid="1",
        title="Protein and resistance training in healthy adults",
        year="2018",
    )

    less_relevant = normalised_record(
        pmid="2",
        title="Protein intervention in sarcopenia",
        year="2026",
    )

    result = evidence.rank_and_deduplicate(
        [
            relevant,
            less_relevant,
        ],
        2,
    )

    assert result[0]["pmid"] == "1"


def test_duplicate_pmid_removed():

    record = normalised_record()

    result = evidence.rank_and_deduplicate(
        [
            record,
            dict(record),
        ],
        5,
    )

    assert len(result) == 1


def test_duplicate_doi_removed():

    first = normalised_record(
        pmid="1",
    )

    second = normalised_record(
        pmid="2",
    )

    first["doi"] = "10.1000/example"

    second["doi"] = "10.1000/EXAMPLE"

    assert len(
        evidence.rank_and_deduplicate(
            [first, second],
            5,
        )
    ) == 1


def test_result_limit():

    records = [
        normalised_record(
            pmid=str(index),
        )

        for index in range(1, 11)
    ]

    assert len(
        evidence.rank_and_deduplicate(
            records,
            3,
        )
    ) == 3


@pytest.mark.parametrize(
    "query",
    [
        "",
        "ab",
        "x" * 301,
        "john@example.com",
        "+447700900123",
        "https://example.com",
    ],
)
def test_invalid_queries(query):

    with pytest.raises(ValueError):

        search.normalise_query(query)


def test_query_whitespace_normalised():

    assert search.normalise_query(
        "  muscle   hypertrophy  "
    ) == "muscle hypertrophy"


def test_pubmed_query_exclusion_syntax():

    query = pubmed.build_pubmed_query(
        "resistance training",
        "reviews",
    )

    assert "AND NOT" not in query

    assert (
        'NOT "Retracted Publication"'
        in query
    )

    assert "Meta-Analysis" in query


def test_invalid_year():

    with pytest.raises(ValueError):

        search.build_query(
            "resistance training",
            from_year=1800,
        )


def test_cache_copy_isolation():

    instance = cache.ScientificCache()

    original = {
        "results": [
            {"title": "Original"}
        ]
    }

    instance.set(
        "query",
        original,
    )

    original["results"][0]["title"] = (
        "Modified"
    )

    retrieved = instance.get("query")

    assert retrieved["results"][0][
        "title"
    ] == "Original"

    retrieved["results"][0]["title"] = (
        "Modified again"
    )

    assert instance.get("query")[
        "results"
    ][0]["title"] == "Original"


def test_cache_capacity():

    instance = cache.ScientificCache(
        max_entries=2,
    )

    instance.set("a", 1)

    instance.set("b", 2)

    instance.set("c", 3)

    assert instance.get("a") is None

    assert instance.get("b") == 2

    assert instance.get("c") == 3


def test_cache_expiry(monkeypatch):

    clock = [100.0]

    monkeypatch.setattr(
        cache.time,
        "monotonic",
        lambda: clock[0],
    )

    instance = cache.ScientificCache(
        ttl=10,
    )

    instance.set("query", 1)

    clock[0] = 109.0

    assert instance.get("query") == 1

    clock[0] = 110.0

    assert instance.get("query") is None


def test_europe_pmc_success(monkeypatch):

    monkeypatch.setattr(
        search,
        "request_europe_pmc",

        lambda *args: {
            "resultList": {
                "result": [
                    make_record()
                ]
            }
        },
    )

    result = search.search_scientific_evidence(
        "resistance training"
    )

    assert result["status"] == "success"

    assert result["provider"] == "Europe PMC"

    assert result["count"] == 1


def test_successful_search_cached(monkeypatch):

    calls = []

    def request(*args):

        calls.append(args)

        return {
            "resultList": {
                "result": [
                    make_record()
                ]
            }
        }

    monkeypatch.setattr(
        search,
        "request_europe_pmc",
        request,
    )

    first = search.search_scientific_evidence(
        "resistance training"
    )

    second = search.search_scientific_evidence(
        "resistance training"
    )

    assert first["cache_hit"] is False

    assert second["cache_hit"] is True

    assert len(calls) == 1


def test_pubmed_fallback(monkeypatch):

    def unavailable(*args):

        raise search.ScientificSearchError(
            "HTTP 503"
        )

    record = normalised_record()

    record["retrieval_provider"] = "PubMed"

    monkeypatch.setattr(
        search,
        "request_europe_pmc",
        unavailable,
    )

    monkeypatch.setattr(
        search,
        "search_pubmed",
        lambda **kwargs: [record],
    )

    result = search.search_scientific_evidence(
        "resistance training"
    )

    assert result["status"] == "success"

    assert result["provider"] == "PubMed"

    assert result["provider_attempts"][0][
        "status"
    ] == "unavailable"

    assert not search.europe_pmc_available()


def test_provider_cooldown(monkeypatch):

    search.mark_europe_pmc_unavailable()

    monkeypatch.setattr(
        search,
        "search_pubmed",
        lambda **kwargs: [
            normalised_record()
        ],
    )

    result = search.search_scientific_evidence(
        "resistance training"
    )

    assert result["provider_attempts"][0][
        "status"
    ] == "cooldown"


def test_both_providers_unavailable(monkeypatch):

    def europe_error(*args):

        raise search.ScientificSearchError(
            "HTTP 503"
        )

    def pubmed_error(**kwargs):

        raise pubmed.PubMedSearchError(
            "HTTP 503"
        )

    monkeypatch.setattr(
        search,
        "request_europe_pmc",
        europe_error,
    )

    monkeypatch.setattr(
        search,
        "search_pubmed",
        pubmed_error,
    )

    result = search.search_scientific_evidence(
        "resistance training"
    )

    assert result["status"] == "unavailable"

    assert result["results"] == []

    assert result["count"] == 0


def test_empty_results_not_cached(monkeypatch):

    calls = []

    def request(*args):

        calls.append(args)

        return {
            "resultList": {
                "result": []
            }
        }

    monkeypatch.setattr(
        search,
        "request_europe_pmc",
        request,
    )

    monkeypatch.setattr(
        search,
        "search_pubmed",
        lambda **kwargs: [],
    )

    for _ in range(2):

        result = search.search_scientific_evidence(
            "resistance training"
        )

        assert result["status"] == (
            "no_usable_results"
        )

    assert len(calls) == 2


def test_pubmed_id_parsing(monkeypatch):

    response = {
        "esearchresult": {
            "idlist": [
                "123",
                "456",
                "123",
                "invalid",
            ]
        }
    }

    monkeypatch.setattr(
        pubmed,
        "request_pubmed",

        lambda *args: json.dumps(
            response
        ).encode(),
    )

    assert pubmed.search_pubmed_ids(
        "resistance training",
        5,
    ) == ["123", "456"]


PUBMED_XML = """
<PubmedArticleSet>
    <PubmedArticle>
        <MedlineCitation>
            <PMID>12345678</PMID>
            <Article>
                <ArticleTitle>
                    Resistance training study
                </ArticleTitle>
                <Journal>
                    <Title>Test Journal</Title>
                    <JournalIssue>
                        <PubDate>
                            <Year>2024</Year>
                        </PubDate>
                    </JournalIssue>
                </Journal>
                <Abstract>
                    <AbstractText Label="RESULTS">
                        Strength increased.
                    </AbstractText>
                </Abstract>
                <PublicationTypeList>
                    <PublicationType>
                        Systematic Review
                    </PublicationType>
                </PublicationTypeList>
            </Article>
        </MedlineCitation>
        <PubmedData>
            <ArticleIdList>
                <ArticleId IdType="doi">
                    10.1000/example
                </ArticleId>
            </ArticleIdList>
        </PubmedData>
    </PubmedArticle>
</PubmedArticleSet>
"""


def test_pubmed_xml_parsing(monkeypatch):

    monkeypatch.setattr(
        pubmed,
        "request_pubmed",
        lambda *args: PUBMED_XML.encode(),
    )

    results = pubmed.fetch_pubmed_articles(
        ["12345678"]
    )

    assert len(results) == 1

    record = results[0]

    assert record["pmid"] == "12345678"

    assert record["publication_year"] == 2024

    assert record["abstract"] == (
        "RESULTS: Strength increased."
    )

    assert record["retrieval_provider"] == (
        "PubMed"
    )

    assert record["full_text_read"] is False


def test_unrequested_pubmed_article_rejected(
    monkeypatch,
):

    monkeypatch.setattr(
        pubmed,
        "request_pubmed",
        lambda *args: PUBMED_XML.encode(),
    )

    assert pubmed.fetch_pubmed_articles(
        ["99999999"]
    ) == []


def test_invalid_xml_rejected(monkeypatch):

    monkeypatch.setattr(
        pubmed,
        "request_pubmed",
        lambda *args: b"<invalid",
    )

    with pytest.raises(
        pubmed.PubMedSearchError
    ):

        pubmed.fetch_pubmed_articles(
            ["12345678"]
        )


def test_unsafe_xml_rejected(monkeypatch):

    monkeypatch.setattr(
        pubmed,
        "request_pubmed",
        lambda *args: (
            b'<!DOCTYPE x [<!ENTITY a "unsafe">]>'
            b'<x>&a;</x>'
        ),
    )

    with pytest.raises(
        pubmed.PubMedSearchError
    ):

        pubmed.fetch_pubmed_articles(
            ["12345678"]
        )


@pytest.mark.parametrize(
    "correction_type",
    [
        "RetractionIn",
        "RetractionOf",
        "ExpressionOfConcernIn",
        "ExpressionOfConcernFor",
    ],
)
def test_pubmed_correction_screening(
    correction_type,
):

    root = ET.fromstring(PUBMED_XML)

    record = root.find("PubmedArticle")

    citation = record.find(
        "MedlineCitation"
    )

    corrections = ET.SubElement(
        citation,
        "CommentsCorrectionsList",
    )

    ET.SubElement(
        corrections,
        "CommentsCorrections",

        {
            "RefType": correction_type
        },
    )

    assert pubmed.parse_pubmed_article(
        record
    ) is None