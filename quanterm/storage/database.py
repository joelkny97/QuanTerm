"""Small DB-API adapter for the repository's SQLite-compatible SQL subset."""
import re


class Record(dict):
    def __getitem__(self, key):
        return tuple(self.values())[key] if isinstance(key, int) else super().__getitem__(key)


def record_factory(cursor):
    names = [column.name for column in cursor.description] if cursor.description else []
    return lambda values: Record(zip(names, values))


class PostgresConnection:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, sql, parameters=()):
        # All statements are repository-owned; values remain bound parameters.
        sql = re.sub(r'\bBLOB\b', 'BYTEA', sql)
        return self.connection.execute(sql.replace('?', '%s'), parameters)

    def executescript(self, sql):
        for statement in sql.split(';'):
            if statement.strip():
                self.execute(statement)
