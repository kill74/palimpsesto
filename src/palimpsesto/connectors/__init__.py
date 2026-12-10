"""Document source connectors: currently SharePoint via Microsoft Graph only.

This package holds the transport-facing half of every external source --
``graph`` (the allow-listed, retrying Graph HTTP client) and
``sharepoint`` (delta normalisation plus resumable sync state). It
deliberately re-exports nothing: callers import the submodule they need,
so importing a connector never pulls in another source's machinery by
accident. Ingestion itself lives in ``palimpsesto.ingest``; connectors
only supply bytes, metadata and sync progress to it.
"""
