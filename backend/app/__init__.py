import os

# Resolve paths relative to the backend/ directory so imports work
# regardless of the cwd uvicorn is launched from.
BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
