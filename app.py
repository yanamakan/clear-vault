import sqlite3
import secrets
import time
import random
from flask import Flask, render_template, request, jsonify, session, redirect, url_for

app = Flask(__name__)
app.secret_key = secrets.token_hex(16)
DATABASE = "clearvault.db"

def init_db():
    with sqlite3.connect(DATABASE) as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS users 
            (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, password TEXT, 
             role TEXT, bank_name TEXT, account_num TEXT)''')
        
        conn.execute('''CREATE TABLE IF NOT EXISTS vaults 
            (id INTEGER PRIMARY KEY AUTOINCREMENT, 
             status TEXT, balance REAL, requested_amount REAL, 
             vendor_id INTEGER, customer_id INTEGER, dispute_note TEXT,
             created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        
        conn.execute('''CREATE TABLE IF NOT EXISTS logs 
            (id INTEGER PRIMARY KEY AUTOINCREMENT, vault_id INTEGER, message TEXT, 
             time TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        conn.commit()

init_db()

# --- HELPER: LOGGING ---
def log_action(vault_id, message):
    with sqlite3.connect(DATABASE) as conn:
        conn.execute("INSERT INTO logs (vault_id, message) VALUES (?,?)", (vault_id, message))
        conn.commit()

# --- HELPER: MOCK M-PESA API ---
def mock_mpesa_stk_push(phone_number, amount):
    """
    Simulates sending a request to Safaricom's Daraja API.
    """
    print(f"--> [MOCK API] Initiating STK Push to {phone_number} for R{amount}")
    
    # 1. Simulate Network Latency (Real APIs take 1-3 seconds)
    time.sleep(2) 
    
    # 2. Generate a fake M-Pesa Transaction ID (e.g., RGD849G8)
    chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    txn_id = "R" + "".join(random.choice(chars) for _ in range(9))
    
    return {
        "status": "Success",
        "message": "Request accepted for processing",
        "checkout_request_id": f"ws_CO_{int(time.time())}",
        "mpesa_receipt": txn_id
    }

# --- ROUTES ---

@app.route('/signup', methods=['POST'])
def signup():
    data = request.json
    with sqlite3.connect(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("INSERT INTO users (username, password, role, bank_name, account_num) VALUES (?,?,?,?,?)",
                       (data['username'], data['password'], data['role'], data.get('bank_name'), data.get('account_num')))
        conn.commit()
    return jsonify({"message": "Success"})

@app.route('/login', methods=['POST'])
def login():
    data = request.json
    with sqlite3.connect(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, username, password, role FROM users WHERE username=?", (data['username'],))
        user = cursor.fetchone()
    if user and user[2] == data['password']:
        session.update({'user_id': user[0], 'username': user[1], 'role': user[3]})
        return jsonify({"message": "OK", "role": user[3]})
    return jsonify({"error": "Auth failed"}), 401

@app.route('/logout')
def logout():
    session.clear()
    return redirect('/')

@app.route('/')
def home():
    if 'username' not in session: return render_template('login.html')
    
    with sqlite3.connect(DATABASE) as conn:
        conn.row_factory = sqlite3.Row 
        cursor = conn.cursor()
        
        # Fetch the most recent active vault
        cursor.execute("""
            SELECT status, balance, requested_amount, id, vendor_id, customer_id 
            FROM vaults 
            WHERE (customer_id=? OR vendor_id=?) 
            ORDER BY id DESC LIMIT 1
        """, (session['user_id'], session['user_id']))
        row = cursor.fetchone()
        
        data = {
            "status": row['status'] if row else "Awaiting Request", 
            "balance": row['balance'] if row else 0.0, 
            "requested": row['requested_amount'] if row else 0.0,
            "vault_id": row['id'] if row else None,
            "role": session['role'], 
            "user": session['username']
        }
        
    return render_template('index.html', data=data)

@app.route('/request_service', methods=['POST'])
def request_service():
    v_id = request.json.get('vendor_id')
    with sqlite3.connect(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("INSERT INTO vaults (status, balance, requested_amount, vendor_id, customer_id) VALUES (?,?,?,?,?)",
                       ('Service Requested', 0.0, 0.0, v_id, session['user_id']))
        vault_id = cursor.lastrowid
    
    log_action(vault_id, f"Vault #{vault_id} Initialized. Handshake sent.")
    return jsonify({"status": "Created", "vault_id": vault_id})

@app.route('/request_payment', methods=['POST'])
def request_payment():
    amt = float(request.json.get('amount'))
    v_id = request.json.get('vault_id')
    
    with sqlite3.connect(DATABASE) as conn:
        conn.execute("UPDATE vaults SET requested_amount=?, status='Awaiting Customer Acceptance' WHERE id=?", (amt, v_id))
    
    log_action(v_id, f"Vendor quoted: R{amt}")
    return jsonify({"status": "Quoted"})

@app.route('/accept_request', methods=['POST'])
def accept_request():
    v_id = request.json.get('vault_id')
    with sqlite3.connect(DATABASE) as conn:
        conn.execute("UPDATE vaults SET status='Request Accepted - Awaiting Deposit' WHERE id=?", (v_id,))
    
    log_action(v_id, "Customer accepted quote. Awaiting M-Pesa deposit.")
    return jsonify({"status": "Accepted"})

# --- UPDATED DEPOSIT ROUTE (AFRICAN FINTECH INTEGRATION) ---
@app.route('/deposit', methods=['POST'])
def deposit():
    data = request.json
    amt = float(data.get('amount'))
    v_id = data.get('vault_id')
    phone = data.get('phone_number') # New field
    
    # 1. Call the Mock API (Simulate Safaricom/FNB)
    api_response = mock_mpesa_stk_push(phone, amt)
    receipt_no = api_response['mpesa_receipt']
    
    # 2. If successful, update DB
    with sqlite3.connect(DATABASE) as conn:
        conn.execute("UPDATE vaults SET status='Locked in Vault', balance=? WHERE id=?", (amt, v_id))
        
        # Log the specific M-Pesa Receipt ID
        msg = f"M-PESA CONFIRMED: {receipt_no} | Source: {phone} | Amt: R{amt}"
        conn.execute("INSERT INTO logs (vault_id, message) VALUES (?,?)", (v_id, msg))
        conn.commit()
    
    return jsonify({"status": "Locked", "receipt": receipt_no})

@app.route('/release', methods=['POST'])
def release():
    v_id = request.json.get('vault_id')
    with sqlite3.connect(DATABASE) as conn:
        conn.execute("UPDATE vaults SET status='Payment Released', balance=0.0 WHERE id=?", (v_id,))
    
    log_action(v_id, "SUCCESS: Funds released to Vendor.")
    return jsonify({"status": "Released"})

@app.route('/refund', methods=['POST'])
def refund():
    v_id = request.json.get('vault_id')
    with sqlite3.connect(DATABASE) as conn:
        conn.execute("UPDATE vaults SET status='Refunded', balance=0.0 WHERE id=?", (v_id,))
    
    log_action(v_id, "CANCELLED: Funds refunded to Customer.")
    return jsonify({"status": "Refunded"})

@app.route('/dispute', methods=['POST'])
def dispute():
    v_id = request.json.get('vault_id')
    reason = request.json.get('reason')
    
    with sqlite3.connect(DATABASE) as conn:
        conn.execute("UPDATE vaults SET status='Under Review', dispute_note=? WHERE id=?", (reason, v_id))
    
    log_action(v_id, f"DISPUTE RAISED: {reason}")
    return jsonify({"status": "Frozen"})

@app.route('/get_vendors', methods=['GET'])
def get_vendors():
    with sqlite3.connect(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, username FROM users WHERE role='vendor' AND id != ?", (session.get('user_id'),))
        return jsonify([{"id": r[0], "username": r[1]} for r in cursor.fetchall()])

@app.route('/get_logs', methods=['GET'])
def get_logs():
    v_id = request.args.get('vault_id')
    if not v_id or v_id == 'null': return jsonify([])
    
    with sqlite3.connect(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT message, time FROM logs WHERE vault_id=? ORDER BY id DESC", (v_id,))
        return jsonify([{"message": r[0], "time": r[1]} for r in cursor.fetchall()])

if __name__ == '__main__':
    app.run(debug=True)