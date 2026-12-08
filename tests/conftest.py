"""Process-wide test runtime settings applied before module collection."""
import os


# Some V7 modules import Polars during test collection.  Set its startup
# budget before that import so later fixture-level configure_threads(1) calls
# remain deterministic instead of failing after Polars has chosen its default
# pool size.
os.environ.setdefault('POLARS_MAX_THREADS', '1')
