import ast
import shutil

from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parent

BACKUP = ROOT.parent / (
    "workout_stage18_fallback_backup_"
    + datetime.now().strftime(
        "%Y%m%d_%H%M%S"
    )
)

filename = ROOT / "scientific_search.py"

content = filename.read_text(
    encoding="utf-8-sig"
)


def replace_once(old, new):

    global content

    if content.count(old) != 1:

        raise RuntimeError(
            "Unexpected source structure: "
            + old[:100]
        )

    content = content.replace(
        old,
        new,
        1,
    )


replace_once(
    "import threading",

    """import threading
import time
import logging

from pubmed_search import (
    search_pubmed,
    PubMedSearchError,
)""",
)


replace_once(
    "MAX_CONCURRENT_REQUESTS = 2",

    """MAX_CONCURRENT_REQUESTS = 2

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
""",
)


start = content.index(
    "    try:\n\n"
    "        response = request_europe_pmc("
)

end = content.index(
    "    result = {\n"
    '        "status": (',
    start,
)


content = (
    content[:start]

    + '''    results = []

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

'''

    + content[end:]
)


replace_once(
    '        "provider": "Europe PMC",\n\n'
    '        "source_collection": "MED",',

    '        "provider": provider,\n\n'
    '        "provider_attempts": provider_attempts,\n\n'
    '        "source_collection": "MED",',
)


policy_file = ROOT / "scientific_policy.py"

policy_content = policy_file.read_text(
    encoding="utf-8-sig"
)

policy_content += '''

SCIENTIFIC_EVIDENCE_POLICY += """

SCIENTIFIC PROVIDER RESILIENCE

Scientific retrieval may use Europe PMC or PubMed.

Use the actual provider and source identifiers
returned by the search tool.

A provider failure does not establish that
scientific evidence is unavailable everywhere.

If a fallback provider returns valid evidence,
reason from that evidence normally.

Never present a failed retrieval as successful.

"""
'''


tool_file = ROOT / "agent_science_tools.py"

tool_content = tool_file.read_text(
    encoding="utf-8-sig"
)

tool_content = tool_content.replace(
    '"by Europe PMC, including PubMed records. "',

    '"by Europe PMC or PubMed. "',
)


changes = {
    filename: content,

    policy_file: policy_content,

    tool_file: tool_content,
}


for path, source in changes.items():

    ast.parse(
        source,
        filename=str(path),
    )


BACKUP.mkdir(
    parents=True,
    exist_ok=False,
)


for path in changes:

    shutil.copy2(
        path,
        BACKUP / path.name,
    )


try:

    for path, source in changes.items():

        path.write_text(
            source,
            encoding="utf-8",
        )

        print("UPDATED:", path.name)

except Exception:

    for path in changes:

        shutil.copy2(
            BACKUP / path.name,
            path,
        )

    raise


print()
print("PUBMED FALLBACK UPGRADE SUCCESS")
print("Backup:", BACKUP)
print("Database unchanged")