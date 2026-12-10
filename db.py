"""
Database connection for SchedulerDB.
"""
import pyodbc
from pathlib import Path

# Connection string (uses your specific server name)
CONNECTION_STRING = (
    "DRIVER={ODBC Driver 18 for SQL Server};"
    "SERVER=localhost\\SQLEXPRESS;"  # Yahan localhost kar diya hai
    "DATABASE=SchedulerDB;"
    "Trusted_Connection=yes;"
    "TrustServerCertificate=yes;"
)

def get_connection():
    """Returns a new connection to SchedulerDB."""
    return pyodbc.connect(CONNECTION_STRING)

def test_connection():
    """Test function: prints the People table."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT person_id, full_name, role FROM dbo.People")
            rows = cursor.fetchall()

            print(f"{'ID':<10} | {'Name':<10} | {'Role'}")
            print("-" * 40)
            for row in rows:
                print(f"{row.person_id:<10} | {row.full_name:<10} | {row.role}")
    except Exception as e:
        print(f"Connection failed: {e}")


READONLY_CONNECTION_STRING = (
    "DRIVER={ODBC Driver 18 for SQL Server};"
    "SERVER=localhost\\SQLEXPRESS;"
    "DATABASE=SchedulerDB;"
    "UID=scheduler_reader;"
    "PWD=ReaderPass123!;" 
    "TrustServerCertificate=yes;"
)

def get_readonly_connection():
    """Returns a read-only connection for the run_sql_query tool."""
    return pyodbc.connect(READONLY_CONNECTION_STRING)


if __name__ == "__main__":
    test_connection()
