"""Pluggable data-source adapters (G1-A).

Each adapter turns an external source into the project's standard sample format
(panel.csv + panel.json) plus a per-value provenance file, so snapshots, metrics,
tasks and offline replay stay unchanged whatever the source is.
"""
