"""Limits for verification imports and exports, in one place (see docs/09)."""
from __future__ import annotations

MAX_FILE = 20 * 1024 * 1024  # bytes of an uploaded results, test-case or CI file
MAX_RESULT_ROWS = 5000  # rows of one offline results import (= selection.MAX_RECORDS)
MAX_CASES = 20_000  # test cases of one test-case file or export (= io.tabular.MAX_ROWS)
MAX_STEP_ROWS = 50_000  # step rows of one test-case file or export (= verification.export.MAX_STEP_ROWS)
MAX_PREVIEW = 1000  # rows listed in a preview response (the counts are complete)
MAX_RUN_PDF = 2000  # records of a run in the PDF report

# CI result files (verification/ci): one parser loop for every XML format, a node count for JSON
MAX_XML_ELEMENTS = 500_000  # start tags; 20 MB of <a/> would otherwise build ~5 million elements
MAX_XML_DEPTH = 100
MAX_JSON_NODES = 1_000_000  # objects and arrays (counted on the raw bytes, before json.loads builds them)
