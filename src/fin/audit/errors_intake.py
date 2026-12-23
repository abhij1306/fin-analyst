"""The error class of loading a folder (E814; fin.intake; the table is in docs/errors.md),
re-exported by `fin.audit.errors`."""

from fin.audit.errors import FinError


class IntakeFolderInvalid(FinError):
    """E814. `fin ingest`: the folder given holds the data folder (fin would load its own files).
    Nothing written."""

    code = "E814"
