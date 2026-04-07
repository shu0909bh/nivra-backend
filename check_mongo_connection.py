from dotenv import load_dotenv
from pathlib import Path
import os
from pymongo import MongoClient

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / '.env')
uri = os.environ.get('MONGODB_URI')
print('MONGODB_URI=', uri)
client = MongoClient(uri, serverSelectionTimeoutMS=5000)
print('Server info:', client.server_info())
db = client.get_database('stock_oracle')
print('Database name:', db.name)
print('Collections:', db.list_collection_names())
