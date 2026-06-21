"""Create a small demo SQLite database for the Family Portal.
Run: python seed_demo_data.py
It creates/refreshes family_portal.db with demo records.
"""
from datetime import datetime, date, timedelta
from pathlib import Path
import sqlite3
import hashlib
import os

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "family_portal.db"

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def make_password_hash(password):
    # Compatible with Werkzeug check_password_hash.
    salt = os.urandom(8).hex()
    iterations = 600000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), iterations).hex()
    return f"pbkdf2:sha256:{iterations}${salt}${digest}"

def init_db():
    conn = db()
    cur = conn.cursor()
    cur.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS family_members (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL, relationship TEXT, phone TEXT, email TEXT, notes TEXT, created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS documents (
        id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, category TEXT NOT NULL, member_id INTEGER,
        expiry_date TEXT, notes TEXT, filename TEXT NOT NULL, uploaded_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, owner TEXT, category TEXT, priority TEXT, due_date TEXT,
        status TEXT DEFAULT 'Not Started', notes TEXT, created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS expenses (
        id INTEGER PRIMARY KEY AUTOINCREMENT, expense_date TEXT NOT NULL, category TEXT NOT NULL, description TEXT,
        amount REAL NOT NULL, payment_method TEXT, source_bank_tx_id INTEGER, created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS budgets (
        id INTEGER PRIMARY KEY AUTOINCREMENT, month TEXT NOT NULL, income REAL DEFAULT 0, category TEXT NOT NULL,
        planned REAL DEFAULT 0, notes TEXT, created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS goals (
        id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, category TEXT, target_amount REAL DEFAULT 0,
        current_amount REAL DEFAULT 0, target_date TEXT, status TEXT DEFAULT 'Active', notes TEXT, created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS bank_transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, tx_date TEXT NOT NULL, description TEXT, money_in REAL DEFAULT 0, money_out REAL DEFAULT 0,
        balance REAL, category TEXT, bank_name TEXT, source_file TEXT, imported_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS categories (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL, category_type TEXT DEFAULT 'Expense', keywords TEXT,
        monthly_limit REAL DEFAULT 0, is_active INTEGER DEFAULT 1, notes TEXT, created_at TEXT NOT NULL
    );
    """)
    default_categories = [
        ('Transport','Expense','uber, bolt, taxi, gautrain, bus, train, toll, intercape',0,'Travel, commuting and public transport'),
        ('Groceries','Expense','checkers, shoprite, pick n pay, pnp, woolworths food, spar, boxer, grocery, food lovers, makro',0,'Food and household groceries'),
        ('Fuel','Expense','shell, engen, bp, sasol, caltex, fuel, petrol, totalenergies, astron',0,'Fuel and vehicle running costs'),
        ('Entertainment','Expense','netflix, dstv, showmax, spotify, youtube, kfc, mcdonald, nandos, restaurant, takealot, movies, cinema, game',0,'Entertainment and lifestyle spending'),
        ('Salary','Income','salary, payroll, wage, wages, income, deposit, credit transfer, pension',0,'Salary and income received'),
        ('Transfers','Both','transfer, eft, instant payment, cash send, payment to, payment from, trf, own account',0,'Internal transfers and EFTs'),
        ('Banking Fees','Expense','fee, charges, service fee, monthly account fee, atm fee, bank charge, card fee',0,'Bank charges and fees'),
        ('School/Education','Expense','school, tuition, fees, university, college, stationery',0,'Education costs'),
        ('Airtime/Data','Expense','airtime, vodacom, mtn, telkom, cell c, data bundle',0,'Mobile and internet costs'),
        ('Utilities','Expense','eskom, electricity, water, municipality, prepaid, rates',0,'Household utilities'),
        ('Debt/Loans','Expense','loan, credit card, instalment, repayment, debit order',0,'Debt and loan payments'),
        ('Insurance/Medical','Expense','insurance, medical aid, dischem, clicks, pharmacy, doctor, hospital',0,'Insurance and health costs'),
        ('Rent/Bond','Expense','rent, bond, mortgage, landlord, levies',0,'Housing costs'),
        ('Savings','Both','savings, investment, unit trust, emergency fund',0,'Savings and investments'),
        ('Other','Both','',0,'Uncategorised items'),
    ]
    now = datetime.now().isoformat()
    if cur.execute('SELECT COUNT(*) FROM categories').fetchone()[0] == 0:
        cur.executemany('INSERT INTO categories(name,category_type,keywords,monthly_limit,notes,created_at) VALUES (?,?,?,?,?,?)', [(n,t,k,l,notes,now) for n,t,k,l,notes in default_categories])
    if cur.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0:
        cur.execute('INSERT INTO users(name,email,password_hash,created_at) VALUES (?,?,?,?)', ('Family Admin', 'admin@family.local', make_password_hash('admin123'), now))
    conn.commit(); conn.close()


def reset_demo_data():
    init_db()
    conn = db()
    cur = conn.cursor()

    # Clear transactional/demo tables but keep users and categories.
    for table in [
        "family_members", "documents", "tasks", "expenses",
        "budgets", "goals", "bank_transactions"
    ]:
        cur.execute(f"DELETE FROM {table}")
        cur.execute(f"DELETE FROM sqlite_sequence WHERE name=?", (table,))

    now = datetime.now().isoformat()
    today = date.today()
    month_key = today.strftime("%Y-%m")

    # Small family/member sample.
    cur.executemany(
        "INSERT INTO family_members(name,relationship,phone,email,notes,created_at) VALUES (?,?,?,?,?,?)",
        [
            ("Phiwokuhle", "Parent", "", "", "Family portal admin", now),
            ("Child 1", "Child", "", "", "School reminders and documents", now),
            ("Child 2", "Child", "", "", "Medical and school documents", now),
        ],
    )

    # Budget sample for the current month.
    budgets = [
        (month_key, 35000, "Groceries", 5500, "Monthly food and household budget", now),
        (month_key, 35000, "Transport", 2500, "Taxi, Uber and travel", now),
        (month_key, 35000, "Fuel", 3000, "Petrol budget", now),
        (month_key, 35000, "Airtime/Data", 900, "Phones and internet", now),
        (month_key, 35000, "Entertainment", 1200, "Lifestyle and subscriptions", now),
        (month_key, 35000, "School/Education", 2200, "School costs", now),
        (month_key, 35000, "Banking Fees", 350, "Bank charges", now),
    ]
    cur.executemany(
        "INSERT INTO budgets(month,income,category,planned,notes,created_at) VALUES (?,?,?,?,?,?)",
        budgets,
    )

    # Expenses sample. Some categories intentionally exceed budget for chart highlighting.
    expenses = [
        (today.replace(day=2).isoformat(), "Groceries", "Checkers Hyper", 1850, "Card", None, now),
        (today.replace(day=5).isoformat(), "Groceries", "Shoprite", 1420, "Card", None, now),
        (today.replace(day=9).isoformat(), "Groceries", "Pick n Pay", 1680, "Card", None, now),
        (today.replace(day=14).isoformat(), "Groceries", "Spar", 1250, "Card", None, now),
        (today.replace(day=3).isoformat(), "Fuel", "Engen", 950, "Card", None, now),
        (today.replace(day=10).isoformat(), "Fuel", "Shell", 1100, "Card", None, now),
        (today.replace(day=18).isoformat(), "Fuel", "BP", 1250, "Card", None, now),
        (today.replace(day=4).isoformat(), "Transport", "Uber", 420, "Card", None, now),
        (today.replace(day=8).isoformat(), "Transport", "Bolt", 380, "Card", None, now),
        (today.replace(day=12).isoformat(), "Airtime/Data", "Vodacom Data", 350, "Card", None, now),
        (today.replace(day=16).isoformat(), "Entertainment", "Netflix", 199, "Debit Order", None, now),
        (today.replace(day=17).isoformat(), "Entertainment", "KFC", 310, "Card", None, now),
        (today.replace(day=20).isoformat(), "Banking Fees", "Monthly Account Fee", 130, "Bank", None, now),
        (today.replace(day=21).isoformat(), "School/Education", "School stationery", 780, "Card", None, now),
    ]
    cur.executemany(
        "INSERT INTO expenses(expense_date,category,description,amount,payment_method,source_bank_tx_id,created_at) VALUES (?,?,?,?,?,?,?)",
        expenses,
    )

    # Matching sample bank transactions for merchant analysis.
    tx_rows = []
    for expense_date, category, description, amount, payment_method, _, _ in expenses:
        tx_rows.append((expense_date, description, 0, amount, None, category, "Demo Bank", "demo_seed", now))
    tx_rows.extend([
        (today.replace(day=1).isoformat(), "Salary Payment", 35000, 0, None, "Salary", "Demo Bank", "demo_seed", now),
        (today.replace(day=6).isoformat(), "Transfer to Savings", 0, 1500, None, "Savings", "Demo Bank", "demo_seed", now),
        (today.replace(day=11).isoformat(), "Unknown merchant", 0, 220, None, "Other", "Demo Bank", "demo_seed", now),
    ])
    cur.executemany(
        "INSERT INTO bank_transactions(tx_date,description,money_in,money_out,balance,category,bank_name,source_file,imported_at) VALUES (?,?,?,?,?,?,?,?,?)",
        tx_rows,
    )

    cur.executemany(
        "INSERT INTO tasks(title,owner,category,priority,due_date,status,notes,created_at) VALUES (?,?,?,?,?,?,?,?)",
        [
            ("Upload school reports", "Phiwokuhle", "Documents", "High", (today + timedelta(days=2)).isoformat(), "In Progress", "Add latest PDF reports", now),
            ("Review monthly grocery budget", "Phiwokuhle", "Budget", "Medium", (today + timedelta(days=5)).isoformat(), "Not Started", "Check overspend", now),
            ("Pay electricity", "Phiwokuhle", "Household", "High", (today + timedelta(days=1)).isoformat(), "Not Started", "Prepaid top-up", now),
        ],
    )

    cur.executemany(
        "INSERT INTO goals(title,category,target_amount,current_amount,target_date,status,notes,created_at) VALUES (?,?,?,?,?,?,?,?)",
        [
            ("Emergency fund", "Savings", 20000, 4500, (today + timedelta(days=180)).isoformat(), "Active", "Build family safety buffer", now),
            ("School fees reserve", "Education", 12000, 2500, (today + timedelta(days=120)).isoformat(), "Active", "Prepare for next term", now),
        ],
    )

    conn.commit()
    conn.close()
    print(f"Demo database ready: {DB_PATH}")


if __name__ == "__main__":
    reset_demo_data()
