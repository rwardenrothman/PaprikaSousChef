# Paprika Sous Chef

An MCP (Model Context Protocol) server for Paprika Recipe Manager 3.

This server allows LLMs (like Claude or others supporting MCP) to interact with your local Paprika database to read recipes, check your pantry, view meal plans, and see your grocery list.

## Features

### Resources (Read-Only)
*   `paprika://pantry/inventory`: List all items currently in stock in your pantry.
*   `paprika://meals/upcoming`: View upcoming meals on your meal plan.
*   `paprika://groceries/list`: View your active grocery list (unpurchased items).
*   `paprika://categories/list`: List all recipe categories.
*   `paprika://meal_types/list`: List all meal types (Breakfast, Lunch, Dinner, etc.) and their UIDs.
*   `paprika://recipes/{uid}`: Get the full details of a specific recipe by its UID.

### Tools
*   `search_recipes`: Search your recipe collection by name or ingredient. Supports filtering by category.
*   `get_recipe_details`: Retrieve full details for a recipe (useful if the LLM needs to "read" a recipe found via search).
*   `get_meal_history`: Get meal history for a specific date range or number of days back.
*   `add_meal_to_plan`: Add a meal (recipe or note) to your meal plan. **(Experimental)**
*   `add_grocery_item`: Add an item to your grocery list. **(Experimental)**
*   `semantic_search`: Search for recipes using natural language (e.g., "cozy winter dinner"). **(Requires extra dependencies)**
*   `index_recipes`: Re-index all recipes for semantic search. **(Requires extra dependencies)**

## Prerequisites

*   **Paprika Recipe Manager 3** installed on your machine (Windows or macOS).
*   **Python 3.12+**
*   **uv** (recommended) or `pip`

## Installation

1.  Clone this repository.
2.  Install dependencies:
    ```bash
    pip install .
    # OR using uv
    uv pip install .
    ```

### Optional: Semantic Search

To enable semantic search features, install the optional dependencies:

```bash
pip install ".[vector]"
# OR manually
pip install chromadb sentence-transformers
```

## Configuration

The server attempts to automatically locate your Paprika database at the default location for your OS:
*   **Windows**: `%AppData%\Local\Paprika Recipe Manager 3\Database\Paprika.sqlite`

If your database is in a different location, set the `PAPRIKA_DB_PATH` environment variable:

```bash
export PAPRIKA_DB_PATH="/path/to/your/Paprika.sqlite"
```

## Safety & Limitations

*   **Automatic Backups**: The server automatically creates a daily backup of your `Paprika.sqlite` file in a `backups/` subdirectory before the first access of the day. It keeps the 10 most recent backups.
*   **Sync Integrity**: The write tools (`add_meal_to_plan`, `add_grocery_item`) attempt to generate a valid `sync_hash` using your local `SyncToken`. This mimics the behavior of the official app to allow changes to sync to the cloud. However, this is reverse-engineered logic and may not be perfect. **Backup your database before extensive use.**
*   **Database Locking**: SQLite is a single-file database. Avoid running heavy queries or batch writes while actively syncing or editing in the Paprika app to prevent locking errors.

## License

MIT
