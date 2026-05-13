"""Stage 2 — Excel batch processor.

Public entrypoint:
    from excel_processor import run_batch
    run_batch(input_dir, output_dir, mappings_dir)
"""

from excel_processor.runner import run_batch

__all__ = ["run_batch"]
