import os
import sqlite3
import sys
import logging

# Configure logging to stderr
logging.basicConfig(level=logging.INFO, stream=sys.stderr)
logger = logging.getLogger("debug-paprika")

def check_path():
    logger.info(f"Python executable: {sys.executable}")
    logger.info(f"Current working directory: {os.getcwd()}")
    
    # Check environment variables
    logger.info(f"LocalAppData: {os.environ.get('LOCALAPPDATA')}")
    logger.info(f"AppData: {os.environ.get('APPDATA')}")
    logger.info(f"PAPRIKA_DB_PATH env var: {os.environ.get('PAPRIKA_DB_PATH')}")
    
    # Construct default path
    # Note: Paprika stores data in LocalAppData, not Roaming.
    default_path = os.path.expandvars(r"%LocalAppData%\Paprika Recipe Manager 3\Database\Paprika.sqlite")
    logger.info(f"Constructed default path: {default_path}")
    
    # Check if path contains unexpanded variable
    if "%LocalAppData%" in default_path:
        logger.warning("LocalAppData variable was not expanded!")
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            default_path = default_path.replace("%LocalAppData%", local_app_data)
            logger.info(f"Manually expanded path: {default_path}")
    
    if os.path.exists(default_path):
        logger.info("Default path exists!")
        try:
            conn = sqlite3.connect(f"file:{default_path}?mode=ro", uri=True)
            cursor = conn.execute("SELECT count(*) FROM recipes")
            logger.info(f"Successfully connected. Recipe count: {cursor.fetchone()[0]}")
            conn.close()
        except Exception as e:
            logger.error(f"Failed to connect to DB: {e}")
    else:
        logger.error("Default path does NOT exist.")
        # Check parent directories
        parent = os.path.dirname(default_path)
        if os.path.exists(parent):
            logger.info(f"Parent directory {parent} exists.")
            try:
                logger.info(f"Contents: {os.listdir(parent)}")
            except Exception as e:
                logger.error(f"Failed to list directory: {e}")
        else:
            logger.error(f"Parent directory {parent} does NOT exist.")
            grandparent = os.path.dirname(parent)
            if os.path.exists(grandparent):
                logger.info(f"Grandparent {grandparent} exists.")
                try:
                    logger.info(f"Contents: {os.listdir(grandparent)}")
                except Exception as e:
                    logger.error(f"Failed to list directory: {e}")

if __name__ == "__main__":
    check_path()
