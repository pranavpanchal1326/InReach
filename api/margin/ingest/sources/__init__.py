"""One module per source — doc 04's "a new source is a file, not a refactor".

Each module defines its parser, its contract and its `run`, then calls
`margin.ingest.register`. Nothing here imports anything from another source
module: a source that needs another source's output reads it from the database,
which is §7.1's one architectural rule applied to ingestion.
"""
