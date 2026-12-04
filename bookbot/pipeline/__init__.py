"""The ingestion pipeline standard.

A source is config (sources.py). The runner decides what is due from the log of good runs (due.py), so a missed run
needs no special case. The schedule files are generated from the config (schedule.py). No part calls a model.
"""
