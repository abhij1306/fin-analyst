"""Intake (docs/product.md, "Loading a folder"): `fin ingest <co> [<file or folder>]`.

- `walk.py`: walks a folder and its sub-folders, unpacks .zip archives and names each file's kind;
  a file whose size and time are unchanged since the last run is not read again.
- `kinds.py`: a file's kind from its content, or why fin does not load it and the one next step.
- `unpack.py`: unpacks a .zip archive into its own new folder, or refuses it with nothing written.
- `store.py`: what fin remembers of each file (`intake_files`), and what is not loaded yet.
- `load.py`: loads what is new, in an order the checks between files need.
- `report.py`: the short summary, in text and as JSON.
"""
