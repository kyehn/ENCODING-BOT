from ... import database
from .database import Database

if not database:
    raise RuntimeError("DATABASE_PATH is not set! Bot cannot start without a database file path.")

db = Database(database)
