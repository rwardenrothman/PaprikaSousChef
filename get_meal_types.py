import os
import json
import logging
from paprika_sous_chef.server import PaprikaDatabase

# Configure logging
logging.basicConfig(level=logging.ERROR)

# Configuration
DEFAULT_DB_PATH = os.path.expandvars(r"%LocalAppData%\Paprika Recipe Manager 3\Database\Paprika.sqlite")
PAPRIKA_DB_PATH = os.environ.get("PAPRIKA_DB_PATH", DEFAULT_DB_PATH)

# Ensure path is expanded
if "%LocalAppData%" in PAPRIKA_DB_PATH:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        PAPRIKA_DB_PATH = PAPRIKA_DB_PATH.replace("%LocalAppData%", local_app_data)

def main():
    if not os.path.exists(PAPRIKA_DB_PATH):
        print(f"Error: Database not found at {PAPRIKA_DB_PATH}")
        return

    db = PaprikaDatabase(PAPRIKA_DB_PATH)
    types = db.get_meal_types()
    print(json.dumps(types, indent=2))

if __name__ == "__main__":
    main()
