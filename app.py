import os
import sqlite3
from datetime import datetime, date
import pandas as pd
from functools import wraps
from pathlib import Path
import re

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

from flask import Flask, render_template, request, redirect, url_for, session, flash, send_from_directory, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_FOLDER = BASE_DIR / 'uploads'
CONVERTED_FOLDER = UPLOAD_FOLDER / 'converted_bank_statements'
DB_PATH = BASE_DIR / 'family_portal.db'
UPLOAD_FOLDER.mkdir(exist_ok=True)
CONVERTED_FOLDER.mkdir(exist_ok=True)

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'change-this-secret-key')
app.config['UPLOAD_FOLDER'] = str(UPLOAD_FOLDER)
app.config['MAX_CONTENT_LENGTH'] = 25 * 1024 * 1024

ALLOWED_EXTENSIONS = {'pdf', 'png', 'jpg', 'jpeg', 'doc', 'docx', 'xls', 'xlsx', 'txt', 'csv'}

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        return view(*args, **kwargs)
    return wrapped

def init_db():
    conn = db()
    cur = conn.cursor()
    cur.executescript('''
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS family_members (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        relationship TEXT,
        phone TEXT,
        email TEXT,
        notes TEXT,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS documents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        category TEXT NOT NULL,
        member_id INTEGER,
        expiry_date TEXT,
        notes TEXT,
        filename TEXT NOT NULL,
        uploaded_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        owner TEXT,
        category TEXT,
        priority TEXT,
        due_date TEXT,
        status TEXT DEFAULT 'Not Started',
        notes TEXT,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS expenses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        expense_date TEXT NOT NULL,
        category TEXT NOT NULL,
        description TEXT,
        amount REAL NOT NULL,
        payment_method TEXT,
        source_bank_tx_id INTEGER,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS budgets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        month TEXT NOT NULL,
        income REAL DEFAULT 0,
        category TEXT NOT NULL,
        planned REAL DEFAULT 0,
        notes TEXT,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS goals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        category TEXT,
        target_amount REAL DEFAULT 0,
        current_amount REAL DEFAULT 0,
        target_date TEXT,
        status TEXT DEFAULT 'Active',
        notes TEXT,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS bank_transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tx_date TEXT NOT NULL,
        description TEXT,
        money_in REAL DEFAULT 0,
        money_out REAL DEFAULT 0,
        balance REAL,
        category TEXT,
        bank_name TEXT,
        source_file TEXT,
        imported_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS categories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL,
        category_type TEXT DEFAULT 'Expense',
        keywords TEXT,
        monthly_limit REAL DEFAULT 0,
        is_active INTEGER DEFAULT 1,
        notes TEXT,
        created_at TEXT NOT NULL
    );
    ''')
    # Upgrade older local databases safely.
    try:
        cur.execute('ALTER TABLE bank_transactions ADD COLUMN bank_name TEXT')
    except sqlite3.OperationalError:
        pass
    try:
        cur.execute('ALTER TABLE expenses ADD COLUMN source_bank_tx_id INTEGER')
    except sqlite3.OperationalError:
        pass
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
    cur.execute('SELECT COUNT(*) FROM categories')
    if cur.fetchone()[0] == 0:
        cur.executemany('INSERT INTO categories(name,category_type,keywords,monthly_limit,notes,created_at) VALUES (?,?,?,?,?,?)',
                        [(n,t,k,l,notes,datetime.now().isoformat()) for n,t,k,l,notes in default_categories])
    cur.execute('SELECT COUNT(*) FROM users')
    if cur.fetchone()[0] == 0:
        cur.execute('INSERT INTO users(name,email,password_hash,created_at) VALUES (?,?,?,?)',
                    ('Family Admin', 'admin@family.local', generate_password_hash('admin123'), datetime.now().isoformat()))
    conn.commit()
    conn.close()


def detect_bank_from_text(text):
    """Detect the likely South African bank from statement text/content."""
    t = (text or '').lower()
    patterns = [
        ('FNB', ['fnb', 'first national bank', 'gold cheque account', 'cheque account']),
        ('Standard Bank', ['standard bank', 'standardbank']),
        ('Capitec', ['capitec']),
        ('ABSA', ['absa']),
        ('Nedbank', ['nedbank']),
    ]
    for bank, words in patterns:
        if any(w in t for w in words):
            return bank
    return 'Unknown Bank'


def _fallback_category_rules():
    return [
        ('Salary', ['salary','payroll','wage','wages','income','deposit','credit transfer','pension']),
        ('Groceries', ['checkers','shoprite','pick n pay','pnp','woolworths food','spar','boxer','grocery','food lovers','makro']),
        ('Fuel', ['shell','engen','bp ','sasol','caltex','fuel','petrol','totalenergies','astron']),
        ('Transport', ['uber','bolt','taxi','gautrain','bus','train','toll','intercape']),
        ('Entertainment', ['netflix','dstv','showmax','spotify','youtube','kfc','mcdonald','nandos','restaurant','takealot','movies','cinema','game']),
        ('Transfers', ['transfer','eft','instant payment','cash send','payment to','payment from','trf','own account']),
        ('Banking Fees', ['fee','charges','service fee','monthly account fee','atm fee','bank charge','card fee']),
        ('School/Education', ['school','tuition','fees','university','college','stationery']),
        ('Airtime/Data', ['airtime','vodacom','mtn','telkom','cell c','data bundle']),
        ('Utilities', ['eskom','electricity','water','municipality','prepaid','rates']),
        ('Debt/Loans', ['loan','credit card','instalment','repayment','debit order']),
        ('Insurance/Medical', ['insurance','medical aid','dischem','clicks','pharmacy','doctor','hospital']),
        ('Rent/Bond', ['rent','bond','mortgage','landlord','levies']),
        ('Savings', ['savings','investment','unit trust','emergency fund']),
    ]


def get_categories(active_only=True, category_type=None):
    query = 'SELECT * FROM categories WHERE 1=1'
    params = []
    if active_only:
        query += ' AND is_active=1'
    if category_type:
        query += " AND category_type IN (?, 'Both')"
        params.append(category_type)
    query += ' ORDER BY name'
    try:
        return rows(query, params)
    except Exception:
        return []


