# Copyright (C) 2026 PokerPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
import os

# Resolve paths relative to the backend/ directory so imports work
# regardless of the cwd uvicorn is launched from.
BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
