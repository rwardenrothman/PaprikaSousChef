import asyncio
import glob
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import uuid
from datetime import date
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

from mcp.server import Server
from mcp.server.stdio import stdio_server
import mcp.types as types

# Configure logging
logging.basicConfig(level=logging.INFO, stream=sys.stderr)
logger = logging.getLogger("paprika-mcp")

# Optional imports for vector search
VECTOR_SEARCH_AVAILABLE = False
# We will check availability later to speed up startup
if os.environ.get("ENABLE_VECTOR_SEARCH") == "true":
    VECTOR_SEARCH_AVAILABLE = True

# Configuration
# Default to the standard Windows path for Paprika v3, but allow override via env var
# Note: Paprika stores data in LocalAppData, not Roaming.
DEFAULT_DB_PATH = os.path.expandvars(
    r"%LocalAppData%\Paprika Recipe Manager 3\Database\Paprika.sqlite"
)
PAPRIKA_DB_PATH = os.environ.get("PAPRIKA_DB_PATH", DEFAULT_DB_PATH)

# Model caching configuration
# By default, sentence-transformers caches in ~/.cache/torch/sentence_transformers
# We allow overriding this to a local project directory for better persistence/visibility.
MODEL_CACHE_PATH = os.environ.get("PAPRIKA_MODEL_CACHE")

# Ensure path is expanded if environment variable expansion failed
if "%LocalAppData%" in PAPRIKA_DB_PATH:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        PAPRIKA_DB_PATH = PAPRIKA_DB_PATH.replace("%LocalAppData%", local_app_data)
    else:
        # Fallback to user profile if LOCALAPPDATA is missing
        user_profile = os.environ.get("USERPROFILE")
        if user_profile:
            PAPRIKA_DB_PATH = PAPRIKA_DB_PATH.replace("%LocalAppData%", os.path.join(user_profile, "AppData", "Local"))

def strip_html(text: str) -> str:
    """Remove HTML tags from a string."""
    if not text:
        return ""
    clean = re.compile('<.*?>')
    return re.sub(clean, '', text)

