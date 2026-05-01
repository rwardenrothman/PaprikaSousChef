import pytest
import sqlite3
import os
import json
from datetime import date, timedelta
from paprika_sous_chef.server import PaprikaDatabase

# Use the provided DDL file as a template for testing
DDL_PATH = os.path.join(os.path.dirname(__file__), "..", "llm_resources", "paprika_ddl.sqlite")

@pytest.fixture
def db_path(tmp_path):
    """Creates a temporary database for testing."""
    db_file = tmp_path / "test_paprika.sqlite"
    
    # Initialize connection
    conn = sqlite3.connect(db_file)
    
    # If we have a DDL file, execute it
    if os.path.exists(DDL_PATH):
        with open(DDL_PATH, 'r') as f:
            ddl_script = f.read()
            
            # Filter out FTS5 shadow tables to avoid conflicts
            shadow_tables = [
                "recipes_search_data",
                "recipes_search_idx",
                "recipes_search_docsize",
                "recipes_search_config"
            ]
            
            statements = ddl_script.split(';')
            clean_statements = []
            
            for stmt in statements:
                stmt = stmt.strip()
                if not stmt:
                    continue
                    
                is_shadow = False
                for table in shadow_tables:
                    if f"create table {table}" in stmt.lower():
                        is_shadow = True
                        break
                
                if not is_shadow:
                    clean_statements.append(stmt)
            
            for stmt in clean_statements:
                try:
                    conn.execute(stmt)
                except sqlite3.OperationalError as e:
                    if "already exists" not in str(e):
                        raise e
            
    else:
        # Fallback: Create minimal schema
        conn.execute("CREATE TABLE pantry_items (ingredient TEXT, quantity TEXT, expiration_date TEXT, in_stock BOOLEAN)")
        conn.execute("CREATE TABLE recipes (uid TEXT, name TEXT, ingredients TEXT, directions TEXT, difficulty TEXT, total_time TEXT, rating INTEGER, description TEXT, notes TEXT)")
        conn.execute("CREATE TABLE meals (uid TEXT, name TEXT, date TEXT, type_uid TEXT, recipe_uid TEXT, status TEXT, order_flag INTEGER, original_type INTEGER, is_synced BOOLEAN, sync_hash TEXT)")
        conn.execute("CREATE TABLE grocery_items (uid TEXT, name TEXT, quantity TEXT, aisle_name TEXT, status TEXT, order_flag INTEGER, purchased BOOLEAN, is_synced BOOLEAN, sync_hash TEXT)")
        conn.execute("CREATE TABLE settings (name TEXT, value TEXT)")
        conn.execute("CREATE TABLE recipe_categories (uid TEXT, name TEXT, parent_uid TEXT)")
        conn.execute("CREATE TABLE meal_types (uid TEXT, name TEXT, order_flag INTEGER)")
        conn.execute("CREATE TABLE recipes_to_categories (recipe_uid TEXT, category_uid TEXT)")
        
    # Ensure SyncToken exists for tests
    conn.execute("INSERT OR IGNORE INTO settings (name, value) VALUES ('SyncToken', '\"test_token\"')")
    conn.commit()
    conn.close()
        
    return str(db_file)

@pytest.fixture
def db(db_path):
    return PaprikaDatabase(db_path)

def test_pantry_inventory(db):
    # Resource: paprika://pantry/inventory
    with db.get_connection(readonly=False) as conn:
        conn.execute("INSERT INTO pantry_items (ingredient, quantity, in_stock) VALUES ('Milk', '1 gal', 1)")
        conn.execute("INSERT INTO pantry_items (ingredient, quantity, in_stock) VALUES ('Old Bread', '1 loaf', 0)")
        conn.commit()
    
    inventory = db.get_pantry_inventory()
    assert len(inventory) == 1
    assert inventory[0]['name'] == 'Milk'
    assert inventory[0]['quantity'] == '1 gal'

def test_meals_upcoming(db):
    # Resource: paprika://meals/upcoming
    today = date.today().isoformat()
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    
    with db.get_connection(readonly=False) as conn:
        conn.execute("INSERT INTO meals (uid, name, date, type_uid) VALUES ('1', 'Dinner Party', ?, 'DINNER')", (today,))
        conn.execute("INSERT INTO meals (uid, name, date, type_uid) VALUES ('2', 'Brunch', ?, 'BREAKFAST')", (tomorrow,))
        conn.commit()
        
    meals = db.get_meals_for_week()
    # get_meals_for_week returns last 50 meals ordered by date DESC
    assert len(meals) >= 2
    dates = [m['date'] for m in meals]
    assert tomorrow in dates
    assert today in dates

