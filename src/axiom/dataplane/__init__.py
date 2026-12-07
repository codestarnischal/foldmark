"""Canonical, point-in-time market and account data for AXIOM.

``events`` defines the typed records, ``store`` keeps them append-only with versions, and
``views`` answers point-in-time questions (latest value as of a time, joins, corporate-action
adjustments, coverage, FX conversion, reconciliation). Providers translate source payloads into
these records and never decide anything themselves.
"""