def categorise_transaction(description):
    text = (description or '').lower()
    try:
        cats = get_categories(active_only=True)
        for cat in cats:
            keywords = [k.strip().lower() for k in (cat['keywords'] or '').replace('\n', ',').split(',') if k.strip()]
            if keywords and any(k in text for k in keywords):
                return cat['name']
    except Exception:
        pass
    for category, keywords in _fallback_category_rules():
        if any(k in text for k in keywords):
            return category
    return 'Other'

def _find_col(columns, keywords):
    normal = {str(c).strip().lower(): c for c in columns}
    for key in keywords:
        for low, original in normal.items():
            if key in low:
                return original
    return None


def _clean_money(value):
    if value is None or (hasattr(pd, 'isna') and pd.isna(value)):
        return 0.0
    text = str(value).strip()
    if not text or text.lower() in ['nan', 'none']:
        return 0.0
    negative = '-' in text or text.upper().endswith('DR')
    cleaned = (text.replace('R', '').replace('ZAR', '').replace(',', '')
                    .replace(' ', '').replace('−', '-').replace('(', '-').replace(')', '')
                    .replace('CR','').replace('DR',''))
    cleaned = re.sub(r'[^0-9.\-]', '', cleaned)
    try:
        number = float(cleaned)
    except ValueError:
        return 0.0
    return -abs(number) if negative and number > 0 else number



def _parse_bank_date(value):
    text = str(value).strip()
    if re.match(r'^\d{4}[/-]\d{1,2}[/-]\d{1,2}$', text):
        return pd.to_datetime(text, errors='coerce', dayfirst=False)
    return pd.to_datetime(text, errors='coerce', dayfirst=True)

def _detect_header_row_from_lines(lines):
    """Find the real transaction header row in CSV/PDF-converted files."""
    for i, line in enumerate(lines):
        low = line.strip().lower()
        has_date = 'date' in low
        has_money = any(k in low for k in ['amount', 'debit', 'credit', 'balance', 'money in', 'money out'])
        has_desc = any(k in low for k in ['description', 'details', 'narration', 'reference', 'merchant'])
        if has_date and has_money and (has_desc or 'description' in low):
            return i
    # FNB exports often use exactly: Date, Amount, Balance, Description
    for i, line in enumerate(lines):
        if line.strip().lower().startswith('date,'):
            return i
    return 0


def _read_csv_safely(path):
    """Read messy bank CSV exports by detecting the real transaction header first."""
    encodings = ['utf-8-sig', 'utf-8', 'latin1']
    raw = None
    used_encoding = 'utf-8-sig'
    for enc in encodings:
        try:
            raw = Path(path).read_text(encoding=enc, errors='replace')
            used_encoding = enc
            break
        except Exception:
            continue
    if raw is None:
        raise ValueError('Could not read this CSV file.')
    lines = raw.splitlines()
    header_row = _detect_header_row_from_lines(lines)
    attempts = [
        dict(sep=None, engine='python', on_bad_lines='skip', skiprows=header_row, encoding=used_encoding),
        dict(sep=',', engine='python', on_bad_lines='skip', skiprows=header_row, encoding=used_encoding),
        dict(sep=';', engine='python', on_bad_lines='skip', skiprows=header_row, encoding=used_encoding),
        dict(sep='\t', engine='python', on_bad_lines='skip', skiprows=header_row, encoding=used_encoding),
    ]
    last_error = None
    for kwargs in attempts:
        try:
            df = pd.read_csv(path, **kwargs)
            df = df.dropna(how='all')
            df.columns = [str(c).strip() for c in df.columns]
            if not df.empty and len(df.columns) >= 2:
                return df, detect_bank_from_text(raw[:5000])
        except Exception as exc:
            last_error = exc
    raise ValueError(f'Could not read this CSV cleanly. Details: {last_error}')


def _parse_tabular_statement(path):
    ext = path.suffix.lower()
    bank_name = 'Unknown Bank'
    if ext == '.csv':
        df, bank_name = _read_csv_safely(path)
    else:
        df = pd.read_excel(path, engine='openpyxl' if ext == '.xlsx' else None)
        bank_name = detect_bank_from_text(' '.join(map(str, df.head(10).to_numpy().flatten())))
    df = df.dropna(how='all')
    if df.empty:
        raise ValueError('No transactions were found in this file.')
    date_col = _find_col(df.columns, ['transaction date', 'posted', 'value date', 'date'])
    desc_col = _find_col(df.columns, ['description', 'details', 'narration', 'reference', 'merchant'])
    amount_col = _find_col(df.columns, ['amount'])
    debit_col = _find_col(df.columns, ['debit', 'withdrawal', 'money out', 'paid out', 'debits'])
    credit_col = _find_col(df.columns, ['credit', 'deposit', 'money in', 'paid in', 'credits'])
    balance_col = _find_col(df.columns, ['balance'])
    if not date_col or not desc_col:
        rebuilt = []
        for _, row in df.iterrows():
            line = ' '.join([str(v) for v in row.tolist() if str(v).strip() and str(v).lower() != 'nan'])
            maybe = _parse_statement_line(line, bank_name=bank_name)
            if maybe:
                rebuilt.append(maybe)
        if rebuilt:
            return rebuilt, bank_name
        raise ValueError('Could not detect Date and Description columns. Rename columns to Date, Description, Amount, Debit, Credit or Balance.')
    transactions = []
    for _, row in df.iterrows():
        tx_date = _parse_bank_date(row.get(date_col))
        if pd.isna(tx_date):
            continue
        desc = str(row.get(desc_col, '')).strip()
        money_in = money_out = 0.0
        if amount_col:
            amount = _clean_money(row.get(amount_col))
            if amount < 0: money_out = abs(amount)
            else: money_in = amount
        if debit_col: money_out = abs(_clean_money(row.get(debit_col)))
        if credit_col: money_in = abs(_clean_money(row.get(credit_col)))
        balance = _clean_money(row.get(balance_col)) if balance_col else None
        if not desc and money_in == 0 and money_out == 0:
            continue
        transactions.append({'tx_date': tx_date.date().isoformat(), 'description': desc, 'money_in': round(money_in, 2), 'money_out': round(money_out, 2), 'balance': balance, 'category': categorise_transaction(desc), 'bank_name': bank_name})
    if not transactions:
        raise ValueError('No valid dated transactions were found.')
    return transactions, bank_name