def test_meals_history(db):
    # Resource: paprika://meals/history
    today = date.today()
    yesterday = (today - timedelta(days=1)).isoformat()
    last_month = (today - timedelta(days=40)).isoformat() # Should be excluded by default 30 days
    
    with db.get_connection(readonly=False) as conn:
        conn.execute("INSERT INTO meals (uid, name, date, type_uid) VALUES ('1', 'Yesterdays Lunch', ?, 'LUNCH')", (yesterday,))
        conn.execute("INSERT INTO meals (uid, name, date, type_uid) VALUES ('2', 'Old Dinner', ?, 'DINNER')", (last_month,))
        conn.commit()
        
    history = db.get_past_meals(days=30)
    assert len(history) == 1
    assert history[0]['name'] == 'Yesterdays Lunch'

def test_grocery_list(db):
    # Resource: paprika://groceries/list
    with db.get_connection(readonly=False) as conn:
        conn.execute("INSERT INTO grocery_items (uid, name, quantity, aisle_name, purchased) VALUES ('1', 'Apples', '5', 'Produce', 0)")
        conn.execute("INSERT INTO grocery_items (uid, name, quantity, aisle_name, purchased) VALUES ('2', 'Bananas', '1 bunch', 'Produce', 1)")
        conn.commit()
        
    groceries = db.get_grocery_list()
    assert len(groceries) == 1
    assert groceries[0]['name'] == 'Apples'

def test_categories_list(db):
    # Resource: paprika://categories/list
    with db.get_connection(readonly=False) as conn:
        conn.execute("INSERT INTO recipe_categories (uid, name) VALUES ('cat1', 'Dessert')")
        conn.execute("INSERT INTO recipe_categories (uid, name) VALUES ('cat2', 'Main Course')")
        conn.commit()
        
    categories = db.get_categories()
    assert len(categories) == 2
    names = [c['name'] for c in categories]
    assert 'Dessert' in names
    assert 'Main Course' in names

def test_meal_types_list(db):
    # Resource: paprika://meal_types/list
    with db.get_connection(readonly=False) as conn:
        conn.execute("INSERT INTO meal_types (uid, name, order_flag) VALUES ('mt1', 'Breakfast', 1)")
        conn.execute("INSERT INTO meal_types (uid, name, order_flag) VALUES ('mt2', 'Dinner', 2)")
        conn.commit()
        
    meal_types = db.get_meal_types()
    assert len(meal_types) == 2
    assert meal_types[0]['name'] == 'Breakfast'

def test_get_recipe(db):
    # Resource: paprika://recipes/{uid}
    with db.get_connection(readonly=False) as conn:
        conn.execute("INSERT INTO recipes (uid, name, ingredients, directions) VALUES ('r1', 'Tacos', 'Beef, Shells', 'Cook beef. Fill shells.')")
        conn.commit()
        
    recipe = db.get_recipe('r1')
    assert recipe is not None
    assert recipe['name'] == 'Tacos'
    
    recipe_missing = db.get_recipe('missing')
    assert recipe_missing is None

def test_search_recipes(db):
    # Tool: search_recipes
    with db.get_connection(readonly=False) as conn:
        conn.execute("INSERT INTO recipes (uid, name, ingredients) VALUES ('123', 'Chicken Soup', 'Chicken, Carrots')")
        conn.execute("INSERT INTO recipes (uid, name, ingredients) VALUES ('456', 'Beef Stew', 'Beef, Potatoes')")
        conn.commit()
    
    results = db.search_recipes("Chicken")
    assert len(results) == 1
    assert results[0]['name'] == 'Chicken Soup'

def test_add_meal_to_plan(db):
    # Tool: add_meal_to_plan
    new_uid = db.add_meal_to_plan(date="2023-10-27", meal_type_uid="DINNER", name="Pizza Night")
    assert new_uid is not None
    
    with db.get_connection() as conn:
        cursor = conn.execute("SELECT * FROM meals WHERE uid = ?", (new_uid,))
        row = cursor.fetchone()
        assert row['name'] == "Pizza Night"
        assert row['date'] == "2023-10-27"
        assert row['sync_hash'] is not None

def test_add_grocery_item(db):
    # Tool: add_grocery_item
    new_uid = db.add_grocery_item(name="Eggs", quantity="1 dozen")
    assert new_uid is not None
    
    with db.get_connection() as conn:
        cursor = conn.execute("SELECT * FROM grocery_items WHERE uid = ?", (new_uid,))
        row = cursor.fetchone()
        assert row['name'] == "Eggs"
        assert row['quantity'] == "1 dozen"
        assert row['sync_hash'] is not None
