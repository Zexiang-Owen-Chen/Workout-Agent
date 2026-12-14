import sqlite3

DB_NAME = "workout.db"

def get_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    conn.execute ("PRAGMA foreign_keys = ON")
    return conn

def init_db():
    conn = get_connection()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            age INTEGER,
            height REAL,
            weight REAL,
            baseline_body_condition TEXT,  
            goal TEXT
            )
        """)
    
    conn.execute("""
         CREATE TABLE IF NOT EXISTS daily_status(
            status_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(user_id),
            date TEXT NOT NULL,
            sleep_hours REAL,
            calories REAL,
            protein REAL,
            carbs REAL,
            fat REAL,
            diet_description TEXT,
            daily_body_condition TEXT,
            UNIQUE(user_id, date)
            )
        """)

    conn.execute("""
            CREATE TABLE IF NOT EXISTS workout_records(
                record_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(user_id),
                date TEXT NOT NULL,
                exercise TEXT NOT NULL,
                sets INTEGER NOT NULL,
                weights TEXT NOT NULL,
                reps TEXT NOT NULL,
                fatigue INTEGER CHECK ( fatigue BETWEEN 1 AND 10),
                exertion INTEGER CHECK ( exertion BETWEEN 1 AND 10),
                recovery INTEGER CHECK ( recovery BETWEEN 1 AND 10),
                remaining_capacity INTEGER CHECK ( remaining_capacity BETWEEN 1 AND 10),
                notes TEXT)
            """)
    
    conn.commit()
    conn.close()

def create_user(name, age, height, weight, baseline_body_condition, goal):
    conn = get_connection()
    cursor = conn.execute ("""
                INSERT INTO users
                (name, age, height, weight, baseline_body_condition, goal)
                VALUES(?,?,?,?,?,?)
                """, (name, age, height, weight, baseline_body_condition, goal))
    user_id = cursor.lastrowid

    conn.commit()
    conn.close()

    return user_id

def get_user (user_id) :
    conn = get_connection()
    row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
    conn.close()
    return dict(row) if row is not None else None

def update_weight (user_id, weight):
    conn = get_connection()
    cursor = conn.execute("UPDATE users SET weight=? WHERE user_id=?",
                          (weight, user_id))
    affected_row = cursor.rowcount

    conn.commit()
    conn.close()

    return affected_row

def delete_user (user_id):
    conn = get_connection()
    affected_row = conn.execute("DELETE FROM users WHERE user_id=?",
                                (user_id,)).rowcount

    conn.commit()
    conn.close()

    return affected_row