def _extract_pdf_text(path):
    if PdfReader is None:
        raise ValueError('PDF support needs the pypdf package. Run: pip install -r requirements.txt')
    reader = PdfReader(str(path))
    pages = []
    for page in reader.pages:
        pages.append(page.extract_text() or '')
    text = '\n'.join(pages).strip()
    if not text:
        raise ValueError('This PDF appears to be scanned or image-based. Please export the statement as CSV/Excel, or use OCR first.')
    return text


def _parse_statement_line(line, bank_name='Unknown Bank'):
    """Parse one transaction-like line from PDF/CSV text."""
    line = re.sub(r'\s+', ' ', str(line)).strip()
    if not line:
        return None
    date_pattern = re.compile(r'(?P<date>\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b|\b\d{4}[/-]\d{1,2}[/-]\d{1,2}\b)')
    money_pattern = re.compile(r'(?<!\w)(?:R\s*)?-?\d{1,3}(?:[ ,]\d{3})*(?:\.\d{2})|(?<!\w)(?:R\s*)?-?\d+\.\d{2}')
    date_match = date_pattern.search(line)
    if not date_match:
        return None
    amounts = money_pattern.findall(line)
    if not amounts:
        return None
    parsed_date = _parse_bank_date(date_match.group('date'))
    if pd.isna(parsed_date):
        return None
    values = [_clean_money(a) for a in amounts]
    values = [v for v in values if v != 0]
    if not values:
        return None
    amount = values[-2] if len(values) >= 2 else values[-1]
    balance = values[-1] if len(values) >= 2 else None
    lower = line.lower()
    money_in = money_out = 0.0
    if any(word in lower for word in ['credit', 'deposit', 'salary', 'money in', 'interest paid']):
        money_in = abs(amount)
    elif any(word in lower for word in ['debit', 'withdrawal', 'payment', 'purchase', 'pos', 'eft', 'fee']) or amount < 0:
        money_out = abs(amount)
    else:
        money_out = abs(amount) if amount < 0 else 0.0
        money_in = abs(amount) if amount > 0 else 0.0
    desc = line[date_match.end():]
    desc = money_pattern.sub('', desc).strip(' -|,')
    if len(desc) < 2:
        desc = line
    return {'tx_date': parsed_date.date().isoformat(), 'description': desc[:220], 'money_in': round(money_in, 2), 'money_out': round(money_out, 2), 'balance': balance, 'category': categorise_transaction(desc), 'bank_name': bank_name}