class VectorStore:
    def __init__(self, db_path: str):
        self.db_dir = os.path.dirname(db_path)
        self.chroma_path = os.path.join(self.db_dir, "chroma_db")
        self.client = None
        self.collection = None
        self.ef = None

    def _ensure_initialized(self):
        """Lazily initialize the Chroma client and embedding function."""
        if self.client and self.collection:
            return True
            
        if not VECTOR_SEARCH_AVAILABLE:
            return False
            
        if not os.path.exists(self.db_dir):
            logger.warning(f"VectorStore disabled: Database directory {self.db_dir} does not exist.")
            return False

        try:
            # Set environment variables for caching before importing
            if MODEL_CACHE_PATH:
                os.makedirs(MODEL_CACHE_PATH, exist_ok=True)
                os.environ["SENTENCE_TRANSFORMERS_HOME"] = MODEL_CACHE_PATH
                os.environ["TRANSFORMERS_CACHE"] = os.path.join(MODEL_CACHE_PATH, "transformers")
                os.environ["HF_HOME"] = os.path.join(MODEL_CACHE_PATH, "hf")
            
            # Optimization: Force CPU to avoid CUDA initialization overhead on Windows
            if os.environ.get("FORCE_CPU") != "false":
                os.environ["CUDA_VISIBLE_DEVICES"] = "-1"

            import chromadb
            from chromadb.utils import embedding_functions
            
            logger.info("Initializing VectorStore (this may take a moment on first run)...")
            self.client = chromadb.PersistentClient(path=self.chroma_path)
            
            # Use a default embedding function (all-MiniLM-L6-v2 is standard)
            # This line is the one that might download a ~100MB model.
            self.ef = embedding_functions.SentenceTransformerEmbeddingFunction(
                model_name="all-MiniLM-L6-v2"
            )
            self.collection = self.client.get_or_create_collection(name="recipes", embedding_function=self.ef)
            return True
        except Exception as e:
            logger.error(f"Failed to initialize VectorStore: {e}")
            self.client = None
            return False

    def index_recipes(self, recipes: List[Dict[str, Any]]):
        if not self._ensure_initialized():
            return "Vector search not available or failed to initialize."
        
        ids = []
        documents = []
        metadatas = []
        
        for r in recipes:
            # Construct the text to embed
            text = f"Name: {r['name']}\n"
            if r.get('description'):
                text += f"Description: {r['description']}\n"
            if r.get('ingredients'):
                text += f"Ingredients: {r['ingredients']}\n"
            if r.get('directions'):
                text += f"Directions: {strip_html(r['directions'])}\n"
            if r.get('notes'):
                text += f"Notes: {r['notes']}\n"
            
            ids.append(r['uid'])
            documents.append(text)
            metadatas.append({"name": r['name'], "rating": r.get('rating', 0)})
            
        try:
            self.collection.upsert(ids=ids, documents=documents, metadatas=metadatas)
            return f"Indexed {len(recipes)} recipes."
        except Exception as e:
            return f"Error indexing recipes: {e}"

    def search(self, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        if not self._ensure_initialized():
            return []
        
        results = self.collection.query(query_texts=[query], n_results=limit)
        
        # Format results
        output = []
        if results['ids']:
            for i, uid in enumerate(results['ids'][0]):
                output.append({
                    "uid": uid,
                    "name": results['metadatas'][0][i]['name'],
                    "distance": results['distances'][0][i] if results['distances'] else None
                })
        return output

class PaprikaDatabase:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._sync_token = None
        self._last_backup_date = None
        self.vector_store = VectorStore(db_path)

    def _ensure_daily_backup(self):
        """
        Creates a daily backup of the database and keeps the last 10 backups.
        """
        today = date.today()
        
        # Optimization: If we already backed up today in this process, skip
        if self._last_backup_date == today:
            return

        try:
            db_dir = os.path.dirname(self.db_path)
            if not os.path.exists(db_dir):
                return # Cannot backup if dir doesn't exist

            backup_dir = os.path.join(db_dir, "backups")
            os.makedirs(backup_dir, exist_ok=True)

            backup_filename = f"Paprika.sqlite.{today.isoformat()}.bak"
            backup_path = os.path.join(backup_dir, backup_filename)

            # Check if file exists on disk (in case server restarted)
            if not os.path.exists(backup_path):
                logger.info(f"Creating daily backup: {backup_path}")
                shutil.copy2(self.db_path, backup_path)
                
                # Prune old backups
                self._prune_backups(backup_dir)
            
            self._last_backup_date = today

        except Exception as e:
            logger.error(f"Failed to create database backup: {e}")
            # We proceed even if backup fails, but log the error.

    def _prune_backups(self, backup_dir: str):
        """Keeps only the 10 most recent backups."""
        try:
            # Find all backup files matching the pattern
            pattern = os.path.join(backup_dir, "Paprika.sqlite.*.bak")
            backups = glob.glob(pattern)
            
            # Sort by name (which contains ISO date, so it sorts chronologically)
            backups.sort()
            
            # If more than 10, delete the oldest
            if len(backups) > 10:
                to_delete = backups[:-10]
                for f in to_delete:
                    try:
                        os.remove(f)
                        logger.info(f"Deleted old backup: {f}")
                    except OSError as e:
                        logger.warning(f"Failed to delete old backup {f}: {e}")
        except Exception as e:
            logger.warning(f"Error during backup pruning: {e}")

    @contextmanager
    def get_connection(self, readonly: bool = True):
        if not os.path.exists(self.db_path):
             raise FileNotFoundError(f"Paprika database not found at {self.db_path}")
        
        # Ensure backup exists before connecting
        self._ensure_daily_backup()

        # Construct URI based on mode
        uri_mode = "ro" if readonly else "rw"
        
        try:
            conn = sqlite3.connect(f"file:{self.db_path}?mode={uri_mode}", uri=True)
        except sqlite3.OperationalError:
            # Fallback if URI mode isn't supported or other issue
            conn = sqlite3.connect(self.db_path)
            
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _get_sync_token(self) -> bytes:
        """Retrieves the SyncToken from the settings table."""
        if self._sync_token:
            return self._sync_token
            
        with self.get_connection(readonly=True) as conn:
            cursor = conn.execute("SELECT value FROM settings WHERE name = 'SyncToken'")
            row = cursor.fetchone()
            if row:
                # The token is often stored as a quoted string in the DB, e.g., "abc..."
                token_str = row['value'].strip('"')
                self._sync_token = token_str.encode()
                return self._sync_token
            else:
                # If no token is found (e.g. in a fresh test DB), we might need a fallback or raise error
                # For safety, let's raise, as writing without a valid token corrupts sync.
                raise ValueError("SyncToken not found in settings table.")

    def _generate_sync_hash(self, uid: str) -> str:
        """Generates the sync_hash using HMAC-BLAKE2s."""
        token = self._get_sync_token()
        return hmac.new(token, uid.encode(), hashlib.blake2s).hexdigest()

    def get_all_recipes(self) -> List[Dict[str, Any]]:
        """Fetches all recipes for indexing."""
        with self.get_connection() as conn:
            cursor = conn.execute("SELECT * FROM recipes")
            return [dict(row) for row in cursor.fetchall()]

    def get_recipe(self, uid: str) -> Optional[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.execute(
                "SELECT * FROM recipes WHERE uid = ?", (uid,)
            )
            row = cursor.fetchone()
            if row:
                data = dict(row)
                # Clean up directions
                if data.get("directions"):
                    data["directions"] = strip_html(data["directions"])
                return data
            return None

    def search_recipes(self, query: str, category_uid: Optional[str] = None, limit: int = 10) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            params = []
            sql = "SELECT r.uid, r.name, r.difficulty, r.total_time, r.rating FROM recipes r"
            
            if category_uid:
                sql += " JOIN recipes_to_categories rtc ON r.uid = rtc.recipe_uid"
            
            where_clauses = []
            if query:
                where_clauses.append("(r.name LIKE ? OR r.ingredients LIKE ?)")
                search_term = f"%{query}%"
                params.extend([search_term, search_term])
            
            if category_uid:
                where_clauses.append("rtc.category_uid = ?")
                params.append(category_uid)
                
            if where_clauses:
                sql += " WHERE " + " AND ".join(where_clauses)
                
            sql += " LIMIT ?"
            params.append(limit)
            
            cursor = conn.execute(sql, params)
            return [dict(row) for row in cursor.fetchall()]

    def get_pantry_inventory(self) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            # Note: The column is 'ingredient', not 'name' in pantry_items
            cursor = conn.execute(
                "SELECT ingredient as name, quantity, expiration_date, in_stock FROM pantry_items WHERE in_stock = 1"
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_meals_for_week(self) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.execute(
                """
                SELECT m.date, m.name, m.type_uid, r.name as recipe_name 
                FROM meals m 
                LEFT JOIN recipes r ON m.recipe_uid = r.uid 
                ORDER BY m.date DESC 
                LIMIT 50
                """
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_past_meals(self, start_date: Optional[str] = None, end_date: Optional[str] = None, days: int = 30) -> List[Dict[str, Any]]:
        """
        Get past meals.
        If start_date and end_date are provided, uses that range.
        Otherwise, defaults to the last 'days' days.
        """
        with self.get_connection() as conn:
            if start_date and end_date:
                cursor = conn.execute(
                    """
                    SELECT m.date, m.name, m.type_uid, r.name as recipe_name 
                    FROM meals m 
                    LEFT JOIN recipes r ON m.recipe_uid = r.uid 
                    WHERE m.date >= ? AND m.date <= ?
                    ORDER BY m.date DESC
                    """,
                    (start_date, end_date)
                )
            else:
                cursor = conn.execute(
                    """
                    SELECT m.date, m.name, m.type_uid, r.name as recipe_name 
                    FROM meals m 
                    LEFT JOIN recipes r ON m.recipe_uid = r.uid 
                    WHERE m.date < date('now') AND m.date >= date('now', ?)
                    ORDER BY m.date DESC
                    """,
                    (f"-{days} days",)
                )
            return [dict(row) for row in cursor.fetchall()]

    def get_grocery_list(self, list_uid: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            if list_uid:
                cursor = conn.execute(
                    "SELECT name, quantity, aisle_name, purchased FROM grocery_items WHERE purchased = 0 AND list_uid = ? ORDER BY aisle_name, name",
                    (list_uid,)
                )
            else:
                cursor = conn.execute(
                    "SELECT name, quantity, aisle_name, purchased FROM grocery_items WHERE purchased = 0 ORDER BY aisle_name, name"
                )
            return [dict(row) for row in cursor.fetchall()]

    def get_grocery_lists(self) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.execute(
                "SELECT uid, name, is_default FROM grocery_lists ORDER BY order_flag"
            )
            return [dict(row) for row in cursor.fetchall()]

    def _get_default_grocery_list_uid(self) -> str:
        with self.get_connection() as conn:
            cursor = conn.execute("SELECT uid FROM grocery_lists WHERE is_default = 1")
            row = cursor.fetchone()
            if row:
                return row['uid']
            # Fallback to the first list if no default is marked
            cursor = conn.execute("SELECT uid FROM grocery_lists LIMIT 1")
            row = cursor.fetchone()
            if row:
                return row['uid']
            raise ValueError("No grocery lists found in the database.")

    def get_categories(self) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.execute(
                "SELECT uid, name, parent_uid FROM recipe_categories ORDER BY name"
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_meal_types(self) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.execute(
                "SELECT uid, name, order_flag FROM meal_types ORDER BY order_flag"
            )
            return [dict(row) for row in cursor.fetchall()]

    def add_meal_to_plan(self, date: str, meal_type_uid: str, name: Optional[str] = None, recipe_uid: Optional[str] = None):
        """
        Adds a meal to the plan.
        date: YYYY-MM-DD string (or whatever format Paprika uses, seemingly ISO-like)
        meal_type_uid: UID for Breakfast, Lunch, Dinner, etc.
        name: The "Note" for the meal (e.g., "Leftovers", "Pizza Night"). Required if recipe_uid is None.
        recipe_uid: Optional UID of a recipe.
        """
        if not name and not recipe_uid:
            raise ValueError("Either name (note) or recipe_uid must be provided.")

        new_uid = str(uuid.uuid4()).upper()
        sync_hash = self._generate_sync_hash(new_uid)
        
        # Default values based on the provided script
        status = 'modified'
        order_flag = 0
        original_type = 0
        is_synced = 0
        
        with self.get_connection(readonly=False) as conn:
            conn.execute(
                """
                INSERT INTO meals (
                    uid, name, date, type_uid, recipe_uid, 
                    status, order_flag, original_type, is_synced, sync_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_uid, name, date, meal_type_uid, recipe_uid,
                    status, order_flag, original_type, is_synced, sync_hash
                )
            )
            conn.commit()
        return new_uid

    def add_grocery_item(self, name: str, aisle_name: Optional[str] = None, quantity: str = "", list_uid: Optional[str] = None):
        """Adds an item to the grocery list."""
        if not list_uid:
            list_uid = self._get_default_grocery_list_uid()

        new_uid = str(uuid.uuid4()).upper()
        sync_hash = self._generate_sync_hash(new_uid)
        
        status = 'modified'
        order_flag = 0
        purchased = 0
        is_synced = 0
        separate = 0
        
        # If aisle is not provided, we might want to look it up or default it.
        # For now, we'll leave it null or let the user specify.
        
        with self.get_connection(readonly=False) as conn:
            conn.execute(
                """
                INSERT INTO grocery_items (
                    uid, name, ingredient, quantity, aisle_name, list_uid,
                    status, order_flag, purchased, separate, is_synced, sync_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_uid, name, name, quantity, aisle_name, list_uid,
                    status, order_flag, purchased, separate, is_synced, sync_hash
                )
            )
            conn.commit()
        return new_uid


async def main():
    db_path = PAPRIKA_DB_PATH
    
    # Check if DB exists
    if not os.path.exists(db_path):
        logger.error(f"Database path not found: {db_path}")
        logger.error("Please ensure Paprika is installed or set PAPRIKA_DB_PATH environment variable.")
        # We continue, but the first DB operation will likely fail or raise FileNotFoundError

    db = PaprikaDatabase(db_path)
    app = Server("paprika-sous-chef")

    @app.list_resources()
    async def list_resources() -> list[types.Resource]:
        # We keep resources for compatibility, but expose everything as tools too
        return [
            types.Resource(
                uri=types.AnyUrl("paprika://pantry/inventory"),
                name="Pantry Inventory",
                description="Current items in the pantry",
                mimeType="application/json",
            ),
            types.Resource(
                uri=types.AnyUrl("paprika://meals/upcoming"),
                name="Upcoming Meals",
                description="Meal plan for the upcoming days",
                mimeType="application/json",
            ),
            types.Resource(
                uri=types.AnyUrl("paprika://meals/history"),
                name="Meal History",
                description="Meals from the past 30 days",
                mimeType="application/json",
            ),
            types.Resource(
                uri=types.AnyUrl("paprika://groceries/list"),
                name="Grocery List",
                description="Current active grocery list",
                mimeType="application/json",
            ),
            types.Resource(
                uri=types.AnyUrl("paprika://groceries/lists"),
                name="Grocery Lists",
                description="Available grocery lists",
                mimeType="application/json",
            ),
            types.Resource(
                uri=types.AnyUrl("paprika://categories/list"),
                name="Recipe Categories",
                description="List of recipe categories",
                mimeType="application/json",
            ),
            types.Resource(
                uri=types.AnyUrl("paprika://meal_types/list"),
                name="Meal Types",
                description="List of meal types (Breakfast, Lunch, Dinner, etc.)",
                mimeType="application/json",
            ),
        ]

    @app.read_resource()
    async def read_resource(uri: types.AnyUrl) -> str:
        uri_str = str(uri)
        if uri_str == "paprika://pantry/inventory":
            data = db.get_pantry_inventory()
            return json.dumps(data, indent=2)
        elif uri_str == "paprika://meals/upcoming":
            data = db.get_meals_for_week()
            return json.dumps(data, indent=2)
        elif uri_str == "paprika://meals/history":
            data = db.get_past_meals(days=30)
            return json.dumps(data, indent=2)
        elif uri_str == "paprika://groceries/list":
            data = db.get_grocery_list()
            return json.dumps(data, indent=2)
        elif uri_str == "paprika://groceries/lists":
            data = db.get_grocery_lists()
            return json.dumps(data, indent=2)
        elif uri_str == "paprika://categories/list":
            data = db.get_categories()
            return json.dumps(data, indent=2)
        elif uri_str == "paprika://meal_types/list":
            data = db.get_meal_types()
            return json.dumps(data, indent=2)
        elif uri_str.startswith("paprika://recipes/"):
            # Extract UID
            uid = uri_str.split("/")[-1]
            data = db.get_recipe(uid)
            if data:
                return json.dumps(data, indent=2)
            else:
                raise ValueError(f"Recipe not found: {uid}")
        
        raise ValueError(f"Unknown resource: {uri}")

    @app.list_tools()
    async def list_tools() -> list[types.Tool]:
        tools = [
            types.Tool(
                name="search_recipes",
                description="Search for recipes by name, ingredient, or category",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query (e.g., 'chicken', 'pasta')",
                        },
                        "category_uid": {
                            "type": "string",
                            "description": "Optional category UID to filter by",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Max number of results to return",
                            "default": 10,
                        },
                    },
                    "required": [],
                },
            ),
            types.Tool(
                name="get_recipe_details",
                description="Get full details for a specific recipe",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "uid": {
                            "type": "string",
                            "description": "The UID of the recipe",
                        },
                    },
                    "required": ["uid"],
                },
            ),
            types.Tool(
                name="get_meal_history",
                description="Get meal history for a specific date range or number of days back",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "start_date": {
                            "type": "string",
                            "description": "Start date in YYYY-MM-DD format",
                        },
                        "end_date": {
                            "type": "string",
                            "description": "End date in YYYY-MM-DD format",
                        },
                        "days": {
                            "type": "integer",
                            "description": "Number of days back to look (default 30). Ignored if start_date is provided.",
                            "default": 30,
                        },
                    },
                    "required": [],
                },
            ),
            types.Tool(
                name="add_meal_to_plan",
                description="Add a meal (recipe or note) to the meal plan",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "date": {
                            "type": "string",
                            "description": "Date in YYYY-MM-DD format",
                        },
                        "meal_type_uid": {
                            "type": "string",
                            "description": "UID for the meal type (e.g., Breakfast, Lunch, Dinner). Defaults to Dinner if unknown.",
                        },
                        "name": {
                            "type": "string",
                            "description": "Name of the meal (note). Required if recipe_uid is not provided.",
                        },
                        "recipe_uid": {
                            "type": "string",
                            "description": "UID of the recipe to add.",
                        },
                    },
                    "required": ["date", "meal_type_uid"],
                },
            ),
            types.Tool(
                name="add_grocery_item",
                description="Add an item to the grocery list",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "description": "Name of the item (e.g., 'Milk')",
                        },
                        "quantity": {
                            "type": "string",
                            "description": "Quantity (e.g., '1 gal')",
                        },
                        "aisle_name": {
                            "type": "string",
                            "description": "Aisle name (e.g., 'Dairy')",
                        },
                        "list_uid": {
                            "type": "string",
                            "description": "Optional UID of the grocery list to add to. Defaults to the primary list.",
                        },
                    },
                    "required": ["name"],
                },
            ),
            types.Tool(
                name="get_grocery_lists",
                description="Get list of available grocery lists",
                inputSchema={
                    "type": "object",
                    "properties": {},
                },
            ),
            types.Tool(
                name="get_meal_types",
                description="Get list of available meal types",
                inputSchema={
                    "type": "object",
                    "properties": {},
                },
            ),
            types.Tool(
                name="get_pantry_inventory",
                description="Get current items in the pantry",
                inputSchema={
                    "type": "object",
                    "properties": {},
                },
            ),
            types.Tool(
                name="get_upcoming_meals",
                description="Get meal plan for the upcoming days",
                inputSchema={
                    "type": "object",
                    "properties": {},
                },
            ),
            types.Tool(
                name="get_grocery_list",
                description="Get items from a grocery list",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "list_uid": {
                            "type": "string",
                            "description": "Optional UID of the grocery list to fetch. Defaults to all items if not provided.",
                        },
                    },
                    "required": [],
                },
            ),
            types.Tool(
                name="get_categories",
                description="Get list of recipe categories",
                inputSchema={
                    "type": "object",
                    "properties": {},
                },
            ),
        ]

        if VECTOR_SEARCH_AVAILABLE:
            tools.append(
                types.Tool(
                    name="semantic_search",
                    description="Search for recipes using natural language (e.g., 'cozy winter dinner')",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "Natural language query",
                            },
                            "limit": {
                                "type": "integer",
                                "description": "Max number of results to return",
                                "default": 5,
                            },
                        },
                        "required": ["query"],
                    },
                )
            )
            tools.append(
                types.Tool(
                    name="index_recipes",
                    description="Re-index all recipes for semantic search. This may take a while.",
                    inputSchema={
                        "type": "object",
                        "properties": {},
                    },
                )
            )
        
        return tools

    @app.call_tool()
    async def call_tool(name: str, arguments: Any) -> list[types.TextContent | types.ImageContent | types.EmbeddedResource]:
        if name == "search_recipes":
            query = arguments.get("query", "")
            category_uid = arguments.get("category_uid")
            limit = arguments.get("limit", 10)
            results = db.search_recipes(query, category_uid, limit)
            return [types.TextContent(type="text", text=json.dumps(results, indent=2))]
        
        elif name == "get_recipe_details":
            uid = arguments.get("uid")
            recipe = db.get_recipe(uid)
            if recipe:
                return [types.TextContent(type="text", text=json.dumps(recipe, indent=2))]
            else:
                return [types.TextContent(type="text", text=f"Recipe not found: {uid}")]
        
        elif name == "get_meal_history":
            start_date = arguments.get("start_date")
            end_date = arguments.get("end_date")
            days = arguments.get("days", 30)
            results = db.get_past_meals(start_date, end_date, days)
            return [types.TextContent(type="text", text=json.dumps(results, indent=2))]

        elif name == "add_meal_to_plan":
            date = arguments.get("date")
            meal_type_uid = arguments.get("meal_type_uid")
            name_arg = arguments.get("name")
            recipe_uid = arguments.get("recipe_uid")
            
            try:
                new_uid = db.add_meal_to_plan(date, meal_type_uid, name_arg, recipe_uid)
                return [types.TextContent(type="text", text=f"Successfully added meal to plan. UID: {new_uid}")]
            except Exception as e:
                return [types.TextContent(type="text", text=f"Error adding meal: {str(e)}")]

        elif name == "add_grocery_item":
            item_name = arguments.get("name")
            quantity = arguments.get("quantity", "")
            aisle_name = arguments.get("aisle_name")
            list_uid = arguments.get("list_uid")
            
            try:
                new_uid = db.add_grocery_item(item_name, aisle_name, quantity, list_uid)
                return [types.TextContent(type="text", text=f"Successfully added grocery item. UID: {new_uid}")]
            except Exception as e:
                return [types.TextContent(type="text", text=f"Error adding grocery item: {str(e)}")]

        elif name == "get_grocery_lists":
            lists = db.get_grocery_lists()
            return [types.TextContent(type="text", text=json.dumps(lists, indent=2))]

        elif name == "get_meal_types":
            types_list = db.get_meal_types()
            return [types.TextContent(type="text", text=json.dumps(types_list, indent=2))]

        elif name == "get_pantry_inventory":
            data = db.get_pantry_inventory()
            return [types.TextContent(type="text", text=json.dumps(data, indent=2))]

        elif name == "get_upcoming_meals":
            data = db.get_meals_for_week()
            return [types.TextContent(type="text", text=json.dumps(data, indent=2))]

        elif name == "get_grocery_list":
            list_uid = arguments.get("list_uid")
            data = db.get_grocery_list(list_uid)
            return [types.TextContent(type="text", text=json.dumps(data, indent=2))]

        elif name == "get_categories":
            data = db.get_categories()
            return [types.TextContent(type="text", text=json.dumps(data, indent=2))]

        elif name == "semantic_search":
            if not VECTOR_SEARCH_AVAILABLE:
                return [types.TextContent(type="text", text="Vector search is not enabled. Set ENABLE_VECTOR_SEARCH=true to use this feature.")]
            
            try:
                import chromadb
            except ImportError:
                 return [types.TextContent(type="text", text="Vector search libs (chromadb) not installed.")]
            
            query = arguments.get("query")
            limit = arguments.get("limit", 5)
            results = db.vector_store.search(query, limit)
            return [types.TextContent(type="text", text=json.dumps(results, indent=2))]

        elif name == "index_recipes":
            if not VECTOR_SEARCH_AVAILABLE:
                return [types.TextContent(type="text", text="Vector search is not enabled. Set ENABLE_VECTOR_SEARCH=true to use this feature.")]
            
            try:
                import chromadb
            except ImportError:
                 return [types.TextContent(type="text", text="Vector search libs (chromadb) not installed.")]
            
            recipes = db.get_all_recipes()
            result = db.vector_store.index_recipes(recipes)
            return [types.TextContent(type="text", text=result)]

        raise ValueError(f"Unknown tool: {name}")

    async with stdio_server() as (read_stream, write_stream):
        await app.run(
            read_stream,
            write_stream,
            app.create_initialization_options()
        )

def main_entry():
    asyncio.run(main())

if __name__ == "__main__":
    main_entry()
