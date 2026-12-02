def load(cursor):
    cursor.execute("SELECT id FROM analytics.customer")