def _parse_pdf_statement(path):
    text = _extract_pdf_text(path)
    bank_name = detect_bank_from_text(text[:5000])
    lines = [re.sub(r'\s+', ' ', line).strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    transactions = []
    for line in lines:
        tx = _parse_statement_line(line, bank_name=bank_name)
        if tx:
            transactions.append(tx)
    if not transactions:
        raise ValueError('Could not reliably detect transactions in this PDF. Try downloading the bank statement as CSV/Excel, or use OCR if the PDF is scanned.')
    return transactions, bank_name


def transactions_to_dataframe(transactions):
    """Create a clean Excel-ready table from parsed bank transactions."""
    df = pd.DataFrame(transactions)
    if df.empty:
        return pd.DataFrame(columns=['Date', 'Bank', 'Description', 'Category', 'Money In', 'Money Out', 'Balance'])
    df = df.rename(columns={
        'tx_date': 'Date',
        'bank_name': 'Bank',
        'description': 'Description',
        'category': 'Category',
        'money_in': 'Money In',
        'money_out': 'Money Out',
        'balance': 'Balance'
    })
    cols = ['Date', 'Bank', 'Description', 'Category', 'Money In', 'Money Out', 'Balance']
    return df[[c for c in cols if c in df.columns]]


def save_transactions_excel(transactions, original_filename):
    """Save imported/converted transactions as a downloadable Excel workbook."""
    safe_stem = secure_filename(Path(original_filename).stem) or 'bank_statement'
    excel_name = f"{datetime.now().strftime('%Y%m%d%H%M%S')}_{safe_stem}_converted.xlsx"
    excel_path = CONVERTED_FOLDER / excel_name
    df = transactions_to_dataframe(transactions)
    with pd.ExcelWriter(excel_path, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='Transactions')
        if not df.empty:
            summary = pd.DataFrame([
                {'Metric': 'Bank', 'Value': str(df['Bank'].iloc[0]) if 'Bank' in df else 'Unknown Bank'},
                {'Metric': 'Transaction Count', 'Value': len(df)},
                {'Metric': 'Total Money In', 'Value': float(df['Money In'].sum()) if 'Money In' in df else 0},
                {'Metric': 'Total Money Out', 'Value': float(df['Money Out'].sum()) if 'Money Out' in df else 0},
                {'Metric': 'Net', 'Value': float(df['Money In'].sum() - df['Money Out'].sum()) if {'Money In','Money Out'}.issubset(df.columns) else 0},
            ])
            summary.to_excel(writer, index=False, sheet_name='Summary')
            by_category = df.groupby('Category', dropna=False)['Money Out'].sum().reset_index().sort_values('Money Out', ascending=False)
            by_category.to_excel(writer, index=False, sheet_name='By Category')
            df['Month'] = pd.to_datetime(df['Date']).dt.strftime('%Y-%m')
            monthly = df.groupby('Month')[['Money In','Money Out']].sum().reset_index()
            monthly['Net Cashflow'] = monthly['Money In'] - monthly['Money Out']
            monthly.to_excel(writer, index=False, sheet_name='Monthly Cashflow')
    return f"converted_bank_statements/{excel_name}"


def parse_bank_file(path):
    ext = path.suffix.lower()
    if ext in ['.csv', '.xls', '.xlsx']:
        return _parse_tabular_statement(path)
    if ext == '.pdf':
        return _parse_pdf_statement(path)
    raise ValueError('Please upload a PDF, CSV, XLS or XLSX bank statement.')


def calculate_savings_opportunities(by_cat_rows, total_out):
    ideas = []
    cat_totals = {r['category']: float(r['total'] or 0) for r in by_cat_rows}
    for cat in ['Entertainment', 'Groceries', 'Transport', 'Fuel', 'Banking Fees']:
        value = cat_totals.get(cat, 0)
        if value > 0:
            pct = 0.15 if cat != 'Banking Fees' else 0.50
            ideas.append({
                'category': cat,
                'current': value,
                'suggested_cut': round(value * pct, 2),
                'note': 'Review and reduce this category where possible.' if cat != 'Banking Fees' else 'Review account fees, ATM usage and bank charges.'
            })
    if total_out and not ideas:
        ideas.append({'category':'General Spending','current':total_out,'suggested_cut':round(total_out*0.10,2),'note':'Try a 10% spending reduction target for the next month.'})
    return ideas[:5]

def scalar(query, params=()):
    conn = db(); cur = conn.execute(query, params); value = cur.fetchone()[0]; conn.close(); return value or 0

def rows(query, params=()):
    conn = db(); result = conn.execute(query, params).fetchall(); conn.close(); return result

@app.context_processor
def inject_now():
    return {'today': date.today().isoformat(), 'current_month': date.today().strftime('%Y-%m')}

@app.route('/')
def index():
    return redirect(url_for('dashboard') if 'user_id' in session else url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form['email'].strip().lower()
        password = request.form['password']
        conn = db(); user = conn.execute('SELECT * FROM users WHERE email=?', (email,)).fetchone(); conn.close()
        if user and check_password_hash(user['password_hash'], password):
            session['user_id'] = user['id']; session['name'] = user['name']
            return redirect(url_for('dashboard'))
        flash('Invalid email or password', 'danger')
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        try:
            conn = db()
            conn.execute('INSERT INTO users(name,email,password_hash,created_at) VALUES (?,?,?,?)',
                         (request.form['name'], request.form['email'].lower(), generate_password_hash(request.form['password']), datetime.now().isoformat()))
            conn.commit(); conn.close()
            flash('Account created. Please login.', 'success')
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            flash('Email already exists.', 'danger')
    return render_template('register.html')

@app.route('/logout')
def logout():
    session.clear(); return redirect(url_for('login'))


def dashboard_filter_context():
    view = request.args.get('view', 'month')
    if view not in ['day', 'month', 'year', 'custom']:
        view = 'month'
    selected_day = request.args.get('day') or date.today().strftime('%Y-%m-%d')
    selected_month = request.args.get('month') or date.today().strftime('%Y-%m')
    selected_year = request.args.get('year') or date.today().strftime('%Y')
    start_date = request.args.get('start_date') or date.today().replace(day=1).isoformat()
    end_date = request.args.get('end_date') or date.today().isoformat()
    if view == 'day':
        return 'expense_date=?', [selected_day], selected_day
    if view == 'year':
        return 'substr(expense_date,1,4)=?', [selected_year], selected_year
    if view == 'custom':
        if start_date > end_date:
            start_date, end_date = end_date, start_date
        return 'expense_date BETWEEN ? AND ?', [start_date, end_date], f'{start_date} to {end_date}'
    return 'substr(expense_date,1,7)=?', [selected_month], selected_month

@app.route('/dashboard')
@login_required
def dashboard():
    # Live dashboard filters: day, month, year, or custom date range.
    view = request.args.get('view', 'month')
    if view not in ['day', 'month', 'year', 'custom']:
        view = 'month'

    selected_day = request.args.get('day') or date.today().strftime('%Y-%m-%d')
    selected_month = request.args.get('month') or date.today().strftime('%Y-%m')
    selected_year = request.args.get('year') or date.today().strftime('%Y')
    start_date = request.args.get('start_date') or date.today().replace(day=1).isoformat()
    end_date = request.args.get('end_date') or date.today().isoformat()

    if view == 'day':
        filter_label = selected_day
        expense_where = 'expense_date=?'
        expense_params = (selected_day,)
        budget_start_month = budget_end_month = selected_day[:7]
        tx_group_expr = 'expense_date'
    elif view == 'year':
        filter_label = selected_year
        expense_where = 'substr(expense_date,1,4)=?'
        expense_params = (selected_year,)
        budget_start_month = f'{selected_year}-01'
        budget_end_month = f'{selected_year}-12'
        tx_group_expr = 'substr(expense_date,1,7)'
    elif view == 'custom':
        if start_date > end_date:
            start_date, end_date = end_date, start_date
        filter_label = f'{start_date} to {end_date}'
        expense_where = 'expense_date BETWEEN ? AND ?'
        expense_params = (start_date, end_date)
        budget_start_month = start_date[:7]
        budget_end_month = end_date[:7]
        tx_group_expr = 'substr(expense_date,1,7)'
    else:
        filter_label = selected_month
        expense_where = 'substr(expense_date,1,7)=?'
        expense_params = (selected_month,)
        budget_start_month = budget_end_month = selected_month
        tx_group_expr = 'expense_date'

    total_expenses = scalar(f"SELECT SUM(amount) FROM expenses WHERE {expense_where}", expense_params) or 0

    planned = scalar("SELECT SUM(planned) FROM budgets WHERE month BETWEEN ? AND ?", (budget_start_month, budget_end_month)) or 0
    income = scalar("SELECT SUM(income) FROM (SELECT month, MAX(income) income FROM budgets WHERE month BETWEEN ? AND ? GROUP BY month)", (budget_start_month, budget_end_month)) or 0
    budget_variance = planned - total_expenses

    open_tasks = scalar("SELECT COUNT(*) FROM tasks WHERE status != 'Done'")
    doc_count = scalar("SELECT COUNT(*) FROM documents")
    active_goals = scalar("SELECT COUNT(*) FROM goals WHERE status='Active'")

    # Expense by category is driven only from categorised expense transactions.
    expense_by_cat = rows(f"""
        SELECT COALESCE(NULLIF(category,''),'Other') category, SUM(amount) total, COUNT(*) tx_count
        FROM expenses
        WHERE {expense_where}
        GROUP BY COALESCE(NULLIF(category,''),'Other')
        ORDER BY total DESC
    """, expense_params)

    cashflow = rows(f"""
        SELECT {tx_group_expr} period, SUM(amount) total
        FROM expenses
        WHERE {expense_where}
        GROUP BY period
        ORDER BY period ASC
    """, expense_params)

    top_merchants = rows(f"""
        SELECT COALESCE(NULLIF(description,''),'Unknown') merchant, SUM(amount) total, COUNT(*) count
        FROM expenses
        WHERE {expense_where}
        GROUP BY COALESCE(NULLIF(description,''),'Unknown')
        ORDER BY total DESC
        LIMIT 10
    """, expense_params)

    top_categories = [r['category'] for r in expense_by_cat[:5]]
    category_trend = []
    if top_categories:
        placeholders = ','.join(['?'] * len(top_categories))
        category_trend = rows(f"""
            SELECT substr(expense_date,1,7) month,
                   COALESCE(NULLIF(category,''),'Other') category,
                   SUM(amount) total
            FROM expenses
            WHERE {expense_where}
              AND COALESCE(NULLIF(category,''),'Other') IN ({placeholders})
            GROUP BY substr(expense_date,1,7), COALESCE(NULLIF(category,''),'Other')
            ORDER BY month ASC
        """, tuple(expense_params) + tuple(top_categories))

    budget_vs_actual = rows(f"""
        SELECT category, SUM(planned) planned, SUM(actual) actual, SUM(planned)-SUM(actual) variance,
               CASE WHEN SUM(planned) > 0 THEN ROUND((SUM(actual) / SUM(planned)) * 100, 1) ELSE NULL END percent_used
        FROM (
            SELECT category, SUM(planned) planned, 0 actual
            FROM budgets
            WHERE month BETWEEN ? AND ?
            GROUP BY category
            UNION ALL
            SELECT COALESCE(NULLIF(category,''),'Other') category, 0 planned, SUM(amount) actual
            FROM expenses
            WHERE {expense_where}
            GROUP BY COALESCE(NULLIF(category,''),'Other')
        ) x
        GROUP BY category
        ORDER BY actual DESC, planned DESC
    """, (budget_start_month, budget_end_month) + tuple(expense_params))

    uncategorised_count = scalar(f"SELECT COUNT(*) FROM expenses WHERE {expense_where} AND (category IS NULL OR category='' OR category='Other')", expense_params) or 0
    uncategorised_total = scalar(f"SELECT SUM(amount) FROM expenses WHERE {expense_where} AND (category IS NULL OR category='' OR category='Other')", expense_params) or 0

    recent_tasks = rows("SELECT * FROM tasks ORDER BY due_date IS NULL, due_date ASC LIMIT 6")
    goals = rows("SELECT * FROM goals ORDER BY target_date IS NULL, target_date ASC LIMIT 5")

    return render_template(
        'dashboard.html',
        view=view,
        selected_day=selected_day,
        selected_month=selected_month,
        selected_year=selected_year,
        start_date=start_date,
        end_date=end_date,
        filter_label=filter_label,
        total_expenses=total_expenses,
        planned=planned,
        income=income,
        budget_variance=budget_variance,
        open_tasks=open_tasks,
        doc_count=doc_count,
        active_goals=active_goals,
        expense_by_cat=expense_by_cat,
        cashflow=cashflow,
        top_merchants=top_merchants,
        category_trend=category_trend,
        top_categories=top_categories,
        budget_vs_actual=budget_vs_actual,
        uncategorised_count=uncategorised_count,
        uncategorised_total=uncategorised_total,
        recent_tasks=recent_tasks,
        goals=goals
    )


@app.route('/dashboard/category/<category>')
@login_required
def dashboard_category(category):
    view = request.args.get('view', 'month')
    if view not in ['day', 'month', 'year', 'custom']:
        view = 'month'
    selected_day = request.args.get('day') or date.today().strftime('%Y-%m-%d')
    selected_month = request.args.get('month') or date.today().strftime('%Y-%m')
    selected_year = request.args.get('year') or date.today().strftime('%Y')
    start_date = request.args.get('start_date') or date.today().replace(day=1).isoformat()
    end_date = request.args.get('end_date') or date.today().isoformat()
    if view == 'day':
        label = selected_day
        date_where = 'expense_date=?'
        params = [selected_day, category]
    elif view == 'year':
        label = selected_year
        date_where = 'substr(expense_date,1,4)=?'
        params = [selected_year, category]
    elif view == 'custom':
        if start_date > end_date:
            start_date, end_date = end_date, start_date
        label = f'{start_date} to {end_date}'
        date_where = 'expense_date BETWEEN ? AND ?'
        params = [start_date, end_date, category]
    else:
        label = selected_month
        date_where = 'substr(expense_date,1,7)=?'
        params = [selected_month, category]
    sql = f"""
        SELECT * FROM expenses
        WHERE {date_where} AND COALESCE(NULLIF(category,''),'Other')=?
        ORDER BY expense_date DESC, id DESC
    """
    transactions = rows(sql, params)
    total = sum(float(t['amount'] or 0) for t in transactions)
    return render_template('category_transactions.html', category=category, transactions=transactions, total=total, label=label, view=view, selected_day=selected_day, selected_month=selected_month, selected_year=selected_year, start_date=start_date, end_date=end_date)



@app.route('/dashboard/api/category/<path:category>')
@login_required
def dashboard_api_category(category):
    date_where, params, label = dashboard_filter_context()
    txs = rows(f"""
        SELECT expense_date, COALESCE(NULLIF(description,''),'Unknown') description,
               COALESCE(NULLIF(category,''),'Other') category, amount, payment_method
        FROM expenses
        WHERE {date_where} AND COALESCE(NULLIF(category,''),'Other')=?
        ORDER BY expense_date DESC, id DESC
        LIMIT 500
    """, tuple(params + [category]))
    return jsonify({
        'title': f'{category} transactions',
        'label': label,
        'total': sum(float(t['amount'] or 0) for t in txs),
        'transactions': [dict(t) for t in txs]
    })

@app.route('/dashboard/api/merchant')
@login_required
def dashboard_api_merchant():
    merchant = request.args.get('merchant', '')
    date_where, params, label = dashboard_filter_context()
    txs = rows(f"""
        SELECT expense_date, COALESCE(NULLIF(description,''),'Unknown') description,
               COALESCE(NULLIF(category,''),'Other') category, amount, payment_method
        FROM expenses
        WHERE {date_where} AND COALESCE(NULLIF(description,''),'Unknown')=?
        ORDER BY expense_date DESC, id DESC
        LIMIT 500
    """, tuple(params + [merchant]))
    return jsonify({
        'title': f'{merchant} transactions',
        'label': label,
        'total': sum(float(t['amount'] or 0) for t in txs),
        'transactions': [dict(t) for t in txs]
    })

@app.route('/dashboard/uncategorised', methods=['GET','POST'])
@login_required
def dashboard_uncategorised():
    if request.method == 'POST':
        tx_id = request.form.get('expense_id')
        category = request.form.get('category')
        if tx_id and category:
            conn = db()
            conn.execute('UPDATE expenses SET category=? WHERE id=?', (category, tx_id))
            conn.commit(); conn.close()
            flash('Transaction category updated.', 'success')
        return redirect(url_for('dashboard_uncategorised'))
    txs = rows("""
        SELECT * FROM expenses
        WHERE category IS NULL OR category='' OR category='Other'
        ORDER BY expense_date DESC, id DESC
        LIMIT 200
    """)
    return render_template('uncategorised.html', transactions=txs, categories=get_categories(category_type='Expense'))

@app.route('/members', methods=['GET','POST'])
@login_required
def members():
    if request.method == 'POST':
        conn = db(); conn.execute('INSERT INTO family_members(name,relationship,phone,email,notes,created_at) VALUES (?,?,?,?,?,?)',
            (request.form['name'], request.form.get('relationship'), request.form.get('phone'), request.form.get('email'), request.form.get('notes'), datetime.now().isoformat()))
        conn.commit(); conn.close(); return redirect(url_for('members'))
    return render_template('members.html', members=rows('SELECT * FROM family_members ORDER BY name'))

@app.route('/documents', methods=['GET','POST'])
@login_required
def documents():
    if request.method == 'POST':
        file = request.files.get('file')
        if not file or file.filename == '' or not allowed_file(file.filename):
            flash('Please upload a supported file.', 'danger'); return redirect(url_for('documents'))
        filename = datetime.now().strftime('%Y%m%d%H%M%S_') + secure_filename(file.filename)
        file.save(UPLOAD_FOLDER / filename)
        conn = db(); conn.execute('INSERT INTO documents(title,category,member_id,expiry_date,notes,filename,uploaded_at) VALUES (?,?,?,?,?,?,?)',
            (request.form['title'], request.form['category'], request.form.get('member_id') or None, request.form.get('expiry_date'), request.form.get('notes'), filename, datetime.now().isoformat()))
        conn.commit(); conn.close(); return redirect(url_for('documents'))
    docs = rows('''SELECT d.*, m.name member_name FROM documents d LEFT JOIN family_members m ON d.member_id=m.id ORDER BY uploaded_at DESC''')
    return render_template('documents.html', docs=docs, members=rows('SELECT * FROM family_members ORDER BY name'))

@app.route('/uploads/<path:filename>')
@login_required
def uploaded_file(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

@app.route('/tasks', methods=['GET','POST'])
@login_required
def tasks():
    if request.method == 'POST':
        conn = db(); conn.execute('INSERT INTO tasks(title,owner,category,priority,due_date,status,notes,created_at) VALUES (?,?,?,?,?,?,?,?)',
            (request.form['title'], request.form.get('owner'), request.form.get('category'), request.form.get('priority'), request.form.get('due_date'), request.form.get('status'), request.form.get('notes'), datetime.now().isoformat()))
        conn.commit(); conn.close(); return redirect(url_for('tasks'))
    return render_template('tasks.html', tasks=rows('SELECT * FROM tasks ORDER BY due_date IS NULL, due_date ASC'), categories=get_categories())

@app.route('/tasks/<int:task_id>/done')
@login_required
def task_done(task_id):
    conn = db(); conn.execute("UPDATE tasks SET status='Done' WHERE id=?", (task_id,)); conn.commit(); conn.close(); return redirect(url_for('tasks'))

@app.route('/expenses', methods=['GET','POST'])
@login_required
def expenses():
    month = request.args.get('month', date.today().strftime('%Y-%m'))
    if request.method == 'POST':
        form_type = request.form.get('form_type', 'expense')
        conn = db()
        if form_type == 'category':
            name = (request.form.get('new_category') or '').strip()
            keywords = (request.form.get('keywords') or '').strip()
            if not name:
                flash('Please enter a category name.', 'danger')
            else:
                try:
                    conn.execute('''INSERT INTO categories(name, category_type, keywords, monthly_limit, notes, created_at)
                                    VALUES (?, 'Expense', ?, 0, 'Added from Daily Cost Tracker', ?)''',
                                 (name, keywords, datetime.now().isoformat()))
                    conn.commit()
                    flash(f'Category "{name}" added. It is now available in the Daily Cost Tracker and dashboard.', 'success')
                except sqlite3.IntegrityError:
                    conn.execute('UPDATE categories SET is_active=1, category_type=CASE WHEN category_type="Income" THEN "Both" ELSE category_type END WHERE name=?', (name,))
                    conn.commit()
                    flash(f'Category "{name}" already exists and has been activated.', 'info')
            conn.close()
            return redirect(url_for('expenses', month=month))

        category = request.form.get('category') or 'Other'
        conn.execute('INSERT INTO expenses(expense_date,category,description,amount,payment_method,created_at) VALUES (?,?,?,?,?,?)',
            (request.form['expense_date'], category, request.form.get('description'), float(request.form['amount']), request.form.get('payment_method'), datetime.now().isoformat()))
        conn.commit(); conn.close()
        return redirect(url_for('expenses', month=(request.form.get('expense_date') or month)[:7]))
    data = rows('SELECT * FROM expenses WHERE substr(expense_date,1,7)=? ORDER BY expense_date DESC, id DESC', (month,))
    return render_template('expenses.html', expenses=data, month=month, total=sum([x['amount'] for x in data]), categories=get_categories(category_type='Expense'), today=date.today().isoformat())

@app.route('/expenses/<int:expense_id>/category', methods=['POST'])
@login_required
def update_expense_category(expense_id):
    new_category = request.form.get('category')
    month = request.form.get('month') or date.today().strftime('%Y-%m')
    conn = db()
    expense = conn.execute('SELECT * FROM expenses WHERE id=?', (expense_id,)).fetchone()
    if not expense:
        conn.close(); flash('Expense not found.', 'danger'); return redirect(url_for('expenses', month=month))
    conn.execute('UPDATE expenses SET category=? WHERE id=?', (new_category, expense_id))
    # Keep the bank-import dashboard aligned when this expense came from a bank import.
    try:
        if 'source_bank_tx_id' in expense.keys() and expense['source_bank_tx_id']:
            conn.execute('UPDATE bank_transactions SET category=? WHERE id=?', (new_category, expense['source_bank_tx_id']))
        elif (expense['payment_method'] or '').lower() == 'bank import':
            conn.execute('''UPDATE bank_transactions SET category=?
                            WHERE tx_date=? AND description=? AND ROUND(money_out,2)=ROUND(?,2)''',
                         (new_category, expense['expense_date'], expense['description'], expense['amount']))
    except Exception:
        pass
    conn.commit(); conn.close()
    flash('Category updated. Dashboard and reports will now use the new category.', 'success')
    return redirect(url_for('expenses', month=month))

@app.route('/budget', methods=['GET','POST'])
@login_required
def budget():
    if request.method == 'POST':
        conn = db(); conn.execute('INSERT INTO budgets(month,income,category,planned,notes,created_at) VALUES (?,?,?,?,?,?)',
            (request.form['month'], float(request.form.get('income') or 0), request.form['category'], float(request.form['planned']), request.form.get('notes'), datetime.now().isoformat()))
        conn.commit(); conn.close(); return redirect(url_for('budget', month=request.form['month']))
    month = request.args.get('month', date.today().strftime('%Y-%m'))
    budget_rows = rows('SELECT * FROM budgets WHERE month=? ORDER BY category', (month,))
    expense_rows = rows('SELECT category, SUM(amount) actual FROM expenses WHERE substr(expense_date,1,7)=? GROUP BY category', (month,))
    actual_map = {r['category']: r['actual'] for r in expense_rows}
    return render_template('budget.html', rows=budget_rows, actual_map=actual_map, month=month, categories=get_categories(category_type='Expense'))

@app.route('/goals', methods=['GET','POST'])
@login_required
def goals():
    if request.method == 'POST':
        conn = db(); conn.execute('INSERT INTO goals(title,category,target_amount,current_amount,target_date,status,notes,created_at) VALUES (?,?,?,?,?,?,?,?)',
            (request.form['title'], request.form.get('category'), float(request.form.get('target_amount') or 0), float(request.form.get('current_amount') or 0), request.form.get('target_date'), request.form.get('status'), request.form.get('notes'), datetime.now().isoformat()))
        conn.commit(); conn.close(); return redirect(url_for('goals'))
    return render_template('goals.html', goals=rows('SELECT * FROM goals ORDER BY target_date IS NULL, target_date ASC'), categories=get_categories())


@app.route('/categories', methods=['GET','POST'])
@login_required
def categories():
    if request.method == 'POST':
        name = request.form['name'].strip()
        keywords = request.form.get('keywords','').strip()
        category_type = request.form.get('category_type','Expense')
        monthly_limit = float(request.form.get('monthly_limit') or 0)
        notes = request.form.get('notes','')
        try:
            conn = db()
            conn.execute('INSERT INTO categories(name,category_type,keywords,monthly_limit,notes,is_active,created_at) VALUES (?,?,?,?,?,?,?)',
                         (name, category_type, keywords, monthly_limit, notes, 1, datetime.now().isoformat()))
            conn.commit(); conn.close()
            flash('Category created successfully.', 'success')
        except sqlite3.IntegrityError:
            flash('A category with that name already exists.', 'danger')
        return redirect(url_for('categories'))
    all_categories = rows('SELECT * FROM categories ORDER BY is_active DESC, name')
    return render_template('categories.html', categories=all_categories)

@app.route('/categories/<int:category_id>/edit', methods=['GET','POST'])
@login_required
def edit_category(category_id):
    conn = db()
    category = conn.execute('SELECT * FROM categories WHERE id=?', (category_id,)).fetchone()
    conn.close()
    if not category:
        flash('Category not found.', 'danger')
        return redirect(url_for('categories'))
    if request.method == 'POST':
        name = request.form['name'].strip()
        old_name = category['name']
        category_type = request.form.get('category_type','Expense')
        keywords = request.form.get('keywords','').strip()
        monthly_limit = float(request.form.get('monthly_limit') or 0)
        is_active = 1 if request.form.get('is_active') == 'yes' else 0
        notes = request.form.get('notes','')
        try:
            conn = db()
            conn.execute('UPDATE categories SET name=?, category_type=?, keywords=?, monthly_limit=?, is_active=?, notes=? WHERE id=?',
                         (name, category_type, keywords, monthly_limit, is_active, notes, category_id))
            conn.execute('UPDATE expenses SET category=? WHERE category=?', (name, old_name))
            conn.execute('UPDATE budgets SET category=? WHERE category=?', (name, old_name))
            conn.execute('UPDATE bank_transactions SET category=? WHERE category=?', (name, old_name))
            conn.commit(); conn.close()
            flash('Category updated successfully.', 'success')
            return redirect(url_for('categories'))
        except sqlite3.IntegrityError:
            flash('Another category already uses that name.', 'danger')
    return render_template('category_edit.html', category=category)

@app.route('/categories/<int:category_id>/delete', methods=['POST'])
@login_required
def delete_category(category_id):
    conn = db()
    category = conn.execute('SELECT * FROM categories WHERE id=?', (category_id,)).fetchone()
    if not category:
        conn.close(); flash('Category not found.', 'danger'); return redirect(url_for('categories'))
    in_use = conn.execute('''SELECT
        (SELECT COUNT(*) FROM expenses WHERE category=?) +
        (SELECT COUNT(*) FROM budgets WHERE category=?) +
        (SELECT COUNT(*) FROM bank_transactions WHERE category=?)''',
        (category['name'], category['name'], category['name'])).fetchone()[0]
    if in_use:
        conn.execute('UPDATE categories SET is_active=0 WHERE id=?', (category_id,))
        flash('Category is already used, so it was deactivated instead of deleted.', 'warning')
    else:
        conn.execute('DELETE FROM categories WHERE id=?', (category_id,))
        flash('Category deleted successfully.', 'success')
    conn.commit(); conn.close()
    return redirect(url_for('categories'))

@app.route('/bank-transactions/<int:tx_id>/category', methods=['POST'])
@login_required
def update_bank_transaction_category(tx_id):
    new_category = request.form.get('category')
    conn = db()
    conn.execute('UPDATE bank_transactions SET category=? WHERE id=?', (new_category, tx_id))
    conn.commit(); conn.close()
    flash('Transaction category updated.', 'success')
    return redirect(url_for('bank_import'))

@app.route('/bank-import', methods=['GET','POST'])
@login_required
def bank_import():
    if request.method == 'POST':
        file = request.files.get('statement')
        save_to_expenses = request.form.get('save_to_expenses') == 'yes'
        if not file or file.filename == '':
            flash('Please choose a bank statement file.', 'danger')
            return redirect(url_for('bank_import'))
        filename = datetime.now().strftime('%Y%m%d%H%M%S_') + secure_filename(file.filename)
        path = UPLOAD_FOLDER / filename
        file.save(path)
        try:
            imported, bank_name = parse_bank_file(path)
            converted_excel = save_transactions_excel(imported, filename)
            conn = db()
            for tx in imported:
                cur = conn.execute('INSERT INTO bank_transactions(tx_date,description,money_in,money_out,balance,category,bank_name,source_file,imported_at) VALUES (?,?,?,?,?,?,?,?,?)',
                             (tx['tx_date'], tx['description'], tx['money_in'], tx['money_out'], tx['balance'], tx['category'], tx.get('bank_name') or bank_name, filename, datetime.now().isoformat()))
                bank_tx_id = cur.lastrowid
                if save_to_expenses and tx['money_out'] > 0:
                    conn.execute('INSERT INTO expenses(expense_date,category,description,amount,payment_method,source_bank_tx_id,created_at) VALUES (?,?,?,?,?,?,?)',
                                 (tx['tx_date'], tx['category'], tx['description'], tx['money_out'], 'Bank Import', bank_tx_id, datetime.now().isoformat()))
            conn.commit(); conn.close()
            flash(f'Imported {len(imported)} transactions successfully from {bank_name}. Excel conversion created and ready to download.', 'success')
        except Exception as exc:
            flash(str(exc), 'danger')
            return redirect(url_for('bank_import'))
    converted_files = sorted(CONVERTED_FOLDER.glob('*.xlsx'), key=lambda x: x.stat().st_mtime, reverse=True)[:10]
    converted_files = [{'name': f.name, 'path': 'converted_bank_statements/' + f.name, 'modified': datetime.fromtimestamp(f.stat().st_mtime).strftime('%Y-%m-%d %H:%M')} for f in converted_files]
    recent = rows('SELECT * FROM bank_transactions ORDER BY tx_date DESC, id DESC LIMIT 300')
    total_in = sum([r['money_in'] for r in recent])
    total_out = sum([r['money_out'] for r in recent])
    by_cat = rows('SELECT category, SUM(money_out) total FROM bank_transactions GROUP BY category HAVING total > 0 ORDER BY total DESC LIMIT 12')
    by_bank = rows('SELECT COALESCE(bank_name, "Unknown Bank") bank_name, COUNT(*) count FROM bank_transactions GROUP BY COALESCE(bank_name, "Unknown Bank") ORDER BY count DESC')
    monthly = rows('''SELECT substr(tx_date,1,7) month, SUM(money_in) money_in, SUM(money_out) money_out, SUM(money_in-money_out) net
                      FROM bank_transactions GROUP BY month ORDER BY month''')
    top_merchants = rows('''SELECT description, category, COUNT(*) count, SUM(money_out) total
                            FROM bank_transactions WHERE money_out > 0
                            GROUP BY description, category ORDER BY total DESC LIMIT 10''')
    budget_variance = rows('''SELECT b.category, SUM(b.planned) planned, COALESCE(e.actual,0) actual, SUM(b.planned)-COALESCE(e.actual,0) variance
                              FROM budgets b
                              LEFT JOIN (SELECT substr(expense_date,1,7) month, category, SUM(amount) actual FROM expenses GROUP BY month, category) e
                              ON e.month=b.month AND e.category=b.category
                              GROUP BY b.category ORDER BY actual DESC''')
    savings_ideas = calculate_savings_opportunities(by_cat, total_out)
    detected_bank = by_bank[0]['bank_name'] if by_bank else 'None yet'
    summary = {'total_in': total_in, 'total_out': total_out, 'net': total_in-total_out, 'count': len(recent), 'detected_bank': detected_bank}
    return render_template('bank_import.html', transactions=recent, by_cat=by_cat, by_bank=by_bank, monthly=monthly, top_merchants=top_merchants, budget_variance=budget_variance, savings_ideas=savings_ideas, summary=summary, converted_files=converted_files, categories=get_categories())

@app.route('/reports')
@login_required
def reports():
    expenses = rows("SELECT substr(expense_date,1,7) month, SUM(amount) total FROM expenses GROUP BY month ORDER BY month")
    cats = rows("SELECT category, SUM(amount) total FROM expenses GROUP BY category ORDER BY total DESC")
    return render_template('reports.html', expenses=expenses, cats=cats)

if __name__ == '__main__':
    init_db()
    app.run(debug=True)
