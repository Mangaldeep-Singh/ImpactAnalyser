def load(cursor):
    cursor.execute('SELECT "ExternalRefId" FROM billing.customer')
