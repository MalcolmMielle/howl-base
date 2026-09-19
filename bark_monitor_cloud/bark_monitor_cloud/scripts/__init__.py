"""Command-line entry points for bark-monitor-cloud.

The library (routers, store, bot class) stays import-only; every
runnable lives here:

- ``serve`` — run the API server:
  ``python -m bark_monitor_cloud.scripts.serve``
- ``matrix_bot`` — run the cloud Matrix bot:
  ``python -m bark_monitor_cloud.scripts.matrix_bot``
- ``seed_demo_data`` — fill a running server with demo data (dev)
"""
