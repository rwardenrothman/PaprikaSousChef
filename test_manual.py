import os
import json
import logging
from paprika_sous_chef.server import PaprikaDatabase, PAPRIKA_DB_PATH

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("test_manual")

def test_db():
    # Determine which DB to use
    db_path = PAPRIKA_DB_PATH
    if not os.path.exists(db_path):
        logger.error(f"No database found at {db_path}")
        return

    db = PaprikaDatabase(db_path)

    print("--- Testing Pantry Inventory ---")
    try:
        pantry = db.get_pantry_inventory()
        print(f"Found {len(pantry)} items in pantry.")
        if pantry:
            print(f"Sample: {pantry[0]}")
    except Exception as e:
        logger.error(f"Pantry error: {e}")

    print("\n--- Testing Recipe Search ---")
    try:
        # Search for something generic like "chicken" or just list first few if empty
        results = db.search_recipes("chicken", limit=3)
        print(f"Found {len(results)} recipes matching 'chicken'.")
        for r in results:
            print(f" - {r['name']} ({r['uid']})")
    except Exception as e:
        logger.error(f"Search error: {e}")

    print("\n--- Testing Meal History ---")
    try:
        history = db.get_past_meals(days=7)
        print(f"Found {len(history)} meals in the last 7 days.")
        if history:
            print(f"Sample: {history[0]}")
    except Exception as e:
        logger.error(f"History error: {e}")

    print("\n--- Testing Meal Types ---")
    try:
        types = db.get_meal_types()
        print(f"Found {len(types)} meal types.")
        for t in types:
            print(f" - {t['name']} ({t['uid']})")
    except Exception as e:
        logger.error(f"Meal types error: {e}")

if __name__ == "__main__":
    test_db()
