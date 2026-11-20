"""The ASGI entry point.

`create_app()` lives in `main.py`; importing that module must not open the development
database, or a test run (which imports it) would write to the live file at the same time
as the server. Uvicorn loads this module instead.
"""
from app.api.main import create_app

app = create_app()
